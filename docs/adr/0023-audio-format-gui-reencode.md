# 0023 – Audio format in the GUI, library check and conversion

- Status: accepted
- Date: 2026-12-16

## Context

The MP3 bitrate and channels came from `.env` (ADR 0006, 0014). Changing them only
affected new downloads while existing ready episodes kept the old format. The GUI showed the
new value without saying that the library was mixed, and there was no way to convert old
episodes. ADR 0014 explicitly deferred moving the format to the GUI until a re-encode step
existed.

## Decision

- `bitrate` and `channels` are runtime settings in the `settings` table, editable in
  Settings → Audio format with a permanent warning that changes do not convert existing
  episodes. On first start the current `PODCAST_RADIO_BITRATE` and
  `PODCAST_RADIO_CHANNELS` values seed the database keys, as with the other moved settings
  (ADR 0014).
- Ready episodes store the format of their normalized file (`episodes.bitrate_kbps` and
  `episodes.channels`, migration 0006). Episodes from older versions have no stored format;
  the app estimates their bitrate from `size_bytes`/`duration_seconds` so a changed `.env`
  bitrate is still detected.
- The GUI and the orange status dot show how many ready episodes do not use the current
  format. The operator can queue them for conversion. The worker processes the queue in the
  background: it re-encodes the existing MP3 into the new format, and if the file is missing
  or cannot be converted it returns the episode to `pending` so the app downloads the source
  again. Conversion is lossy when the old MP3 is the source, so the warning says so.
- New downloads and conversions record the format and both feed the same live timeline;
  playback maps bytes to time per episode using `duration_seconds`/`size_bytes`.
- `docs/adr/0014-runtime-settings-gui.md` stays accepted for its other decisions; its
  bitrate/channels bullet is superseded by this ADR.

## Consequences

- The `.env` variables only set the initial defaults for new installations and upgrades;
  later changes belong in the GUI.
- While old and new formats exist together, the warning and status dot stay visible until
  every ready episode has been converted or replaced. Operators can delete old episodes or
  leave them if mixed bitrates are acceptable to them.
- A conversion keeps the old file until a replacement exists. A failed conversion falls back
  to a fresh download; if that download also fails, the episode enters the normal retry
  flow.

## Alternatives considered

- **Keep the format in `.env` only** – matches the old behavior but forces a restart for
  every change and hides the mixed-library state.
- **Re-download every episode unconditionally** – best quality when increasing bitrate, but
  costs bandwidth and breaks episodes whose feed removed the old source. Local conversion
  is faster and the fallback still re-downloads when a file is unusable.
- **Convert automatically on save** – would start long CPU work without the operator's
  choice and could fill the disk/tmp during conversion; an explicit queue button with a
  warning is clearer.
