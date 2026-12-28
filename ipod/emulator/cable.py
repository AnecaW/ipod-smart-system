# SPDX-License-Identifier: GPL-3.0-only
"""The Raspberry Pi's end of the emulated iPod's USB cable: what Linux does with
the iPod, and the calls of ipodlink.transport.UsbDevice on top of it. The
extension runs with its own USB driver here, on Apple's."""

import logging
import struct
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "raspberry-pi"))

from ipodlink import protocol  # noqa: E402
from ipodlink import protocol_ids as ids  # noqa: E402
from ipodlink.transport import Disconnected  # noqa: E402
from usbport import Gone, Port, Stall  # noqa: E402

log = logging.getLogger("cable")
STREAM = 2  # the interface with the sound
EVENTS, SOUND_BACK = 0x83, 0x81


def is_wireless(configuration):
    at = 0
    while at < len(configuration):
        if configuration[at + 1] == 4 and tuple(configuration[at + 5 : at + 8]) == (
                ids.INTERFACE_CLASS, ids.INTERFACE_SUBCLASS, ids.INTERFACE_PROTOCOL):
            return True
        at += configuration[at]
    return False


class Cable:
    """A thread does what Linux does with whatever comes to the bus. The iPod
    comes as Apple's disk; once that is taken the extension has it come again,
    as Wireless."""

    def __init__(self, path):
        self.port = Port(path)
        self.wireless = 0  # the arrival that was one
        self.gives_sound = False
        self.looked = threading.Condition()
        threading.Thread(target=self._kernel, daemon=True).start()

    def _kernel(self):
        seen = 0
        while True:
            with self.port.changed:
                self.port.changed.wait_for(lambda: self.port.connected and self.port.arrivals != seen)
                seen = self.port.arrivals
            try:
                _, configuration = self.port.enumerate()
                self.port.configure()
            except (Gone, Stall, TimeoutError) as error:
                log.debug("it left while it was looked at: %s", type(error).__name__)
                continue
            log.debug("it came as %s", "Wireless" if is_wireless(configuration) else "a disk")
            with self.looked:
                self.wireless = seen if is_wireless(configuration) else 0
                self.gives_sound = bytes((7, 5, SOUND_BACK, 2)) in configuration
                self.looked.notify_all()

    def _there(self):
        return self.wireless == self.port.arrivals and self.port.connected

    def find(self):
        """What UsbTransport calls until an iPod is there."""
        with self.looked:
            if not self.looked.wait_for(self._there, 15):
                raise Disconnected("no iPod in Wireless mode")
        return Device(self.port, self.gives_sound)


class Device:
    def __init__(self, port, gives_sound=False):
        self.port, self.gives_sound, self.tone = port, gives_sound, None

    def _request(self, *arguments, **options):
        try:
            return self.port.control(*arguments, **options)
        except (Gone, TimeoutError) as error:
            raise Disconnected(type(error).__name__) from error

    def reset(self):
        info = self._request(0xA1, ids.REQUEST_INFO, length=8)
        if info[0] != ids.MAJOR:
            raise Disconnected("another protocol")
        self._request(0x21, ids.REQUEST_RESET)

    def send(self, message):
        end = time.monotonic() + 4
        for value, data in protocol.segments(message):
            while True:
                try:
                    self._request(0x21, ids.REQUEST_SEND, value, data=data)
                    break
                except Stall:
                    if time.monotonic() > end:
                        raise Disconnected("the inbox stays full") from None
                    time.sleep(0.004)

    def receive(self):
        try:
            return self.port.read(EVENTS, ids.PACKET_IN, seconds=2)
        except TimeoutError:
            return None
        except (Gone, Stall) as error:
            raise Disconnected(type(error).__name__) from error

    def receive_sound(self):
        try:
            return self.port.read(SOUND_BACK, ids.SOUND_BACK, seconds=1)
        except TimeoutError:
            return None
        except (Gone, Stall) as error:
            raise Disconnected(type(error).__name__) from error

    def sound(self, rate, frames=b""):
        """A stream as snd-usb-audio sends it: a packet each millisecond.
        `frames` is 16-bit stereo, played over and over; rate 0 ends it."""
        if self.tone:
            self.tone.set()
            self.tone = None
        self._request(0x01, 11, {0: 0, 44100: 1, 48000: 2}[rate], STREAM)
        if not rate:
            return
        stop = self.tone = threading.Event()

        def play():
            number, sent, begin = 0, 0, time.monotonic()
            while not stop.is_set():
                while number < (time.monotonic() - begin) * 1000:
                    number += 1
                    at, count = sent * 4 % len(frames), number * rate // 1000 - sent
                    self.port.stream(STREAM, (frames[at:] + frames)[: count * 4])
                    sent += count
                time.sleep(0.001)

        threading.Thread(target=play, daemon=True).start()

    def close(self):
        if self.tone:
            self.tone.set()


def sine(rate, hertz=441, level=0.25):
    """A whole number of waves of a tone in both channels."""
    import math

    count = rate // hertz * 10
    return b"".join(struct.pack("<hh", *[int(32767 * level * math.sin(
        2 * math.pi * hertz * i / rate))] * 2) for i in range(count))


def main():
    """A computer that takes what the iPod offers and says nothing, as a PC does:

        cable.py <socket> [SECONDS ...]    the cable goes out after the first,
                                           in again after the second, and so on"""
    logging.basicConfig(level=logging.DEBUG, format="%(asctime)s %(name)s %(message)s")
    cable, there = Cable(sys.argv[1]), True
    for seconds in sys.argv[2:]:
        time.sleep(float(seconds))
        there = not there
        log.info("the cable goes %s", "in" if there else "out")
        cable.port.cable(there)
    threading.Event().wait()


if __name__ == "__main__":
    main()
