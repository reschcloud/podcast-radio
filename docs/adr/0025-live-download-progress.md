# 0025 – Live download progress and continuous worker batches

- Status: accepted
- Date: 2026-12-16

## Context

The download arrow in the top bar sometimes disappeared while hundreds of episodes were
pending. The worker downloaded at most three episodes per tick and then waited 15 seconds
for the next tick, so the arrow was hidden during that pause. The station detail page only
showed a text line for the running download, without a progress bar and without marking
the affected episode. The operator wants more live information while downloads run.

ADR 0022 still applies: the download arrow is shown only while audio bytes arrive and hides
during MP3 transcoding. The speedometer reports the conversion instead.

## Decision

- After a batch of three pending downloads, the worker wakes itself immediately when more
  due episodes may remain, instead of waiting for the next interval. It still processes one
  episode at a time in the single background worker.
- The download tooltip lists the running episode with station and progress, the incoming
  rate in Mbit/s and the number of pending downloads, each on its own line.
- The station detail and station list status endpoints return structured progress data
  (`progress_info` / `progress` per station): episode id, phase, received and total bytes,
  percent when the total is known, rate and translated description. The pages render a
  progress bar and text for the running episode and update it without a reload; the detail
  page also shows the bar on the matching episode row.
- The top bar activity poll runs every 2 seconds while a download or transcoding runs,
  every 5 seconds while streams run and every 10 seconds otherwise. Station detail and list
  polls run every 2 seconds while progress is shown. Hidden tabs keep their normal pause.

## Consequences

- Progress updates stay in process memory; the status endpoints add no database writes.
- While a download is active, signed-in pages send more frequent small requests; idle
  pages keep the previous rate.
- A very short gap between two episodes can still occur while the next one is selected.

## Alternatives considered

- **Show the download arrow whenever episodes are pending** – contradicts ADR 0022 and
  hides whether bytes actually arrive.
- **Reload the page for every progress update** – interrupts reading and resets scroll
  position; updating the progress elements in place is simpler and faster.
- **Server-sent events** – live without polling, but adds long-lived connections next to
  the audio streams and the stream limit (see ADR 0021).
