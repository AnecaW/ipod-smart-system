/*
 * S5L8702 USB for the iPod-Classic machine.
 *
 * Copyright (c) 2026 iPod Smart System contributors
 *
 * This work is licensed under the terms of the GNU GPL, version 2 or later.
 * See the COPYING file in the top-level directory.
 */
#ifndef HW_ARM_IPOD_CLASSIC_USB_H
#define HW_ARM_IPOD_CLASSIC_USB_H

#include "exec/memory.h"
#include "chardev/char.h"

/* `host` is where a USB host talks to the iPod; see ipod_classic_usb.c. */
void ipod_classic_usb_init(MemoryRegion *sysmem, Chardev *host, qemu_irq irq,
                           qemu_irq external_irq);
/* What the power chip sees: a cable with a host. */
bool ipod_classic_usb_cable(void);
/* ... and the bits of its register INT2 for one that came or went, once. */
uint8_t ipod_classic_usb_take_change(void);

#endif
