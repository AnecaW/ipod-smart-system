# SPDX-License-Identifier: GPL-3.0-only
"""The cable of the emulated iPod: port_mailbox.c of the extension at one end,
the service's transport at the other. A frame is a letter, two bytes of length
and that many bytes of data; port_mailbox.c lists the letters."""

import queue
import socket
import struct
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "raspberry-pi"))

from ipodlink import protocol  # noqa: E402
from ipodlink import protocol_ids as ids  # noqa: E402
from ipodlink.transport import Disconnected  # noqa: E402

DISK, CHARGE, FUNCTION = range(3)  # rv_usb_mode
ANSWER_S = 3


class Mailbox:
    """The machine's second serial port. One for as long as it runs."""

    def __init__(self, path):
        self.socket = socket.socket(socket.AF_UNIX)
        self.socket.connect(str(path))
        self.answers, self.packets, self.modes = queue.Queue(), queue.Queue(), queue.Queue()
        self.lock = threading.Lock()  # one request at a time, as on endpoint 0
        self.device = None
        threading.Thread(target=self._read, daemon=True).start()

    def _exactly(self, count):
        data = b""
        while len(data) < count:
            part = self.socket.recv(count - len(data))
            if not part:
                raise EOFError("the machine stopped")
            data += part
        return data

    def _read(self):
        try:
            while True:
                kind, length = struct.unpack("<cH", self._exactly(3))
                data = self._exactly(length)
                {b"R": self.answers, b"I": self.packets, b"M": self.modes}[kind].put(data)
        except (EOFError, OSError):
            self.answers.put(None)
            self.packets.put(None)

    @staticmethod
    def frame(kind, data=b""):
        return kind + struct.pack("<H", len(data)) + data

    def tell(self, *frames):
        self.socket.sendall(b"".join(frames))

    def plug(self, seconds=5):
        """Puts the cable in; the mode the iPod chooses, or None."""
        while not self.modes.empty():
            self.modes.get()
        self.tell(self.frame(b"P", b"\x00"), self.frame(b"P", b"\x01"))
        try:
            return self.modes.get(timeout=seconds)[0]
        except queue.Empty:
            return None

    def unplug(self):
        self.tell(self.frame(b"P", b"\x00"))

    def requests(self, *setups):
        """Control requests of (type, request, value, index, length, data),
        sent together since the iPod looks at its mailbox a hundred times a
        second. A list of (result, reply)."""
        with self.lock:
            while not self.answers.empty():
                self.answers.get()
            self.tell(*(self.frame(b"C", struct.pack("<BBHHH", *setup[:5]) + setup[5])
                        for setup in setups))
            found = []
            for _ in setups:
                try:
                    answer = self.answers.get(timeout=ANSWER_S)
                except queue.Empty:
                    answer = None
                if answer is None:
                    raise Disconnected("the iPod does not answer")
                found.append((struct.unpack_from("<h", answer)[0], answer[2:]))
            return found

    def find(self):
        """What UsbTransport calls until an iPod is there."""
        if self.plug() != FUNCTION:
            raise Disconnected("the iPod offers no Wireless")
        self.tell(self.frame(b"A", b"\x01"))
        return Device(self)


class Device:
    """One connection, with the calls of ipodlink.transport.UsbDevice."""

    def __init__(self, mailbox):
        self.mailbox = mailbox
        while not mailbox.packets.empty():
            mailbox.packets.get()

    def reset(self):
        (result, info), = self.mailbox.requests((0xA1, ids.REQUEST_INFO, 0, 0, 8, b""))
        if result != 8 or info[0] != ids.MAJOR:
            raise Disconnected("another protocol")
        (result, _), = self.mailbox.requests((0x21, ids.REQUEST_RESET, 0, 0, 0, b""))
        if result < 0:
            raise Disconnected("reset refused")

    def send(self, message):
        parts = list(protocol.segments(message))
        end = time.monotonic() + 4
        while parts:
            answers = self.mailbox.requests(*((0x21, ids.REQUEST_SEND, value, 0, len(data), data)
                                              for value, data in parts))
            taken = next((i for i, (result, _) in enumerate(answers) if result < 0), len(parts))
            parts = parts[taken:]
            if parts and time.monotonic() > end:
                raise Disconnected("the inbox stays full")

    def receive(self):
        try:
            packet = self.mailbox.packets.get(timeout=2)
        except queue.Empty:
            return None
        if packet is None:
            raise Disconnected("the machine stopped")
        return packet

    def sound(self, rate):
        """What snd-usb-audio does when a stream begins; 0 ends it."""
        alternate = {0: 0, 44100: 1, 48000: 2}[rate]
        self.mailbox.tell(self.mailbox.frame(b"S", bytes((2, alternate))))

    def close(self):
        self.mailbox.tell(self.mailbox.frame(b"A", b"\x00"))
