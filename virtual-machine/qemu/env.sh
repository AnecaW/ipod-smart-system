# SPDX-License-Identifier: GPL-3.0-only
# Shared settings of the virtual Raspberry Pi. Everything heavy lives outside
# the repository, in $IPOD_VM_HOME, on a native Linux file system.
export IPOD_VM_HOME="${IPOD_VM_HOME:-/var/tmp/ipod-smart-system}"
export VM="$IPOD_VM_HOME/vm"
export SSH_PORT="${SSH_PORT:-2222}"
if ! command -v qemu-system-aarch64 > /dev/null; then
    export PATH="$IPOD_VM_HOME/qemu-root/usr/bin:$PATH"
    export LD_LIBRARY_PATH="$IPOD_VM_HOME/qemu-root/usr/lib/x86_64-linux-gnu:${LD_LIBRARY_PATH:-}"
    export QEMU_MODULE_DIR="$IPOD_VM_HOME/qemu-root/usr/lib/x86_64-linux-gnu/qemu"
fi
SSH_OPTS=(-i "$VM/id_ed25519" -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null
          -o LogLevel=ERROR -o ConnectTimeout=20)
vm_ssh() { ssh "${SSH_OPTS[@]}" -p "$SSH_PORT" ipod@127.0.0.1 "$@"; }
vm_scp() { scp "${SSH_OPTS[@]}" -P "$SSH_PORT" "$@"; }
