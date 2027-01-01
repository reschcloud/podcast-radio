# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

"""Automatic deletion when storage is low (ADR 0033)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select, text

from app import feeds
from app.config import get_settings
from app.db import SessionLocal
from app.models import Episode, Station
from tests.test_web import _csrf, _login

BASE = datetime(2026, 1, 1, tzinfo=UTC)
SIZE = 100


class Disk:
    """A disk of 10000 bytes; the reserve is 20 % (2000 bytes)."""

    def __init__(self, other: int) -> None:
        self.other = other

    def info(self, settings=None) -> feeds.StorageInfo:
        used = self.other + sum(
            path.stat().st_size for path in get_settings().media_dir.rglob("*.mp3")
        )
        free = 10000 - used
        return feeds.StorageInfo(10000, used, free, 0, free / 100, 0, free < 2000)


@pytest.fixture
def disk(isolated, monkeypatch):
    get_settings().ensure_dirs()
    value = Disk(0)
    monkeypatch.setattr(feeds, "storage_info", value.info)
    return value


def _station(slug: str, ages: list[int], *, release: bool, size: int = SIZE) -> int:
    """A station with one ready episode per age in days after BASE."""
    with SessionLocal() as db:
        station = Station(
            slug=slug,
            title=slug.upper(),
            feed_url=f"https://example.org/{slug}.xml",
            prune_on_low_storage=release,
        )
        db.add(station)
        db.flush()
        folder = get_settings().media_dir / str(station.id)
        folder.mkdir(parents=True)
        for age in ages:
            (folder / f"{age}.mp3").write_bytes(b"x" * size)
            db.add(
                Episode(
                    station_id=station.id,
                    guid=str(age),
                    title=f"{slug}{age}",
                    published_at=BASE + timedelta(days=age),
                    source_url=f"https://example.org/{slug}{age}.mp3",
                    filename=f"{age}.mp3",
                    status="ready",
                    size_bytes=size,
                    duration_seconds=1.0,
                )
            )
        db.commit()
        return station.id


def _pending(station_id: int, age: int) -> int:
    with SessionLocal() as db:
        episode = Episode(
            station_id=station_id,
            guid=f"p{age}",
            title=f"pending {age}",
            published_at=BASE + timedelta(days=age),
            source_url=f"https://example.org/p{age}.mp3",
            status="pending",
        )
        db.add(episode)
        db.commit()
        return episode.id


def _deleted() -> list[str]:
    with SessionLocal() as db:
        query = select(Episode.title).where(Episode.status == "deleted").order_by(Episode.title)
        return list(db.scalars(query))


def _day(age: int) -> datetime:
    return BASE + timedelta(days=age)


def test_own_episodes_go_first(disk):
    x = _station("x", [1, 2, 3, 4, 5], release=True)
    _station("y", [1, 2, 3, 4, 5, 6, 7], release=True)
    disk.other = 8000 - 1200
    assert feeds.make_room(200, x, _day(50))
    assert _deleted() == ["x1", "x2"]
    with SessionLocal() as db:
        assert db.get(Station, x).auto_deleted == 2


def test_released_stations_make_room_for_a_protected_one(disk):
    """X keeps its episodes; Y and Z gave theirs free: the larger one gives first."""
    x = _station("x", [1, 2, 3, 4, 5], release=False)
    _station("y", [1, 2, 3, 4], release=True)
    _station("z", [11, 12, 13, 14, 15, 16], release=True)
    disk.other = 8000 - 1500
    assert feeds.make_room(300, x, _day(50))
    # Z uses more until both have the same size.
    assert _deleted() == ["y1", "z11", "z12"]


def test_newest_episodes_and_newer_ones_stay(disk):
    x = _station("x", [], release=False)
    _station("y", [1, 2, 3], release=True)
    _station("z", [30, 31, 32, 33, 34], release=True)
    disk.other = 8000 - 800
    # Y has only its last three, Z only newer episodes: nothing is deleted.
    assert not feeds.make_room(100, x, _day(20))
    assert _deleted() == []


def test_nothing_is_deleted_when_it_does_not_help(disk):
    x = _station("x", [1, 2, 3, 4, 5], release=True)
    disk.other = 9000
    assert not feeds.make_room(0, x, _day(50))
    assert _deleted() == []
    assert feeds.downloads_blocked()
    disk.other = 8000 - 400
    _pending(x, 50)
    assert not feeds.downloads_blocked()


def _client(size: int) -> httpx.Client:
    return httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, content=b"a" * size))
    )


def _convert(source, destination, *args, **kwargs):
    destination.write_bytes(source.read_bytes())


def test_download_makes_room_before_the_first_byte(disk, monkeypatch):
    monkeypatch.setattr(feeds, "_transcode", _convert)
    x = _station("x", [], release=False)
    _station("y", [1, 2, 3, 4, 5], release=True)
    disk.other = 8000 - 500
    episode_id = _pending(x, 50)
    with _client(SIZE) as client:
        assert feeds.download_episode(episode_id, client=client)
    # The original and the MP3 need 200 bytes for a moment.
    assert _deleted() == ["y1", "y2"]


def test_episode_without_room_waits_or_is_skipped(disk):
    keep = _station("keep", [10, 11, 12], release=False)
    release = _station("release", [10, 11, 12], release=True)
    disk.other = 8000 - 600
    waiting, skipped = _pending(keep, 5), _pending(release, 5)
    with _client(SIZE) as client:
        assert not feeds.download_episode(waiting, client=client)
        assert not feeds.download_episode(skipped, client=client)
    with SessionLocal() as db:
        episode = db.get(Episode, waiting)
        assert episode.status == "pending" and episode.next_attempt_at is not None
        # Newer episodes of a station that releases old ones use the storage already.
        assert db.get(Episode, skipped).status == "deleted"
        assert db.get(Station, release).auto_deleted == 0


def test_deleted_episodes_stay_deleted_after_a_refresh(disk, client):
    x = _station("x", [1, 2, 3, 4], release=True)
    disk.other = 8000 - 400
    assert feeds.make_room(100, x, _day(50))
    items = "".join(
        f"<item><title>t</title><guid>{age}</guid>"
        f'<enclosure url="https://example.org/{age}.mp3" type="audio/mpeg"/></item>'
        for age in (1, 2, 3, 4)
    )
    rss = f'<rss version="2.0"><channel><title>X</title>{items}</channel></rss>'.encode()
    with httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, content=rss))
    ) as http:
        assert feeds.refresh_station(x, client=http) == 0
    assert _deleted() == ["x1"]

    _login(client)
    page = client.get("/admin").text
    assert "3/4 episodes downloaded" in page and "1 automatically deleted" in page
    assert "Automatic deletion is on" in page
    detail = client.get(f"/admin/stations/{x}").text
    assert "Download removed episodes again" in detail
    client.post(f"/admin/stations/{x}/retry", data={"_csrf": _csrf(detail), "what": "deleted"})
    assert _deleted() == []


def test_newest_pending_episode_is_first(disk, monkeypatch):
    x = _station("x", [], release=True)
    for age in (1, 3, 2):
        _pending(x, age)
    order = []

    def download(episode_id):
        with SessionLocal() as db:
            episode = db.get(Episode, episode_id)
            order.append(episode.guid)
            episode.status = "ready"
            db.commit()

    monkeypatch.setattr(feeds, "download_episode", download)
    feeds.process_pending()
    assert order == ["p3", "p2", "p1"]


@pytest.mark.parametrize(("value", "expected"), [("false", False), ("true", True)])
def test_migration_keeps_the_global_switch(isolated, value, expected):
    from pathlib import Path

    from alembic import command
    from alembic.config import Config

    cfg = Config()
    cfg.set_main_option("script_location", str(Path(feeds.__file__).parent / "migrations"))
    cfg.set_main_option("sqlalchemy.url", get_settings().database_url)
    station_id = _station("x", [], release=True)
    command.downgrade(cfg, "0008")
    with SessionLocal() as db:
        db.execute(text("INSERT INTO settings VALUES ('prune_on_low_storage', :v)"), {"v": value})
        db.commit()
    command.upgrade(cfg, "head")
    with SessionLocal() as db:
        assert db.get(Station, station_id).prune_on_low_storage is expected
