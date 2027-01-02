# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

"""Fetch podcast feeds, download new episodes and normalize them to one MP3 format.

All downloaded episodes are transcoded to the configured constant bitrate MP3 so the
stream can concatenate them without re-encoding and byte offsets map linearly to time.
"""

from __future__ import annotations

import calendar
import ipaddress
import logging
import math
import os
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import uuid
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import feedparser
import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import __version__, activity, appsettings, events, notify
from .config import Settings, get_settings
from .db import SessionLocal
from .models import Episode, Station, utcnow

log = logging.getLogger(__name__)

USER_AGENT = f"podcast-radio/{__version__}"
MAX_PAGES = 100
MAX_ENTRIES = 5000
MAX_REDIRECTS = 5
# Limits for data from feed and audio hosts (ADR 0017).
MAX_FEED_BYTES = 20 * 1024 * 1024
FEED_PAGE_DEADLINE_SECONDS = 120.0
MAX_DOWNLOAD_BYTES = 2 * 1024 * 1024 * 1024
DOWNLOAD_DEADLINE_SECONDS = 2 * 3600.0
TRANSCODE_TIMEOUT_SECONDS = 1800.0
# ffmpeg reads only local files in these container formats (podcast audio).
FFMPEG_FORMAT_WHITELIST = "mp3,mov,aac,ogg,matroska,wav,flac,asf"
# Automatic retries for temporary download errors (ADR 0018), in minutes.
RETRY_DELAYS_MINUTES = (5, 15, 60, 180, 360, 720)


class FeedError(Exception):
    pass


class BlockedAddressError(FeedError):
    """Raised when a URL points to a loopback, private or other non-public address."""


class TransientDownloadError(RuntimeError):
    """A download error that can go away by itself (network, timeout, HTTP 5xx/429)."""


_activity = time.monotonic()


def touch() -> None:
    """Record that the worker made progress (used by the health check)."""
    global _activity
    _activity = time.monotonic()


def seconds_since_activity() -> float:
    return time.monotonic() - _activity


MIN_FREE_PERCENT = 20.0
# Low storage never takes the newest episodes of a station, so each one can still play.
MIN_KEPT_EPISODES = 3
# Wait before the next try when an episode did not fit.
STORAGE_RETRY_MINUTES = 15

# Episodes that the operator uploaded (ADR 0032) have the source "upload:<id>". The original
# waits as <id>.upload in the media folder of the station until it is converted.
UPLOAD_PREFIX = "upload:"
# Errors of episodes that did not fit start with this text (see stream_candidates).
STORAGE_ERROR = "storage low"
# Folder in data/media for files that belong to no episode but can be uploads.
UNASSIGNED = "unassigned"
# These files and uploads that cannot be converted are deleted after this time (ADR 0036).
KEEP_UNUSABLE_DAYS = 7
UPLOAD_MISSING = "uploaded file is missing; upload it again"


def is_upload(source_url: str) -> bool:
    return source_url.startswith(UPLOAD_PREFIX)


def upload_path(station_id: int, source_url: str, settings: Settings | None = None) -> Path:
    settings = settings or get_settings()
    name = source_url.removeprefix(UPLOAD_PREFIX)
    return settings.media_dir / str(station_id) / f"{name}.upload"


class StorageLowError(RuntimeError):
    """Raised when the free-space reserve would be crossed during a download.

    ``needed`` is the number of bytes above the reserve that the episode needs, if known.
    """

    def __init__(self, message: str, needed: int = 0) -> None:
        super().__init__(message)
        self.needed = needed


@dataclass(frozen=True)
class StorageInfo:
    total_bytes: int
    used_bytes: int
    free_bytes: int
    free_mb: int
    free_percent: float
    min_free_mb: int
    low: bool


def effective_min_free_mb(settings: Settings) -> int:
    with SessionLocal() as db:
        return max(0, appsettings.get_int(db, "min_free_mb", settings.min_free_mb))


def storage_info(settings: Settings | None = None) -> StorageInfo:
    settings = settings or get_settings()
    settings.ensure_dirs()
    min_free_mb = effective_min_free_mb(settings)
    usage = shutil.disk_usage(settings.data_dir)
    free_mb = int(usage.free / (1024 * 1024))
    free_percent = (usage.free / usage.total * 100.0) if usage.total else 0.0
    low = free_mb < min_free_mb or free_percent < MIN_FREE_PERCENT
    return StorageInfo(
        total_bytes=int(usage.total),
        used_bytes=int(usage.used),
        free_bytes=int(usage.free),
        free_mb=free_mb,
        free_percent=free_percent,
        min_free_mb=min_free_mb,
        low=low,
    )


def reserve_bytes(info: StorageInfo) -> int:
    """Bytes that must stay free: the configured reserve or 20 %, whichever is larger."""
    return max(info.min_free_mb * 1048576, int(info.total_bytes * MIN_FREE_PERCENT / 100))


def storage_low(settings: Settings | None = None) -> bool:
    return storage_info(settings).low


# Low storage is over when this much more than the reserve is free; without the distance
# each download at the limit would start and end the condition again.
STORAGE_OK_FACTOR = 1.1
STORAGE_STATE = "storage_state"  # setting: "", "low" or "insufficient"; survives a restart
STORAGE_CONDITION = "storage"


def _storage_state() -> str:
    with SessionLocal() as db:
        return appsettings.get_setting(db, STORAGE_STATE, "") or ""


def _set_storage_state(value: str) -> None:
    with SessionLocal() as db:
        appsettings.set_setting(db, STORAGE_STATE, value)
        db.commit()


def log_storage_state(info: StorageInfo, settings: Settings) -> None:
    """Log low storage once when it starts and once when it ends, not on every tick."""
    state = _storage_state()
    if info.low and not state:
        log.warning(
            "storage low in %s (%d MB and %.1f%% free; reserve %d MB and %g%%); downloads paused",
            settings.data_dir,
            info.free_mb,
            info.free_percent,
            info.min_free_mb,
            MIN_FREE_PERCENT,
        )
        events.record(
            "storage_low",
            "warn",
            free_mb=info.free_mb,
            percent=round(info.free_percent, 1),
        )
        _set_storage_state("low")
    elif not info.low and info.free_bytes >= reserve_bytes(info) * STORAGE_OK_FACTOR:
        if state:
            log.info("storage OK again (%d MB free); downloads continue", info.free_mb)
            events.record("storage_ok", "ok", free_mb=info.free_mb)
            _set_storage_state("")
        notify.condition_ended(STORAGE_CONDITION)


def storage_error_message(settings: Settings) -> str:
    return (
        f"{STORAGE_ERROR} (less than {effective_min_free_mb(settings)} MB "
        f"or less than {MIN_FREE_PERCENT:g}% free)"
    )


def episode_limit(db: Session | None = None) -> int:
    if db is not None:
        return max(0, appsettings.get_int(db, "episode_limit", 20))
    with SessionLocal() as own:
        return max(0, appsettings.get_int(own, "episode_limit", 20))


