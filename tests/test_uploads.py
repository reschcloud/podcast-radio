# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

"""Stations with own files (ADR 0032), setup status and storage display."""

from __future__ import annotations

import os
import re
import shutil
import struct
import subprocess
import time

import httpx
import pytest
from sqlalchemy import select

from app import activity, appsettings, feeds, uploads
from app.config import get_settings
from app.db import SessionLocal
from app.models import Episode, Station, utcnow
from tests.test_web import _csrf, _login

UPLOAD_ID = "0123456789abcdef0123456789abcdef"
needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg is missing")


@pytest.fixture(autouse=True)
def enough_storage(monkeypatch):
    info = feeds.StorageInfo(1000 * 2**30, 400 * 2**30, 600 * 2**30, 600 * 1024, 60.0, 500, False)
    monkeypatch.setattr(feeds, "storage_info", lambda settings=None: info)


def _tone(path, seconds=2):
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i"]
        + [f"sine=frequency=440:duration={seconds}", str(path)],
        check=True,
    )
    return path.read_bytes()


def _own_station(client) -> tuple[int, str]:
    _login(client)
    token = _csrf(client.get("/admin/stations/new?source=files").text)
    response = client.post(
        "/admin/stations/new",
        data={"_csrf": token, "title": "Tapes", "source": "files", "enabled": "1"},
        follow_redirects=False,
    )
    assert response.status_code == 303
    return int(re.search(r"/(\d+)$", response.headers["location"]).group(1)), token


def _send(client, station_id, token, data, *, offset=0, total=None, name="My_tape 1.wav"):
    return client.post(
        f"/admin/stations/{station_id}/upload",
        params={
            "upload": UPLOAD_ID,
            "name": name,
            "offset": offset,
            "total": len(data) if total is None else total,
        },
        content=data,
        headers={"X-CSRF-Token": token, "Content-Type": "application/octet-stream"},
    )


@needs_ffmpeg
def test_upload_in_parts_convert_and_delete(client, tmp_path):
    station_id, token = _own_station(client)
    page = client.get(f"/admin/stations/{station_id}").text
    assert 'id="upload-form"' in page
    assert 'name="feed_url"' not in page and "/refresh" not in page
    audio = _tone(tmp_path / "tone.wav")
    half = len(audio) // 2

    first = _send(client, station_id, token, audio[:half], total=len(audio))
    assert first.json() == {"ok": True, "received": half, "complete": False}
    # A part that does not continue the file: the answer says where to continue.
    gap = _send(client, station_id, token, b"x", offset=half + 5, total=len(audio))
    assert gap.status_code == 409 and gap.json()["received"] == half
    last = _send(client, station_id, token, audio[half:], offset=half, total=len(audio))
    assert last.json()["complete"] is True
    # The answer got lost and the browser sends the last part again: no second episode.
    again = _send(client, station_id, token, audio[half:], offset=half, total=len(audio))
    assert again.json()["complete"] is True

    with SessionLocal() as db:
        episode = db.scalars(select(Episode)).one()
        assert (episode.title, episode.status) == ("My tape 1", "pending")
        episode_id = episode.id
        source = feeds.upload_path(station_id, episode.source_url)
    assert source.read_bytes() == audio
    # A restart keeps the waiting original.
    feeds.cleanup_temp()
    feeds.reconcile_media()
    assert source.exists()

    assert feeds.process_pending() == 1
    with SessionLocal() as db:
        episode = db.get(Episode, episode_id)
        assert episode.status == "ready"
        # Uploaded files get the audio format from the settings, like downloads.
        assert (episode.bitrate_kbps, episode.channels) == (64, 1)
        media = feeds.episode_path(episode)
    assert media.exists() and not source.exists()
    assert client.get("/admin").status_code == 200

    url = f"/admin/stations/{station_id}/episodes/{episode_id}/delete"
    assert "Delete episode" in client.post(url, data={"_csrf": token}).text
    assert media.exists()
    client.post(url, data={"_csrf": token, "confirmed": "1"})
    assert not media.exists()
    with SessionLocal() as db:
        assert db.get(Episode, episode_id) is None


