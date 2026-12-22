# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

"""Daily GitHub release check (project standard, section 4)."""

from __future__ import annotations

import logging
import re
import threading
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

import httpx
from sqlalchemy.orm import Session

from . import __version__, appsettings, events
from .config import get_settings
from .db import SessionLocal

log = logging.getLogger(__name__)

REPOSITORY = "reschcloud/podcast-radio"
REPOSITORY_URL = f"https://github.com/{REPOSITORY}"
RELEASES_API = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
UPDATE_COMMAND = "./setup.sh update"
INTERVAL = timedelta(hours=24)
TIMEOUT_SECONDS = 5
SETTING_ENABLED = "update_check"
SETTING_LATEST = "update_latest"
SETTING_CHECKED = "update_checked_at"
_VERSION = re.compile(r"v?(\d+)\.(\d+)\.(\d+)")

CheckResult = Literal["disabled", "recent", "failed", "current", "available"]

_lock = threading.Lock()
_latest: str | None = None
_checked_at: datetime | None = None
_attempt_at: datetime | None = None
_ui_enabled = True


@dataclass(frozen=True)
class Release:
    version: str
    url: str


@dataclass(frozen=True)
class Notice:
    version: str
    url: str
    command: str


def parse_version(value: str) -> tuple[int, int, int] | None:
    match = _VERSION.fullmatch(value.strip())
    if not match:
        return None
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def is_release_build(version: str | None = None) -> bool:
    return parse_version(__version__ if version is None else version) is not None


def release_from_payload(payload: object) -> Release | None:
    if not isinstance(payload, dict):
        return None
    tag = payload.get("tag_name")
    if not isinstance(tag, str):
        return None
    parsed = parse_version(tag)
    if parsed is None:
        return None
    version = "{}.{}.{}".format(*parsed)
    return Release(version=version, url=f"{REPOSITORY_URL}/releases/tag/v{version}")


def load_preferences(db: Session) -> None:
    global _ui_enabled, _latest, _checked_at
    _ui_enabled = appsettings.get_bool(db, SETTING_ENABLED, True)
    latest = appsettings.get_setting(db, SETTING_LATEST) or None
    _latest = latest if latest and parse_version(latest) else None
    checked = appsettings.get_setting(db, SETTING_CHECKED) or ""
    _checked_at = None
    if checked:
        try:
            parsed = datetime.fromisoformat(checked)
            _checked_at = parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed
        except ValueError:
            _checked_at = None


def remember_state(release: Release | None, checked: datetime) -> None:
    global _latest, _checked_at
    previous = _latest
    _latest = release.version if release else None
    _checked_at = checked
    with SessionLocal() as db:
        appsettings.set_setting(db, SETTING_LATEST, _latest or "")
        appsettings.set_setting(db, SETTING_CHECKED, checked.isoformat())
        db.commit()
    if release is not None and release.version != previous and update_available() is not None:
        events.record("update_available", "info", version=release.version)


def update_available(current: str | None = None) -> Release | None:
    current = __version__ if current is None else current
    if not _latest:
        return None
    latest_parsed = parse_version(_latest)
    current_parsed = parse_version(current)
    if latest_parsed is None or current_parsed is None or latest_parsed <= current_parsed:
        return None
    return Release(version=_latest, url=f"{REPOSITORY_URL}/releases/tag/v{_latest}")


def notice() -> Notice | None:
    release = update_available()
    if release is None:
        return None
    return Notice(version=release.version, url=release.url, command=UPDATE_COMMAND)


def ui_enabled() -> bool:
    return _ui_enabled


def checked_at() -> datetime | None:
    return _checked_at


def env_enabled() -> bool:
    return get_settings().update_check


def set_ui_enabled(db: Session, enabled: bool) -> None:
    global _ui_enabled
    appsettings.set_bool(db, SETTING_ENABLED, enabled)
    db.commit()
    _ui_enabled = enabled


def check_for_update(*, force: bool = False) -> CheckResult:
    global _checked_at, _attempt_at
    if not env_enabled() or not is_release_build():
        return "disabled"
    now = datetime.now(UTC)
    with _lock:
        if not force:
            if not _ui_enabled:
                return "disabled"
            if _checked_at is not None and now - _checked_at < INTERVAL:
                return "recent"
            # Do not hammer GitHub when offline: a failed attempt waits an hour.
            if _attempt_at is not None and now - _attempt_at < timedelta(hours=1):
                return "recent"
        _attempt_at = now
        try:
            response = httpx.get(
                RELEASES_API,
                headers={
                    "Accept": "application/vnd.github+json",
                    "User-Agent": f"podcast-radio/{__version__}",
                },
                timeout=TIMEOUT_SECONDS,
                follow_redirects=False,
            )
            response.raise_for_status()
            release = release_from_payload(response.json())
        except (httpx.HTTPError, ValueError) as exc:
            log.info("update check failed: %s", type(exc).__name__)
            return "failed"
        remember_state(release, now)
        _checked_at = now
        return "available" if update_available() else "current"
