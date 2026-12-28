#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
# The tests that need no virtual machine: the service and the extension's own
# code, joined by the message protocol. test.sh [--sanitize] [pytest options]
# Set MORNYE_HOST (scripts/build_mornye_host.sh) for Mornye Link and install
# mpv for the tests that play. The rest: virtual-machine/integration-tests/run.sh
set -euo pipefail
. "$(dirname "$0")/env.sh"
extra=(); preload=""
if [ "${1:-}" = --sanitize ]; then
    shift; extra=(--sanitize)
    preload=$(gcc -print-file-name=libasan.so):$(gcc -print-file-name=libubsan.so)
fi
mkdir -p "$IPOD_VM_HOME/sim"
export IPOD_SIM=$IPOD_VM_HOME/sim/test.so
"$PYTHON" "$root/ipod/simulator/build.py" "$SDK" "$EXTENSIONS" "$IPOD_SIM" "${extra[@]}"
cd "$root/raspberry-pi/tests"
ASAN_OPTIONS=detect_leaks=0 LD_PRELOAD=$preload "$PYTHON" -m pytest -p no:cacheprovider "$@"
