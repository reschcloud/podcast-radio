# Podcast Radio

Selbst gehostetes Webradio: lädt Podcast-Folgen herunter und spielt jeden Podcast als eigenen
Sender, der ständig läuft – mit Player im Browser und einer Weboberfläche zum Verwalten.

![Player von Podcast Radio](docs/screenshots/main.png)

## Schnellstart

Voraussetzung: ein Linux-Server (amd64 oder arm64) mit Docker und dem Compose-Plugin. Fehlt
Docker, bietet das Skript die Installation an.

```sh
curl -fsSL https://raw.githubusercontent.com/reschcloud/podcast-radio/main/setup.sh | sh
```

Das Skript legt den Ordner `podcast-radio` an, erzeugt `.env` mit einem zufälligen Schlüssel
und GUI-Passwort, startet die neueste Version und zeigt die Anmeldedaten. Dann
`http://127.0.0.1:8000` auf dem Server öffnen, anmelden und unter **Sender → Sender
hinzufügen** den ersten Podcast eintragen. Für Handys und andere Geräte im Heimnetz siehe
[Zugriff aus dem Heimnetz](#zugriff-aus-dem-heimnetz).

**Update** – im Installationsordner: `./setup.sh update` (Details: [Update](#update)).

**Deinstallieren** – im Installationsordner: `./setup.sh uninstall`. Das Skript stoppt und
entfernt die App und fragt, bevor es `data/`, `.env` und `backups/` löscht. Danach den Ordner
löschen.

## Update

Im Installationsordner:

```sh
./setup.sh update
```

Die App prüft einmal täglich, ob es eine neue Version gibt, und zeigt sie neben der
Versionsnummer an. Vor dem Update zeigt `setup.sh` die Hinweise zur neuen Version und macht
ein Backup. Bei einem Problem führt [`./setup.sh rollback`](#rollback) zur vorherigen Version
und ihren Daten zurück.

## Funktionen

- **Sender aus Podcasts:** jeden RSS-/Atom-Feed mit Audio-Anhängen hinzufügen. Die App liest
  die Feeds regelmäßig und lädt neue Folgen automatisch herunter, auch ältere Seiten von
  WordPress-Feeds (`?paged=N`). Neue Installationen haben zwei ausgeschaltete Beispielsender
  (Photography Matters, Audiodump); sie lassen sich in der Senderliste einschalten oder
  löschen.
- **Eigene Dateien:** Beim Hinzufügen **Eigene Dateien** wählen, den Sender speichern und auf
  seiner Seite Audiodateien hochladen (MP3, M4A, OGG, FLAC, WAV und andere, bis 2 GB je Datei).
  Der Dateiname wird zum Titel. Die App löscht hochgeladene Folgen nie automatisch.
  Nur Dateien, die sie nicht umwandeln kann, löscht sie nach 7 Tagen.
- **Verwalten im Browser:** Sender ein- und ausschalten, bearbeiten, aktualisieren, Downloads
  wiederholen und löschen. Beim Hinzufügen nach Namen in Apple Podcasts suchen (auf dem
  Server, abschaltbar); die Auswahl eines Treffers prüft die Feed-URL sofort. Die
  Senderseite zeigt bei neuen Sendern jeden Schritt (Feed prüfen, Folgenliste laden, Folgen
  herunterladen) und danach den Stand der Downloads; sie aktualisiert sich selbst. Die
  Senderliste zeigt Beschreibung, Spielzeit, Größe und neueste Folge.
- **Stabile Wiedergabe:** Die App wandelt alle Folgen in ein MP3-Format mit fester Bitrate
  (Standard 96 kBit/s mono). Beim Verbinden sendet der Server einen Vorlaufpuffer (Standard
  30 Sekunden), danach in Echtzeit. Bricht die Verbindung ab, verbindet sich der Player
  automatisch neu.
- **Player fürs Handy:** Sender antippen zum Hören, nochmals antippen zum Beenden. Ein
  Leuchten zeigt Puffern und Wiedergabe; Text erscheint nur bei Problemen. Der
  Sperrbildschirm und das Auto zeigen die laufende Folge und ein hochauflösendes Icon
  (Media Session); im Player selbst läuft der Titel der Folge als Laufschrift in der Kachel, wenn das in den
  Einstellungen eingeschaltet ist.
- **Als App installierbar (PWA):** Über HTTPS (oder auf `localhost`) lässt sich die App
  in Chrome und Edge als App installieren; iOS fügt sie über „Zum Home-Bildschirm“ hinzu.
  Sie hat ein eigenes Icon, einen Startbildschirm und zeigt offline eine Hinweisseite.
  Die Icons liegen als PNG in den Größen 192, 512, maskierbar und als Apple-Touch-Icon vor.
- **Eine Live-Zeitleiste pro Sender:** Alle hören dieselbe gemischte Reihenfolge und Stelle.
- **Mix-Sender:** Sind mehr als ein Sender eingeschaltet, erscheint der Sender **Mix** mit
  allen Folgen aller eingeschalteten Sender in zufälliger Reihenfolge.
- **Anzahl der Folgen:** In den Einstellungen festlegen, wie viele der neuesten Folgen pro
  Sender bleiben (Standard 20, `0` = keine Grenze).
- **Audioformat:** Bitrate und Kanäle in den Einstellungen ändern. Eine Warnung zeigt, wenn
  vorhandene Folgen noch ein altes Format haben; ein Knopf wandelt sie in der App um (fehlt
  eine Datei, lädt die App das Original neu herunter).
- **Speicherplatz im Blick:** Downloads halten an, bevor weniger als die Speicherreserve
  (Standard 500 MB) oder weniger als 20 % frei sind. Jeder Sender hat einen Schalter für das
  [automatische Löschen](#automatisches-löschen). Vorübergehende Download-Fehler wiederholt die
  App automatisch.
- **Archivtaugliche Dateien:** Die MP3-Dateien haben ID3-Tags (siehe [Archiv](#archiv)).
- **Telegram-Benachrichtigungen:** Bei Feed- und Download-Fehlern, wenig Speicherplatz und
  gelöschten Folgen sendet die App eine Nachricht. Ein Problem, das andauert, meldet sie nur
  einmal, bis es behoben ist. Bot-Token und Chat-ID in den
  Einstellungen eintragen; dort gibt es eine Anleitung und eine Testnachricht.
- **Statuspunkte und Aktivität:** Angemeldet zeigt die Kopfzeile oben rechts:
  - Pfeil nach unten: ein Download läuft (Tooltip: laufende Folge mit Fortschritt,
    eingehender Traffic in Mbit/s und wartende Downloads).
  - Kopfhörer: Streams laufen (Tooltip: Anzahl je Sender).
  - Tacho: immer sichtbar mit CPU, Arbeitsspeicher und Speicherplatz in Prozent, Temperatur
    (wenn lesbar) und laufender Umwandlung.
  - Punkt: wartende Downloads, neue Versionen und Folgen in einem alten Audioformat
    (orange) oder blockierte Downloads (rot).

  Während Downloads oder Umwandlungen laufen, aktualisiert sich die Anzeige alle 2 Sekunden;
  Senderliste und Senderseite zeigen den Fortschritt der laufenden Folge mit Balken.
- **Systemauslastung und Systemprotokoll:** In den Einstellungen zeigt die Karte
  **Systemauslastung** aktuelle Balken für Speicherplatz, Arbeitsspeicher, CPU und
  Temperatur sowie Diagramme der letzten 24 Stunden oder 30 Tage. Das **Systemprotokoll**
  listet die Ereignisse der letzten 30 Tage (Anmeldungen, Senderänderungen, Feed- und
  Downloadfehler, Speicherplatz, Updates und Hintergrundfehler).
- **Einfache Anmeldung:** nur mit einem Passwort, auf Wunsch zusätzlich mit
  [Passkeys](#passkeys).
- **Keine Inhalte von Dritten im Browser**, Oberfläche auf Deutsch und Englisch, helles und
  dunkles Design.

![Senderliste](docs/screenshots/stations.png)

![Einstellungen](docs/screenshots/settings.png)

## Konfiguration

Start- und Sicherheitseinstellungen stehen in `.env`; [`.env.example`](.env.example)
erklärt jede. Nach einer Änderung: `docker compose up -d`. Alles andere (Audioformat,
Vorlaufpuffer, Feed-Aktualisierung, Download-Begrenzung, Speicherreserve, Anzahl der Folgen,
Feeds aus dem lokalen Netz, Telegram, Design, Sprache) steht
in der Weboberfläche unter **Einstellungen** und wird in der Datenbank gespeichert.

| Variable | Standard | Bedeutung |
|---|---|---|
| `PODCAST_RADIO_VERSION` | von `setup.sh` gesetzt | installierte Version |
| `PODCAST_RADIO_BIND` | `127.0.0.1` | Adresse, auf der die App erreichbar ist; `0.0.0.0` = alle Netzwerke |
| `PODCAST_RADIO_PORT` | `8000` | Port |
| `PODCAST_RADIO_UPDATE_CHECK` | `true` | täglich bei GitHub nach neuen Versionen suchen |
| `PODCAST_RADIO_SECRET_KEY` | erzeugt | signiert das Sitzungs-Cookie |
| `PODCAST_RADIO_ADMIN_PASSWORD` | erzeugt | Passwort der Oberfläche (Klartext in `.env`, mindestens 12 Zeichen) |
| `PODCAST_RADIO_BITRATE` | `96k` | Anfangs-Bitrate für neue Installationen und Upgrades; danach in den Einstellungen |
| `PODCAST_RADIO_CHANNELS` | `1` | Anfangs-Kanäle (`1` mono oder `2` stereo); danach in den Einstellungen |
| `PODCAST_RADIO_PODCAST_SEARCH` | `true` | Suche in Apple Podcasts beim Hinzufügen; `false` schaltet sie aus |
| `PODCAST_RADIO_SEARCH_COUNTRY` | `AT` | Ländercode für die Suchergebnisse |
| `PODCAST_RADIO_COOKIE_SECURE` | `false` | `true` = Cookie immer nur über HTTPS; über HTTPS setzt die App es ohnehin |
| `PODCAST_RADIO_TRUSTED_PROXIES` | leer | Reverse Proxys, deren `X-Forwarded-For` gilt; leer = 127.0.0.1 und Docker-Gateway |
| `PODCAST_RADIO_MAX_STREAMS` | `50` | höchstens so viele Hörer gleichzeitig |
| `TZ` | Zeitzone des Servers | Zeitzone für Logs und Datumsangaben |

Passwort ändern: in `.env` bearbeiten, dann `docker compose up -d`. Das meldet alle Sitzungen
ab. Einen Benutzernamen gibt es nicht.

### Passkeys

Unter **Einstellungen → Passkeys** lassen sich Passkeys hinzufügen, um sich ohne Passwort
anzumelden (Face ID, Fingerabdruck, Geräte-PIN oder Passwortmanager). Das Passwort aus der
`.env` funktioniert immer.

- Passkeys brauchen HTTPS mit einem gültigen Zertifikat und einen Domainnamen (siehe
  [Reverse Proxy und TLS](#reverse-proxy-und-tls)). Mit einer IP-Adresse funktionieren sie nicht.
- Ein Passkey gilt nur für die Domain, unter der er hinzugefügt wurde.
- Ein neues Passwort löscht keine Passkeys: Passkeys verlorener Geräte in den Einstellungen
  löschen.

## Betrieb

### Befehle

```sh
./setup.sh status          # Container, Zustand, installierte und neueste Version
./setup.sh update [X.Y.Z]  # auf die neueste oder eine bestimmte Version aktualisieren
./setup.sh rollback        # vorherige Version mit den Daten von vor dem letzten Update
./setup.sh backup          # Backup von Datenbank, .env und compose.yaml in backups/ (ohne Folgen)
./setup.sh uninstall       # App stoppen und entfernen; fragt vor dem Löschen der Daten
./setup.sh help
```

Ohne Skript:

```sh
# in .env: PODCAST_RADIO_VERSION=X.Y.Z
docker compose pull && docker compose up -d
```

Eigene Änderungen am Compose-Setup in `compose.override.yaml` eintragen; Updates ändern diese
Datei nie. Die Daten (SQLite-Datenbank und Folgen) liegen unter `./data`. Der Container läuft
mit schreibgeschütztem Dateisystem und ohne zusätzliche Rechte; eigene Erweiterungen dürfen
nur nach `/data` und `/tmp` schreiben.

### Zugriff aus dem Heimnetz

Standardmäßig ist die App nur auf dem Server selbst erreichbar (`127.0.0.1`). Für Handys im
Heimnetz:

1. In `.env` `PODCAST_RADIO_BIND=0.0.0.0` setzen.
2. `docker compose up -d` ausführen.
3. Auf dem Handy `http://<IP-Adresse des Servers>:8000` öffnen.

Für den Zugriff aus dem Internet einen Reverse Proxy mit HTTPS verwenden (nächster
Abschnitt) und `PODCAST_RADIO_BIND=127.0.0.1` lassen.

### Reverse Proxy und TLS

Der Stream ist eine endlose MP3-Antwort: Pufferung im Proxy ausschalten und lange Timeouts
setzen. Die Header `Host` und `X-Forwarded-Proto` weitergeben, damit Anmeldung und HSTS
funktionieren. Ein Reverse Proxy auf demselben Server gilt automatisch als vertrauenswürdig;
die Login-Sperre sieht dann die echten Adressen der Clients.

Beispiel für **Caddy**:

```caddyfile
radio.example.org {
    reverse_proxy 127.0.0.1:8000
}
```

Beispiel für **nginx**:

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

        # Endloser MP3-Stream: keine Pufferung, lange Timeouts (keine Aussetzer).
        proxy_buffering off;
        proxy_cache off;
        proxy_request_buffering off;
        proxy_read_timeout 1h;
        proxy_send_timeout 1h;
    }
}
```

Beispiel für **Apache** (2.4, z. B. Debian/Ubuntu `sites-available/podcast-radio.conf`):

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

    # flushpackets verhindert die Pufferung des endlosen MP3-Streams.
    ProxyPass / http://127.0.0.1:8000/ flushpackets=on
    ProxyPassReverse / http://127.0.0.1:8000/
</VirtualHost>
```

Die nötigen Apache-Module aktivieren und neu laden:
`sudo a2enmod proxy proxy_http headers ssl rewrite && sudo systemctl reload apache2`.

### Backup und Wiederherstellung

`./setup.sh backup` schreibt `backups/<app>-<Zeitstempel>.tar.gz` mit `data/`, `.env` und
`compose.yaml`. Die Folgen (`data/media/`) und `data/tmp/` sind **nicht** im Backup: Das
Backup enthält Datenbank, Einstellungen und Sender, ist klein und in Sekunden fertig. Fehlen
nach einer Wiederherstellung Folgen, lädt die App sie beim Start erneut herunter. Folgen,
die der Feed nicht mehr anbietet, sind dann verloren; wer sie behalten will, kopiert
`data/media/` selbst auf ein anderes System. Das gilt auch für selbst hochgeladene Dateien:
Die App kann sie nicht neu herunterladen, deshalb die Originale behalten.

Das Skript behält die 7 neuesten Backups, das letzte vor einem Update bleibt immer. Vor jedem
Backup und Update räumt es zuerst auf und löscht dabei auch alte Images der App. Passt ein Backup nicht mehr auf die Festplatte,
bricht es ab und ändert nichts; alte Backups dann löschen oder auf ein anderes System
kopieren.

Auf einem neuen Server wiederherstellen: installieren, mit `docker compose down` stoppen, das
Archiv im Installationsordner entpacken, mit `docker compose up -d` starten. Die App lädt die
Folgen danach neu herunter.

### Rollback

`./setup.sh rollback` stellt die Version und die Daten von vor dem letzten Update wieder her.
Vorher sichert das Skript den aktuellen Stand. Alles, was seit dem Update geändert wurde, geht
verloren. Die Folgen in `data/media/` bleiben liegen; Podcast-Folgen, die seit dem Update dazukamen,
löscht die App beim nächsten Start, fehlende lädt sie erneut herunter. Hochgeladene Dateien, die
der alte Stand nicht kennt, verschiebt sie nach `data/media/unassigned/<Sender-ID>/`. Nach 7 Tagen
löscht sie diese Dateien.

### Automatisches Löschen

Der Schalter „Bei wenig Speicherplatz die ältesten Folgen dieses Senders löschen“ gibt die alten
Folgen eines Senders frei. In der Senderliste zeigt dann ein blaues Icon mit der Anzahl
der automatisch gelöschten Folgen, dass er ein ist. Passt eine neue Folge nicht mehr auf die Festplatte, gilt:

1. Hat ihr Sender den Schalter ein, löscht die App zuerst dessen älteste Folgen.
2. Reicht das nicht oder ist der Schalter aus, geben die anderen Sender mit eingeschaltetem
   Schalter ihre ältesten Folgen ab; der Sender mit dem größten Speicherverbrauch beginnt.
3. Immer bleiben: die 3 neuesten Folgen jedes Senders, alle Folgen von Sendern mit
   ausgeschaltetem Schalter, hochgeladene Dateien und Folgen, die neuer sind als die neue Folge.
4. Würde das Löschen nicht genug Platz schaffen, löscht die App nichts. Der Download wartet, bis
   die Folge passt. Pro Sender meldet die App nur die erste wartende Folge.

Die App lädt gelöschte Folgen nicht von selbst wieder herunter. Auf der Senderseite geht das mit
**Entfernte Folgen erneut herunterladen**. Die Senderliste zeigt je Sender, wie viele
seiner Folgen heruntergeladen sind; gelöschte Folgen zählen zur Gesamtzahl. Die Anzahl der
automatisch gelöschten Folgen enthält auch die, die wegen der Anzahl der Folgen entfernt wurden.

### Fehlende Folgen beim Hören laden

Folgen, für die der Speicherplatz nicht reicht, können trotzdem laufen. Dazu in **Einstellungen →
Stream und Speicherplatz** „Fehlende Folgen beim Hören laden“ einschalten (Standard: aus).

- Hört jemand einen Sender länger als eine Minute, lädt die App eine fehlende Folge im Voraus und
  löscht sie nach dem Abspielen. Ohne Hörer lädt sie nichts.
- Gespeicherte und fehlende Folgen wechseln sich ab. Klappt ein Download nicht rechtzeitig, läuft
  eine gespeicherte Folge. Zum Start braucht ein Sender mindestens eine gespeicherte Folge.
- Der Speicherplatz dafür (Standard 500 MB) bleibt zusätzlich zur Reserve frei. Normale Downloads
  haben dadurch weniger Platz; Sender mit automatischem Löschen geben dafür alte Folgen ab.
- Die App lädt die Folge bei jedem Abspielen neu. Das braucht Datenvolumen.

### Umwandlung

Die App wandelt jede Folge **beim Herunterladen** um, nie beim Abspielen. Die Originaldatei
liegt nur kurz in `data/tmp/`. `ffmpeg` wandelt sie um (`libmp3lame`, feste Bitrate und
Kanäle aus **Einstellungen → Audioformat**, 44100 Hz, Standard 96 kBit/s mono); danach
löscht die App das Original. Nur die MP3-Datei bleibt unter
`data/media/<Sender-ID>/<Folgen-ID>.mp3`. Eine Änderung von Bitrate oder Kanälen gilt für
neue Downloads. Cover- und Kapitelbilder speichert die App nicht. Die Einstellungen zeigen, wie viele vorhandene Folgen noch ein anderes
Format haben, und bieten an, sie umzuwandeln. Fehlt dabei eine Datei, lädt die App das
Original erneut herunter.

### Archiv

Die Folgen liegen als MP3-Dateien unter `data/media/<Sender-ID>/<Folgen-ID>.mp3`. Die
Dateinamen mit internen IDs bleiben gleich, wenn sich Titel im Feed ändern;
`data/podcast-radio.sqlite3` ordnet jede Datei Sender, Titel, Feed-GUID, Datum und Quell-URL
zu. Jeder neue Download hat ID3-Tags:

- `title`: Titel der Folge
- `artist` / `album`: Titel des Senders
- `date`: Veröffentlichungsdatum (`JJJJ-MM-TT`)

Eine Kopie von `data/` ist damit auch ohne die App ein Archiv, das
normale Audio-Player nach Podcast und Datum sortieren. Ältere Dateien behalten ihre alten
Tags, bis die App sie erneut herunterlädt.

### Fehlersuche

```sh
docker compose ps
docker compose logs --tail 100 app
```

- **Keine Folgen erscheinen:** Den Sender öffnen und **Jetzt aktualisieren** wählen. Die
  Senderseite zeigt Feed-Fehler.
- **Feed aus dem Heimnetz lädt nicht:** Die App verbindet sich standardmäßig nicht mit
  Adressen im Heimnetz. In **Einstellungen → Stream und Speicherplatz** „Feeds und Audio aus
  dem lokalen Netz erlauben“ einschalten.
- **Wiedergabe stockt:** In **Einstellungen → Audioformat** die Bitrate auf 64 kBit/s
  senken (Mono lassen), die vorhandenen Folgen umwandeln, oder den Vorlaufpuffer in den
  Einstellungen auf 60 Sekunden erhöhen.
- **Downloads angehalten:** Weniger als die Speicherreserve oder weniger als 20 % sind frei.
  Prüfen, ob das [automatische Löschen](#automatisches-löschen) bei den Sendern eingeschaltet
  ist. Sonst die Anzahl der Folgen senken oder Speicherplatz frei
  machen, zum Beispiel alte Backups in `backups/` löschen. Wartende Folgen laden danach
  automatisch.
- **Passwort vergessen:** `PODCAST_RADIO_ADMIN_PASSWORD` in `.env` ändern und
  `docker compose up -d` ausführen. Das meldet alle Sitzungen ab.
- **Meldung „Your kernel does not support memory limit capabilities …“:** Der Kernel hat
  die Speicher-cgroup ausgeschaltet (Standard bei Raspberry Pi OS). Docker ignoriert dann
  das Speicherlimit aus `compose.yaml`; die App läuft normal. Um das Limit zu nutzen,
  `cgroup_enable=memory` an die Zeile in `/boot/firmware/cmdline.txt` anhängen und den
  Pi neu starten.
- **Zustand „unhealthy“:** `/healthz` meldet einen Fehler, wenn die Datenbank nicht
  erreichbar ist oder die Hintergrundarbeit 15 Minuten keinen Fortschritt macht. Das Log
  zeigt den Grund; `docker compose restart` startet die App neu.

## Entwicklung

Anleitungen für Entwicklung und Coding-Agents stehen in [AGENTS.md](AGENTS.md),
Entscheidungen mit Begründung in [docs/adr/](docs/adr/README.md).

```sh
git clone https://github.com/reschcloud/podcast-radio.git
cd podcast-radio
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
PODCAST_RADIO_DATA_DIR=./data PODCAST_RADIO_SECRET_KEY=dev-secret-dev-secret-dev-secret-dev \
  PODCAST_RADIO_ADMIN_PASSWORD=dev-password-123 \
  PODCAST_RADIO_WORKER_ENABLED=false PODCAST_RADIO_UPDATE_CHECK=false \
  .venv/bin/uvicorn app.main:app --reload --port 8000
```

Das Container-Image enthält `ffmpeg` für die Umwandlung. Tests und Prüfungen:
`.venv/bin/pytest`, `.venv/bin/ruff check .`, `.venv/bin/ruff format --check .`.

## Lizenz

Podcast Radio steht unter der [European Union Public Licence 1.2](LICENSE) (EUPL-1.2).
Drittkomponenten und ihre Lizenzen stehen in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
