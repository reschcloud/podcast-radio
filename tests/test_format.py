# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

from __future__ import annotations

from pathlib import Path

from app import appsettings, feeds
from app.db import SessionLocal
from app.models import Episode, Station
from tests.test_web import _csrf, _login, _settings_form


def _station_episode(
    *,
    bitrate_kbps: int | None = 64,
    channels: int | None = 1,
    payload: bytes = b"old-audio",
    filename: str = "000001.mp3",
    write_file: bool = True,
) -> tuple[int, int, Path]:
    from app.config import get_settings

    settings = get_settings()
    with SessionLocal() as db:
        station = Station(
            slug="format",
            title="Format",
            feed_url="https://example.org/format.xml",
            enabled=True,
        )
        db.add(station)
        db.flush()
        folder = settings.media_dir / str(station.id)
        if write_file:
            folder.mkdir(parents=True, exist_ok=True)
            (folder / filename).write_bytes(payload)
        episode = Episode(
            station_id=station.id,
            guid="format-1",
            title="Format episode",
            source_url="https://example.org/format-1.mp3",
            filename=filename,
            status="ready",
            duration_seconds=10.0,
            size_bytes=len(payload),
            bitrate_kbps=bitrate_kbps,
            channels=channels,
        )
        db.add(episode)
        db.commit()
        return station.id, episode.id, folder / filename


def test_audio_format_settings_in_gui(client):
    _login(client)
    page = client.get("/admin/settings")
    assert page.status_code == 200
    assert "Audio format" in page.text
    assert 'name="bitrate"' in page.text
    assert 'name="channels"' in page.text
    assert 'value="64"' in page.text  # seeded from PODCAST_RADIO_BITRATE=64k
    saved = client.post(
        "/admin/settings",
        data=_settings_form(client, bitrate="128", channels="2"),
        follow_redirects=False,
    )
    assert saved.status_code == 303
    with SessionLocal() as db:
        assert appsettings.audio_format(db) == appsettings.AudioFormat(128, 2)
    page = client.get("/admin/settings")
    assert 'value="128"' in page.text
    assert '<option value="2" selected>' in page.text

    invalid = client.post(
        "/admin/settings",
        data=_settings_form(client, bitrate="500", channels="3"),
        follow_redirects=False,
    )
    assert invalid.status_code == 400
    with SessionLocal() as db:
        assert appsettings.audio_format(db) == appsettings.AudioFormat(128, 2)


