# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

"""Radio playback: one live timeline per station, served with an initial burst buffer.

Each station has a persistent shuffled playlist and an anchor time. All listeners hear
the same live position; a listener can join at any time. The HTTP stream sends the next
``PODCAST_RADIO_PREBUFFER_SECONDS`` of audio immediately and then continues in real time,
so a short network outage is absorbed by the browser's audio buffer. When the connection
breaks, the player reconnects at the current live position.

The stored playlist keeps a ``base``: the absolute index of its first entry. Old entries
are trimmed from the front and the base grows, so running streams that count absolute
indices stay valid (ADR 0019).
"""

from __future__ import annotations

import asyncio
import json
import logging
import random
import threading
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from . import appsettings, feeds
from .config import Settings, get_settings
from .db import SessionLocal
from .models import Episode, Station, StationState, utcnow

log = logging.getLogger(__name__)

CHUNK_SIZE = 4096
READ_SIZE = 65536
# Trim the stored playlist when the live position is this far in; keep some history.
TRIM_AFTER = 200
TRIM_KEEP = 20
# Safety on top of the prebuffer when an episode is inserted into the timeline.
INSERT_MARGIN_SECONDS = 15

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
    base: int = 0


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


def cached_ids(db: Session) -> set[int]:
    """Episodes in the stream cache: playable, but never part of a shuffled round."""
    return set(db.scalars(select(Episode.id).where(Episode.cached_at.is_not(None))).all())


def _load_playlist(state: StationState) -> tuple[int, list[int]]:
    """Return (base, entries). Old versions stored a plain list, which means base 0."""
    try:
        raw = json.loads(state.playlist_json or "[]")
        if isinstance(raw, list):
            return 0, [int(item) for item in raw]
        if isinstance(raw, dict):
            return max(0, int(raw.get("base", 0))), [int(item) for item in raw.get("items", [])]
    except (ValueError, TypeError):
        pass
    return 0, []


def _dump_playlist(base: int, playlist: list[int]) -> str:
    return json.dumps({"base": base, "items": playlist})


def _episode_duration(db: Session, episode_id: int, settings: Settings) -> float:
    episode = db.get(Episode, episode_id)
    if episode is None:
        return 0.0
    if episode.duration_seconds and episode.duration_seconds > 0:
        return float(episode.duration_seconds)
    if episode.size_bytes:
        if episode.bitrate_kbps:
            bytes_per_second = episode.bitrate_kbps * 1000 / 8
        else:
            bytes_per_second = appsettings.audio_format(db).bytes_per_second
        return max(0.1, episode.size_bytes / bytes_per_second)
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


def _init_state(
    db: Session, state: StationState, station_id: int, now: datetime, base: int
) -> None:
    ready = ready_ids(db, station_id)
    random.shuffle(ready)
    state.playlist_json = _dump_playlist(base, ready)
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
            base, playlist = _load_playlist(state)
            if ready:
                ready |= cached_ids(db)
            if not ready:
                state.playlist_json = _dump_playlist(base + len(playlist), [])
                state.position = 0
                state.started_at = now
                state.updated_at = now
                db.commit()
                return None

            def restart() -> None:
                nonlocal base, playlist
                _init_state(db, state, station_id, now, base + len(playlist))
                base, playlist = _load_playlist(state)

            if not playlist or state.position < 0 or state.position >= len(playlist):
                restart()
            elif playlist[state.position] not in ready:
                # Only the live episode is gone: go on with the rest of the round.
                rest = range(state.position + 1, len(playlist))
                following = next((i for i in rest if playlist[i] in ready), None)
                if following is None:
                    restart()
                else:
                    state.position = following
                    state.started_at = now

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
                        restart()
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
                if state.position >= len(playlist) or loops > 500:
                    restart()
                    started = now
                    elapsed = 0.0
                    break
            if state.position > TRIM_AFTER:
                cut = state.position - TRIM_KEEP
                playlist = playlist[cut:]
                base += cut
                state.position -= cut
            state.playlist_json = _dump_playlist(base, playlist)
            state.started_at = started
            state.updated_at = utcnow()
            db.commit()
            return LivePosition(
                episode_id=playlist[state.position],
                offset_seconds=elapsed,
                playlist=list(playlist),
                position=state.position,
                base=base,
            )


