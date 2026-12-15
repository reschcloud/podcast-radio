# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

from __future__ import annotations

from datetime import UTC, datetime

import httpx
from sqlalchemy import select

from app import appsettings, feeds, playback
from app.config import get_settings
from app.db import SessionLocal
from app.mix import sync_mix_station
from app.models import Episode, Station


def _rss(entries: list[tuple[str, str, str]], generator: str = "Podcast") -> bytes:
    items = "".join(
        f"<item><title>{title}</title><guid>{guid}</guid>"
        f"<pubDate>{date}</pubDate>"
        f'<enclosure url="https://example.org/{guid}.mp3" type="audio/mpeg"/></item>'
        for guid, title, date in entries
    )
    return (
        '<?xml version="1.0"?><rss version="2.0"><channel>'
        f"<title>Limit Podcast</title><description>Test</description>"
        f"<generator>{generator}</generator>{items}</channel></rss>"
    ).encode()


def _add_ready_episode(
    db, station_id: int, guid: str, published: datetime, payload: bytes, folder
) -> Episode:
    folder.mkdir(parents=True, exist_ok=True)
    filename = f"{guid}.mp3"
    (folder / filename).write_bytes(payload)
    episode = Episode(
        station_id=station_id,
        guid=guid,
        title=guid,
        published_at=published,
        source_url=f"https://example.org/{guid}.mp3",
        filename=filename,
        status="ready",
        duration_seconds=10.0,
        size_bytes=len(payload),
    )
    db.add(episode)
    db.flush()
    return episode


def test_episode_limit_applies_on_refresh_and_prunes_files(isolated):
    settings = get_settings()
    with SessionLocal() as db:
        station = Station(slug="limit", title="Limit", feed_url="https://example.org/feed.xml")
        db.add(station)
        db.commit()
        station_id = station.id

    entries = [
        ("old", "Old", "Mon, 01 Jan 2024 10:00:00 GMT"),
        ("mid", "Mid", "Tue, 02 Jan 2024 10:00:00 GMT"),
        ("new", "New", "Wed, 03 Jan 2024 10:00:00 GMT"),
    ]
    with httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, content=_rss(entries)))
    ) as client:
        with SessionLocal() as db:
            appsettings.set_setting(db, "episode_limit", "1")
            db.commit()
        feeds.refresh_station(station_id, client=client)
    with SessionLocal() as db:
        episodes = db.scalars(select(Episode).where(Episode.station_id == station_id)).all()
        assert [episode.guid for episode in episodes] == ["new"]
        assert episodes[0].status == "pending"

    # Ready episodes and their files beyond the limit are removed immediately.
    folder = settings.media_dir / str(station_id)
    with SessionLocal() as db:
        station = db.get(Station, station_id)
        assert station is not None
        for episode in list(station.episodes):
            db.delete(episode)
        db.commit()
        base = datetime(2024, 1, 1, tzinfo=UTC)
        old_ep = _add_ready_episode(db, station_id, "a", base, b"a" * 100, folder)
        mid_ep = _add_ready_episode(db, station_id, "b", base.replace(day=2), b"b" * 100, folder)
        new_ep = _add_ready_episode(db, station_id, "c", base.replace(day=3), b"c" * 100, folder)
        db.commit()
        old_id, mid_id, new_id = old_ep.id, mid_ep.id, new_ep.id
        old_file = folder / "a.mp3"
    assert old_file.exists()
    with SessionLocal() as db:
        appsettings.set_setting(db, "episode_limit", "2")
        db.commit()
    removed = feeds.enforce_episode_limits()
    assert removed == 1
    assert not old_file.exists()
    with SessionLocal() as db:
        ids = set(db.scalars(select(Episode.id)).all())
        assert old_id not in ids
        assert mid_id in ids and new_id in ids


