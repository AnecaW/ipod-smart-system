# SPDX-License-Identifier: GPL-3.0-only
"""A virtual iPod: the extension's C code from build.py, a thumb for its
clickwheel, its screen as a picture, and its USB port. See sim.c for what it
is not."""

import ctypes as C
import os
import threading
import time
import wave
from collections import deque, namedtuple
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
ASSETS = HERE.parent / "extensions" / "wireless" / "assets"
WHEEL, PRESS, RELEASE, HOLD, LONG = range(5)
CENTER, MENU, PREVIOUS, NEXT, PLAY = range(5)
UNPLUGGED, ASKING, DISK, CHARGE, FUNCTION = range(5)
LIST, CHOICE, SLIDER, TEXT, CANVAS, DYNAMIC, MULTI, STOCK, DIALOG, PROGRESS = range(10)
APPLE = 40  # a screen of Apple's that the extension fills: "now", "flow" and "typing"
LOOKS = ("lines", "titles", "covers", "names", "icons", "menu", "songs", "values")  # the lists, by what they look like
PICTURES = ("", "album", "artist", "song", "playlist", "all songs", "playlist", "folder")
BMAP_HEAD = 28  # bytes before the pixels
Now = namedtuple("Now", "title artist album place position length playing shuffle repeat")

FILL = C.CFUNCTYPE(None, C.c_int, C.c_int, C.c_int, C.c_int, C.c_uint32)
BAR = C.CFUNCTYPE(None, C.c_int, C.c_int, C.c_int, C.c_int)
DRAW_TEXT = C.CFUNCTYPE(None, C.c_int, C.c_int, C.c_int, C.c_uint32, C.c_char_p)
MEASURE = C.CFUNCTYPE(C.c_int, C.c_int, C.c_char_p)


class Drawing(C.Structure):
    _fields_ = [("fill", FILL), ("bar", BAR), ("text", DRAW_TEXT), ("measure", MEASURE)]


def font(size, bold=True):
    """Apple's fonts are Apple's; a free one stands in on the PC."""
    names = [os.environ.get("IPOD_SIM_FONT_BOLD" if bold else "IPOD_SIM_FONT", ""),
             "LiberationSans-Bold.ttf" if bold else "LiberationSans-Regular.ttf",
             "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"]
    for name in filter(None, names):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default(size)


def argb(value):
    return value >> 16 & 255, value >> 8 & 255, value & 255, value >> 24 & 255


def gradient(width, height, top, bottom):
    column = Image.new("RGB", (1, max(height, 1)))
    for y in range(height):
        w = y / max(height - 1, 1)
        column.putpixel((0, y), tuple(round(a + (b - a) * w) for a, b in zip(top, bottom)))
    return column.resize((width, max(height, 1)))


