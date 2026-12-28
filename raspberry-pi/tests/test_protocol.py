# SPDX-License-Identifier: GPL-3.0-only
import pytest

from ipodlink import protocol
from ipodlink import protocol_ids as ids


def test_crc_is_ccitt_false():
    assert protocol.crc16(b"123456789") == 0x29B1


@pytest.mark.parametrize("size", [0, 1, 55, 56, 57, 63, 64, 500, ids.MESSAGE_MAX - 8])
def test_messages_survive_segments(size):
    message = protocol.encode(ids.Evt.LIST, bytes(i & 255 for i in range(size)), 77)
    parts = list(protocol.segments(message))
    assert all(1 <= len(d) <= ids.SEGMENT_OUT for _, d in parts)
    assert parts[-1][0] & ids.SEND_LAST and [v & 0x7FFF for v, _ in parts] == list(range(len(parts)))
    decoded = protocol.decode(b"".join(d for _, d in parts))
    assert (decoded.type, decoded.id, len(decoded.payload)) == (ids.Evt.LIST, 77, size)


def test_damage_is_found():
    message = bytearray(protocol.encode(1, b"payload"))
    for at in range(len(message)):
        damaged = bytearray(message)
        damaged[at] ^= 0x10
        with pytest.raises(protocol.ProtocolError):
            protocol.decode(bytes(damaged))


def test_packets_out_of_order_are_dropped_and_the_next_message_arrives():
    message = protocol.encode(5, bytes(150), 3)
    packets = [bytes([n | (0x80 if (n + 1) * 63 >= len(message) else 0)]) + message[n * 63 : n * 63 + 63]
               for n in range((len(message) + 62) // 63)]
    assembler = protocol.Assembler()
    assert assembler.feed(packets[0]) is None
    with pytest.raises(protocol.ProtocolError):
        assembler.feed(packets[2])
    for packet in packets[:-1]:
        assert assembler.feed(packet) is None
    assert assembler.feed(packets[-1]).id == 3


def test_text_is_cut_between_characters():
    assert protocol.Reader(bytes(protocol.Writer().text("\u00e9" * 100, 63))).text() == "\u00e9" * 31
