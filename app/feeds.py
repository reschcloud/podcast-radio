# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

"""Fetch podcast feeds, download new episodes and normalize them to one MP3 format.

All downloaded episodes are transcoded to the configured constant bitrate MP3 so the
stream can concatenate them without re-encoding and byte offsets map linearly to time.
"""

from __future__ import annotations

import calendar
import logging
import os
import shutil
import subprocess
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import feedparser
import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import __version__, appsettings, notify
from .config import Settings, get_settings
from .db import SessionLocal
from .models import Episode, Station, utcnow

log = logging.getLogger(__name__)

USER_AGENT = f"podcast-radio/{__version__}"
MAX_PAGES = 100
MAX_ENTRIES = 5000


class FeedError(Exception):
    pass


MIN_FREE_PERCENT = 20.0


class StorageLowError(RuntimeError):
    """Raised when the free-space reserve would be crossed during a download."""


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


def storage_low(settings: Settings | None = None) -> bool:
    return storage_info(settings).low


def storage_error_message(settings: Settings) -> str:
    return (
        f"storage low (less than {effective_min_free_mb(settings)} MB "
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
        db.delete(episode)
    return paths


def enforce_episode_limits(limit: int | None = None) -> int:
    """Apply the configured episode limit to every normal station; returns deleted count."""
    removed = 0
    with SessionLocal() as db:
        active_limit = episode_limit(db) if limit is None else max(0, limit)
        if active_limit <= 0:
            return 0
        stations = list(db.scalars(select(Station).where(Station.is_mix.is_(False))).all())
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
) -> tuple[httpx.Response, feedparser.FeedParserDict]:
    last: Exception | None = None
    for attempt in range(1, 4):
        try:
            response = client.get(url, timeout=timeout)
            parsed = _parse_page(response.content, url)
            return response, parsed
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
) -> FeedData:
    """Fetch all pages of a feed.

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
        client = httpx.Client(follow_redirects=True, headers=_headers())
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
        client = httpx.Client(follow_redirects=True, headers=_headers())
    try:
        _, parsed = _fetch_page(client, _with_page(feed_url, 1), settings.feed_timeout_seconds, 0.5)
        title = str(parsed.feed.get("title") or "").strip()
        count = sum(1 for raw in parsed.entries if _enclosure_url(raw))
        return FeedPreview(title=title, entry_count=count)
    finally:
        if owns_client:
            client.close()


def refresh_station(station_id: int, *, client: httpx.Client | None = None) -> int:
    """Fetch the station feed and add new episodes as pending. Returns the new count."""
    with SessionLocal() as db:
        station = db.get(Station, station_id)
        if station is None:
            raise FeedError("station does not exist")
        feed_url = station.feed_url
        station_title = station.title
    try:
        feed = fetch_feed(feed_url, client=client)
    except Exception as exc:
        with SessionLocal() as db:
            station = db.get(Station, station_id)
            if station is not None:
                station.last_refresh_at = utcnow()
                station.last_error = str(exc)[:1000]
                db.commit()
        notify.notify_disruption(
            f"feed:{station_id}",
            f"Podcast Radio: feed refresh failed for {station_title}: {str(exc)[:250]}",
        )
        raise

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
        for entry in feed.entries:
            episode = existing.get(entry.guid)
            if episode is None:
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
            elif episode.status in ("pending", "failed"):
                # A changed media URL is worth another try for not-yet-ready episodes.
                if episode.source_url != entry.source_url and episode.status == "failed":
                    episode.status = "pending"
                    episode.error = ""
                episode.source_url = entry.source_url
        if feed.description:
            station.description = feed.description[:2000]
        if feed.image_url:
            station.image_url = feed.image_url[:2000]
        station.last_refresh_at = utcnow()
        station.last_error = ""
        db.flush()
        removed_paths = enforce_station_limit(db, station_id, episode_limit(db))
        db.commit()
    for path in removed_paths:
        path.unlink(missing_ok=True)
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
        "-i",
        str(source),
        "-vn",
        "-map",
        "0:a:0",
        "-c:a",
        "libmp3lame",
        "-b:a",
        settings.bitrate,
        "-ar",
        "44100",
        "-ac",
        str(settings.channels),
        "-id3v2_version",
        "3",
    ]
    for tag, value in (("title", title), ("artist", artist), ("album", album), ("date", date)):
        cleaned = _clean_tag(value)
        if cleaned:
            cmd.extend(["-metadata", f"{tag}={cleaned}"])
    cmd.extend(["-f", "mp3", str(destination)])
    process = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    deadline = time.monotonic() + 1800
    try:
        while process.poll() is None:
            if time.monotonic() > deadline:
                process.kill()
                process.wait()
                raise RuntimeError("ffmpeg timed out")
            if storage_low(settings):
                process.kill()
                process.wait()
                raise StorageLowError(f"{storage_error_message(settings)} during transcoding")
            time.sleep(0.5)
        stderr = process.stderr.read() if process.stderr else ""
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        if process.stderr:
            process.stderr.close()
    if process.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {stderr.strip()[:500]}")


def _probe_duration(path: Path, settings: Settings) -> float:
    ffprobe = shutil.which("ffprobe")
    if ffprobe:
        try:
            result = subprocess.run(
                [
                    ffprobe,
                    "-v",
                    "error",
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
    return max(0.1, path.stat().st_size / settings.bytes_per_second)


def throttled_chunks(response: httpx.Response, max_kbps: int):
    """Yield response chunks, optionally capped to max_kbps (0 = unlimited)."""
    if max_kbps <= 0:
        yield from response.iter_bytes(chunk_size=65536)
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
        yield chunk


def download_episode(episode_id: int, *, client: httpx.Client | None = None) -> bool:
    """Download and transcode one pending episode. Returns True when ready."""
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
        episode_title = episode.title
        episode_date = (
            f"{episode.published_at:%Y-%m-%d}" if episode.published_at is not None else ""
        )
        station_title = station.title or station.slug
        download_limit_kbps = max(0, appsettings.get_int(db, "download_limit_kbps", 0))
        episode.status = "downloading"
        episode.error = ""
        db.commit()

    src = settings.tmp_dir / f"{uuid.uuid4().hex}.source"
    dst_tmp = settings.tmp_dir / f"{uuid.uuid4().hex}.mp3"
    final_dir = settings.media_dir / str(station_id)
    try:
        owns_client = client is None
        if client is None:
            client = httpx.Client(follow_redirects=True, headers=_headers())
        try:
            with client.stream("GET", url, timeout=settings.download_timeout_seconds) as response:
                response.raise_for_status()
                since_check = 0
                with src.open("wb") as handle:
                    for chunk in throttled_chunks(response, download_limit_kbps):
                        handle.write(chunk)
                        since_check += len(chunk)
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
        _transcode(
            src,
            dst_tmp,
            settings,
            title=episode_title,
            artist=station_title,
            album=station_title,
            date=episode_date,
        )
        duration = _probe_duration(dst_tmp, settings)
        final_dir.mkdir(parents=True, exist_ok=True)
        filename = f"{episode_id:06d}.mp3"
        final_path = final_dir / filename
        os.replace(dst_tmp, final_path)
        size = final_path.stat().st_size
        with SessionLocal() as db:
            episode = db.get(Episode, episode_id)
            if episode is None:
                final_path.unlink(missing_ok=True)
                return False
            episode.filename = filename
            episode.status = "ready"
            episode.duration_seconds = duration
            episode.size_bytes = size
            episode.downloaded_at = utcnow()
            episode.error = ""
            db.commit()
        log.info("episode %s ready (%.1f s, %d bytes)", episode_id, duration, size)
        return True
    except Exception as exc:
        log.warning("episode %s failed: %s", episode_id, exc)
        low_space = isinstance(exc, StorageLowError)
        with SessionLocal() as db:
            episode = db.get(Episode, episode_id)
            if episode is not None:
                episode.status = "pending" if low_space else "failed"
                episode.error = str(exc)[:1000]
                db.commit()
        if low_space:
            info = storage_info(settings)
            notify.notify_disruption(
                "storage_low",
                f"Podcast Radio: storage low while downloading {episode_title} "
                f"({info.free_mb} MB / {info.free_percent:.1f}% free, "
                f"reserve {info.min_free_mb} MB).",
            )
        else:
            notify.notify_disruption(
                f"download:{station_id}",
                f"Podcast Radio: download failed for {station_title} – "
                f"{episode_title}: {str(exc)[:200]}",
            )
        return False
    finally:
        src.unlink(missing_ok=True)
        dst_tmp.unlink(missing_ok=True)


def disk_free_mb(settings: Settings | None = None) -> int:
    return storage_info(settings).free_mb


def prune_on_low_storage_enabled(db: Session | None = None) -> bool:
    if db is not None:
        return appsettings.get_bool(db, "prune_on_low_storage", True)
    with SessionLocal() as own:
        return appsettings.get_bool(own, "prune_on_low_storage", True)


def prune_oldest_for_space(settings: Settings | None = None) -> int:
    """Delete the oldest ready episodes of eligible stations until storage is OK again.

    Only runs when the global prune option is on and only stations with
    ``prune_on_low_storage`` enabled are considered. Returns the number of episodes deleted.
    """
    settings = settings or get_settings()
    removed = 0
    while removed < 1000 and storage_low(settings):
        with SessionLocal() as db:
            if not prune_on_low_storage_enabled(db):
                break
            episode = db.scalar(
                select(Episode)
                .join(Station, Station.id == Episode.station_id)
                .where(
                    Episode.status == "ready",
                    Episode.filename.is_not(None),
                    Station.is_mix.is_(False),
                    Station.prune_on_low_storage.is_(True),
                )
                .order_by(Episode.published_at.asc().nulls_first(), Episode.id.asc())
                .limit(1)
            )
            if episode is None:
                break
            episode_id = episode.id
            title = episode.title
            station_id = episode.station_id
            filename = episode.filename
            path = settings.media_dir / str(station_id) / str(filename)
            db.delete(episode)
            db.commit()
        path.unlink(missing_ok=True)
        removed += 1
        log.info(
            "storage low: pruned oldest episode %s (%s) of station %s",
            episode_id,
            title,
            station_id,
        )
    if removed:
        with SessionLocal() as db:
            appsettings.set_setting(db, "storage_pruned_at", utcnow().isoformat())
            appsettings.set_setting(db, "storage_pruned_count", str(removed))
            db.commit()
        notify.notify_disruption(
            "storage_pruned",
            f"Podcast Radio: low storage, removed {removed} oldest episode(s) to free space.",
        )
    return removed


def process_pending(settings: Settings | None = None, limit: int = 3) -> int:
    """Download up to ``limit`` pending episodes of enabled stations. Returns the count."""
    settings = settings or get_settings()
    processed = 0
    while processed < limit:
        with SessionLocal() as db:
            episode_id = db.scalar(
                select(Episode.id)
                .join(Station, Station.id == Episode.station_id)
                .where(
                    Episode.status == "pending",
                    Station.enabled.is_(True),
                    Station.is_mix.is_(False),
                )
                .order_by(Episode.published_at.asc().nulls_last(), Episode.id)
                .limit(1)
            )
        if episode_id is None:
            break
        info = storage_info(settings)
        if info.low:
            if prune_on_low_storage_enabled():
                removed = prune_oldest_for_space(settings)
                if removed:
                    log.info(
                        "storage low: pruned %d oldest episode(s) to make room for downloads",
                        removed,
                    )
                info = storage_info(settings)
            if info.low:
                log.warning(
                    "storage low in %s (%d MB and %.1f%% free; reserve %d MB and %g%%); "
                    "skipping downloads",
                    settings.data_dir,
                    info.free_mb,
                    info.free_percent,
                    info.min_free_mb,
                    MIN_FREE_PERCENT,
                )
                notify.notify_disruption(
                    "storage_low",
                    f"Podcast Radio: storage low ({info.free_mb} MB / "
                    f"{info.free_percent:.1f}% free, reserve {info.min_free_mb} MB); "
                    "downloads paused.",
                )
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
    settings = settings or get_settings()
    folder = settings.media_dir / str(station_id)
    if folder.exists():
        shutil.rmtree(folder, ignore_errors=True)


def cleanup_temp(settings: Settings | None = None) -> None:
    settings = settings or get_settings()
    settings.ensure_dirs()
    for path in settings.tmp_dir.iterdir():
        if path.is_file():
            path.unlink(missing_ok=True)
