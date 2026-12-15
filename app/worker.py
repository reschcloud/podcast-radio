# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

"""Single background worker thread for feed refresh, downloads and update check.

The app must run with exactly one Uvicorn worker process; all scheduling lives in this
thread so nothing is duplicated.
"""

from __future__ import annotations

import logging
import threading
from datetime import timedelta

from sqlalchemy import select

from . import appsettings, feeds, updatecheck
from .config import Settings, get_settings
from .db import SessionLocal
from .models import Episode, Station, utcnow
from .playback import as_utc

log = logging.getLogger(__name__)


class Worker:
    def __init__(self) -> None:
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def start(self) -> None:
        settings = get_settings()
        if not settings.worker_enabled:
            log.info("background worker disabled by configuration")
            return
        if self.running:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="podcast-radio-worker", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=5)
        self._thread = None

    def wake(self) -> None:
        self._wake.set()

    def _run(self) -> None:
        settings = get_settings()
        feeds.cleanup_temp(settings)
        self._recover_stuck_downloads()
        try:
            feeds.enforce_episode_limits()
        except Exception:
            log.exception("applying the episode limit at startup failed")
        while not self._stop.is_set():
            try:
                self._tick(settings)
            except Exception:
                log.exception("background worker tick failed")
            self._wake.wait(settings.worker_interval_seconds)
            self._wake.clear()

    def _recover_stuck_downloads(self) -> None:
        with SessionLocal() as db:
            stuck = list(db.scalars(select(Episode).where(Episode.status == "downloading")))
            for episode in stuck:
                episode.status = "pending"
            if stuck:
                db.commit()
                log.info("reset %d interrupted download(s)", len(stuck))

    def _tick(self, settings: Settings) -> None:
        now = utcnow()
        due: list[int] = []
        with SessionLocal() as db:
            refresh_minutes = max(
                1, appsettings.get_int(db, "refresh_minutes", settings.refresh_minutes)
            )
            stations = db.scalars(
                select(Station).where(Station.enabled.is_(True), Station.is_mix.is_(False))
            ).all()
            for station in stations:
                last = as_utc(station.last_refresh_at)
                if last is None or now - last >= timedelta(minutes=refresh_minutes):
                    due.append(station.id)
        for station_id in due:
            try:
                feeds.refresh_station(station_id)
            except Exception as exc:
                log.info("refresh of station %s failed: %s", station_id, exc)
        info = feeds.storage_info(settings)
        if info.low:
            log.warning(
                "storage monitoring: %d MB and %.1f%% free in %s; downloads paused",
                info.free_mb,
                info.free_percent,
                settings.data_dir,
            )
        feeds.process_pending(settings, limit=3)
        updatecheck.check_for_update()


worker = Worker()
