# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

"""Live activity for the top bar: running download, outgoing streams, system load.

The state lives in this process only (one Uvicorn worker, see AGENTS.md). Nothing here
touches the database.
"""

from __future__ import annotations

import os
import threading
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

# CPU load (1-minute load average per core) or memory use at or above this is "busy".
BUSY_PERCENT = 90

_lock = threading.Lock()
_download: dict | None = None
_streams: Counter[str] = Counter()


# ------------------------------------------------------------------ downloads
def download_started(episode_id: int, episode: str, station: str) -> None:
    global _download
    with _lock:
        _download = {
            "episode_id": episode_id,
            "episode": episode,
            "station": station,
            "received": 0,
            "total": 0,
            "phase": "download",
        }


def download_progress(received: int, total: int) -> None:
    with _lock:
        if _download is not None:
            _download["received"] = received
            _download["total"] = total


def download_phase(phase: str) -> None:
    with _lock:
        if _download is not None:
            _download["phase"] = phase


def download_finished() -> None:
    global _download
    with _lock:
        _download = None


def current_download() -> dict | None:
    with _lock:
        return dict(_download) if _download is not None else None


# ------------------------------------------------------------------ streams
def stream_started(station: str) -> None:
    with _lock:
        _streams[station] += 1


def stream_ended(station: str) -> None:
    with _lock:
        _streams[station] -= 1
        if _streams[station] <= 0:
            del _streams[station]


def active_streams() -> int:
    with _lock:
        return sum(_streams.values())


def streams_by_station() -> list[tuple[str, int]]:
    with _lock:
        return sorted(_streams.items(), key=lambda item: (-item[1], item[0].lower()))


# ------------------------------------------------------------------ system load
@dataclass(frozen=True)
class SystemLoad:
    cpu_percent: int | None
    memory_percent: int | None

    @property
    def cpu_busy(self) -> bool:
        return self.cpu_percent is not None and self.cpu_percent >= BUSY_PERCENT

    @property
    def memory_busy(self) -> bool:
        return self.memory_percent is not None and self.memory_percent >= BUSY_PERCENT

    @property
    def busy(self) -> bool:
        return self.cpu_busy or self.memory_busy


def _read(path: Path) -> str | None:
    try:
        return path.read_text().strip()
    except OSError:
        return None


def _cpu_percent() -> int | None:
    try:
        load = os.getloadavg()[0]
    except (OSError, AttributeError):
        return None
    cpus = os.cpu_count() or 1
    return round(load / cpus * 100)


def _memory_percent(
    cgroup: Path = Path("/sys/fs/cgroup"), meminfo: Path = Path("/proc/meminfo")
) -> int | None:
    # In the container, the cgroup limit (mem_limit in compose.yaml) is what runs out.
    limit = _read(cgroup / "memory.max")
    current = _read(cgroup / "memory.current")
    if limit and current and limit.isdigit() and current.isdigit() and int(limit) > 0:
        used = int(current)
        stat = _read(cgroup / "memory.stat") or ""
        for line in stat.splitlines():
            # The page cache can be dropped at any time; do not count it as used.
            key, _, value = line.partition(" ")
            if key == "inactive_file" and value.isdigit():
                used = max(0, used - int(value))
        return min(100, round(used / int(limit) * 100))
    text = _read(meminfo)
    if not text:
        return None
    values: dict[str, int] = {}
    for line in text.splitlines():
        key, _, rest = line.partition(":")
        number = rest.strip().split(" ")[0]
        if number.isdigit():
            values[key] = int(number)
    total = values.get("MemTotal", 0)
    available = values.get("MemAvailable")
    if total <= 0 or available is None:
        return None
    return round((total - available) / total * 100)


def system_load() -> SystemLoad:
    return SystemLoad(cpu_percent=_cpu_percent(), memory_percent=_memory_percent())
