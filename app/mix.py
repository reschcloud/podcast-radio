# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

"""Virtual Mix station: exists while more than one normal station is enabled."""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import Station

MIX_SLUG = "mix"


def sync_mix_station(db: Session) -> Station | None:
    """Create or remove the Mix station according to the number of enabled stations."""
    mix = db.scalar(select(Station).where(Station.is_mix.is_(True)))
    enabled = (
        db.scalar(
            select(func.count())
            .select_from(Station)
            .where(Station.is_mix.is_(False), Station.enabled.is_(True))
        )
        or 0
    )
    if enabled > 1:
        if mix is not None:
            if not mix.enabled:
                mix.enabled = True
                db.commit()
            return mix
        conflict = db.scalar(
            select(Station).where(Station.slug == MIX_SLUG, Station.is_mix.is_(False))
        )
        if conflict is not None:
            return None
        mix = Station(
            slug=MIX_SLUG,
            title="Mix",
            feed_url="",
            description="",
            enabled=True,
            is_mix=True,
        )
        db.add(mix)
        db.commit()
        db.refresh(mix)
        return mix
    if mix is not None:
        db.delete(mix)
        db.commit()
    return None
