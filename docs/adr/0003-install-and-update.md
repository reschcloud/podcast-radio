# 0003 – Install and update with the shared setup.sh contract

- Status: accepted
- Date: 2026-12-15

## Context

Operators run several reschcloud apps. If each app is installed and updated differently,
they need to look up every step, and mistakes happen during updates (stale images, missing
`.env` keys, no backup).

## Decision

Podcast Radio follows the contract in STANDARD.md, section 3:

- Install with `curl -fsSL https://raw.githubusercontent.com/reschcloud/podcast-radio/main/setup.sh | sh`;
  then `./setup.sh update | rollback | status | backup` in the installation folder.
- No git on the server; the image version is pinned as `PODCAST_RADIO_VERSION` in `.env`.
- `compose.yaml` with the service `app`, data under `./data`, healthcheck on `/healthz`.
- An update shows the upgrade notes of all skipped releases, makes a backup, merges new
  `.env` keys, renews `setup.sh` and waits for the app to be healthy; rollback restores the
  previous version with the data from before the update.
- App-specific details: one container named `app` contains the FastAPI server, the feed
  worker and `ffmpeg`; there is no separate database container (SQLite and downloaded media
  live under `./data`). `hook_after_install` creates the first admin via
  `setpriv ... python -m app.cli init-admin --if-missing` and prints the one-time password;
  there is no self-signed TLS mode, the app runs HTTP behind a reverse proxy (optional
  `PODCAST_RADIO_COOKIE_SECURE=true`). The backup hook archives `./data`, `.env` and
  `compose.yaml` while the container is stopped.

## Consequences

`compose.yaml`, `.env.example` and `setup.sh` are part of every release and must work for
upgrades from older releases. Changes that need action from operators go into the upgrade
notes.
