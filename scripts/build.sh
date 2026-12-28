#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
# Makes both halves: dist/wireless.rvx for the iPod and
# dist/ipodlink-raspberry-pi.tar.gz for the Raspberry Pi.
set -euo pipefail
. "$(dirname "$0")/env.sh"
"$PYTHON" "$root/protocol/generate.py" --check
work=$IPOD_VM_HOME/build; dist=$root/dist
rm -rf "$work"; mkdir -p "$work" "$dist"
# On a Linux file system: make on a Windows drive is slow.
cp -r "$root/ipod" "$work/ipod"
make -s -C "$work/ipod/extensions/wireless" SDK="$SDK"
package=$(find "$work/ipod/extensions/wireless/build" -name '*.rvx' | head -1)
cp "$package" "$dist/wireless.rvx"
make -s -C "$work/ipod/extensions/lock-screen" SDK="$SDK"
cp "$work/ipod/extensions/lock-screen/build/lock-screen.rvx" "$dist/lock-screen.rvx"
folder=$work/ipodlink-raspberry-pi
mkdir "$folder"
cp -r "$root/raspberry-pi/ipodlink" "$root/raspberry-pi/system" "$folder/"
install -m755 "$root/raspberry-pi/install.sh" "$root/raspberry-pi/uninstall.sh" "$folder/"
cp "$root/COPYING" "$root/NOTICE" "$folder/"
find "$folder" -name __pycache__ -prune -exec rm -rf {} +
find "$folder" -type d -exec chmod 755 {} + ; find "$folder" -type f ! -name '*.sh' ! -name 'ipodlink-get-soloist' -exec chmod 644 {} +
# The same source gives the same bytes: no names, and one time for all files.
when=${SOURCE_DATE_EPOCH:-$(git -C "$root" log -1 --format=%ct 2> /dev/null || echo 0)}
tar --owner=0 --group=0 --sort=name --mtime="@$when" -C "$work" -cf - ipodlink-raspberry-pi | gzip -n9 \
    > "$dist/ipodlink-raspberry-pi.tar.gz"
( cd "$dist" && sha256sum wireless.rvx lock-screen.rvx ipodlink-raspberry-pi.tar.gz | tee SHA256SUMS )
