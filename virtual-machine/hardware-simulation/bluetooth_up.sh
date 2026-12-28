#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
# Virtual Bluetooth with BlueZ' own btvirt: two controllers in one ether. The
# first is this Raspberry Pi's; virtual_headphones.py uses the second. Root.
# PipeWire plays the headphones' part too, and with two controllers at once it
# now and then misses one: headphones without sound. Then they come again.
set -euo pipefail
if [ "${1:-}" = down ]; then pkill btvirt || true; exit 0; fi

offers() { # controller, the start of a service's UUID
    busctl get-property org.bluez "/org/bluez/$1" org.bluez.Adapter1 UUIDs 2> /dev/null | grep -q "$2"
}

modprobe hci_vhci
for _ in 1 2 3 4 5 6; do
    pkill btvirt || true
    setsid sh -c 'btvirt -B -l2; echo "btvirt ended: $?"' > /run/btvirt.log 2>&1 < /dev/null &
    sleep 2
    systemctl stop bluetooth
    rm -rf /var/lib/bluetooth/00:AA:01:* # what they were paired with before
    systemctl start bluetooth
    for _ in $(seq 20); do
        if offers hci0 0000110a && offers hci1 0000110b; then
            ls /sys/class/bluetooth
            exit 0
        fi
        sleep 0.25
    done
    echo "PipeWire missed a controller; once more" >&2
done
echo "PipeWire offers no sound on both controllers" >&2
exit 1
