# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

from __future__ import annotations

import secrets
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from .. import __version__, activity, i18n, updatecheck
from ..config import get_settings
from ..i18n import t
from ..icons import mdi
from ..util import human_bytes, human_duration

BASE_DIR = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


def _local(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(get_settings().zone)


def _dt(value: datetime | None) -> str:
    local = _local(value)
    if local is None:
        return "—"
    if i18n.current() == "de":
        return local.strftime("%d.%m.%Y %H:%M")
    return local.strftime("%Y-%m-%d %H:%M")


def _date(value: datetime | None) -> str:
    local = _local(value)
    if local is None:
        return "—"
    if i18n.current() == "de":
        return local.strftime("%d.%m.%Y")
    return local.strftime("%Y-%m-%d")


def _ago(value: datetime | None) -> str:
    if value is None:
        return t("never")
    local = _local(value)
    assert local is not None
    seconds = (datetime.now(UTC) - local).total_seconds()
    if seconds < 60:
        return t("just now")
    if seconds < 3600:
        return t("{n} min ago", n=int(seconds // 60))
    if seconds < 86400:
        return t("{n} h ago", n=int(seconds // 3600))
    return _dt(value)


EPISODE_STATUS = {
    "pending": ("Pending", "muted"),
    "downloading": ("Downloading", "accent"),
    "ready": ("Ready", "ok"),
    "failed": ("Failed", "error"),
}


def episode_status_label(status: str) -> str:
    key = EPISODE_STATUS.get(status, (status, "muted"))[0]
    return t(key)


def episode_status_tone(status: str) -> str:
    return EPISODE_STATUS.get(status, (status, "muted"))[1]


templates.env.filters["bytes"] = human_bytes
templates.env.filters["duration"] = human_duration
templates.env.filters["dt"] = _dt
templates.env.filters["date"] = _date
templates.env.filters["ago"] = _ago
templates.env.filters["status_label"] = episode_status_label
templates.env.filters["status_tone"] = episode_status_tone
templates.env.globals["app_version"] = __version__
templates.env.globals["mdi"] = mdi
templates.env.globals["t"] = t
templates.env.globals["languages"] = i18n.LANGUAGES
templates.env.globals["js_messages"] = i18n.js_messages
templates.env.globals["update_notice"] = updatecheck.notice
templates.env.globals["update_command"] = updatecheck.UPDATE_COMMAND
templates.env.globals["repository_url"] = updatecheck.REPOSITORY_URL


def status_indicators() -> dict:
    from sqlalchemy import func, select

    from .. import appsettings, feeds
    from ..db import SessionLocal
    from ..models import Episode, Station

    with SessionLocal() as db:
        pending = int(
            db.scalar(
                select(func.count())
                .select_from(Episode)
                .join(Station, Station.id == Episode.station_id)
                .where(
                    Episode.status.in_(("pending", "downloading")),
                    Station.enabled.is_(True),
                    Station.is_mix.is_(False),
                )
            )
            or 0
        )
        waiting_downloads = int(
            db.scalar(
                select(func.count())
                .select_from(Episode)
                .join(Station, Station.id == Episode.station_id)
                .where(
                    Episode.status == "pending",
                    Station.enabled.is_(True),
                    Station.is_mix.is_(False),
                )
            )
            or 0
        )
        prune_enabled = appsettings.get_bool(db, "prune_on_low_storage", True)
        pruned_recent = False
        pruned_count = 0
        pruned_at_raw = appsettings.get_setting(db, "storage_pruned_at") or ""
        if pruned_at_raw:
            try:
                pruned_at = datetime.fromisoformat(pruned_at_raw)
                if pruned_at.tzinfo is None:
                    pruned_at = pruned_at.replace(tzinfo=UTC)
                if datetime.now(UTC) - pruned_at <= timedelta(hours=24):
                    pruned_recent = True
                    pruned_count = max(
                        1, int(appsettings.get_setting(db, "storage_pruned_count", "1") or "1")
                    )
            except ValueError:
                pass
        format_outdated = feeds.format_status(db).outdated
    info = feeds.storage_info()
    storage_blocked = False
    if info.low:
        # Blocked: pruning is off, or deleting all eligible episodes cannot free enough.
        shortfall, eligible = feeds.prune_shortfall()
        storage_blocked = not prune_enabled or eligible == 0 or eligible < shortfall
    notice = updatecheck.notice()
    download = activity.current_download()
    # While a download runs, the arrow icon shows the queue; the dot only shows waiting
    # downloads (retry wait, low storage) that do not move.
    waiting = pending if download is None else 0
    parts: list[str] = []
    if storage_blocked:
        parts.append(t("Storage is full. The app cannot download new episodes."))
    if waiting:
        parts.append(
            t("1 download pending") if waiting == 1 else t("{n} downloads pending", n=waiting)
        )
    if pruned_recent:
        parts.append(
            t("1 episode deleted because storage is low")
            if pruned_count == 1
            else t("{n} episodes deleted because storage is low", n=pruned_count)
        )
    if format_outdated:
        parts.append(
            t("1 episode still uses another audio format.")
            if format_outdated == 1
            else t("{n} episodes still use another audio format.", n=format_outdated)
        )
    if notice is not None:
        parts.append(t("Version {version} is available.", version=notice.version))
    return {
        "orange": waiting > 0 or notice is not None or pruned_recent or format_outdated > 0,
        "red": storage_blocked,
        "tooltip": " · ".join(parts),
        "activity": _activity_indicators(download, waiting_downloads),
    }


def download_description(download: dict) -> str:
    """One line about the running download, e.g. for the top bar and the station page."""
    names = {"episode": download["episode"], "station": download["station"]}
    if download["phase"] == "transcode":
        return t("Converting {episode} ({station}) to MP3", **names)
    if download["total"] > 0:
        return t(
            "Downloading {episode} ({station}): {percent} % of {total}",
            **names,
            percent=min(100, int(download["received"] * 100 / download["total"])),
            total=human_bytes(download["total"]),
        )
    return t(
        "Downloading {episode} ({station}): {received}",
        **names,
        received=human_bytes(download["received"]),
    )


def format_mbps(bytes_per_second: float) -> str:
    """Bytes per second as Mbit/s for the top bar tooltip."""
    mbps = max(0.0, float(bytes_per_second)) * 8 / 1_000_000
    return f"{mbps:.2f}"


def _activity_indicators(download: dict | None, waiting: int) -> dict:
    """Top bar icons: running download, outgoing streams and live system info."""
    result: dict[str, dict] = {}

    download_active = download is not None and download.get("phase") == "download"
    tip = ""
    if download_active:
        rate = format_mbps(download.get("rate_bps", 0.0))
        pending_text = (
            t("1 download pending") if waiting == 1 else t("{n} downloads pending", n=waiting)
        )
        tip = t("Incoming traffic: {rate} Mbit/s", rate=rate) + " · " + pending_text
    result["download"] = {"active": download_active, "tooltip": tip}

    streams = activity.streams_by_station()
    count = sum(n for _, n in streams)
    tip = ""
    if count:
        listing = ", ".join(f"{name} ({n})" for name, n in streams)
        tip = (
            t("1 stream: {stations}", stations=listing)
            if count == 1
            else t("{n} streams: {stations}", n=count, stations=listing)
        )
    result["streams"] = {"active": count > 0, "tooltip": tip}

    load = activity.system_load()
    transcoding = activity.transcoding_count()
    parts: list[str] = []
    if load.busy:
        parts.append(t("High system load."))
    if load.cpu_percent is not None:
        parts.append(t("CPU load: {n} %", n=load.cpu_percent))
    if load.memory_percent is not None:
        parts.append(t("Memory in use: {n} %", n=load.memory_percent))
    if load.temperature_c is not None:
        parts.append(t("Temperature: {n} °C", n=format(load.temperature_c, "g")))
    if transcoding == 1:
        parts.append(t("1 episode is being converted to MP3"))
    elif transcoding > 1:
        parts.append(t("{n} episodes are being converted to MP3", n=transcoding))
    else:
        parts.append(t("No episodes are being converted"))
    result["load"] = {"active": True, "busy": load.busy, "tooltip": " · ".join(parts)}
    return result


def ensure_csrf(request: Request) -> str:
    token = request.session.get("csrf")
    if not token:
        token = secrets.token_urlsafe(32)
        request.session["csrf"] = token
    return str(token)


def verify_csrf(request: Request, form) -> None:
    expected = request.session.get("csrf")
    provided = form.get("_csrf")
    if not expected or not provided or not secrets.compare_digest(str(provided), str(expected)):
        raise HTTPException(status_code=403, detail="CSRF validation failed")


def flash(request: Request, message: str, category: str = "ok") -> None:
    request.session.setdefault("_flashes", []).append({"message": message, "category": category})


def request_path(request: Request) -> str:
    path = request.url.path
    root = request.scope.get("root_path", "") or ""
    if root and path.startswith(root):
        path = path[len(root) :] or "/"
    return path


def root_path(request: Request) -> str:
    return request.scope.get("root_path", "") or ""


def redirect_to(request: Request, path: str, status_code: int = 303) -> RedirectResponse:
    if not path.startswith("/"):
        path = "/" + path
    return RedirectResponse(f"{root_path(request)}{path}", status_code=status_code)


def safe_next(value: str | None) -> str:
    if not value:
        return "/"
    parts = urlsplit(value)
    if parts.scheme or parts.netloc or not parts.path.startswith("/"):
        return "/"
    if parts.path.startswith("//"):
        return "/"
    query = f"?{parts.query}" if parts.query else ""
    return parts.path + query


def form_text(form, key: str, default: str = "") -> str:
    value = form.get(key)
    if value is None:
        return default
    return str(value).strip()


def form_bool(form, key: str) -> bool:
    return str(form.get(key, "")).lower() in {"1", "true", "yes", "on"}


def render(request: Request, name: str, *, status_code: int = 200, **context) -> HTMLResponse:
    flashes = request.session.pop("_flashes", [])
    context.setdefault("csrf", ensure_csrf(request))
    context.setdefault("user", getattr(request.state, "user", None))
    context.setdefault("flashes", flashes)
    context.setdefault("path", request_path(request))
    context.setdefault("root", root_path(request))
    context.setdefault("lang", i18n.current())
    preference = request.cookies.get(i18n.COOKIE, "auto")
    context.setdefault("language_pref", preference if preference in i18n.LANGUAGES else "auto")
    context.setdefault("podcast_search_enabled", get_settings().podcast_search)
    # Status dots are for the operator only; listeners cannot act on them.
    if context["user"]:
        context.setdefault("status", status_indicators())
    else:
        context.setdefault("status", None)
    return templates.TemplateResponse(
        request=request, name=name, context=context, status_code=status_code
    )
