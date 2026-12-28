# SPDX-License-Identifier: GPL-3.0-only
"""The USB port of the emulated iPod: this program is the host at the other end
of its cable. qemu/ipod_classic_usb.c describes what goes over the socket."""

import itertools
import queue
import socket
import struct
import threading
import time

STALL, GONE = 1, 2
HIGH, FULL = 0, 1


class Stall(Exception):
    """The iPod refused the request."""


class Gone(Exception):
    """The iPod left the bus, or the bus was reset."""


class Port:
    def __init__(self, path):
        self.socket = socket.socket(socket.AF_UNIX)
        self.socket.connect(str(path))
        self.tags, self.waiting = itertools.count(1), {}
        self.lock = threading.Lock()
        self.connected, self.changed = False, threading.Condition()
        self.arrivals = 0  # times the iPod has come to the bus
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
                kind, status, tag, length = struct.unpack("<cBxxII", self._exactly(12))
                data = self._exactly(length)
                if kind == b"D":
                    done = self.waiting.pop(tag, None)
                    if done:
                        done(status, data)
                else:
                    with self.changed:
                        self.arrivals += bool(status) and not self.connected
                        self.connected = bool(status)
                        self.changed.notify_all()
        except (EOFError, OSError):
            for done in list(self.waiting.values()):
                done(GONE, b"")

    def send(self, kind, endpoint=0, data=b"", tag=0):
        with self.lock:
            self.socket.sendall(struct.pack("<cBxxII", kind, endpoint, tag, len(data)) + data)

    def submit(self, kind, endpoint, data, done):
        """Starts a transfer; done(status, data) runs on the reading thread."""
        tag = next(self.tags)
        self.waiting[tag] = done
        self.send(kind, endpoint, data, tag)
        return tag

    def unlink(self, tag):
        self.send(b"U", tag=tag)

    def _transfer(self, kind, endpoint, data, seconds):
        answer = queue.Queue()
        tag = self.submit(kind, endpoint, data, lambda *result: answer.put(result))
        try:
            status, reply = answer.get(timeout=seconds)
        except queue.Empty:
            self.unlink(tag)
            raise TimeoutError(f"no answer from endpoint {endpoint}") from None
        if status == STALL:
            raise Stall
        if status == GONE:
            raise Gone
        return reply

    # What a host does

    def wait(self, connected=True, seconds=30):
        with self.changed:
            return self.changed.wait_for(lambda: self.connected == connected, seconds)

    def cable(self, there):
        self.send(b"V", int(there))

    def reset(self, speed=HIGH):
        self.send(b"R", speed)
        time.sleep(0.05)

    def control(self, kind, request, value=0, index=0, data=b"", length=None, seconds=5):
        """A request; `length` for one that reads."""
        setup = struct.pack("<BBHHH", kind, request, value, index,
                            len(data) if length is None else length)
        return self._transfer(b"C", 0, setup + data, seconds)

    def read(self, endpoint, length, seconds=5):
        return self._transfer(b"I", endpoint & 15, struct.pack("<I", length), seconds)

    def write(self, endpoint, data, seconds=5):
        return self._transfer(b"O", endpoint, data, seconds)

    def stream(self, endpoint, packet):
        """An isochronous packet: nobody hears whether it arrived."""
        self.send(b"Z", endpoint, packet)

    # What every host does with a device

    def enumerate(self, address=1):
        """Up to where a system reads what the device is: its descriptors."""
        self.reset()
        self.control(0x80, 6, 0x0100, length=64)
        self.reset()
        self.control(0x00, 5, address)
        device = self.control(0x80, 6, 0x0100, length=18)
        head = self.control(0x80, 6, 0x0200, length=9)
        configuration = self.control(0x80, 6, 0x0200, length=struct.unpack_from("<H", head, 2)[0])
        return device, configuration

    def string(self, index):
        data = self.control(0x80, 6, 0x0300 | index, 0x0409, length=255)
        return data[2:].decode("utf-16-le")

    def configure(self, value=1):
        self.control(0x00, 9, value)