def test_storage_guard_keeps_episode_pending(isolated, monkeypatch):
    with SessionLocal() as db:
        station = Station(slug="disk", title="Disk", feed_url="https://example.org/feed.xml")
        db.add(station)
        db.flush()
        episode = Episode(
            station_id=station.id,
            guid="disk-1",
            title="Waiting",
            source_url="https://example.org/1.mp3",
            status="pending",
        )
        db.add(episode)
        db.commit()
        episode_id = episode.id
    monkeypatch.setattr(
        feeds,
        "storage_info",
        lambda settings=None: feeds.StorageInfo(
            total_bytes=1000,
            used_bytes=999,
            free_bytes=1,
            free_mb=0,
            free_percent=0.1,
            min_free_mb=100,
            low=True,
        ),
    )
    assert feeds.process_pending() == 0
    with SessionLocal() as db:
        episode = db.get(Episode, episode_id)
        assert episode is not None
        assert episode.status == "pending"


def test_example_stations_seeded_once_disabled(isolated):
    from app.seed import seed_example_stations

    with SessionLocal() as db:
        added = seed_example_stations(db)
        assert added == 2
        stations = db.scalars(
            select(Station).where(Station.is_mix.is_(False)).order_by(Station.slug)
        ).all()
        assert [station.slug for station in stations] == ["audiodump", "photography-matters"]
        assert all(not station.enabled for station in stations)
        assert seed_example_stations(db) == 0
        assert len(stations) == 2


def test_prune_oldest_episode_on_low_storage(isolated, monkeypatch):
    settings = get_settings()
    base = datetime(2024, 1, 1, tzinfo=UTC)
    with SessionLocal() as db:
        station_a = Station(
            slug="a", title="A", feed_url="https://example.org/a.xml", prune_on_low_storage=True
        )
        station_b = Station(
            slug="b", title="B", feed_url="https://example.org/b.xml", prune_on_low_storage=False
        )
        db.add_all([station_a, station_b])
        db.flush()
        folder_a = settings.media_dir / str(station_a.id)
        folder_b = settings.media_dir / str(station_b.id)
        old_a = _add_ready_episode(db, station_a.id, "old-a", base, b"a" * 10, folder_a)
        new_a = _add_ready_episode(
            db, station_a.id, "new-a", base.replace(year=2025), b"a" * 10, folder_a
        )
        protected_b = _add_ready_episode(
            db, station_b.id, "old-b", base.replace(year=2020), b"b" * 10, folder_b
        )
        db.commit()
        old_a_id, new_a_id, protected_b_id = old_a.id, new_a.id, protected_b.id
        old_a_file = folder_a / "old-a.mp3"

    calls = {"count": 0}

    def fake_info(settings=None):
        # 19 % free: 10 bytes are missing until 20 %; station A can free 20 bytes.
        calls["count"] += 1
        return feeds.StorageInfo(
            total_bytes=1000,
            used_bytes=810,
            free_bytes=190,
            free_mb=0,
            free_percent=19.0,
            min_free_mb=0,
            low=calls["count"] <= 2,
        )

    monkeypatch.setattr(feeds, "storage_info", fake_info)
    assert feeds.prune_oldest_for_space() == 1
    assert not old_a_file.exists()
    with SessionLocal() as db:
        remaining = set(db.scalars(select(Episode.id)).all())
        assert old_a_id not in remaining
        assert new_a_id in remaining
        assert protected_b_id in remaining


def test_prune_deletes_nothing_when_it_cannot_free_enough(isolated, monkeypatch):
    settings = get_settings()
    with SessionLocal() as db:
        station = Station(slug="a", title="A", feed_url="https://example.org/a.xml")
        db.add(station)
        db.flush()
        folder = settings.media_dir / str(station.id)
        _add_ready_episode(
            db, station.id, "one", datetime(2024, 1, 1, tzinfo=UTC), b"a" * 10, folder
        )
        db.commit()

    # Backups or other files use the space: 300 bytes are missing, episodes have 10.
    monkeypatch.setattr(
        feeds,
        "storage_info",
        lambda settings=None: feeds.StorageInfo(
            total_bytes=1000,
            used_bytes=900,
            free_bytes=100,
            free_mb=0,
            free_percent=10.0,
            min_free_mb=0,
            low=True,
        ),
    )
    assert feeds.prune_oldest_for_space() == 0
    with SessionLocal() as db:
        assert db.scalar(select(Episode.id)) is not None


