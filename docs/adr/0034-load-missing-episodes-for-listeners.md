# 0034 – Missing episodes load ahead while somebody listens

- Status: accepted
- Date: 2027-01-01

## Context

Episodes that do not fit into the storage (ADR 0033) never play, and a station with few stored
episodes repeats them often. The operator wants to hear the missing ones too, but the app must not
download anything for a station that nobody hears.

## Decision

- Setting `stream_missing` (default off) and `stream_cache_mb` (default 500, 100 to 100000).
- `app/streamcache.py` runs in the worker thread before the normal downloads. For each station
  with a listener for at least 60 seconds it loads at most one missing episode ahead, converts it
  like every download and inserts it into the live timeline (`playback.insert_next`).
- Missing means: status `deleted`, or `pending` with an error that starts with
  `feeds.STORAGE_ERROR`. Failed episodes and episodes beyond the episode limit do not count.
- A cached episode keeps its status and has `cached_at`, a file and a duration. It is never part
  of a shuffled round (`ready_ids`), of the ready counts or of the normal downloads.
- The place in the timeline is the first one that no stream has reached: streams are ahead of the
  live position by the prebuffer, plus 15 seconds margin. Streams read the timeline again after
  each episode.
- Stored and missing episodes take turns so that all play about equally often; the one that
  waited longest (`streamed_at`) is next.
- The worker deletes the file when no timeline needs it. It keeps one entry back for slow
  listeners, and it moves timelines without listeners on, so the cache empties by itself.
- While the setting is on, `make_room` keeps the unused part of the cache free in addition to
  the reserve. The cache may delete old episodes by the rules of ADR 0033 to get its room.
- After an error the station waits 5 minutes; stored episodes play meanwhile.

## Consequences

- No dropouts through the source: an episode plays only when it is complete.
- A station needs at least one stored episode to start.
- The worker also refreshes feeds and downloads; when it is busy, the missing episode comes later
  and a stored one plays.
- Each play downloads the episode again and counts as a download for the publisher.
- Stored episodes get less room while the setting is on.

## Alternatives considered

- **Relay the source and convert it live** – each fault of the source is audible, it uses the CPU
  for the whole time, and the live position needs a length that many feeds do not give.
- **The browser plays the source** – the publisher sees each listener, and it breaks the rule that
  the browser loads nothing from third parties.
- **A second thread for the cache** – two conversions at the same time on a small computer and
  shared state for the progress display, for a small gain.
