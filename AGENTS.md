# AGENTS.md

Instructions for coding agents working on Podcast Radio. This file is the single source of
truth; `CLAUDE.md` only points here. Keep it current: when a command, an invariant or a
convention changes, change it here in the same commit.

Follows the reschcloud project standard 1.3
(<https://github.com/reschcloud/project-template/blob/main/STANDARD.md>).

## Overview

Podcast Radio is a single-container self-hosted web radio: it subscribes to podcast RSS
feeds, downloads and normalizes episodes, and streams each podcast as a continuous shuffled
station with a browser player and a German/English admin GUI. One operator, small household
installation.

Stack: Python 3.15 in container and CI (code stays compatible with 3.12+), FastAPI, Jinja2
(server-rendered, no frontend framework), SQLAlchemy 2 + SQLite + Alembic, ffmpeg/ffprobe,
one Docker image from GHCR installed with `setup.sh`.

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

# container: build and smoke test (the image has no tests/; mount them read-only)
docker compose -f compose.yaml -f compose.dev.yaml up -d --build
docker compose -f compose.yaml -f compose.dev.yaml run --rm --entrypoint pytest \
  -v ./tests:/app/tests:ro app -p no:cacheprovider

# release (see "Release")
./scripts/release.sh X.Y.Z

# GitHub settings: Dependabot alerts and security updates, secret scanning and push
# protection must be on (--check to verify)
./scripts/github-settings.sh
```

## Architecture

- `app/main.py` – app factory, session middleware (cookie marked Secure on HTTPS), login
  protection for `/admin`, security headers (strict CSP), `/healthz` (503 when the database
  is down or the enabled worker stopped or made no progress for 15 minutes); starts the
  single background worker thread.
- `app/config.py` – `.env`/environment settings (`PODCAST_RADIO_*`); `app/appsettings.py` –
  runtime settings in the `settings` table; `app/db.py` – engine, SQLite pragmas, sessions,
  migrations with pre-migration backup; `app/preflight.py` – readable config check before
  Uvicorn starts; `app/healthcheck.py` – container healthcheck client; `app/util.py` –
  slugs, sizes, durations; `app/icons.py` – MDI icon helper.
- `app/models.py` + `app/migrations/` – SQLite schema: stations, episodes (with retry
  counter), per-station playback state (`station_states`), key/value settings, passkeys. Schema
  changes only through Alembic migrations.
- `app/feeds.py` – feed fetching (WordPress pagination `?paged=N`) with address check and
  size/time limits, feed parsing, download queue with retries, ffmpeg transcoding to one
  constant-bitrate MP3, ffprobe duration probing, storage guard and pruning.
- `app/playback.py` – one persistent shuffled live timeline per station and the async,
  paced MP3 stream generator with initial prebuffer burst.
- `app/worker.py` – single background thread: due feed refreshes, pending downloads, daily
  update check; restarts its loop after errors and reports progress for `/healthz`.
- `app/web/` – routers (`player.py` public player, stream and now-playing endpoint,
  `auth.py` login/logout and passkey sign-in, `admin.py` station/settings management and
  `/admin/activity`) and `common.py` template helpers; templates in `app/templates/`, static
  JS/CSS in `app/static/`.
- `app/activity.py` – in-process live state for the top bar: running download, streams
  per station, system load (ADR 0021).
- `app/events.py` – bounded event table (30 days, max 5000 rows) for the system log in
  Settings; `app/stats.py` – 5-minute system samples and chart summary; `app/charts.py` –
  SVG chart geometry. `app/web/pwa.py` serves the web manifest, service worker, offline
  page and root icon shortcuts; `app/static/icons/` holds the PNG/ICO icons drawn by
  `scripts/app_icons.py`.
- `app/i18n.py` + `app/locales/de.json` – English message IDs, German catalog.
  `tests/test_i18n.py` fails on missing, unused or placeholder-mismatched entries.
- `app/podcastsearch.py` – server-side podcast search via the public Apple Podcasts (iTunes
  Search API); returns title/author/feed URL/episode count, no artwork; switchable with
  `PODCAST_RADIO_PODCAST_SEARCH=false`.
- `app/updatecheck.py` – daily GitHub release check; `app/notify.py` – Telegram
  notifications for disruptions (bot token and chat ID are settings in the DB, editable in
  Settings → Telegram; empty = off): lasting problems once, single events with a 60-minute
  per-key cooldown, both stored in `notification_state` (ADR 0035);
  `app/security.py` – session key derivation and password fingerprint; the GUI password comes
  from `.env` (ADR 0029); `app/passkeys.py` – passkeys (WebAuthn, ADR 0030).
- `app/streamcache.py` – loads missing episodes ahead for stations with listeners (ADR 0034).
- `app/uploads.py` – upload of audio files in parts to a station without a feed (ADR 0032).
- `app/seed.py` – seeds the two disabled example stations (Photography Matters, Audiodump)
  once into an empty station table (`example_stations_seeded` setting), called from lifespan;
  tests create stations directly, so the seed only runs in real app startup (`client`
  fixture lifespan includes it).
- `setup.sh` – install/update/rollback/backup/uninstall for operators (ADR 0003, 0024).

## Invariants and pitfalls

- **Exactly one Uvicorn worker.** The worker thread and playback state live in the process;
  multiple workers would duplicate downloads and scheduling. `scripts/entrypoint.sh` passes
  `--workers 1`; do not change that.
- **Downloaded files are normalized and tagged for archiving.** Every ready episode is
  ffmpeg-encoded to the configured audio format (`bitrate`/`channels` runtime settings,
  seeded from `PODCAST_RADIO_BITRATE` / `PODCAST_RADIO_CHANNELS`) with ID3 tags
  (`title`=episode, `artist`/`album`=station, `date`=publication date), and playback maps
  elapsed time to byte offsets using `duration_seconds`/`size_bytes`. Do not store
  untranscoded files as `ready`; mixed codecs/bitrates break concatenation and offsets.
  Episodes store their format (`bitrate_kbps`/`channels`); settings show outdated episodes
  and queue `reencode`/fallback re-downloads (ADR 0023). Filenames are `<episode id>.mp3`
  for stability; the README "Archive" section documents the schema for operators.
- **Streaming resilience is intentional** (ADR 0006, 0019): `iter_stream` is an async
  generator; it sends the configured prebuffer (`prebuffer_seconds` in the database)
  immediately, then paces with `asyncio.sleep`. Never block the event loop in it: database
  and file access go through `run_in_threadpool`, and the stream route must not hold a
  database session (`Depends(get_db)`) for the stream's lifetime. At most
  `PODCAST_RADIO_MAX_STREAMS` streams run at once. The JS player reconnects on
  `error`/`ended`/long stall; a pause (lock screen, headphones) stops it, play joins live.
- **Live timeline** (ADR 0019): `resolve_live` keeps one timeline per station in
  `StationState.playlist_json` as `{"base": n, "items": [...]}` plus `position` and
  `started_at`. `base` is the absolute index of the first item; the front is trimmed and
  `base` grows. Streams count absolute indices; `extend_playlist(station_id, known_end)`
  appends a round only when the stored list ends at `known_end`.
- **Stations with own files** (ADR 0032): `Station.own_files` = no feed URL and not the Mix
  station. Their episodes have the source `upload:<id>`; the original waits as
  `data/media/<station id>/<id>.upload` until the worker converted it. Nothing deletes uploaded
  episodes automatically, and nothing may set one to `pending` without its `.upload` file. A failed
  conversion keeps the original; files that can be uploads move to `data/media/unassigned/`.
  The worker deletes both after 7 days (`uploads.delete_unusable`, ADR 0036).
  Queries over feed stations filter `Station.feed_url != ""`.
- **Setup status** (`admin._station_setup`): the steps feed, list, download, play of a new
  station come from the database plus `activity.feed_read()`; the station page and the list
  show them through the status endpoints.
- **WordPress feeds:** older episodes are behind `?paged=N`; past the last page WordPress can
  return HTTP 404 with a valid empty RSS body, so feed parsing checks parsed content, not
  HTTP status. Pagination is skipped automatically for non-WordPress feeds.
- **Auth:** the GUI login is only `PODCAST_RADIO_ADMIN_PASSWORD` in `.env`, in plain text, read
  on every request/start; there is no username (ADR 0029). Startup fails closed on a
  default/empty/short (<12) password or default secret unless
  `PODCAST_RADIO_ALLOW_INSECURE_DEFAULTS=true` (development/tests only). Sessions store a keyed
  fingerprint of the password; changing it in `.env` and restarting signs everyone out.
  `setup.sh` asks for it on install and fills `change-me` secrets on update.
- **Sign-in form:** keep the markup of `login.html` (label with `for`, password with `id` as the
  first input, no username field, not even a hidden one): AutoFill on iOS depends on it.
- **Passkeys** (`app/passkeys.py`, ADR 0030) are additional; the password always works. The
  domain comes from the `Origin` header, challenges live in memory (one worker). Adding one
  needs the password again; failures count for the login limit. A session started with a
  passkey stores its credential ID and ends when the passkey is deleted. The JSON routes raise
  `PasskeyError` with a translated message. `/login/passkey*` is in `PUBLIC_PATHS`.
- **CSRF:** every POST form includes `_csrf` from the session and routes call `verify_csrf`.
  Destructive delete asks for `confirmed=1` via `confirm.html` when missing.
- **Ticker in the player:** with `show_now_playing` on, the tile of the selected station shows the
  episode title as a ticker (`setTicker` in `app.js`, static with reduced motion). Its 12 px text
  is the one exception from the single text size.
- **One save button per page** (`data-save`, `app.js`): it is off without changes, and with
  changes its row stays at the bottom of the window (`.save-dock`). The fields of the settings
  page belong to one form by `form="settings-form"`; `settings_save` saves all or nothing. Put a
  new setting there, not into its own form. Actions (test, convert, check) have their own form.
- **Constant layout on phones:** zoom is off on purpose (viewport meta tag, `touch-action`).
  Grid columns with text that does not wrap need `minmax(0, 1fr)`. The top bar is translucent
  with a blur; do not give it an opaque background.
- **Templates escape by default and CSP forbids inline JS/style.** Put JS in
  `app/static/app.js`/`theme.js`; design tokens live in `app/static/style.css` (one text size,
  one accent, flat surfaces, status colors only for state per DESIGN.md).
- **Playback state is per station and persistent** across restarts; deleting a station must
  remove `data/media/<station id>` too (`feeds.remove_station_media`), and only after the
  database commit.
- **Runtime settings live in the database (`settings` table), editable in the GUI;**
  `prebuffer_seconds`, `refresh_minutes`, `download_limit_kbps` (0 = unlimited; the GUI
  edits it in Mbit/s), `min_free_mb`, `episode_limit`,
  `allow_private_networks`, `stream_missing`, `stream_cache_mb`,
  `telegram_bot_token`, `telegram_chat_id`, `bitrate`,
  `channels`. On first start `seed_defaults` copies the current `.env`/config values into
  the DB (old `.env` values keep working as initial defaults); afterwards the DB value is
  authoritative (ADR 0014, 0023).
- **Storage guard:** free space in `data/` must stay above the configured storage reserve
  (default 500 MB) **and** at least 20 % free (`MIN_FREE_PERCENT` in `app/feeds.py`); either
  condition triggers `feeds.storage_low()` / `storage_info().low`. `process_pending` skips
  downloads when low; `download_episode` re-checks during streaming and `_transcode` kills
  ffmpeg when the reserve is crossed. A `StorageLowError` returns the episode to `pending`
  (not `failed`) so it can resume automatically. The player shows a warning banner when
  storage is low (>80 % used). `tests/test_features.py` covers MB and percentage cases.
- **Automatic deletion** (ADR 0033): only the switch per station
  (`stations.prune_on_low_storage`), no global one. `feeds.make_room(bytes, station_id, age)` is
  the only place that deletes for storage: own episodes first, then the station with the switch
  on that uses the most storage; never the 3 newest of a station, newer episodes or uploads; all
  or nothing. Deleted episodes keep their row with the status `deleted` (never delete the row:
  the feed refresh would download it again). `stations.auto_deleted` counts for the list
  (blue icon, only with the switch on). "ready/total" includes `deleted` rows in the total.
  Downloads run newest first. `feeds.downloads_blocked()` drives the red dot and the warnings in
  the admin pages. Low storage is logged once when it starts and once when it ends, with a
  distance of 10 % (`feeds.log_storage_state`, setting `storage_state`).
- **Episodes that do not fit** (ADR 0035): `episodes.needed_bytes` holds the size. Check it with
  `make_room` before any request; raise `StorageLowError` with `needed`. Anything that resets an
  episode to `pending` by hand clears it. Check the room for the MP3 before each conversion.
- **Episode rows can change during a download:** SQLite gives the ID of a deleted row to a new one.
  Compare the GUID before a result is stored.
- **Stream cache** (ADR 0034): an episode with `cached_at` has a file but keeps the status
  `deleted` or `pending`. Use `ready_ids` for stored episodes only; code that plays accepts both.
  Insert into the live timeline only with `playback.insert_next`, never before the place that
  streams have reached. Errors of episodes that did not fit start with `feeds.STORAGE_ERROR`.
  Without listeners nothing may be downloaded for it.
- **Third-party hosts are untrusted** (ADR 0017): create HTTP clients for feeds and audio
  with `feeds.http_client()` (address check on every hop, max 5 redirects) and read
  bodies with `feeds.read_limited` or a size/deadline check; never `response.content` on
  an unlimited response. ffmpeg input keeps `-protocol_whitelist file` and
  `-format_whitelist`. Private addresses need the `allow_private_networks` setting.
- **Download retries** (ADR 0018): temporary errors keep the episode `pending` with
  `attempts` and `next_attempt_at`; `process_pending` only takes due episodes. Anything
  that resets an episode to `pending` by hand also resets both columns.
- **Transcoding:** `feeds.download_episode` writes the original source to `data/tmp/` only,
  runs `_transcode` (libmp3lame CBR, effective DB bitrate/channels, ID3 tags), then deletes
  the original. Under `data/media/` live only normalized MP3s and waiting `.upload`
  files. After a format change,
  Settings shows ready episodes in another format (legacy rows are estimated from size and
  duration) and queues `feeds.reencode_episode`; a missing/unconvertible local file returns
  the episode to `pending` for a fresh download (ADR 0023).
- **Episode limit** (`settings.episode_limit`, default 20, 0 = unlimited) lives in the
  `settings` table, is editable in Settings, and is enforced by
  `feeds.enforce_episode_limits` / `feeds.enforce_station_limit` (newest by `published_at`
  then id; older rows and media files are deleted). A refresh adds only entries that the limit
  keeps (`feeds._within_limit`). It runs after refresh, at worker start,
  and when the setting is saved. `tests/test_features.py` covers it.
- **Mix station** (`is_mix=True`, slug `mix`, reserved for normal stations) is created and
  removed by `app/mix.py:sync_mix_station` based on the count of enabled normal stations
  (>1). It has no episodes of its own: `playback.ready_ids` returns ready episodes of all
  enabled normal stations for it. It is hidden from admin lists and all `/admin/stations/*`
  routes must reject `station.is_mix`; `mix.py` has no feed/worker download.
- **Accent colour** is intentionally warm orange-brown instead of DESIGN.md blue (ADR 0007);
  keep the `--accent`/`--on-accent` contrast tokens in both themes.
- **All persistent data lives under `./data`** (`/data` in the container), including SQLite,
  media and pre-migration backups. `setup.sh` backups archive `data/` without `data/media`
  and `data/tmp` (`BACKUP_EXCLUDE`, ADR 0024); a restore keeps `data/media`, and
  `feeds.reconcile_media` at worker start queues ready episodes without a file for a new
  download and deletes media files of feed stations that no episode refers to.
- **`setup.sh` cleans up before it writes** (ADR 0031): surplus backups and old images of this app
  first, then the check of the free space. A rollback checks the archive before it deletes data.
- **Never commit `.env`, secrets, `data/`, `backups/` or real personal data.** The repo is
  public: no absolute or personal paths, user or server names in tracked files.
- **Status dots in the top bar** (`app/web/common.py:status_indicators`, ADR 0015, 0021):
  only for a signed-in operator, link to the station list; orange if downloads wait while
  none runs, an update is available or episodes were pruned in the last 24 hours; red
  if storage is low and deleting old episodes cannot free enough. The tooltip lists the
  active reasons.
- **Activity icons** (`app/activity.py`, ADR 0022, 0025): arrow down only while bytes
  download (`feeds.download_episode` reports start, progress, conversion, end; the tooltip
  shows the running episode with progress, incoming Mbit/s and pending downloads),
  headphones for running streams (counted per station in `player._counted`), and a
  speedometer that is always visible with CPU, memory and storage in percent, temperature when
  readable and a line only while a conversion runs; CPU or memory at 90 % or more marks it busy. In-process state only;
  `GET /admin/activity` feeds the adaptive poll in `app.js` (2 s during downloads or
  conversions, 5 s for streams, 10 s otherwise). Station list and detail refresh
  automatically via `/admin/stations/status` and `/admin/stations/{id}/status`; both
  endpoints return structured `progress`/`progress_info` for the running episode and the
  pages show a live progress bar. The worker wakes itself immediately after a full batch
  of pending downloads (ADR 0025).
- **Telegram notifications** (ADR 0015) never log the bot token (`httpx`/`httpcore`
  loggers are set to WARNING in lifespan) and never send it to the browser: the settings
  field is write-only (empty keeps the stored token). Use `condition_started` /
  `condition_ended` for a problem that lasts, never `notify_disruption` in a loop or a retry
  (ADR 0035).
- **Container** (ADR 0020): `compose.yaml` runs read-only with all capabilities dropped
  except those the entrypoint needs for `chown` and `setpriv`. Do not write outside `/data`
  and `/tmp`. The entrypoint trusts proxy headers from 127.0.0.1 and the Docker gateway or
  `PODCAST_RADIO_TRUSTED_PROXIES`; the login limit counts failed logins per client address.
- **Update check** follows STANDARD.md section 4: at most once a day, no request in a `dev`
  build, `User-Agent: podcast-radio/<version>`, silent on errors, off via
  `PODCAST_RADIO_UPDATE_CHECK=false` or the Settings switch.
- **System log** (`app/events.py`, ADR 0026): `events.record(kind, level, **data)` opens
  its own session and never raises; events are pruned to 30 days and at most 5000 rows.
  Never put passwords, tokens or secrets into event data. Text is rendered at display
  time in `app/web/common.py:event_text` with literal `t("...")` calls so the i18n test
  sees every key; new kinds need an entry in `EVENT_ICONS` and `event_text`.
- **System load** (`app/stats.py`, `app/charts.py`, ADR 0027): the worker calls
  `stats.sampler.maybe_sample()` once per 5-minute bucket and writes `stats` only when a
  CPU delta exists (a restart in the same bucket must not overwrite a row with NULL).
  Charts are server-rendered SVG without inline script/style; keep one measure per chart
  and a `<title>` on every hit target. Current bars read live values where possible.
- **PWA** (`app/web/pwa.py`, `app/static/sw.js`, ADR 0028): `/manifest.webmanifest`,
  `/sw.js`, `/offline`, `/apple-touch-icon.png`, `/apple-touch-icon-precomposed.png` and
  `/favicon.ico` are public. The service worker caches only versioned static files and
  the offline page; never cache pages, streams or status endpoints. Static asset URLs in
  templates carry `?v={{ app_version }}`; the manifest lists PNG icons only, no SVG.
  The Media Session artwork uses the 1024/512/192 px PNGs (not the SVG favicon) so the
  iPhone lock screen stays sharp. Regenerate icons with `python3 scripts/app_icons.py`
  (needs Pillow; the generated files are committed).
- **Third-party icons:** MDI 7.4.47 paths are generated by `scripts/mdi_icons.py` into
  `app/icons_mdi.py`; add new names to `SYMBOLS` in `app/icons.py` and rerun the script, and
  keep `THIRD_PARTY_NOTICES.md` and `REUSE.toml` in sync.

## Tests

- `pytest` covers feed pagination/parsing and `preview_feed` with `httpx.MockTransport`,
  station refresh deduplication, download/transcode with a generated tone (skipped if ffmpeg
  is missing), live timeline advance/trim/extension, async stream start and end, web routes
  (login, CSRF, station CRUD and on/off, feed URL test endpoint, confirmation page,
  settings), the update check, episode limit/storage/mix features, automatic deletion
  (`test_room.py`), stream cache (`test_streamcache.py`), Telegram
  notifications (`test_notify.py`), preflight, migrations against the models, podcast
  search, activity icons (`test_activity.py`), system log/stats/settings charts and PWA
  routes (`test_system.py`), sign-in form and passkeys with a software authenticator
  (`test_passkeys.py`), own files, setup status and removed cover images (`test_uploads.py`),
  limits and safeguards
  (`test_hardening.py`: private addresses, size caps, retries, login limit, health check,
  stream limit, secure cookie) and i18n catalog sync.
- Async generators are tested with `asyncio.run(...)`; no extra plugin.
- Tests set `PODCAST_RADIO_*` env in `tests/conftest.py` before importing app modules and
  use a fresh temporary `data/` directory per test (engine/settings reset in fixtures).
- Not tested automatically: passkeys and AutoFill on real devices, real podcast feeds, real
  container build, `setup.sh` with real Docker (`test_setup_script.py` uses stand-ins).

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
- Wording (STANDARD.md section 9): English UI texts follow ASD-STE100 Simplified Technical
  English, German texts the corresponding rules (tekom guideline "Regelbasiertes
  Schreiben"). Instructions in the imperative (English) or infinitive (German), no
  "please"/"bitte", active voice, one instruction per sentence, at most 20 words per
  instruction and 25 per description, one term per thing. Fixed terms:

  | English | German |
  |---|---|
  | station | Sender |
  | episode | Folge |
  | storage | Speicherplatz |
  | download (verb) | herunterladen |
  | on / off, switch on / switch off | ein / aus, einschalten / ausschalten |
  | delete | löschen |
  | pause (downloads) | anhalten |
  | refresh (a feed) | aktualisieren |
  | short name (slug) | Kurzname |
  | stream address | Stream-Adresse |
  | prebuffer | Vorlaufpuffer |
  | passkey | Passkey |
<!-- REUSE-IgnoreStart -->
- Every new source file starts with
  `SPDX-FileCopyrightText: 2026 Michael Resch` and
  `SPDX-License-Identifier: EUPL-1.2`. Documentation (`*.md`), templates and files without
  comment syntax are covered by `REUSE.toml`.
<!-- REUSE-IgnoreEnd -->
- New shipped third-party code (library, font, data set) goes into
  `THIRD_PARTY_NOTICES.md` with version, license and location of the license text.
- The browser loads nothing from third parties. The server fetches only feeds/podcast
  audio, the podcast search (Apple, switchable), the update check (switchable) and sends
  Telegram messages only when the operator set them up; it sends nothing that identifies
  the installation.
- Do not change behavior described in an accepted ADR without writing a new ADR.
