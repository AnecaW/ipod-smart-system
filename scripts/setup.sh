#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
# Fetches what building and testing need, on Linux or in WSL, without root:
# RepriseOS and Mornye at the commits this was written against, a Python
# environment and RepriseOS' compiler (about half an hour the first time).
#
# Needs git, curl, python3-venv, make, gcc, flex, bison, texinfo, patch and
# autoconf; the virtual Raspberry Pi also needs QEMU 8.2 or newer (Debian and
# Ubuntu: qemu-system-arm qemu-utils mtools).
set -euo pipefail
. "$(dirname "$0")/env.sh"
mkdir -p "$UPSTREAM" "$IPOD_VM_HOME"
fetch() { # name, repository, commit
    [ -d "$UPSTREAM/$1/.git" ] || git clone -q "https://github.com/$2.git" "$UPSTREAM/$1"
    git -C "$UPSTREAM/$1" checkout -q "$3" 2> /dev/null ||
        { git -C "$UPSTREAM/$1" fetch -q origin && git -C "$UPSTREAM/$1" checkout -q "$3"; }
}
fetch repriseos RepriseOS/repriseos 3b1eb837894cd620dbe5e994fdb639fa96d0227b
fetch extensions RepriseOS/extensions 4fb2939d36ab9d0ae004e14842620043ea527d64
fetch Mornye mornyeapp/Mornye a9aeac6a7647531c7e54801dfbf4853718510dc4
[ -x "$PYTHON" ] || python3 -m venv "$IPOD_VM_HOME/venv"
"$PYTHON" -m pip install -q -r "$root/raspberry-pi/tests/requirements.txt"
if ! command -v arm-elf-eabi-gcc > /dev/null; then
    cd "$IPOD_VM_HOME"
    if [ ! -d rockbox ]; then
        git init -q rockbox
        git -C rockbox remote add origin https://github.com/Rockbox/rockbox.git
        git -C rockbox config core.sparseCheckout true
        echo tools/ > rockbox/.git/info/sparse-checkout
        git -C rockbox fetch -q --depth 1 --filter=blob:none origin 10ec9bd530c852631ce126795cacf20e7578017f
        git -C rockbox checkout -q FETCH_HEAD
    fi
    mkdir -p rb-build
    rockbox/tools/rockboxdev.sh --target=a --prefix="$IPOD_VM_HOME/toolchains/rockbox-arm" \
        --builddir="$IPOD_VM_HOME/rb-build" --dlwhere="$IPOD_VM_HOME/dl" --makeflags="-j$(nproc)"
fi
echo "Ready. Next: scripts/build.sh, scripts/test.sh"
