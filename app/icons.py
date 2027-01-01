# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

"""Material Design Icons used in the GUI (inline SVG, Apache-2.0)."""

from __future__ import annotations

from markupsafe import Markup, escape

SYMBOLS = {
    "radio": "radio",
    "plus": "plus",
    "refresh": "refresh",
    "edit": "wrench",
    "delete": "delete",
    "auto-delete": "delete-clock",
    "settings": "cog",
    "close": "close",
    "check": "check-circle",
    "alert": "alert-circle-outline",
    "theme-auto": "theme-light-dark",
    "theme-light": "white-balance-sunny",
    "theme-dark": "weather-night",
    "login": "login",
    "logout": "logout",
    "passkey": "fingerprint",
    "arrow-left": "arrow-left",
    "rss": "rss",
    "play": "play",
    "pause": "pause",
    "download-active": "arrow-down",
    "stream-active": "headphones",
    "load-high": "speedometer",
}


def mdi(name: str, size: int = 18, label: str | None = None, cls: str = "mdi") -> Markup:
    from .icons_mdi import PATHS

    path = PATHS[SYMBOLS[name]]
    if label:
        safe_label = escape(label)
        aria = f' role="img" aria-label="{safe_label}"><title>{safe_label}</title>'
    else:
        aria = ' aria-hidden="true">'
    return Markup(
        f'<svg class="{cls}" width="{int(size)}" height="{int(size)}" viewBox="0 0 24 24" '
        f'fill="currentColor"{aria}<path d="{path}"/></svg>'
    )
