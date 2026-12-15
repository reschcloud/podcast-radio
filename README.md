# Podcast Radio

Self-hosted web radio that downloads podcast episodes and streams each podcast as its own
always-on station, with a browser player and a web GUI for managing the stations.

![Podcast Radio player](docs/screenshots/main.png)

## Quickstart

You need a Linux server (amd64 or arm64) with Docker and the Compose plugin. If Docker is
missing, the script offers to install it.

```sh
curl -fsSL https://raw.githubusercontent.com/reschcloud/podcast-radio/main/setup.sh | sh
```

The script creates the folder `podcast-radio`, generates `.env` with a random secret and GUI
password, starts the latest release and prints the GUI login. Open
`http://127.0.0.1:8000` on the server (set `PODCAST_RADIO_BIND=0.0.0.0` in `.env` and run
`docker compose up -d` to reach it from other devices, or use a reverse proxy), sign in with
the printed username and password, then add your first podcast under **Stations → Add
station**. Both are stored in plain text in `.env` (`PODCAST_RADIO_ADMIN_USER`,
`PODCAST_RADIO_ADMIN_PASSWORD`); change them there and run `docker compose up -d` (this
signs everyone out).

**Update** – in the installation folder: `./setup.sh update` (details: [Update](#update)).

**Uninstall** – in the installation folder: `./setup.sh uninstall`. It stops and removes the
app and asks before it deletes `data/`, `.env` and `backups/`; then delete the folder.

## Update

In the installation folder:

```sh
./setup.sh update
```

The app checks once a day whether a new release exists and shows it next to the version
number. Before an update, `setup.sh` shows the upgrade notes and makes a backup; if
something goes wrong, `./setup.sh rollback` returns to the previous version and its data.

## Features

- **Stations as podcasts:** add any RSS/Atom feed with audio enclosures; feeds are refreshed
  periodically and new episodes are downloaded automatically, including WordPress feed
  pagination (`?paged=N`). Fresh installations start with two disabled example stations
  (Photography Matters, Audiodump) that can be enabled or deleted.
- **Manage in the browser:** enable/disable, edit, refresh, retry failed downloads or delete
  stations; search Apple Podcasts by name while adding a station to pick the feed URL
  (server-side, switchable via `PODCAST_RADIO_PODCAST_SEARCH`); test a feed URL while adding
  or editing a station; see episode status, sizes, durations and last feed errors.
- **Appearance in Settings:** the single settings menu (**Settings** in the top bar after
  sign-in) contains the auto/light/dark theme choice and the language selector.
- **Resilient live playback:** episodes are normalized to one constant-bitrate MP3 format
  (default 96 kbps mono, configurable via `.env`), the server sends a prebuffer burst at
  connect (default 30 s, configurable in Settings) and then stays in real time; the browser
  keeps the buffer and automatically reconnects at the live position when the network drops.
- **One live timeline per station:** every listener hears the same shuffled playlist and
  position; reconnecting resumes where the station currently is.
- **Episode limit:** in Settings you choose how many of the newest episodes are kept per
  station (default 20, `0` = unlimited); older episodes and files are removed.
- **Storage monitoring:** downloads and ffmpeg transcoding stop/pause before the data volume
  falls below the configured reserve (Settings, default 500 MB) or below 20 % free; the GUI
  shows free space and warns when downloads are paused, including a warning on the player
  screen. By default, the oldest episodes are discarded to make room when storage is low
  (configurable globally in Settings and per station, both default on); if disabled or no
  eligible episodes exist, downloads wait until space is free. Download bandwidth, prebuffer
  and feed refresh interval are configurable in Settings as well.
- **Mix station:** as soon as more than one station is enabled, a **Mix** station appears in
  the player and shuffles all episodes across all enabled stations.
- **Archive-ready downloads:** normalized MP3s carry ID3 tags (episode title as title, station
  as artist/album, publication date) so the media folder stays usable in normal audio players
  and as an archive (see [Archive](#archive)).
- **Telegram notifications:** disruptions such as feed refresh failures, failed downloads
  and storage-low download pauses can be sent to a Telegram chat (configure bot token and
  chat ID in `.env`; repeated events are throttled).
- **No third-party resources in the browser**, German and English UI, dark/light/auto theme,
  installable admin account kept in the local database.

![Stations](docs/screenshots/stations.png)

![Settings](docs/screenshots/settings.png)

## Configuration

Bootstrap, secret and format settings are in `.env`; [`.env.example`](.env.example) explains
each one. After a change: `docker compose up -d`. Runtime settings (prebuffer, feed refresh
interval, download bandwidth limit, storage reserve, episode limit, pruning, theme/language)
are available in the web GUI and stored in the database.

| Variable | Default | Meaning |
|---|---|---|
| `PODCAST_RADIO_VERSION` | set by `setup.sh` | installed release |
| `PODCAST_RADIO_BIND` | `127.0.0.1` | published address; `0.0.0.0` exposes the app directly |
| `PODCAST_RADIO_PORT` | `8000` | published port |
| `PODCAST_RADIO_UPDATE_CHECK` | `true` | daily check for new releases on GitHub |
| `PODCAST_RADIO_SECRET_KEY` | generated | signs the session cookie |
| `PODCAST_RADIO_ADMIN_USER` | `admin` | GUI username (plain text in `.env`) |
| `PODCAST_RADIO_ADMIN_PASSWORD` | generated | GUI password (plain text in `.env`, min. 12 characters) |
| `PODCAST_RADIO_BITRATE` | `96k` | MP3 bitrate of downloads and stream |
| `PODCAST_RADIO_CHANNELS` | `1` | `1` mono or `2` stereo |
| `PODCAST_RADIO_PODCAST_SEARCH` | `true` | search Apple Podcasts (iTunes Search API) when adding stations; `false` disables external search |
| `PODCAST_RADIO_SEARCH_COUNTRY` | `AT` | Apple storefront country code for search results |
| `PODCAST_RADIO_TELEGRAM_BOT_TOKEN` | empty | Telegram bot token for disruption notifications; empty = off |
| `PODCAST_RADIO_TELEGRAM_CHAT_ID` | empty | Telegram chat ID for disruption notifications |
| `PODCAST_RADIO_COOKIE_SECURE` | `false` | `true` behind HTTPS/reverse proxy |
| `TZ` | host timezone | time zone for logs and dates |

## Operation

### Commands

```sh
./setup.sh status          # containers, health, installed and latest version
./setup.sh update [X.Y.Z]  # update to the latest or a given release
./setup.sh rollback        # previous version and the data from before the last update
./setup.sh backup          # backup of data/, .env and compose.yaml into backups/
./setup.sh uninstall       # stop and remove the app; asks before deleting data
./setup.sh help
```

Without the script:

```sh
# in .env: PODCAST_RADIO_VERSION=X.Y.Z
docker compose pull && docker compose up -d
```

Local changes to the compose setup go into `compose.override.yaml`; updates never touch it.
Data (SQLite database and downloaded episodes) lives under `./data`.

### Reverse proxy and TLS

Run the app behind a reverse proxy with a certificate and set
`PODCAST_RADIO_COOKIE_SECURE=true` (and usually `PODCAST_RADIO_BIND=127.0.0.1`).
The stream is an endless MP3 response, so buffering must be off and timeouts long enough.
Keep the original `Host`/`X-Forwarded-Proto` headers so login cookies and HSTS work.

Example for **Caddy**:

```caddyfile
radio.example.org {
    reverse_proxy 127.0.0.1:8000
}
```

Example for **nginx**:

```nginx
server {
    listen 80;
    server_name radio.example.org;
    return 301 https://$host$request_uri;
}

server {
    listen 443 ssl;
    http2 on;  # nginx < 1.25.1: listen 443 ssl http2;
    server_name radio.example.org;

    ssl_certificate     /etc/letsencrypt/live/radio.example.org/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/radio.example.org/privkey.pem;

    client_max_body_size 2m;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;

        # Endless MP3 stream: no buffering, long timeouts (avoids audio hiccups).
        proxy_buffering off;
        proxy_cache off;
        proxy_request_buffering off;
        proxy_read_timeout 1h;
        proxy_send_timeout 1h;
    }
}
```

Example for **Apache** (2.4, e.g. Debian/Ubuntu `sites-available/podcast-radio.conf`):

```apache
<VirtualHost *:80>
    ServerName radio.example.org
    RewriteEngine On
    RewriteRule ^ https://%{HTTP_HOST}%{REQUEST_URI} [R=301,L]
</VirtualHost>

<VirtualHost *:443>
    ServerName radio.example.org
    SSLEngine on
    SSLCertificateFile      /etc/letsencrypt/live/radio.example.org/fullchain.pem
    SSLCertificateKeyFile   /etc/letsencrypt/live/radio.example.org/privkey.pem

    ProxyPreserveHost On
    RequestHeader set X-Forwarded-Proto "https"
    ProxyTimeout 3600

    # flushpackets avoids buffering the endless MP3 stream -> fewer playback hiccups.
    ProxyPass / http://127.0.0.1:8000/ flushpackets=on
    ProxyPassReverse / http://127.0.0.1:8000/
</VirtualHost>
```

Enable the needed Apache modules and reload:
`sudo a2enmod proxy proxy_http headers ssl rewrite && sudo systemctl reload apache2`.

### Backup and restore

`./setup.sh backup` writes `backups/<app>-<timestamp>.tar.gz` with `data/`, `.env` and
`compose.yaml`. Copy it to another system as well. Restore on a new server: install, stop
with `docker compose down`, unpack the archive in the installation folder, start with
`docker compose up -d`.

### Transcoding

Episodes are transcoded **once when downloaded**, never while streaming. The feed's original
file is written to `data/tmp/` only temporarily, converted with `ffmpeg` (`libmp3lame`,
constant bitrate `PODCAST_RADIO_BITRATE`, `44100 Hz`, `PODCAST_RADIO_CHANNELS`, default mono)
and deleted afterwards. Only the normalized MP3 remains under
`data/media/<station-id>/<episode-id>.mp3`; the original files are **not kept**. Changing
`PODCAST_RADIO_BITRATE` or `PODCAST_RADIO_CHANNELS` affects new downloads only, existing
episodes are not re-encoded automatically.

### Archive

Downloaded episodes are normalized MP3 files under `data/media/<station-id>/<episode-id>.mp3`.
The internal ID filenames keep the mapping stable when feed titles change or new episodes
arrive; `data/podcast-radio.sqlite3` maps each file to its station, title, feed GUID,
publication date and source URL. Every new download is tagged with ID3 metadata:

- `title`: episode title
- `artist` / `album`: station title
- `date`: publication date (`YYYY-MM-DD`)

Copying `data/` (or `./setup.sh backup`) therefore keeps an archive that normal audio players
can browse and sort by podcast and date even without the app. Older files downloaded before
this tagging was added keep their old tags until they are downloaded/transcoded again.

### Troubleshooting

```sh
docker compose ps
docker compose logs --tail 100 app
```

- **No episodes appear:** open the station and press **Refresh now**; feed errors are shown
  on the station page.
- **Playback still stutters:** lower `PODCAST_RADIO_BITRATE` to `64k` (and keep
  `PODCAST_RADIO_CHANNELS=1`), or raise the prebuffer in Settings to `60` seconds.
- **Disk full / downloads paused:** the storage guard pauses when free space is below the
  configured reserve or below 20 % (the player shows a warning at > 80 % used).
  Check whether "discard oldest episodes when storage is low" is enabled in Settings and on
  the station; otherwise lower the episode limit or free space on the data volume. Pending
  episodes continue automatically once space is free.
- **Forgot admin password:** edit `PODCAST_RADIO_ADMIN_PASSWORD` in `.env` and run
  `docker compose up -d`; changing it signs out all existing sessions.

## Development

Instructions for development and for coding agents are in [AGENTS.md](AGENTS.md),
decisions with their reasons in [docs/adr/](docs/adr/README.md).

```sh
git clone https://github.com/reschcloud/podcast-radio.git
cd podcast-radio
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
PODCAST_RADIO_DATA_DIR=./data PODCAST_RADIO_SECRET_KEY=dev-secret-dev-secret-dev-secret-dev \
  PODCAST_RADIO_ADMIN_PASSWORD=dev-password-123 \
  PODCAST_RADIO_WORKER_ENABLED=false PODCAST_RADIO_UPDATE_CHECK=false \
  .venv/bin/uvicorn app.main:app --reload --port 8000
```

The container image includes `ffmpeg` for normalizing downloads. Tests:
`.venv/bin/pytest`, `.venv/bin/ruff check .`, `.venv/bin/ruff format --check .`.

## License

Podcast Radio is licensed under the [European Union Public Licence 1.2](LICENSE)
(EUPL-1.2). Third-party components and their licenses are listed in
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
