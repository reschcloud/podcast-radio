# 0006 – Live streaming resilience and station playback

- Status: accepted
- Date: 2026-12-15

## Context

The previous setup ran one Liquidsoap process and one Icecast mount per station on a
Raspberry Pi. Clients received a real-time MP3 stream directly from Icecast; a short
network drop immediately emptied the browser buffer and caused audible hiccups. Managing
stations meant editing `.liq`, `.service` and Python files by hand. Episodes had mixed
codecs and bitrates, and filenames could change when a feed grew.

## Decision

- Replace Liquidsoap/Icecast with one FastAPI container. The server owns station metadata
  (SQLite), downloads and transcoding, and serves `/stream/<slug>.mp3` itself.
- Normalize every downloaded episode with `ffmpeg` to one constant-bitrate MP3
  (`PODCAST_RADIO_BITRATE`, default `96k`, `PODCAST_RADIO_CHANNELS=1`), storing duration and
  size. Constant bitrate makes elapsed-time to byte-offset mapping linear and concatenation
  gapless; the lower mono bitrate helps slow connections.
- Keep one persistent live timeline per station (`StationState`: shuffled playlist of ready
  episode IDs, position, start time). All listeners join at the current live episode and
  offset; when a playlist round ends an appended shuffled round continues it.
- Send `PODCAST_RADIO_PREBUFFER_SECONDS` (default 30 s) immediately on connect, then pace
  the rest in real time. The browser therefore starts with a 30 s outage buffer; on
  `error`/`ended` or a stalled stream longer than 9 s, the player reconnects with backoff to
  the same live position. Initial burst does not advance the timeline for other listeners.
- Download feeds in a single background thread, respecting a minimum free-space threshold,
  and expose station management in the web GUI.

## Consequences

- No Icecast/Liquidsoap dependency; one process must run (single Uvicorn worker) because the
  worker and playback state are in-process.
- Downloads cost CPU for transcoding and duplicate storage for temporary source files
  (deleted after transcode). Old/removed episodes are not fetched after they leave the feed,
  existing files stay.
- Network drops up to ~30 s are absorbed without interruption; longer drops cause a
  reconnect at the live position instead of continuing where playback stopped.
- Stream bitrate/channel changes affect only newly downloaded/transcoded episodes unless
  existing files are re-encoded; changing them requires clearing media or a future
  re-encode tool (not implemented).

## Alternatives considered

- **Keep Icecast and add higher client buffering** – Icecast still sends at real time and the
  browser buffer is small; no control over outages and per-station configs remain.
- **Per-listener playback** – simpler streaming, but reconnect starts a different episode and
  listeners are not on a shared station timeline; rejected as radio semantics.
- **HLS with hls.js** – larger frontend bundle (third-party JS) and segment duplication; could
  be added later if seekable windows are needed.
- **Transcode on the fly per listener** – too much CPU on a Raspberry Pi and identical
  bitrate/offset guarantees are harder.
