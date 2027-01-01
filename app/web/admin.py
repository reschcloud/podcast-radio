# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

from __future__ import annotations

from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from urllib.parse import urlsplit

from fastapi import APIRouter, Body, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import (
    activity,
    appsettings,
    charts,
    events,
    feeds,
    notify,
    passkeys,
    podcastsearch,
    stats,
    updatecheck,
    uploads,
)
from ..config import get_settings
from ..db import get_db
from ..i18n import t
from ..mix import sync_mix_station
from ..models import Episode, Passkey, Station, utcnow
from ..passkeys import PasskeyError
from ..playback import as_utc
from ..util import human_bytes, slugify, valid_slug
from ..worker import worker
from .auth import check_passkey_request, confirm_password, credential_of
from .common import (
    download_progress_info,
    event_icon,
    event_text,
    flash,
    form_bool,
    format_datetime,
    redirect_to,
    render,
    status_indicators,
    verify_csrf,
)

router = APIRouter(prefix="/admin")


def _not_found(request: Request):
    return render(
        request,
        "error.html",
        title=t("Not found"),
        message=t("The page or the item does not exist."),
        status_code=404,
    )


def _download_progress(station: Station) -> dict | None:
    """Structured progress of the running download when it belongs to this station."""
    download = activity.current_download()
    if download is None:
        return None
    if not any(episode.id == download["episode_id"] for episode in station.episodes):
        return None
    return download_progress_info(download)


def _station_dict(station: Station) -> dict:
    episodes = station.episodes
    counts: dict[str, int] = {}
    for episode in episodes:
        counts[episode.status] = counts.get(episode.status, 0) + 1
    ready = [episode for episode in episodes if episode.status == "ready"]
    dates = [as_utc(episode.published_at) for episode in episodes if episode.published_at]
    progress = _download_progress(station)
    return {
        "id": station.id,
        "slug": station.slug,
        "title": station.title,
        "feed_url": station.feed_url,
        "description": station.description,
        "enabled": station.enabled,
        "last_refresh_at": station.last_refresh_at,
        "last_error": station.last_error,
        "counts": counts,
        "total": len(episodes) - counts.get("deleted", 0),
        "deleted": station.auto_deleted,
        "auto_delete": station.prune_on_low_storage and not station.own_files,
        "ready": counts.get("ready", 0),
        "pending": counts.get("pending", 0) + counts.get("downloading", 0),
        "failed": counts.get("failed", 0),
        "progress": progress,
        "own_files": station.own_files,
        "feed_host": (urlsplit(station.feed_url).hostname or "").removeprefix("www."),
        "duration": sum(episode.duration_seconds or 0 for episode in ready),
        "size": sum(episode.size_bytes or 0 for episode in ready),
        "latest": max(dates, default=None),
        "setup": _station_setup(station, counts, progress),
    }


# After this time a station is no longer new: the setup steps show only without episodes.
SETUP_SHOWN_FOR = timedelta(hours=1)


def _station_setup(station: Station, counts: dict[str, int], progress: dict | None) -> dict | None:
    """Live steps from a new station to the first episodes (feed, list, download, play)."""
    if station.own_files or not station.enabled:
        return None
    ready = counts.get("ready", 0)
    pending = counts.get("pending", 0) + counts.get("downloading", 0)
    total = sum(counts.values()) - counts.get("deleted", 0)
    created = as_utc(station.created_at)
    is_new = created is not None and utcnow() - created < SETUP_SHOWN_FOR
    if ready and not (is_new and pending):
        return None

    feed = episodes = download = ("waiting", "")
    reading, found = activity.feed_read(station.id)
    busy = activity.current_download() is not None
    if total:
        feed = ("done", "")
        episodes = ("done", t("{n} episodes", n=total))
    elif reading and found is None:
        feed = ("active", t("Connecting to {host}…", host=urlsplit(station.feed_url).hostname))
    elif reading:
        feed = ("done", "")
        episodes = ("active", t("{n} episodes found so far", n=found))
    elif station.last_error:
        feed = ("error", station.last_error)
    elif station.last_refresh_at is not None:
        feed = ("done", "")
        episodes = ("error", t("No audio episodes found in this feed."))
    elif busy:
        feed = ("active", t("Waiting until the running download is complete."))
    else:
        feed = ("active", t("Starts in a few seconds."))

    if total:
        retry_at = min(
            (
                as_utc(episode.next_attempt_at)
                for episode in station.episodes
                if episode.status == "pending" and episode.next_attempt_at
            ),
            default=None,
        )
        waiting_for_retry = sum(
            1
            for episode in station.episodes
            if episode.status == "pending" and episode.next_attempt_at
        )
        if progress is not None:
            download = ("active", progress["description"])
        elif not pending:
            download = ("error", t("{failed} failed", failed=counts.get("failed", 0)))
        elif feeds.downloads_blocked():
            download = ("error", t("Low storage. New downloads are paused."))
        elif busy:
            download = ("active", t("Waiting until the running download is complete."))
        elif retry_at is not None and waiting_for_retry == pending:
            download = ("active", t("Next try: {when}", when=format_datetime(retry_at)))
        else:
            download = ("active", t("Starts in a few seconds."))
    play = ("waiting", "")
    if ready:
        play = ("done", t("{ready} ready", ready=ready))

    state_labels = {
        "done": t("Done"),
        "active": t("In progress"),
        "waiting": t("Not started"),
        "error": t("Problem"),
    }
    steps = [
        {
            "key": key,
            "label": label,
            "state": state,
            "state_label": state_labels[state],
            "detail": detail,
        }
        for key, label, (state, detail) in (
            ("feed", t("Check the feed"), feed),
            ("list", t("Load the episode list"), episodes),
            ("download", t("Download the episodes"), download),
            ("play", t("Station can be played"), play),
        )
    ]
    # One line for the station list; the progress bar and the feed error show there already.
    summary = ""
    if progress is None:
        active = next((step for step in steps if step["state"] == "active"), None)
        if active is not None:
            summary = f"{active['label']}: {active['detail']}"
    return {"steps": steps, "summary": summary}