def enforce_station_limit(db: Session, station_id: int, limit: int) -> list[Path]:
    """Delete episodes beyond the newest ``limit`` of a station and return their files.

    ``limit`` <= 0 means unlimited. Files are unlinked by the caller after commit.
    """
    if limit <= 0:
        return []
    settings = get_settings()
    episodes = list(
        db.scalars(
            select(Episode)
            .where(Episode.station_id == station_id)
            .order_by(Episode.published_at.desc().nulls_last(), Episode.id.desc())
        ).all()
    )
    removed = episodes[limit:]
    paths: list[Path] = []
    for episode in removed:
        if episode.filename:
            paths.append(settings.media_dir / str(station_id) / episode.filename)
            if episode.status == "ready":
                episode.station.auto_deleted += 1
        db.delete(episode)
    return paths


def enforce_episode_limits(limit: int | None = None) -> int:
    """Apply the configured episode limit to every feed station; returns deleted count.

    Uploaded files are never deleted automatically: no feed can bring them back (ADR 0032).
    """
    removed = 0
    with SessionLocal() as db:
        active_limit = episode_limit(db) if limit is None else max(0, limit)
        if active_limit <= 0:
            return 0
        stations = list(
            db.scalars(
                select(Station).where(Station.is_mix.is_(False), Station.feed_url != "")
            ).all()
        )
        paths: list[Path] = []
        for station in stations:
            station_paths = enforce_station_limit(db, station.id, active_limit)
            removed += len(station_paths)
            paths.extend(station_paths)
        db.commit()
    for path in paths:
        path.unlink(missing_ok=True)
    return removed


@dataclass(frozen=True)
class FeedEntry:
    guid: str
    title: str
    source_url: str
    published_at: datetime | None


@dataclass(frozen=True)
class FeedData:
    title: str
    description: str
    image_url: str
    entries: list[FeedEntry]


@dataclass(frozen=True)
class FeedPreview:
    title: str
    entry_count: int


def _headers() -> dict[str, str]:
    return {
        "User-Agent": USER_AGENT,
        "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*",
    }


def private_networks_allowed() -> bool:
    with SessionLocal() as db:
        return appsettings.get_bool(db, "allow_private_networks", False)


