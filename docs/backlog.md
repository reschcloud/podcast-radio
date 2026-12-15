# Backlog

Open points and ideas. Done items are removed (the release notes record them); decisions
go into an ADR.

## Next

- [ ] Optional OPML import for adding many podcast feeds at once.
- [ ] Re-encode existing episodes when bitrate/channels change (ADR 0006 and ADR 0014 name the gap).

## Later

- [ ] Optional HLS/seekable window if listening to long episodes needs seeking.
- [ ] Import/migrate an existing Liquidsoap/Icecast installation's downloads.

## Ideas, not decided

- Per-station bitrate override for music podcasts.
- A "skip current episode" admin action (live timeline reset).
- Remote management without port forwarding: optional WireGuard client or Tailscale
  (sidecar container or host setup via `setup.sh`). Needs an ADR (network mode,
  capabilities vs. ADR 0020 container hardening, key storage under `data/`).
