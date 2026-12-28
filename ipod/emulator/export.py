# SPDX-License-Identifier: GPL-3.0-only
"""Gives the emulated iPod's USB port to a Linux over USB/IP, so that a real
kernel's USB core and sound driver, libusb and the installed service meet
Apple's own USB code with the extension on top.

    export.py <usb socket> [port] [--from-the-start]

On the virtual Raspberry Pi: usbip_relay 10.0.2.2 3240
(virtual-machine/hardware-simulation), which plays the clock of a real port.
The iPod meets a computer when the relay asks for it, not before. As a rule
this program takes Apple's disk itself, and Linux gets the iPod once it is
Wireless. With --from-the-start Linux gets whatever comes, the disk too, and
the relay has to be started again for each arrival."""

import socket
import struct
import sys
import threading

from cable import Cable, Disconnected
from usbport import GONE, STALL, Port

BUSID = b"1-1"
EPIPE, ECONNRESET = -32, -104
SUBMIT, UNLINK, RET_SUBMIT, RET_UNLINK = 1, 2, 3, 4


class Export:
    def __init__(self, path, port=3240, address="127.0.0.1", from_the_start=False):
        self.path, self.port, self.from_the_start = path, None, from_the_start
        self.listener = socket.create_server((address, port))
        self.lock = threading.Lock()
        self.tags = {}  # the number of a transfer: its tag at the port

    def run(self):
        while True:
            connection, _ = self.listener.accept()
            connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            try:
                self._session(connection)
            except (ConnectionError, OSError, Disconnected) as error:
                print("gone:", error, flush=True)
            connection.close()

    @staticmethod
    def _exactly(connection, count):
        data = bytearray()
        while len(data) < count:
            part = connection.recv(count - len(data))
            if not part:
                raise ConnectionError("the other end closed")
            data += part
        return bytes(data)

    def _record(self, device):
        vendor, product, version = struct.unpack_from("<HHH", device, 8)
        return struct.pack(">256s32sIIIHHHBBBBBB", b"/emulated/ipod", BUSID, 1, 2, 3, vendor,
                           product, version, *device[4:7], 1, device[17], 3)

    def _session(self, connection):
        _, code, _ = struct.unpack(">HHI", self._exactly(connection, 8))
        if code != 0x8003:
            return
        self._exactly(connection, 32)
        if not self.port and self.from_the_start:
            self.port = Port(self.path)
        elif not self.port:
            self.cable = Cable(self.path)
            self.port = self.cable.port
        if self.from_the_start:
            if not self.port.wait(True, 30):
                raise Disconnected("no iPod")
            self.port.reset()
        else:
            self.cable.find()
        device = self.port.control(0x80, 6, 0x0100, length=18)
        connection.sendall(struct.pack(">HHI", 0x0111, 0x0003, 0) + self._record(device))
        print("attached", flush=True)
        threading.Thread(target=self._until_it_leaves, args=(connection,), daemon=True).start()
        while True:
            head = self._exactly(connection, 48)
            command, number, _, direction, endpoint = struct.unpack_from(">5I", head)
            if command == UNLINK:
                self._unlink(connection, number, struct.unpack_from(">I", head, 20)[0])
                continue
            _, length, _, packets, _ = struct.unpack_from(">5i", head, 20)
            data = self._exactly(connection, length) if not direction and length else b""
            if endpoint == 2 and not direction:
                self._stream(connection, number, data, self._exactly(connection, 16 * packets))
                continue
            if endpoint == 0:
                self._submit(connection, number, b"C", 0, head[40:48] + data, len(data))
            elif direction:
                self._submit(connection, number, b"I", endpoint, struct.pack("<I", length), 0)
            else:
                self._submit(connection, number, b"O", endpoint, data, len(data))

    def _until_it_leaves(self, connection):
        self.port.wait(False, None)
        try:
            connection.shutdown(socket.SHUT_RDWR)  # the relay ends, and Linux sees it go
        except OSError:
            pass

    def _send(self, connection, data):
        with self.lock:
            try:
                connection.sendall(data)
            except OSError:
                pass

    def _submit(self, connection, number, kind, endpoint, data, sent):
        def done(status, reply):
            self.tags.pop(number, None)
            code = {0: 0, STALL: EPIPE, GONE: ECONNRESET}[status]
            self._send(connection, struct.pack(">5I5i8x", RET_SUBMIT, number, 0, 0, 0, code,
                                               len(reply) or sent, 0, 0, 0) + reply)

        self.tags[number] = self.port.submit(kind, endpoint, data, done)

    def _unlink(self, connection, number, victim):
        tag = self.tags.pop(victim, None)
        if tag is not None:
            self.port.waiting.pop(tag, None)
            self.port.unlink(tag)
        self._send(connection, struct.pack(">5Ii24x", RET_UNLINK, number, 0, 0, 0,
                                           0 if tag is None else ECONNRESET))

    def _stream(self, connection, number, data, table):
        answer = b""
        for offset, length, _, _ in struct.iter_unpack(">4I", table):
            if length:
                self.port.stream(2, data[offset : offset + length])
            answer += struct.pack(">4I", offset, length, length, 0)
        self._send(connection, struct.pack(">5I5i8x", RET_SUBMIT, number, 0, 0, 0, 0, len(data), 0,
                                           len(table) // 16, 0) + answer)


if __name__ == "__main__":
    words = [word for word in sys.argv[1:] if word != "--from-the-start"]
    Export(words[0], int(words[1]) if len(words) > 1 else 3240,
           from_the_start="--from-the-start" in sys.argv).run()
