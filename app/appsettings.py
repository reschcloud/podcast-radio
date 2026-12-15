# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

from __future__ import annotations

from sqlalchemy.orm import Session

from .models import Setting

DEFAULTS: dict[str, str] = {
    "update_check": "true",
    "update_latest": "",
    "update_checked_at": "",
    "episode_limit": "20",
    "example_stations_seeded": "false",
    "prune_on_low_storage": "true",
}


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
    for key, value in DEFAULTS.items():
        if db.get(Setting, key) is None:
            db.add(Setting(key=key, value=value))
    db.commit()
