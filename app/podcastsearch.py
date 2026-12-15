# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

"""Server-side podcast search via the public Apple Podcasts (iTunes) Search API.

The browser never talks to Apple: results (title, author, feed URL, episode count) are
returned by our own endpoint without artwork so no third-party resources are loaded.
"""

from __future__ import annotations

from dataclasses import dataclass

import httpx

from . import __version__
from .config import Settings, get_settings

ITUNES_SEARCH_API = "https://itunes.apple.com/search"
TIMEOUT_SECONDS = 10.0
MAX_RESULTS = 10


class SearchError(Exception):
    pass


@dataclass(frozen=True)
class PodcastResult:
    title: str
    author: str
    feed_url: str
    episode_count: int | None
    genre: str


def _headers() -> dict[str, str]:
    return {"User-Agent": f"podcast-radio/{__version__}", "Accept": "application/json"}


def search_podcasts(
    query: str,
    *,
    limit: int = MAX_RESULTS,
    client: httpx.Client | None = None,
    settings: Settings | None = None,
) -> list[PodcastResult]:
    settings = settings or get_settings()
    if not settings.podcast_search:
        raise SearchError("podcast search is disabled")
    term = query.strip()
    if len(term) < 2:
        raise SearchError("search term too short")
    params = {
        "media": "podcast",
        "entity": "podcast",
        "term": term,
        "limit": str(max(1, min(limit, MAX_RESULTS))),
        "country": settings.search_country,
    }
    owns_client = client is None
    if client is None:
        client = httpx.Client(follow_redirects=True)
    try:
        response = client.get(
            ITUNES_SEARCH_API, params=params, headers=_headers(), timeout=TIMEOUT_SECONDS
        )
        response.raise_for_status()
        payload = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise SearchError(f"search request failed: {type(exc).__name__}") from exc
    finally:
        if owns_client:
            client.close()

    raw_results = payload.get("results", []) if isinstance(payload, dict) else []
    results: list[PodcastResult] = []
    seen_feeds: set[str] = set()
    if not isinstance(raw_results, list):
        return results
    for raw in raw_results:
        if not isinstance(raw, dict):
            continue
        feed_url = raw.get("feedUrl")
        title = raw.get("collectionName") or raw.get("trackName")
        if not isinstance(feed_url, str) or not feed_url.strip():
            continue
        if not isinstance(title, str) or not title.strip():
            continue
        canonical_feed = feed_url.strip().rstrip("/")
        if canonical_feed in seen_feeds:
            continue
        seen_feeds.add(canonical_feed)
        author = raw.get("artistName")
        count = raw.get("trackCount")
        genre = raw.get("primaryGenreName")
        results.append(
            PodcastResult(
                title=title.strip()[:200],
                author=author.strip()[:200] if isinstance(author, str) else "",
                feed_url=feed_url.strip()[:2000],
                episode_count=count if isinstance(count, int) and count > 0 else None,
                genre=genre.strip()[:100] if isinstance(genre, str) else "",
            )
        )
    return results[:MAX_RESULTS]