def _next_free_index(
    db: Session, state: StationState, playlist: list[int], now: datetime, settings: Settings
) -> int:
    """First entry that no running stream has reached; streams are ahead by the prebuffer."""
    horizon = now + timedelta(
        seconds=appsettings.get_int(db, "prebuffer_seconds", settings.prebuffer_seconds)
        + INSERT_MARGIN_SECONDS
    )
    playable = cached_ids(db).union(ready_ids(db, state.station_id))
    end = as_utc(state.started_at) or now
    index = state.position
    while index < len(playlist):
        # Streams skip entries without a file, so these take no time.
        if playlist[index] in playable:
            end += timedelta(seconds=_episode_duration(db, playlist[index], settings))
        index += 1
        if end >= horizon:
            break
    return index


def upcoming(station_id: int) -> tuple[list[int], list[int]] | None:
    """(entries up to the next free place, entries after it) of the live timeline."""
    if resolve_live(station_id) is None:
        return None
    with SessionLocal() as db:
        state = db.get(StationState, station_id)
        if state is None:
            return None
        _, playlist = _load_playlist(state)
        index = _next_free_index(db, state, playlist, utcnow(), get_settings())
        return playlist[:index], playlist[index:]


def insert_next(station_id: int, episode_id: int) -> bool:
    """Put an episode at the next place of the live timeline that no stream has reached."""
    if resolve_live(station_id) is None:
        return False
    with _lock_for(station_id):
        with SessionLocal() as db:
            state = db.get(StationState, station_id)
            if state is None:
                return False
            base, playlist = _load_playlist(state)
            index = _next_free_index(db, state, playlist, utcnow(), get_settings())
            playlist.insert(index, episode_id)
            state.playlist_json = _dump_playlist(base, playlist)
            state.updated_at = utcnow()
            db.commit()
            return True


def playing_ids(station_ids: list[int]) -> set[int]:
    """The live and the next entry of these stations."""
    ids: set[int] = set()
    with SessionLocal() as db:
        for station_id in station_ids:
            state = db.get(StationState, station_id)
            if state is not None:
                playlist = _load_playlist(state)[1]
                ids.update(playlist[max(0, state.position) : state.position + 2])
    return ids


def cached_in_use(cached: set[int]) -> set[int]:
    """Cached episodes that a live timeline still needs (one entry back for slow listeners)."""
    used: set[int] = set()
    with SessionLocal() as db:
        stations = [
            state.station_id
            for state in db.scalars(select(StationState))
            if cached.intersection(_load_playlist(state)[1])
        ]
    for station_id in stations:
        # Without listeners nobody else moves the timeline on.
        live = resolve_live(station_id)
        if live is not None:
            used |= cached.intersection(live.playlist[max(0, live.position - 1) :])
    return used


def stored_playlist(station_id: int) -> tuple[int, list[int]] | None:
    with SessionLocal() as db:
        state = db.get(StationState, station_id)
        return _load_playlist(state) if state is not None else None


def extend_playlist(station_id: int, known_end: int) -> tuple[int, list[int]] | None:
    """Return the stored playlist as (base, entries); extend it if it ends at ``known_end``.

    Only the first stream that reaches the end appends a new shuffled round; the others
    get that round, so the playlist does not grow with the number of listeners.
    """
    with _lock_for(station_id):
        with SessionLocal() as db:
            state = db.get(StationState, station_id)
            if state is None:
                return None
            base, playlist = _load_playlist(state)
            if base + len(playlist) <= known_end:
                _extend_playlist(db, station_id, playlist)
                state.playlist_json = _dump_playlist(base, playlist)
                state.updated_at = utcnow()
                db.commit()
            return base, playlist


