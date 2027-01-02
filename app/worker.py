# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

"""Single background worker thread for feed refresh, downloads and update check.

The app must run with exactly one Uvicorn worker process; all scheduling lives in this
thread so nothing is duplicated.
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import timedelta

from sqlalchemy import select

from . import appsettings, events, feeds, notify, stats, streamcache, updatecheck, uploads
from .config import Settings, get_settings
from .db import SessionLocal
from .models import Episode, Station, utcnow
from .playback import as_utc

log = logging.getLogger(__name__)

# /healthz reports an error when the worker made no progress for this long. Downloads,
# feed reads and transcoding report progress continuously (feeds.touch).
STALE_AFTER_SECONDS = 15 * 60
# A background error is over after this many good ticks in a row.
GOOD_TICKS = 10
CLEAN_UP_SECONDS = 3600.0


class Worker:
    def __init__(self) -> None:
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._good_ticks = GOOD_TICKS
        self._clean_up_at = 0.0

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

    @property
    def healthy(self) -> bool:
        """True when the worker thread runs and made progress recently."""
        return self.running and feeds.seconds_since_activity() < STALE_AFTER_SECONDS

    def _run(self) -> None:
        settings = get_settings()
        feeds.touch()
        while not self._stop.is_set():
            try:
                self._startup(settings)
                break
            except Exception:
                log.exception("background worker start failed; trying again in 60 s")
                self._stop.wait(60)
        while not self._stop.is_set():
            try:
                self._tick(settings)
                self._tick_ok()
            except Exception as exc:
                log.exception("background worker tick failed")
                try:
                    self._tick_failed(exc)
                except Exception:
                    log.exception("reporting the background error failed")
            feeds.touch()
            self._wake.wait(settings.worker_interval_seconds)
            self._wake.clear()

    def _tick_ok(self) -> None:
        self._good_ticks = min(GOOD_TICKS, self._good_ticks + 1)
        if self._good_ticks == GOOD_TICKS:
            notify.condition_ended("worker")

    def _tick_failed(self, exc: Exception) -> None:
        """Report an error once until the work runs again, not on every tick."""
        if self._good_ticks >= GOOD_TICKS:
            events.record(
                "worker_error",
                "error",
                message=f"{type(exc).__name__}: {str(exc)[:250]}",
            )
        self._good_ticks = 0
        notify.condition_started(
            "worker",
            f"Background work failed ({type(exc).__name__}). See the container log.",
        )

    def _startup(self, settings: Settings) -> None:
        feeds.cleanup_temp(settings)
        self._recover_stuck_downloads()
        try:
            feeds.reconcile_media(settings)
        except Exception:
            log.exception("checking media files at startup failed")
        try:
            feeds.enforce_episode_limits()
        except Exception:
            log.exception("applying the episode limit at startup failed")

    def _recover_stuck_downloads(self) -> None:
        with SessionLocal() as db:
            stuck = list(db.scalars(select(Episode).where(Episode.status == "downloading")))
            for episode in stuck:
                episode.status = "pending"
            if stuck:
                db.commit()
                log.info("reset %d interrupted download(s)", len(stuck))

    def _tick(self, settings: Settings) -> None:
        stats.sampler.maybe_sample()
        now = utcnow()
        due: list[int] = []
        with SessionLocal() as db:
            refresh_minutes = max(
                1, appsettings.get_int(db, "refresh_minutes", settings.refresh_minutes)
            )
            stations = db.scalars(
                select(Station).where(
                    Station.enabled.is_(True), Station.is_mix.is_(False), Station.feed_url != ""
                )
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
        if time.monotonic() >= self._clean_up_at:
            self._clean_up_at = time.monotonic() + CLEAN_UP_SECONDS
            uploads.delete_stale_parts(settings.tmp_dir)
            uploads.delete_unusable(settings)
        feeds.log_storage_state(feeds.storage_info(settings), settings)
        try:
            # Before the normal downloads: somebody listens and waits for it.
            streamcache.run(settings)
        except Exception:
            log.exception("loading episodes for listeners failed")
        processed = feeds.process_pending(settings, limit=3)
        reencoded = feeds.process_reencode(settings, limit=1)
        if processed >= 3 or reencoded:
            # Continue with the next queued episode without waiting for the next tick.
            self._wake.set()
        updatecheck.check_for_update()


worker = Worker()
