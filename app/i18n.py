# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

"""German and English for the GUI.

The English text is the message id: ``t("Save")``. ``app/locales/de.json`` maps each id
to German. ``tests/test_i18n.py`` checks that every used id has a German text and that
the placeholders match.
"""

from __future__ import annotations

import json
from contextvars import ContextVar, Token
from functools import lru_cache
from pathlib import Path

LANGUAGES: dict[str, str] = {"en": "English", "de": "Deutsch"}
DEFAULT_LANGUAGE = "en"
COOKIE = "podcast-radio.lang"
LOCALE_DIR = Path(__file__).parent / "locales"

_current: ContextVar[str] = ContextVar("podcast_radio_language", default=DEFAULT_LANGUAGE)


@lru_cache
def catalog(language: str) -> dict[str, str]:
    if language == DEFAULT_LANGUAGE or language not in LANGUAGES:
        return {}
    path = LOCALE_DIR / f"{language}.json"
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def current() -> str:
    return _current.get()


def activate(language: str) -> Token[str]:
    return _current.set(language if language in LANGUAGES else DEFAULT_LANGUAGE)


def deactivate(token: Token[str]) -> None:
    _current.reset(token)


def t(message: str, /, **params: object) -> str:
    text = catalog(current()).get(message, message)
    return text.format(**params) if params else text


def N_(message: str, /) -> str:
    return message


def negotiate(preference: str | None, accept_language: str | None) -> str:
    if preference in LANGUAGES:
        return preference
    best, best_q = DEFAULT_LANGUAGE, 0.0
    for position, part in enumerate((accept_language or "").split(",")):
        tag, _, q_part = part.strip().partition(";")
        code = tag.strip().lower().split("-")[0]
        if code not in LANGUAGES:
            continue
        try:
            q = float(q_part.strip().removeprefix("q=")) if q_part else 1.0
        except ValueError:
            q = 0.0
        q -= position * 1e-6
        if q > best_q:
            best, best_q = code, q
    return best


JS_MESSAGES: tuple[str, ...] = (
    "The browser blocked the start. Select the station again.",
    "Now: {title}",
    "Connection lost. Connecting again…",
    "Testing URL…",
    "The URL test failed.",
    "Searching…",
    "No podcasts found.",
    "Search failed. Try again.",
    "Enter at least 2 characters to search.",
    "Selected.",
    "{n} episodes",
    "Uploading file {n} of {total}: {name} ({percent} %)",
    "The upload failed.",
    "The file is empty.",
    "Your session has ended. Sign in again.",
    "Passkeys work only with a domain name, not with an IP address.",
    "Passkeys work only over HTTPS with a valid certificate.",
    "This browser does not support passkeys.",
    "This device already has a passkey for Podcast Radio.",
    "Cancelled, or there is no matching passkey.",
    "The passkey could not be used. Try again.",
)


def js_messages() -> dict[str, str]:
    return {message: t(message) for message in JS_MESSAGES}