def _is_public_address(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%", 1)[0])
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


def check_public_host(host: str, port: int | None = None) -> None:
    """Raise BlockedAddressError unless every address of ``host`` is public.

    Feeds come from third parties; without this check a feed could make the server send
    requests to the router, other devices in the home network or the host itself.
    """
    host = host.strip("[]")
    try:
        addresses = [str(ipaddress.ip_address(host))]
    except ValueError:
        try:
            infos = socket.getaddrinfo(host, port or 443, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise FeedError(f"cannot resolve host {host}: {exc}") from exc
        addresses = [str(info[4][0]) for info in infos]
    if not addresses or not all(_is_public_address(address) for address in addresses):
        raise BlockedAddressError(
            f"{host} is a local or private network address; "
            "allow private networks in Settings to use it"
        )


def _guard_request(request: httpx.Request) -> None:
    if private_networks_allowed():
        return
    check_public_host(request.url.host, request.url.port)


def http_client() -> httpx.Client:
    """HTTP client for feed and audio hosts: limited redirects, every hop checked."""
    return httpx.Client(
        follow_redirects=True,
        max_redirects=MAX_REDIRECTS,
        headers=_headers(),
        event_hooks={"request": [_guard_request]},
    )


def read_limited(
    client: httpx.Client, url: str, *, timeout: float, max_bytes: int, deadline_seconds: float
) -> tuple[int, bytes]:
    """GET ``url`` and return status and body, with a size cap and an overall deadline.

    The httpx timeout applies to each read only; a host that sends one byte at a time
    could otherwise block the single worker thread forever.
    """
    deadline = time.monotonic() + deadline_seconds
    with client.stream("GET", url, timeout=timeout) as response:
        length = response.headers.get("content-length", "")
        if length.isdigit() and int(length) > max_bytes:
            raise FeedError(f"response from {url} is larger than {max_bytes // 1048576} MB")
        body = bytearray()
        for chunk in response.iter_bytes(chunk_size=65536):
            body.extend(chunk)
            if len(body) > max_bytes:
                raise FeedError(f"response from {url} is larger than {max_bytes // 1048576} MB")
            if time.monotonic() > deadline:
                raise FeedError(f"{url} took longer than {deadline_seconds:.0f} s")
            touch()
        return response.status_code, bytes(body)


def _with_page(feed_url: str, page: int) -> str:
    parts = urlsplit(feed_url)
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k != "paged"]
    if page > 1:
        query.append(("paged", str(page)))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def _entry_date(entry: dict) -> datetime | None:
    for attr in ("published_parsed", "updated_parsed"):
        parsed = entry.get(attr)
        if parsed:
            try:
                return datetime.fromtimestamp(calendar.timegm(parsed), tz=UTC)
            except (OverflowError, OSError, ValueError):
                continue
    return None


def _enclosure_url(entry: dict) -> str | None:
    for link in entry.get("links", []) or []:
        href = link.get("href")
        if not href:
            continue
        if link.get("rel") == "enclosure" or "audio" in str(link.get("type", "")):
            return str(href)
    for enclosure in entry.get("enclosures", []) or []:
        href = enclosure.get("href")
        if href:
            return str(href)
    return None


def _parse_page(content: bytes, url: str) -> feedparser.FeedParserDict:
    parsed = feedparser.parse(content)
    if parsed.bozo and not parsed.entries:
        raise FeedError(f"invalid feed XML from {url}: {parsed.bozo_exception}")
    return parsed


def _fetch_page(
    client: httpx.Client, url: str, timeout: float, retry_delay: float
) -> tuple[int, feedparser.FeedParserDict]:
    last: Exception | None = None
    for attempt in range(1, 4):
        try:
            status, content = read_limited(
                client,
                url,
                timeout=timeout,
                max_bytes=MAX_FEED_BYTES,
                deadline_seconds=FEED_PAGE_DEADLINE_SECONDS,
            )
            parsed = _parse_page(content, url)
            return status, parsed
        except BlockedAddressError:
            raise
        except (httpx.HTTPError, FeedError) as exc:
            last = exc
            if attempt < 3 and retry_delay > 0:
                time.sleep(retry_delay * attempt)
    raise FeedError(f"could not fetch feed {url}: {last}")


def is_wordpress_feed(feed_url: str, parsed: feedparser.FeedParserDict) -> bool:
    generator = str(parsed.feed.get("generator", "")).lower()
    if "wordpress" in generator:
        return True
    path = urlsplit(feed_url).path.lower()
    return "/feed/" in path or path.endswith("/feed")


def fetch_feed(
    feed_url: str,
    *,
    client: httpx.Client | None = None,
    timeout: float | None = None,
    delay: float | None = None,
    retry_delay: float | None = None,
    on_progress: Callable[[int], None] | None = None,
) -> FeedData:
    """Fetch all pages of a feed; ``on_progress`` gets the episodes found after each page.

    WordPress feeds only contain the newest ~10 episodes on page 1; their older pages
    are requested with ?paged=N. Past the last page WordPress often answers HTTP 404 with
    a valid, empty RSS feed, so the parsed content is checked, not the HTTP status.
    """
    settings = get_settings()
    timeout = settings.feed_timeout_seconds if timeout is None else timeout
    delay = 0.5 if delay is None else delay
    retry_delay = 2.0 if retry_delay is None else retry_delay
    owns_client = client is None
    if client is None:
        client = http_client()
    try:
        first_url = _with_page(feed_url, 1)
        _, first = _fetch_page(client, first_url, timeout, retry_delay)
        title = str(first.feed.get("title") or "").strip()
        description = str(first.feed.get("subtitle") or first.feed.get("summary") or "").strip()
        image_url = ""
        image = first.feed.get("image")
        if isinstance(image, dict):
            image_url = str(image.get("href") or image.get("url") or "")
        if not image_url:
            for link in first.feed.get("links", []) or []:
                if link.get("rel") == "enclosure" and "image" in str(link.get("type", "")):
                    image_url = str(link.get("href") or "")
                    break

        wordpress = is_wordpress_feed(feed_url, first)
        seen: set[str] = set()
        entries: list[FeedEntry] = []
        page = 1
        empty_streak = 0
        parsed = first
        while True:
            new_count = 0
            for raw in parsed.entries:
                source_url = _enclosure_url(raw)
                if not source_url:
                    continue
                guid = str(raw.get("id") or raw.get("link") or source_url)
                if guid in seen:
                    continue
                seen.add(guid)
                entry_title = str(raw.get("title") or "Episode").strip() or "Episode"
                entries.append(
                    FeedEntry(
                        guid=guid[:512],
                        title=entry_title[:500],
                        source_url=source_url,
                        published_at=_entry_date(raw),
                    )
                )
                new_count += 1
                if len(entries) >= MAX_ENTRIES:
                    break
            if on_progress is not None:
                on_progress(len(entries))
            if len(entries) >= MAX_ENTRIES:
                break
            if not wordpress or page >= MAX_PAGES:
                break
            if page > 1 and new_count == 0:
                empty_streak += 1
                if empty_streak >= 2:
                    break
            elif new_count > 0:
                empty_streak = 0
            page += 1
            if delay > 0:
                time.sleep(delay)
            next_url = _with_page(feed_url, page)
            try:
                _, parsed = _fetch_page(client, next_url, timeout, retry_delay)
            except BlockedAddressError:
                raise
            except FeedError:
                break
        return FeedData(
            title=title,
            description=description,
            image_url=image_url,
            entries=entries,
        )
    finally:
        if owns_client:
            client.close()


def preview_feed(feed_url: str, *, client: httpx.Client | None = None) -> FeedPreview:
    """Fetch only page 1 of a feed and count entries that have an audio enclosure."""
    settings = get_settings()
    owns_client = client is None
    if client is None:
        client = http_client()
    try:
        _, parsed = _fetch_page(client, _with_page(feed_url, 1), settings.feed_timeout_seconds, 0.5)
        title = str(parsed.feed.get("title") or "").strip()
        count = sum(1 for raw in parsed.entries if _enclosure_url(raw))
        return FeedPreview(title=title, entry_count=count)
    finally:
        if owns_client:
            client.close()


def _within_limit(entries: list[FeedEntry], existing: dict[str, Episode], limit: int) -> set[str]:
    """GUIDs of the feed entries that the episode limit would keep.

    Adding the others would only delete them again, and with them newer episodes.
    """
    if limit <= 0:
        return {entry.guid for entry in entries}
    listed = {entry.guid for entry in entries}
    rows = [(entry.guid, entry.published_at) for entry in entries]
    rows += [(guid, ep.published_at) for guid, ep in existing.items() if guid not in listed]

    def order(row: tuple[str, datetime | None]) -> float:
        value = row[1]
        if value is None:
            return math.inf
        return -(value.replace(tzinfo=UTC) if value.tzinfo is None else value).timestamp()

    # The sort is stable: entries without a date keep the order of the feed.
    return {guid for guid, _ in sorted(rows, key=order)[:limit]}


def refresh_station(station_id: int, *, client: httpx.Client | None = None) -> int:
    """Fetch the station feed and add new episodes as pending. Returns the new count."""
    with SessionLocal() as db:
        station = db.get(Station, station_id)
        if station is None:
            raise FeedError("station does not exist")
        if not station.feed_url:
            raise FeedError("the station has no feed")
        feed_url = station.feed_url
        station_title = station.title
    activity.feed_started(station_id)
    try:
        feed = fetch_feed(
            feed_url,
            client=client,
            on_progress=lambda count: activity.feed_progress(station_id, count),
        )
    except Exception as exc:
        again = False
        with SessionLocal() as db:
            station = db.get(Station, station_id)
            if station is not None:
                again = bool(station.last_error)
                station.last_refresh_at = utcnow()
                station.last_error = str(exc)[:1000]
                db.commit()
        if again:
            # One failure is often a short fault; report the second in a row, once.
            notify.condition_started(
                f"feed:{station_id}",
                f"Feed refresh failed for {station_title}: {str(exc)[:250]}",
            )
        else:
            events.record("feed_error", "warn", title=station_title, message=str(exc)[:300])
        raise
    finally:
        activity.feed_finished(station_id)

    added = 0
    removed_paths: list[Path] = []
    with SessionLocal() as db:
        station = db.get(Station, station_id)
        if station is None:
            return 0
        if station.is_mix:
            raise FeedError("the Mix station has no feed")
        existing = {
            guid: ep
            for guid, ep in db.execute(
                select(Episode.guid, Episode).where(Episode.station_id == station_id)
            ).all()
        }
        limit = episode_limit(db)
        wanted = _within_limit(feed.entries, existing, limit)
        # Feeds list the newest entry first: it gets the highest ID, which decides the order
        # of episodes without a date.
        for entry in reversed(feed.entries):
            episode = existing.get(entry.guid)
            if episode is None:
                if entry.guid not in wanted:
                    continue
                db.add(
                    Episode(
                        station_id=station_id,
                        guid=entry.guid,
                        title=entry.title,
                        published_at=entry.published_at,
                        source_url=entry.source_url,
                        status="pending",
                    )
                )
                added += 1
            elif episode.status in ("pending", "failed", "deleted"):
                # A changed media URL is worth another try for not-yet-ready episodes. Some
                # feeds sign the URL anew on each read: that is the same file.
                if (
                    episode.status == "failed"
                    and episode.source_url.split("?")[0] != entry.source_url.split("?")[0]
                ):
                    episode.status = "pending"
                    episode.error = ""
                    episode.attempts = 0
                    episode.next_attempt_at = None
                    episode.needed_bytes = None
                episode.source_url = entry.source_url
        if feed.description:
            station.description = feed.description[:2000]
        if feed.image_url:
            station.image_url = feed.image_url[:2000]
        had_error = bool(station.last_error)
        station.last_refresh_at = utcnow()
        station.last_error = ""
        db.flush()
        removed_paths = enforce_station_limit(db, station_id, limit)
        db.commit()
    for path in removed_paths:
        path.unlink(missing_ok=True)
    notify.condition_ended(f"feed:{station_id}")
    if had_error:
        events.record("feed_ok", "ok", title=station_title)
    log.info(
        "station %s: %d new episode(s), %d removed by limit",
        station_id,
        added,
        len(removed_paths),
    )
    return added


def _clean_tag(value: str | None, limit: int = 500) -> str:
    if not value:
        return ""
    single_line = " ".join(str(value).replace("\r", " ").replace("\n", " ").split())
    return single_line[:limit]


def _transcode(
    source: Path,
    destination: Path,
    settings: Settings,
    *,
    audio_format: appsettings.AudioFormat,
    title: str = "",
    artist: str = "",
    album: str = "",
    date: str = "",
) -> None:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg is not installed")
    cmd = [
        ffmpeg,
        "-nostdin",
        "-y",
        "-loglevel",
        "error",
        # The source file comes from a third-party host: read only this local file and
        # only podcast audio containers (no playlists, concat lists or network URLs).
        "-protocol_whitelist",
        "file",
        "-format_whitelist",
        FFMPEG_FORMAT_WHITELIST,
        "-i",
        str(source),
        "-vn",
        "-map",
        "0:a:0",
        "-c:a",
        "libmp3lame",
        "-b:a",
        audio_format.bitrate,
        "-ar",
        "44100",
        "-ac",
        str(audio_format.channels),
        "-id3v2_version",
        "3",
    ]
    for tag, value in (("title", title), ("artist", artist), ("album", album), ("date", date)):
        cleaned = _clean_tag(value)
        if cleaned:
            cmd.extend(["-metadata", f"{tag}={cleaned}"])
    cmd.extend(["-f", "mp3", str(destination)])
    # stderr goes to a file: a full pipe would block ffmpeg until the timeout.
    with tempfile.TemporaryFile(dir=settings.tmp_dir) as errors:
        process = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=errors)
        deadline = time.monotonic() + TRANSCODE_TIMEOUT_SECONDS
        try:
            while process.poll() is None:
                if time.monotonic() > deadline:
                    raise TimeoutError("ffmpeg timed out")
                if storage_low(settings):
                    raise StorageLowError(f"{storage_error_message(settings)} during transcoding")
                touch()
                time.sleep(0.5)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
        if process.returncode != 0:
            errors.seek(0, os.SEEK_END)
            errors.seek(max(0, errors.tell() - 2000))
            tail = errors.read().decode("utf-8", "replace").strip()
            raise RuntimeError(f"ffmpeg failed: {tail[-500:]}")