def _episode_info(episode_id: int) -> tuple[Path, float, int] | None:
    settings = get_settings()
    with SessionLocal() as db:
        episode = db.get(Episode, episode_id)
        if (
            episode is None
            or (episode.status != "ready" and episode.cached_at is None)
            or not episode.filename
            or episode.size_bytes is None
        ):
            return None
        path = settings.media_dir / str(episode.station_id) / episode.filename
        if not path.is_file():
            if episode.cached_at is not None:
                feeds.drop_cached(episode)
                db.commit()
                return None
            # The file was removed outside the app: download the episode again instead
            # of offering it to every stream.
            log.warning("media file missing, episode %s is downloaded again: %s", episode_id, path)
            feeds.requeue_download(episode, "media file was missing; downloading again")
            db.commit()
            return None
        duration = _episode_duration(db, episode_id, settings)
        return path, duration, episode.size_bytes


def current_episode_title(station_id: int) -> str | None:
    """Title of the episode that is live now (for the player and lock screen)."""
    live = resolve_live(station_id)
    if live is None:
        return None
    with SessionLocal() as db:
        episode = db.get(Episode, live.episode_id)
        return episode.title if episode is not None else None


def _prebuffer_seconds(settings: Settings) -> float:
    with SessionLocal() as db:
        return float(
            max(0, appsettings.get_int(db, "prebuffer_seconds", settings.prebuffer_seconds))
        )


def _open_at(path: Path, start: int):
    handle = path.open("rb")
    handle.seek(start)
    return handle


async def iter_stream(station_id: int, now: datetime | None = None) -> AsyncIterator[bytes]:
    """Yield the endless MP3 stream for a station, starting at the current live position.

    The first ``prebuffer_seconds`` are sent without pacing, the rest is paced in real
    time. MP3 bytes are constant bitrate, so every chunk maps to a known play time.
    Pacing uses ``asyncio.sleep`` and database and file access run in worker threads, so
    a listener does not occupy a thread while it waits (ADR 0019).
    """
    settings = get_settings()
    run = run_in_threadpool
    live = await run(resolve_live, station_id, now)
    if live is None:
        return
    base, playlist = live.base, live.playlist
    index = live.base + live.position
    offset_seconds = live.offset_seconds
    prebuffer = await run(_prebuffer_seconds, settings)
    started = time.monotonic()
    sent_seconds = 0.0
    skipped = 0

    while True:
        if index - base >= len(playlist):
            extended = await run(extend_playlist, station_id, base + len(playlist))
            if extended is None or extended[0] + len(extended[1]) <= index:
                return
            base, playlist = extended
            index = max(index, base)
            continue
        episode_id = playlist[index - base]
        index += 1
        info = await run(_episode_info, episode_id)
        start_bytes = 0
        if info is not None:
            path, duration, size = info
            if duration > 0 and size > 0:
                start_bytes = int((offset_seconds / duration) * size)
        offset_seconds = 0.0
        if info is None or duration <= 0 or size <= 0 or start_bytes >= size:
            skipped += 1
            if skipped > 2 * len(playlist) + 10:
                # Nothing in the playlist can be played; end instead of spinning.
                log.warning("station %s: no playable episode found, stream ends", station_id)
                return
            continue
        seconds_per_byte = duration / size
        try:
            handle = await run(_open_at, path, start_bytes)
        except FileNotFoundError:
            log.warning("media file disappeared: %s", path)
            skipped += 1
            continue
        try:
            while True:
                block = await run(handle.read, READ_SIZE)
                if not block:
                    break
                for pos in range(0, len(block), CHUNK_SIZE):
                    chunk = block[pos : pos + CHUNK_SIZE]
                    target = started + max(0.0, sent_seconds - prebuffer)
                    delay = target - time.monotonic()
                    if delay > 0:
                        await asyncio.sleep(delay)
                    yield chunk
                    skipped = 0
                    sent_seconds += len(chunk) * seconds_per_byte
        finally:
            handle.close()
        # The stream cache inserts episodes into the timeline (ADR 0034): read it again.
        stored = await run(stored_playlist, station_id)
        if stored is not None:
            base, playlist = stored
            index = max(index, base)
