# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

from __future__ import annotations

import re
from dataclasses import dataclass

from sqlalchemy.orm import Session

from .models import Setting

DEFAULTS: dict[str, str] = {
    "update_check": "true",
    "update_latest": "",
    "update_checked_at": "",
    "episode_limit": "20",
    "example_stations_seeded": "false",
    "prebuffer_seconds": "30",
    "refresh_minutes": "60",
    "download_limit_kbps": "0",
    "min_free_mb": "500",
    "bitrate": "96k",
    "channels": "1",
    "telegram_bot_token": "",
    "telegram_chat_id": "",
    "allow_private_networks": "false",
    "show_now_playing": "false",
    "stream_missing": "false",
    "stream_cache_mb": "500",
}


_BITRATE = re.compile(r"^(\d{2,3})k?$")


@dataclass(frozen=True)
class AudioFormat:
    bitrate_kbps: int
    channels: int

    @property
    def bitrate(self) -> str:
        return f"{self.bitrate_kbps}k"

    @property
    def bytes_per_second(self) -> float:
        return self.bitrate_kbps * 1000 / 8


def parse_bitrate_kbps(value: str | None) -> int | None:
    if value is None:
        return None
    match = _BITRATE.fullmatch(value.strip().lower())
    if not match:
        return None
    kbps = int(match.group(1))
    return kbps if 32 <= kbps <= 320 else None


def audio_format(db: Session | None = None) -> AudioFormat:
    """Effective audio format for new transcodes (database value, env as fallback)."""
    from .config import get_settings

    if db is None:
        from .db import SessionLocal

        with SessionLocal() as own:
            return audio_format(own)
    settings = get_settings()
    raw_bitrate = get_setting(db, "bitrate", settings.bitrate) or settings.bitrate
    kbps = parse_bitrate_kbps(raw_bitrate) or parse_bitrate_kbps(settings.bitrate) or 96
    raw_channels = get_setting(db, "channels", str(settings.channels)) or str(settings.channels)
    try:
        channels = int(raw_channels)
    except (TypeError, ValueError):
        channels = settings.channels
    if channels not in (1, 2):
        channels = settings.channels if settings.channels in (1, 2) else 1
    return AudioFormat(bitrate_kbps=kbps, channels=channels)


def set_audio_format(db: Session, bitrate_kbps: int, channels: int) -> None:
    set_setting(db, "bitrate", f"{bitrate_kbps}k")
    set_setting(db, "channels", str(channels))


def get_setting(db: Session, key: str, default: str | None = None) -> str | None:
    row = db.get(Setting, key)
    if row is not None:
        return row.value
    if default is not None:
        return default
    return DEFAULTS.get(key)


def set_setting(db: Session, key: str, value: str) -> None:
    row = db.get(Setting, key)
    if row is None:
        db.add(Setting(key=key, value=value))
    else:
        row.value = value


def get_bool(db: Session, key: str, default: bool = False) -> bool:
    value = get_setting(db, key)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def set_bool(db: Session, key: str, value: bool) -> None:
    set_setting(db, key, "true" if value else "false")


def get_int(db: Session, key: str, default: int) -> int:
    value = get_setting(db, key)
    try:
        return int(value) if value is not None else default
    except (TypeError, ValueError):
        return default


def seed_defaults(db: Session) -> None:
    from .config import get_settings

    settings = get_settings()
    defaults = dict(DEFAULTS)
    # Runtime settings moved from .env to the GUI: old .env values seed the initial
    # database values so existing installations keep their behavior.
    defaults["prebuffer_seconds"] = str(settings.prebuffer_seconds)
    defaults["refresh_minutes"] = str(settings.refresh_minutes)
    defaults["min_free_mb"] = str(settings.min_free_mb)
    defaults["bitrate"] = settings.bitrate
    defaults["channels"] = str(settings.channels)
    for key, value in defaults.items():
        if db.get(Setting, key) is None:
            db.add(Setting(key=key, value=value))
    db.commit()
