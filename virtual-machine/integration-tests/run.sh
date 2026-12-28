#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
# Runs the integration tests on the virtual Raspberry Pi: boots it, installs
# the service as on a real one, builds the virtual iPod for ARM64 and starts
# pytest there. run.sh [pytest arguments]
#
#   SDK, EXTENSIONS   RepriseOS' rvx-sdk folder and extensions repository
#   PYTHON            a Python with ziglang; python3 by default
#   TARGET            user@host of a real 64-bit Raspberry Pi to use instead
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd); root=$(cd "$here/../.." && pwd)
python=${PYTHON:-python3}
. "$root/virtual-machine/qemu/env.sh"
if [ -n "${TARGET:-}" ]; then
    pi() { ssh "$TARGET" "$@"; }
    copy() { scp -q "$1" "$TARGET:$2"; }
else
    ( cd "$root/virtual-machine/qemu" && ./start.sh )
    pi() { vm_ssh "$@"; }
    copy() { vm_scp -q "$1" "ipod@127.0.0.1:$2"; }
    for _ in $(seq 40); do pi -n true 2> /dev/null && break; sleep 5; done
fi
out=$IPOD_VM_HOME/arm64; mkdir -p "$out"
"$python" "$root/ipod/simulator/build.py" "$SDK" "$EXTENSIONS" "$out/ipod.so" --arm64 > /dev/null
"$python" -m ziglang cc -target aarch64-linux-musl -O2 -static -o "$out/usbip_relay" \
    "$root/virtual-machine/hardware-simulation/usbip_relay.c"
tar --exclude=__pycache__ -C "$root" -czf "$out/deploy.tgz" raspberry-pi ipod/simulator \
    ipod/extensions/wireless/assets COPYING NOTICE virtual-machine -C "$out" ipod.so usbip_relay
copy "$out/deploy.tgz" deploy.tgz
pi -n "sudo pkill usbip_relay; sudo rm -rf deploy && mkdir deploy && tar xzf deploy.tgz -C deploy"
if [ -z "${SKIP_INSTALL:-}" ]; then
    pi -n "sudo deploy/raspberry-pi/install.sh | tail -1"
    pi -n "dpkg -s python3-pytest python3-soundfile hostapd dnsmasq-base bluez-test-tools iw > /dev/null 2>&1 ||
        sudo apt-get install -y --no-install-recommends python3-pytest python3-soundfile hostapd dnsmasq-base bluez-test-tools iw | tail -1"
fi
pi -n "cd deploy/virtual-machine/integration-tests && sudo IPOD_SIM=\$HOME/deploy/ipod.so \
    python3 -m pytest -p no:cacheprovider $*"
