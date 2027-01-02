# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

from __future__ import annotations

import re

import httpx
from sqlalchemy import select

from app import feeds, podcastsearch
from app.db import SessionLocal
from app.models import Episode, Station

CSRF = re.compile(r'name="_csrf" value="([^"]+)"')


def _csrf(html: str) -> str:
    match = CSRF.search(html)
    assert match is not None
    return match.group(1)


def _login(client, password: str = "password12345"):
    page = client.get("/login")
    assert page.status_code == 200
    token = _csrf(page.text)
    response = client.post(
        "/login",
        data={"_csrf": token, "password": password, "next": "/admin"},
        follow_redirects=False,
    )
    assert response.status_code == 303
    return response


def _settings_form(client, **changes: str) -> dict[str, str]:
    """All fields of the settings page with valid values."""
    return {
        "_csrf": _csrf(client.get("/admin/settings").text),
        "episode_limit": "20",
        "bitrate": "64",
        "channels": "1",
        "prebuffer_seconds": "30",
        "refresh_minutes": "60",
        "download_limit_mbps": "0",
        "min_free_mb": "500",
        "stream_cache_mb": "500",
        **changes,
    }


def test_healthz(client):
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_player_is_public_and_admin_requires_login(client):
    from app import __version__

    response = client.get("/")
    assert response.status_code == 200
    assert "Podcast Radio" in response.text
    footer = response.text.split('<footer class="footer">', 1)[1].split("</footer>", 1)[0]
    assert footer.strip() == f'<span class="footer-version">{__version__}</span>'
    admin = client.get("/admin", follow_redirects=False)
    assert admin.status_code == 303
    assert admin.headers["location"].startswith("/login?next=")


def test_login_and_station_management(client):
    _login(client)
    page = client.get("/admin")
    assert page.status_code == 200
    assert 'name="prune_on_low_storage"' in client.get("/admin/stations/new").text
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

    # Editing works on the combined detail/edit page.
    edit_page = client.get(location)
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
    detail_after = client.get(location)
    assert detail_after.text.find("Renamed Podcast") != -1
    assert '<code id="slug-preview"' in detail_after.text
    assert "/stream/renamed-podcast.mp3" in detail_after.text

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


def test_podcast_search_endpoint(client, monkeypatch):
    _login(client)
    page = client.get("/admin/stations/new")
    assert "search-podcasts" in page.text
    token = _csrf(page.text)
    result = podcastsearch.PodcastResult(
        title="Demo Podcast",
        author="Demo Author",
        feed_url="https://example.org/feed.xml",
        episode_count=42,
        genre="Tech",
    )
    monkeypatch.setattr(podcastsearch, "search_podcasts", lambda query: [result])
    response = client.post("/admin/stations/search", data={"_csrf": token, "query": "demo"})
    assert response.status_code == 200
    data = response.json()
    assert data["ok"] is True
    assert data["results"] == [
        {
            "title": "Demo Podcast",
            "author": "Demo Author",
            "feed_url": "https://example.org/feed.xml",
            "episode_count": 42,
            "genre": "Tech",
        }
    ]

    short = client.post("/admin/stations/search", data={"_csrf": token, "query": "a"})
    assert short.status_code == 400
    assert short.json()["ok"] is False

    monkeypatch.setattr(
        podcastsearch,
        "search_podcasts",
        lambda query: (_ for _ in ()).throw(podcastsearch.SearchError("boom")),
    )
    failed = client.post("/admin/stations/search", data={"_csrf": token, "query": "demo"})
    assert failed.status_code == 200
    assert failed.json()["ok"] is False
    assert "boom" in failed.json()["message"]

    no_csrf = client.post("/admin/stations/search", data={"query": "demo"})
    assert no_csrf.status_code == 403


def test_podcast_search_can_be_switched_off(client, monkeypatch):
    from app.config import get_settings

    _login(client)
    monkeypatch.setattr(get_settings(), "podcast_search", False)
    page = client.get("/admin/stations/new")
    assert "search-podcasts" not in page.text
    token = _csrf(page.text)
    response = client.post("/admin/stations/search", data={"_csrf": token, "query": "demo"})
    assert response.status_code == 403
    assert response.json()["ok"] is False