def _validate_station_form(
    db: Session,
    *,
    title: str,
    feed_url: str,
    slug: str,
    exclude_id: int | None = None,
    own_files: bool = False,
) -> tuple[dict[str, str], str, str, str]:
    errors: dict[str, str] = {}
    title = title.strip()
    feed_url = feed_url.strip()
    slug = slug.strip().lower()
    if not title:
        errors["title"] = t("Enter a title.")
    elif len(title) > 200:
        errors["title"] = t("Use at most 200 characters.")
    if own_files:
        feed_url = ""
    elif not feed_url:
        errors["feed_url"] = t("Enter a feed URL.")
    else:
        parts = urlsplit(feed_url)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            errors["feed_url"] = t("The feed URL must start with http:// or https://.")
        elif len(feed_url) > 2000:
            errors["feed_url"] = t("Use at most 2000 characters.")
    if not slug:
        slug = slugify(title) if title else ""
    if slug and not valid_slug(slug):
        errors["slug"] = t("Use only lowercase letters, digits and hyphens.")
    if slug == "mix":
        errors["slug"] = t("This short name is reserved for the Mix station.")
    elif slug:
        query = select(Station).where(Station.slug == slug)
        if exclude_id is not None:
            query = query.where(Station.id != exclude_id)
        if db.scalar(query) is not None:
            errors["slug"] = t("Another station uses this short name.")
    if not slug and "slug" not in errors:
        errors["slug"] = t("Enter a short name.")
    return errors, title, feed_url, slug


def _station_detail_render(
    request: Request,
    db: Session,
    station: Station,
    *,
    form: dict | None = None,
    errors: dict[str, str] | None = None,
    status_code: int = 200,
):
    episodes = db.scalars(
        select(Episode)
        .where(Episode.station_id == station.id)
        .order_by(Episode.published_at.desc().nulls_last(), Episode.id.desc())
    ).all()
    if form is None:
        form = {
            "title": station.title,
            "feed_url": station.feed_url,
            "slug": station.slug,
            "enabled": station.enabled,
            "prune_on_low_storage": station.prune_on_low_storage,
        }
    return render(
        request,
        "station_detail.html",
        title=station.title,
        station=_station_dict(station),
        episodes=episodes,
        form=form,
        errors=errors or {},
        streamable=set(feeds.stream_candidates(db, station.id))
        if station.enabled and appsettings.get_bool(db, "stream_missing", False)
        else set(),
        download_progress=_download_progress(station),
        status_code=status_code,
    )


@router.get("", response_class=HTMLResponse)
def station_list(request: Request, db: Session = Depends(get_db)):
    stations = db.scalars(
        select(Station).where(Station.is_mix.is_(False)).order_by(Station.title)
    ).all()
    return render(
        request,
        "admin_stations.html",
        title=t("Stations"),
        stations=[_station_dict(station) for station in stations],
        disk_low=feeds.downloads_blocked(),
    )


@router.get("/stations/new", response_class=HTMLResponse)
def station_new(request: Request, db: Session = Depends(get_db)):
    return render(
        request,
        "station_form.html",
        title=t("Add station"),
        form={
            "title": "",
            "feed_url": "",
            "slug": "",
            "enabled": True,
            "prune_on_low_storage": True,
        },
        errors={},
        own_files=request.query_params.get("source") == "files",
    )


@router.post("/stations/new")
def station_create(
    request: Request,
    title: str = Form(""),
    feed_url: str = Form(""),
    slug: str = Form(""),
    enabled: str = Form(""),
    prune_on_low_storage: str = Form(""),
    source: str = Form("feed"),
    csrf_token: str = Form("", alias="_csrf"),
    db: Session = Depends(get_db),
):
    verify_csrf(request, {"_csrf": csrf_token})
    own_files = source == "files"
    is_enabled = form_bool({"enabled": enabled}, "enabled")
    prune_value = (
        form_bool({"prune_on_low_storage": prune_on_low_storage}, "prune_on_low_storage")
        if not own_files
        else True
    )
    errors, title, feed_url, slug = _validate_station_form(
        db, title=title, feed_url=feed_url, slug=slug, own_files=own_files
    )
    if errors:
        form = {
            "title": title,
            "feed_url": feed_url,
            "slug": slug,
            "enabled": is_enabled,
            "prune_on_low_storage": prune_value,
        }
        return render(
            request,
            "station_form.html",
            title=t("Add station"),
            form=form,
            errors=errors,
            own_files=own_files,
            status_code=400,
        )
    station = Station(
        title=title,
        feed_url=feed_url,
        slug=slug,
        enabled=is_enabled,
        prune_on_low_storage=prune_value,
    )
    db.add(station)
    db.commit()
    sync_mix_station(db)
    worker.wake()
    events.record("station_added", "info", title=title)
    if own_files:
        flash(request, t("Station added. Upload the audio files now."))
    else:
        flash(request, t("Station added. The app reads the feed in the background."))
    return redirect_to(request, f"/admin/stations/{station.id}")


