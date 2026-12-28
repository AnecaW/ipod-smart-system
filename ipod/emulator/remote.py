#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""A thumb for the emulated iPod, and its screen as a picture:

    remote.py <folder run of run.sh> STEP...

    up down select menu previous next play    a key; select:700 holds it 0.7 s
    wait:1.5    shot:name (name.png)    spin:40 (a fast turn; below 0 back)"""

import socket
import sys
import time
from pathlib import Path

KEYS = {"up": "q", "down": "e", "select": "ret", "menu": "w", "previous": "a", "next": "d", "play": "s"}


class Remote:
    def __init__(self, folder):
        self.folder = Path(folder)
        self.socket = socket.socket(socket.AF_UNIX)
        self.socket.connect(str(self.folder / "monitor"))
        self.socket.settimeout(10)
        self._answer()

    def _answer(self):
        data = b""
        while not data.endswith(b"(qemu) "):
            data += self.socket.recv(65536)
        return data.decode("latin1")

    def command(self, line):
        """A line for QEMU's monitor."""
        self.socket.sendall(line.encode() + b"\n")
        return self._answer()

    def key(self, name, hold_ms=120):
        self.command(f"sendkey {KEYS[name]} {hold_ms}")
        time.sleep(hold_ms / 1000)

    def spin(self, steps):
        for _ in range(abs(steps)):
            self.command(f"sendkey {KEYS['down' if steps > 0 else 'up']} 1")

    def shot(self, name):
        from PIL import Image

        raw = self.folder.resolve() / f"{name}.ppm"
        self.command(f"screendump {raw}")
        for _ in range(50):
            if raw.exists() and raw.stat().st_size >= 320 * 240 * 3:
                break
            time.sleep(0.05)
        with Image.open(raw) as picture:
            picture = picture.convert("RGB")
        raw.unlink()
        picture.save(self.folder / f"{name}.png")
        return picture


def main():
    remote = Remote(sys.argv[1])
    for step in sys.argv[2:]:
        name, _, value = step.partition(":")
        if name == "wait":
            time.sleep(float(value))
        elif name == "shot":
            remote.shot(value)
        elif name == "spin":
            remote.spin(int(value))
        else:
            remote.key(name, int(value or 120))


if __name__ == "__main__":
    main()
