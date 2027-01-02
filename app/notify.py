# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

"""Telegram notifications for disruptions (feed/download failures, storage full).

The bot token and chat ID are settings in the database (Settings -> Telegram in the GUI);
empty values switch notifications off. The GUI never shows the stored token. There are two
kinds (ADR 0035): a condition (storage low, feed not reachable) is reported once until it is
over; single events with the same key are throttled (default 60 minutes) and counted. The
state is a small JSON object in settings, so it survives a restart.
"""

from __future__ import annotations

import html
import json
import logging
import threading
import time
from datetime import UTC, datetime, timedelta

import httpx

from . import __version__, appsettings
from .config import get_settings
from .db import SessionLocal

log = logging.getLogger(__name__)

SETTING_STATE = "notification_state"
DEFAULT_COOLDOWN_MINUTES = 60
# After a failed delivery nothing is sent for this long; each try can block the worker.
SEND_RETRY_SECONDS = 15 * 60.0
OPEN = "open:"  # state value of a reported condition: "open:<time sent>"
SKIPPED = "#"  # suffix of the key that counts messages held back by the cooldown
_lock = threading.Lock()
_send_after = 0.0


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
    if key.startswith(("storage", "nofit:")):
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


def _save_state(db, state: dict[str, str]) -> None:
    appsettings.set_setting(db, SETTING_STATE, json.dumps(state))
    db.commit()


def _deliver(key: str, message: str, token: str, chat_id: str, client: httpx.Client | None) -> bool:
    global _send_after
    if time.monotonic() < _send_after:
        return False
    sent = send_telegram(
        message, emoji=_emoji_for_key(key), token=token, chat_id=chat_id, client=client
    )
    _send_after = 0.0 if sent else time.monotonic() + SEND_RETRY_SECONDS
    return sent


def notify_disruption(
    key: str,
    message: str,
    *,
    client: httpx.Client | None = None,
    cooldown_minutes: int = DEFAULT_COOLDOWN_MINUTES,
) -> bool:
    """Report a single event, unless the same key was sent within the cooldown.

    Messages that the cooldown holds back are counted; the next one gives their number.
    """
    token, chat_id = credentials()
    if not token or not chat_id:
        return False
    now = datetime.now(UTC)
    with _lock:
        with SessionLocal() as db:
            state = _load_state(db)
            skipped = state.get(key + SKIPPED, "0")
            count = int(skipped) if skipped.isdigit() else 0
            if _recently_sent(state, key, now, timedelta(minutes=cooldown_minutes)):
                state[key + SKIPPED] = str(count + 1)
                _save_state(db, state)
                return False
        if count:
            message = f"{message} ({count} more since the last message.)"
        if not _deliver(key, message, token, chat_id, client):
            return False
        with SessionLocal() as db:
            state = _load_state(db)
            state[key] = now.isoformat()
            state.pop(key + SKIPPED, None)
            _save_state(db, state)
        return True


def condition_started(key: str, message: str, *, client: httpx.Client | None = None) -> bool:
    """Report a lasting problem once; silent until ``condition_ended`` was called.

    A problem that comes back within the cooldown is reported after it, if it still lasts.
    """
    token, chat_id = credentials()
    if not token or not chat_id:
        return False
    now = datetime.now(UTC)
    with _lock:
        with SessionLocal() as db:
            state = _load_state(db)
        if state.get(key, "").startswith(OPEN) or _recently_sent(
            state, key, now, timedelta(minutes=DEFAULT_COOLDOWN_MINUTES)
        ):
            return False
        if not _deliver(key, message, token, chat_id, client):
            return False
        with SessionLocal() as db:
            state = _load_state(db)
            state[key] = OPEN + now.isoformat()
            _save_state(db, state)
        return True


def condition_ended(key: str) -> None:
    """The problem is over: the next one is reported again."""
    with _lock, SessionLocal() as db:
        state = _load_state(db)
        value = state.get(key, "")
        if value.startswith(OPEN):
            state[key] = value.removeprefix(OPEN)
            _save_state(db, state)


def forget_station(station_id: int) -> None:
    """Remove the state of a deleted station; SQLite can use its ID again."""
    names = {f"{kind}:{station_id}" for kind in ("feed", "download", "nofit")}
    with _lock, SessionLocal() as db:
        state = _load_state(db)
        kept = {key: v for key, v in state.items() if key.removesuffix(SKIPPED) not in names}
        if kept != state:
            _save_state(db, kept)
