# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs

import httpx

from app import appsettings, feeds, notify
from app.db import SessionLocal
from app.models import Episode, Station


def _configure(token: str = "123:test-token", chat_id: str = "42") -> None:
    with SessionLocal() as db:
        appsettings.set_setting(db, "telegram_bot_token", token)
        appsettings.set_setting(db, "telegram_chat_id", chat_id)
        db.commit()


def test_telegram_disabled_without_configuration(isolated):
    def fail(request):
        raise AssertionError("no HTTP request expected")

    with httpx.Client(transport=httpx.MockTransport(fail)) as client:
        assert notify.notify_disruption("feed:1", "message", client=client) is False


def test_telegram_notification_and_cooldown(isolated):
    _configure()
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"ok": True})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        assert notify.notify_disruption("feed:1", "first", client=client)
        assert not notify.notify_disruption("feed:1", "second", client=client)
        assert notify.notify_disruption("storage_low", "third", client=client)
        assert len(requests) == 2
        form = parse_qs(requests[0].content.decode())
        assert form["chat_id"] == ["42"]
        assert form["parse_mode"] == ["HTML"]
        lines = form["text"][0].split("\n")
        assert lines[0] == "<b>Podcast-Radio</b>"
        assert lines[1] == ""
        assert lines[2].endswith(" first") and lines[2].startswith("📡 ")
        assert lines[3] == ""
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}", lines[4])
        assert len(lines) == 5
        assert str(requests[0].url).endswith("/sendMessage")
        assert requests[0].headers["user-agent"].startswith("podcast-radio/")

        with SessionLocal() as db:
            state = json.loads(appsettings.get_setting(db, "notification_state", "{}"))
            state["feed:1"] = (datetime.now(UTC) - timedelta(minutes=61)).isoformat()
            appsettings.set_setting(db, "notification_state", json.dumps(state))
            db.commit()
        assert notify.notify_disruption("feed:1", "fourth", client=client)
    assert len(requests) == 3


def test_feed_failure_notifies(isolated, monkeypatch):
    calls: list[tuple[str, str]] = []
    monkeypatch.setattr(
        feeds.notify,
        "condition_started",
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
    assert calls == []  # one failure is often a short fault
    with pytest.raises(feeds.FeedError):
        feeds.refresh_station(station_id)
    assert calls == [("feed:1", "Feed refresh failed for Broken: network down")]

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
    assert calls[-1][0] == "storage"
    assert "downloads paused" in calls[-1][1]


def _age_state(minutes: int) -> None:
    """Move all stored times back."""
    with SessionLocal() as db:
        state = json.loads(appsettings.get_setting(db, "notification_state", "{}"))
        for key, value in state.items():
            prefix = notify.OPEN if value.startswith(notify.OPEN) else ""
            if not value.isdigit():
                moment = datetime.fromisoformat(value.removeprefix(prefix))
                state[key] = prefix + (moment - timedelta(minutes=minutes)).isoformat()
        appsettings.set_setting(db, "notification_state", json.dumps(state))
        db.commit()


def test_condition_is_reported_once_until_it_ends(isolated, monkeypatch):
    _configure()
    sent: list[str] = []
    monkeypatch.setattr(notify, "send_telegram", lambda message, **k: not sent.append(message))
    monkeypatch.setattr(notify, "_send_after", 0.0)
    assert notify.condition_started("storage", "low")
    _age_state(48 * 60)
    assert not notify.condition_started("storage", "low")
    notify.condition_ended("storage")
    assert notify.condition_started("storage", "low again")
    # Back within the cooldown: no message for a condition that comes and goes.
    notify.condition_ended("storage")
    assert not notify.condition_started("storage", "low")
    assert sent == ["low", "low again"]


def test_held_back_messages_are_counted(isolated, monkeypatch):
    _configure()
    sent: list[str] = []
    monkeypatch.setattr(notify, "send_telegram", lambda message, **k: not sent.append(message))
    monkeypatch.setattr(notify, "_send_after", 0.0)
    for name in "abc":
        notify.notify_disruption("download:1", name)
    _age_state(61)
    notify.notify_disruption("download:1", "d")
    assert sent == ["a", "d (2 more since the last message.)"]


def test_failed_delivery_pauses_sending(isolated, monkeypatch):
    _configure()
    tries: list[str] = []
    monkeypatch.setattr(notify, "send_telegram", lambda message, **k: bool(tries.append(message)))
    monkeypatch.setattr(notify, "_send_after", 0.0)
    for _ in range(5):
        assert not notify.condition_started("storage", "low")
    assert len(tries) == 1
    notify._send_after = 0.0
    monkeypatch.setattr(notify, "send_telegram", lambda message, **k: True)
    assert notify.condition_started("storage", "low")  # not lost


def test_telegram_message_formatting_and_escaping():
    from app.notify import format_message

    now = datetime(2026, 12, 16, 13, 30, tzinfo=UTC)
    text = format_message("Feed & download <broken>", "📡", now=now)
    lines = text.split("\n")
    assert lines == [
        "<b>Podcast-Radio</b>",
        "",
        "📡 Feed &amp; download &lt;broken&gt;",
        "",
        "2026-12-16 13:30",
    ]


def test_worker_error_is_reported_once_until_the_work_runs_again(isolated, monkeypatch):
    from app import events
    from app import worker as worker_module

    started, ended, recorded = [], [], []
    monkeypatch.setattr(notify, "condition_started", lambda key, message: started.append(key))
    monkeypatch.setattr(notify, "condition_ended", ended.append)
    monkeypatch.setattr(events, "record", lambda kind, *a, **k: recorded.append(kind))
    worker = worker_module.Worker()
    for _ in range(20):
        worker._tick_failed(RuntimeError("x"))
        worker._tick_ok()
    assert recorded == ["worker_error"] and ended == []
    for _ in range(worker_module.GOOD_TICKS):
        worker._tick_ok()
    worker._tick_failed(RuntimeError("x"))
    assert ended and recorded == ["worker_error"] * 2
