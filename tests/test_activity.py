# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

from __future__ import annotations

import pytest

from tests.test_web import _login


@pytest.fixture
def clean_activity():
    from app import activity

    activity.download_finished()
    activity._streams.clear()
    yield activity
    activity.download_finished()
    activity._streams.clear()


def test_stream_counter_per_station(clean_activity):
    activity = clean_activity
    activity.stream_started("Mix")
    activity.stream_started("Mix")
    activity.stream_started("Audiodump")
    assert activity.active_streams() == 3
    assert activity.streams_by_station() == [("Mix", 2), ("Audiodump", 1)]
    activity.stream_ended("Mix")
    activity.stream_ended("Audiodump")
    assert activity.streams_by_station() == [("Mix", 1)]


def test_memory_from_cgroup_ignores_page_cache(tmp_path):
    from app import activity

    (tmp_path / "memory.max").write_text("1000\n")
    (tmp_path / "memory.current").write_text("950\n")
    (tmp_path / "memory.stat").write_text("anon 500\ninactive_file 300\n")
    assert activity._memory_percent(tmp_path, tmp_path / "missing") == 65


def test_memory_from_meminfo_without_cgroup_limit(tmp_path):
    from app import activity

    (tmp_path / "memory.max").write_text("max\n")
    meminfo = tmp_path / "meminfo"
    meminfo.write_text("MemTotal:  1000 kB\nMemFree: 10 kB\nMemAvailable:  50 kB\n")
    assert activity._memory_percent(tmp_path, meminfo) == 95


def test_activity_endpoint_needs_login(client):
    response = client.get("/admin/activity", follow_redirects=False)
    assert response.status_code in (302, 303, 307)


def test_top_bar_shows_download_stream_and_load(client, clean_activity, monkeypatch):
    activity = clean_activity
    clock = {"now": 100.0}
    monkeypatch.setattr(activity.time, "monotonic", lambda: clock["now"])
    _login(client)
    data = client.get("/admin/activity").json()
    assert data["activity"]["download"]["active"] is False
    assert data["activity"]["streams"]["active"] is False
    assert data["activity"]["load"]["active"] is True
    assert "No episodes are being converted" in data["activity"]["load"]["tooltip"]

    activity.download_started(1, "Episode One", "Test Station")
    activity.download_progress(0, 100 * 1024 * 1024)
    clock["now"] += 1.0
    activity.download_progress(1_000_000, 100_000_000)
    activity.stream_started("Mix")
    monkeypatch.setattr(
        activity,
        "system_load",
        lambda: activity.SystemLoad(cpu_percent=97, memory_percent=40, temperature_c=52.5),
    )
    data = client.get("/admin/activity").json()
    download = data["activity"]["download"]
    assert download["active"] is True
    assert "Downloading Episode One (Test Station)" in download["tooltip"]
    assert "Incoming traffic: 8.00 Mbit/s" in download["tooltip"]
    assert "downloads pending" in download["tooltip"]
    assert "\n" in download["tooltip"]
    assert " · " not in download["tooltip"]
    assert data["activity"]["load"]["transcoding"] is False
    assert data["activity"]["streams"]["tooltip"] == "1 stream: Mix (1)"
    assert data["activity"]["load"]["active"] is True
    assert data["activity"]["load"]["busy"] is True
    assert "CPU load: 97 %" in data["activity"]["load"]["tooltip"]
    assert "Memory in use: 40 %" in data["activity"]["load"]["tooltip"]
    assert "Temperature: 52.5 °C" in data["activity"]["load"]["tooltip"]
    assert "\n" in data["activity"]["load"]["tooltip"]
    assert " · " not in data["activity"]["load"]["tooltip"]

    page = client.get("/admin")
    assert 'data-activity="download"' in page.text
    assert "Incoming traffic: 8.00 Mbit/s" in page.text
    assert 'data-activity="streams"' in page.text

    activity.download_phase("transcode")
    data = client.get("/admin/activity").json()
    assert data["activity"]["download"]["active"] is False
    assert data["activity"]["download"]["tooltip"] == ""
    assert "1 episode is being converted to MP3" in data["activity"]["load"]["tooltip"]
    assert data["activity"]["load"]["transcoding"] is True


def test_station_status_reports_own_download(client, clean_activity):
    from app.db import SessionLocal
    from app.models import Episode, Station

    activity = clean_activity
    with SessionLocal() as db:
        station = Station(
            title="Live", slug="live", feed_url="https://example.org/feed.xml", enabled=True
        )
        db.add(station)
        db.flush()
        episode = Episode(
            station_id=station.id,
            guid="e1",
            title="Running",
            source_url="https://example.org/1.mp3",
            status="downloading",
        )
        db.add(episode)
        db.commit()
        station_id, episode_id = station.id, episode.id
    _login(client)
    data = client.get(f"/admin/stations/{station_id}/status").json()
    assert data["downloading"] == 1
    assert data["progress"] == ""
    assert data["progress_info"] is None

    activity.download_started(episode_id, "Running", "Live")
    activity.download_progress(5_000_000, 10_000_000)
    data = client.get(f"/admin/stations/{station_id}/status").json()
    assert data["progress"].startswith("Downloading Running (Live)")
    info = data["progress_info"]
    assert info["episode_id"] == episode_id
    assert info["percent"] == 50
    assert info["total"] == 10_000_000
    page = client.get(f"/admin/stations/{station_id}")
    assert 'id="download-progress"' in page.text
    assert f'data-episode-id="{episode_id}"' in page.text
    assert "data-episode-progress" in page.text
    assert "Downloading Running (Live)" in page.text
    assert "data-progress-bar" in page.text
    assert 'value="50"' in page.text

    listing = client.get("/admin/stations/status").json()
    entry = next(item for item in listing["stations"] if item["id"] == station_id)
    assert entry["progress"]["episode_id"] == episode_id
    assert entry["progress"]["percent"] == 50


