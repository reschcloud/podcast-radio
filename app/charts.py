# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2

"""Geometry of the small charts on Settings (ADR 0027), drawn as SVG by ``_charts.html``.

No script and no style attribute, so the charts work under the strict CSP. One measure
per chart. Every point has a hit target with a ``<title>`` as tooltip.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from zoneinfo import ZoneInfo

W, H = 600, 150  # viewBox
LEFT, RIGHT, TOP, BOTTOM = 56, 20, 10, 28  # plot margins (room for axis labels)


@dataclass
class Chart:
    title: str
    unit: str
    summary: str = ""
    empty: bool = True
    path: str = ""
    area: str = ""
    hits: list[tuple[float, float, str]] = field(default_factory=list)
    yticks: list[tuple[float, str]] = field(default_factory=list)
    xticks: list[tuple[float, str]] = field(default_factory=list)
    base: float = H - BOTTOM
    left: int = LEFT
    right: int = W - RIGHT
    width: int = W
    height: int = H


def nice_max(value: float) -> float:
    """A round upper end of the axis at or above ``value``."""
    if value <= 0:
        return 1.0
    exp = 10 ** math.floor(math.log10(value))
    for step in (1, 2, 2.5, 5, 10):
        if value <= step * exp:
            return step * exp
    return 10 * exp


def _x(ts: float, start: float, end: float) -> float:
    return LEFT + (ts - start) / (end - start) * (W - LEFT - RIGHT)


def _y(value: float, top: float) -> float:
    return TOP + (1 - value / top) * (H - TOP - BOTTOM)


def _offset(zone: ZoneInfo, ts: int) -> int:
    value = datetime.fromtimestamp(ts, zone).utcoffset()
    return int(value.total_seconds()) if value else 0


def _xticks(start: int, end: int, span: str, zone: ZoneInfo) -> list[tuple[float, str]]:
    step = 6 * 3600 if span == "24h" else 7 * 86400
    offset = _offset(zone, start)
    first = ((start + offset) // step + 1) * step - offset
    fmt = "%H:%M" if span == "24h" else "%d.%m."
    return [
        (_x(t, start, end), datetime.fromtimestamp(t, zone).strftime(fmt))
        for t in range(first, end, step)
    ]


def _yticks(top: float, fmt: Callable[[float], str]) -> list[tuple[float, str]]:
    return [(_y(v, top), fmt(v)) for v in (0, top / 2, top)]


def when_label(span: str, zone: ZoneInfo) -> Callable[[int], str]:
    fmt = "%H:%M" if span == "24h" else "%d.%m. %H:%M"
    return lambda t: datetime.fromtimestamp(t, zone).strftime(fmt)


def line(
    title: str,
    unit: str,
    points: Sequence[tuple[int, float | None]],
    start: int,
    end: int,
    step: int,
    span: str,
    fmt: Callable[[float], str],
    zone: ZoneInfo,
    top: float | None = None,
) -> Chart:
    """A line through ``points`` (time, value); a gap longer than 2 steps breaks it."""
    chart = Chart(title, unit)
    pts = [(t, v) for t, v in points if v is not None]
    if not pts:
        return chart
    top = top or nice_max(max(v for _, v in pts) * 1.1)
    chart.empty = False
    segments: list[list[tuple[float, float]]] = []
    last = None
    when = when_label(span, zone)
    for t, v in pts:
        xy = (_x(t + step / 2, start, end), _y(min(v, top), top))
        if last is None or t - last > 2 * step:
            segments.append([])
        segments[-1].append(xy)
        last = t
        chart.hits.append((xy[0], xy[1], f"{when(t)}: {fmt(v)}"))
    chart.path = " ".join("M" + " L".join(f"{x:.1f},{y:.1f}" for x, y in seg) for seg in segments)
    chart.area = " ".join(
        f"M{seg[0][0]:.1f},{chart.base:.1f} L"
        + " L".join(f"{x:.1f},{y:.1f}" for x, y in seg)
        + f" L{seg[-1][0]:.1f},{chart.base:.1f} Z"
        for seg in segments
    )
    chart.yticks = _yticks(top, fmt)
    chart.xticks = _xticks(start, end, span, zone)
    return chart


def usage(used: float | None, total: float | None) -> dict | None:
    """A usage bar: share 0..1 and the width of the filled part in percent."""
    if used is None or not total:
        return None
    share = max(0.0, min(1.0, used / total))
    return {"share": share, "pct": round(share * 100), "width": round(share * 100, 2)}
