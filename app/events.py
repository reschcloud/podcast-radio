# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

"""Important events for the system log in Settings (ADR 0026).

Events are kept for 30 days and never contain passwords or tokens. A failed write must
never break the action that caused it.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, select

from .db import SessionLocal
from .models import Event

log = logging.getLogger(__name__)

EVENT_DAYS = 30
EVENT_LIMIT = 500
MAX_EVENTS = 5000  # rows kept at most, whatever their age


def record(kind: str, level: str = "info", **data: object) -> None:
    """Store one event. Never raises, so that logging cannot stop the caller."""
    try:
        with SessionLocal() as db:
            _prune(db)
            db.add(
                Event(
                    kind=kind[:64],
                    level=level[:16],
                    data=json.dumps(data, ensure_ascii=False, separators=(",", ":")),
                )
            )
            db.commit()
    except Exception as exc:  # noqa: BLE001
        log.warning("could not write event %s: %s", kind, exc)


def _prune(db) -> None:
    cutoff = datetime.now(UTC) - timedelta(days=EVENT_DAYS)
    db.execute(delete(Event).where(Event.at < cutoff))
    max_id = db.scalar(select(func.max(Event.id)))
    if max_id is not None and max_id > MAX_EVENTS:
        db.execute(delete(Event).where(Event.id <= max_id - MAX_EVENTS))


def recent(limit: int = EVENT_LIMIT) -> list[dict]:
    """The latest events of the last 30 days, newest first."""
    cutoff = datetime.now(UTC) - timedelta(days=EVENT_DAYS)
    try:
        with SessionLocal() as db:
            rows = db.scalars(
                select(Event).where(Event.at >= cutoff).order_by(Event.id.desc()).limit(limit)
            ).all()
            out = []
            for row in rows:
                try:
                    data = json.loads(row.data or "{}")
                except (TypeError, ValueError):
                    data = {}
                out.append(
                    {
                        "id": row.id,
                        "at": row.at,
                        "kind": row.kind,
                        "level": row.level,
                        "data": data if isinstance(data, dict) else {},
                    }
                )
            return out
    except Exception as exc:  # noqa: BLE001
        log.warning("could not read events: %s", exc)
        return []