@needs_ffmpeg
def test_unusable_upload_fails_and_keeps_the_original(client):
    station_id, token = _own_station(client)
    assert _send(client, station_id, token, b"this is no audio file").json()["complete"]
    feeds.process_pending()
    with SessionLocal() as db:
        episode = db.scalars(select(Episode)).one()
        assert episode.status == "failed"
        source = feeds.upload_path(station_id, episode.source_url)
    # The app cannot tell a bad file from a fault of the system: only the operator deletes it.
    assert source.exists()
    feeds.reconcile_media()
    assert source.exists()
    page = client.get(f"/admin/stations/{station_id}").text
    assert "Convert failed files again" in page
    client.post(f"/admin/stations/{station_id}/retry", data={"_csrf": token, "what": "failed"})
    with SessionLocal() as db:
        assert db.scalars(select(Episode)).one().status == "pending"


@needs_ffmpeg
def test_low_storage_during_conversion_keeps_the_original(client, monkeypatch):
    station_id, token = _own_station(client)
    _send(client, station_id, token, b"data")

    def low(*args, **kwargs):
        raise feeds.StorageLowError("low")

    monkeypatch.setattr(feeds, "_transcode", low)
    feeds.process_pending(limit=1)
    with SessionLocal() as db:
        episode = db.scalars(select(Episode)).one()
        assert episode.status == "pending"
        assert feeds.upload_path(station_id, episode.source_url).exists()


def test_upload_checks(client, monkeypatch):
    station_id, token = _own_station(client)
    assert _send(client, station_id, "wrong", b"abc").status_code == 403
    assert _send(client, station_id, token, b"", total=0).status_code == 400
    assert _send(client, station_id, token, b"abcd", total=3).status_code == 400
    too_large = _send(client, station_id, token, b"a", total=uploads.MAX_UPLOAD_BYTES + 1)
    assert too_large.status_code == 413
    bad_id = client.post(
        f"/admin/stations/{station_id}/upload",
        params={"upload": "../../x", "name": "a", "offset": 0, "total": 1},
        content=b"a",
        headers={"X-CSRF-Token": token, "Content-Type": "application/octet-stream"},
    )
    assert bad_id.status_code == 400
    with SessionLocal() as db:
        db.add(Station(slug="feed", title="Feed", feed_url="https://example.org/feed"))
        db.commit()
        feed_id = db.scalar(select(Station.id).where(Station.slug == "feed"))
    assert _send(client, feed_id, token, b"abc").status_code == 404
    full = feeds.StorageInfo(1000, 790, 210, 0, 21.0, 0, False)
    monkeypatch.setattr(feeds, "storage_info", lambda settings=None: full)
    assert _send(client, station_id, token, b"a", total=100).status_code == 507


def test_own_files_are_never_deleted_automatically(isolated, monkeypatch):
    with SessionLocal() as db:
        station = Station(slug="own", title="Own", feed_url="")
        db.add(station)
        db.flush()
        station_id = station.id
        folder = get_settings().media_dir / str(station.id)
        folder.mkdir(parents=True)
        for n in range(3):
            (folder / f"{n}.mp3").write_bytes(b"x")
            db.add(
                Episode(
                    station_id=station.id,
                    guid=f"upload:{n}",
                    title=str(n),
                    source_url=f"upload:{n}",
                    status="ready",
                    filename=f"{n}.mp3",
                    size_bytes=10**12,
                )
            )
        db.commit()
    assert feeds.enforce_episode_limits(1) == 0
    low = feeds.StorageInfo(1000, 900, 100, 0, 10.0, 0, True)
    monkeypatch.setattr(feeds, "storage_info", lambda settings=None: low)
    assert feeds.downloads_blocked()
    assert not feeds.make_room(0, station_id, utcnow())
    # Without its file an uploaded episode cannot come back by a download.
    (folder / "0.mp3").unlink()
    feeds.reconcile_media()
    with SessionLocal() as db:
        states = [e.status for e in db.scalars(select(Episode).order_by(Episode.id))]
    assert states == ["failed", "ready", "ready"]


def _steps(client, station_id) -> dict:
    setup = client.get(f"/admin/stations/{station_id}/status").json()["setup"]
    return {step["key"]: (step["state"], step["detail"]) for step in setup["steps"]}


