#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Michael Resch
# SPDX-License-Identifier: EUPL-1.2
"""Draw the PNG app icons of the web app (ADR 0028).

    python3 scripts/app_icons.py

The icons are drawn from simple geometry with Pillow (no SVG renderer): a rounded accent
square with a white radio and cut-out speaker and dials. The script writes to
app/static/icons/. Pillow is a development tool, not a runtime dependency.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

ACCENT = (0xC9, 0x7A, 0x45)  # warm orange-brown accent, ADR 0007
WHITE = (255, 255, 255)
OUT = Path(__file__).resolve().parent.parent / "app" / "static" / "icons"
SUPER = 8  # draw this much larger, then scale down: smooth edges


def draw(size: int, rounded: bool, zoom: float = 1.0) -> Image.Image:
    """The icon at ``size`` px. ``rounded``: transparent corners like the favicon
    (purpose "any"); otherwise the accent fills the square (maskable and Apple icons,
    where the system cuts the shape)."""
    big = size * SUPER
    unit = big / 24
    img = Image.new("RGBA", (big, big), (0, 0, 0, 0) if rounded else (*ACCENT, 255))
    pen = ImageDraw.Draw(img)
    if rounded:
        pen.rounded_rectangle((0, 0, big - 1, big - 1), radius=round(5 * unit), fill=ACCENT)

    def at(x: float, y: float) -> tuple[float, float]:
        return (12 + (x - 12) * zoom) * unit, (12 + (y - 12) * zoom) * unit

    # Antenna behind the radio body, with round ends.
    width = max(1, round(1.15 * unit * zoom))
    start, end = at(7.2, 8.0), at(16.2, 3.4)
    pen.line([start, end], fill=WHITE, width=width)
    radius = width / 2
    pen.ellipse((end[0] - radius, end[1] - radius, end[0] + radius, end[1] + radius), fill=WHITE)

    # Radio body.
    x0, y0 = at(4.4, 8.4)
    x1, y1 = at(19.6, 18.6)
    pen.rounded_rectangle((x0, y0, x1, y1), radius=round(2.3 * unit * zoom), fill=WHITE)

    # Speaker: accent ring with a white cone.
    sx, sy = at(9.6, 13.6)
    pen.ellipse(
        (
            sx - 2.05 * unit * zoom,
            sy - 2.05 * unit * zoom,
            sx + 2.05 * unit * zoom,
            sy + 2.05 * unit * zoom,
        ),
        fill=ACCENT,
    )
    pen.ellipse(
        (
            sx - 0.75 * unit * zoom,
            sy - 0.75 * unit * zoom,
            sx + 0.75 * unit * zoom,
            sy + 0.75 * unit * zoom,
        ),
        fill=WHITE,
    )

    # Tuning slots on the right.
    for top, bottom, right in ((11.7, 12.9, 17.0), (14.9, 16.1, 16.0)):
        ax, ay = at(13.3, top)
        bx, by = at(right, bottom)
        pen.rounded_rectangle((ax, ay, bx, by), radius=round((by - ay) / 2), fill=ACCENT)

    small = img.resize((size, size), Image.Resampling.LANCZOS)
    return small if rounded else small.convert("RGB")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    draw(192, True).save(OUT / "icon-192.png", optimize=True)
    draw(512, True).save(OUT / "icon-512.png", optimize=True)
    # maskable: the system may cut up to a circle of 80 % of the side; the radio fits
    draw(512, False, zoom=0.82).save(OUT / "icon-maskable-512.png", optimize=True)
    draw(180, False, zoom=0.90).save(OUT / "apple-touch-icon.png", optimize=True)
    # lock screen and notification artwork: full square, high resolution
    draw(1024, False, zoom=0.92).save(OUT / "artwork-1024.png", optimize=True)
    draw(64, True).save(OUT / "favicon.ico", format="ICO", sizes=[(16, 16), (32, 32), (48, 48)])
    for path in sorted(OUT.iterdir()):
        if path.is_file():
            print(f"{path.relative_to(OUT.parent.parent.parent)} {path.stat().st_size} bytes")


if __name__ == "__main__":
    main()
