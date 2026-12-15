# 0019 – Asynchronous streaming, listener limit and bounded playlist

- Status: accepted
- Date: 2026-12-15

## Context

`iter_stream` was a synchronous generator that slept with `time.sleep` for pacing.
Starlette runs every step of such a generator in its thread pool (40 threads), and the
stream route held a database session for the whole stream (pool of 15 connections). About
15 listeners, or anyone who opened that many connections, blocked the admin pages, the
worker and the health check. A stream whose files were all missing looped without sending
data. Every listener that reached the end of the playlist appended a new round, and the
playlist was never trimmed (ADR 0006).

## Decision

- `iter_stream` is an async generator. It paces with `asyncio.sleep` and runs database and
  file access with `run_in_threadpool`; a waiting listener holds no thread and no database
  connection. The stream route opens a short session only to find the station.
- At most `PODCAST_RADIO_MAX_STREAMS` (default 50) streams run at the same time; more get
  HTTP 503 with `Retry-After`.
- A stream ends after it skipped more entries than twice the playlist length without
  sending data. A ready episode whose file is missing goes back to `pending` and is
  downloaded again.
- The stored playlist is `{"base": n, "items": [...]}`; `base` is the absolute index of the
  first entry. `resolve_live` trims the front when the position passes 200 and keeps the
  last 20 entries. A restart of the timeline continues the absolute index. Streams count
  absolute indices, so trimming does not break them. `extend_playlist` appends a round only
  when the stored list ends where the caller's copy ends, so the list grows once per round,
  not once per listener. Old plain-list values are read as base 0.
- `/stream/<slug>/now` returns the station and the episode that is live now; the player
  shows it and passes it to the Media Session API.

## Consequences

- This changes the statement in ADR 0006 that appending rounds never trims the front; the
  rest of ADR 0006 (live timeline, prebuffer, reconnect) stays.
- Tests must drive the stream with `asyncio`.

## Alternatives considered

- **Bigger thread pool** – moves the limit, does not remove it.
- **Separate streaming server (Icecast)** – a second service and process; ADR 0006 rejected it.