@router.get("/stations/{station_id}/edit", response_class=HTMLResponse)
def station_edit_page(station_id: int, request: Request, db: Session = Depends(get_db)):
    station = db.get(Station, station_id)
    if station is None or station.is_mix:
        return render(
            request,
            "error.html",
            title=t("Not found"),
            message=t("The page or the item does not exist."),
            status_code=404,
        )
    return redirect_to(request, f"/admin/stations/{station.id}")


@router.post("/stations/search")
def station_search(
    request: Request,
    query: str = Form(""),
    csrf_token: str = Form("", alias="_csrf"),
):
    verify_csrf(request, {"_csrf": csrf_token})
    if not get_settings().podcast_search:
        return JSONResponse(
            {"ok": False, "message": t("Podcast search is off.")},
            status_code=403,
        )
    term = query.strip()
    if len(term) < 2:
        return JSONResponse(
            {"ok": False, "message": t("Enter at least 2 characters to search.")},
            status_code=400,
        )
    try:
        results = podcastsearch.search_podcasts(term)
    except Exception as exc:
        return JSONResponse(
            {
                "ok": False,
                "message": t("Podcast search failed: {error}", error=str(exc)[:200]),
            }
        )
    return JSONResponse(
        {
            "ok": True,
            "results": [
                {
                    "title": result.title,
                    "author": result.author,
                    "feed_url": result.feed_url,
                    "episode_count": result.episode_count,
                    "genre": result.genre,
                }
                for result in results
            ],
        }
    )


@router.post("/stations/test-url")
def station_test_url(
    request: Request,
    feed_url: str = Form(""),
    csrf_token: str = Form("", alias="_csrf"),
):
    verify_csrf(request, {"_csrf": csrf_token})
    url = feed_url.strip()
    if not url:
        return JSONResponse({"ok": False, "message": t("Enter a feed URL.")}, status_code=400)
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return JSONResponse(
            {
                "ok": False,
                "message": t("The feed URL must start with http:// or https://."),
            },
            status_code=400,
        )
    if len(url) > 2000:
        return JSONResponse(
            {"ok": False, "message": t("Use at most 2000 characters.")}, status_code=400
        )
    try:
        preview = feeds.preview_feed(url)
    except feeds.BlockedAddressError:
        return JSONResponse(
            {
                "ok": False,
                "message": t(
                    'This address is in the local network. To use it, switch on "Allow feeds and audio from the local network" in Settings.'  # noqa: E501
                ),
            }
        )
    except Exception as exc:
        return JSONResponse(
            {
                "ok": False,
                "message": t("Could not load feed: {error}", error=str(exc)[:300]),
            }
        )
    if preview.entry_count == 0:
        return JSONResponse({"ok": False, "message": t("No audio episodes found in this feed.")})
    title = preview.title or t("Untitled feed")
    return JSONResponse(
        {
            "ok": True,
            "title": preview.title,
            "message": t(
                "Feed is valid: {title} ({n} episodes with audio).",
                title=title,
                n=preview.entry_count,
            ),
        }
    )


@router.post("/stations/{station_id}/edit")
def station_edit(
    station_id: int,
    request: Request,
    title: str = Form(""),
    feed_url: str = Form(""),
    slug: str = Form(""),
    enabled: str = Form(""),
    prune_on_low_storage: str = Form(""),
    csrf_token: str = Form("", alias="_csrf"),
    db: Session = Depends(get_db),
):
    verify_csrf(request, {"_csrf": csrf_token})
    station = db.get(Station, station_id)
    if station is None or station.is_mix:
        return render(
            request,
            "error.html",
            title=t("Not found"),
            message=t("The page or the item does not exist."),
            status_code=404,
        )
    if not station.own_files:
        prune_value = form_bool(
            {"prune_on_low_storage": prune_on_low_storage}, "prune_on_low_storage"
        )
    else:
        prune_value = station.prune_on_low_storage
    is_enabled = form_bool({"enabled": enabled}, "enabled")
    errors, title, feed_url, slug = _validate_station_form(
        db,
        title=title,
        feed_url=feed_url,
        slug=slug,
        exclude_id=station_id,
        own_files=station.own_files,
    )
    if errors:
        return _station_detail_render(
            request,
            db,
            station,
            form={
                "title": title,
                "feed_url": feed_url,
                "slug": slug,
                "enabled": is_enabled,
                "prune_on_low_storage": prune_value,
            },
            errors=errors,
            status_code=400,
        )
    feed_changed = station.feed_url != feed_url
    station.title = title
    station.feed_url = feed_url
    station.slug = slug
    station.enabled = is_enabled
    station.prune_on_low_storage = prune_value
    if feed_changed:
        station.last_refresh_at = None
        station.last_error = ""
    station.updated_at = utcnow()
    db.commit()
    sync_mix_station(db)
    worker.wake()
    events.record("station_edited", "info", title=title)
    flash(request, t("Station saved."))
    return redirect_to(request, f"/admin/stations/{station.id}")


