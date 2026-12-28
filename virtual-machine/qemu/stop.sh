#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
# Shuts the virtual Raspberry Pi down cleanly. The emulated board cannot turn
# itself off: its kernel stops with a panic once everything is written, and
# that is when QEMU may go.
set -euo pipefail
cd "$(dirname "$0")"; . ./env.sh
[ -f "$VM/qemu.pid" ] || exit 0
pid=$(cat "$VM/qemu.pid")
vm_ssh sudo systemctl poweroff || true
for _ in $(seq 60); do
    kill -0 "$pid" 2> /dev/null || break
    grep -aqE 'Attempted to kill init|Power down' "$VM/serial0.log" && break
    sleep 1
done
kill "$pid" 2> /dev/null || true
rm -f "$VM/qemu.pid"