def _ffprobe_duration(path: Path, formats: str) -> float | None:
    ffprobe = shutil.which("ffprobe")
    if ffprobe:
        try:
            result = subprocess.run(
                [
                    ffprobe,
                    "-v",
                    "error",
                    "-protocol_whitelist",
                    "file",
                    "-format_whitelist",
                    formats,
                    "-show_entries",
                    "format=duration",
                    "-of",
                    "default=nw=1:nk=1",
                    str(path),
                ],
                capture_output=True,
                text=True,
                timeout=60,
            )
            if result.returncode == 0 and result.stdout.strip():
                return max(0.1, float(result.stdout.strip()))
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    return None


def _mp3_bytes(source: Path, audio_format: appsettings.AudioFormat) -> int:
    """Expected size of the MP3 made from ``source``; its own size if the length is unknown."""
    duration = _ffprobe_duration(source, FFMPEG_FORMAT_WHITELIST)
    if duration is None:
        return source.stat().st_size
    return int(duration * audio_format.bytes_per_second)


def _check_mp3_room(
    source: Path,
    audio_format: appsettings.AudioFormat,
    room_for: Callable[[int], bool],
    *,
    keeps_source: bool = False,
) -> None:
    """Raise StorageLowError when the MP3 does not fit, before the conversion starts."""
    extra = _mp3_bytes(source, audio_format)
    if not room_for(extra):
        # The next download needs room for the source again; an upload already has it.
        needed = extra if keeps_source else source.stat().st_size + extra
        raise StorageLowError(_no_room_text(needed), needed)


def _no_room_text(needed: int) -> str:
    return f"{STORAGE_ERROR}: not enough room for this episode ({needed // 1048576 + 1} MB)"


def _probe_duration(
    path: Path, settings: Settings, audio_format: appsettings.AudioFormat | None = None
) -> float:
    duration = _ffprobe_duration(path, "mp3")
    if duration is not None:
        return duration
    target = audio_format or appsettings.audio_format()
    return max(0.1, path.stat().st_size / target.bytes_per_second)


def throttled_chunks(response: httpx.Response, max_kbps: int):
    """Yield response chunks, optionally capped to max_kbps (0 = unlimited)."""
    if max_kbps <= 0:
        for chunk in response.iter_bytes(chunk_size=65536):
            touch()
            yield chunk
        return
    bytes_per_second = max_kbps * 1000 / 8
    chunk_size = max(1024, min(65536, int(bytes_per_second)))
    started = time.monotonic()
    downloaded = 0
    for chunk in response.iter_bytes(chunk_size=chunk_size):
        downloaded += len(chunk)
        delay = started + downloaded / bytes_per_second - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        touch()
        yield chunk


def _retry_delay(attempts: int) -> timedelta | None:
    """Wait time before the next automatic try, or None when no try is left."""
    if attempts > len(RETRY_DELAYS_MINUTES):
        return None
    return timedelta(minutes=RETRY_DELAYS_MINUTES[attempts - 1])


def _is_transient(exc: Exception) -> bool:
    if isinstance(exc, TransientDownloadError):
        return True
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        return code >= 500 or code in (408, 425, 429)
    if isinstance(exc, BlockedAddressError):
        return False
    return isinstance(exc, httpx.TransportError)


def _fetch_source(
    url: str,
    src: Path,
    settings: Settings,
    *,
    client: httpx.Client | None,
    download_limit_kbps: int,
    room_for: Callable[[int], bool],
    max_bytes: int = MAX_DOWNLOAD_BYTES,
) -> None:
    """Download the original audio file to ``src`` within the limits of ADR 0017.

    ``room_for(bytes)`` is asked before the first byte, so nothing is downloaded in vain.
    """
    owns_client = client is None
    if client is None:
        client = http_client()
    try:
        with client.stream("GET", url, timeout=settings.download_timeout_seconds) as response:
            response.raise_for_status()
            length = response.headers.get("content-length", "")
            if length.isdigit() and int(length) > MAX_DOWNLOAD_BYTES:
                raise RuntimeError("audio file is larger than 2 GB")
            # The original and the converted file exist at the same time for a moment.
            if length.isdigit() and not room_for(2 * int(length)):
                raise StorageLowError(_no_room_text(2 * int(length)), 2 * int(length))
            deadline = time.monotonic() + DOWNLOAD_DEADLINE_SECONDS
            if download_limit_kbps > 0 and length.isdigit():
                # A throttled large file needs longer: twice the planned time.
                planned = int(length) / (download_limit_kbps * 1000 / 8)
                deadline = max(deadline, time.monotonic() + 2 * planned + 600)
            since_check = 0
            received = 0
            total = int(length) if length.isdigit() else 0
            activity.download_progress(0, total)
            with src.open("wb") as handle:
                for chunk in throttled_chunks(response, download_limit_kbps):
                    handle.write(chunk)
                    received += len(chunk)
                    since_check += len(chunk)
                    activity.download_progress(received, total)
                    if received > MAX_DOWNLOAD_BYTES:
                        raise RuntimeError("audio file is larger than 2 GB")
                    if received > max_bytes:
                        raise StorageLowError(_no_room_text(2 * received), 2 * received)
                    if time.monotonic() > deadline:
                        raise TransientDownloadError("download took too long")
                    if since_check >= 1024 * 1024:
                        since_check = 0
                        if storage_low(settings):
                            raise StorageLowError(
                                f"{storage_error_message(settings)} during download"
                            )
    finally:
        if owns_client:
            client.close()
    if src.stat().st_size == 0:
        raise RuntimeError("downloaded file is empty")


