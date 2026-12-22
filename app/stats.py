# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

"""System performance samples and their summary for Settings (ADR 0027).

The worker samples CPU, load, memory, temperature and storage every 5 minutes into the
``stats`` table. Rows older than 31 days are deleted once an hour.
"""

from __future__ import annotations

import logging
import os
import shutil
import time
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import delete, select

from . import activity
from .config import get_settings
from .db import SessionLocal
from .models import Stat

log = logging.getLogger(__name__)

SAMPLE_S = 300
KEEP_DAYS = 31  # one more than the charts show: the first day is complete
RANGES = {"24h": (86400, 3600, SAMPLE_S), "30d": (30 * 86400, 86400, 3600)}
# range -> (length, bucket of the labels, step of the samples), in seconds


def _cpu_times(proc: str = "/proc/stat") -> tuple[int, int] | None:
    """(busy, total) jiffies of all CPUs since boot."""
    try:
        with open(proc, encoding="utf-8") as handle:
            parts = [int(x) for x in handle.readline().split()[1:]]
    except (OSError, ValueError):
        return None
    if len(parts) < 4:
        return None
    idle = parts[3] + (parts[4] if len(parts) > 4 else 0)  # idle + iowait
    return sum(parts) - idle, sum(parts)


@dataclass
class Sampler:
    """Writes one row of system figures every 5 minutes."""

    _cpu: tuple[int, int] | None = None
    _last_bucket: int | None = None
    _last_prune: float = 0.0

    def sample(self, now: float | None = None) -> dict:
        now = time.time() if now is None else now
        cpu = _cpu_times()
        cpu_pct = None
        if cpu and self._cpu and cpu[1] > self._cpu[1] and cpu[0] >= self._cpu[0]:
            cpu_pct = round(100 * (cpu[0] - self._cpu[0]) / (cpu[1] - self._cpu[1]), 1)
        self._cpu = cpu
        memory = activity.memory_usage()
        mem_pct = round(100 * memory[0] / memory[1], 1) if memory and memory[1] > 0 else None
        disk_pct = None
        try:
            usage = shutil.disk_usage(get_settings().data_dir)
            if usage.total:
                disk_pct = round(100 * usage.used / usage.total, 1)
        except OSError:
            disk_pct = None
        try:
            load = round(os.getloadavg()[0], 2)
        except (OSError, AttributeError):
            load = None
        return {
            "ts": int(now // SAMPLE_S * SAMPLE_S),
            "cpu_pct": cpu_pct,
            "load": load,
            "mem_pct": mem_pct,
            "temp_c": activity.temperature_c(),
            "disk_pct": disk_pct,
        }

    def maybe_sample(self, now: float | None = None) -> dict | None:
        """Sample once per 5-minute bucket; never raises."""
        now = time.time() if now is None else now
        bucket = int(now // SAMPLE_S)
        if self._last_bucket == bucket:
            return None
        self._last_bucket = bucket
        try:
            with SessionLocal() as db:
                row = self.sample(now=now)
                if row["cpu_pct"] is not None:
                    db.merge(Stat(**row))
                if now - self._last_prune >= 3600:
                    self.prune(db, now=now)
                    self._last_prune = now
                db.commit()
            return row
        except Exception:  # noqa: BLE001
            log.exception("system sample failed")
            return None

    def prune(self, db, now: float | None = None) -> None:
        cutoff = int((time.time() if now is None else now) - KEEP_DAYS * 86400)
        db.execute(delete(Stat).where(Stat.ts < cutoff))


sampler = Sampler()


def summary(span: str, now: float | None = None) -> dict:
    """The figures of ``span`` ("24h" or "30d") grouped for the charts."""
    length, bucket, step = RANGES.get(span, RANGES["24h"])
    now = time.time() if now is None else now
    end = (int(now) // bucket + 1) * bucket
    start = end - length
    zone = get_settings().zone
    local = datetime.fromtimestamp(now, zone)
    offset = int((local.utcoffset() or timedelta()).total_seconds())
    with SessionLocal() as db:
        rows = db.scalars(
            select(Stat).where(Stat.ts >= start, Stat.ts < end).order_by(Stat.ts)
        ).all()
        latest_cpu = db.scalar(
            select(Stat.cpu_pct).where(Stat.cpu_pct.is_not(None)).order_by(Stat.ts.desc()).limit(1)
        )
    columns = ("cpu_pct", "mem_pct", "temp_c", "disk_pct")
    grouped: dict[str, dict[int, list[float]]] = {column: {} for column in columns}
    for row in rows:
        key = ((int(row.ts) + offset) // step) * step - offset
        for column in columns:
            value = getattr(row, column)
            if value is not None:
                grouped[column].setdefault(key, []).append(float(value))

    def lines(column: str) -> list[tuple[int, float | None]]:
        return [
            (key, round(sum(values) / len(values), 1))
            for key, values in sorted(grouped[column].items())
        ]

    cpu_values = [v for vals in grouped["cpu_pct"].values() for v in vals]
    mem_values = [v for vals in grouped["mem_pct"].values() for v in vals]
    temp_values = [v for vals in grouped["temp_c"].values() for v in vals]
    disk_values = [v for vals in grouped["disk_pct"].values() for v in vals]
    return {
        "span": span,
        "start": start,
        "end": end,
        "bucket": bucket,
        "step": step,
        "cpu": lines("cpu_pct"),
        "mem": lines("mem_pct"),
        "temp": lines("temp_c"),
        "disk": lines("disk_pct"),
        "total": {
            "samples": len(rows),
            "cpu_avg": round(sum(cpu_values) / len(cpu_values), 1) if cpu_values else None,
            "mem_avg": round(sum(mem_values) / len(mem_values), 1) if mem_values else None,
            "temp_max": round(max(temp_values), 1) if temp_values else None,
            "disk_avg": round(sum(disk_values) / len(disk_values), 1) if disk_values else None,
        },
        "latest_cpu": round(latest_cpu, 1) if latest_cpu is not None else None,
    }