@router.get("/stations/status")
def stations_status(db: Session = Depends(get_db)):
    """Counts for the automatic refresh of the station list."""
    stations = db.scalars(
        select(Station).where(Station.is_mix.is_(False)).order_by(Station.title)
    ).all()
    items = []
    for station in stations:
        data = _station_dict(station)
        items.append(
            {
                "id": data["id"],
                "enabled": data["enabled"],
                "ready": data["ready"],
                "pending": data["pending"],
                "downloading": data["counts"].get("downloading", 0),
                "failed": data["failed"],
                "total": data["total"],
                "deleted": data["deleted"],
                "last_refresh_at": station.last_refresh_at.isoformat()
                if station.last_refresh_at
                else None,
                "progress": data["progress"],
                "setup": data["setup"]["summary"] if data["setup"] else "",
            }
        )
    return JSONResponse({"ok": True, "stations": items}, headers={"Cache-Control": "no-store"})


@router.get("/stations/{station_id}", response_class=HTMLResponse)
def station_detail(station_id: int, request: Request, db: Session = Depends(get_db)):
    station = db.get(Station, station_id)
    if station is None or station.is_mix:
        return render(
            request,
            "error.html",
            title=t("Not found"),
            message=t("The page or the item does not exist."),
            status_code=404,
        )
    return _station_detail_render(request, db, station)


@router.post("/stations/{station_id}/toggle")
def station_toggle(
    station_id: int,
    request: Request,
    csrf_token: str = Form("", alias="_csrf"),
    db: Session = Depends(get_db),
):
    verify_csrf(request, {"_csrf": csrf_token})
    station = db.get(Station, station_id)
    if station is None or station.is_mix:
        return _not_found(request)
    station.enabled = not station.enabled
    station.updated_at = utcnow()
    db.commit()
    sync_mix_station(db)
    worker.wake()
    if station.enabled:
        events.record("station_on", "ok", title=station.title)
        flash(request, t("{title} is on. The app downloads the episodes now.", title=station.title))
    else:
        events.record("station_off", "info", title=station.title)
        flash(request, t("{title} is off.", title=station.title))
    return redirect_to(request, "/admin")


@router.get("/stations/{station_id}/status")
def station_status(station_id: int, db: Session = Depends(get_db)):
    """Episode counts for the automatic refresh of the station page."""
    station = db.get(Station, station_id)
    if station is None or station.is_mix:
        return JSONResponse({"ok": False}, status_code=404)
    data = _station_dict(station)
    progress = data["progress"]
    return JSONResponse(
        {
            "ok": True,
            "ready": data["ready"],
            "pending": data["pending"],
            "downloading": data["counts"].get("downloading", 0),
            "failed": data["failed"],
            "total": data["total"],
            "deleted": data["deleted"],
            "last_refresh_at": station.last_refresh_at.isoformat()
            if station.last_refresh_at
            else None,
            "progress": progress["description"] if progress else "",
            "progress_info": progress,
            "setup": data["setup"],
        },
        headers={"Cache-Control": "no-store"},
    )


@router.get("/activity")
def activity_status():
    """Status dots and activity icons for the live top bar."""
    return JSONResponse(status_indicators(), headers={"Cache-Control": "no-store"})


@router.post("/stations/{station_id}/upload")
def station_upload(
    station_id: int,
    request: Request,
    upload: str = Query(""),
    name: str = Query("", max_length=1000),
    offset: int = Query(0),
    total: int = Query(0),
    data: bytes = Body(b"", media_type="application/octet-stream"),
    db: Session = Depends(get_db),
):
    """One part of an audio file for a station without a feed (ADR 0032)."""
    verify_csrf(request, {"_csrf": request.headers.get("x-csrf-token", "")})
    station = db.get(Station, station_id)
    if station is None or not station.own_files:
        return JSONResponse(
            {"ok": False, "message": t("The page or the item does not exist.")}, status_code=404
        )
    try:
        received, complete = uploads.store_part(
            db,
            station,
            upload_id=upload,
            filename=name,
            offset=offset,
            total=total,
            data=data,
        )
    except uploads.UploadError as exc:
        return JSONResponse(
            {"ok": False, "message": exc.message, "received": exc.received},
            status_code=exc.status_code,
        )
    if complete:
        worker.wake()
    return JSONResponse({"ok": True, "received": received, "complete": complete})