def test_prune_disabled_globally_deletes_nothing(isolated, monkeypatch, tmp_path):
    with SessionLocal() as db:
        appsettings.set_bool(db, "prune_on_low_storage", False)
        db.commit()
    monkeypatch.setattr(feeds, "storage_low", lambda settings=None: True)
    assert feeds.prune_oldest_for_space() == 0


def test_throttled_chunks(monkeypatch):
    response = httpx.Response(200, content=b"x" * 3000)
    clock = {"now": 0.0}
    monkeypatch.setattr(feeds.time, "monotonic", lambda: clock["now"])

    def fake_sleep(seconds):
        clock["now"] += seconds

    monkeypatch.setattr(feeds.time, "sleep", fake_sleep)
    chunks = list(feeds.throttled_chunks(response, 8))  # 8 kBit/s = 1000 bytes/s
    assert sum(len(chunk) for chunk in chunks) == 3000
    assert clock["now"] >= 2.9


def test_storage_low_mb_or_percent(isolated, monkeypatch):
    from types import SimpleNamespace

    settings = get_settings()
    with SessionLocal() as db:
        appsettings.set_setting(db, "min_free_mb", "100")
        db.commit()
    mib = 1024 * 1024
    cases = [
        # (total, free, expected_low, reason)
        (1000 * mib, 150 * mib, True, "15% free although >100 MB"),
        (1000 * mib, 50 * mib, True, "below 100 MB"),
        (1000 * mib, 300 * mib, False, "both limits satisfied"),
        (1000 * mib, 200 * mib, False, "exactly 20% free is allowed"),
    ]
    for total, free, expected, reason in cases:
        monkeypatch.setattr(
            feeds.shutil,
            "disk_usage",
            lambda path, total=total, free=free: SimpleNamespace(
                total=total, used=total - free, free=free
            ),
        )
        info = feeds.storage_info(settings)
        assert info.low is expected, reason


def test_player_shows_storage_warning(client, monkeypatch):
    monkeypatch.setattr(feeds, "storage_low", lambda settings=None: True)
    page = client.get("/")
    assert page.status_code == 200
    assert "Low storage" in page.text


def test_mix_station_exists_only_with_multiple_enabled_stations(isolated, client):
    settings = get_settings()
    with SessionLocal() as db:
        first = Station(slug="first", title="First", feed_url="https://example.org/1.xml")
        second = Station(slug="second", title="Second", feed_url="https://example.org/2.xml")
        db.add_all([first, second])
        db.flush()
        folder1 = settings.media_dir / str(first.id)
        folder2 = settings.media_dir / str(second.id)
        base = datetime(2024, 1, 1, tzinfo=UTC)
        ep1 = _add_ready_episode(db, first.id, "one", base, b"x" * 100, folder1)
        ep2 = _add_ready_episode(db, second.id, "two", base, b"y" * 100, folder2)
        db.commit()
        first_id, second_id = first.id, second.id
        ep_ids = {ep1.id, ep2.id}
        assert sync_mix_station(db) is not None
        mix = db.scalar(select(Station).where(Station.is_mix.is_(True)))
        assert mix is not None
        mix_id = mix.id

    live = playback.resolve_live(mix_id, datetime(2026, 1, 1, 12, tzinfo=UTC))
    assert live is not None
    assert set(live.playlist) == ep_ids
    page = client.get("/")
    assert page.status_code == 200
    assert "Mix" in page.text
    assert "/stream/mix.mp3" in page.text
    assert page.text.index("/stream/mix.mp3") < page.text.index("/stream/first.mp3")

    with SessionLocal() as db:
        station = db.get(Station, second_id)
        assert station is not None
        station.enabled = False
        first = db.get(Station, first_id)
        assert first is not None
        db.commit()
        assert sync_mix_station(db) is None
    assert client.get("/stream/mix.mp3").status_code == 404
    assert "/stream/mix.mp3" not in client.get("/").text
