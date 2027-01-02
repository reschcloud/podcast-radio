# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

"""Automatic deletion when storage is low (ADR 0033)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select, text

from app import activity, appsettings, feeds, notify, playback
from app.config import get_settings
from app.db import SessionLocal
from app.models import Episode, Event, Station, StationState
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


# ---------------------------------------------------------------- ADR 0035


@pytest.fixture
def clock(monkeypatch):
    """Worker time that tests can move; returns the function that moves it."""
    now = [datetime(2026, 6, 1, tzinfo=UTC)]

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now[0]

    monkeypatch.setattr(feeds, "utcnow", lambda: now[0])
    monkeypatch.setattr(notify, "datetime", Clock)

    def move(**delta) -> None:
        now[0] += timedelta(**delta)

    return move


@pytest.fixture
def sent(monkeypatch, isolated):
    with SessionLocal() as db:
        appsettings.set_setting(db, "telegram_bot_token", "1:test")
        appsettings.set_setting(db, "telegram_chat_id", "1")
        db.commit()
    messages: list[str] = []
    monkeypatch.setattr(notify, "_send_after", 0.0)
    monkeypatch.setattr(notify, "send_telegram", lambda text, **k: not messages.append(text))
    return messages


def _server(monkeypatch, size: int, *, length: bool = True) -> list[str]:
    requests: list[str] = []

    def answer(request):
        requests.append(request.url.path)
        content = b"a" * size
        return httpx.Response(200, content=content if length else iter([content]))

    monkeypatch.setattr(
        feeds, "http_client", lambda: httpx.Client(transport=httpx.MockTransport(answer))
    )
    monkeypatch.setattr(feeds, "_transcode", _convert)
    return requests


def _ticks(clock, hours: int) -> None:
    for _ in range(hours * 12):
        feeds.log_storage_state(feeds.storage_info(), get_settings())
        feeds.process_pending()
        clock(minutes=5)


def _events(kind: str) -> int:
    with SessionLocal() as db:
        return len(list(db.scalars(select(Event).where(Event.kind == kind))))


def test_episodes_that_do_not_fit_are_requested_and_reported_once(disk, clock, sent, monkeypatch):
    requests = _server(monkeypatch, 500)
    x = _station("x", [], release=False)
    for age in (1, 2, 3):
        _pending(x, age)
    disk.other = 7500  # 500 bytes above the reserve, each episode needs 1000
    _ticks(clock, 48)
    assert len(requests) == 3
    assert len(sent) == 1 and "pending 3" in sent[0] and "Not enough storage" in sent[0]
    assert _events("episode_no_room") == 1 and _events("storage_low") == 0
    # Room for all: the app downloads them by itself.
    disk.other = 0
    _ticks(clock, 1)
    with SessionLocal() as db:
        assert {e.status for e in db.scalars(select(Episode))} == {"ready"}
        assert {e.needed_bytes for e in db.scalars(select(Episode))} == {None}
    assert len(sent) == 1


@pytest.mark.parametrize("release", [False, True])
def test_full_disk_is_reported_once(disk, clock, sent, monkeypatch, release):
    requests = _server(monkeypatch, 100)
    x = _station("x", [1, 2, 3, 4, 5], release=release)
    _pending(x, 50)
    disk.other = 9000
    _ticks(clock, 48)
    assert requests == [] and len(sent) == 1
    assert _events("storage_low") == 1
    # Around the limit nothing new is reported; after a real end it is.
    for other in (7500, 7501) * 20:
        disk.other = other
        feeds.log_storage_state(feeds.storage_info(), get_settings())
    assert _events("storage_low") == 1 and _events("storage_ok") == 0
    disk.other = 5000
    _ticks(clock, 2)
    assert _events("storage_ok") == 1
    _pending(x, 60)
    disk.other = 9000
    _ticks(clock, 2)
    assert len(sent) == 2


def test_unknown_size_is_not_downloaded_again_and_again(disk, clock, sent, monkeypatch):
    requests = _server(monkeypatch, 400, length=False)
    x = _station("x", [], release=False)
    episode_id = _pending(x, 1)
    disk.other = 7700  # 300 bytes above the reserve, the MP3 alone needs 400
    _ticks(clock, 48)
    assert len(requests) == 1 and len(sent) == 1
    with SessionLocal() as db:
        episode = db.get(Episode, episode_id)
        assert episode.status == "pending" and episode.needed_bytes == 800


def test_playing_episode_is_not_deleted(disk):
    x = _station("x", [1, 2, 3, 4, 5, 6], release=True)
    with SessionLocal() as db:
        first = db.scalar(select(Episode.id).where(Episode.guid == "1"))
        db.add(StationState(station_id=x, playlist_json=f"[{first}]", position=0))
        db.commit()
    disk.other = 8000 - 600
    activity._listening[x] = [1, 0.0, 0.0]
    try:
        assert playback.playing_ids([x]) == {first}
        assert feeds.make_room(100, x, _day(50))
    finally:
        activity._listening.clear()
    assert _deleted() == ["x2"]


def test_conversion_waits_for_room(disk, monkeypatch):
    _station("x", [1, 2, 3], release=False)
    with SessionLocal() as db:
        for episode in db.scalars(select(Episode)):
            episode.reencode = True
        db.commit()
    runs = []

    def low(*args, **kwargs):
        runs.append(1)
        raise feeds.StorageLowError("storage low")

    monkeypatch.setattr(feeds, "_transcode", low)
    disk.other = 7600  # 100 bytes above the reserve; one second of audio needs 8000
    assert feeds.process_reencode(limit=1) == 0 and runs == []
    monkeypatch.setattr(feeds, "reserve_bytes", lambda info: -100000)
    assert feeds.process_reencode(limit=1) == 0 and len(runs) == 1


# ---------------------------------------------------------------- feeds and uploads


def _refresh(station_id: int, guids: list[str], query: str = "") -> int:
    items = "".join(
        f"<item><title>{guid}</title><guid>{guid}</guid>"
        f'<enclosure url="https://example.org/{guid}.mp3{query}" type="audio/mpeg"/></item>'
        for guid in guids
    )
    rss = f'<rss version="2.0"><channel><title>X</title>{items}</channel></rss>'.encode()
    with httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, content=rss))
    ) as http:
        return feeds.refresh_station(station_id, client=http)


def _guids() -> set[str]:
    with SessionLocal() as db:
        return set(db.scalars(select(Episode.guid)))


def test_limit_keeps_the_newest_of_a_feed_without_dates(disk):
    x = _station("x", [], release=False)
    names = [f"e{n}" for n in range(30, 0, -1)]  # newest first
    assert _refresh(x, names) == 20
    assert _guids() == set(names[:20])
    assert _refresh(x, names) == 0
    assert _refresh(x, ["e31", *names]) == 1
    assert _guids() == {"e31", *names[:19]}


def test_signed_urls_do_not_restart_failed_downloads(disk):
    x = _station("x", [], release=False)
    _refresh(x, ["a"], "?token=1")
    with SessionLocal() as db:
        db.scalars(select(Episode)).one().status = "failed"
        db.commit()
    _refresh(x, ["a"], "?token=2")
    with SessionLocal() as db:
        episode = db.scalars(select(Episode)).one()
        assert episode.status == "failed" and episode.source_url.endswith("?token=2")


def test_uploads_survive_a_missing_media_folder_and_a_restore(disk):
    media = get_settings().media_dir
    with SessionLocal() as db:
        own = Station(slug="own", title="Own", feed_url="")
        db.add(own)
        db.flush()
        episode = Episode(
            station_id=own.id,
            guid="upload:1",
            title="One",
            source_url="upload:1",
            status="ready",
            filename="000001.mp3",
            size_bytes=1,
            duration_seconds=1.0,
        )
        db.add(episode)
        db.commit()
        own_id, episode_id = own.id, episode.id
    feeds.reconcile_media()
    with SessionLocal() as db:
        assert db.get(Episode, episode_id).status == "failed"
    # The files are back, with one that the restored database does not know.
    for folder in (media / str(own_id), media / "999"):
        folder.mkdir(parents=True)
        (folder / "000001.mp3").write_bytes(b"x")
        (folder / "000077.mp3").write_bytes(b"x")
    feeds.reconcile_media()
    with SessionLocal() as db:
        assert db.get(Episode, episode_id).status == "ready"
    assert (media / str(own_id) / "000001.mp3").exists()
    aside = media / feeds.UNASSIGNED
    assert (aside / str(own_id) / "000077.mp3").exists()
    assert (aside / "999" / "000001.mp3").exists() and not (media / "999").exists()


def test_reused_id_does_not_get_the_file_of_a_deleted_episode(disk, monkeypatch):
    _server(monkeypatch, 100)
    x = _station("x", [], release=False)
    episode_id = _pending(x, 1)

    def replace(source, destination, *args, **kwargs):
        destination.write_bytes(b"old")
        with SessionLocal() as db:
            db.delete(db.get(Episode, episode_id))
            db.commit()
        assert _pending(x, 2) == episode_id

    monkeypatch.setattr(feeds, "_transcode", replace)
    assert not feeds.download_episode(episode_id)
    with SessionLocal() as db:
        episode = db.get(Episode, episode_id)
        assert episode.status == "pending" and episode.filename is None
