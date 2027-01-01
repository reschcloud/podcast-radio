# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

from __future__ import annotations

from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import activity, appsettings, feeds
from ..config import get_settings
from ..db import SessionLocal, get_db
from ..i18n import t
from ..mix import sync_mix_station
from ..models import Episode, Station
from ..playback import current_episode_title, iter_stream, ready_ids
from .common import render

router = APIRouter()


def active_streams() -> int:
    return activity.active_streams()


async def _counted(
    stream: AsyncIterator[bytes], station: str, station_id: int
) -> AsyncIterator[bytes]:
    """Count a stream from its first byte until it ends or the listener disconnects."""
    activity.stream_started(station)
    activity.listener_joined(station_id)
    try:
        async for chunk in stream:
            yield chunk
    finally:
        activity.stream_ended(station)
        activity.listener_left(station_id)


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
    switched_off = db.scalar(
        select(func.count())
        .select_from(Station)
        .where(Station.enabled.is_(False), Station.is_mix.is_(False))
    )
    items = []
    for station in stations:
        station_counts = counts.get(station.id, {})
        ready = station_counts.get("ready", 0)
        items.append(
            {
                "id": station.id,
                "slug": station.slug,
                "title": station.title,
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
        switched_off=int(switched_off or 0),
        disk_low=feeds.storage_low(),
        show_now_playing=appsettings.get_bool(db, "show_now_playing", False),
    )


def _playable_station(slug: str) -> tuple[int, str] | None:
    """Short database lookup; the session is closed before the stream starts."""
    with SessionLocal() as db:
        station = db.scalar(select(Station).where(Station.slug == slug, Station.enabled.is_(True)))
        if station is None or not ready_ids(db, station.id):
            return None
        title = t("Mix") if station.is_mix else station.title
        return station.id, title


@router.get("/stream/{slug}.mp3")
def stream_station(slug: str):
    found = _playable_station(slug)
    if found is None:
        return PlainTextResponse("station not found or no episodes downloaded yet", 404)
    if active_streams() >= get_settings().max_streams:
        return PlainTextResponse(
            "too many listeners", status_code=503, headers={"Retry-After": "30"}
        )
    headers = {
        "Cache-Control": "no-store, no-cache, must-revalidate",
        "X-Accel-Buffering": "no",
        "Accept-Ranges": "none",
    }
    return StreamingResponse(
        _counted(iter_stream(found[0]), found[1], found[0]),
        media_type="audio/mpeg",
        headers=headers,
    )


@router.get("/stream/{slug}/now")
def now_playing(slug: str):
    """Station and episode title that are live now (player and lock screen)."""
    found = _playable_station(slug)
    if found is None:
        return JSONResponse({"station": None, "episode": None}, status_code=404)
    station_id, title = found
    return JSONResponse(
        {"station": title, "episode": current_episode_title(station_id)},
        headers={"Cache-Control": "no-store"},
    )