def test_format_change_warns_and_queues_reencode(client):
    _login(client)
    with SessionLocal() as db:
        station = Station(
            slug="legacy",
            title="Legacy",
            feed_url="https://example.org/legacy.xml",
            enabled=True,
        )
        db.add(station)
        db.flush()
        # Explicit old format.
        db.add(
            Episode(
                station_id=station.id,
                guid="explicit",
                title="Explicit",
                source_url="https://example.org/1.mp3",
                filename="1.mp3",
                status="ready",
                duration_seconds=10.0,
                size_bytes=80000,  # 64 kBit/s
                bitrate_kbps=64,
                channels=1,
            )
        )
        # Legacy row without stored metadata: estimate 64 kBit/s from size/duration.
        db.add(
            Episode(
                station_id=station.id,
                guid="legacy",
                title="Legacy row",
                source_url="https://example.org/2.mp3",
                filename="2.mp3",
                status="ready",
                duration_seconds=10.0,
                size_bytes=80000,
            )
        )
        db.commit()

    with SessionLocal() as db:
        assert feeds.format_status(db).outdated == 0
        appsettings.set_audio_format(db, 96, 1)
        db.commit()
        status = feeds.format_status(db)
        assert status.outdated == 2
        assert status.queued == 0

    page = client.get("/admin/settings").text
    assert "2 episodes still use another audio format." in page
    assert "Convert existing episodes" in page
    activity = client.get("/admin/activity").json()
    assert "2 episodes still use another audio format." in activity["tooltip"]
    assert activity["orange"] is True

    response = client.post(
        "/admin/settings/format/reencode",
        data={"_csrf": _csrf(page)},
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert "2 episodes are queued for conversion." in response.text
    with SessionLocal() as db:
        assert feeds.format_status(db).queued == 2


def test_reencode_episode_replaces_file_and_updates_format(isolated, monkeypatch):
    _, episode_id, path = _station_episode()
    with SessionLocal() as db:
        appsettings.set_audio_format(db, 128, 2)
        db.commit()
        assert feeds.queue_outdated_for_reencode(db) == 1
        db.commit()

    captured: dict = {}

    def fake_transcode(
        source, destination, settings, *, audio_format, title="", artist="", album="", date=""
    ):
        captured["source"] = source
        captured["format"] = audio_format
        destination.write_bytes(b"new-audio-data")

    monkeypatch.setattr(feeds, "_transcode", fake_transcode)
    monkeypatch.setattr(feeds, "storage_low", lambda settings=None: False)
    monkeypatch.setattr(feeds, "_probe_duration", lambda path, settings, audio_format=None: 11.5)
    assert feeds.process_reencode(limit=5) == 1
    assert captured["source"] == path
    assert captured["format"] == appsettings.AudioFormat(128, 2)
    assert path.read_bytes() == b"new-audio-data"
    with SessionLocal() as db:
        episode = db.get(Episode, episode_id)
        assert episode is not None
        assert episode.status == "ready"
        assert episode.reencode is False
        assert episode.bitrate_kbps == 128
        assert episode.channels == 2
        assert episode.size_bytes == len(b"new-audio-data")
        assert episode.duration_seconds == 11.5


def test_reencode_missing_file_requeues_download(isolated):
    _, episode_id, _ = _station_episode(write_file=False)
    with SessionLocal() as db:
        appsettings.set_audio_format(db, 96, 1)
        db.commit()
        assert feeds.queue_outdated_for_reencode(db) == 1
        db.commit()
    assert feeds.process_reencode(limit=1) == 1
    with SessionLocal() as db:
        episode = db.get(Episode, episode_id)
        assert episode is not None
        assert episode.status == "pending"
        assert episode.reencode is False
        assert episode.filename is None
        assert episode.size_bytes is None
        assert episode.duration_seconds is None
        assert episode.bitrate_kbps is None
        assert episode.channels is None
        assert "downloading again" in episode.error


def test_reencode_failure_requeues_download(isolated, monkeypatch):
    _, episode_id, path = _station_episode()
    with SessionLocal() as db:
        appsettings.set_audio_format(db, 96, 1)
        db.commit()
        assert feeds.queue_outdated_for_reencode(db) == 1
        db.commit()

    def fail(*args, **kwargs):
        raise RuntimeError("broken source")

    monkeypatch.setattr(feeds, "_transcode", fail)
    monkeypatch.setattr(feeds, "storage_low", lambda settings=None: False)
    assert feeds.process_reencode(limit=1) == 1
    assert path.exists()  # old file stays until the fresh download replaces it
    with SessionLocal() as db:
        episode = db.get(Episode, episode_id)
        assert episode is not None
        assert episode.status == "pending"
        assert episode.reencode is False
        assert episode.filename is None
        assert "downloading again" in episode.error


def test_reencode_with_ffmpeg_changes_format(isolated):
    import json
    import shutil
    import subprocess

    import pytest

    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("ffmpeg is not installed")
    from app.config import get_settings

    settings = get_settings()
    with SessionLocal() as db:
        station = Station(
            slug="ffmpeg", title="FFmpeg", feed_url="https://example.org/f.xml", enabled=True
        )
        db.add(station)
        db.flush()
        folder = settings.media_dir / str(station.id)
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "000001.mp3"
        subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-y",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:duration=1",
                "-c:a",
                "libmp3lame",
                "-b:a",
                "64k",
                "-ac",
                "1",
                str(path),
            ],
            check=True,
        )
        episode = Episode(
            station_id=station.id,
            guid="ffmpeg-1",
            title="FFmpeg episode",
            source_url="https://example.org/ffmpeg-1.mp3",
            filename="000001.mp3",
            status="ready",
            duration_seconds=1.0,
            size_bytes=path.stat().st_size,
            bitrate_kbps=64,
            channels=1,
        )
        db.add(episode)
        db.commit()
        episode_id = episode.id
        appsettings.set_audio_format(db, 96, 2)
        db.commit()
        assert feeds.queue_outdated_for_reencode(db) == 1
        db.commit()

    assert feeds.process_reencode(limit=1) == 1
    with SessionLocal() as db:
        episode = db.get(Episode, episode_id)
        assert episode is not None
        assert episode.bitrate_kbps == 96
        assert episode.channels == 2
        assert episode.reencode is False
        assert episode.size_bytes == path.stat().st_size
    probe = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "a:0",
            "-show_entries",
            "stream=bit_rate,channels",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    stream = json.loads(probe.stdout)["streams"][0]
    assert int(stream["bit_rate"]) == 96000
    assert int(stream["channels"]) == 2


def test_reconcile_media_after_restore_without_media(isolated):
    from app.config import get_settings

    settings = get_settings()
    station_id, kept_id, kept_path = _station_episode(filename="1.mp3")
    with SessionLocal() as db:
        missing = Episode(
            station_id=station_id,
            guid="format-2",
            title="Missing file",
            source_url="https://example.org/format-2.mp3",
            filename="2.mp3",
            status="ready",
            duration_seconds=10.0,
            size_bytes=5,
        )
        db.add(missing)
        db.commit()
        missing_id = missing.id
    folder = settings.media_dir / str(station_id)
    orphan = folder / "999.mp3"
    orphan.write_bytes(b"orphan")
    other = folder / "notes.txt"
    other.write_text("not ours")
    gone_station = settings.media_dir / "4242"
    gone_station.mkdir()
    (gone_station / "1.mp3").write_bytes(b"old")

    # The folder of an unknown station can hold uploads: it is moved, not deleted (ADR 0036).
    assert feeds.reconcile_media(settings) == (1, 1)
    assert (settings.media_dir / feeds.UNASSIGNED / "4242" / "1.mp3").exists()

    assert kept_path.is_file()
    assert not orphan.exists()
    assert other.exists()
    assert not gone_station.exists()
    with SessionLocal() as db:
        kept = db.get(Episode, kept_id)
        assert kept is not None and kept.status == "ready"
        episode = db.get(Episode, missing_id)
        assert episode is not None
        assert episode.status == "pending"
        assert episode.filename is None
        assert "downloading again" in episode.error
    assert feeds.reconcile_media(settings) == (0, 0)