def test_feed_url_test_endpoint(client, monkeypatch):
    _login(client)
    page = client.get("/admin/stations/new")
    token = _csrf(page.text)
    monkeypatch.setattr(
        feeds, "preview_feed", lambda url: feeds.FeedPreview(title="Demo", entry_count=3)
    )
    ok = client.post(
        "/admin/stations/test-url",
        data={"_csrf": token, "feed_url": "https://example.org/feed.xml"},
    )
    assert ok.status_code == 200
    data = ok.json()
    assert data["ok"] is True
    assert "Demo" in data["message"] and "3" in data["message"]

    bad = client.post(
        "/admin/stations/test-url",
        data={"_csrf": token, "feed_url": "ftp://example.org/feed.xml"},
    )
    assert bad.status_code == 400
    assert bad.json()["ok"] is False

    monkeypatch.setattr(
        feeds, "preview_feed", lambda url: feeds.FeedPreview(title="", entry_count=0)
    )
    empty = client.post(
        "/admin/stations/test-url",
        data={"_csrf": token, "feed_url": "https://example.org/empty.xml"},
    )
    assert empty.status_code == 200
    assert empty.json()["ok"] is False

    def fail(url):
        raise feeds.FeedError("boom")

    monkeypatch.setattr(feeds, "preview_feed", fail)
    failed = client.post(
        "/admin/stations/test-url",
        data={"_csrf": token, "feed_url": "https://example.org/broken.xml"},
    )
    assert failed.status_code == 200
    assert failed.json()["ok"] is False
    assert "boom" in failed.json()["message"]

    no_csrf = client.post(
        "/admin/stations/test-url", data={"feed_url": "https://example.org/feed.xml"}
    )
    assert no_csrf.status_code == 403


def test_status_dots_for_pending_and_storage_limit(client, monkeypatch):
    from app import feeds
    from app.db import SessionLocal
    from app.models import Episode, Station

    with SessionLocal() as db:
        station = Station(
            slug="pending-station",
            title="Pending",
            feed_url="https://example.org/feed.xml",
            enabled=True,
        )
        db.add(station)
        db.flush()
        db.add(
            Episode(
                station_id=station.id,
                guid="pending-1",
                title="Pending episode",
                source_url="https://example.org/1.mp3",
                status="pending",
            )
        )
        db.commit()
    page = client.get("/")
    assert "status-dots" not in page.text  # listeners do not see the status dots
    _login(client)
    page = client.get("/")
    assert "status-dots" in page.text
    assert 'status-dot orange"></span>' in page.text
    assert "1 download pending" in page.text
    assert 'status-dot red" hidden' in page.text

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
    page = client.get("/")
    assert 'status-dot red"></span>' in page.text
    assert "Storage is full" in page.text


def test_status_dot_for_update_notice(client, monkeypatch):
    from app import updatecheck

    monkeypatch.setattr(
        updatecheck,
        "notice",
        lambda: updatecheck.Notice(
            version="9.9.9",
            url="https://example.org/releases",
            command="./setup.sh update",
        ),
    )
    _login(client)
    page = client.get("/")
    assert 'status-dot orange"></span>' in page.text
    assert "Version 9.9.9 is available." in page.text


def test_status_dot_for_recently_pruned_episodes(client, monkeypatch):
    from datetime import UTC, datetime

    from app import appsettings
    from app.db import SessionLocal

    with SessionLocal() as db:
        appsettings.set_setting(db, "storage_pruned_at", datetime.now(UTC).isoformat())
        appsettings.set_setting(db, "storage_pruned_count", "2")
        db.commit()
    _login(client)
    page = client.get("/")
    assert 'status-dot orange"></span>' in page.text
    assert "2 episodes deleted because storage is low" in page.text


def test_telegram_settings_route(client):
    from app import appsettings
    from app.db import SessionLocal

    _login(client)
    page = client.get("/admin/settings")
    assert page.status_code == 200
    assert 'name="telegram_bot_token"' in page.text
    assert 'name="telegram_chat_id"' in page.text
    saved = client.post(
        "/admin/settings",
        data=_settings_form(client, telegram_bot_token="123:abc", telegram_chat_id="42"),
        follow_redirects=False,
    )
    assert saved.status_code == 303
    with SessionLocal() as db:
        assert appsettings.get_setting(db, "telegram_bot_token") == "123:abc"
        assert appsettings.get_setting(db, "telegram_chat_id") == "42"

    invalid = client.post(
        "/admin/settings",
        data=_settings_form(client, telegram_bot_token="only-token", telegram_chat_id=""),
        follow_redirects=False,
    )
    assert invalid.status_code == 400
    with SessionLocal() as db:
        assert appsettings.get_setting(db, "telegram_chat_id") == "42"

    # The stored token is never sent back to the browser.
    page = client.get("/admin/settings")
    assert "123:abc" not in page.text

    # An empty token field keeps the stored token.
    kept = client.post(
        "/admin/settings",
        data=_settings_form(client, telegram_bot_token="", telegram_chat_id="43"),
        follow_redirects=False,
    )
    assert kept.status_code == 303
    with SessionLocal() as db:
        assert appsettings.get_setting(db, "telegram_bot_token") == "123:abc"
        assert appsettings.get_setting(db, "telegram_chat_id") == "43"

    cleared = client.post(
        "/admin/settings",
        data=_settings_form(client, telegram_bot_token="", telegram_chat_id="43", telegram_off="1"),
        follow_redirects=False,
    )
    assert cleared.status_code == 303
    with SessionLocal() as db:
        assert appsettings.get_setting(db, "telegram_bot_token") == ""
        assert appsettings.get_setting(db, "telegram_chat_id") == ""


