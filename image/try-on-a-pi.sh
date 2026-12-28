#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
# Boots an image once on a running Raspberry Pi 4 or 5 that has another system
# on its card, without writing over that:
#
#   sudo ./try-on-a-pi.sh IMAGE.img [SSH_PUBLIC_KEY]     then: sudo reboot "0 tryboot"
#   sudo ./try-on-a-pi.sh --again      before each start after the first
#   sudo ./try-on-a-pi.sh --clean
#
# The image stays a file on the card. The boot loader takes tryboot.txt for one
# start alone, and an addition to the image's initramfs finds the root in that
# file. After MINUTES (30) it restarts into the system of the card, and a
# watchdog does so when the image does not come up at all.
set -euo pipefail
boot=/boot/firmware folder=ipodtry
[ "$(id -u)" = 0 ] || { echo "Run this with sudo." >&2; exit 1; }
if [ "${1:-}" = --clean ]; then
    rm -rf "${boot:?}/$folder" "$boot/tryboot.txt" /ipod-try.img /ipod-try.log
    exit 0
fi
if [ "${1:-}" = --again ]; then # the same image once more: its first start gave the card a new number
    loop=$(losetup -fP --show -r /ipod-try.img)
    work=$(mktemp -d)
    mount -o ro "${loop}p1" "$work"
    sed 's/$/ loop.max_part=16 panic=20/' "$work/cmdline.txt" > "$boot/$folder/cmdline.txt"
    umount "$work"
    losetup -d "$loop"
    sync
    exit 0
fi
card=$(findmnt -no SOURCE /)
cp --sparse=always "$1" /ipod-try.img
truncate -s 6G /ipod-try.img # a card larger than the image, for the first start to fill
loop=$(losetup -fP --show /ipod-try.img)
work=$(mktemp -d)
mkdir "$work/boot" "$work/root"
mount "${loop}p1" "$work/boot"
mount "${loop}p2" "$work/root"
[ -z "${2:-}" ] || cp "$2" "$work/boot/ssh-key.txt"
# Back to the other system, whatever happens.
cat > "$work/root/etc/systemd/system/try-ends.service" <<EOF
[Service]
ExecStart=/usr/bin/systemctl reboot
EOF
cat > "$work/root/etc/systemd/system/try-ends.timer" <<EOF
[Timer]
OnBootSec=${MINUTES:-30}min
[Install]
WantedBy=timers.target
EOF
ln -sf /etc/systemd/system/try-ends.timer "$work/root/etc/systemd/system/timers.target.wants/try-ends.timer"
rm -rf "${boot:?}/$folder"
mkdir -p "$boot/$folder"
cp "$work"/boot/{kernel8.img,initramfs8,cmdline.txt} "$boot/$folder/"
cp "$work"/boot/bcm271*-rpi-{4,5,cm4,cm5}*.dtb "$boot/$folder/"
cp -r "$work/boot/overlays" "$boot/$folder/"
sed -i 's/$/ loop.max_part=16 panic=20/' "$boot/$folder/cmdline.txt"
truncate -s %4 "$boot/$folder/initramfs8" # another archive begins at such a place
add=$work/add
mkdir -p "$add/scripts/local-top"
cat > "$add/scripts/local-top/ipodtry" <<EOF
#!/bin/sh
[ "\$1" = prereqs ] && exit 0
mkdir -p /host
for n in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20; do
    [ -b $card ] && break
    sleep 0.3
done
mount -t ext4 -o noatime $card /host
/ipodtry/LOADER --library-path /ipodtry /ipodtry/losetup -P /dev/loop0 /host/ipod-try.img 2> /host/ipod-try.log
sleep 0.3
udevadm trigger --subsystem-match=block 2> /dev/null || true
udevadm settle 2> /dev/null || true
{ cat /proc/cmdline; ls -l /dev/loop0* /dev/disk/by-partuuid; blkid; } >> /host/ipod-try.log 2>&1
EOF
chmod +x "$add/scripts/local-top/ipodtry"
mkdir "$add/ipodtry" # losetup, with the libraries it wants
for file in $(command -v losetup) $(ldd "$(command -v losetup)" | grep -o '/[^ ]*'); do
    cp -L "$file" "$add/ipodtry/"
    case $file in *ld-linux*) loader=$(basename "$file") ;; esac
done
sed -i "s|LOADER|$loader|" "$add/scripts/local-top/ipodtry"
mkdir -p "$add/scripts/panic"
printf '#!/bin/sh\n[ "$1" = prereqs ] && exit 0\n{ echo panic; dmesg | tail -60; blkid; } >> /host/ipod-try.log 2>&1\nsync\n' > "$add/scripts/panic/ipodtry"
chmod +x "$add/scripts/panic/ipodtry"
echo '/scripts/panic/ipodtry "$@"' > "$add/scripts/panic/ORDER"
echo '/scripts/local-top/ipodtry "$@"' > "$add/scripts/local-top/ORDER"
(cd "$add" && find . | cpio -o -H newc --quiet) >> "$boot/$folder/initramfs8"
{
    grep -v auto_initramfs "$work/boot/config.txt"
    echo "[all]"
    echo "os_prefix=$folder/"
    echo "initramfs initramfs8 followkernel"
    echo "boot_watchdog_timeout=300"
} > "$boot/tryboot.txt"
umount "$work/boot" "$work/root"
losetup -d "$loop"
rm -rf "$work"
sync
echo "Ready: sudo reboot \"0 tryboot\""
