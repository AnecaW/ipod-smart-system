#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""A thumb for a real iPod, and its screen as a picture, through RepriseOS' USB
Debug extension with Debugging on (Settings > USB Debug). Runs as root on the
Raspberry Pi the iPod hangs on, beside the service.

    ipod_remote.py STEP...

    up down[:rows] select menu previous next play    a key; select:700 holds it 0.7 s
    to:Row_With_Spaces    turns the wheel to that row and presses the center button
    wait:1.5    shot:name (name.png)    text (what the screen says)    info

After the host tools of RepriseOS (host/crates/reprise-device/src/debug)."""

import struct
import sys
import time

import usb.core

INFO, READ, INPUT, SCREEN, SCREEN_DATA = 0xD0, 0xD1, 0xD4, 0xD7, 0xD8
BUTTONS, TOUCH, LIFT = 1, 2, 3
KEYS = {"select": 1, "next": 2, "previous": 4, "play": 8, "menu": 16}
WHEEL_STATE = 0x089D2B8C  # ADDR_WHEEL_STATE of OSOS 2.0.5
SELECTED_ROW = 0x08993504  # the view that draws the row under the bar
WIDTH, HEIGHT = 320, 240
ORDERS = ((1, 2, 0), (2, 1, 0), (0, 2, 1), (2, 0, 1), (0, 1, 2), (1, 0, 2))


class Ipod:
    def __init__(self, device=None):
        self.device = device or usb.core.find(idVendor=0x05AC, idProduct=0x1261)
        if self.device is None:
            sys.exit("no iPod on the USB port")
        try:
            self.info = self._in(INFO, 64)
        except usb.core.USBError:
            self.info = b""
        if self.info[:4] != b"RVUD":
            sys.exit("USB Debug does not answer: turn on Debugging in Settings > USB Debug")
        self.most, self.display = struct.unpack_from("<II", self.info, 16)
        self.last_step = 0

    def _ask(self, *request):
        for again in (0.2, 0.6, None):  # the iPod may be busy with its disk
            try:
                return self.device.ctrl_transfer(*request, 1000)
            except usb.core.USBError as error:
                if again is None or error.errno == 19:  # it is gone
                    raise
                time.sleep(again)

    def _in(self, request, length, value=0, index=0):
        return bytes(self._ask(0xC0, request, value, index, length))

    def _out(self, request, value, index=0):
        self._ask(0x40, request, value, index, None)

    def read(self, address, length):
        out = b""
        while len(out) < length:
            part = min(length - len(out), self.most, 4096)
            at = address + len(out)
            out += self._in(READ, (part + 3) & ~3, at & 0xFFFF, at >> 16)[:part]
        return out

    def press(self, name, hold=0.08):
        self._out(INPUT, BUTTONS, KEYS[name])
        time.sleep(hold)
        self._out(INPUT, BUTTONS, 0)
        time.sleep(0.1)

    def _wheel(self):
        state = self.read(WHEEL_STATE, 0x14)
        return struct.unpack_from("<I", state, 0xC)[0], struct.unpack_from("<I", state, 0x10)[0], state[0]

    def scroll(self, steps):
        position = 0
        self._out(INPUT, TOUCH, position)
        time.sleep(0.1)
        for _ in range(abs(steps)):
            time.sleep(max(0, self.last_step + 0.45 - time.monotonic()))
            before = self._wheel()[0]
            position = (position + (8 if steps > 0 else 88)) % 96
            self._out(INPUT, TOUCH, position)
            self.last_step = time.monotonic()
            while time.monotonic() - self.last_step < 2:
                now, reported, pending = self._wheel()
                if now != before and now == reported and not pending:
                    break
                time.sleep(0.02)
        self._out(INPUT, LIFT)
        time.sleep(0.1)

    def text(self):
        """[(top, left, whether it is the row under the bar, text)] of the next redraw."""
        self._out(SCREEN, 0)
        for _ in range(60):
            time.sleep(0.05)
            data = self._in(SCREEN_DATA, 4096)
            if len(data) >= 12 and data[:4] == b"RVSC" and struct.unpack_from("<H", data, 4)[0]:
                break
        else:
            return []
        count = struct.unpack_from("<H", data, 6)[0]
        at, found = 12, []
        for _ in range(count):
            if at + 17 > len(data):
                break
            top, left, _, _, _, view, length = struct.unpack_from("<hhhhIIB", data, at)
            found.append((top, left, view == SELECTED_ROW, data[at + 17 : at + 17 + length].decode("utf-8", "replace")))
            at += (17 + length + 3) & ~3
        return sorted(found)

    def to(self, label):
        """Down the list and then up, until the bar is on `label`, and presses select."""
        # The whole of a row first; a long one is cut off, and a value may follow.
        for fits in (str.__eq__, str.startswith):
            way, before, ends = 1, None, 0
            for _ in range(120):
                rows = [t for t in self.text() if t[0] > 15 and t[1] < 150]  # not the pane beside a menu
                here = next((t for t in rows if t[2]), None)
                there = next((t for t in rows if fits(t[3], label)), None)
                if here and there and abs(here[0] - there[0]) < 9:
                    self.press("select")
                    return
                if here and there:
                    way = 1 if there[0] > here[0] else -1
                elif rows == before:
                    way, ends = -way, ends + 1
                    if ends == 2:
                        break
                before = rows
                self.scroll(way)
                time.sleep(0.15)
        sys.exit(f"no row {label!r}: {[t[3] for t in rows]}")

    def extensions(self):
        """[(where its code is, bytes, name)] of what RepriseOS has loaded."""
        def words(address, count=1):
            return struct.unpack(f"<{count}I", self.read(address, 4 * count))

        record = words(struct.unpack_from("<I", self.info, 32)[0])[0]
        following, _, file = struct.unpack_from("<HHH", self.info, 36)
        found = []
        while record:
            title = self.read(record + file, 32).split(b"\0")[0].decode("latin1")
            try:
                image, _, size, _ = words(words(record + 44)[0], 4)
                found.append((image, size, title))
            except Exception:  # it is not loaded, and the iPod reads nothing there
                pass
            record = words(record + following)[0]
        return sorted(found)

    def picture(self):
        from PIL import Image

        registers = struct.unpack("<64I", self.read(self.display, 256))
        control, order = registers[2], registers[0xD4 // 4] & 0xFF
        ranks = ORDERS[order] if order < 6 else ORDERS[1]
        windows = [4]
        for place in range(3):
            windows += ([0], [3, 2, 1], [])[ranks.index(place)]
        out = Image.new("RGB", (WIDTH, HEIGHT))
        for k in windows:
            stride, form, source, size, _, position = registers[(0x58 + 0x18 * k) // 4 :][:6]
            form = form >> 8 & 0xFF
            if not control & 0x40 >> k or not source or not 2 <= form <= 7:
                continue
            wide = 2 if form <= 5 else 4
            w, h = struct.unpack("<hh", struct.pack("<HH", size >> 16, size & 0xFFFF))
            x, y = struct.unpack("<hh", struct.pack("<HH", position >> 16, position & 0xFFFF))
            if w <= 0 or h <= 0:
                continue
            h = min(h, HEIGHT)
            data = b"".join(self.read(source + row * stride, w * wide) for row in range(h)) if stride != w * wide \
                else self.read(source, stride * h)
            if wide == 2:
                out.paste(Image.frombytes("RGB", (w, h), data, "raw", "BGR;16"), (x, y))
            else:
                layer = Image.frombytes("RGBA", (w, h), data, "raw", "BGRA")
                out.paste(layer, (x, y), layer)
        return out


def walk(ipod, steps):
    """Does the steps; what they say, a line for each."""
    said = []
    for step in steps:
        name, _, value = step.partition(":")
        if name == "wait":
            time.sleep(float(value))
        elif name == "shot":
            for _ in range(4):  # the screen may change while it is read
                try:
                    picture = ipod.picture()
                    break
                except usb.core.USBError:
                    time.sleep(0.4)
            picture.save(f"{value}.png")
        elif name == "text":
            said.append(" | ".join(t for *_, t in ipod.text()))
        elif name == "info":
            said.append(f"core {struct.unpack_from('<I', ipod.info, 12)[0]} heap total, free "
                        f"{struct.unpack_from('<II', ipod.info, 24)}")
        elif name == "read":  # read:89d2e08:4, in hexadecimal
            address, length = (int(number, 16) for number in value.split(":"))
            said.append(ipod.read(address, length).hex())
        elif name == "extensions":
            said += [f"{at:08x} {size:6x} {title}" for at, size, title in ipod.extensions()]
        elif name == "to":
            ipod.to(value.replace("_", " "))
        elif name in ("up", "down"):
            ipod.scroll(int(value or 1) * (1 if name == "down" else -1))
        else:
            ipod.press(name, int(value or 80) / 1000)
    return "\n".join(said)


def main():
    said = walk(Ipod(), sys.argv[1:])
    if said:
        print(said)


if __name__ == "__main__":
    main()