def test_stream_settings_route(client):
    from app import appsettings
    from app.db import SessionLocal

    _login(client)
    page = client.get("/admin/settings")
    assert page.status_code == 200
    for field in ("prebuffer_seconds", "refresh_minutes", "download_limit_mbps", "min_free_mb"):
        assert f'name="{field}"' in page.text
    assert "Download limit (Mbit/s, 0 = no limit)" in page.text
    reserve_field = page.text.split('name="min_free_mb"', 1)[1].split(">", 1)[0]
    assert 'autocomplete="off"' in reserve_field
    assert 'data-lpignore="true"' in reserve_field
    assert 'data-1p-ignore="true"' in reserve_field
    assert 'data-bwignore="true"' in reserve_field
    saved = client.post(
        "/admin/settings",
        data=_settings_form(
            client,
            prebuffer_seconds="45",
            refresh_minutes="30",
            download_limit_mbps="0.5",
            min_free_mb="250",
        ),
        follow_redirects=False,
    )
    assert saved.status_code == 303
    with SessionLocal() as db:
        assert appsettings.get_int(db, "prebuffer_seconds", 0) == 45
        assert appsettings.get_int(db, "refresh_minutes", 0) == 30
        assert appsettings.get_int(db, "download_limit_kbps", 0) == 500
        assert appsettings.get_int(db, "min_free_mb", 0) == 250
    invalid = client.post(
        "/admin/settings",
        data=_settings_form(
            client,
            prebuffer_seconds="1",
            refresh_minutes="30",
            download_limit_mbps="0.5",
            min_free_mb="250",
        ),
        follow_redirects=False,
    )
    assert invalid.status_code == 400
    with SessionLocal() as db:
        assert appsettings.get_int(db, "prebuffer_seconds", 0) == 45


def test_changing_admin_password_in_env_invalidates_session(client, monkeypatch):
    from app.config import get_settings

    _login(client)
    settings_page = client.get("/admin/settings")
    assert settings_page.status_code == 200
    assert 'name="settings_theme"' in settings_page.text
    monkeypatch.setattr(get_settings(), "admin_password", "brand-new-password-123")
    assert client.get("/admin", follow_redirects=False).status_code == 303
    _login(client, password="brand-new-password-123")
    assert client.get("/admin").status_code == 200


def test_settings_page_has_one_save_button_and_saves_all_or_nothing(client):
    from app import appsettings

    _login(client)
    page = client.get("/admin/settings").text
    assert page.count("data-save") == page.count(">Save</button>") == 1
    for field in _settings_form(client):
        assert field == "_csrf" or f'form="settings-form" name="{field}"' in page
    wrong = _settings_form(client, episode_limit="7", bitrate="999", telegram_bot_token="1:geheim")
    response = client.post("/admin/settings", data=wrong)
    assert response.status_code == 400
    # The entered values stay on the page (never the token), nothing is saved.
    assert 'value="7"' in response.text and 'data-save="unsaved"' in response.text
    assert "1:geheim" not in response.text
    with SessionLocal() as db:
        assert appsettings.get_int(db, "episode_limit", 20) == 20
    client.post("/admin/settings", data=_settings_form(client, episode_limit="7"))
    with SessionLocal() as db:
        assert appsettings.get_int(db, "episode_limit", 20) == 7


def test_station_pages_have_one_save_button(client):
    _login(client)
    assert client.get("/admin/stations/new").text.count("data-save=") == 1
    with SessionLocal() as db:
        station = Station(slug="one", title="One", feed_url="https://example.org/feed")
        db.add(station)
        db.commit()
        station_id = station.id
    page = client.get(f"/admin/stations/{station_id}").text
    assert page.count("data-save") == page.count(">Save</button>") == 1


def test_zoom_is_off(client):
    assert "user-scalable=no" in client.get("/").text