def download_episode(episode_id: int, *, client: httpx.Client | None = None) -> bool:
    """Download (or take the uploaded file) and transcode one pending episode.

    Returns True when the episode is ready.
    """
    settings = get_settings()
    with SessionLocal() as db:
        episode = db.get(Episode, episode_id)
        if episode is None or episode.status != "pending":
            return False
        station = db.get(Station, episode.station_id)
        if station is None or not station.enabled or station.is_mix:
            return False
        if storage_low(settings):
            episode.error = storage_error_message(settings)
            db.commit()
            return False
        url = episode.source_url
        station_id = episode.station_id
        episode_guid = episode.guid
        episode_title = episode.title
        episode_age = _episode_age(episode)
        episode_date = (
            f"{episode.published_at:%Y-%m-%d}" if episode.published_at is not None else ""
        )
        station_title = station.title or station.slug
        download_limit_kbps = max(0, appsettings.get_int(db, "download_limit_kbps", 0))
        audio_format = appsettings.audio_format(db)
        episode.status = "downloading"
        episode.error = ""
        db.commit()

    upload = is_upload(url)
    # An uploaded original exists only once: delete it only after the final result.
    keep_source = upload
    if upload:
        src = upload_path(station_id, url, settings)
    else:
        src = settings.tmp_dir / f"{uuid.uuid4().hex}.source"
    dst_tmp = settings.tmp_dir / f"{uuid.uuid4().hex}.mp3"
    final_dir = settings.media_dir / str(station_id)

    def room_for(size: int) -> bool:
        return make_room(size, station_id, episode_age)

    def current(db: Session) -> Episode | None:
        """The row of this download. SQLite can give the ID of a deleted row to a new one."""
        row = db.get(Episode, episode_id)
        if row is None or row.guid != episode_guid or row.station_id != station_id:
            return None
        return row

    if upload:
        activity.transcode_started(episode_id, episode_title, station_title)
    else:
        activity.download_started(episode_id, episode_title, station_title)
    try:
        if upload:
            if not src.is_file():
                raise RuntimeError(UPLOAD_MISSING)
        else:
            _fetch_source(
                url,
                src,
                settings,
                client=client,
                download_limit_kbps=download_limit_kbps,
                room_for=room_for,
            )
        _check_mp3_room(src, audio_format, room_for, keeps_source=upload)
        if not upload:
            activity.download_phase("transcode")
        _transcode(
            src,
            dst_tmp,
            settings,
            audio_format=audio_format,
            title=episode_title,
            artist=station_title,
            album=station_title,
            date=episode_date,
        )
        duration = _probe_duration(dst_tmp, settings, audio_format)
        filename = f"{episode_id:06d}.mp3"
        final_path = final_dir / filename
        with SessionLocal() as db:
            episode = current(db)
            if episode is None or db.get(Station, station_id) is None:
                # Deleted while downloading: do not create media files for it.
                keep_source = False
                return False
            final_dir.mkdir(parents=True, exist_ok=True)
            os.replace(dst_tmp, final_path)
            size = final_path.stat().st_size
            episode.filename = filename
            episode.status = "ready"
            episode.duration_seconds = duration
            episode.size_bytes = size
            episode.bitrate_kbps = audio_format.bitrate_kbps
            episode.channels = audio_format.channels
            episode.reencode = False
            episode.downloaded_at = utcnow()
            episode.needed_bytes = None
            episode.error = ""
            episode.attempts = 0
            episode.next_attempt_at = None
            db.commit()
        keep_source = False
        log.info(
            "episode %s ready (%.1f s, %d bytes, %s)",
            episode_id,
            duration,
            size,
            audio_format.bitrate,
        )
        return True
    except Exception as exc:
        log.warning("episode %s failed: %s", episode_id, exc)
        low_space = isinstance(exc, StorageLowError)
        retry_at = None
        final_failed = False
        report_room = False
        needed = 0
        if low_space:
            needed = getattr(exc, "needed", 0) or _needed_after_abort(src, dst_tmp, upload)
        with SessionLocal() as db:
            episode = current(db)
            if episode is not None:
                episode.error = str(exc)[:1000]
                if low_space:
                    report_room = _wait_for_room(db, episode, needed)
                elif _is_transient(exc):
                    episode.attempts = (episode.attempts or 0) + 1
                    wait = _retry_delay(episode.attempts)
                    if wait is None:
                        episode.status = "failed"
                        final_failed = True
                    else:
                        retry_at = utcnow() + wait
                        episode.status = "pending"
                        episode.next_attempt_at = retry_at
                else:
                    episode.status = "failed"
                    final_failed = True
                db.commit()
            if episode is None:
                keep_source = False
        if retry_at is not None:
            log.info("episode %s: next try at %s", episode_id, retry_at.isoformat())
            return False
        if low_space:
            if report_room:
                _report_no_room(station_id, station_title, episode_title, needed, settings)
        elif final_failed:
            action = "Conversion" if upload else "Download"
            hint = ""
            if upload and src.is_file():
                os.utime(src)  # the time until it is deleted starts now
                hint = f" The app deletes the file in {KEEP_UNUSABLE_DAYS} days."
            notify.notify_disruption(
                f"download:{station_id}",
                f"{action} failed for {station_title} – {episode_title}: {str(exc)[:200]}{hint}",
            )
            events.record(
                "upload_failed" if upload else "download_failed",
                "error",
                title=episode_title,
                station=station_title,
                message=str(exc)[:300],
            )
        return False
    finally:
        activity.download_finished()
        if not keep_source:
            src.unlink(missing_ok=True)
        dst_tmp.unlink(missing_ok=True)


def _needed_after_abort(source: Path, mp3: Path, upload: bool) -> int:
    """Storage to wait for when the free space ran out at a size nobody knew before.

    The result is always more than what was there, so the same try does not repeat.
    """
    source_size = source.stat().st_size if source.is_file() else 0
    mp3_size = mp3.stat().st_size if mp3.is_file() else 0
    if upload:
        return max(1, 2 * mp3_size)
    return max(1, 2 * source_size, source_size + 2 * mp3_size)


def _wait_for_room(db: Session, episode: Episode, needed: int) -> bool:
    """Keep an episode that does not fit in the queue, without any request until it fits.

    Returns True when it is the first one of its station that waits: only that is reported.
    """
    first = not db.scalar(
        select(func.count())
        .select_from(Episode)
        .where(
            Episode.station_id == episode.station_id,
            Episode.needed_bytes.is_not(None),
            Episode.status.in_(("pending", "downloading")),
        )
    )
    if _superseded(db, episode):
        # Newer episodes use the storage: do not try this one again.
        _mark_deleted(episode)
        return False
    episode.status = "pending"
    episode.needed_bytes = needed
    episode.next_attempt_at = utcnow() + timedelta(minutes=STORAGE_RETRY_MINUTES)
    return first


