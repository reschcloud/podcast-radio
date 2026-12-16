# 0014 – Runtime settings in the GUI (database), not .env

- Status: accepted
- Date: 2026-12-15

## Context

Several settings that do not need a restart or deployment change were only configurable in
`.env`: prebuffer seconds, feed refresh interval and the storage reserve; a download bandwidth
limit was missing entirely. The operator wants everything that does not have to be in
`.env` editable in Settings.

## Decision

- `prebuffer_seconds`, `refresh_minutes`, `download_limit_kbps` (0 = unlimited), and
  `min_free_mb` are stored in the `settings` table and editable in Settings → Stream and
  storage. Existing `episode_limit` and `prune_on_low_storage` remain DB settings as well.
- On first start, `appsettings.seed_defaults` copies the current `.env`/config defaults into
  missing DB keys so upgrades keep their existing values; after that the DB value is
  authoritative. The old `PODCAST_RADIO_PREBUFFER_SECONDS`, `PODCAST_RADIO_REFRESH_MINUTES`
  and `PODCAST_RADIO_MIN_FREE_MB` variables are removed from `.env.example` and documented as
  initial defaults only.
- `PODCAST_RADIO_BITRATE` and `PODCAST_RADIO_CHANNELS` stay in `.env`: changing the
  transcoding format does not re-encode existing episodes, so putting it in the GUI would
  falsely suggest an immediate library-wide change. A future GUI option would need a
  re-encode/backfill step. (Superseded by ADR 0023.)
- Download throttling is applied while streaming the source file in
  `feeds.download_episode` via `throttled_chunks` (chunk size adapted to the rate, sleep-based
  pacing, 0 disables throttling).

## Consequences

- `.env` only keeps bootstrap/infrastructure, secrets/admin login, bitrate/channels and
  network search switches; `.env` backups still cover DB settings via `data/`.
- Validation limits: prebuffer 5–300 s, refresh 5–10080 min, download limit 0–100000 kBit/s,
  storage reserve 0–1000000 MB.

## Alternatives considered

- **Keep all settings in `.env` and restart** – simple but requires shell editing/restart for
  everyday tuning; rejected per operator request.
- **Move bitrate/channels to GUI too** – misleading without automatic re-encoding of the
  media library; deferred.