@router.post("/stations/{station_id}/episodes/{episode_id}/delete")
def episode_delete(
    station_id: int,
    episode_id: int,
    request: Request,
    confirmed: str = Form(""),
    csrf_token: str = Form("", alias="_csrf"),
    db: Session = Depends(get_db),
):
    """Delete an uploaded episode; the next refresh would bring back one from a feed."""
    verify_csrf(request, {"_csrf": csrf_token})
    station = db.get(Station, station_id)
    episode = db.get(Episode, episode_id)
    if (
        station is None
        or not station.own_files
        or episode is None
        or episode.station_id != station_id
    ):
        return _not_found(request)
    if not form_bool({"confirmed": confirmed}, "confirmed"):
        return render(
            request,
            "confirm.html",
            title=t("Delete episode"),
            message=t("Delete the episode {title} and its file?", title=episode.title),
            button=t("Delete episode"),
            action=f"/admin/stations/{station_id}/episodes/{episode_id}/delete",
            cancel=f"/admin/stations/{station_id}",
            danger=True,
        )
    title = episode.title
    paths = [feeds.episode_path(episode), feeds.upload_path(station_id, episode.source_url)]
    db.delete(episode)
    db.commit()
    # Files go only after the commit: a failed commit must not leave episodes without files.
    for path in paths:
        if path is not None:
            path.unlink(missing_ok=True)
    events.record("episode_deleted", "info", title=title, station=station.title)
    flash(request, t("Deleted {title}.", title=title))
    return redirect_to(request, f"/admin/stations/{station_id}")


@router.post("/stations/{station_id}/refresh")
def station_refresh(
    station_id: int,
    request: Request,
    csrf_token: str = Form("", alias="_csrf"),
    db: Session = Depends(get_db),
):
    verify_csrf(request, {"_csrf": csrf_token})
    station = db.get(Station, station_id)
    if station is None or not station.feed_url:
        return render(
            request,
            "error.html",
            title=t("Not found"),
            message=t("The page or the item does not exist."),
            status_code=404,
        )
    try:
        added = feeds.refresh_station(station_id)
        flash(request, t("Feed refreshed: {n} new episode(s).", n=added))
    except Exception as exc:
        flash(request, t("Feed refresh failed: {error}", error=str(exc)[:300]), "error")
    worker.wake()
    return redirect_to(request, f"/admin/stations/{station_id}")


@router.post("/stations/{station_id}/retry")
def station_retry(
    station_id: int,
    request: Request,
    what: str = Form("failed"),
    csrf_token: str = Form("", alias="_csrf"),
    db: Session = Depends(get_db),
):
    verify_csrf(request, {"_csrf": csrf_token})
    station = db.get(Station, station_id)
    if station is None or not station.feed_url:
        return render(
            request,
            "error.html",
            title=t("Not found"),
            message=t("The page or the item does not exist."),
            status_code=404,
        )
    status = "deleted" if what == "deleted" else "failed"
    episodes = db.scalars(
        select(Episode).where(Episode.station_id == station_id, Episode.status == status)
    ).all()
    for episode in episodes:
        episode.status = "pending"
        episode.error = ""
        episode.attempts = 0
        episode.next_attempt_at = None
    db.commit()
    worker.wake()
    kind = "station_restored" if status == "deleted" else "station_retried"
    events.record(kind, "info", title=station.title, n=len(episodes))
    flash(request, t("The app downloads {n} episode(s) again.", n=len(episodes)))
    return redirect_to(request, f"/admin/stations/{station_id}")


@router.post("/stations/{station_id}/delete")
def station_delete(
    station_id: int,
    request: Request,
    confirmed: str = Form(""),
    csrf_token: str = Form("", alias="_csrf"),
    db: Session = Depends(get_db),
):
    verify_csrf(request, {"_csrf": csrf_token})
    station = db.get(Station, station_id)
    if station is None or station.is_mix:
        return render(
            request,
            "error.html",
            title=t("Not found"),
            message=t("The page or the item does not exist."),
            status_code=404,
        )
    if not form_bool({"confirmed": confirmed}, "confirmed"):
        return render(
            request,
            "confirm.html",
            title=t("Delete station"),
            message=t(
                "Delete {title} with all downloaded episodes?",
                title=station.title,
            ),
            button=t("Delete station"),
            action=f"/admin/stations/{station.id}/delete",
            cancel=f"/admin/stations/{station.id}",
            danger=True,
        )
    title = station.title
    db.delete(station)
    db.commit()
    # Files go only after the commit: a failed commit must not leave episodes without files.
    feeds.remove_station_media(station_id)
    sync_mix_station(db)
    events.record("station_deleted", "info", title=title)
    flash(request, t("Deleted {title}.", title=title))
    return redirect_to(request, "/admin")


def _format_mbps(kbps: int) -> str:
    if kbps <= 0:
        return "0"
    value = Decimal(kbps) / Decimal(1000)
    return format(value.normalize(), "f")


