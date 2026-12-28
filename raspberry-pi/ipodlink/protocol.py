# SPDX-License-Identifier: GPL-3.0-only
"""Messages of protocol/specification/PROTOCOL.md: building, checking, cutting
into USB segments and putting packets together again."""

import struct
from dataclasses import dataclass

from . import protocol_ids as ids


class ProtocolError(Exception):
    pass


def crc16(data, crc=0xFFFF):
    """CRC-16/CCITT-FALSE."""
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = (crc << 1 ^ 0x1021 if crc & 0x8000 else crc << 1) & 0xFFFF
    return crc


@dataclass
class Message:
    type: int
    id: int
    payload: bytes


def encode(kind, payload=b"", message_id=0):
    if len(payload) + ids.HEADER_BYTES > ids.MESSAGE_MAX:
        raise ProtocolError(f"message {kind:#x} is too long: {len(payload)} bytes")
    head = struct.pack("<BBHH", ids.MAJOR, kind, message_id, len(payload))
    return head + struct.pack("<H", crc16(payload, crc16(head))) + payload


def decode(data):
    if len(data) < ids.HEADER_BYTES:
        raise ProtocolError("short message")
    major, kind, message_id, length, crc = struct.unpack_from("<BBHHH", data)
    payload = bytes(data[ids.HEADER_BYTES :])
    if major != ids.MAJOR:
        raise ProtocolError(f"protocol version {major}")
    if length != len(payload) or crc != crc16(payload, crc16(data[:6])):
        raise ProtocolError("damaged message")
    return Message(kind, message_id, payload)


def segments(message):
    """The (wValue, data) pairs that carry a message to the iPod."""
    step = ids.SEGMENT_OUT
    count = (len(message) + step - 1) // step
    for n in range(count):
        last = ids.SEND_LAST if n == count - 1 else 0
        yield n | last, message[n * step : (n + 1) * step]


class Assembler:
    """Puts the iPod's interrupt packets together."""

    def __init__(self):
        self.data, self.next = b"", 0

    def feed(self, packet):
        """The message a packet completes, or None."""
        part = packet[0] & ~ids.PACKET_LAST
        if part == 0:
            self.data, self.next = b"", 0
        if part != self.next:
            self.data, self.next = b"", 0
            raise ProtocolError("packet out of order")
        self.data += bytes(packet[1:])
        self.next += 1
        if not packet[0] & ids.PACKET_LAST:
            return None
        data, self.data, self.next = self.data, b"", 0
        return decode(data)


class Reader:
    def __init__(self, data):
        self.data, self.at = data, 0

    def _take(self, form, size):
        if self.at + size > len(self.data):
            raise ProtocolError("payload ends early")
        (value,) = struct.unpack_from(form, self.data, self.at)
        self.at += size
        return value

    def u8(self):
        return self._take("<B", 1)

    def u16(self):
        return self._take("<H", 2)

    def u32(self):
        return self._take("<I", 4)

    def text(self):
        size = self.u8()
        if self.at + size > len(self.data):
            raise ProtocolError("payload ends early")
        value = self.data[self.at : self.at + size]
        self.at += size
        return value.decode("utf-8", "replace")


class Writer:
    def __init__(self):
        self.data = bytearray()

    def u8(self, value):
        self.data += struct.pack("<B", max(0, min(255, int(value))))
        return self

    def u16(self, value):
        self.data += struct.pack("<H", max(0, min(0xFFFF, int(value))))
        return self

    def u32(self, value):
        self.data += struct.pack("<I", max(0, min(0xFFFFFFFF, int(value))))
        return self

    def text(self, value, limit=255):
        raw = (value or "").encode("utf-8")
        if len(raw) > limit:
            raw = raw[:limit].decode("utf-8", "ignore").encode("utf-8")
        self.data += bytes([len(raw)]) + raw
        return self

    def raw(self, value):
        self.data += value
        return self

    def __bytes__(self):
        return bytes(self.data)

    def __len__(self):
        return len(self.data)
