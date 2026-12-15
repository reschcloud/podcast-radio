# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import feeds
from ..db import get_db
from ..i18n import t
from ..mix import sync_mix_station
from ..models import Episode, Station
from ..playback import iter_stream, ready_ids
from .common import render

router = APIRouter()


@router.get("/", response_class=HTMLResponse)
def player_page(request: Request, db: Session = Depends(get_db)):
    sync_mix_station(db)
    counts: dict[int, dict[str, int]] = {}
    rows = db.execute(
        select(Episode.station_id, Episode.status, func.count()).group_by(
            Episode.station_id, Episode.status
        )
    ).all()
    for station_id, status, count in rows:
        counts.setdefault(int(station_id), {})[str(status)] = int(count)
    stations = db.scalars(
        select(Station)
        .where(Station.enabled.is_(True), Station.is_mix.is_(False))
        .order_by(Station.title)
    ).all()
    items = []
    for station in stations:
        station_counts = counts.get(station.id, {})
        ready = station_counts.get("ready", 0)
        items.append(
            {
                "id": station.id,
                "slug": station.slug,
                "title": station.title,
                "description": station.description,
                "ready": ready,
                "pending": station_counts.get("pending", 0) + station_counts.get("downloading", 0),
                "failed": station_counts.get("failed", 0),
                "stream_url": f"/stream/{station.slug}.mp3",
                "is_mix": False,
            }
        )
    mix = db.scalar(select(Station).where(Station.is_mix.is_(True)))
    if mix is not None:
        mix_ready_ids = ready_ids(db, mix.id)
        mix_pending = sum(
            counts.get(station.id, {}).get("pending", 0)
            + counts.get(station.id, {}).get("downloading", 0)
            for station in stations
        )
        items.insert(
            0,
            {
                "id": mix.id,
                "slug": mix.slug,
                "title": t("Mix"),
                "description": t("All enabled stations, shuffled together."),
                "ready": len(mix_ready_ids),
                "pending": mix_pending,
                "failed": 0,
                "stream_url": f"/stream/{mix.slug}.mp3",
                "is_mix": True,
            },
        )
    return render(
        request,
        "player.html",
        title=t("Stations"),
        stations=items,
        disk_low=feeds.storage_low(),
    )


@router.get("/stream/{slug}.mp3")
def stream_station(slug: str, db: Session = Depends(get_db)):
    station = db.scalar(select(Station).where(Station.slug == slug, Station.enabled.is_(True)))
    if station is None:
        return PlainTextResponse("station not found", status_code=404)
    if not ready_ids(db, station.id):
        return PlainTextResponse("no episodes downloaded yet", status_code=404)
    station_id = station.id
    headers = {
        "Cache-Control": "no-store, no-cache, must-revalidate",
        "X-Accel-Buffering": "no",
        "Accept-Ranges": "none",
    }
    return StreamingResponse(iter_stream(station_id), media_type="audio/mpeg", headers=headers)
