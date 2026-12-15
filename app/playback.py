# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

"""Radio playback: one live timeline per station, served with an initial burst buffer.

Each station has a persistent shuffled playlist and an anchor time. All listeners hear
the same live position; a listener can join at any time. The HTTP stream sends the next
``PODCAST_RADIO_PREBUFFER_SECONDS`` of audio immediately and then continues in real time,
so a short network outage is absorbed by the browser's audio buffer. When the connection
breaks, the player reconnects at the current live position.
"""

from __future__ import annotations

import json
import logging
import random
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import appsettings
from .config import Settings, get_settings
from .db import SessionLocal
from .models import Episode, Station, StationState, utcnow

log = logging.getLogger(__name__)

_locks: dict[int, threading.Lock] = {}
_locks_guard = threading.Lock()


def _lock_for(station_id: int) -> threading.Lock:
    with _locks_guard:
        lock = _locks.get(station_id)
        if lock is None:
            lock = threading.Lock()
            _locks[station_id] = lock
        return lock


def as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


@dataclass(frozen=True)
class LivePosition:
    episode_id: int
    offset_seconds: float
    playlist: list[int]
    position: int


def ready_ids(db: Session, station_id: int) -> list[int]:
    station = db.get(Station, station_id)
    if station is not None and station.is_mix:
        return list(
            db.scalars(
                select(Episode.id)
                .join(Station, Station.id == Episode.station_id)
                .where(
                    Station.is_mix.is_(False),
                    Station.enabled.is_(True),
                    Episode.status == "ready",
                    Episode.filename.is_not(None),
                )
                .order_by(Episode.id)
            ).all()
        )
    return list(
        db.scalars(
            select(Episode.id)
            .where(
                Episode.station_id == station_id,
                Episode.status == "ready",
                Episode.filename.is_not(None),
            )
            .order_by(Episode.id)
        ).all()
    )


def _load_playlist(state: StationState) -> list[int]:
    try:
        raw = json.loads(state.playlist_json or "[]")
        if isinstance(raw, list):
            return [int(item) for item in raw]
    except (ValueError, TypeError):
        pass
    return []


def _episode_duration(db: Session, episode_id: int, settings: Settings) -> float:
    episode = db.get(Episode, episode_id)
    if episode is None:
        return 0.0
    if episode.duration_seconds and episode.duration_seconds > 0:
        return float(episode.duration_seconds)
    if episode.size_bytes:
        return max(0.1, episode.size_bytes / settings.bytes_per_second)
    return 0.0


def _extend_playlist(db: Session, station_id: int, playlist: list[int]) -> list[int]:
    ready = ready_ids(db, station_id)
    if not ready:
        return playlist
    last = playlist[-1] if playlist else None
    candidates = [eid for eid in ready if eid != last]
    if not candidates:
        candidates = ready
    random.shuffle(candidates)
    playlist.extend(candidates)
    return playlist


def _init_state(db: Session, state: StationState, station_id: int, now: datetime) -> None:
    ready = ready_ids(db, station_id)
    random.shuffle(ready)
    state.playlist_json = json.dumps(ready)
    state.position = 0
    state.started_at = now if ready else None
    state.updated_at = now


