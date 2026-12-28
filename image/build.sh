#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
# Makes the image to flash: Raspberry Pi OS Lite (64-bit), with the service and
# all it needs, without what a music player has no use for.
#
#   sudo image/build.sh [OUTPUT.img.xz]
#
# Runs on a 64-bit Raspberry Pi or another arm64 Debian, and on a PC with
# binfmt_misc and a static qemu-aarch64 (package qemu-user-static, or its path
# in QEMU). WORK is the place for 8 GB of files, BASE an image that is there
# already. The packages come from Debian and Raspberry Pi as they are that day;
# packages.txt beside the image says which.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
project=$(dirname "$here")
version=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$project/raspberry-pi/ipodlink/__init__.py")
WORK=${WORK:-/var/tmp/ipod-image}
out=${1:-$project/dist/ipod-smart-system-$version-arm64.img.xz}
[ "$(id -u)" = 0 ] || { echo "Run this with sudo." >&2; exit 1; }
mkdir -p "$WORK" "$(dirname "$out")"

# The official image, checked against the sum that comes with it.
if [ -z "${BASE:-}" ]; then
    from=https://downloads.raspberrypi.com/raspios_lite_arm64/images
    release=${RELEASE:-raspios_lite_arm64-2026-12-24}
    file=$(curl -fsSL "$from/$release/" | grep -oE '[0-9a-z-]+arm64-lite\.img\.xz' | sort -u | head -1)
    cd "$WORK"
    [ -f "$file" ] || curl -fLO "$from/$release/$file"
    curl -fsSLO "$from/$release/$file.sha256"
    sha256sum -c "$file.sha256"
    BASE=$WORK/${file%.xz}
    [ -f "$BASE" ] || xz -dk -T0 "$file"
fi

image=$WORK/ipod.img root=$WORK/root
# Taking packages away and bringing others takes most of the time. The image as
# it is after that is kept for the next build with the same lists.
stage=$WORK/packages-$(cat "$here/keep.txt" "$here/packages.sh" "$project/raspberry-pi/install.sh" <(echo "$BASE") |
    sha256sum | head -c 12).img
if [ -f "$stage" ]; then
    cp --sparse=always "$stage" "$image"
else
    cp --sparse=always "$BASE" "$image"
    truncate -s +1200M "$image" # room to work; what stays free goes at the end
    echo ', +' | sfdisk -q -N 2 "$image"
fi
loop=$(losetup -fP --show "$image")
registered=""
clean() {
    set +e
    for place in run dev/pts dev sys proc boot/firmware .; do
        mountpoint -q "$root/$place" && umount "$root/$place"
    done
    losetup -d "$loop" 2> /dev/null
    [ -z "$registered" ] || echo -1 > /proc/sys/fs/binfmt_misc/ipod-aarch64
}
trap clean EXIT
check() { # what let go of it just now may take a moment
    for wait in 1 2 4 8 0; do
        e2fsck -fp "$1" && return
        [ $? = 1 ] && return
        sleep $wait
    done
    return 1
}
check "${loop}p2"
resize2fs "${loop}p2"
mkdir -p "$root"
mount "${loop}p2" "$root"
mount "${loop}p1" "$root/boot/firmware"
mount -t proc proc "$root/proc"
mount -t sysfs -o ro sys "$root/sys"
mount --bind /dev "$root/dev"
mount --bind /dev/pts "$root/dev/pts"
mount -t tmpfs tmpfs "$root/run"

if [ "$(uname -m)" != aarch64 ] && ! chroot "$root" /bin/true 2> /dev/null; then
    qemu=${QEMU:-$(command -v qemu-aarch64-static)}
    # F: the kernel keeps the program open, so that it need not be in the image.
    echo ":ipod-aarch64:M::\\x7fELF\\x02\\x01\\x01\\x00\\x00\\x00\\x00\\x00\\x00\\x00\\x00\\x00\\x02\\x00\\xb7\\x00:\\xff\\xff\\xff\\xff\\xff\\xff\\xff\\x00\\xff\\xff\\xff\\xff\\xff\\xff\\xff\\xff\\xfe\\xff\\xff\\xff:$qemu:F" \
        > /proc/sys/fs/binfmt_misc/register
    registered=yes
fi

resolv=$(readlink "$root/etc/resolv.conf" || true)
rm -f "$root/etc/resolv.conf"
cp -L /etc/resolv.conf "$root/etc/resolv.conf"
printf '#!/bin/sh\nexit 101\n' > "$root/usr/sbin/policy-rc.d" # nothing starts in here
chmod +x "$root/usr/sbin/policy-rc.d"
mkdir -p "$root/tmp/ipod"
cp -r "$project/raspberry-pi" "$project/COPYING" "$project/NOTICE" "$here/files" "$root/tmp/ipod/"
cp "$here/inside.sh" "$here/packages.sh" "$here/keep.txt" "$root/tmp/ipod/"
find "$root/tmp/ipod" -name __pycache__ -prune -exec rm -rf {} +
inside() {
    chroot "$root" /usr/bin/env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin HOME=/root LC_ALL=C.UTF-8 \
        VERSION="$version" bash "/tmp/ipod/$1"
}
if [ ! -f "$stage" ]; then
    inside packages.sh
    sync
    fsfreeze -f "$root"
    rm -f "$WORK"/packages-*.img
    cp --sparse=always "$image" "$stage.new"
    fsfreeze -u "$root"
    mv "$stage.new" "$stage"
fi
inside inside.sh
chroot "$root" dpkg-query -W > "$WORK/packages.txt"

rm -rf "$root/tmp/ipod" "$root/usr/sbin/policy-rc.d" "$root/etc/resolv.conf"
[ -z "$resolv" ] || ln -s "$resolv" "$root/etc/resolv.conf"
find "$root/var/log" "$root/var/cache/apt" "$root/var/lib/apt/lists" -type f -delete
rm -f "$root"/etc/ssh/ssh_host_* "$root/var/lib/systemd/random-seed" "$root/root/.bash_history"
# The word that makes a first start: a number of its own for each card, new keys
# for SSH, and a root that fills the card.
echo uninitialized > "$root/etc/machine-id"
fstrim "$root" || true # what was deleted becomes zeros, which pack well
sync
for place in run dev/pts dev sys proc boot/firmware .; do umount "$root/$place"; done

# As small as it goes, with some room for the first boot, which makes it fill the card.
check "${loop}p2"
least=$(resize2fs -P "${loop}p2" 2> /dev/null | awk '{print $NF}')
blocks=$((least + 60000)) # of 4 KB
resize2fs "${loop}p2" "$blocks"
start=$(sfdisk -d "$image" | awk -F'[=,]' '/img2 :/{gsub(/ /, "", $2); print $2}')
losetup -d "$loop"
echo ", $((blocks * 8))" | sfdisk -q -N 2 "$image"
truncate -s $(((start + blocks * 8) * 512)) "$image"
e2fsck -fn "$image?offset=$((start * 512))" > /dev/null
xz -T0 -6 -c "$image" > "$out"
cp "$WORK/packages.txt" "${out%.img.xz}.packages.txt"
(cd "$(dirname "$out")" && sha256sum "$(basename "$out")")
