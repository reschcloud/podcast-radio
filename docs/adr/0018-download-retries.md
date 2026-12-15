# 0018 – Automatic retries for temporary download errors

- Status: accepted
- Date: 2026-12-15

## Context

Every download error set the episode to `failed`. Only the "Retry failed downloads" button
or a changed media URL brought it back. A short internet outage right after adding a
station therefore marked the whole backlog as failed.

## Decision

- New columns `episodes.attempts` and `episodes.next_attempt_at` (migration 0005).
- Temporary errors are network and timeout errors, HTTP 5xx, 408, 425 and 429, and a
  download that took too long. After one, the episode stays `pending` and waits 5, 15, 60,
  180, 360 and 720 minutes before the next try (`feeds.RETRY_DELAYS_MINUTES`). After the
  last try it becomes `failed`.
- Other errors (HTTP 4xx, refused address, ffmpeg errors, empty file) set `failed`
  immediately.
- `process_pending` takes only episodes whose `next_attempt_at` is empty or past. A
  successful download, the retry button and a changed media URL reset both columns.
- The station page shows the time of the next try.

## Consequences

- Outages heal without the operator; permanent errors still show as `failed`.
- A waiting episode counts as pending in the status dots.

## Alternatives considered

- **Retry everything** – a 404 would be retried for days.
- **Retry in a loop inside the download** – blocks the single worker thread.
