# 0010 – Podcast search via Apple Podcasts

- Status: accepted
- Date: 2026-12-15

## Context

Adding a station required knowing the podcast's RSS/Atom feed URL. Many users only know the
podcast name. The browser must not load third-party resources (STANDARD.md, section 11), and
the search fetch must be switchable so the app works fully offline.

## Decision

- `app/podcastsearch.py` queries the public Apple Podcasts/iTunes Search API
  (`https://itunes.apple.com/search?media=podcast&entity=podcast`) server-side with the
  configured storefront country (`PODCAST_RADIO_SEARCH_COUNTRY`, default `AT`) and a
  `User-Agent: podcast-radio/<version>`.
- The admin station form offers a name search; results show title and author only (no
  artwork/third-party images) and selecting one fills title and feed URL. The operator can
  still use the feed URL test and edit fields before saving.
- Switch off: `PODCAST_RADIO_PODCAST_SEARCH=false` hides the search UI and makes the endpoint
  return 403; adding stations by feed URL remains fully usable without internet access.
- No API key or installation identifier is sent.

## Consequences

- Search results depend on Apple's catalog and storefront; availability and naming can
  differ from the podcast's own feed title.
- The endpoint adds one outbound request per user search and needs a clear error message
  when Apple is unreachable.

## Alternatives considered

- **Podcast Index** – open and independent, but needs a paid/registered API key and more
  setup for a small self-hosted app.
- **Listen Notes** – requires an API key and has paid tiers.
- **Direct iTunes lookup in the browser** – would load a third-party request from the
  browser and violate the network rules and CSP.
