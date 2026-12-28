# SPDX-License-Identifier: GPL-3.0-only
"""Pictures for the iPod's screen: fetched once, scaled once, and kept as the
RGB565 rows the iPod draws, in memory and on disk."""

import asyncio
import colorsys
import hashlib
import io
import logging
from collections import OrderedDict
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

from .protocol_ids import ArtSize

log = logging.getLogger("ipodlink.art")
EDGE = {ArtSize.COVER: 128, ArtSize.ROW: 55}  # what Apple's screens draw
MEMORY, DISK = 96, 1200
MAX_BYTES = 12 * 1024 * 1024


def pixel_bytes(edge):
    """Apple's pictures have an even number of pixels in memory for each row."""
    return (edge + edge % 2) * edge * 2


def rgb565(image):
    """Low byte first, row after row, with a light ordered dither."""
    import numpy as np

    pixels = np.asarray(image.convert("RGB"), dtype=np.int16)
    bayer = np.array([[0, 8, 2, 10], [12, 4, 14, 6], [3, 11, 1, 9], [15, 7, 13, 5]], np.int16)
    tiled = np.tile(bayer, (image.height // 4 + 1, image.width // 4 + 1))
    noise = tiled[: image.height, : image.width]
    red = np.minimum(pixels[..., 0] + noise // 2, 255) >> 3
    green = np.minimum(pixels[..., 1] + noise // 4, 255) >> 2
    blue = np.minimum(pixels[..., 2] + noise // 2, 255) >> 3
    packed = (red << 11 | green << 5 | blue).astype("<u2")
    return np.pad(packed, ((0, 0), (0, image.width % 2))).tobytes()


def square(data, edge):
    with Image.open(io.BytesIO(data)) as image:
        image.draft("RGB", (edge * 2, edge * 2))
        return ImageOps.fit(image.convert("RGB"), (edge, edge), Image.LANCZOS)


def _font(size):
    for name in ("DejaVuSans-Bold.ttf", "LiberationSans-Bold.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size)


def server_card(name, kind, edge=240):
    """A server's own cover: a calm gradient that stays the same for the
    same name, its initial and what it is."""
    hue = int(hashlib.sha256(name.encode()).hexdigest()[:4], 16) / 65535
    top = [int(255 * c) for c in colorsys.hsv_to_rgb(hue, 0.42, 0.78)]
    bottom = [int(255 * c) for c in colorsys.hsv_to_rgb((hue + 0.04) % 1, 0.62, 0.30)]
    mask = Image.linear_gradient("L").resize((edge, edge))
    image = Image.composite(Image.new("RGB", (edge, edge), tuple(bottom)),
                            Image.new("RGB", (edge, edge), tuple(top)), mask)
    draw = ImageDraw.Draw(image, "RGBA")
    draw.rectangle((0, 0, edge - 1, edge - 1), outline=(255, 255, 255, 70), width=2)
    initial = next((c for c in name if c.isalnum()), name[:1] or "?").upper()
    middle = edge // 2
    draw.text((middle, middle - 14), initial, font=_font(118), anchor="mm", fill="white")
    draw.text((middle, edge - 30), kind, font=_font(20), anchor="mm", fill=(255, 255, 255, 205))
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


class Artwork:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.memory = OrderedDict()
        self.running = {}
        self.stored = 0

    async def get(self, art, size):
        """The pixels, or None when the picture cannot be had."""
        name = self._name(art, size)
        if name in self.memory:
            self.memory.move_to_end(name)
            return self.memory[name]
        if name not in self.running:
            self.running[name] = asyncio.create_task(self._load(art, size, name))
        try:
            return await asyncio.shield(self.running[name])
        finally:
            self.running.pop(name, None)

    @staticmethod
    def _name(art, size):
        return hashlib.sha256(f"{art.key}|{int(size)}".encode()).hexdigest()[:40]

    def _scale(self, art, data):
        """All sizes at once: a list of albums and Cover Flow show the same
        pictures, and the download is what takes long."""
        made = {}
        for size, edge in EDGE.items():
            made[size] = rgb565(square(data, edge))
            (self.directory / self._name(art, size)).write_bytes(made[size])
        return made

    async def _load(self, art, size, name):
        try:
            pixels = await asyncio.to_thread((self.directory / name).read_bytes)
            if len(pixels) == pixel_bytes(EDGE[ArtSize(size)]):
                return self._keep(name, pixels)
        except FileNotFoundError:
            pass
        try:
            data = await asyncio.wait_for(art.load(), 20)
            if not data or len(data) > MAX_BYTES:
                return None
            pixels = (await asyncio.to_thread(self._scale, art, data))[ArtSize(size)]
        except Exception as error:  # a picture is never worth an error screen
            log.info("no picture for %s: %s", art.key, type(error).__name__)
            return None
        self.stored += 1
        if self.stored % 50 == 1:
            await asyncio.to_thread(self._trim)
        return self._keep(name, pixels)

    def _keep(self, name, pixels):
        self.memory[name] = pixels
        while len(self.memory) > MEMORY:
            self.memory.popitem(last=False)
        return pixels

    def _trim(self):
        files = sorted(self.directory.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True)
        for path in files[DISK:]:
            path.unlink(missing_ok=True)
