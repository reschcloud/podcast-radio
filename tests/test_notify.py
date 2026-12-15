# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs

import httpx

from app import appsettings, feeds, notify
from app.config import Settings
from app.db import SessionLocal
from app.models import Episode, Station


def _settings(**overrides) -> Settings:
    values = {
        "secret_key": "a-very-long-secret-key-that-is-long-enough",
        "admin_password": "password12345",
        "telegram_bot_token": "123:test-token",
        "telegram_chat_id": "42",
        "allow_insecure_defaults": True,
    }
    values.update(overrides)
    return Settings(**values)


def test_telegram_disabled_without_configuration(isolated):
    def fail(request):
        raise AssertionError("no HTTP request expected")

    with httpx.Client(transport=httpx.MockTransport(fail)) as client:
        assert (
            notify.notify_disruption(
                "feed:1",
                "message",
                settings=_settings(telegram_bot_token="", telegram_chat_id=""),
                client=client,
            )
            is False
        )


def test_telegram_notification_and_cooldown(isolated):
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"ok": True})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        assert notify.notify_disruption("feed:1", "first", settings=_settings(), client=client)
        assert not notify.notify_disruption("feed:1", "second", settings=_settings(), client=client)
        assert notify.notify_disruption("storage_low", "third", settings=_settings(), client=client)
        assert len(requests) == 2
        form = parse_qs(requests[0].content.decode())
        assert form["chat_id"] == ["42"]
        assert form["text"] == ["first"]
        assert str(requests[0].url).endswith("/sendMessage")
        assert requests[0].headers["user-agent"].startswith("podcast-radio/")

        with SessionLocal() as db:
            state = json.loads(appsettings.get_setting(db, "notification_state", "{}"))
            state["feed:1"] = (datetime.now(UTC) - timedelta(minutes=61)).isoformat()
            appsettings.set_setting(db, "notification_state", json.dumps(state))
            db.commit()
        assert notify.notify_disruption("feed:1", "fourth", settings=_settings(), client=client)
    assert len(requests) == 3


def test_feed_failure_notifies(isolated, monkeypatch):
    calls: list[tuple[str, str]] = []
    monkeypatch.setattr(
        feeds.notify,
        "notify_disruption",
        lambda key, message: calls.append((key, message)),
    )
    with SessionLocal() as db:
        station = Station(slug="broken", title="Broken", feed_url="https://example.org/feed")
        db.add(station)
        db.commit()
        station_id = station.id

    def fail(*args, **kwargs):
        raise feeds.FeedError("network down")

    monkeypatch.setattr(feeds, "fetch_feed", fail)
    import pytest

    with pytest.raises(feeds.FeedError):
        feeds.refresh_station(station_id)
    assert calls == [("feed:1", "Podcast Radio: feed refresh failed for Broken: network down")]

    monkeypatch.setattr(
        feeds,
        "storage_info",
        lambda settings=None: feeds.StorageInfo(
            total_bytes=1000,
            used_bytes=900,
            free_bytes=100,
            free_mb=0,
            free_percent=10.0,
            min_free_mb=500,
            low=True,
        ),
    )
    monkeypatch.setattr(feeds, "prune_on_low_storage_enabled", lambda db=None: False)
    with SessionLocal() as db:
        db.add(
            Episode(
                station_id=station_id,
                guid="ep-1",
                title="Episode",
                source_url="https://example.org/1.mp3",
                status="pending",
            )
        )
        db.commit()
    feeds.process_pending()
    assert calls[-1][0] == "storage_low"
    assert "downloads paused" in calls[-1][1]
