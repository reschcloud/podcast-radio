# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

"""Load missing episodes while somebody listens (ADR 0034).

Episodes that do not fit into the storage still play: the worker downloads one of them ahead
for each station that somebody hears, puts it into the live timeline and deletes the file when
the timeline has passed it. Without listeners nothing is downloaded.
"""

from __future__ import annotations

import logging
import math
import os
import time
import uuid
from pathlib import Path

from . import activity, appsettings, feeds, playback
from .config import Settings, get_settings
from .db import SessionLocal
from .models import Episode, Station, utcnow

log = logging.getLogger(__name__)

# Switching through the stations must not start downloads.
LISTEN_SECONDS = 60.0
# Wait for a station after a failed download; stored episodes play meanwhile.
RETRY_SECONDS = 300.0

# An episode with an error that will not go away soon (too large, HTTP 404) waits longer.
SKIP_SECONDS = 6 * 3600.0

_retry_at: dict[int, float] = {}
_skip_until: dict[int, float] = {}


def enabled() -> bool:
    with SessionLocal() as db:
        return appsettings.get_bool(db, "stream_missing", False)


def run(settings: Settings | None = None) -> int:
    """One pass of the worker: clean up, then load at most one episode per heard station."""
    settings = settings or get_settings()
    clean_up(settings)
    if not enabled():
        return 0
    loaded = 0
    for station_id in activity.stations_heard_for(LISTEN_SECONDS):
        if time.monotonic() < _retry_at.get(station_id, 0.0):
            continue
        episode_id = _choose(station_id)
        if episode_id is None:
            continue
        if _load(episode_id, settings) and playback.insert_next(station_id, episode_id):
            loaded += 1
        else:
            _retry_at[station_id] = time.monotonic() + RETRY_SECONDS
    return loaded


def clean_up(settings: Settings) -> int:
    """Delete cached files that no live timeline needs any more."""
    with SessionLocal() as db:
        cached = playback.cached_ids(db)
    if not cached:
        return 0
    unused = cached - playback.cached_in_use(cached)
    paths: list[Path | None] = []
    with SessionLocal() as db:
        for episode_id in unused:
            episode = db.get(Episode, episode_id)
            if episode is not None and episode.cached_at is not None:
                paths.append(feeds.episode_path(episode, settings))
                feeds.drop_cached(episode)
        db.commit()
    for path in paths:
        if path is not None:
            path.unlink(missing_ok=True)
    return len(paths)


def missing_is_next(history: list[bool], missing: int, stored: int) -> bool:
    """Decide if a missing episode comes next, so that all episodes play about equally often.

    ``history`` holds True for each past entry that was a missing episode, the latest last.
    """
    if missing <= 0 or stored <= 0:
        return False
    if missing >= stored:
        row = math.ceil(missing / stored)
        return not (len(history) >= row and all(history[-row:]))
    return not any(history[-(stored // missing) :])


def _choose(station_id: int) -> int | None:
    timeline = playback.upcoming(station_id)
    if timeline is None:
        return None
    before, after = timeline
    with SessionLocal() as db:
        cached = playback.cached_ids(db)
        if cached.intersection(after):
            return None  # one episode ahead is enough
        now = time.monotonic()
        candidates = [
            episode_id
            for episode_id in feeds.stream_candidates(db, station_id)
            if now >= _skip_until.get(episode_id, 0.0)
        ]
        stored = set(playback.ready_ids(db, station_id))
        history = [episode_id not in stored for episode_id in before]
        missing = len(candidates) + len(cached.intersection(before))
        # Do not repeat an episode that is still in the recent timeline if there is another.
        candidates.sort(key=lambda episode_id: episode_id in before[-len(stored) :])
    if not candidates or not missing_is_next(history, missing, len(stored)):
        return None
    return candidates[0]


def _load(episode_id: int, settings: Settings) -> bool:
    """Download and convert one episode into the cache. Returns True when it can play."""
    with SessionLocal() as db:
        episode = db.get(Episode, episode_id)
        station = db.get(Station, episode.station_id) if episode is not None else None
        if episode is None or station is None:
            return False
        url, title, station_id = episode.source_url, episode.title, station.id
        station_title = station.title
        status, guid = episode.status, episode.guid
        age = feeds._episode_age(episode)
        audio_format = appsettings.audio_format(db)
        limit_kbps = max(0, appsettings.get_int(db, "download_limit_kbps", 0))
        # Also after an error: the other missing episodes come first then.
        episode.streamed_at = utcnow()
        db.commit()
    source = settings.tmp_dir / f"{uuid.uuid4().hex}.source"
    converted = settings.tmp_dir / f"{uuid.uuid4().hex}.mp3"

    def room_for(size: int) -> bool:
        # Only older episodes make room, as for every download (ADR 0033).
        return feeds.make_room(size, station_id, age, for_cache=True)

    def room_for_source(size: int) -> bool:
        # ``size`` is twice the download: the original and the MP3 exist for a moment.
        return size // 2 <= feeds.stream_cache_room() and room_for(size)

    def room_for_mp3(size: int) -> bool:
        return size <= feeds.stream_cache_room() and room_for(size)

    if feeds.storage_low(settings):
        return False  # says nothing about this episode: do not skip it for hours
    activity.download_started(episode_id, title, station_title)
    try:
        feeds._fetch_source(
            url,
            source,
            settings,
            client=None,
            download_limit_kbps=limit_kbps,
            room_for=room_for_source,
            # For servers that do not tell the size.
            max_bytes=feeds.stream_cache_room(),
        )
        feeds._check_mp3_room(source, audio_format, room_for_mp3)
        activity.download_phase("transcode")
        feeds._transcode(
            source,
            converted,
            settings,
            audio_format=audio_format,
            title=title,
            artist=station_title,
            album=station_title,
        )
        size = converted.stat().st_size
        if size > feeds.stream_cache_room():
            raise feeds.StorageLowError("the episode is larger than the stream cache")
        duration = feeds._probe_duration(converted, settings, audio_format)
        with SessionLocal() as db:
            episode = db.get(Episode, episode_id)
            if (
                episode is None
                or episode.guid != guid
                or episode.status != status
                or episode.cached_at is not None
            ):
                return False  # deleted or queued again meanwhile
            filename = f"{episode_id:06d}.mp3"
            folder = settings.media_dir / str(station_id)
            folder.mkdir(parents=True, exist_ok=True)
            os.replace(converted, folder / filename)
            episode.filename = filename
            episode.size_bytes = size
            episode.duration_seconds = duration
            episode.bitrate_kbps = audio_format.bitrate_kbps
            episode.channels = audio_format.channels
            episode.cached_at = utcnow()
            db.commit()
        log.info("episode %s loaded into the stream cache (%d bytes)", episode_id, size)
        return True
    except Exception as exc:
        log.warning("loading episode %s into the stream cache failed: %s", episode_id, exc)
        if not feeds._is_transient(exc):
            _skip_until[episode_id] = time.monotonic() + SKIP_SECONDS
        return False
    finally:
        activity.download_finished()
        source.unlink(missing_ok=True)
        converted.unlink(missing_ok=True)
