# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

"""Live activity for the top bar: running download, outgoing streams, system load.

The state lives in this process only (one Uvicorn worker, see AGENTS.md). Nothing here
touches the database.
"""

from __future__ import annotations

import os
import threading
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

# CPU load (1-minute load average per core) or memory use at or above this is "busy".
BUSY_PERCENT = 90
# Download rate is averaged over this window; older samples are dropped.
RATE_WINDOW_SECONDS = 3.0
# Without new bytes for this long, the shown rate drops to zero.
RATE_STALE_SECONDS = 5.0

_lock = threading.Lock()
_download: dict | None = None
_streams: Counter[str] = Counter()
# Feed reads that run now: station ID -> episodes found so far (None = no answer yet).
_feeds: dict[int, int | None] = {}


# ------------------------------------------------------------------ feed reads
def feed_started(station_id: int) -> None:
    with _lock:
        _feeds[station_id] = None


def feed_progress(station_id: int, episodes: int) -> None:
    with _lock:
        if station_id in _feeds:
            _feeds[station_id] = episodes


def feed_finished(station_id: int) -> None:
    with _lock:
        _feeds.pop(station_id, None)


def feed_read(station_id: int) -> tuple[bool, int | None]:
    """(running, episodes found so far) for the feed of a station."""
    with _lock:
        return station_id in _feeds, _feeds.get(station_id)


# ------------------------------------------------------------------ downloads
def download_started(episode_id: int, episode: str, station: str) -> None:
    global _download
    now = time.monotonic()
    with _lock:
        _download = {
            "episode_id": episode_id,
            "episode": episode,
            "station": station,
            "received": 0,
            "total": 0,
            "phase": "download",
            "_samples": [(now, 0)],
        }


def transcode_started(episode_id: int, episode: str, station: str) -> None:
    """A local re-encode of a ready episode (no incoming download traffic)."""
    global _download
    with _lock:
        _download = {
            "episode_id": episode_id,
            "episode": episode,
            "station": station,
            "received": 0,
            "total": 0,
            "phase": "transcode",
            "_samples": [],
        }


def download_progress(received: int, total: int) -> None:
    now = time.monotonic()
    with _lock:
        if _download is not None:
            _download["received"] = received
            _download["total"] = total
            samples = _download["_samples"]
            if samples and now <= samples[-1][0]:
                samples[-1] = (now, received)
            else:
                samples.append((now, received))
            cutoff = now - 2 * RATE_WINDOW_SECONDS
            while len(samples) > 2 and samples[0][0] < cutoff:
                samples.pop(0)


def download_phase(phase: str) -> None:
    with _lock:
        if _download is not None:
            _download["phase"] = phase
            if phase != "download":
                _download["_samples"] = []


def download_finished() -> None:
    global _download
    with _lock:
        _download = None


def _rate_bps(samples: list[tuple[float, int]], now: float) -> float:
    if len(samples) < 2:
        return 0.0
    if now - samples[-1][0] > RATE_STALE_SECONDS:
        return 0.0
    cutoff = now - RATE_WINDOW_SECONDS
    recent = [sample for sample in samples if sample[0] >= cutoff]
    if len(recent) < 2:
        recent = samples[-2:]
    (first_time, first_bytes), (last_time, last_bytes) = recent[0], recent[-1]
    if last_time <= first_time:
        return 0.0
    return max(0.0, (last_bytes - first_bytes) / (last_time - first_time))


def current_download() -> dict | None:
    with _lock:
        if _download is None:
            return None
        data = {key: value for key, value in _download.items() if not key.startswith("_")}
        samples = list(_download["_samples"])
    if data["phase"] == "download":
        data["rate_bps"] = _rate_bps(samples, time.monotonic())
    else:
        data["rate_bps"] = 0.0
    return data


def transcoding_count() -> int:
    with _lock:
        return 1 if _download is not None and _download["phase"] == "transcode" else 0


# ------------------------------------------------------------------ streams
def stream_started(station: str) -> None:
    with _lock:
        _streams[station] += 1


def stream_ended(station: str) -> None:
    with _lock:
        _streams[station] -= 1
        if _streams[station] <= 0:
            del _streams[station]


# Stations with listeners: station ID -> [listeners, listening since, last listener left at].
_listening: dict[int, list] = {}
# A listener who comes back within this time (reconnect) continues the old session.
LISTENING_GAP_SECONDS = 60.0


def listener_joined(station_id: int) -> None:
    now = time.monotonic()
    with _lock:
        entry = _listening.get(station_id)
        if entry is None or (entry[0] == 0 and now - entry[2] > LISTENING_GAP_SECONDS):
            entry = _listening[station_id] = [0, now, now]
        entry[0] += 1


def listener_left(station_id: int) -> None:
    with _lock:
        entry = _listening.get(station_id)
        if entry is not None:
            entry[0] = max(0, entry[0] - 1)
            entry[2] = time.monotonic()


def stations_heard_for(seconds: float) -> list[int]:
    """Stations that somebody hears now, for at least this long."""
    now = time.monotonic()
    with _lock:
        return sorted(
            station_id
            for station_id, (count, since, _) in _listening.items()
            if count > 0 and now - since >= seconds
        )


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
    temperature_c: float | None = None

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


def memory_usage(
    cgroup: Path = Path("/sys/fs/cgroup"), meminfo: Path = Path("/proc/meminfo")
) -> tuple[int, int] | None:
    """(used, total) bytes of RAM; the cgroup limit applies inside the container."""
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
        total = int(limit)
        return min(used, total), total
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
    # /proc/meminfo reports kibibytes; the rest of the app works in bytes.
    return max(0, total - available) * 1024, total * 1024


def _memory_percent(
    cgroup: Path = Path("/sys/fs/cgroup"), meminfo: Path = Path("/proc/meminfo")
) -> int | None:
    usage = memory_usage(cgroup, meminfo)
    if usage is None or usage[1] <= 0:
        return None
    return min(100, round(usage[0] / usage[1] * 100))


def _temperature_c(
    thermal: Path = Path("/sys/class/thermal"),
    hwmon: Path = Path("/sys/class/hwmon"),
) -> float | None:
    readings: list[float] = []
    for root, pattern in ((thermal, "thermal_zone*/temp"), (hwmon, "hwmon*/temp*_input")):
        try:
            paths = sorted(root.glob(pattern))
        except OSError:
            paths = []
        for path in paths:
            raw = _read(path)
            if not raw:
                continue
            try:
                value = float(raw)
            except ValueError:
                continue
            if abs(value) > 200:
                value /= 1000
            if -40 <= value <= 150:
                readings.append(value)
        if readings:
            break
    if not readings:
        return None
    return round(max(readings), 1)


def temperature_c() -> float | None:
    return _temperature_c()


def system_load() -> SystemLoad:
    return SystemLoad(
        cpu_percent=_cpu_percent(),
        memory_percent=_memory_percent(),
        temperature_c=_temperature_c(),
    )