def _report_no_room(
    station_id: int, station_title: str, episode_title: str, needed: int, settings: Settings
) -> None:
    info = storage_info(settings)
    cache = stream_cache_room()
    room_mb = max(0, info.free_bytes - reserve_bytes(info) - cache) // 1048576
    needed_mb = needed // 1048576 + 1
    hint = f" {cache // 1048576} MB stay free for the stream cache." if cache else ""
    notify.notify_disruption(
        f"nofit:{station_id}",
        f"Not enough storage for {station_title} – {episode_title}: it needs {needed_mb} MB, "
        f"{room_mb} MB are available above the reserve.{hint} The app downloads it when it "
        "fits. Other episodes of this station that do not fit are not reported.",
    )
    events.record(
        "episode_no_room",
        "warn",
        title=episode_title,
        station=station_title,
        needed_mb=needed_mb,
        room_mb=room_mb,
    )


@dataclass(frozen=True)
class FormatStatus:
    audio_format: appsettings.AudioFormat
    outdated: int
    queued: int


def episode_matches_format(episode: Episode, audio_format: appsettings.AudioFormat) -> bool:
    """True when a ready episode already uses ``audio_format``.

    Episodes from older versions have no stored format; estimate their bitrate from the
    stored size and duration so a changed .env bitrate is still detected.
    """
    if episode.bitrate_kbps is not None:
        if episode.bitrate_kbps != audio_format.bitrate_kbps:
            return False
        if episode.channels is not None and episode.channels != audio_format.channels:
            return False
        return True
    if episode.size_bytes and episode.duration_seconds and episode.duration_seconds > 0:
        estimated = episode.size_bytes * 8 / episode.duration_seconds / 1000
        if 8 <= estimated <= 400:
            tolerance = max(4.0, audio_format.bitrate_kbps * 0.1)
            return abs(estimated - audio_format.bitrate_kbps) <= tolerance
    return True


def format_status(db: Session | None = None) -> FormatStatus:
    if db is None:
        with SessionLocal() as own:
            return format_status(own)
    audio_format = appsettings.audio_format(db)
    episodes = db.scalars(select(Episode).where(Episode.status == "ready")).all()
    outdated = sum(1 for episode in episodes if not episode_matches_format(episode, audio_format))
    queued = sum(1 for episode in episodes if episode.reencode)
    return FormatStatus(audio_format=audio_format, outdated=outdated, queued=queued)


def queue_outdated_for_reencode(db: Session | None = None) -> int:
    """Mark all ready episodes in an old format for local conversion."""
    if db is None:
        with SessionLocal() as own:
            queued = queue_outdated_for_reencode(own)
            own.commit()
            return queued
    audio_format = appsettings.audio_format(db)
    episodes = db.scalars(select(Episode).where(Episode.status == "ready")).all()
    queued = 0
    for episode in episodes:
        if episode.reencode or episode_matches_format(episode, audio_format):
            continue
        episode.reencode = True
        queued += 1
    return queued


def requeue_download(episode: Episode, message: str) -> None:
    """Download an episode without a usable file again; an uploaded one can only fail."""
    episode.reencode = False
    if is_upload(episode.source_url):
        # Keep the file name: when the file is back, reconcile_media makes it ready again.
        episode.status = "failed"
        episode.error = UPLOAD_MISSING
        return
    episode.status = "pending"
    episode.filename = None
    episode.size_bytes = None
    episode.duration_seconds = None
    episode.bitrate_kbps = None
    episode.channels = None
    episode.attempts = 0
    episode.next_attempt_at = None
    episode.needed_bytes = None
    episode.error = message


def reencode_episode(episode_id: int) -> bool:
    """Convert one ready episode to the current format; re-download if its file is unusable."""
    settings = get_settings()
    with SessionLocal() as db:
        episode = db.get(Episode, episode_id)
        if episode is None or episode.status != "ready" or not episode.reencode:
            return False
        station = db.get(Station, episode.station_id)
        if station is None or station.is_mix:
            episode.reencode = False
            db.commit()
            return False
        filename = episode.filename or f"{episode_id:06d}.mp3"
        source = settings.media_dir / str(episode.station_id) / filename
        if not source.is_file() or source.stat().st_size == 0:
            requeue_download(episode, "media file was missing; downloading again")
            db.commit()
            return False
        audio_format = appsettings.audio_format(db)
        station_id = episode.station_id
        episode_title = episode.title
        station_title = station.title or station.slug
        episode_date = (
            f"{episode.published_at:%Y-%m-%d}" if episode.published_at is not None else ""
        )

    dst_tmp = settings.tmp_dir / f"{uuid.uuid4().hex}.mp3"
    final_dir = settings.media_dir / str(station_id)
    final_path = final_dir / filename
    activity.transcode_started(episode_id, episode_title, station_title)
    try:
        _transcode(
            source,
            dst_tmp,
            settings,
            audio_format=audio_format,
            title=episode_title,
            artist=station_title,
            album=station_title,
            date=episode_date,
        )
        if not dst_tmp.is_file() or dst_tmp.stat().st_size == 0:
            raise RuntimeError("converted file is empty")
        duration = _probe_duration(dst_tmp, settings, audio_format)
        with SessionLocal() as db:
            episode = db.get(Episode, episode_id)
            if episode is None or episode.status != "ready" or db.get(Station, station_id) is None:
                return False
            final_dir.mkdir(parents=True, exist_ok=True)
            os.replace(dst_tmp, final_path)
            size = final_path.stat().st_size
            episode.filename = filename
            episode.size_bytes = size
            episode.duration_seconds = duration
            episode.bitrate_kbps = audio_format.bitrate_kbps
            episode.channels = audio_format.channels
            episode.reencode = False
            episode.error = ""
            db.commit()
        log.info(
            "episode %s converted (%s, %.1f s, %d bytes)",
            episode_id,
            audio_format.bitrate,
            duration,
            size,
        )
        return True
    except StorageLowError as exc:
        log.warning("converting episode %s paused: %s", episode_id, exc)
        return False
    except Exception as exc:
        log.warning("converting episode %s failed: %s", episode_id, exc)
        with SessionLocal() as db:
            episode = db.get(Episode, episode_id)
            if episode is not None and episode.status == "ready":
                # A fault of the system (disk, timeout) says nothing about the file, and an
                # uploaded file is the only copy: the old format still plays.
                if isinstance(exc, OSError) or is_upload(episode.source_url):
                    episode.reencode = False
                else:
                    requeue_download(episode, "converting failed; downloading again")
                db.commit()
        events.record(
            "reencode_failed",
            "warn",
            title=episode_title,
            station=station_title,
            message=str(exc)[:300],
        )
        return False
    finally:
        activity.download_finished()
        dst_tmp.unlink(missing_ok=True)


def process_reencode(settings: Settings | None = None, limit: int = 1) -> int:
    """Re-encode up to ``limit`` queued ready episodes. Returns the count tried."""
    settings = settings or get_settings()
    processed = 0
    while processed < limit:
        if storage_low(settings):
            log_storage_state(storage_info(settings), settings)
            break
        info = storage_info(settings)
        room = info.free_bytes - reserve_bytes(info)
        with SessionLocal() as db:
            bytes_per_second = appsettings.audio_format(db).bytes_per_second
            # The old and the new file exist at the same time for a moment.
            episode_id = next(
                (
                    episode.id
                    for episode in db.scalars(
                        select(Episode)
                        .where(Episode.reencode.is_(True), Episode.status == "ready")
                        .order_by(Episode.id)
                    )
                    if (episode.duration_seconds or 0) * bytes_per_second <= room
                ),
                None,
            )
        if episode_id is None:
            break
        reencode_episode(episode_id)
        with SessionLocal() as db:
            episode = db.get(Episode, episode_id)
            if episode is not None and episode.status == "ready" and episode.reencode:
                break  # no storage: wait for the next tick instead of starting again at once
        processed += 1
    return processed


