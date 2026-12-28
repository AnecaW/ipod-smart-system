# SPDX-License-Identifier: GPL-3.0-only
"""Waiting for PipeWire to show an output."""

import asyncio
import struct
import sys
import time

from ipodlink import protocol_ids as ids
from ipodlink.sound import Return, Sound


class SlowSound(Sound):
    """A small board: each look at PipeWire takes half a second."""

    def __init__(self, comes_after=None):
        super().__init__()
        self.begin, self.comes_after = time.monotonic(), comes_after

    async def sinks(self):
        await asyncio.sleep(0.5)
        there = self.comes_after is not None and time.monotonic() - self.begin > self.comes_after
        return {41: {"node.name": "bluez_output.AA_BB_CC_00_00_01.1"}} if there else {}


def wait(sound, seconds):
    begin = time.monotonic()
    node = asyncio.run(sound._wait_for(lambda p: "bluez" in p["node.name"], seconds))
    return node, time.monotonic() - begin


def test_a_wait_ends_on_time_when_looking_is_slow():
    node, seconds = wait(SlowSound(), 2)
    assert node is None
    assert 2 <= seconds < 3.2


def test_an_output_that_comes_is_found():
    node, seconds = wait(SlowSound(comes_after=1), 10)
    assert node == 41
    assert seconds < 2.5


class Recorded(Return):
    """Headphones that take `speed` times as many bytes a second as they
    should, and write them down."""

    def __init__(self, path, speed=1.0):
        super().__init__("headphones")
        self.path, self.speed = path, speed

    def command(self, rate):
        # The clock of the headphones: a block of 4 KB for every so many milliseconds.
        return [sys.executable, "-c", f"""
import os, sys, time
out = open({str(self.path)!r}, "ab", 0)
begin, taken = time.monotonic(), 0
while True:
    data = os.read(0, 1024)
    if not data:
        break
    out.write(data)
    taken += len(data)
    wait = begin + (taken - 35280) / {rate * 4 * self.speed} - time.monotonic()  # aplay has a buffer too
    if wait > 0:
        time.sleep(wait)
"""]


def block(number, rate=176400, frames=1022):
    """At four times the pace of a song, so that a test is short."""
    body = b"".join(struct.pack("<hh", number % 1000 + 1, i) for i in range(frames))
    return struct.pack("<HHI", ids.SOUND_BACK_MAGIC, number & 0xFFFF, rate) + body


def play(way, blocks, rate=176400):
    begin = time.monotonic()
    for number in range(blocks):
        way.take(block(number, rate))
        wait = begin + (number + 1) * 1022 / rate - time.monotonic()
        if wait > 0:
            time.sleep(wait)


def test_the_ipods_sound_reaches_the_headphones(tmp_path):
    way = Recorded(tmp_path / "heard")
    play(way, 300)
    time.sleep(0.6)
    way.close()
    heard = (tmp_path / "heard").read_bytes()
    first = [struct.unpack_from("<h", heard, at)[0] for at in range(0, len(heard), 4 * 1022)]
    assert len(heard) > 290 * 1022 * 4
    assert first == sorted(first) and first[0] == 1, "in order, from the beginning"
    assert way.lost == 0


def test_a_clock_that_differs_is_made_up_for(tmp_path):
    """Two thousandths, twenty times what clocks differ: in time the pipe would
    run empty or full."""
    for name, speed in (("slow", 0.998), ("fast", 1.002)):
        way = Recorded(tmp_path / name, speed)
        play(way, 1200)
        assert 5000 < way.level < 45000, (name, way.level)
        way.close()


def test_silence_lets_the_headphones_sleep(tmp_path, monkeypatch):
    monkeypatch.setattr(Return, "QUIET_S", 0.3)
    way = Recorded(tmp_path / "heard")
    play(way, 20)
    assert way.process
    way.take(None)
    assert way.process, "not at once"
    time.sleep(0.4)
    way.take(None)
    assert not way.process
    play(way, 20)
    assert way.process, "and wakes them again"
    way.close()


def test_another_rate_starts_afresh(tmp_path):
    way = Recorded(tmp_path / "heard")
    play(way, 20)
    first = way.process
    play(way, 20, 192000)
    assert way.process and way.process is not first and way.rate == 192000
    way.take(b"\0" * 4096)
    way.close()


def test_headphones_that_take_nothing_are_not_asked_all_the_time():
    class Refusing(Return):
        PATIENCE_S = 0.6
        asked = 0

        def command(self, rate):
            self.asked += 1
            return [sys.executable, "-c", "raise SystemExit(1)"]

    back = Refusing("gone")
    begin = time.monotonic()
    number = 0
    while time.monotonic() - begin < 2:
        back.take(struct.pack("<HHI", ids.SOUND_BACK_MAGIC, number & 0xFFFF, 44100) + bytes(4088))
        number += 1
        time.sleep(0.005)
    back.close()
    assert 1 <= back.asked <= 4, back.asked
