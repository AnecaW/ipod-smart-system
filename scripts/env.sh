# SPDX-License-Identifier: GPL-3.0-only
# Where the build finds its tools; set any of these to use your own.
root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
export IPOD_VM_HOME="${IPOD_VM_HOME:-/var/tmp/ipod-smart-system}"
export UPSTREAM="${UPSTREAM:-$root/upstream}"
export SDK="${SDK:-$UPSTREAM/repriseos/rvx-sdk}"
export EXTENSIONS="${EXTENSIONS:-$UPSTREAM/extensions}"
export PYTHON="${PYTHON:-$IPOD_VM_HOME/venv/bin/python}"
export PATH="$IPOD_VM_HOME/toolchains/rockbox-arm/bin:$PATH"
