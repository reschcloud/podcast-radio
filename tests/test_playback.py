# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

from app import feeds, playback
from app.config import get_settings
from app.db import SessionLocal
from app.models import Episode, Station


def _make_station(paths, duration=10.0, size=1000) -> tuple[int, list[int]]:
    settings = get_settings()
    with SessionLocal() as db:
        station = Station(slug="radio", title="Radio", feed_url="https://example.org/feed")
        db.add(station)
        db.flush()
        episode_ids = []
        folder = settings.media_dir / str(station.id)
        folder.mkdir(parents=True, exist_ok=True)
        for index, payload in enumerate(paths, start=1):
            filename = f"{index:06d}.mp3"
            (folder / filename).write_bytes(payload)
            episode = Episode(
                station_id=station.id,
                guid=f"guid-{index}",
                title=f"Episode {index}",
                source_url=f"https://example.org/{index}.mp3",
                filename=filename,
                status="ready",
                duration_seconds=duration,
                size_bytes=size,
            )
            db.add(episode)
            db.flush()
            episode_ids.append(episode.id)
        db.commit()
        return station.id, episode_ids


def test_resolve_live_advances_and_appends_rounds(isolated):
    payload = b"a" * 1000
    station_id, episode_ids = _make_station([payload, payload, payload], duration=10.0, size=1000)
    start = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)

    first = playback.resolve_live(station_id, start)
    assert first is not None
    assert first.episode_id in episode_ids
    assert first.offset_seconds == 0.0
    assert sorted(first.playlist) == sorted(episode_ids)

    later = playback.resolve_live(station_id, start + timedelta(seconds=4))
    assert later is not None
    assert later.episode_id == first.episode_id
    assert abs(later.offset_seconds - 4.0) < 0.01

    after = playback.resolve_live(station_id, start + timedelta(seconds=12))
    assert after is not None
    assert after.episode_id != first.episode_id
    assert abs(after.offset_seconds - 2.0) < 0.01
    assert after.position == first.position + 1

    # Advancing one whole round extends the playlist rather than repeating too early.
    end_of_round = start + timedelta(seconds=31)
    extended = playback.resolve_live(station_id, end_of_round)
    assert extended is not None
    assert len(extended.playlist) >= 4


def test_iter_stream_starts_with_buffered_bytes(isolated):
    settings = get_settings()
    settings.prebuffer_seconds = 5
    payload = bytes(range(256)) * 40  # 10240 bytes, one second at 64k? duration fixed below
    station_id, _ = _make_station([payload], duration=1.0, size=len(payload))

    async def first_chunk() -> bytes:
        generator = playback.iter_stream(station_id)
        try:
            return await anext(generator)
        finally:
            await generator.aclose()

    assert asyncio.run(first_chunk())


def test_iter_stream_ends_when_no_file_is_playable(isolated):
    """Missing files must end the stream, not spin forever, and get downloaded again."""
    payload = b"a" * 1000
    station_id, episode_ids = _make_station([payload, payload], duration=10.0, size=1000)
    settings = get_settings()
    for path in (settings.media_dir / str(station_id)).iterdir():
        path.unlink()

    async def collect() -> list[bytes]:
        return [chunk async for chunk in playback.iter_stream(station_id)]

    assert asyncio.run(asyncio.wait_for(collect(), timeout=5)) == []
    with SessionLocal() as db:
        statuses = {db.get(Episode, eid).status for eid in episode_ids}
    assert statuses == {"pending"}


def test_playlist_trims_front_and_keeps_absolute_index(isolated):
    payload = b"a" * 1000
    station_id, episode_ids = _make_station([payload, payload, payload], duration=1.0, size=1000)
    start = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    first = playback.resolve_live(station_id, start)
    assert first is not None
    later = playback.resolve_live(station_id, start + timedelta(seconds=400))
    assert later is not None
    assert later.base > 0
    assert later.position <= playback.TRIM_AFTER
    assert later.base + later.position >= 300
    # A stream that reached the end of its snapshot extends the list exactly once.
    end = later.base + len(later.playlist)
    once = playback.extend_playlist(station_id, end)
    twice = playback.extend_playlist(station_id, end)
    assert once is not None and twice is not None
    assert len(once[1]) == len(twice[1]) > len(later.playlist)


def test_download_episode_transcodes_and_probes(isolated, tmp_path):
    import shutil
    import subprocess

    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        import pytest

        pytest.skip("ffmpeg is not installed")
    wav = tmp_path / "source.wav"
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
            str(wav),
        ],
        check=True,
    )
    wav_bytes = wav.read_bytes()

    import httpx

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=wav_bytes)

    settings = get_settings()
    with SessionLocal() as db:
        station = Station(slug="dl", title="Download", feed_url="https://example.org/feed")
        db.add(station)
        db.flush()
        episode = Episode(
            station_id=station.id,
            guid="ep-dl",
            title="One",
            published_at=datetime(2024, 1, 2, 10, 0, tzinfo=UTC),
            source_url="https://example.org/one.wav",
            status="pending",
        )
        db.add(episode)
        db.commit()
        episode_id = episode.id

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        assert feeds.download_episode(episode_id, client=client) is True
    with SessionLocal() as db:
        episode = db.get(Episode, episode_id)
        assert episode is not None
        assert episode.status == "ready"
        assert episode.filename == f"{episode_id:06d}.mp3"
        assert episode.duration_seconds and episode.duration_seconds > 0.5
        assert episode.size_bytes and episode.size_bytes > 0
        assert episode.bitrate_kbps == 64
        assert episode.channels == 1
        path = settings.media_dir / str(station.id) / episode.filename
        assert path.exists()
    assert settings.tmp_dir.exists()
    tags = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format_tags=title,artist,album,date",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    import json

    parsed = json.loads(tags.stdout)["format"]["tags"]
    assert parsed["title"] == "One"
    assert parsed["artist"] == "Download"
    assert parsed["album"] == "Download"
    assert parsed["date"].startswith("2024-01-02")
