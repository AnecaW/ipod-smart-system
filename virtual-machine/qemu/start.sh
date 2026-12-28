#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
# Boots the virtual Raspberry Pi 3B: the official kernel, device tree and
# root file system on QEMU's raspi3b board. SSH is on 127.0.0.1:$SSH_PORT.
# QEMU's board does not complete the Pi's hardware watchdog, and the initramfs
# waits for it forever, so the virtual boot alone leaves that driver out.
# Its SD card erases block by block, so fstrim would stall the disk for hours;
# there is no boot EEPROM either. The first boot gives the disk another
# number, so the root is named by its place and not by the PARTUUID of
# cmdline.txt.
set -euo pipefail
cd "$(dirname "$0")"; . ./env.sh
cd "$VM"
if [ -f qemu.pid ] && kill -0 "$(cat qemu.pid)" 2> /dev/null; then
    echo "already running"; exit 0
fi
setsid qemu-system-aarch64 -M raspi3b -cpu cortex-a53 -smp 4 -m 1G \
    -accel tcg,thread=multi,tb-size=1024 \
    -kernel kernel8.img -dtb bcm2710-rpi-3-b.dtb -initrd initramfs8 \
    -append "console=ttyAMA1,115200 root=/dev/mmcblk0p2 rootfstype=ext4 fsck.repair=yes rootwait resize initcall_blacklist=bcm2835_wdt_driver_init systemd.mask=fstrim.service systemd.mask=fstrim.timer systemd.mask=rpi-eeprom-update.service systemd.mask=udisks2.service ${VM_APPEND:-}" \
    -drive file=disk.qcow2,if=sd,format=qcow2,cache=unsafe \
    -netdev user,id=net0,hostfwd=tcp:127.0.0.1:"$SSH_PORT"-:22 -device usb-net,netdev=net0 \
    -display none -serial file:"$VM/serial0.log" -serial file:"$VM/serial1.log" \
    -monitor unix:"$VM/monitor.sock",server,nowait -no-reboot \
    > qemu.log 2>&1 < /dev/null &
echo $! > qemu.pid
echo "started, pid $(cat qemu.pid)"
