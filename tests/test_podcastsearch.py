# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

from __future__ import annotations

import httpx
import pytest

from app import podcastsearch
from app.config import Settings


def test_search_podcasts_parses_itunes_results():
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["user_agent"] = request.headers.get("user-agent")
        return httpx.Response(
            200,
            json={
                "resultCount": 3,
                "results": [
                    {
                        "collectionName": "Audiodump",
                        "artistName": "Malik und Johnny",
                        "feedUrl": "https://audiodump.de/feed/mp3/",
                        "trackCount": 123,
                        "primaryGenreName": "Comedy",
                    },
                    {
                        "collectionName": "No Feed",
                        "artistName": "Nobody",
                    },
                    {
                        "trackName": "Second Show",
                        "feedUrl": "https://example.org/second.xml",
                        "artistName": "",
                    },
                    {
                        "collectionName": "Audiodump duplicate",
                        "feedUrl": "https://audiodump.de/feed/mp3",
                        "trackCount": 1,
                    },
                ],
            },
        )

    settings = Settings(podcast_search=True, search_country="AT")
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        results = podcastsearch.search_podcasts("audiodump", client=client, settings=settings)
    assert [result.title for result in results] == ["Audiodump", "Second Show"]
    assert results[0].author == "Malik und Johnny"
    assert results[0].feed_url == "https://audiodump.de/feed/mp3/"
    assert results[0].episode_count == 123
    assert results[0].genre == "Comedy"
    assert results[1].author == ""
    assert results[1].genre == ""
    assert "media=podcast" in captured["url"]
    assert "entity=podcast" in captured["url"]
    assert "country=AT" in captured["url"]
    assert "term=audiodump" in captured["url"]
    assert captured["user_agent"].startswith("podcast-radio/")


def test_search_podcasts_can_be_disabled():
    settings = Settings(podcast_search=False)
    with pytest.raises(podcastsearch.SearchError):
        podcastsearch.search_podcasts("audiodump", settings=settings)


def test_search_podcasts_rejects_short_term():
    with pytest.raises(podcastsearch.SearchError):
        podcastsearch.search_podcasts("a")