def resolve_live(station_id: int, now: datetime | None = None) -> LivePosition | None:
    """Advance the station to ``now`` and return the current episode and live offset."""
    settings = get_settings()
    now = as_utc(now) or utcnow()
    with _lock_for(station_id):
        with SessionLocal() as db:
            station = db.get(Station, station_id)
            if station is None:
                return None
            state = db.get(StationState, station_id)
            if state is None:
                state = StationState(
                    station_id=station_id, playlist_json="[]", position=0, started_at=None
                )
                db.add(state)
                db.flush()
            ready = set(ready_ids(db, station_id))
            if not ready:
                state.playlist_json = "[]"
                state.position = 0
                state.started_at = now
                state.updated_at = now
                db.commit()
                return None
            playlist = _load_playlist(state)
            if (
                not playlist
                or state.position < 0
                or state.position >= len(playlist)
                or playlist[state.position] not in ready
            ):
                _init_state(db, state, station_id, now)
                playlist = _load_playlist(state)

            started = as_utc(state.started_at) or now
            if started > now + timedelta(seconds=5):
                # The clock moved backwards; restart the current episode cleanly.
                started = now
            elapsed = max(0.0, (now - started).total_seconds())
            loops = 0
            while True:
                current_id = playlist[state.position]
                if current_id not in ready:
                    state.position += 1
                    if state.position >= len(playlist):
                        _extend_playlist(db, station_id, playlist)
                    if state.position >= len(playlist):
                        _init_state(db, state, station_id, now)
                        playlist = _load_playlist(state)
                    continue
                duration = _episode_duration(db, current_id, settings)
                if duration <= 0 or elapsed < duration:
                    break
                elapsed -= duration
                started = started + timedelta(seconds=duration)
                state.position += 1
                loops += 1
                if state.position >= len(playlist):
                    _extend_playlist(db, station_id, playlist)
                if state.position >= len(playlist):
                    _init_state(db, state, station_id, now)
                    playlist = _load_playlist(state)
                    started = now
                    elapsed = 0.0
                    break
                if loops > 500:
                    _init_state(db, state, station_id, now)
                    playlist = _load_playlist(state)
                    started = now
                    elapsed = 0.0
                    break
            state.playlist_json = json.dumps(playlist)
            state.started_at = started
            state.updated_at = utcnow()
            db.commit()
            return LivePosition(
                episode_id=playlist[state.position],
                offset_seconds=elapsed,
                playlist=list(playlist),
                position=state.position,
            )


def extend_playlist(station_id: int) -> list[int] | None:
    """Append another shuffled round of ready episodes and return the playlist."""
    with _lock_for(station_id):
        with SessionLocal() as db:
            state = db.get(StationState, station_id)
            if state is None:
                return None
            playlist = _load_playlist(state)
            _extend_playlist(db, station_id, playlist)
            state.playlist_json = json.dumps(playlist)
            state.updated_at = utcnow()
            db.commit()
            return playlist


def _episode_info(episode_id: int) -> tuple[Path, float, int] | None:
    settings = get_settings()
    with SessionLocal() as db:
        episode = db.get(Episode, episode_id)
        if (
            episode is None
            or episode.status != "ready"
            or not episode.filename
            or episode.size_bytes is None
        ):
            return None
        path = settings.media_dir / str(episode.station_id) / episode.filename
        duration = _episode_duration(db, episode_id, settings)
        return path, duration, episode.size_bytes


def iter_stream(station_id: int, now: datetime | None = None) -> Iterator[bytes]:
    """Yield the endless MP3 stream for a station, starting at the current live position.

    The first ``prebuffer_seconds`` are sent without pacing, the rest is paced in real
    time. MP3 bytes are constant bitrate, so every chunk maps to a known play time.
    """
    settings = get_settings()
    live = resolve_live(station_id, now)
    if live is None:
        return
    playlist = live.playlist
    position = live.position
    offset_seconds = live.offset_seconds
    started = time.monotonic()
    sent_seconds = 0.0
    with SessionLocal() as db:
        prebuffer = float(
            max(0, appsettings.get_int(db, "prebuffer_seconds", settings.prebuffer_seconds))
        )
    chunk_size = 4096

    while True:
        while position >= len(playlist):
            extended = extend_playlist(station_id)
            if not extended or len(extended) <= len(playlist):
                return
            playlist = extended
        episode_id = playlist[position]
        position += 1
        info = _episode_info(episode_id)
        if info is None:
            offset_seconds = 0.0
            continue
        path, duration, size = info
        if duration <= 0 or size <= 0:
            offset_seconds = 0.0
            continue
        start_bytes = int((offset_seconds / duration) * size)
        if start_bytes >= size:
            offset_seconds = 0.0
            continue
        seconds_per_byte = duration / size
        try:
            with path.open("rb") as handle:
                handle.seek(start_bytes)
                while True:
                    chunk = handle.read(chunk_size)
                    if not chunk:
                        break
                    target = started + max(0.0, sent_seconds - prebuffer)
                    delay = target - time.monotonic()
                    if delay > 0:
                        time.sleep(delay)
                    yield chunk
                    sent_seconds += len(chunk) * seconds_per_byte
        except FileNotFoundError:
            log.warning("media file disappeared: %s", path)
        offset_seconds = 0.0
