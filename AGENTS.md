# AGENTS.md

Instructions for coding agents working on Podcast Radio. This file is the single source of
truth; `CLAUDE.md` only points here. Keep it current: when a command, an invariant or a
convention changes, change it here in the same commit.

Follows the reschcloud project standard 1.2
(<https://github.com/reschcloud/project-template/blob/main/STANDARD.md>).

## Overview

Podcast Radio is a single-container self-hosted web radio: it subscribes to podcast RSS
feeds, downloads and normalizes episodes, and streams each podcast as a continuous shuffled
station with a browser player and a German/English admin GUI. One operator, small household
installation.

Stack: Python 3.12, FastAPI, Jinja2 (server-rendered, no frontend framework), SQLAlchemy 2 +
SQLite + Alembic, ffmpeg/ffprobe, one Docker image from GHCR installed with `setup.sh`.

## Commands

```sh
# setup (host dev)
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt

# verify: run all of these before finishing a change
.venv/bin/pytest
.venv/bin/ruff check .
.venv/bin/ruff format --check .
reuse lint
shellcheck -s sh -S warning setup.sh scripts/*.sh

# run locally (needs ffmpeg/ffprobe, worker off, HTTP on :8000)
PODCAST_RADIO_DATA_DIR=./data PODCAST_RADIO_SECRET_KEY=dev-secret-dev-secret-dev-secret-dev \
PODCAST_RADIO_ADMIN_PASSWORD=dev-password-123 \
PODCAST_RADIO_WORKER_ENABLED=false PODCAST_RADIO_UPDATE_CHECK=false \
.venv/bin/uvicorn app.main:app --reload --port 8000

# migrations (also run automatically at startup)
PODCAST_RADIO_DATA_DIR=./data PODCAST_RADIO_SECRET_KEY=dev-secret-dev-secret-dev-secret-dev \
.venv/bin/alembic upgrade head
PODCAST_RADIO_DATA_DIR=./data PODCAST_RADIO_SECRET_KEY=dev-secret-dev-secret-dev-secret-dev \
.venv/bin/alembic check

# container: build and smoke test
docker compose -f compose.yaml -f compose.dev.yaml up -d --build
docker compose run --rm app pytest

# release (see "Release")
./scripts/release.sh X.Y.Z

# GitHub settings: Dependabot alerts and security updates, secret scanning and push
# protection must be on (--check to verify)
./scripts/github-settings.sh
```

## Architecture

- `app/main.py` – app factory, session middleware, login protection for `/admin`, security
  headers (strict CSP), `/healthz`; starts the single background worker thread.
- `app/models.py` + `app/migrations/` – SQLite schema: stations, episodes, per-station
  playback state (`station_states`), admin users, key/value settings. Schema changes only
  through Alembic migrations.
- `app/feeds.py` – feed fetching (WordPress pagination `?paged=N`), feed parsing, download
  queue, ffmpeg transcoding to one constant-bitrate MP3, ffprobe duration probing.
- `app/playback.py` – one persistent shuffled live timeline per station and the paced MP3
  stream generator with initial prebuffer burst.
- `app/worker.py` – single background thread: due feed refreshes, pending downloads, daily
  update check.
- `app/web/` – routers (`player.py` public player + stream, `auth.py` login/logout,
  `admin.py` station/settings management) and `common.py` template helpers; templates in
  `app/templates/`, static JS/CSS in `app/static/`.
- `app/i18n.py` + `app/locales/de.json` – English message IDs, German catalog.
  `tests/test_i18n.py` fails on missing, unused or placeholder-mismatched entries.
- `app/podcastsearch.py` – server-side podcast search via the public Apple Podcasts (iTunes
  Search API); returns title/author/feed URL/episode count, no artwork; switchable with
  `PODCAST_RADIO_PODCAST_SEARCH=false`.
- `app/updatecheck.py` – daily GitHub release check; `app/notify.py` – Telegram
  notifications for disruptions (bot token and chat ID are settings in the DB, editable in
  Settings → Telegram; empty = off) with a 60-minute per-key cooldown stored in
  `notification_state`;
  `app/security.py` – session key derivation and password fingerprint; GUI credentials come
  from `.env` (ADR 0011).
- `app/seed.py` – seeds the two disabled example stations (Photography Matters, Audiodump)
  once into an empty station table (`example_stations_seeded` setting), called from lifespan;
  tests create stations directly, so the seed only runs in real app startup (`client`
  fixture lifespan includes it).
- `setup.sh` – install/update/rollback/backup/uninstall for operators (ADR 0003).

## Invariants and pitfalls

- **Exactly one Uvicorn worker.** The worker thread and playback state live in the process;
  multiple workers would duplicate downloads and scheduling. `scripts/entrypoint.sh` passes
  `--workers 1`; do not change that.
- **Downloaded files are normalized and tagged for archiving.** Every ready episode is
  ffmpeg-encoded to the configured `PODCAST_RADIO_BITRATE` / `PODCAST_RADIO_CHANNELS` with
  ID3 tags (`title`=episode, `artist`/`album`=station, `date`=publication date), and playback
  maps elapsed time to byte offsets using `duration_seconds`/`size_bytes`. Do not store
  untranscoded files as `ready`; mixed codecs/bitrates break concatenation and offsets.
  Filenames are `<episode id>.mp3` for stability; the README "Archive" section documents the
  schema for operators.
- **Streaming resilience is intentional** (ADR 0006): `iter_stream` sends the configured
  prebuffer (`settings.prebuffer_seconds` in the database) immediately, then paces in real
  time; the JS player
  reconnects on `error`/`ended`/long stall. `resolve_live` keeps one live timeline per
  station via `StationState.playlist_json`, `position`, `started_at`; appending playlist
  rounds never trims the front because running streams keep using their snapshot.
- **WordPress feeds:** older episodes are behind `?paged=N`; past the last page WordPress can
  return HTTP 404 with a valid empty RSS body, so feed parsing checks parsed content, not
  HTTP status. Pagination is skipped automatically for non-WordPress feeds.
- **Auth:** GUI login is `PODCAST_RADIO_ADMIN_USER` and `PODCAST_RADIO_ADMIN_PASSWORD` in
  `.env`, in plain text, read on every request/start (ADR 0011). Startup fails closed on a
  default/empty/short (<12) password or default secret unless
  `PODCAST_RADIO_ALLOW_INSECURE_DEFAULTS=true` (development/tests only). Sessions store the
  username and a keyed fingerprint of the password; changing either in `.env` and restarting
  signs everyone out. `setup.sh` asks for/changes them on install and fills `change-me`
  secrets on update. The old SQLite `users` table was dropped by migration 0003.
- **CSRF:** every POST form includes `_csrf` from the session and routes call `verify_csrf`.
  Destructive delete asks for `confirmed=1` via `confirm.html` when missing.
- **Templates escape by default and CSP forbids inline JS/style.** Put JS in
  `app/static/app.js`/`theme.js`; design tokens live in `app/static/style.css` (one text size,
  one accent, flat surfaces, status colors only for state per DESIGN.md).
- **Playback state is per station and persistent** across restarts; deleting a station must
  remove `data/media/<station id>` too (`feeds.remove_station_media`).
- **Runtime settings live in the database (`settings` table), editable in the GUI;**
  `prebuffer_seconds`, `refresh_minutes`, `download_limit_kbps` (0 = unlimited),
  `min_free_mb`, `episode_limit`, `prune_on_low_storage`. On first start `seed_defaults`
  copies the current `.env`/config values into the DB (old `.env` values keep working as
  initial defaults); afterwards the DB value is authoritative. Bitrate/channels stay in
  `.env` because changing them only affects new transcodes and existing files are not
  re-encoded (ADR 0014).
- **Storage guard:** free space in `data/` must stay above the configured storage reserve
  (default 500 MB) **and** at least 20 % free (`MIN_FREE_PERCENT` in `app/feeds.py`); either
  condition triggers `feeds.storage_low()` / `storage_info().low`. `process_pending` skips
  downloads when low; `download_episode` re-checks during streaming and `_transcode` kills
  ffmpeg when the reserve is crossed. A `StorageLowError` returns the episode to `pending`
  (not `failed`) so it can resume automatically. The player shows a warning banner when
  storage is low (>80 % used). `tests/test_features.py` covers MB and percentage cases.
- **Low-storage pruning:** global setting `prune_on_low_storage` (default true) plus per-station
  column `stations.prune_on_low_storage` (default true, migration 0004, editable in the
  station form only while the global option is on). When storage is low and a pending episode
  exists, `feeds.prune_oldest_for_space` deletes the oldest ready episodes of eligible stations
  (by `published_at` then id) until storage is OK again; if disabled or nothing eligible is
  left, downloads stay pending. This is separate from the episode-limit pruning.
- **Transcoding:** `feeds.download_episode` writes the original source to `data/tmp/` only,
  runs `_transcode` (libmp3lame CBR, configured bitrate/channels, ID3 tags), then deletes the
  original. Only normalized MP3s live under `data/media/`; changing bitrate/channels does not
  re-encode existing episodes.
- **Episode limit** (`settings.episode_limit`, default 20, 0 = unlimited) lives in the
  `settings` table, is editable in Settings, and is enforced by
  `feeds.enforce_episode_limits` / `feeds.enforce_station_limit` (newest by `published_at`
  then id; older rows and media files are deleted). It runs after refresh, at worker start,
  and when the setting is saved. `tests/test_features.py` covers it.
- **Mix station** (`is_mix=True`, slug `mix`, reserved for normal stations) is created and
  removed by `app/mix.py:sync_mix_station` based on the count of enabled normal stations
  (>1). It has no episodes of its own: `playback.ready_ids` returns ready episodes of all
  enabled normal stations for it. It is hidden from admin lists and all `/admin/stations/*`
  routes must reject `station.is_mix`; `mix.py` has no feed/worker download.
- **Accent colour** is intentionally warm orange-brown instead of DESIGN.md blue (ADR 0007);
  keep the `--accent`/`--on-accent` contrast tokens in both themes.
- **All persistent data lives under `./data`** (`/data` in the container), including SQLite,
  media and pre-migration backups. `setup.sh update` archives all of `data/`.
- **Never commit `.env`, secrets, `data/`, `backups/` or real personal data.** The repo is
  public: no absolute or personal paths, user or server names in tracked files.
- **Status dots in the top bar** (`app/web/common.py:_status_indicators`): orange if
  pending/downloading episodes exist or an update is available; red if storage is low and
  downloads are blocked (global prune off or no eligible episode to prune). The tooltip
  lists the active reasons.
- **Telegram notifications** never log the bot token (`httpx`/`httpcore` loggers are set to
  WARNING in lifespan); `notify_disruption` throttles repeated keys via `notification_state`.
- **Update check** follows STANDARD.md section 4: at most once a day, no request in a `dev`
  build, `User-Agent: podcast-radio/<version>`, silent on errors, off via
  `PODCAST_RADIO_UPDATE_CHECK=false` or the Settings switch.
- **Third-party icons:** MDI 7.4.47 paths are generated by `scripts/mdi_icons.py` into
  `app/icons_mdi.py`; add new names to `SYMBOLS` in `app/icons.py` and rerun the script, and
  keep `THIRD_PARTY_NOTICES.md` and `REUSE.toml` in sync.

## Tests

- `pytest` covers feed pagination/parsing and `preview_feed` with `httpx.MockTransport`,
  station refresh deduplication, download/transcode with a generated tone (skipped if ffmpeg
  is missing), live timeline advance/playlist extension, stream start, web routes (login,
  CSRF, station CRUD, feed URL test endpoint, confirmation page, password change), the
  update check, episode limit/storage/mix features and i18n catalog sync.
- Tests set `PODCAST_RADIO_*` env in `tests/conftest.py` before importing app modules and
  use a fresh temporary `data/` directory per test (engine/settings reset in fixtures).
- Not tested automatically: real podcast feeds, real container build, `setup.sh` (test with
  stubbed `docker`/`curl` when changing it).

## Release

- Write `docs/release-notes/vX.Y.Z.md` first (German, user's point of view, sections
  `## Beim Update beachten` / `## Upgrade notes`, "Nichts."/"None." if there are none, and
  `## Update` with `./setup.sh update` plus the manual `PODCAST_RADIO_VERSION=X.Y.Z` /
  `docker compose pull && docker compose up -d` fallback), then run
  `./scripts/release.sh X.Y.Z`. It updates `app/__init__.py` and `pyproject.toml`, commits,
  tags and pushes.
- The tag starts `.github/workflows/release.yml`; it publishes the multi-arch image first
  and the GitHub release after it, because the update check and `setup.sh` trust
  `releases/latest`.
- Changes to `compose.yaml`, `.env.example` or `setup.sh` that need action from operators
  go into the upgrade notes.

## Architecture decisions

ADRs live in [`docs/adr/`](docs/adr/README.md), template `docs/adr/template.md`.

- Write an ADR when there were real alternatives or the reason is not obvious from the
  code. Add it to the index in the same commit.
- Accepted ADRs are not rewritten. A changed decision gets a new ADR; the old one gets
  `Status: superseded by NNNN`.
- Read the ADRs that touch an area before changing it.

## Conventions

- Language: code, comments, commit messages, this file and ADRs in English; GUI in German
  and English (keep both dictionaries in sync); README and release notes in German.
<!-- REUSE-IgnoreStart -->
- Every new source file starts with
  `SPDX-FileCopyrightText: 2026 Michael Resch` and
  `SPDX-License-Identifier: EUPL-1.2`. Documentation (`*.md`), templates and files without
  comment syntax are covered by `REUSE.toml`.
<!-- REUSE-IgnoreEnd -->
- New shipped third-party code (library, font, data set) goes into
  `THIRD_PARTY_NOTICES.md` with version, license and location of the license text.
- The browser loads nothing from third parties; the server fetches only feeds/podcast audio
  and the update check and sends nothing that identifies the installation.
- Do not change behavior described in an accepted ADR without writing a new ADR.