class Ipod:
    def __init__(self, library):
        self.lib = lib = C.CDLL(str(library))
        for name in ("screen", "title", "empty", "message", "usb_string", "context", "row", "caption",
                     "entry", "now_text", "flow_name", "flow_text", "typing_text", "typing_row", "glyphs"):
            getattr(lib, f"sim_{name}").restype = C.c_char_p
        for name in ("now_cover", "flow_cover", "row_picture"):
            getattr(lib, f"sim_{name}").restype = C.c_void_p
        lib.sim_held.restype = lib.sim_most_held.restype = C.c_size_t
        self.lock = threading.RLock()
        self.fonts = [font(14), font(13, False), font(19)]
        self.row_font, self.small = font(17), font(12, False)
        self.image = Image.new("RGB", (320, 240))
        self.origin = 0
        self._callbacks = Drawing(FILL(self._fill), BAR(self._bar), DRAW_TEXT(self._text),
                                  MEASURE(self._measure))
        lib.sim_drawing(C.byref(self._callbacks))
        lib.sim_boot()
        self.heard = deque(maxlen=48000 // 1024 * 60)  # a minute of what the DAC got
        self.rate, self.underruns, self.running = 44100, 0, False
        self.on_tick = lambda: None

    # Time

    def run(self):
        """Real time, on a thread of its own."""
        self.running = True
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def _loop(self):
        last = block = time.monotonic()
        pcm = (C.c_int16 * 2048)()
        rate, underruns = C.c_uint32(), C.c_uint32()
        while self.running:
            time.sleep(0.004)
            now = time.monotonic()
            ms = int((now - last) * 1000)
            last += ms / 1000
            with self.lock:
                if ms:
                    self.lib.sim_advance(min(ms, 500))
                while now - block > 1024 / self.rate:
                    block += 1024 / self.rate
                    if self.lib.sim_pcm_block(pcm, C.byref(rate), C.byref(underruns)):
                        self.heard.append(bytes(pcm))
                    self.rate, self.underruns = rate.value, underruns.value
            self.on_tick()

    def stop(self):
        self.running = False
        self.thread.join()

    def save_wav(self, path):
        with wave.open(str(path), "wb") as out:
            out.setparams((2, 2, self.rate, 0, "NONE", ""))
            out.writeframes(b"".join(self.heard))

    # The thumb

    def key(self, button, long=False):
        with self.lock:
            self.lib.sim_input(PRESS, button, 0)
            self.lib.sim_input(LONG if long else RELEASE, button, 0)

    def wheel(self, steps):
        with self.lock:
            for _ in range(abs(steps)):
                self.lib.sim_input(WHEEL, 0, 1 if steps > 0 else -1)

    def entries(self):
        found, n = {}, 0
        menus, shown = C.c_int(), C.c_int()
        while text := self.lib.sim_entry(n, C.byref(menus), C.byref(shown)):
            found[text.decode()] = n, menus.value, bool(shown.value)
            n += 1
        return found

    def open_entry(self, label):
        with self.lock:
            self.lib.sim_entry_open(self.entries()[label][0])

    def open_now_playing(self):
        """The row Apple's Main Menu has while something plays."""
        with self.lock:
            assert self.lib.sim_now_open(), "nothing of the Raspberry Pi plays"

    def home(self):
        with self.lock:
            self.lib.sim_home()

    # What is on the screen

    @property
    def screen(self):
        with self.lock:
            name = self.lib.sim_screen().decode().rstrip("2")  # a list over one of its own look
            return "menu" if name in ("spotify", "phone") else name  # the same, with another picture

    @property
    def title(self):
        with self.lock:
            screen = self.screen
            if screen == "now":
                return "Now Playing"
            if screen == "flow":
                return (self.lib.sim_flow_name() or b"Cover Flow").decode()
            return (self.lib.sim_typing_text(0) if screen == "typing" else self.lib.sim_title()).decode()

    @property
    def selected(self):
        """The row under the bar, or the cover in the middle."""
        with self.lock:
            screen = self.screen
            if screen == "flow":
                return self.lib.sim_flow_row() if self.turned else self.lib.sim_flow_index()
            return self.lib.sim_typing_selected() if screen == "typing" else self.lib.sim_selected()

    @property
    def count(self):
        with self.lock:
            screen = self.screen
            if screen == "flow":
                return self.lib.sim_flow_count(self.turned)
            return self.lib.sim_typing_count() if screen == "typing" else self.lib.sim_count()

    def row(self, index):
        """(text, detail, whether the speaker is beside it, whether the detail is)"""
        detail, status, beside = C.c_char_p(), C.c_int(), C.c_int()
        with self.lock:
            screen = self.screen
            if screen == "flow":
                text = self.lib.sim_flow_text(self.turned, index, 0)
                detail.value = self.lib.sim_flow_text(self.turned, index, 1)
            elif screen == "typing":
                text = self.lib.sim_typing_row(index, C.byref(detail), C.byref(status))
                status.value = 0
            elif not 0 <= index < self.lib.sim_count():
                return "", "", 0, 0  # another screen came up since the caller looked
            else:
                text = self.lib.sim_row(index, C.byref(detail), C.byref(status), C.byref(beside))
            return (text or b"").decode(), (detail.value or b"").decode(), status.value, beside.value

    @property
    def caption(self):
        """The line in the pane beside a menu."""
        asset = C.c_char_p()
        with self.lock:
            return (self.lib.sim_caption(max(self.selected, 0), C.byref(asset)) or b"").decode()

    def rows(self):
        """The rows of a list, of a search, or of the back of a cover; the
        covers themselves while none is turned."""
        with self.lock:
            return [self.row(i)[:2] for i in range(min(self.count, 60))]

    @property
    def turned(self):
        """Whether the cover in the middle of Cover Flow shows its back."""
        with self.lock:
            return self.screen == "flow" and bool(self.lib.sim_flow_turned())

    @property
    def now(self):
        """What Apple's Now Playing is told."""
        with self.lock:
            flags = self.lib.sim_now_flags()
            return Now(*[self.lib.sim_now_text(i).decode() for i in range(4)], self.lib.sim_now_ms(0),
                       self.lib.sim_now_ms(1), bool(flags & 1), flags >> 1 & 3, flags >> 3 & 3)

    def _picture_at(self, address, edge):
        """A square picture in the extension's memory: RGB565, with an even
        number of pixels in a row."""
        if not address:
            return None
        pitch = edge + edge % 2
        raw = C.string_at(address, pitch * edge * 2)
        return Image.frombytes("RGB", (pitch, edge), self._rgb(raw)).crop((0, 0, edge, edge))

    def cover(self, index=None):
        """The cover `index` in Cover Flow, or that of the song that plays."""
        with self.lock:
            if index is not None:
                return self._picture_at(self.lib.sim_flow_cover(index), 128)
            block = self.lib.sim_now_cover()
            return self._picture_at(block and block + BMAP_HEAD, 128)

    def row_picture(self, index):
        """The cover beside a row, and the picture of Apple's that stands in for it."""
        instead = C.c_int()
        with self.lock:
            self.row(index)
            block = self.lib.sim_row_picture(index, C.byref(instead))
            return self._picture_at(block and block + BMAP_HEAD, 55), PICTURES[instead.value]

    @property
    def status_icons(self):
        """What the status bar shows of the connections, from the left."""
        with self.lock:
            names = ["", "weak", "good", "strong", "ethernet", "bluetooth"]
            return [names[n] for n in (self.lib.sim_status(0), self.lib.sim_status(1)) if n]

    @property
    def message(self):
        with self.lock:
            return self.lib.sim_message(0).decode(), self.lib.sim_message(1).decode()

    def context(self):
        with self.lock:
            found, n = [], 0
            while text := self.lib.sim_context(n):
                found.append(text.decode())
                n += 1
            return found

    def choose_context(self, label):
        with self.lock:
            self.lib.sim_context_choose(self.context().index(label))

    def choose(self, label, timeout=20):
        """Turns the wheel to the row or the cover `label` and presses Select."""
        def press():
            with self.lock:
                place = next((i for i, (text, _) in enumerate(self.rows()) if text.startswith(label)), None)
                if place is None or self.changing:
                    return False
                if self.screen == "typing" and self.lib.sim_typing_letters():
                    self.key(MENU)  # from the letters to the rows
                self.wheel(place - self.selected)
                self.key(CENTER)
                return True

        self.wait(press, timeout, f"the row {label!r}")

    @property
    def changing(self):
        """Whether one set of covers makes way for another."""
        with self.lock:
            return self.screen == "flow" and bool(self.lib.sim_flow_changes())

    def open_library(self, server="", timeout=20):
        """Mornye in the Main Menu, and a server in its list: the first."""
        self.open_entry("Mornye")
        self.wait_screen("covers", timeout)
        self.wait(lambda: self.row(0)[0] not in ("", "Loading..."), timeout, "the servers")
        self.choose(server or self.row(0)[0], timeout)
        self.wait(lambda: self.screen == "menu" and self.count == 9, timeout, "the library")

    def wait(self, condition, timeout=20, what="a condition"):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            value = condition()
            if value:
                return value
            time.sleep(0.01)
        with self.lock:
            shown = f"{self.screen!r}"
            if self.screen == "now":
                shown += f" {self.now}"
            elif self.lib.sim_kind() in (DYNAMIC, APPLE):
                shown += f" {self.title!r} {self.rows()[:8]}"
            elif self.lib.sim_kind() in (DIALOG, PROGRESS):
                shown += f" {self.message}"
        raise AssertionError(f"no {what} in {timeout} s; the iPod shows {shown}")

    def wait_screen(self, name, timeout=20):
        return self.wait(lambda: self.screen == name, timeout, f"screen {name!r}")

    # The strip of letters of Apple's Search

    def strip(self):
        with self.lock:
            return [self.lib.sim_typing_text(2 + i).decode() for i in range(self.lib.sim_typing_keys())]

    @property
    def typed(self):
        with self.lock:
            return self.lib.sim_typing_text(1).decode()

    def type(self, text):
        """Types as a listener does: the wheel to a letter and the center
        button, Next for a space, and Play for the next set of characters.
        Returns how many steps and presses it took."""
        steps = presses = 0
        self.wait_screen("typing")
        with self.lock:
            for character in text:
                if character == " ":
                    self.key(NEXT)
                    presses += 1
                    continue
                if len(self.strip()) == 26:  # a search has capitals alone
                    character = character.upper()
                while character not in self.strip():
                    self.key(PLAY)
                    presses += 1
                    assert presses < 500, f"{character!r} is on no strip"
                away = self.strip().index(character) - self.lib.sim_typing_key()
                self.wheel(away)
                self.key(CENTER)
                steps += abs(away)
                presses += 1
        return steps, presses

    def clear(self):
        """Previous held down, as in a search."""
        self.key(PREVIOUS, long=True)

    def accept(self):
        """The center button held down. The text goes over once the screen
        has gone, sooner than a thumb is back on the wheel."""
        self.key(CENTER, long=True)
        time.sleep(0.03)

    # Drawing: what the screens are told, in about the look of Apple's

    def _fill(self, x, y, w, h, color):
        r, g, b, a = argb(color)
        box = (x, y + self.origin, x + w - 1, y + self.origin + h - 1)
        if w <= 0 or h <= 0:
            return
        if a == 255:
            self.draw.rectangle(box, fill=(r, g, b))
        else:
            self.image.paste((r, g, b), (box[0], box[1], box[2] + 1, box[3] + 1),
                             Image.new("L", (w, h), a))

    def _bar(self, x, y, w, h):
        if w <= 0:
            return
        self.image.paste(gradient(w, h, (62, 157, 230), (6, 92, 200)), (x, y + self.origin))
        if h > 3:
            self.draw.line((x, y + self.origin, x + w - 1, y + self.origin), fill=(24, 120, 205))

    def _measure(self, number, text):
        return round(self.fonts[number].getlength(text.decode("utf-8", "replace")))

    def _text(self, x, y, number, color, text):
        self.draw.text((x, y + self.origin + 1), text.decode("utf-8", "replace"),
                       font=self.fonts[number], fill=argb(color)[:3])

    @staticmethod
    def _rgb(raw):
        import numpy as np

        p = np.frombuffer(raw, "<u2").astype(np.uint32)
        r, g, b = p >> 11, p >> 5 & 63, p & 31
        return np.stack([r << 3 | r >> 2, g << 2 | g >> 4, b << 3 | b >> 2], 1).astype("u1").tobytes()

    def _title_bar(self, width, title):
        self.image.paste(gradient(width, 20, (250, 250, 251), (178, 180, 186)), (0, 0))
        self.draw.line((0, 19, width, 19), fill=(120, 122, 128))
        self.draw.text((6, 1), title, font=self.fonts[0], fill="black")
        self.draw.rounded_rectangle((width - 30, 5, width - 8, 14), 2, outline=(60, 90, 40),
                                    fill=(126, 200, 60))

    def _cut(self, text, use, width):
        while text and use.getlength(text) > width:
            text = text[:-2].rstrip() + "\u2026" if len(text) > 2 else ""
        return text

    def _list(self, width, top=20, bottom=240):
        count = self.count
        if not count and self.lib.sim_kind() == DYNAMIC:
            text = self.lib.sim_empty().decode()
            self.draw.text((width // 2, 125), text, font=self.row_font, fill=(130, 130, 130), anchor="mm")
            return
        below = bool(count) and not self.row(0)[3]
        pictures = self.screen in LOOKS and LOOKS[self.lib.sim_look()] in ("covers", "names", "icons", "songs")
        height = 55 if pictures else 44 if below else 25
        shown = (bottom - top) // height
        first = max(0, min(self.selected - shown // 2, count - shown))
        for i in range(first, min(first + shown + 1, count)):
            y = top + (i - first) * height
            text, detail, status, _ = self.row(i)
            on = i == self.selected
            if on:
                self._bar(0, y, width, height)
            ink, dim = ("white", (225, 238, 252)) if on else ("black", (110, 110, 112))
            left = 6
            if pictures:
                left += self._row_picture(i, y, height, dim)
            room = width - left - 10 - (22 if status else 0)
            if below:
                self.draw.text((left, y + (3 if detail else height // 2 - 10)), self._cut(text, self.row_font, room),
                               font=self.row_font, fill=ink)
                self.draw.text((left, y + 25), self._cut(detail, self.small, room), font=self.small, fill=dim)
                self.draw.line((0, y + height - 1, width, y + height - 1), fill=(214, 214, 218))
            else:
                side = self.fonts[0].getlength(detail) + 12 if detail else 0
                self.draw.text((left, y + height // 2 - 10), self._cut(text, self.row_font, room - side),
                               font=self.row_font, fill=ink)
                if detail:
                    self.draw.text((width - 7, y + 4), detail, font=self.fonts[0],
                                   fill="white" if on else (26, 123, 212), anchor="ra")
            if status:
                x, m = width - 24, y + height // 2
                self.draw.polygon([(x, m - 3), (x + 4, m - 3), (x + 9, m - 7), (x + 9, m + 7),
                                   (x + 4, m + 3), (x, m + 3)], fill=ink)
        if count > shown:
            size, at = max(20, (bottom - top - 6) * shown // count), top + 3 + ((bottom - top - 6) * first // count)
            self.draw.rounded_rectangle((width - 5, at, width - 2, at + size), 2, fill=(110, 116, 128))

    def _row_picture(self, index, y, height, ink):
        """The cover of a row, or the name of the picture of Apple's in its place."""
        cover, instead = self.row_picture(index)
        if cover:
            self.image.paste(cover, (0, y))
        elif instead:
            self.draw.rectangle((0, y, height - 1, y + height - 2), outline=(214, 214, 218))
            self.draw.text((height // 2, y + height // 2), instead, font=self.small, fill=ink, anchor="mm")
        return height if cover or instead else 0

    def _now(self):
        now, cover = self.now, self.cover()
        self.draw.rectangle((10, 44, 137, 171), outline=(190, 190, 194))
        if cover:
            self.image.paste(cover, (10, 44))
        for y, text in ((62, now.title), (84, now.artist), (106, now.album), (128, now.place)):
            self.draw.text((150, y), self._cut(text, self.fonts[1], 164), font=self.fonts[1], fill="black")
        done = 220 * now.position // now.length if now.length else 0
        self.draw.rectangle((50, 206, 270, 216), outline=(150, 150, 154))
        self._bar(51, 207, done, 9)
        for x, ms in ((8, now.position), (276, now.length)):
            self.draw.text((x, 204), f"{ms // 60000}:{ms // 1000 % 60:02}", font=self.small, fill="black")

    def _flow(self):
        middle = self.selected if not self.turned else self.lib.sim_flow_index()
        if self.turned:
            self._list(320, 40)
            return
        for away in (-2, 2, -1, 1, 0):
            index = middle + away
            if 0 <= index < self.count:
                size, cover = 128 if not away else 90, self.cover(index)
                x, y = 160 + 78 * away - size // 2, 104 - size // 2
                self.draw.rectangle((x, y, x + size - 1, y + size - 1), fill=(236, 236, 238), outline=(190, 190, 194))
                if cover:
                    self.image.paste(cover.resize((size, size)), (x, y))
        title, detail = self.row(middle)[:2]
        self.draw.text((160, 192), title, font=self.fonts[0], fill="black", anchor="mm")
        self.draw.text((160, 210), detail, font=self.small, fill=(90, 90, 90), anchor="mm")

    def _typing(self):
        letters = self.lib.sim_typing_letters()
        self._list(320, 20, 196 if letters else 240)
        if not letters:
            return
        self.draw.rectangle((0, 196, 319, 239), fill=(60, 66, 74))
        at, keys, x = self.lib.sim_typing_key(), self.strip(), 160
        self._bar(x - 12, 204, 24, 28)
        for step in (1, -1):
            x, index = 160, at if step > 0 else at - 1
            x += 0 if step > 0 else -22
            while 0 <= index < len(keys) and 0 < x < 320:
                self.draw.text((x, 218), keys[index], font=self.fonts[0], fill="white", anchor="mm")
                x, index = x + 22 * step, index + step

    def _pane(self, title):
        self.image.paste(gradient(155, 240, (134, 150, 162), (62, 76, 90)), (165, 0))
        asset = C.c_char_p()
        caption = (self.lib.sim_caption(self.selected, C.byref(asset)) or b"").decode()
        self.draw.text((242, 28), title, font=self.fonts[0], fill="white", anchor="mm")
        if asset.value:
            self.draw.rounded_rectangle((203, 80, 281, 158), 8, fill=(18, 20, 22), outline=(120, 130, 140))
            mask = Image.open(ASSETS / f"{asset.value.decode()}.png").convert("L")
            self.image.paste("white", (203, 82), mask)
        self.draw.text((242, 208), self._cut(caption, self.fonts[0], 146), font=self.fonts[0], fill="white", anchor="mm")

    def _dialog(self):
        message, detail = self.message
        self.draw.text((26, 34), message, font=self.row_font, fill="black")
        y, line = 60, ""
        for word in detail.split():
            if self.fonts[1].getlength(f"{line} {word}") > 268:
                self.draw.text((26, y), line, font=self.fonts[1], fill=(40, 40, 40))
                y, line = y + 17, ""
            line = f"{line} {word}".strip()
        self.draw.text((26, y), line, font=self.fonts[1], fill=(40, 40, 40))
        self.draw.rounded_rectangle((16, 180, 303, 226), 6, fill=(232, 233, 236), outline=(150, 150, 154))
        labels = [self.row(i)[0] for i in range(self.lib.sim_count())]
        width = 76
        x = 160 - width * len(labels) // 2
        for i, label in enumerate(labels):
            if i == self.selected:
                self._bar(x, 190, width, 27)
            else:
                self.draw.rectangle((x, 190, x + width - 1, 216), fill=(86, 88, 92))
            self.draw.text((x + width // 2, 203), label, font=self.fonts[0], fill="white", anchor="mm")
            x += width

    def _progress(self):
        import math

        for i in range(12):
            a = math.pi * i / 6
            shade = 90 + 12 * i
            self.draw.line((160 + 11 * math.cos(a), 92 + 11 * math.sin(a), 160 + 21 * math.cos(a),
                            92 + 21 * math.sin(a)), fill=(shade,) * 3, width=4)
        message, detail = self.message
        self.draw.text((160, 145), message, font=self.fonts[2], fill="black", anchor="mm")
        self.draw.text((160, 170), self._cut(detail, self.fonts[1], 290), font=self.fonts[1], fill=(90, 90, 90), anchor="mm")

    def picture(self):
        with self.lock:
            self.image = Image.new("RGB", (320, 240), "white")
            self.draw = ImageDraw.Draw(self.image)
            kind, width = self.lib.sim_kind(), 320
            if kind < 0:
                self._home_menu()
                return self.image
            if kind == CANVAS:
                self.origin = 0 if self.lib.sim_full_screen() else 20
                self.lib.sim_draw()
                self.origin = 0
            elif kind == APPLE:
                {"now": self._now, "flow": self._flow, "typing": self._typing}[self.screen]()
            elif kind == LIST or self.screen == "menu":
                width = 165
                self._list(width)
                self._pane(self.row(self.selected)[0] if kind == LIST else self.title)
            elif kind == DYNAMIC:
                self._list(width)
            elif kind == DIALOG:
                self._dialog()
            elif kind == PROGRESS:
                self._progress()
            if kind != CANVAS or not self.lib.sim_full_screen():
                self._title_bar(width, self.title)
            return self.image

    def _home_menu(self):
        self.draw.text((10, 110), "(Apple's menus)", font=self.row_font, fill=(130, 130, 130))

    # USB, below what a cable carries

    def plug(self, connected=True):
        with self.lock:
            self.lib.sim_usb_plug(connected)

    @property
    def usb_state(self):
        return self.lib.sim_usb_state()

    def control(self, kind, request, value, index, length, data=b""):
        buffer = (C.c_uint8 * 512)(*data)
        with self.lock:
            result = self.lib.sim_usb_control(kind, request, value, index, length, buffer)
        return result, bytes(buffer[: max(result, 0)])

    def packet(self):
        buffer = (C.c_uint8 * 64)()
        with self.lock:
            return bytes(buffer[: self.lib.sim_usb_in(0, buffer)])

    def sound_block(self):
        """What the iPod sends for headphones at the Raspberry Pi."""
        buffer = (C.c_uint8 * 4096)()
        with self.lock:
            return bytes(buffer[: self.lib.sim_usb_in(1, buffer)])

    def iso(self, data):
        buffer = (C.c_uint8 * len(data)).from_buffer_copy(data)
        with self.lock:
            return self.lib.sim_usb_iso(buffer, len(data))


class DirectDevice:
    """The iPod for tests of the service alone: the messages without USB."""

    gives_sound = True

    def __init__(self, ipod):
        self.ipod = ipod
        self.lock = threading.Lock()  # one message at a time, as UsbDevice has it
        with ipod.lock:
            ipod.lib.sim_usb_configure(1)

    @staticmethod
    def finder(ipod):
        return lambda: DirectDevice(ipod) if ipod.usb_state == FUNCTION else None

    def _control(self, *arguments):
        from ipodlink.transport import Disconnected

        if self.ipod.usb_state != FUNCTION:
            raise Disconnected("unplugged")
        return self.ipod.control(*arguments)[0]

    def reset(self):
        from ipodlink import protocol_ids as ids
        from ipodlink.transport import Disconnected

        if self._control(0x21, ids.REQUEST_RESET, 0, 0, 0) < 0:
            raise Disconnected("reset refused")

    def send(self, message):
        from ipodlink import protocol
        from ipodlink import protocol_ids as ids
        from ipodlink.transport import Disconnected

        with self.lock:
            for value, data in protocol.segments(message):
                for _ in range(1000):
                    if self._control(0x21, ids.REQUEST_SEND, value, 0, len(data), data) >= 0:
                        break
                    time.sleep(0.004)
                else:
                    raise Disconnected("the inbox stays full")

    def receive(self):
        end = time.monotonic() + 1
        while time.monotonic() < end:
            self._control(0xA1, 2, 0, 0, 8)
            if data := self.ipod.packet():
                return data
            time.sleep(0.004)
        return None

    def sound_report(self):
        with self.lock:
            return self.ipod.control(0xA1, 4, 0, 0, 32)[1]

    def receive_sound(self):
        end = time.monotonic() + 1
        while time.monotonic() < end:
            self._control(0xA1, 2, 0, 0, 8)
            if block := self.ipod.sound_block():
                return block
            time.sleep(0.004)
        return None

    def close(self):
        with self.ipod.lock:
            self.ipod.lib.sim_usb_configure(0)
