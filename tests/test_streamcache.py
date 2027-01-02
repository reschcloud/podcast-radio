# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

"""Missing episodes load only while somebody listens (ADR 0034)."""

from __future__ import annotations

import asyncio
import json
from datetime import timedelta

import pytest
from sqlalchemy import select

from app import activity, appsettings, feeds, playback, streamcache
from app.config import get_settings
from app.db import SessionLocal
from app.models import Episode, Station, StationState, utcnow
from tests.test_web import _login, _settings_form

MB = 1048576


@pytest.fixture
def station(isolated, monkeypatch):
    """Two stored episodes of 100 s, two that did not fit, and one that failed."""
    settings = get_settings()
    settings.ensure_dirs()
    activity._listening.clear()
    streamcache._retry_at.clear()
    streamcache._skip_until.clear()
    info = feeds.StorageInfo(100000 * MB, 0, 60000 * MB, 60000, 60.0, 500, False)
    monkeypatch.setattr(feeds, "storage_info", lambda settings=None: info)
    fetched: list[str] = []

    def fetch(url, src, settings, *, client, download_limit_kbps, room_for, max_bytes):
        if not room_for(2 * 800):
            raise feeds.StorageLowError("storage low")
        fetched.append(url.rsplit("/", 1)[-1])
        src.write_bytes(b"s" * 800)

    monkeypatch.setattr(feeds, "_fetch_source", fetch)
    monkeypatch.setattr(
        feeds, "_transcode", lambda source, target, *a, **k: target.write_bytes(b"m" * 800)
    )
    monkeypatch.setattr(feeds, "_probe_duration", lambda *a, **k: 100.0)
    with SessionLocal() as db:
        row = Station(slug="x", title="X", feed_url="https://example.org/x.xml")
        db.add(row)
        db.flush()
        folder = settings.media_dir / str(row.id)
        folder.mkdir(parents=True)
        for name, status, error in (
            ("a", "ready", ""),
            ("b", "ready", ""),
            ("gone", "deleted", ""),
            ("waiting", "pending", "storage low (less than 500 MB)"),
            ("broken", "failed", "HTTP 404"),
            ("new", "pending", ""),
        ):
            episode = Episode(
                station_id=row.id,
                guid=name,
                title=name,
                source_url=f"https://example.org/{name}",
                status=status,
                error=error,
            )
            if status == "ready":
                (folder / f"{name}.mp3").write_bytes(name.encode() * 800)
                episode.filename = f"{name}.mp3"
                episode.size_bytes = 800
                episode.duration_seconds = 100.0
            db.add(episode)
        appsettings.set_bool(db, "stream_missing", True)
        appsettings.set_setting(db, "prebuffer_seconds", "5")
        db.commit()
        yield row.id, fetched
    activity._listening.clear()


def _listen(station_id: int, seconds: float = 120.0) -> None:
    activity.listener_joined(station_id)
    activity._listening[station_id][1] -= seconds


def _advance(station_id: int, seconds: float) -> None:
    with SessionLocal() as db:
        state = db.get(StationState, station_id)
        state.started_at = playback.as_utc(state.started_at) - timedelta(seconds=seconds)
        db.commit()


def _names(station_id: int) -> list[str]:
    with SessionLocal() as db:
        state = db.get(StationState, station_id)
        items = json.loads(state.playlist_json)["items"]
        return [db.get(Episode, item).title for item in items]


def _cached() -> set[str]:
    with SessionLocal() as db:
        return set(db.scalars(select(Episode.title).where(Episode.cached_at.is_not(None))))


def test_nothing_loads_without_listeners_or_when_off(station):
    station_id, fetched = station
    assert streamcache.run() == 0
    _listen(station_id, seconds=10)
    assert streamcache.run() == 0
    activity._listening[station_id][1] -= 120
    with SessionLocal() as db:
        appsettings.set_bool(db, "stream_missing", False)
        db.commit()
    assert streamcache.run() == 0
    with SessionLocal() as db:
        appsettings.set_bool(db, "stream_missing", True)
        db.commit()
    activity.listener_left(station_id)
    assert streamcache.run() == 0
    assert fetched == []


def test_one_episode_ahead_then_deleted_after_playing(station):
    station_id, fetched = station
    _listen(station_id)
    assert streamcache.run() == 1
    first = fetched[0]
    assert first in ("gone", "waiting")
    # It plays right after the current episode, and only one is loaded ahead.
    assert _names(station_id)[1] == first
    assert streamcache.run() == 0
    assert _cached() == {first}

    with SessionLocal() as db:
        episode = db.scalar(select(Episode).where(Episode.title == first))
        status, path = episode.status, feeds.episode_path(episode)
        assert status in ("deleted", "pending") and path.exists()
        # The normal shuffle and downloads leave it alone.
        assert episode.id not in playback.ready_ids(db, station_id)
    _advance(station_id, 100)
    assert playback.current_episode_title(station_id) == first
    feeds.reconcile_media()
    assert path.exists()

    activity.listener_left(station_id)
    _advance(station_id, 250)
    streamcache.run()
    assert _cached() == set() and not path.exists()
    with SessionLocal() as db:
        assert db.scalar(select(Episode.status).where(Episode.title == first)) == status
    assert len(fetched) == 1


def test_all_missing_episodes_take_turns(station):
    station_id, fetched = station
    _listen(station_id)
    for _ in range(12):
        streamcache.run()
        _advance(station_id, 100)
    assert set(fetched[:2]) == {"gone", "waiting"}
    assert set(fetched) == {"gone", "waiting"}
    assert 3 <= len(fetched) <= 8