def _system_view(span: str, storage: feeds.StorageInfo) -> dict:
    """Current usage bars, performance charts and the event log for Settings (ADR 0026/27)."""
    data = stats.summary(span)
    zone = get_settings().zone
    start, end, step = data["start"], data["end"], data["step"]
    totals = data["total"]

    def pct(value: float) -> str:
        return f"{value:.0f} %"

    def deg(value: float) -> str:
        return f"{value:.0f} °C"

    chart_titles = {
        "cpu": t("CPU"),
        "mem": t("Memory"),
        "temp": t("Temperature"),
        "disk": t("Storage"),
    }
    charts_out = []
    for key, unit, fmt, top, summary_fn in (
        ("cpu", "%", pct, 100, "avg"),
        ("mem", "%", pct, 100, "avg"),
        ("temp", "°C", deg, None, "max"),
        ("disk", "%", pct, 100, "avg"),
    ):
        chart = charts.line(
            chart_titles[key],
            unit,
            data[key],
            start,
            end,
            step,
            span,
            fmt,
            zone,
            top=top,
        )
        value = totals.get(f"{key}_avg") if summary_fn == "avg" else totals.get(f"{key}_max")
        if value is not None:
            if summary_fn == "avg":
                chart.summary = t("Average: {value}", value=fmt(value))
            else:
                chart.summary = t("Highest: {value}", value=fmt(value))
        charts_out.append(chart)

    usage: list[dict] = []
    bar = charts.usage(storage.used_bytes, storage.total_bytes)
    if bar is not None:
        usage.append(
            {
                "label": t("Storage used"),
                "value": t(
                    "{used} of {total}",
                    used=human_bytes(storage.used_bytes),
                    total=human_bytes(storage.total_bytes),
                ),
                "bar": bar,
                "high": storage.low or bar["share"] >= 0.9,
            }
        )
    memory = activity.memory_usage()
    if memory is not None and memory[1] > 0:
        bar = charts.usage(memory[0], memory[1])
        if bar is not None:
            usage.append(
                {
                    "label": t("Memory"),
                    "value": t(
                        "{used} of {total}",
                        used=human_bytes(memory[0]),
                        total=human_bytes(memory[1]),
                    ),
                    "bar": bar,
                    "high": bar["share"] >= 0.9,
                }
            )
    cpu_now = data["latest_cpu"]
    if cpu_now is None:
        cpu_now = activity.system_load().cpu_percent
    if cpu_now is not None:
        bar = charts.usage(cpu_now, 100)
        if bar is not None:
            usage.append(
                {
                    "label": t("CPU"),
                    "value": t("{n} %", n=round(cpu_now)),
                    "bar": bar,
                    "high": bar["share"] >= 0.9,
                }
            )
    temperature = activity.temperature_c()
    if temperature is not None:
        bar = charts.usage(temperature, 85)
        if bar is not None:
            usage.append(
                {
                    "label": t("Temperature"),
                    "value": t("{n} °C", n=format(temperature, "g")),
                    "bar": bar,
                    "high": temperature >= 75,
                }
            )

    log_items = []
    for event in events.recent():
        text, detail = event_text(event)
        log_items.append(
            {
                "at": event["at"],
                "level": event["level"] if event["level"] in ("ok", "warn", "error") else "info",
                "text": text,
                "detail": detail,
                "icon": event_icon(str(event["kind"])),
            }
        )
    return {
        "usage": usage,
        "charts": charts_out,
        "empty": not totals["samples"],
        "events": log_items,
    }


@router.get("/settings", response_class=HTMLResponse)
def settings_page(request: Request, db: Session = Depends(get_db)):
    settings = get_settings()
    info = feeds.storage_info(settings)
    format_info = feeds.format_status(db)
    span = request.query_params.get("range", "24h")
    if span not in stats.RANGES:
        span = "24h"
    return render(
        request,
        "admin_settings.html",
        title=t("Settings"),
        update_check_enabled=updatecheck.ui_enabled(),
        update_check_env=updatecheck.env_enabled(),
        latest_version=updatecheck.notice(),
        update_checked_at=updatecheck.checked_at(),
        disk_total=info.total_bytes,
        disk_used=info.used_bytes,
        disk_low=feeds.downloads_blocked(info),
        episode_limit=appsettings.get_int(db, "episode_limit", 20),
        bitrate_kbps=format_info.audio_format.bitrate_kbps,
        channels=format_info.audio_format.channels,
        format_outdated=format_info.outdated,
        format_queued=format_info.queued,
        prebuffer_seconds=appsettings.get_int(db, "prebuffer_seconds", settings.prebuffer_seconds),
        refresh_minutes=appsettings.get_int(db, "refresh_minutes", settings.refresh_minutes),
        download_limit_mbps=_format_mbps(appsettings.get_int(db, "download_limit_kbps", 0)),
        min_free_mb=appsettings.get_int(db, "min_free_mb", settings.min_free_mb),
        # The token is never sent back to the browser (write-only field).
        telegram_token_set=bool(
            (appsettings.get_setting(db, "telegram_bot_token", "") or "").strip()
        ),
        telegram_chat_id=appsettings.get_setting(db, "telegram_chat_id", "") or "",
        allow_private_networks=appsettings.get_bool(db, "allow_private_networks", False),
        show_now_playing=appsettings.get_bool(db, "show_now_playing", False),
        stream_missing=appsettings.get_bool(db, "stream_missing", False),
        stream_cache_mb=appsettings.get_int(db, "stream_cache_mb", 500),
        passkeys=db.scalars(select(Passkey).order_by(Passkey.id)).all(),
        human_bytes=human_bytes,
        system=_system_view(span, info),
        span=span,
        log_days=events.EVENT_DAYS,
    )


@router.post("/settings/update-check")
def settings_update_check(
    request: Request,
    enabled: str = Form(""),
    csrf_token: str = Form("", alias="_csrf"),
    db: Session = Depends(get_db),
):
    verify_csrf(request, {"_csrf": csrf_token})
    updatecheck.set_ui_enabled(db, form_bool({"enabled": enabled}, "enabled"))
    flash(request, t("Settings saved."))
    return redirect_to(request, "/admin/settings")


