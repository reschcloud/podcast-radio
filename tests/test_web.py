# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

from __future__ import annotations

import re

import httpx
from sqlalchemy import select

from app import feeds
from app.db import SessionLocal
from app.models import Episode, Station, User
from app.security import hash_password

CSRF = re.compile(r'name="_csrf" value="([^"]+)"')


def _csrf(html: str) -> str:
    match = CSRF.search(html)
    assert match is not None
    return match.group(1)


def _make_admin(username: str = "admin", password: str = "password12345") -> None:
    with SessionLocal() as db:
        db.add(User(username=username, password_hash=hash_password(password)))
        db.commit()


def _login(client, username: str = "admin", password: str = "password12345"):
    page = client.get("/login")
    assert page.status_code == 200
    token = _csrf(page.text)
    response = client.post(
        "/login",
        data={"_csrf": token, "username": username, "password": password, "next": "/admin"},
        follow_redirects=False,
    )
    assert response.status_code == 303
    return response


def test_healthz(client):
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_player_is_public_and_admin_requires_login(client):
    response = client.get("/")
    assert response.status_code == 200
    assert "Podcast Radio" in response.text
    admin = client.get("/admin", follow_redirects=False)
    assert admin.status_code == 303
    assert admin.headers["location"].startswith("/login?next=")


def test_login_and_station_management(client):
    _make_admin()
    _login(client)
    page = client.get("/admin")
    assert page.status_code == 200
    token = _csrf(page.text)

    # CSRF is enforced.
    bad = client.post("/admin/stations/new", data={"title": "Bad"})
    assert bad.status_code == 403

    create = client.post(
        "/admin/stations/new",
        data={
            "_csrf": token,
            "title": "My Podcast",
            "feed_url": "https://example.org/feed.xml",
            "slug": "my-podcast",
            "enabled": "1",
        },
        follow_redirects=False,
    )
    assert create.status_code == 303
    location = create.headers["location"]
    station_id = int(re.search(r"/admin/stations/(\d+)", location).group(1))

    # Refresh the feed with a mocked response.
    rss = (
        b'<?xml version="1.0"?><rss version="2.0"><channel>'
        b"<title>My Podcast</title><description>Desc</description>"
        b"<item><title>First episode</title><guid>ep-1</guid>"
        b'<enclosure url="https://example.org/ep1.mp3" type="audio/mpeg"/></item>'
        b"</channel></rss>"
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=rss)

    with httpx.Client(transport=httpx.MockTransport(handler)) as http:
        assert feeds.refresh_station(station_id, client=http) == 1

    detail = client.get(location)
    assert detail.status_code == 200
    assert "First episode" in detail.text
    assert "My Podcast" in detail.text

    # Editing works.
    edit_page = client.get(f"/admin/stations/{station_id}/edit")
    edit_token = _csrf(edit_page.text)
    edit = client.post(
        f"/admin/stations/{station_id}/edit",
        data={
            "_csrf": edit_token,
            "title": "Renamed Podcast",
            "feed_url": "https://example.org/feed.xml",
            "slug": "renamed-podcast",
            "enabled": "1",
        },
        follow_redirects=False,
    )
    assert edit.status_code == 303
    assert client.get(location).text.find("Renamed Podcast") != -1

    # Delete needs a confirmation page first.
    detail = client.get(location)
    delete_token = _csrf(detail.text)
    confirm = client.post(f"/admin/stations/{station_id}/delete", data={"_csrf": delete_token})
    assert confirm.status_code == 200
    assert "Delete station" in confirm.text
    with SessionLocal() as db:
        assert db.get(Station, station_id) is not None

    # Delete form uses a new csrf token (same session token) and confirmed=1.
    token = _csrf(confirm.text)
    deleted = client.post(
        f"/admin/stations/{station_id}/delete",
        data={"_csrf": token, "confirmed": "1"},
        follow_redirects=False,
    )
    assert deleted.status_code == 303
    with SessionLocal() as db:
        assert db.get(Station, station_id) is None
        assert db.scalar(select(Episode).where(Episode.station_id == station_id)) is None


def test_settings_password_change_and_logout(client):
    _make_admin()
    _login(client)
    settings_page = client.get("/admin/settings")
    assert settings_page.status_code == 200
    token = _csrf(settings_page.text)

    bad = client.post(
        "/admin/settings/password",
        data={
            "_csrf": token,
            "current_password": "wrong-password",
            "new_password": "newpassword12345",
            "confirm_password": "newpassword12345",
        },
        follow_redirects=True,
    )
    assert "current password is wrong" in bad.text.lower()

    changed = client.post(
        "/admin/settings/password",
        data={
            "_csrf": _csrf(bad.text),
            "current_password": "password12345",
            "new_password": "newpassword12345",
            "confirm_password": "newpassword12345",
        },
        follow_redirects=False,
    )
    assert changed.status_code == 303
    assert changed.headers["location"] == "/login"
    # Old session no longer works.
    assert client.get("/admin", follow_redirects=False).status_code == 303
    _login(client, password="newpassword12345")
    assert client.get("/admin").status_code == 200
