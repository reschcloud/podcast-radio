# Backlog

Open points and ideas. Done items are removed (the release notes record them); decisions
go into an ADR.

## Next

- [ ] **Urgent: data loss on rollback (`setup.sh`):** a backup that is interrupted (power cut) leaves
  an incomplete `pre-update-*.tar.gz`. `./setup.sh rollback` picks it, deletes the data (all except
  `BACKUP_EXCLUDE`) and only then fails to unpack it. Take over the changes to `tar_backup` and
  `tar_restore` from the project-template (standard 1.10); keep the `BACKUP_EXCLUDE` parts.
- [ ] **`.env` can end up empty (`setup.sh`):** `env_set` empties the file before it writes; a full
  disk or a power cut leaves it empty. Take over `env_set` from the project-template.
- [ ] **Clean up first (standard 1.10, section 3):** delete old backups and old images of this app
  before an update and check the free space: `check_backup_space`, `prune_backups`,
  `remove_old_images`, `enough_space` and the block in `cmd_update`.
- [ ] Optional OPML import for adding many podcast feeds at once.

## Later

- [ ] Optional HLS/seekable window if listening to long episodes needs seeking.
- [ ] Import/migrate an existing Liquidsoap/Icecast installation's downloads.

## Ideas, not decided

- Per-station bitrate override for music podcasts.
- A "skip current episode" admin action (live timeline reset).
- Remote management without port forwarding: optional WireGuard client or Tailscale
  (sidecar container or host setup via `setup.sh`). Needs an ADR (network mode,
  capabilities vs. ADR 0020 container hardening, key storage under `data/`).