@router.post("/settings/episode-limit")
def settings_episode_limit(
    request: Request,
    episode_limit: str = Form(""),
    csrf_token: str = Form("", alias="_csrf"),
    db: Session = Depends(get_db),
):
    verify_csrf(request, {"_csrf": csrf_token})
    try:
        limit = int(episode_limit.strip())
    except ValueError:
        limit = -1
    if not 0 <= limit <= 1000:
        flash(request, t("The episode limit must be a number between 0 and 1000."), "error")
        return redirect_to(request, "/admin/settings")
    appsettings.set_setting(db, "episode_limit", str(limit))
    db.commit()
    removed = feeds.enforce_episode_limits(limit)
    worker.wake()
    flash(request, t("Settings saved. {n} old episode(s) deleted.", n=removed))
    return redirect_to(request, "/admin/settings")


@router.post("/settings/format")
def settings_format(
    request: Request,
    bitrate: str = Form(""),
    channels: str = Form(""),
    csrf_token: str = Form("", alias="_csrf"),
    db: Session = Depends(get_db),
):
    verify_csrf(request, {"_csrf": csrf_token})
    raw = bitrate.strip().lower()
    if raw.endswith("k"):
        raw = raw[:-1]
    try:
        bitrate_kbps = int(raw)
    except ValueError:
        bitrate_kbps = -1
    try:
        channel_count = int(channels.strip())
    except ValueError:
        channel_count = -1
    if not 32 <= bitrate_kbps <= 320 or channel_count not in (1, 2):
        flash(
            request,
            t("The bitrate must be between 32 and 320 kBit/s, and channels must be 1 or 2."),
            "error",
        )
        return redirect_to(request, "/admin/settings")
    appsettings.set_audio_format(db, bitrate_kbps, channel_count)
    db.commit()
    flash(request, t("Settings saved."))
    return redirect_to(request, "/admin/settings")


@router.post("/settings/format/reencode")
def settings_format_reencode(
    request: Request,
    csrf_token: str = Form("", alias="_csrf"),
    db: Session = Depends(get_db),
):
    verify_csrf(request, {"_csrf": csrf_token})
    queued = feeds.queue_outdated_for_reencode(db)
    db.commit()
    if queued:
        events.record("reencode_queued", "info", n=queued)
        worker.wake()
        flash(
            request,
            t("1 episode is queued for conversion.")
            if queued == 1
            else t("{n} episodes are queued for conversion.", n=queued),
        )
    elif feeds.format_status(db).outdated == 0:
        flash(request, t("All ready episodes use the current format."))
    else:
        flash(request, t("The conversion is already queued."))
    return redirect_to(request, "/admin/settings")


@router.post("/settings/stream")
def settings_stream(
    request: Request,
    prebuffer_seconds: str = Form(""),
    refresh_minutes: str = Form(""),
    download_limit_mbps: str = Form(""),
    download_limit_kbps: str = Form(""),
    min_free_mb: str = Form(""),
    allow_private_networks: str = Form(""),
    show_now_playing: str = Form(""),
    stream_missing: str = Form(""),
    stream_cache_mb: str = Form(""),
    csrf_token: str = Form("", alias="_csrf"),
    db: Session = Depends(get_db),
):
    verify_csrf(request, {"_csrf": csrf_token})
    try:
        prebuffer = int(prebuffer_seconds.strip())
        refresh = int(refresh_minutes.strip())
        min_free = int(min_free_mb.strip())
        cache_mb = int(stream_cache_mb.strip() or appsettings.get_int(db, "stream_cache_mb", 500))
    except ValueError:
        prebuffer = refresh = min_free = cache_mb = -1
    download_limit = -1
    mbps_text = download_limit_mbps.strip()
    kbps_text = download_limit_kbps.strip()
    if mbps_text:
        try:
            mbps = Decimal(mbps_text.replace(",", "."))
            if not mbps.is_finite() or mbps < 0 or mbps > Decimal("100"):
                raise InvalidOperation
            download_limit = int((mbps * 1000).to_integral_value(rounding=ROUND_HALF_UP))
        except (InvalidOperation, ValueError):
            download_limit = -1
    elif kbps_text:
        # Legacy form field from older pages; still accepted in kBit/s.
        try:
            download_limit = int(kbps_text)
        except ValueError:
            download_limit = -1
    valid = (
        5 <= prebuffer <= 300
        and 5 <= refresh <= 10080
        and 0 <= download_limit <= 100000
        and 0 <= min_free <= 1000000
        and 100 <= cache_mb <= 100000
    )
    if not valid:
        flash(request, t("Enter valid numbers for the stream settings."), "error")
        return redirect_to(request, "/admin/settings")
    appsettings.set_setting(db, "prebuffer_seconds", str(prebuffer))
    appsettings.set_setting(db, "refresh_minutes", str(refresh))
    appsettings.set_setting(db, "download_limit_kbps", str(download_limit))
    appsettings.set_setting(db, "min_free_mb", str(min_free))
    appsettings.set_setting(db, "stream_cache_mb", str(cache_mb))
    appsettings.set_bool(db, "stream_missing", form_bool({"on": stream_missing}, "on"))
    appsettings.set_bool(
        db,
        "allow_private_networks",
        form_bool({"allow_private_networks": allow_private_networks}, "allow_private_networks"),
    )
    appsettings.set_bool(db, "show_now_playing", form_bool({"show": show_now_playing}, "show"))
    db.commit()
    worker.wake()
    flash(request, t("Settings saved."))
    return redirect_to(request, "/admin/settings")


