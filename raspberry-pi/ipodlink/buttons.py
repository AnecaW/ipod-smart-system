# SPDX-License-Identifier: GPL-3.0-only
"""The buttons of headphones at the Raspberry Pi. Those on a USB sound card
come as a keyboard with a few keys, and so do those of Bluetooth headphones
that BlueZ does not hand to the player it was told of (see bluetooth.py). One
button does what it does on Apple's headphones: once for play and pause, twice
for the next song, three times for the one before."""

import asyncio
import logging
import os
import struct
from pathlib import Path

from .protocol_ids import Remote

log = logging.getLogger("ipodlink.buttons")
EVENT = struct.Struct("llHHi")
KEY, UP, DOWN = 1, 0, 1
CENTER = {164, 226}  # KEY_PLAYPAUSE, KEY_MEDIA
KEYS = {200: Remote.PLAY, 207: Remote.PLAY, 201: Remote.PAUSE, 119: Remote.PAUSE, 166: Remote.PAUSE,
        163: Remote.NEXT, 165: Remote.PREVIOUS, 115: Remote.LOUDER, 114: Remote.SOFTER}
CLICKS = {1: Remote.TOGGLE, 2: Remote.NEXT, 3: Remote.PREVIOUS}
AGAIN_S = 0.35


class Clicks:
    """Counts presses of the one button, and says what they mean once no other
    follows."""

    def __init__(self, on_press):
        self.on_press, self.count, self.timer = on_press, 0, None

    def press(self):
        self.count += 1
        if self.timer:
            self.timer.cancel()
        self.timer = asyncio.get_running_loop().call_later(0 if self.count == 3 else AGAIN_S, self._mean)

    def _mean(self):
        count, self.count, self.timer = self.count, 0, None
        self.on_press(CLICKS[min(count, 3)])


def is_headphones(event, root="/sys"):
    """`event` is a name in /dev/input. A sound card has its buttons beside an
    audio interface; BlueZ calls its keyboards after the headphones."""
    place = Path(root, "class/input", event, "device")
    try:
        if (place / "name").read_text().rstrip().endswith("(AVRCP)"):
            return True
    except OSError:
        return False
    for folder in place.resolve().parents:
        if (folder / "idVendor").exists():
            return any(p.read_text().strip() == "01" for p in folder.glob("*/bInterfaceClass"))
    return False


class Buttons:
    def __init__(self):
        self.on_press = lambda remote: None
        self.open, self.clicks = {}, Clicks(lambda remote: self.on_press(remote))

    def look(self, folder="/dev/input"):
        """What came is opened. What went is closed when it is read."""
        for path in Path(folder).glob("event*") if Path(folder).exists() else []:
            if path.name in self.open or not is_headphones(path.name):
                continue
            try:
                handle = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
            except OSError as error:
                log.warning("the buttons at %s stay closed: %s", path, error)
                continue
            self.open[path.name] = handle
            asyncio.get_running_loop().add_reader(handle, self._read, path.name, handle)
            log.info("the buttons of the headphones are at %s", path)

    def _read(self, name, handle):
        try:
            data = os.read(handle, EVENT.size * 16)
        except BlockingIOError:
            return
        except OSError:
            data = b""
        if not data:
            self._close(name)
            return
        for _, _, kind, code, value in EVENT.iter_unpack(data[: len(data) // EVENT.size * EVENT.size]):
            if kind == KEY:
                self.key(code, value)

    def key(self, code, value):
        if code in CENTER and value == DOWN:
            self.clicks.press()
        elif code in KEYS and (value == DOWN or value != UP and code in (114, 115)):
            self.on_press(KEYS[code])

    def _close(self, name):
        handle = self.open.pop(name)
        asyncio.get_running_loop().remove_reader(handle)
        os.close(handle)

    def close(self):
        for name in list(self.open):
            self._close(name)
