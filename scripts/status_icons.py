#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Draws the symbols for the status bar and writes them as coverage masks to
ipod/extensions/wireless/status_icons.h. As tall as Apple's battery there."""

import sys
from pathlib import Path

from PIL import Image, ImageDraw

HEIGHT, FINE = 13, 16
FAINT = 0.3  # the arcs of a signal that is not there


def canvas(width):
    picture = Image.new("L", (width * FINE, HEIGHT * FINE), 0)
    return picture, ImageDraw.Draw(picture)


def line(draw, points, thick, ink=255):
    points = [(x * FINE, y * FINE) for x, y in points]
    draw.line(points, ink, round(thick * FINE), "curve")
    half = thick * FINE / 2
    for x, y in points:
        draw.ellipse((x - half, y - half, x + half, y + half), ink)


def wifi(arcs):
    """A dot and two arcs over it, of which `arcs` are full."""
    picture, draw = canvas(15)
    x, y = 7.5 * FINE, 11.3 * FINE
    for ring, (inner, outer) in reversed(list(enumerate(((0, 2.9), (4.4, 6.5), (8.0, 10.1))))):
        ink = 255 if ring <= arcs else round(255 * FAINT)
        box = [x - outer * FINE, y - outer * FINE, x + outer * FINE, y + outer * FINE]
        draw.pieslice(box, 225, 315, ink)
        if inner:
            hole = (inner) * FINE
            draw.pieslice([x - hole, y - hole, x + hole, y + hole], 0, 360, 0)
    return picture, 15


def bluetooth():
    picture, draw = canvas(8)
    top, bottom = 1.0, 12.0
    line(draw, [(0.9, 3.7), (6.9, 9.3), (3.9, bottom), (3.9, top), (6.9, 3.7), (0.9, 9.3)], 1.3)
    return picture, 8


def ethernet():
    """What a Mac shows for a cable: dots between two angle brackets."""
    picture, draw = canvas(17)
    y = 6.5
    line(draw, [(4.2, y - 3.9), (1.0, y), (4.2, y + 3.9)], 1.5)
    line(draw, [(12.8, y - 3.9), (16.0, y), (12.8, y + 3.9)], 1.5)
    for x in (5.5, 8.5, 11.5):
        draw.ellipse(((x - 1.15) * FINE, (y - 1.15) * FINE, (x + 1.15) * FINE, (y + 1.15) * FINE), 255)
    return picture, 17


def main():
    root = Path(__file__).resolve().parents[1]
    icons = {"wifi_weak": wifi(0), "wifi_good": wifi(1), "wifi_strong": wifi(2),
             "ethernet": ethernet(), "bluetooth": bluetooth()}
    lines = ["/* SPDX-License-Identifier: GPL-3.0-only */", "/* Written by scripts/status_icons.py: coverage, row after row. */",
             "#ifndef STATUS_ICONS_H", "#define STATUS_ICONS_H", "#include <stdint.h>", "", f"enum {{ ICON_HEIGHT = {HEIGHT} }};"]
    pictures = []
    for name, (picture, width) in icons.items():
        small = picture.resize((width, HEIGHT), Image.BOX)
        pictures.append(small)
        rows = [small.crop((0, y, width, y + 1)).tobytes() for y in range(HEIGHT)]
        lines += ["", f"static const uint8_t icon_{name}[ICON_HEIGHT * {width}] = {{"]
        lines += ["    " + " ".join(f"{value}," for value in row) for row in rows] + ["};"]
    text = "\n".join([*lines, "", "#endif", ""])
    (root / "ipod/extensions/wireless/status_icons.h").write_text(text, encoding="utf-8", newline="\n")
    if len(sys.argv) > 1:
        sheet = Image.new("L", (sum(p.width + 6 for p in pictures) + 6, HEIGHT + 8), 0)
        x = 6
        for picture in pictures:
            sheet.paste(picture, (x, 4))
            x += picture.width + 6
        sheet.save(sys.argv[1])


if __name__ == "__main__":
    main()