def disk_free_mb(settings: Settings | None = None) -> int:
    return storage_info(settings).free_mb


def _episode_age(episode: Episode) -> datetime:
    value = episode.published_at or episode.created_at
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


def _plan_room(
    db: Session, shortfall: int, station_id: int | None, newer_than: datetime | None
) -> tuple[list[Episode], int]:
    """Choose the episodes to delete for ``shortfall`` bytes. Returns (episodes, bytes).

    Rules of ADR 0033: only feed stations with the switch on give episodes; a station keeps
    its newest ``MIN_KEPT_EPISODES``; only older episodes make room for a newer one. The
    station that needs the room gives first, then always the one that uses the most storage.
    """
    from . import playback  # playback imports this module

    # An open file frees no storage, and listeners would lose the place in the round.
    playing = playback.playing_ids(activity.stations_heard_for(0))
    groups: dict[int, list[Episode]] = {}
    for episode in db.scalars(
        select(Episode)
        .join(Station, Station.id == Episode.station_id)
        .where(
            Episode.status == "ready",
            Episode.filename.is_not(None),
            Station.is_mix.is_(False),
            Station.feed_url != "",
            Station.prune_on_low_storage.is_(True),
        )
    ):
        groups.setdefault(episode.station_id, []).append(episode)
    used: dict[int, int] = {}
    for key, episodes in groups.items():
        used[key] = sum(episode.size_bytes or 0 for episode in episodes)
        episodes.sort(key=lambda episode: (_episode_age(episode), episode.id))
        groups[key] = [
            episode
            for episode in episodes[:-MIN_KEPT_EPISODES]
            if episode.id not in playing
            and (newer_than is None or _episode_age(episode) < newer_than)
        ]
    chosen: list[Episode] = []
    freed = 0
    while freed < shortfall:
        givers = [key for key, episodes in groups.items() if episodes]
        if not givers:
            break
        key = max(givers, key=lambda key: (key == station_id, used[key], -key))
        episode = groups[key].pop(0)
        size = episode.size_bytes or 0
        used[key] -= size
        freed += size
        chosen.append(episode)
    return chosen, freed


def downloads_blocked(info: StorageInfo | None = None) -> bool:
    """True when storage is low and deleting old episodes cannot make enough room."""
    info = info or storage_info()
    if not info.low:
        return False
    shortfall = reserve_bytes(info) - info.free_bytes
    with SessionLocal() as db:
        episode = db.scalar(_pending_query(due_only=False))
        age = _episode_age(episode) if episode is not None else None
        station_id = episode.station_id if episode is not None else None
        return _plan_room(db, shortfall, station_id, age)[1] < shortfall


_room_lock = threading.Lock()


def stream_cache_room(db: Session | None = None) -> int:
    """Bytes that stay free for the stream cache (ADR 0034); 0 while it is off."""
    if db is None:
        with SessionLocal() as own:
            return stream_cache_room(own)
    if not appsettings.get_bool(db, "stream_missing", False):
        return 0
    return max(0, appsettings.get_int(db, "stream_cache_mb", 500) * 1048576 - cached_bytes(db))


def cached_bytes(db: Session) -> int:
    query = select(func.coalesce(func.sum(Episode.size_bytes), 0))
    return int(db.scalar(query.where(Episode.cached_at.is_not(None))) or 0)


def stream_candidates(db: Session, station_id: int) -> list[int]:
    """Episodes that are missing only because of the storage; the longest wait comes first."""
    station = db.get(Station, station_id)
    if station is None:
        return []
    query = (
        select(Episode.id)
        .join(Station, Station.id == Episode.station_id)
        .where(
            Station.enabled.is_(True),
            Station.is_mix.is_(False),
            Station.feed_url != "",
            Episode.cached_at.is_(None),
            (Episode.status == "deleted")
            | ((Episode.status == "pending") & Episode.error.startswith(STORAGE_ERROR)),
        )
        .order_by(Episode.streamed_at.asc().nulls_first(), func.random())
    )
    if not station.is_mix:
        query = query.where(Episode.station_id == station_id)
    return list(db.scalars(query))


def drop_cached(episode: Episode) -> None:
    """Take an episode out of the stream cache. The caller deletes the file after commit."""
    episode.cached_at = None
    episode.filename = None
    episode.size_bytes = None
    episode.duration_seconds = None
    episode.bitrate_kbps = None
    episode.channels = None


def make_room(
    needed: int, station_id: int, newer_than: datetime, *, for_cache: bool = False
) -> bool:
    """Make sure that ``needed`` bytes fit above the reserve; delete old episodes if allowed.

    Deletes nothing when that cannot free enough (ADR 0016). The rows stay with the status
    "deleted": the feed still lists the episodes, and a refresh must not download them again.
    """
    settings = get_settings()
    with _room_lock:
        info = storage_info(settings)
        below_reserve = reserve_bytes(info) - info.free_bytes
        if needed and not for_cache:
            # Stored episodes must not take the room of the stream cache.
            needed += stream_cache_room()
        shortfall = reserve_bytes(info) + needed - info.free_bytes
        if shortfall <= 0:
            return True
        paths: list[Path] = []
        sources: Counter[str] = Counter()
        with SessionLocal() as db:
            episodes, freed = _plan_room(db, shortfall, station_id, newer_than)
            if freed < shortfall:
                if info.low and episodes and freed < below_reserve:
                    _report_insufficient(freed, shortfall)
                return False
            station = db.get(Station, station_id)
            title = station.title if station is not None else ""
            for episode in episodes:
                path = episode_path(episode, settings)
                if path is not None:
                    paths.append(path)
                sources[episode.station.title] += 1
                episode.station.auto_deleted += 1
                _mark_deleted(episode)
            appsettings.set_setting(db, "storage_pruned_at", utcnow().isoformat())
            appsettings.set_setting(db, "storage_pruned_count", str(len(episodes)))
            db.commit()
        for path in paths:
            path.unlink(missing_ok=True)
    listing = ", ".join(f"{name} ({count})" for name, count in sources.items())
    log.info("storage: deleted %d old episode(s) for %s: %s", len(episodes), title, listing)
    notify.notify_disruption(
        "storage_pruned",
        f"Low storage, deleted {len(episodes)} old episode(s) for "
        f"{'the stream cache' if for_cache else 'a new episode'} of {title}: {listing}.",
    )
    events.record("storage_pruned", "info", n=len(episodes), station=title, sources=listing)
    return True


def _mark_deleted(episode: Episode) -> None:
    episode.status = "deleted"
    episode.filename = None
    episode.size_bytes = None
    episode.reencode = False
    episode.error = ""
    episode.attempts = 0
    episode.next_attempt_at = None
    episode.needed_bytes = None


