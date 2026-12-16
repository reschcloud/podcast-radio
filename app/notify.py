# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

"""Telegram notifications for disruptions (feed/download failures, storage full).

The bot token and chat ID are settings in the database (Settings -> Telegram in the GUI);
empty values switch notifications off. The GUI never shows the stored token. Repeated
disruptions with the same key are throttled (default 60 minutes) via a small JSON state
in settings. See ADR 0015.
"""

from __future__ import annotations

import html
import json
import logging
import threading
from datetime import UTC, datetime, timedelta

import httpx

from . import __version__, appsettings
from .config import get_settings
from .db import SessionLocal

log = logging.getLogger(__name__)

SETTING_STATE = "notification_state"
DEFAULT_COOLDOWN_MINUTES = 60
_lock = threading.Lock()


def credentials() -> tuple[str, str]:
    with SessionLocal() as db:
        token = (appsettings.get_setting(db, "telegram_bot_token", "") or "").strip()
        chat_id = (appsettings.get_setting(db, "telegram_chat_id", "") or "").strip()
    return token, chat_id


def is_configured() -> bool:
    token, chat_id = credentials()
    return bool(token and chat_id)


DEFAULT_EMOJI = "⚠️"


def _emoji_for_key(key: str) -> str:
    if key.startswith("feed:"):
        return "📡"
    if key.startswith("download:"):
        return "⬇️"
    if key == "worker":
        return "⚙️"
    if key == "storage_pruned":
        return "🧹"
    if key.startswith("storage"):
        return "💾"
    return DEFAULT_EMOJI


def format_message(message: str, emoji: str = DEFAULT_EMOJI, now: datetime | None = None) -> str:
    """Format one Telegram notification: title, blank line, emoji/text, blank line, time."""
    moment = now or datetime.now(UTC)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    timestamp = moment.astimezone(get_settings().zone).strftime("%Y-%m-%d %H:%M")
    one_line = " ".join(str(message).splitlines())
    body = html.escape(one_line, quote=False)
    return f"<b>Podcast-Radio</b>\n\n{emoji} {body}\n\n{timestamp}"


def send_telegram(
    message: str,
    *,
    emoji: str = DEFAULT_EMOJI,
    token: str | None = None,
    chat_id: str | None = None,
    client: httpx.Client | None = None,
    timeout: float = 10.0,
) -> bool:
    if token is None or chat_id is None:
        stored_token, stored_chat = credentials()
        token = stored_token if token is None else token
        chat_id = stored_chat if chat_id is None else chat_id
    token = token.strip()
    chat_id = chat_id.strip()
    if not token or not chat_id:
        return False
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": format_message(message, emoji)[:4000],
        "parse_mode": "HTML",
        "disable_web_page_preview": "true",
    }
    owns_client = client is None
    if client is None:
        client = httpx.Client(timeout=timeout, follow_redirects=False)
    try:
        response = client.post(
            url,
            data=payload,
            headers={"User-Agent": f"podcast-radio/{__version__}"},
            timeout=timeout,
        )
        response.raise_for_status()
        data = response.json()
        if isinstance(data, dict) and data.get("ok") is True:
            return True
        log.warning("telegram notification failed: response was not ok")
        return False
    except (httpx.HTTPError, ValueError) as exc:
        log.warning("telegram notification failed: %s", type(exc).__name__)
        return False
    finally:
        if owns_client:
            client.close()


def _load_state(db) -> dict[str, str]:
    raw = appsettings.get_setting(db, SETTING_STATE) or "{}"
    try:
        parsed = json.loads(raw)
    except (ValueError, TypeError):
        return {}
    if not isinstance(parsed, dict):
        return {}
    return {str(key): str(value) for key, value in parsed.items()}


def _recently_sent(state: dict[str, str], key: str, now: datetime, cooldown: timedelta) -> bool:
    raw = state.get(key)
    if not raw:
        return False
    try:
        sent = datetime.fromisoformat(raw)
    except ValueError:
        return False
    if sent.tzinfo is None:
        sent = sent.replace(tzinfo=UTC)
    return now - sent < cooldown


def notify_disruption(
    key: str,
    message: str,
    *,
    client: httpx.Client | None = None,
    cooldown_minutes: int = DEFAULT_COOLDOWN_MINUTES,
) -> bool:
    """Send a Telegram message unless the same key was sent within the cooldown."""
    token, chat_id = credentials()
    if not token or not chat_id:
        return False
    now = datetime.now(UTC)
    with _lock:
        with SessionLocal() as db:
            state = _load_state(db)
            if _recently_sent(state, key, now, timedelta(minutes=cooldown_minutes)):
                return False
        if not send_telegram(
            message,
            emoji=_emoji_for_key(key),
            token=token,
            chat_id=chat_id,
            client=client,
        ):
            return False
        with SessionLocal() as db:
            state = _load_state(db)
            state[key] = now.isoformat()
            appsettings.set_setting(db, SETTING_STATE, json.dumps(state))
            db.commit()
        return True
