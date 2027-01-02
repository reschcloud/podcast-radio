# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

"""Upload of audio files to a station without a feed (ADR 0032).

The browser sends a file in small parts, so the body limits of reverse proxies and the
small /tmp of the container do not matter. The parts are collected in data/tmp; the
complete file becomes a pending episode that the worker converts like a download.
"""

from __future__ import annotations

import logging
import os
import re
import time
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import events, feeds
from .config import Settings, get_settings
from .db import SessionLocal
from .i18n import t
from .models import Episode, Station, utcnow

log = logging.getLogger(__name__)

MAX_PART_BYTES = 2 * 1024 * 1024
MAX_UPLOAD_BYTES = feeds.MAX_DOWNLOAD_BYTES
STALE_PART_SECONDS = 24 * 3600
_UPLOAD_ID = re.compile(r"[0-9a-f]{32}")


class UploadError(Exception):
    def __init__(self, message: str, status_code: int = 400, received: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        # Bytes that the server has: the browser continues from here.
        self.received = received


def _title(filename: str) -> str:
    name = filename.replace("\\", "/").rsplit("/", 1)[-1]
    stem = name.rsplit(".", 1)[0] if "." in name.strip(".") else name
    return " ".join(stem.replace("_", " ").split())[:500] or "Episode"


def delete_stale_parts(folder: Path) -> None:
    """Delete the parts of uploads that nobody continued."""
    for path in folder.glob("*.part"):
        try:
            if time.time() - path.stat().st_mtime > STALE_PART_SECONDS:
                path.unlink()
        except OSError:
            continue


def delete_unusable(settings: Settings) -> int:
    """Delete uploads that could not be converted, and files without an episode, after a week.

    Returns the number of deleted files. Run it in the worker thread, which also converts.
    """
    cutoff = time.time() - feeds.KEEP_UNUSABLE_DAYS * 86400
    paths: list[Path] = []
    deleted: list[tuple[str, str]] = []
    with SessionLocal() as db:
        for episode in db.scalars(
            select(Episode).where(
                Episode.status == "failed",
                Episode.source_url.startswith(feeds.UPLOAD_PREFIX),
                # With a file name it was converted before; only its file is missing now.
                Episode.filename.is_(None),
            )
        ):
            path = feeds.upload_path(episode.station_id, episode.source_url, settings)
            if path.is_file() and path.stat().st_mtime < cutoff:
                paths.append(path)
                deleted.append((episode.title, episode.station.title))
                db.delete(episode)
        db.commit()
    for title, station in deleted:
        events.record("episode_deleted", "info", title=title, station=station)
    folder = settings.media_dir / feeds.UNASSIGNED
    unassigned = [path for path in folder.glob("*/*") if path.is_file()]
    paths += [path for path in unassigned if path.stat().st_mtime < cutoff]
    for path in paths:
        path.unlink(missing_ok=True)
    for empty in [*folder.glob("*"), folder]:
        if empty.is_dir() and not any(empty.iterdir()):
            empty.rmdir()
    if paths:
        log.info("deleted %d unusable or unassigned file(s)", len(paths))
    return len(paths)


def store_part(
    db: Session,
    station: Station,
    *,
    upload_id: str,
    filename: str,
    offset: int,
    total: int,
    data: bytes,
) -> tuple[int, bool]:
    """Append one part. Returns (bytes received so far, complete)."""
    if not _UPLOAD_ID.fullmatch(upload_id) or offset < 0 or total < 0:
        raise UploadError(t("The upload request is not valid."))
    if total == 0:
        raise UploadError(t("The file is empty."))
    if total > MAX_UPLOAD_BYTES:
        raise UploadError(t("The file is larger than 2 GB."), 413)
    if not data or len(data) > MAX_PART_BYTES or offset + len(data) > total:
        raise UploadError(t("The upload request is not valid."))
    source_url = f"{feeds.UPLOAD_PREFIX}{upload_id}"
    done = select(Episode.id).where(Episode.station_id == station.id, Episode.guid == source_url)
    if db.scalar(done) is not None:
        # The answer to the last part got lost and the browser sent it again.
        return total, True

    settings = get_settings()
    part = settings.tmp_dir / f"{upload_id}.part"
    received = part.stat().st_size if part.exists() else 0
    if offset != received:
        raise UploadError(t("The upload was interrupted."), 409, received)
    # At the start the whole file must fit, plus its MP3; old episodes can make room (ADR 0033).
    needed = 2 * total if offset == 0 else total - offset
    if not feeds.make_room(needed, station.id, utcnow()):
        raise UploadError(t("There is not enough storage for this file."), 507)
    with part.open("ab") as handle:
        handle.write(data)
    received += len(data)
    if received < total:
        return received, False

    target = feeds.upload_path(station.id, source_url, settings)
    target.parent.mkdir(parents=True, exist_ok=True)
    os.replace(part, target)
    db.add(
        Episode(
            station_id=station.id,
            guid=source_url,
            title=_title(filename),
            source_url=source_url,
            status="pending",
        )
    )
    try:
        db.commit()
    except Exception:
        target.unlink(missing_ok=True)
        raise
    return received, True
