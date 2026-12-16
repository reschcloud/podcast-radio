# 0021 – Activity icons in the top bar

- Status: superseded by 0022
- Date: 2026-12-15

## Context

The operator wants to see at a glance whether the app downloads, whether someone listens
and whether the host (often a Raspberry Pi) runs out of CPU or memory. The status dots
(ADR 0015) show problems, not ongoing work, and the page showed them only at load time.

## Decision

- Three icons next to the status dots, only for a signed-in operator:
  - **arrow down** while a download or its MP3 conversion runs; the tooltip names episode,
    station, progress and the number of waiting episodes;
  - **arrow up** while streams run; the tooltip gives the count per station;
  - **speedometer** when the 1-minute load average per core or the memory use is 90 % or
    more. Memory is read from the container cgroup (`memory.current` minus
    `inactive_file`, against `memory.max`) and falls back to `/proc/meminfo` when there is
    no limit.
- The state lives in process memory (`app/activity.py`); one Uvicorn worker (see AGENTS.md)
  makes this exact. No database writes for progress.
- `GET /admin/activity` returns icons and status dots as JSON; `app.js` polls it every
  10 seconds while the page is visible and stops when the session ends.
- This changes one detail of ADR 0015: the orange dot shows pending downloads only while
  no download runs (retry wait, blocked storage). A running download is shown by the arrow.

## Consequences

- Signed-in pages send one small request every 10 seconds; hidden tabs send none.
- In a container without a CPU limit the load value is the host's, which is what matters
  on a single-purpose device.
- After a restart, the icons start empty until the next download or stream.

## Alternatives considered

- **Server-sent events** – live without polling, but one more long-lived connection per
  admin page next to the audio streams and the stream limit.
- **CPU percentage from `/proc/stat` deltas** – needs a sampler thread or a blocking wait
  in the request; the load average is good enough for "busy or not".