def _report_insufficient(freed: int, shortfall: int) -> None:
    """Something else uses the space (backups, other files): tell the operator once."""
    notify.condition_started(
        STORAGE_CONDITION,
        "Storage low, and deleting old episodes cannot free enough space. "
        "Downloads are paused. Free space on the disk (for example old backups).",
    )
    if _storage_state() == "insufficient":
        return
    _set_storage_state("insufficient")
    log.warning(
        "storage low: deleting all eligible episodes would free %d MB of %d MB needed; "
        "no episodes deleted",
        freed // 1048576,
        shortfall // 1048576,
    )
    events.record("storage_prune_insufficient", "warn")


def _superseded(db: Session, episode: Episode) -> bool:
    """True when a station that gives up old episodes already has enough newer ones."""
    if is_upload(episode.source_url) or not episode.station.prune_on_low_storage:
        return False
    age = _episode_age(episode)
    newer = sum(
        1
        for other in episode.station.episodes
        if other.status == "ready" and _episode_age(other) > age
    )
    return newer >= MIN_KEPT_EPISODES


def _pending_query(*, due_only: bool = True):
    """The next episode to download: uploaded files first, then the newest."""
    query = (
        select(Episode)
        .join(Station, Station.id == Episode.station_id)
        .where(
            Episode.status == "pending",
            Station.enabled.is_(True),
            Station.is_mix.is_(False),
            Episode.cached_at.is_(None),
        )
        .order_by(
            # Uploaded files need no download: convert them first.
            Episode.source_url.startswith(UPLOAD_PREFIX).desc(),
            func.coalesce(Episode.published_at, Episode.created_at).desc(),
            Episode.id.desc(),
        )
        .limit(1)
    )
    if due_only:
        query = query.where(
            (Episode.next_attempt_at.is_(None)) | (Episode.next_attempt_at <= utcnow())
        )
    return query


def _mark_waiting_for_storage(settings: Settings) -> None:
    with SessionLocal() as db:
        for episode in db.scalars(
            select(Episode).where(
                Episode.status == "pending", Episode.error == "", Episode.attempts == 0
            )
        ):
            if not is_upload(episode.source_url):
                episode.error = storage_error_message(settings)
        db.commit()


def process_pending(settings: Settings | None = None, limit: int = 3) -> int:
    """Download up to ``limit`` pending episodes of enabled stations. Returns the count."""
    settings = settings or get_settings()
    processed = 0
    while processed < limit:
        with SessionLocal() as db:
            episode = db.scalar(_pending_query())
            if episode is None:
                break
            episode_id, station_id = episode.id, episode.station_id
            age = _episode_age(episode)
            needed = episode.needed_bytes or 0
        info = storage_info(settings)
        if info.low or needed:
            # Without a request to the server: a known size is checked here first.
            fits = make_room(needed, station_id, age)
            info = storage_info(settings)
            if not fits and needed and not downloads_blocked(info):
                with SessionLocal() as db:
                    episode = db.get(Episode, episode_id)
                    if episode is not None and episode.status == "pending":
                        _wait_for_room(db, episode, needed)
                        db.commit()
                continue
            log_storage_state(info, settings)
            if info.low:
                notify.condition_started(
                    STORAGE_CONDITION,
                    f"Storage low ({info.free_mb} MB / "
                    f"{info.free_percent:.1f}% free, reserve {info.min_free_mb} MB); "
                    "downloads paused.",
                )
                _mark_waiting_for_storage(settings)
                break
        download_episode(int(episode_id))
        processed += 1
    return processed


def episode_path(episode: Episode, settings: Settings | None = None) -> Path | None:
    settings = settings or get_settings()
    if not episode.filename:
        return None
    return settings.media_dir / str(episode.station_id) / episode.filename


def remove_station_media(station_id: int, settings: Settings | None = None) -> None:
    """Delete the media folder of a station. Call only after the database commit."""
    settings = settings or get_settings()
    folder = settings.media_dir / str(station_id)
    if folder.exists():
        shutil.rmtree(folder, ignore_errors=True)


def _set_aside(path: Path, settings: Settings) -> None:
    """Move a file that can be an upload out of the way; it can be the only copy (ADR 0036)."""
    target = settings.media_dir / UNASSIGNED / path.parent.name / path.name
    if target.exists():
        target = target.with_name(f"{uuid.uuid4().hex[:8]}-{path.name}")
    target.parent.mkdir(parents=True, exist_ok=True)
    os.replace(path, target)
    os.utime(target)  # the time until it is deleted starts now
    log.warning("media file without an episode moved to %s", target)


def reconcile_media(settings: Settings | None = None) -> tuple[int, int]:
    """Match media files and database at worker start (ADR 0024).

    Backups do not contain media, so after a restore the database and data/media can differ:
    a ready episode without its file is queued for a new download, and a media file
    that no episode refers to is deleted. Only files of feed stations are deleted: others can
    be uploads and go to data/media/unassigned. Returns (requeued, deleted files).
    Run it only while no download or conversion runs.
    """
    settings = settings or get_settings()
    settings.ensure_dirs()
    requeued = 0
    with SessionLocal() as db:
        station_ids = {str(sid) for sid in db.scalars(select(Station.id))}
        known: set[tuple[str, str]] = set()
        waiting = {
            upload_path(episode.station_id, episode.source_url, settings)
            for episode in db.scalars(
                select(Episode).where(
                    Episode.status.in_(("pending", "downloading", "failed")),
                    Episode.source_url.startswith(UPLOAD_PREFIX),
                )
            )
        }
        for episode in db.scalars(select(Episode).where(Episode.filename.is_not(None))):
            path = episode_path(episode, settings)
            if (
                episode.status == "failed"
                and is_upload(episode.source_url)
                and path is not None
                and path.is_file()
            ):
                episode.status = "ready"
                episode.error = ""
            if episode.status == "ready" and (path is None or not path.is_file()):
                requeue_download(episode, "media file was missing; downloading again")
                requeued += 1
                if not episode.filename:
                    continue
            if episode.cached_at is not None and (path is None or not path.is_file()):
                drop_cached(episode)
                continue
            known.add((str(episode.station_id), episode.filename or ""))
        feed_stations = {
            str(sid) for sid in db.scalars(select(Station.id).where(Station.feed_url != ""))
        }
        db.commit()
    deleted = 0
    for folder in settings.media_dir.iterdir():
        if not folder.is_dir() or not folder.name.isdigit():
            continue
        for path in [*folder.glob("*.mp3"), *folder.glob("*.upload")]:
            if not path.is_file() or path in waiting or (folder.name, path.name) in known:
                continue
            if folder.name in feed_stations:
                path.unlink(missing_ok=True)
                deleted += 1
            else:
                _set_aside(path, settings)
        if folder.name not in station_ids and not any(folder.iterdir()):
            folder.rmdir()
    if requeued or deleted:
        log.info(
            "media check: %d episodes without file queued for download, %d unused files deleted",
            requeued,
            deleted,
        )
    return requeued, deleted


def cleanup_temp(settings: Settings | None = None) -> None:
    settings = settings or get_settings()
    settings.ensure_dirs()
    for path in settings.tmp_dir.iterdir():
        if path.is_file():
            path.unlink(missing_ok=True)
