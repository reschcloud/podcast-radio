# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

from __future__ import annotations

import httpx
from sqlalchemy import select

from app import feeds
from app.db import SessionLocal
from app.models import Episode, Station


def _rss(entries: list[tuple[str, str]], generator: str = "WordPress 6.5") -> bytes:
    items = "".join(
        f"<item><title>{title}</title><guid>{guid}</guid>"
        f"<pubDate>Mon, 01 Jan 2024 10:00:00 GMT</pubDate>"
        f'<enclosure url="https://example.org/{guid}.mp3" type="audio/mpeg"/></item>'
        for guid, title in entries
    )
    return (
        '<?xml version="1.0"?><rss version="2.0"><channel>'
        f"<title>Test Podcast</title><description>A test feed</description>"
        f"<generator>{generator}</generator>{items}</channel></rss>"
    ).encode()


def _client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_wordpress_pagination_stops_on_empty_404_page():
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        if "paged=1" not in str(request.url) and "paged=" in str(request.url):
            return httpx.Response(404, content=_rss([], generator="WordPress 6.5"))
        return httpx.Response(200, content=_rss([("ep1", "Episode one"), ("ep2", "Episode two")]))

    with _client(handler) as client:
        data = feeds.fetch_feed(
            "https://example.org/feed/mp3",
            client=client,
            delay=0,
            retry_delay=0,
        )
    assert data.title == "Test Podcast"
    assert [entry.guid for entry in data.entries] == ["ep1", "ep2"]
    assert len(requested) == 3  # page 1 + two empty pages


def test_non_wordpress_feed_only_fetches_page_one():
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(str(request.url))
        return httpx.Response(200, content=_rss([("ep1", "Episode one")], generator="Podbean"))

    with _client(handler) as client:
        data = feeds.fetch_feed(
            "https://example.org/feed.xml", client=client, delay=0, retry_delay=0
        )
    assert [entry.guid for entry in data.entries] == ["ep1"]
    assert len(requested) == 1


def test_with_page_preserves_query():
    assert feeds._with_page("https://x.org/feed?lang=de", 2).endswith("?lang=de&paged=2")
    assert feeds._with_page("https://x.org/feed?paged=3", 1) == "https://x.org/feed"


def test_preview_feed_counts_audio_entries():
    rss = (
        b'<?xml version="1.0"?><rss version="2.0"><channel>'
        b"<title>Preview Podcast</title><description>Desc</description>"
        b"<item><title>With audio</title><guid>a</guid>"
        b'<enclosure url="https://example.org/a.mp3" type="audio/mpeg"/></item>'
        b"<item><title>Without audio</title><guid>b</guid></item>"
        b"</channel></rss>"
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=rss)

    with _client(handler) as client:
        preview = feeds.preview_feed("https://example.org/feed.xml", client=client)
    assert preview.title == "Preview Podcast"
    assert preview.entry_count == 1


def test_refresh_station_adds_pending_episode_once(isolated):
    with SessionLocal() as db:
        station = Station(
            slug="test", title="Test", feed_url="https://example.org/feed", enabled=True
        )
        db.add(station)
        db.commit()
        station_id = station.id

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=_rss([("ep1", "Episode one")]))

    with _client(handler) as client:
        assert feeds.refresh_station(station_id, client=client) == 1
        assert feeds.refresh_station(station_id, client=client) == 0
    with SessionLocal() as db:
        episodes = db.scalars(select(Episode).where(Episode.station_id == station_id)).all()
        assert len(episodes) == 1
        assert episodes[0].status == "pending"
        station = db.get(Station, station_id)
        assert station is not None
        assert station.last_error == ""
        assert station.last_refresh_at is not None