def test_setup_status_of_a_new_station(client):
    _login(client)
    with SessionLocal() as db:
        station = Station(slug="new", title="New", feed_url="https://www.example.org/feed")
        db.add(station)
        db.commit()
        station_id = station.id
    assert _steps(client, station_id)["feed"] == ("active", "Starts in a few seconds.")
    page = client.get(f"/admin/stations/{station_id}").text
    assert 'id="station-setup"' in page

    seen = []
    rss = (
        b'<rss version="2.0"><channel><title>T</title><description>About it</description>'
        b"<item><title>One</title><guid>1</guid>"
        b'<enclosure url="https://example.org/1.mp3" type="audio/mpeg"/></item></channel></rss>'
    )

    def handler(request):
        seen.append(_steps(client, station_id)["feed"])
        return httpx.Response(200, content=rss)

    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        feeds.refresh_station(station_id, client=http)
    assert seen[0] == ("active", "Connecting to www.example.org…")
    assert activity.feed_read(station_id) == (False, None)
    steps = _steps(client, station_id)
    assert steps["list"] == ("done", "1 episodes")
    assert steps["download"][0] == "active" and steps["play"][0] == "waiting"
    listing = client.get("/admin").text
    assert "About it" in listing and "example.org" not in listing
    assert "Download the episodes: Starts in a few seconds." in listing


def test_setup_status_shows_a_feed_error(client):
    _login(client)
    with SessionLocal() as db:
        station = Station(slug="bad", title="Bad", feed_url="https://example.org/feed")
        station.last_error = "no answer"
        db.add(station)
        db.commit()
        station_id = station.id
    assert _steps(client, station_id)["feed"] == ("error", "no answer")


def test_storage_shows_used_space(client):
    _login(client)
    assert "400.0 GB of 1000.0 GB" in client.get("/admin/settings").text
    tooltip = client.get("/admin/activity").json()["activity"]["load"]["tooltip"]
    assert "Storage: 40 %" in tooltip


@needs_ffmpeg
def test_cover_and_chapter_images_are_not_stored(isolated, tmp_path):
    def frame(name: bytes, body: bytes) -> bytes:
        return name + struct.pack(">I", len(body)) + b"\0\0" + body

    picture = b"\xff\xd8\xff\xe0" + b"PICTURE" * 50
    image = frame(b"APIC", b"\0image/jpeg\0\x03\0" + picture)
    times = struct.pack(">4I", 0, 1000, 0xFFFFFFFF, 0xFFFFFFFF)
    chapter = frame(b"CHAP", b"c1\0" + times + frame(b"TIT2", b"\0Chapter") + image)
    tag = chapter + image
    size = bytes((len(tag) >> shift) & 127 for shift in (21, 14, 7, 0))
    source, target = tmp_path / "in.mp3", tmp_path / "out.mp3"
    source.write_bytes(b"ID3\x03\0\0" + size + tag + _tone(tmp_path / "tone.mp3"))
    settings = get_settings()
    settings.ensure_dirs()
    feeds._transcode(source, target, settings, audio_format=appsettings.AudioFormat(64, 1))
    result = target.read_bytes()
    assert b"PICTURE" not in result and b"APIC" not in result


def test_unusable_and_unassigned_files_are_deleted_after_a_week(isolated):
    settings = get_settings()
    settings.ensure_dirs()
    with SessionLocal() as db:
        station = Station(slug="own", title="Own", feed_url="")
        db.add(station)
        db.flush()
        for name, status, filename in (
            ("old", "failed", None),
            ("new", "failed", None),
            ("waiting", "pending", None),
            ("lost", "failed", "000009.mp3"),
        ):
            url = f"upload:{name}"
            db.add(
                Episode(
                    station_id=station.id,
                    guid=url,
                    title=name,
                    source_url=url,
                    status=status,
                    filename=filename,
                )
            )
        db.commit()
        station_id = station.id
    folder = settings.media_dir / str(station_id)
    aside = settings.media_dir / feeds.UNASSIGNED / "9"
    folder.mkdir(parents=True)
    aside.mkdir(parents=True)
    week = time.time() - (feeds.KEEP_UNUSABLE_DAYS * 86400 + 60)
    for path, old in (
        (folder / "old.upload", True),
        (folder / "new.upload", False),
        (folder / "waiting.upload", True),
        (aside / "000001.mp3", True),
    ):
        path.write_bytes(b"x")
        if old:
            os.utime(path, (week, week))
    assert uploads.delete_unusable(settings) == 2
    with SessionLocal() as db:
        assert set(db.scalars(select(Episode.title))) == {"new", "waiting", "lost"}
    assert {p.name for p in folder.iterdir()} == {"new.upload", "waiting.upload"}
    assert not (settings.media_dir / feeds.UNASSIGNED).exists()
    assert uploads.delete_unusable(settings) == 0
