#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
# The iPod's firmware in QEMU, for looking at the real screens (README.md).
#
#   run.sh start [--mailbox]        --mailbox for an extension built with
#                                   PORT=mailbox, else a cable on its USB port
#   run.sh stop
#   run.sh put FILE /PATH/ON/IPOD   straight into the disk image
#
#   EMULATOR   the folder with firmware.img, payload.img and disk.img; what
#              runs is in its folder run
#   QEMU       the patched qemu-ipod-classic, built
#   KEEP=1     the disk keeps what the iPod writes
set -euo pipefail
emulator=${EMULATOR:-/var/tmp/ipod-smart-system/emulator}
qemu=${QEMU:-$emulator/qemu-ipod-classic}
run=$emulator/run
# Where mkdisk6g4k.py puts the FAT32 partition, in blocks of 4 KB.
partition=$((23381 * 4096))
case ${1:-} in
start)
    mkdir -p "$run"
    rm -f "$run"/{monitor,mailbox,usb}
    port=(-serial null -serial null -serial "unix:$run/usb,server,nowait")
    [ "${2:-}" = --mailbox ] && port=(-serial null -serial "unix:$run/mailbox,server,nowait")
    snapshot=(-snapshot)
    [ -n "${KEEP:-}" ] && snapshot=()
    # AUDIOPACE: the sound goes at its own rate; without it Apple's sound task
    # stands still, and with it whoever stops the output.
    AUDIOPACE=1 DISP_ALPHA=1 PMUCHARGER=1 setsid "$qemu/build/qemu-system-arm" -M iPod-Classic \
        -kernel "$emulator/firmware.img" \
        -device loader,file="$emulator/payload.img",addr=0x08b3c000,force-raw=on \
        -drive if=ide,format=raw,file="$emulator/disk.img",file.locking=off "${snapshot[@]}" \
        -display none "${port[@]}" -monitor "unix:$run/monitor,server,nowait" \
        > "$run/out.log" 2> "$run/err.log" < /dev/null &
    echo $! > "$run/pid"
    echo "The main menu is there in about half a minute."
    ;;
stop)
    [ -f "$run/pid" ] && kill "$(cat "$run/pid")" 2> /dev/null
    rm -f "$run/pid"
    ;;
put)
    MTOOLS_SKIP_CHECK=1 mcopy -o -i "$emulator/disk.img@@$partition" "$2" "::$3"
    ;;
*)
    sed -n '3,15p' "$0"
    exit 1
    ;;
esac