@pytest.mark.parametrize(
    ("history", "missing", "stored", "expected"),
    [
        ([], 1, 3, True),
        ([False], 0, 3, False),
        ([True, False, False], 1, 3, False),
        ([True, False, False, False], 1, 3, True),
        ([False, True], 9, 3, True),
        ([True, True, True], 9, 3, False),
    ],
)
def test_balance_of_stored_and_missing(history, missing, stored, expected):
    assert streamcache.missing_is_next(history, missing, stored) is expected


def test_failed_download_waits_and_stored_episodes_play_on(station, monkeypatch):
    station_id, _ = station
    calls = []

    def fail(*args, **kwargs):
        calls.append(1)
        raise RuntimeError("no network")

    monkeypatch.setattr(feeds, "_fetch_source", fail)
    _listen(station_id)
    assert streamcache.run() == 0
    assert streamcache.run() == 0
    assert len(calls) == 1
    assert set(_names(station_id)) == {"a", "b"}


def test_cache_limit_and_room_for_normal_downloads(station, monkeypatch):
    station_id, fetched = station
    with SessionLocal() as db:
        appsettings.set_setting(db, "stream_cache_mb", "100")
        db.commit()
    # 50 MB above the reserve: normal downloads leave it to the cache.
    info = feeds.StorageInfo(1000 * MB, 0, 250 * MB, 250, 25.0, 100, False)
    monkeypatch.setattr(feeds, "storage_info", lambda settings=None: info)
    assert not feeds.make_room(1000, station_id, utcnow())
    _listen(station_id)
    assert streamcache.run() == 1
    with SessionLocal() as db:
        appsettings.set_setting(db, "stream_cache_mb", "0")
        db.commit()
    assert feeds.stream_cache_room() == 0


def test_running_stream_plays_the_inserted_episode(station, monkeypatch):
    station_id, _ = station

    async def no_wait(seconds):
        return None

    monkeypatch.setattr(playback.asyncio, "sleep", no_wait)
    _listen(station_id)

    async def listen() -> bytes:
        data = b""
        stream = playback.iter_stream(station_id)
        async for chunk in stream:
            if not data:
                # The stream already runs when the episode arrives.
                assert await asyncio.to_thread(streamcache.run) == 1
            data += chunk
            if b"m" in data:
                await stream.aclose()
                break
        return data

    data = asyncio.run(listen())
    # Exactly one stored episode (800 or 800 bytes of a/b), then the loaded one.
    assert set(data[:-1].split(b"m")[0]) in ({ord("a")}, {ord("b")})


def test_settings_and_station_page(client, station):
    station_id, _ = station
    _login(client)
    page = client.get("/admin/settings").text
    assert 'name="stream_missing" value="1" checked' in page
    form = _settings_form(client, stream_missing="1", stream_cache_mb="50")
    client.post("/admin/settings", data=form)
    with SessionLocal() as db:
        assert appsettings.get_int(db, "stream_cache_mb", 0) == 500
    client.post("/admin/settings", data={**form, "stream_cache_mb": "800"})
    with SessionLocal() as db:
        assert appsettings.get_int(db, "stream_cache_mb", 0) == 800
    detail = client.get(f"/admin/stations/{station_id}").text
    assert detail.count("Loads while somebody listens.") == 2


def test_cache_deletes_only_older_episodes(station, monkeypatch):
    station_id, _ = station
    ages = []
    monkeypatch.setattr(
        feeds, "make_room", lambda size, sid, newer_than, **k: bool(ages.append(newer_than))
    )
    _listen(station_id)
    assert streamcache.run() == 0
    with SessionLocal() as db:
        created = {
            feeds._episode_age(e)
            for e in db.scalars(select(Episode).where(Episode.title.in_(("gone", "waiting"))))
        }
    assert ages and set(ages) <= created


def test_episode_that_cannot_load_is_skipped_for_hours(station, monkeypatch):
    station_id, _ = station
    calls = []

    def fail(url, *args, **kwargs):
        calls.append(url)
        raise feeds.StorageLowError("too large")

    monkeypatch.setattr(feeds, "_fetch_source", fail)
    _listen(station_id)
    for _ in range(10):
        streamcache._retry_at.clear()
        streamcache.run()
    assert len(calls) == len(set(calls)) == 2


def test_deleted_live_episode_keeps_the_round(station):
    station_id, _ = station
    live = playback.resolve_live(station_id)
    following = live.playlist[1]
    with SessionLocal() as db:
        db.get(Episode, live.episode_id).status = "deleted"
        db.commit()
    after = playback.resolve_live(station_id)
    assert after.base == live.base and after.episode_id == following
    assert after.offset_seconds < 1


def test_insert_ignores_the_time_of_deleted_entries(station):
    station_id, _ = station
    with SessionLocal() as db:
        ids = {e.title: e.id for e in db.scalars(select(Episode))}
        state = db.get(StationState, station_id) or StationState(station_id=station_id)
        db.add(state)
        # Live ends in 10 s; the next entry was deleted but still has its length.
        db.get(Episode, ids["gone"]).duration_seconds = 100.0
        order = [ids["a"], ids["gone"], ids["b"], ids["a"]]
        state.playlist_json = json.dumps({"base": 0, "items": order})
        state.position = 0
        state.started_at = utcnow() - timedelta(seconds=90)
        db.commit()
    assert playback.insert_next(station_id, ids["waiting"])
    # Streams (prebuffer 5 s + margin 15 s) already send "b".
    assert _names(station_id).index("waiting") == 3