@router.post("/settings/telegram")
def settings_telegram(
    request: Request,
    telegram_bot_token: str = Form(""),
    telegram_chat_id: str = Form(""),
    telegram_off: str = Form(""),
    csrf_token: str = Form("", alias="_csrf"),
    db: Session = Depends(get_db),
):
    verify_csrf(request, {"_csrf": csrf_token})
    if form_bool({"telegram_off": telegram_off}, "telegram_off"):
        appsettings.set_setting(db, "telegram_bot_token", "")
        appsettings.set_setting(db, "telegram_chat_id", "")
        db.commit()
        flash(request, t("Telegram notifications are off."))
        return redirect_to(request, "/admin/settings")
    # An empty token field keeps the stored token: the page never shows it.
    token = telegram_bot_token.strip() or (
        appsettings.get_setting(db, "telegram_bot_token", "") or ""
    )
    chat_id = telegram_chat_id.strip()
    if (token and not chat_id) or (chat_id and not token):
        flash(
            request, t("Enter both a Telegram bot token and chat ID, or leave both empty."), "error"
        )
        return redirect_to(request, "/admin/settings")
    if len(token) > 256 or len(chat_id) > 128:
        flash(request, t("Telegram token or chat ID is too long."), "error")
        return redirect_to(request, "/admin/settings")
    appsettings.set_setting(db, "telegram_bot_token", token)
    appsettings.set_setting(db, "telegram_chat_id", chat_id)
    db.commit()
    flash(request, t("Settings saved."))
    return redirect_to(request, "/admin/settings")


@router.post("/settings/telegram/test")
def settings_telegram_test(request: Request, csrf_token: str = Form("", alias="_csrf")):
    verify_csrf(request, {"_csrf": csrf_token})
    if not notify.is_configured():
        flash(request, t("Enter a Telegram bot token and chat ID first."), "error")
    elif notify.send_telegram(t("Test message. Notifications work."), emoji="✅"):
        flash(request, t("Test message sent. Look in Telegram."))
    else:
        flash(
            request, t("Telegram did not accept the message. Check the token and chat ID."), "error"
        )
    return redirect_to(request, "/admin/settings")


@router.post("/settings/check-update")
def settings_check_update(request: Request, csrf_token: str = Form("", alias="_csrf")):
    verify_csrf(request, {"_csrf": csrf_token})
    result = updatecheck.check_for_update(force=True)
    if result == "disabled":
        flash(request, t("The update check is off."), "warn")
    elif result == "failed":
        flash(request, t("Could not reach GitHub. Try again later."), "error")
    elif result == "available":
        notice = updatecheck.notice()
        version = notice.version if notice else "?"
        flash(request, t("Version {version} is available.", version=version))
    else:
        flash(request, t("The latest version is installed."))
    return redirect_to(request, "/admin/settings")


# ---------------------------------------------------------------- passkeys (ADR 0030)


@router.post("/settings/passkeys/options")
def settings_passkey_options(
    request: Request, payload: dict = Body(), db: Session = Depends(get_db)
):
    """First step of a new passkey. An open session is not enough: it needs the password."""
    client = check_passkey_request(request, payload)
    confirm_password(client, payload.get("password"))
    return passkeys.registration_options(db, request)


@router.post("/settings/passkeys")
def settings_passkey_add(request: Request, payload: dict = Body(), db: Session = Depends(get_db)):
    check_passkey_request(request, payload)
    name = str(payload.get("name") or "").strip()
    if not 1 <= len(name) <= 80:
        raise PasskeyError(t("Enter a name with 80 characters at most."))
    row = passkeys.register(db, name, credential_of(payload))
    events.record("passkey_added", "info", title=row.name)
    flash(request, t("Passkey {name} added.", name=row.name))
    return {"ok": True}


@router.post("/settings/passkeys/{passkey_id}/delete")
def settings_passkey_delete(
    passkey_id: int,
    request: Request,
    confirmed: str = Form(""),
    csrf_token: str = Form("", alias="_csrf"),
    db: Session = Depends(get_db),
):
    verify_csrf(request, {"_csrf": csrf_token})
    row = db.get(Passkey, passkey_id)
    if row is None:
        return render(
            request,
            "error.html",
            title=t("Not found"),
            message=t("The page or the item does not exist."),
            status_code=404,
        )
    if not form_bool({"confirmed": confirmed}, "confirmed"):
        return render(
            request,
            "confirm.html",
            title=t("Delete passkey"),
            message=t(
                "Delete the passkey {name}? This signs out other devices that used it to sign in.",
                name=row.name,
            ),
            button=t("Delete passkey"),
            action=f"/admin/settings/passkeys/{row.id}/delete",
            cancel="/admin/settings#passkeys",
            danger=True,
        )
    name, credential_id = row.name, row.credential_id
    db.delete(row)
    db.commit()
    # The operator stays signed in on this device, also if this passkey started the session.
    if request.session.get("passkey") == credential_id:
        del request.session["passkey"]
    events.record("passkey_deleted", "info", title=name)
    flash(
        request, t("Passkey {name} deleted. Remove it from your password manager too.", name=name)
    )
    return redirect_to(request, "/admin/settings#passkeys")