def test_worker_continues_when_a_batch_was_full(isolated, monkeypatch):
    from app import feeds, updatecheck
    from app.config import get_settings
    from app.worker import Worker

    monkeypatch.setattr(feeds, "process_reencode", lambda settings=None, limit=1: 0)
    monkeypatch.setattr(updatecheck, "check_for_update", lambda: None)
    monkeypatch.setattr(feeds, "process_pending", lambda settings=None, limit=3: 2)
    worker = Worker()
    worker._tick(get_settings())
    assert not worker._wake.is_set()

    monkeypatch.setattr(feeds, "process_pending", lambda settings=None, limit=3: 3)
    worker._tick(get_settings())
    assert worker._wake.is_set()


def test_temperature_from_sysfs(tmp_path):
    from app import activity

    thermal = tmp_path / "thermal"
    (thermal / "thermal_zone0").mkdir(parents=True)
    (thermal / "thermal_zone0" / "temp").write_text("45000\n")
    assert activity._temperature_c(thermal, tmp_path / "missing") == 45.0

    hwmon = tmp_path / "hwmon"
    (hwmon / "hwmon0").mkdir(parents=True)
    (hwmon / "hwmon0" / "temp1_input").write_text("52500\n")
    assert activity._temperature_c(tmp_path / "empty-thermal", hwmon) == 52.5


def test_station_list_switch_and_auto_refresh(client):
    from app.db import SessionLocal
    from app.models import Station

    with SessionLocal() as db:
        station = Station(
            title="Switchable",
            slug="switchable",
            feed_url="https://example.org/s.xml",
            enabled=True,
        )
        db.add(station)
        db.commit()
        station_id = station.id
    _login(client)
    page = client.get("/admin").text
    assert 'id="station-list"' in page
    assert 'data-status-url="/admin/stations/status"' in page
    assert "Storage:" not in page
    assert "data-auto-submit" in page
    assert 'data-tone="ok"><span class="dot"></span>On' not in page
    assert "Switch off: Switchable" in page
    status = client.get("/admin/stations/status").json()
    assert status["ok"] is True
    item = next(entry for entry in status["stations"] if entry["id"] == station_id)
    assert item["enabled"] is True

    detail = client.get(f"/admin/stations/{station_id}").text
    assert 'data-tone="ok"><span class="dot"></span>On' not in detail


def test_player_is_minimal_and_now_playing_is_a_setting(client):
    from app import appsettings
    from app.db import SessionLocal
    from app.models import Episode, Station

    with SessionLocal() as db:
        station = Station(
            title="Player", slug="player", feed_url="https://example.org/p.xml", enabled=True
        )
        db.add(station)
        db.flush()
        db.add(
            Episode(
                station_id=station.id,
                guid="p1",
                title="P1",
                source_url="https://example.org/p1.mp3",
                status="ready",
            )
        )
        db.commit()
    page = client.get("/")
    assert "station-btn" in page.text
    assert "data-now hidden" not in page.text  # default off
    assert 'id="stop-button"' not in page.text
    assert "station-note" not in page.text

    with SessionLocal() as db:
        appsettings.set_bool(db, "show_now_playing", True)
        db.commit()
    assert "data-now hidden" in client.get("/").text


def test_station_list_shows_status_badges(client):
    from app.db import SessionLocal
    from app.models import Episode, Station

    with SessionLocal() as db:
        station = Station(
            title="Badges", slug="badges", feed_url="https://example.org/f.xml", enabled=True
        )
        db.add(station)
        db.flush()
        for n, status in enumerate(("ready", "pending", "pending", "failed")):
            db.add(
                Episode(
                    station_id=station.id,
                    guid=f"g{n}",
                    title=f"E{n}",
                    source_url=f"https://example.org/{n}.mp3",
                    status=status,
                )
            )
        db.commit()
    _login(client)
    page = client.get("/admin").text
    assert "1/4 episodes downloaded" in page
    assert "2 pending" in page
    assert "1 failed" in page


def test_footer_github_and_update_next_to_version_not_in_player(client, monkeypatch):
    from app import updatecheck
    from app.web.common import templates

    def notice():
        return updatecheck.Notice(
            version="9.9.9", url="https://example.org/r", command="./setup.sh update"
        )

    monkeypatch.setattr(updatecheck, "notice", notice)
    monkeypatch.setitem(templates.env.globals, "update_notice", notice)
    _login(client)
    player = client.get("/").text
    assert "update-hint" not in player
    assert ">GitHub<" not in player
    admin = client.get("/admin").text
    footer = admin[admin.index('<footer class="footer">') :]
    assert footer.index(">GitHub<") < footer.index("update-hint")
