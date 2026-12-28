# SPDX-License-Identifier: GPL-3.0-only
"""Where the sound goes: the iPod's own DAC, which PipeWire sees as a USB
sound card, or Bluetooth headphones. The players always play to the iPod, for
its equaliser and its other sound settings. With headphones the iPod sends all
that it plays back, its own songs too, and `Return` brings that to them. An
extension that does not send it back leaves the older way: the players play to
the headphones themselves. The iPod's volume stays with the iPod: the stream to
it is at full scale."""

import asyncio
import fcntl
import json
import logging
import os
import struct
import subprocess
import termios
import threading
import time

from . import protocol_ids as ids

log = logging.getLogger("ipodlink.sound")


async def _run(*command):
    try:
        process = await asyncio.create_subprocess_exec(
            *command, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    except FileNotFoundError:
        return None
    out, _ = await process.communicate()
    return out if process.returncode == 0 else None


class Return:
    """The iPod's sound on its way to headphones. It comes at the pace of the
    iPod's clock and leaves at that of the headphones, so a block is stretched
    or shortened by some frames while what waits between them is off its level.
    A third of a second waits: a radio that Wi-Fi and Bluetooth share is
    silent for longer than one would think, and nobody hears music start late."""

    BUFFER_MS = 200  # aplay's own; it begins to play once that is full
    BEGIN = 14  # blocks that wait before the first one plays
    LEVEL, SLACK, FULL = 20000, 5000, 61000  # bytes in the pipe behind it; it holds 65536
    MOST = 4  # frames of 1022, too little to hear
    QUIET_S = 3
    PATIENCE_S = 2

    def __init__(self, node):
        self.node, self.rate = node, 0
        self.process, self.early = None, []
        self.level, self.heard_at, self.number = 0.0, 0.0, None
        self.target, self.since = None, 0
        self.lost = self.spilt = self.repeated = self.left_out = 0
        self.not_before = 0.0  # after one that ended by itself
        self.lock = threading.Lock()

    def command(self, rate):
        return ["aplay", "-q", "-D", "pipewire", "-t", "raw", "-f", "S16_LE", "-c", "2", "-r", str(rate),
                f"--buffer-time={self.BUFFER_MS * 1000}", "-"]

    def take(self, block):
        """On the thread that reads the USB port; None when a second went by
        without a block."""
        with self.lock:
            if block is None:
                if self.process and time.monotonic() - self.heard_at > self.QUIET_S:
                    self._stop()  # nothing plays: the headphones may sleep
                return
            magic, number, rate = struct.unpack_from("<HHI", block)
            if magic != ids.SOUND_BACK_MAGIC or not rate:
                return
            if self.number is not None and number != (self.number + 1) & 0xFFFF:
                self.lost += (number - self.number - 1) & 0xFFFF
            self.number, self.heard_at = number, time.monotonic()
            if self.process and self.process.poll() is not None:
                self._stop()  # its device went, or does not want the sound
                self.not_before = self.heard_at + self.PATIENCE_S
            if rate != self.rate:
                self._stop()
                self.rate = rate
            if self.heard_at >= self.not_before:
                self._play(block[ids.SOUND_BACK_HEAD :])

    def _play(self, frames):
        if not self.process:
            self.early.append(frames)
            if len(self.early) < self.BEGIN:
                return
            frames, self.early = b"".join(self.early), []
            # Without its headphones this must wait: played to the iPod, it would go in a circle.
            self.process = subprocess.Popen(self.command(self.rate), stdin=subprocess.PIPE, env={
                **os.environ, "PIPEWIRE_NODE": self.node,
                "PIPEWIRE_ALSA": "{ node.dont-fallback = true node.dont-move = true }"})
            self.level, self.target, self.since = float(self.LEVEL), None, 0
        else:
            waits = struct.unpack("i", fcntl.ioctl(self.process.stdin, termios.FIONREAD, b"\0" * 4))[0]
            if waits > self.FULL:
                self.spilt += 1
                return
            self.level += (waits - self.level) / 32
            self.since += 1
            if self.since == 90:  # how much aplay and PipeWire keep themselves differs
                self.target = min(max(self.level, self.LEVEL / 2), self.LEVEL * 1.6)
            off = self.level - (self.target or self.level)
            if abs(off) > self.SLACK:
                change = min(self.MOST, 1 + int((abs(off) - self.SLACK) / 2500))
                frames = self._stretch(frames, -change if off > 0 else change)
        try:
            os.write(self.process.stdin.fileno(), frames)
        except OSError as error:
            log.warning("the way to the headphones broke: %s", error)
            self._stop()

    def _stretch(self, frames, change):
        """The same sound in `change` frames more, or fewer below 0."""
        import numpy as np

        sound = np.frombuffer(frames, "<i2").reshape(-1, 2)
        at = np.linspace(0, len(sound) - 1, len(sound) + change)
        if change > 0:
            self.repeated += change
        else:
            self.left_out -= change
        return np.stack([np.interp(at, np.arange(len(sound)), sound[:, side]) for side in (0, 1)],
                        1).round().astype("<i2").tobytes()

    def _stop(self):
        process, self.process, self.early = self.process, None, []
        if not process:
            return
        log.info("the way to the headphones closes: %d blocks lost, %d too many, %d frames added, "
                 "%d left out, %d bytes waiting", self.lost, self.spilt, self.repeated, self.left_out, self.level)
        try:
            process.stdin.close()
        except OSError:
            pass
        process.terminate()
        process.wait()

    def close(self):
        with self.lock:
            self._stop()


def is_ipod(properties):
    name = properties.get("node.name", "")
    return "ipod" in (properties.get("alsa.card_name", "") + name).lower() and not name.startswith("bluez")


class Sound:
    IPOD, BLUETOOTH, USB = 0, 1, 2

    def __init__(self):
        self.output, self.volume, self.name = self.IPOD, 50, ""
        self.node = None
        self.back = None  # the Return, while the iPod's sound goes to headphones
        self.turning = False

    async def sinks(self, kind="Audio/Sink"):
        """{node id: properties} of the outputs."""
        out = await _run("pw-dump", "Node")
        found = {}
        for entry in json.loads(out) if out else []:
            properties = (entry.get("info") or {}).get("props") or {}
            if properties.get("media.class") == kind:
                found[entry["id"]] = properties
        return found

    async def microphones(self):
        """{device number: PipeWire's name} of those on sound cards on USB. The
        iPod has none for a computer, and one of Bluetooth headphones is there
        only while they are in the mode for calls: see `for_calls`."""
        return {properties.get("device.id"): properties["node.name"]
                for properties in (await self.sinks("Audio/Source")).values()
                if properties.get("node.name", "").startswith("alsa_input.usb-") and not is_ipod(properties)}

    async def for_calls(self, address, on):
        """Bluetooth headphones have two modes: music (A2DP), and speech both
        ways (HFP). True once they are in the one that is asked for."""
        mark = "bluez_card." + address.replace(":", "_")
        out = await _run("pw-dump", "Device")
        for entry in json.loads(out) if out else []:
            info = entry.get("info") or {}
            if (info.get("props") or {}).get("device.name") != mark:
                continue
            sort = "headset-head-unit" if on else "a2dp-sink"
            fits = [p for p in info.get("params", {}).get("EnumProfile", [])
                    if p.get("name", "").startswith(sort) and p.get("available") != "no"]
            if not fits:
                return False
            best = max(fits, key=lambda p: (p.get("priority", 0), -p["index"]))
            # Not kept: headphones that come back are for music.
            await _run("pw-cli", "set-param", str(entry["id"]), "Profile",
                       json.dumps({"index": best["index"], "save": False}))
            return True
        return False

    async def cards(self):
        """{PipeWire's name: a name to show} of the sound cards on USB, but for
        the iPod. The Raspberry Pi's own outputs are left out."""
        found = {}
        for properties in (await self.sinks()).values():
            node = properties.get("node.name", "")
            if node.startswith("alsa_output.usb-") and not is_ipod(properties):
                name = properties.get("node.description") or properties.get("alsa.card_name") or "USB"
                for ending in (" Analog Stereo", " Digital Stereo (IEC958)", " Pro", " Stereo"):
                    name = name.removesuffix(ending)
                found[node] = name
        return found

    async def name_of(self, kind, begins, mark, fits=lambda properties: True):
        """PipeWire's name of an output or a microphone, once it is there."""
        for _ in range(16):
            for properties in (await self.sinks(kind)).values():
                name = properties.get("node.name", "")
                if name.startswith(begins) and mark in name and fits(properties):
                    return name
            await asyncio.sleep(0.25)
        return None

    async def explain(self):
        """For the journal, when no sound arrives."""
        card = await _run("sh", "-c", "cat /proc/asound/cards; head -3 /proc/asound/card*/pcm*p/sub0/status; "
                                      "wpctl status | sed -n '/Audio/,/Video/p'")
        return (card or b"nothing known").decode(errors="replace")

    async def _wait_for(self, matches, seconds):
        end = time.monotonic() + seconds  # asking takes its time too, on a small board
        while True:
            for node, properties in (await self.sinks()).items():
                if matches(properties):
                    return node
            if time.monotonic() > end:
                return None
            await asyncio.sleep(0.25)

    async def play_to_ipod(self):
        """The iPod as the output of the players: True once it is there."""
        node = await self._wait_for(is_ipod, 30)
        if node is None:
            log.warning("PipeWire shows no iPod output")
            return False
        await _run("wpctl", "set-default", str(node))
        await _run("wpctl", "set-volume", str(node), "1.0")
        return True

    def _leave(self):
        if self.back:
            self.back.close()
        self.back = None

    def at_ipod(self):
        self._leave()
        self.output, self.node, self.name = self.IPOD, None, "iPod"

    async def use_ipod(self):
        """True once the iPod is the output."""
        self.at_ipod()
        return await self.play_to_ipod()

    async def use_bluetooth(self, address, name, by_ipod=False):
        """`by_ipod`: the iPod sends its sound back, and that is what they get."""
        mark = address.replace(":", "_")
        return await self._use(self.BLUETOOTH, name, by_ipod, lambda p: p.get(
            "node.name", "").startswith("bluez_output.") and mark in p.get("node.name", ""))

    async def use_card(self, card, name, by_ipod=False):
        return await self._use(self.USB, name, by_ipod, lambda p: p.get("node.name") == card)

    async def _use(self, output, name, by_ipod, matches):
        node = await self._wait_for(matches, 4)
        if node is None:
            return False
        self._leave()
        if by_ipod:
            self.back = Return((await self.sinks())[node]["node.name"])
            await self.play_to_ipod()
        else:
            await _run("wpctl", "set-default", str(node))
        self.output, self.node, self.name = output, node, name
        await self.set_volume(self.volume)
        return True

    def close(self):
        self._leave()

    async def set_volume(self, percent):
        """Not the iPod's: it sets its own. The wheel sends more steps
        than wpctl keeps up with, so only the last one counts."""
        self.volume = percent
        if self.turning:
            return
        self.turning = True
        try:
            done = None
            while self.output != self.IPOD and self.node and done != self.volume:
                done = self.volume
                await _run("wpctl", "set-volume", str(self.node), f"{done / 100:.2f}")
        finally:
            self.turning = False
