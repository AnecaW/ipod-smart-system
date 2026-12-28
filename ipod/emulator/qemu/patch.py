#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
"""Adds what this project needs to a clone of qemu-ipod-classic: the USB
controller and the mailbox. Safe to run again."""
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
qemu = Path(sys.argv[1])
machine = qemu / "hw/arm/ipod_classic/ipod_classic.c"
meson = qemu / "hw/arm/meson.build"

shutil.copy(HERE / "ipod_classic_usb.c", qemu / "hw/arm/ipod_classic/")
shutil.copy(HERE / "ipod_classic_usb.h", qemu / "include/hw/arm/ipod_classic/")

text = meson.read_text()
if "ipod_classic_usb.c" not in text:
    text = text.replace("'ipod_classic/ipod_classic_wheel.c',",
                        "'ipod_classic/ipod_classic_wheel.c', 'ipod_classic/ipod_classic_usb.c',", 1)
    meson.write_text(text)

text = machine.read_text()
if "ipod_classic_usb.h" not in text:
    include = '#include "hw/arm/ipod_classic/ipod_classic_timer.h"\n'
    call = "    /* Serial console. */\n"
    assert text.count(include) == 1 and text.count(call) == 1
    text = text.replace(include, include + '#include "hw/arm/ipod_classic/ipod_classic_usb.h"\n')
    text = text.replace(call, "    if (serial_hd(2)) { /* a host for the USB port */\n"
                              "        ipod_classic_usb_init(sysmem, serial_hd(2), s5l8702_get_irq(nms, 19),\n"
                              "                              s5l8702_get_irq(nms, 3));\n"
                              "    }\n\n" + call)
    machine.write_text(text)
power = qemu / "hw/arm/ipod_classic/ipod_classic_pmu.c"
text = power.read_text()
if "ipod_classic_usb.h" not in text:
    include = '#include "hw/arm/ipod_classic/ipod_classic_pmu.h"\n'
    status = "        val = PCF5063X_OOCSTAT_HEALTHY;\n"
    register = "    uint8_t val = s->reg[addr];\n"
    assert text.count(include) == text.count(status) == text.count(register) == 1
    text = text.replace(register, register + "\n    if (addr == PCF5063X_REG_INT2) {\n"
                                             "        val |= ipod_classic_usb_take_change();\n    }\n")
    text = text.replace(include, include + '#include "hw/arm/ipod_classic/ipod_classic_usb.h"\n')
    text = text.replace(status, "        /* Bit 2 is power from USB, where Apple's code looks for a cable. */\n"
                                "        val = PCF5063X_OOCSTAT_HEALTHY | (ipod_classic_usb_cable() ? 4 : 0);\n")
    power.write_text(text)
print("patched")
