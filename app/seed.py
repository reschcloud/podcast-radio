# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

"""Example stations for a fresh installation (disabled until the operator enables them)."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import appsettings
from .models import Station

EXAMPLE_STATIONS: tuple[tuple[str, str, str], ...] = (
    (
        "photography-matters",
        "Photography Matters",
        "https://photographymatterspodcast.com/tag/podcast/feed/",
    ),
    ("audiodump", "Audiodump", "https://audiodump.de/feed/mp3"),
)
SETTING_SEEDED = "example_stations_seeded"


def seed_example_stations(db: Session) -> int:
    """Add the disabled example stations once, only into an empty station table."""
    if appsettings.get_bool(db, SETTING_SEEDED, False):
        return 0
    existing = (
        db.scalar(select(func.count()).select_from(Station).where(Station.is_mix.is_(False))) or 0
    )
    added = 0
    if existing == 0:
        for slug, title, feed_url in EXAMPLE_STATIONS:
            db.add(
                Station(
                    slug=slug,
                    title=title,
                    feed_url=feed_url,
                    enabled=False,
                    is_mix=False,
                )
            )
            added += 1
    appsettings.set_bool(db, SETTING_SEEDED, True)
    db.commit()
    return added
