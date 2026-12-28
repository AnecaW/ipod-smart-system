#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Draws the extension's pictures from the Cupertino Icons font (MIT),
Mornye's icon and Spotify's.

The Settings icons are 78 x 121 masks with the bevel and reflection of
RepriseOS' own extensions/shared/settings_icon.py. The menu pictures are
119 x 119 tiles on a transparent ground.

    make_icons.py CupertinoIcons.ttf MORNYE_SOURCE_DIRECTORY ASSETS_DIRECTORY"""

import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

W, H, S = 78, 121, 8
SETTINGS = {
    "settings-wireless": 0xF89B,   # wifi
    "settings-bluetooth": 0xF116,  # bluetooth
    "settings-services": 0xF46C,   # music_note_2
    "settings-module": 0xF61B,     # cube_box
    "settings-phone": 0xF4B9,      # phone_fill
}


def glyph(font_path, code, size, box):
    """The glyph centred in a box of `box` pixels, as a coverage array."""
    font = ImageFont.truetype(str(font_path), size)
    image = Image.new("L", box)
    left, top, right, bottom = font.getbbox(chr(code))
    at = ((box[0] - right - left) // 2, (box[1] - bottom - top) // 2)
    ImageDraw.Draw(image).text(at, chr(code), font=font, fill=255)
    return image


def settings_icon(shape):
    """`shape` has the width of the icon and 63 of its rows, eight times as large."""
    mask = Image.new("L", (W * S, H * S))
    mask.paste(shape, (0, 12 * S))
    m = np.asarray(mask, dtype=np.int64)
    lower = np.zeros_like(m)
    lower[:-4] = m[4:]
    upper = np.zeros_like(m)
    upper[4:] = m[:-4]
    y = np.arange(H * S) // S
    face = np.minimum(235, np.round(229 - (y - 12) * 1.4)).astype(np.int64)[:, None]
    edge = 28 * (255 - lower) // 255
    shade = m * (face - edge) + (255 - m) * (upper * 44) // 255
    shade[75 * S :] = 0
    small = shade.reshape(H, S, W, S).sum(axis=(1, 3))
    pixels = np.round(small / (255 * S * S)).astype(np.int64)
    for row in range(85, H):
        opacity = 0.42 * ((128 - row - 0.5) / 40) ** 1.5
        pixels[row] = np.round(pixels[154 - row] * opacity)
    return Image.fromarray(np.clip(pixels, 0, 255).astype(np.uint8), "L")


def tile(picture, size=96):
    """A rounded picture with a thin edge, a soft reflection and nothing around."""
    big = size * 4
    rounded = Image.new("L", (big, big))
    ImageDraw.Draw(rounded).rounded_rectangle((0, 0, big - 1, big - 1), big // 5, fill=255)
    rounded = rounded.resize((size, size), Image.LANCZOS)
    face = picture.convert("RGBA").resize((size, size), Image.LANCZOS)
    out = Image.new("RGBA", (119, 119))
    at = ((119 - size) // 2, 4)
    out.paste(face, at, rounded)
    fade = Image.new("L", (size, 14))
    for y in range(14):
        fade.paste(int(70 * (14 - y) / 14), (0, y, size, y + 1))
    mirror = face.transpose(Image.FLIP_TOP_BOTTOM).crop((0, 0, size, 14))
    edge = rounded.transpose(Image.FLIP_TOP_BOTTOM).crop((0, 0, size, 14))
    out.paste(mirror, (at[0], at[1] + size + 1), Image.composite(fade, Image.new("L", fade.size), edge))
    return out


def spotify_tile(icon):
    """Spotify's green icon on black, with half its height free around it."""
    size = 384
    face = Image.new("RGB", (size, size), "black")
    icon = icon.resize((size // 2, size // 2), Image.LANCZOS)
    face.paste(icon, (size // 4, size // 4), icon)
    return face


def phone_tile(font):
    """A white receiver on green, for Extras > Phone."""
    size = 384
    shade = np.linspace(0, 1, size)[:, None, None]
    face = Image.fromarray(np.broadcast_to(
        np.round((1 - shade) * (103, 217, 96) + shade * (30, 168, 45)), (size, size, 3)).astype(np.uint8))
    receiver = glyph(font, 0xF4B9, 250, (size, size))  # phone_fill
    face.paste("white", (0, 0), receiver)
    return face


def spotify_mask(icon):
    """The white one for Settings: without a bevel or a reflection, which
    would change it."""
    mask = Image.new("L", (W, H))
    edge = 50
    mask.paste(icon.getchannel("A").resize((edge, edge), Image.LANCZOS), ((W - edge) // 2, 18))
    return mask


def mornye_mask(icon):
    """The arrow of Mornye's monochrome icon."""
    shape = icon.getchannel("A")
    shape = shape.crop(shape.getbbox())
    height = 48 * S
    width = round(shape.width * height / shape.height)
    out = Image.new("L", (W * S, 63 * S))
    out.paste(shape.resize((width, height), Image.LANCZOS), ((W * S - width) // 2, (63 * S - height) // 2))
    return out


def main():
    font, mornye, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    out.mkdir(parents=True, exist_ok=True)
    for name, code in SETTINGS.items():
        settings_icon(glyph(font, code, 58 * S, (W * S, 63 * S))).save(out / f"{name}.png")
    green, white = (Image.open(out / "spotify" / f"Spotify_Primary_Logo_RGB_{color}.png").convert("RGBA")
                    for color in ("Green", "White"))
    tile(spotify_tile(green)).save(out / "menu-spotify.png")
    spotify_mask(white).save(out / "settings-spotify.png")
    tile(phone_tile(font)).save(out / "menu-phone.png")
    settings_icon(mornye_mask(Image.open(mornye / "icon_monochrome_android.png").convert("RGBA"))).save(
        out / "settings-mornye.png")
    art = Image.open(mornye / "icon.png").convert("RGBA")
    flat = Image.new("RGBA", art.size, "white")
    flat.alpha_composite(art)
    tile(flat).save(out / "menu-mornye.png")


if __name__ == "__main__":
    main()
