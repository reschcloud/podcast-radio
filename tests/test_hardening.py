# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

"""Limits and safeguards: private addresses, size caps, retries, login limit, streams."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select

from app import appsettings, feeds
from app.db import SessionLocal
from app.models import Episode, Station
from tests.test_web import _csrf, _login


@pytest.mark.parametrize(
    "host",
    ["127.0.0.1", "10.0.0.5", "192.168.1.1", "169.254.169.254", "::1", "::ffff:192.168.1.1"],
)
def test_private_addresses_are_blocked(host):
    with pytest.raises(feeds.BlockedAddressError):
        feeds.check_public_host(host)


def test_public_address_is_allowed():
    feeds.check_public_host("93.184.215.14")


def test_guard_follows_setting(isolated):
    request = httpx.Request("GET", "http://192.168.1.10/feed.xml")
    with pytest.raises(feeds.BlockedAddressError):
        feeds._guard_request(request)
    with SessionLocal() as db:
        appsettings.set_bool(db, "allow_private_networks", True)
        db.commit()
    feeds._guard_request(request)


def test_read_limited_stops_large_responses():
    client = httpx.Client(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, content=b"x" * 100))
    )
    with client, pytest.raises(feeds.FeedError, match="larger"):
        feeds.read_limited(
            client, "https://example.org/feed", timeout=5, max_bytes=10, deadline_seconds=5
        )


def _pending_episode() -> int:
    with SessionLocal() as db:
        station = Station(slug="dl", title="Download", feed_url="https://example.org/feed")
        db.add(station)
        db.flush()
        episode = Episode(
            station_id=station.id,
            guid="ep",
            title="One",
            source_url="https://example.org/one.mp3",
            status="pending",
        )
        db.add(episode)
        db.commit()
        return episode.id


def test_temporary_download_error_is_retried_later(isolated):
    episode_id = _pending_episode()
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(503)))
    with client:
        assert feeds.download_episode(episode_id, client=client) is False
    with SessionLocal() as db:
        episode = db.get(Episode, episode_id)
        assert episode.status == "pending"
        assert episode.attempts == 1
        assert episode.next_attempt_at is not None
    # Not due yet: the worker does not try it again immediately.
    assert feeds.process_pending() == 0


def test_permanent_download_error_fails(isolated):
    episode_id = _pending_episode()
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(404)))
    with client:
        assert feeds.download_episode(episode_id, client=client) is False
    with SessionLocal() as db:
        assert db.get(Episode, episode_id).status == "failed"


def test_retries_end_after_the_last_delay(isolated):
    episode_id = _pending_episode()
    with SessionLocal() as db:
        episode = db.get(Episode, episode_id)
        episode.attempts = len(feeds.RETRY_DELAYS_MINUTES)
        db.commit()
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(503)))
    with client:
        feeds.download_episode(episode_id, client=client)
    with SessionLocal() as db:
        assert db.get(Episode, episode_id).status == "failed"


def _post_login(client, password: str):
    token = _csrf(client.get("/login").text)
    return client.post(
        "/login",
        data={"_csrf": token, "username": "admin", "password": password, "next": "/"},
        follow_redirects=False,
    )


def test_login_limit_counts_only_failures(client):
    for _ in range(8):
        assert _post_login(client, "password12345").status_code == 303
    for _ in range(5):
        assert _post_login(client, "wrong-password").status_code == 400
    assert _post_login(client, "password12345").status_code == 429


def test_healthz_reports_stopped_worker(client, monkeypatch):
    from app.config import get_settings

    assert client.get("/healthz").status_code == 200
    monkeypatch.setattr(get_settings(), "worker_enabled", True)
    response = client.get("/healthz")
    assert response.status_code == 503
    assert response.json()["status"] == "error"


def test_toggle_station_from_list(client):
    with SessionLocal() as db:
        station = Station(
            slug="t", title="Toggle", feed_url="https://example.org/feed", enabled=False
        )
        db.add(station)
        db.commit()
        station_id = station.id
    _login(client)
    page = client.get("/admin")
    assert "Switch on" in page.text
    response = client.post(
        f"/admin/stations/{station_id}/toggle",
        data={"_csrf": _csrf(page.text)},
        follow_redirects=False,
    )
    assert response.status_code == 303
    with SessionLocal() as db:
        assert db.get(Station, station_id).enabled is True


def test_player_explains_switched_off_stations(client):
    with SessionLocal() as db:
        db.add(Station(slug="o", title="Off", feed_url="https://example.org/f", enabled=False))
        db.commit()
    page = client.get("/")
    assert "station(s) are ready but off." in page.text  # incl. the seeded examples
    assert "Switch on stations" not in page.text  # not signed in


def _ready_station(client_settings) -> str:
    with SessionLocal() as db:
        station = Station(slug="live", title="Live", feed_url="https://example.org/feed")
        db.add(station)
        db.flush()
        folder = client_settings.media_dir / str(station.id)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "1.mp3").write_bytes(b"x" * 1000)
        db.add(
            Episode(
                station_id=station.id,
                guid="1",
                title="Episode title",
                source_url="https://example.org/1.mp3",
                filename="1.mp3",
                status="ready",
                duration_seconds=10.0,
                size_bytes=1000,
                published_at=datetime.now(UTC) - timedelta(days=1),
            )
        )
        db.commit()
    return "live"


def test_now_playing_and_stream_limit(client, monkeypatch):
    from app.config import get_settings
    from app.web import player

    slug = _ready_station(get_settings())
    now = client.get(f"/stream/{slug}/now")
    assert now.status_code == 200
    assert now.json() == {"station": "Live", "episode": "Episode title"}

    monkeypatch.setattr(player, "active_streams", lambda: get_settings().max_streams)
    full = client.get(f"/stream/{slug}.mp3")
    assert full.status_code == 503


def test_session_cookie_is_secure_on_https(isolated):
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app, base_url="https://testserver") as https_client:
        response = _login(https_client)
    cookie = response.headers.get("set-cookie", "")
    assert "podcast_radio_session=" in cookie
    assert "secure" in cookie.lower()


def test_telegram_test_message(client, monkeypatch):
    from app import notify

    sent: list[str] = []
    monkeypatch.setattr(notify, "send_telegram", lambda message, **kw: sent.append(message) or True)
    with SessionLocal() as db:
        appsettings.set_setting(db, "telegram_bot_token", "123:abc")
        appsettings.set_setting(db, "telegram_chat_id", "42")
        db.commit()
    _login(client)
    page = client.get("/admin/settings")
    response = client.post(
        "/admin/settings/telegram/test", data={"_csrf": _csrf(page.text)}, follow_redirects=True
    )
    assert response.status_code == 200
    assert sent and "test message" in sent[0].lower()
    assert "Test message sent" in response.text


def test_deleting_a_station_keeps_no_episodes(client):
    from app.config import get_settings

    _ready_station(get_settings())
    with SessionLocal() as db:
        station_id = db.scalar(select(Station.id).where(Station.slug == "live"))
    _login(client)
    page = client.get(f"/admin/stations/{station_id}")
    client.post(
        f"/admin/stations/{station_id}/delete",
        data={"_csrf": _csrf(page.text), "confirmed": "1"},
    )
    assert not (get_settings().media_dir / str(station_id)).exists()
    with SessionLocal() as db:
        assert db.scalar(select(Episode.id)) is None


def test_feed_test_explains_local_address(client):
    _login(client)
    page = client.get("/admin/stations/new")
    response = client.post(
        "/admin/stations/test-url",
        data={"_csrf": _csrf(page.text), "feed_url": "http://127.0.0.1/feed.xml"},
    )
    assert response.json()["ok"] is False
    assert "local network" in response.json()["message"]
