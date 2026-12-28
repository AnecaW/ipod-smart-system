# SPDX-License-Identifier: GPL-3.0-only
"""The virtual iPod as a USB device: a USB/IP server that Linux's own
vhci-hcd driver attaches to, so the kernel's USB core, its sound driver and
libusb meet the extension's real descriptors and requests. The standard
requests follow payload/rvx/usb_function.c of RepriseOS."""

import socket
import struct
import threading
import time
from collections import deque

VENDOR, PRODUCT = 0x05AC, 0x1261
BUSID = b"1-1"
EPIPE, ECONNRESET, ENODEV = -32, -104, -19


class UsbipServer:
    def __init__(self, ipod, port=3240, address="127.0.0.1"):
        self.ipod = ipod
        self.listener = socket.create_server((address, port))
        self.port = self.listener.getsockname()[1]
        self.connection = None
        self.write_lock = threading.Lock()
        # An answer and the withdrawal of its request go out whole, one after
        # the other: the kernel hangs up on an answer it no longer expects.
        self.queue_lock = threading.Lock()
        self.waiting_in, self.waiting_sound = deque(), deque()
        self.iso_last = 0.0
        self.alternates = {}
        self.captured = deque(maxlen=60000)  # a minute of packets as they came
        self.configured = False
        self.stats = {"control": 0, "iso_packets": 0, "iso_dropped": 0, "stalls": 0,
                      "iso_gap_ms": 0}
        ipod.on_tick = self._tick
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            connection, _ = self.listener.accept()
            connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            threading.Thread(target=self._session, args=(connection,), daemon=True).start()

    def _exact(self, connection, count):
        data = bytearray()
        while len(data) < count:
            part = connection.recv(count - len(data))
            if not part:
                raise ConnectionError
            data += part
        return bytes(data)

    def _record(self):
        return struct.pack(">256s32sIIIHHHBBBBBB", b"/virtual/ipod", BUSID, 1, 2, 3, VENDOR,
                           PRODUCT, 0x0001, 0xEF, 2, 1, 1, 1, 3)

    def _session(self, connection):
        try:
            _, code, _ = struct.unpack(">HHI", self._exact(connection, 8))
            present = self.ipod.usb_state == 4
            if code == 0x8005:
                body = struct.pack(">I", present)
                if present:
                    body += self._record() + bytes([0xFF, 0x49, 1, 0, 1, 1, 0x20, 0, 1, 2, 0x20, 0])
                connection.sendall(struct.pack(">HHI", 0x0111, 0x0005, 0) + body)
                return
            if code != 0x8003:
                return
            self._exact(connection, 32)
            connection.sendall(struct.pack(">HHI", 0x0111, 0x0003, 0 if present else 1)
                               + (self._record() if present else b""))
            if present:
                self.connection = connection
                self._serve(connection)
        except (ConnectionError, OSError):
            pass
        finally:
            if self.connection is connection:
                self.connection = None
                self.waiting_in.clear()
                self.waiting_sound.clear()
                self.configured = False
                with self.ipod.lock:
                    self.ipod.lib.sim_usb_configure(0)
            connection.close()

    def drop(self):
        """Pulls the cable."""
        connection = self.connection
        if connection:
            connection.shutdown(socket.SHUT_RDWR)

    def _serve(self, connection):
        while True:
            head = self._exact(connection, 48)
            command, number, _, direction, endpoint = struct.unpack_from(">5I", head)
            if command == 2:
                victim = struct.unpack_from(">I", head, 20)[0]
                with self.queue_lock:
                    found = False
                    for queue in (self.waiting_in, self.waiting_sound):
                        for waiting in [u for u in queue if u[0] == victim]:
                            queue.remove(waiting)
                            found = True
                    self._send(struct.pack(">5Ii24x", 4, number, 0, 0, 0, ECONNRESET if found else 0))
                continue
            _, length, _, packets, _ = struct.unpack_from(">5i", head, 20)
            setup = head[40:48]
            data = self._exact(connection, length) if direction == 0 and length else b""
            if endpoint == 0:
                self._control(number, setup, data)
            elif endpoint == 3 and direction == 1:
                self.waiting_in.append((number, length))
            elif endpoint == 1 and direction == 1:
                self.waiting_sound.append((number, length))
            elif endpoint == 2 and direction == 0:
                table = self._exact(connection, 16 * packets)
                self._iso(number, data, table, packets)
            else:
                self._reply(number, EPIPE)

    def _send(self, data):
        connection = self.connection
        if connection:
            with self.write_lock:
                try:
                    connection.sendall(data)
                except OSError:
                    pass

    def _reply(self, number, status, data=b"", length=None, packets=0, table=b""):
        self._send(struct.pack(">5I5i8x", 3, number, 0, 0, 0, status,
                               len(data) if length is None else length, 0, packets, 0)
                   + data + table)

    # Interrupt packets and the iPod's sound, from the iPod's own clock

    def _tick(self):
        for queue, take in ((self.waiting_in, self.ipod.packet), (self.waiting_sound, self.ipod.sound_block)):
            while True:
                with self.queue_lock:
                    if not queue or not (data := take()):
                        break
                    number, _ = queue.popleft()
                    self._reply(number, 0, data)

    # Isochronous packets. usbip_relay.c sends them on a real port's clock,
    # so they go into the ring as they come.

    def _iso(self, number, data, table, packets):
        arrived = time.monotonic()
        if arrived - self.iso_last < 1:
            gap = int((arrived - self.iso_last) * 1000)
            self.stats["iso_gap_ms"] = max(self.stats["iso_gap_ms"], gap)
        self.iso_last = arrived
        answer = b""
        for offset, length, _, _ in struct.iter_unpack(">4I", table):
            packet = data[offset : offset + length]
            self.captured.append(packet)
            taken = self.ipod.iso(packet) if length else 0
            self.stats["iso_packets"] += 1
            self.stats["iso_dropped"] += bool(length) and taken * 4 != length // 4 * 4
            answer += struct.pack(">4I", offset, length, length, 0)
        self._reply(number, 0, length=len(data), packets=packets, table=answer)

    # Endpoint 0

    def _control(self, number, setup, data):
        self.stats["control"] += 1
        kind, request, value, index, length = struct.unpack("<BBHHH", setup)
        answer = self._standard(kind, request, value, index)
        if answer is None:
            result, reply = self.ipod.control(kind, request, value, index, length, data)
            answer = reply if result >= 0 else False
        if answer is False:
            self.stats["stalls"] += 1
            self._reply(number, EPIPE)
        elif kind & 0x80:
            self._reply(number, 0, answer[:length])
        else:
            self._reply(number, 0, length=len(data))

    def _configuration(self, kind):
        buffer = (self._u8 * 256)()
        with self.ipod.lock:
            size = self.ipod.lib.sim_usb_descriptors(buffer)
        return struct.pack("<BBHBBBBB", 9, kind, 9 + size, 3, 1, 0, 0x80, 250) + bytes(buffer[:size])

    from ctypes import c_uint8 as _u8

    def _string(self, index):
        if index == 0:
            return bytes([4, 3, 9, 4])
        names = {1: "Apple Inc.", 2: "iPod", 3: "000A27002ABCDEF1R"}
        text = names.get(index)
        if index >= 0x10:
            raw = self.ipod.lib.sim_usb_string(index - 0x10)
            text = raw.decode() if raw else None
        if text is None:
            return False
        raw = text.encode("utf-16-le")
        return bytes([2 + len(raw), 3]) + raw

    def _standard(self, kind, request, value, index):
        """The core's own answers; None passes to the function, False stalls."""
        if kind == 0x80 and request == 6:
            what, which = value >> 8, value & 255
            if what == 1:
                return struct.pack("<BBHBBBBHHHBBBB", 18, 1, 0x200, 0xEF, 2, 1, 64, VENDOR, PRODUCT,
                                   1, 1, 2, 3, 1)
            if what == 6:
                return struct.pack("<BBHBBBBBB", 10, 6, 0x200, 0xEF, 2, 1, 64, 1, 0)
            if what in (2, 7):
                return self._configuration(what)
            return self._string(which) if what == 3 else False
        if request == 0 and kind in (0x80, 0x81, 0x82):
            return b"\0\0"
        if kind == 0x80 and request == 8:
            return bytes([self.configured])
        if kind == 0x00 and request == 9:
            self.configured = value == 1
            with self.ipod.lock:
                self.ipod.lib.sim_usb_configure(value == 1)
            return b""
        if kind == 0x01 and request == 11:
            if index > 2 or value > (2 if index == 2 else 0):
                return False
            self.alternates[index] = value
            with self.ipod.lock:
                self.ipod.lib.sim_usb_alternate(index, value)
            return b""
        if kind == 0x81 and request == 10:
            return bytes([self.alternates.get(index, 0)])
        if kind & 0x60 == 0 and kind & 0x1F in (0, 2):
            return b"" if not kind & 0x80 else False
        if kind & 0x60 == 0 and not kind & 0x80:
            return False
        return None
