# 0028 – Installable web app (PWA) and high-resolution artwork

- Status: accepted
- Date: 2026-12-22

## Context

Many people open the player on their phone every day. A browser tab is easy to lose
between other tabs and shows the address bar. Browsers install a site as an app only
with a web manifest with PNG icons and, on Chrome/Edge, a service worker in a secure
context. iOS reads its own tags and needs an Apple touch icon. The app had only an SVG
favicon and no manifest or service worker.

The lock screen of an iPhone showed a small, blurry icon during playback because the
Media Session metadata pointed at the 24-unit SVG favicon; iOS rasterized it poorly.

## Decision

- `/manifest.webmanifest` (`app/web/pwa.py`): `id`, `start_url` and `scope` follow the
  root path, `display: standalone`, name "Podcast Radio", the interface language,
  `theme_color` the accent `#c97a45`, `background_color` `#111214`, and PNG icons 192,
  512 and a maskable 512 px icon. The manifest lists no SVG icon (iOS cannot draw it).
- The PNG icons, `apple-touch-icon.png` (180 px), `favicon.ico` and the 1024 px
  `artwork-1024.png` are drawn by `scripts/app_icons.py` from simple geometry with
  Pillow (development tool, not a runtime dependency) into `app/static/icons/`.
- `base.html` links the manifest, PNG icons, Apple touch icon and the iOS web-app tags.
  `/apple-touch-icon.png`, `/apple-touch-icon-precomposed.png` and `/favicon.ico` answer
  without sign-in, like `/manifest.webmanifest`, `/sw.js` and `/offline`.
- `/sw.js` is a service worker at the root with the app version and root path filled
  in. It caches only the versioned static files and the offline page. Navigations always
  go to the server; when it cannot be reached, the offline page shows. Streams, status
  endpoints and pages are never cached: nothing private lands in the browser's storage
  and a page never shows an old state.
- `app.js` registers the worker only in a secure context (HTTPS with a trusted
  certificate, or localhost). Otherwise it removes old registrations and its caches.
  Static asset URLs carry `?v=<version>` so a new release replaces the cached files.
- The player's Media Session artwork uses `artwork-1024.png`, `icon-512.png` and
  `icon-192.png` with absolute URLs and explicit `sizes`. This gives the iPhone lock
  screen a sharp icon.

## Consequences

- Chrome and Edge offer installation over HTTPS with a trusted certificate or on
  localhost; over plain HTTP or with an untrusted certificate they make a plain
  shortcut. iOS adds the page to the home screen in every case.
- The installed app works only while the server is reachable; offline it explains why.
- Changing the icon means editing `scripts/app_icons.py` and rerunning it; the `.png`
  and `.ico` files are committed.

## Alternatives considered

- **Cache pages and streams for offline use** – shows old states and stores private
  pages and audio in the phone's storage.
- **Keep the SVG favicon as Media Session artwork** – iOS rasterizes it too small and
  blurry on the lock screen.
- **No service worker, only the manifest** – Chrome would not offer installation and
  the installed app would show the browser error page offline.
