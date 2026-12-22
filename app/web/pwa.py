# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

"""The web interface as an installable web app (PWA, ADR 0028).

- ``/manifest.webmanifest``: name, language, colors and the PNG icons of ``static/icons``.
- ``/sw.js``: the service worker at the root. It keeps only the static files of this
  version and the offline page; pages, streams and the API always come from the server,
  so nothing private is stored and a page never shows an old state.
- ``/offline``: what the installed app shows when the server cannot be reached.
- ``/apple-touch-icon.png``, ``/apple-touch-icon-precomposed.png``, ``/favicon.ico``: the
  places where iOS and shortcuts look for an icon without reading the page.

All of them answer without sign-in: they hold nothing but the app name.
"""

from __future__ import annotations

import json

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, Response

from .. import __version__, i18n
from ..i18n import t
from .common import BASE_DIR, render, root_path

router = APIRouter()

ACCENT = "#c97a45"  # theme_color = the warm accent, ADR 0007
BACKGROUND = "#111214"  # dark theme background: splash screen before the first page
ICON_DIR = BASE_DIR / "static" / "icons"


def _icon_urls(root: str) -> list[dict[str, str]]:
    # versioned: a phone that kept an older icon loads it again
    def url(name: str) -> str:
        return f"{root}/static/icons/{name}?v={__version__}"

    return [
        {
            "src": url("icon-192.png"),
            "sizes": "192x192",
            "type": "image/png",
            "purpose": "any",
        },
        {
            "src": url("icon-512.png"),
            "sizes": "512x512",
            "type": "image/png",
            "purpose": "any",
        },
        {
            "src": url("icon-maskable-512.png"),
            "sizes": "512x512",
            "type": "image/png",
            "purpose": "maskable",
        },
    ]
    # no SVG here: iOS may pick it for the home screen and cannot draw it


@router.get("/manifest.webmanifest")
def manifest(request: Request) -> Response:
    root = root_path(request)
    language = i18n.current()
    data = {
        "id": f"{root}/",
        "name": "Podcast Radio",
        "short_name": "Podcast Radio",
        "description": t("Podcasts as live web radio"),
        "lang": language,
        "start_url": f"{root}/",
        "scope": f"{root}/",
        "display": "standalone",
        "background_color": BACKGROUND,
        "theme_color": ACCENT,
        "icons": _icon_urls(root),
    }
    return Response(
        json.dumps(data, ensure_ascii=False),
        media_type="application/manifest+json",
        headers={"Cache-Control": "no-cache"},
    )


@router.get("/sw.js")
def service_worker(request: Request) -> Response:
    script = (BASE_DIR / "static" / "sw.js").read_text(encoding="utf-8")
    body = script.replace("__VERSION__", __version__).replace("__ROOT__", root_path(request))
    return Response(
        body,
        media_type="text/javascript",
        headers={"Cache-Control": "no-cache"},
    )


@router.get("/offline")
def offline(request: Request) -> Response:
    return render(request, "offline.html", title=t("Offline"))


def _icon(filename: str, media_type: str = "image/png"):
    def answer(request: Request) -> FileResponse:
        return FileResponse(
            ICON_DIR / filename,
            media_type=media_type,
            headers={"Cache-Control": "public, max-age=86400"},
        )

    return answer


@router.get("/apple-touch-icon.png")
def apple_touch_icon(request: Request) -> FileResponse:
    return _icon("apple-touch-icon.png")(request)


@router.get("/apple-touch-icon-precomposed.png")
def apple_touch_icon_precomposed(request: Request) -> FileResponse:
    return _icon("apple-touch-icon.png")(request)


@router.get("/favicon.ico")
def favicon(request: Request) -> FileResponse:
    return _icon("favicon.ico", "image/x-icon")(request)
