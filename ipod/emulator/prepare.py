#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Makes what the emulator loads out of the firmware of one's own iPod:

    prepare.py <reprise.bin> <folder>

reprise.bin is /Reprise/Firmware/reprise.bin of an iPod with RepriseOS. Four
routines are answered for, where the machine is not yet like an iPod. Nothing
of the extension or of the screens is touched."""

import struct
import sys
from pathlib import Path

BASE, HEAD, PAYLOAD = 0x07FF4868, 0x800, 0xA24500
RETURN = 0xE12FFF1E  # bx lr

PATCHES = {
    # The hold switch reads as off: the power chip mixes two readers up.
    0x082DC010: (0xE3A01001, 0xE5801000, 0xE3A00000, RETURN),
    # The disk stays on: this one takes twenty seconds to wake.
    0x081432EC: (0xE3A00000, RETURN),
    # The same mix-up reads as an empty battery: 4000 mV.
    0x0825132C: (0xE3A00EFA, RETURN),
    # The library's signature needs the hardware's SHA-1, which is not there.
    0x0808CC64: (0xE3A00000, RETURN),
}


def main():
    data, folder = bytearray(Path(sys.argv[1]).read_bytes()), Path(sys.argv[2])
    for address, words in PATCHES.items():
        struct.pack_into(f"<{len(words)}I", data, address - BASE, *words)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "firmware.img").write_bytes(data[HEAD:])
    (folder / "payload.img").write_bytes(data[PAYLOAD:])
    print(f"{len(data)} bytes, {len(data) - PAYLOAD} of them RepriseOS")


main()
