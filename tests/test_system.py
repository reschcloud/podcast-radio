# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from tests.test_web import _csrf, _login


def test_pwa_manifest_service_worker_and_icons_are_public(client):
    manifest = client.get("/manifest.webmanifest")
    assert manifest.status_code == 200
    assert manifest.headers["content-type"].startswith("application/manifest+json")
    data = manifest.json()
    assert data["start_url"] == "/"
    assert data["scope"] == "/"
    assert data["display"] == "standalone"
    assert data["theme_color"] == "#c97a45"
    assert data["background_color"] == "#111214"
    icons = data["icons"]
    assert len(icons) == 3
    assert all(icon["type"] == "image/png" for icon in icons)
    assert any(icon.get("purpose") == "maskable" for icon in icons)
    assert all("favicon.svg" not in icon["src"] for icon in icons)

    worker = client.get("/sw.js")
    assert worker.status_code == 200
    assert "text/javascript" in worker.headers["content-type"]
    assert "__VERSION__" not in worker.text and "__ROOT__" not in worker.text
    assert "/offline" in worker.text

    offline = client.get("/offline")
    assert offline.status_code == 200
    assert "cannot reach the server" in offline.text

    apple = client.get("/apple-touch-icon.png")
    assert apple.status_code == 200
    assert apple.headers["content-type"] == "image/png"
    assert apple.content[:8] == b"\x89PNG\r\n\x1a\n"
    assert client.get("/favicon.ico").status_code == 200


def test_pages_link_pwa_and_high_resolution_artwork(client):
    page = client.get("/")
    assert 'rel="manifest"' in page.text
    assert 'rel="apple-touch-icon"' in page.text
    assert 'data-artwork-1024="/static/icons/artwork-1024.png' in page.text
    assert 'data-artwork-512="/static/icons/icon-512.png' in page.text
    assert 'data-artwork-192="/static/icons/icon-192.png' in page.text
    assert "apple-mobile-web-app-capable" in page.text
    js = client.get("/static/app.js").text
    assert "data-artwork-1024" in js
    assert "artwork: artworkList()" in js
    assert 'src: "static/favicon.svg"' not in js


def test_system_log_records_events_and_shows_them_in_settings(client):
    from app import events

    # The startup event is already there.
    assert any(event["kind"] == "app_started" for event in events.recent())

    # A failed sign-in is recorded.
    page = client.get("/login")
    client.post(
        "/login",
        data={
            "_csrf": _csrf(page.text),
            "username": "admin",
            "password": "wrong-password",
            "next": "/",
        },
    )
    assert events.recent()[0]["kind"] == "login_failed"

    _login(client)
    settings = client.get("/admin/settings")
    assert settings.status_code == 200
    assert "System log" in settings.text
    assert "Signed in from" in settings.text
    assert "Sign-in from" in settings.text
    assert "started." in settings.text


def test_system_log_prunes_old_events_and_failed_writes_do_not_raise(client, monkeypatch):
    from app import events
    from app.db import SessionLocal
    from app.models import Event

    with SessionLocal() as db:
        db.add(
            Event(
                at=datetime.now(UTC) - timedelta(days=events.EVENT_DAYS + 1),
                kind="login_ok",
                level="ok",
                data="{}",
            )
        )
        db.commit()
    events.record("logout", "info", ip="127.0.0.1")
    with SessionLocal() as db:
        remaining = db.scalars(select(Event)).all()
    assert all(event.kind != "login_ok" for event in remaining)
    assert any(event.kind == "logout" for event in remaining)

    def broken_session():
        raise RuntimeError("database down")

    monkeypatch.setattr(events, "SessionLocal", broken_session)
    events.record("logout", "info")  # must not raise


def test_stats_sampler_and_summary(isolated, monkeypatch):
    from app import activity, stats
    from app.db import SessionLocal
    from app.models import Stat

    times = iter([(100, 200), (150, 400)])
    monkeypatch.setattr(stats, "_cpu_times", lambda proc="/proc/stat": next(times))
    monkeypatch.setattr(activity, "memory_usage", lambda: (40, 100))
    monkeypatch.setattr(activity, "temperature_c", lambda: 55.0)
    sampler = stats.Sampler()
    assert sampler.maybe_sample(now=0)["cpu_pct"] is None
    # Same bucket does nothing.
    assert sampler.maybe_sample(now=10) is None
    row = sampler.maybe_sample(now=300)
    assert row["cpu_pct"] == 25.0
    assert row["mem_pct"] == 40.0
    assert row["temp_c"] == 55.0
    assert row["disk_pct"] is not None
    with SessionLocal() as db:
        saved = db.scalars(select(Stat)).all()
    assert len(saved) == 1 and saved[0].ts == 300

    data = stats.summary("24h", now=600)
    assert data["total"]["samples"] == 1
    assert data["total"]["cpu_avg"] == 25.0
    assert data["total"]["temp_max"] == 55.0
    assert data["latest_cpu"] == 25.0
    assert any(value == 25.0 for _ts, value in data["cpu"])

    with SessionLocal() as db:
        db.add(Stat(ts=0, cpu_pct=1.0))
        db.commit()
        sampler.prune(db, now=stats.KEEP_DAYS * 86400 + 1000)
        assert db.scalar(select(Stat).where(Stat.ts == 0)) is None


def test_settings_shows_usage_charts_and_range(client):
    from app import stats
    from app.db import SessionLocal
    from app.models import Stat

    ts = int(time.time() // 300 * 300)
    with SessionLocal() as db:
        db.add(Stat(ts=ts, cpu_pct=25.0, load=0.5, mem_pct=40.0, temp_c=55.0, disk_pct=60.0))
        db.commit()
    _login(client)
    page = client.get("/admin/settings")
    assert page.status_code == 200
    assert "System load" in page.text
    assert "usage-bar" in page.text
    assert "chart-svg" in page.text
    assert "Average: 25 %" in page.text
    assert "Highest: 55 °C" in page.text
    assert 'href="?range=30d#system"' in page.text
    page30 = client.get("/admin/settings?range=30d")
    assert page30.status_code == 200
    assert 'href="?range=30d#system" aria-current="page"' in page30.text
    assert stats.RANGES["30d"][2] == 3600


def test_settings_empty_system_charts_text(client):
    _login(client)
    page = client.get("/admin/settings")
    assert "No performance data yet" in page.text
