# Architecture decision records

Decisions behind Podcast Radio with their reasons. Format and rules: see
[template.md](template.md) and AGENTS.md ("Architecture decisions"). Accepted ADRs are not
rewritten; a changed decision gets a new ADR that supersedes the old one.

| ADR | Decision | Status |
|---|---|---|
| [0001](0001-record-architecture-decisions.md) | Record architecture decisions as ADRs | accepted |
| [0002](0002-license-eupl-1-2.md) | License under EUPL-1.2 | accepted |
| [0003](0003-install-and-update.md) | Install and update with the shared setup.sh contract (backup content: see 0024) | accepted |
| [0004](0004-update-check.md) | Detect new releases and inform the user | accepted |
| [0005](0005-design-principles.md) | Follow the shared design principles | accepted |
| [0006](0006-playback-resilience.md) | Live streaming resilience and station playback (playlist growth: see 0019) | accepted |
| [0007](0007-warm-accent.md) | Warm orange-brown accent colour | accepted |
| [0008](0008-episode-limit-storage-mix.md) | Episode limit, storage guard and Mix station (storage guard: see 0009 and 0014) | accepted |
| [0009](0009-storage-percentage-example-stations.md) | Storage percentage threshold, player warning and example stations | accepted |
| [0010](0010-podcast-search.md) | Podcast search via Apple Podcasts | accepted |
| [0011](0011-admin-credentials-env.md) | GUI credentials in .env, plain text | superseded by 0029 |
| [0012](0012-storage-reserve-default-500.md) | Storage reserve default back to 500 MB | superseded by 0014 |
| [0013](0013-prune-oldest-on-low-storage.md) | Prune oldest episodes on low storage (global and per station; limit: see 0016) | superseded by 0033 |
| [0014](0014-runtime-settings-gui.md) | Runtime settings in the GUI (database), not .env (bitrate/channels: see 0023) | accepted |
| [0015](0015-telegram-notifications-status-dots.md) | Telegram notifications and status dots (orange dot: see 0021; repeated messages: see 0035) | accepted |
| [0016](0016-prune-only-when-it-helps.md) | Prune only when it can free enough storage | superseded by 0033 |
| [0017](0017-outbound-fetch-limits.md) | Limits for feeds and audio from third parties | accepted |
| [0018](0018-download-retries.md) | Automatic retries for temporary download errors | accepted |
| [0019](0019-async-streaming.md) | Asynchronous streaming, listener limit and bounded playlist | accepted |
| [0020](0020-container-hardening.md) | Container hardening and trusted proxies | accepted |
| [0021](0021-top-bar-activity-icons.md) | Activity icons in the top bar (download, streams, load) | superseded by 0022 |
| [0022](0022-system-info-and-station-list.md) | System info in the top bar and station list controls | accepted |
| [0023](0023-audio-format-gui-reencode.md) | Audio format in the GUI, library check and conversion | accepted |
| [0024](0024-backups-without-media.md) | Backups without media; the app downloads missing episodes again (unknown files: see 0036) | accepted |
| [0025](0025-live-download-progress.md) | Live download progress and continuous worker batches | accepted |
| [0026](0026-system-log.md) | System log in Settings | accepted |
| [0027](0027-system-load-charts.md) | System load bars and performance charts in Settings | accepted |
| [0028](0028-pwa-and-artwork-icons.md) | Installable web app (PWA) and high-resolution artwork | accepted |
| [0029](0029-password-only-login.md) | Sign-in with the password only | accepted |
| [0030](0030-passkeys.md) | Passkeys in addition to the password | accepted |
| [0031](0031-clean-up-before-updates-and-backups.md) | `setup.sh` cleans up before it writes | accepted |
| [0032](0032-stations-with-own-files.md) | Stations with own files, uploaded in the browser | accepted |
| [0033](0033-stations-release-episodes-when-storage-is-low.md) | Each station decides whether its old episodes make room for new ones (waiting episodes: see 0035) | accepted |
| [0034](0034-load-missing-episodes-for-listeners.md) | Missing episodes load ahead while somebody listens | accepted |
| [0035](0035-report-problems-once-and-wait-for-room.md) | Report a lasting problem once, and wait for room without requests | accepted |
| [0036](0036-keep-unusable-uploads-for-a-week.md) | Keep unusable uploads and unassigned files for a week | accepted |
