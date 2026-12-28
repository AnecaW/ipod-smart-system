#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
# Creates the virtual Raspberry Pi from the official Raspberry Pi OS Lite
# (64-bit) image: downloads and verifies it, then provisions the first boot
# through the image's own cloud-init files. No root and no loop mounts.
set -euo pipefail
cd "$(dirname "$0")"; . ./env.sh
mkdir -p "$IPOD_VM_HOME/images" "$VM"
cd "$IPOD_VM_HOME/images"
if ! ls ./*.img > /dev/null 2>&1; then
    base=https://downloads.raspberrypi.com/raspios_lite_arm64/images
    release=$(curl -fsSL $base/ | grep -oE 'raspios_lite_arm64-[0-9-]+' | sort -u | tail -1)
    file=$(curl -fsSL "$base/$release/" | grep -oE '[0-9a-z-]+arm64-lite\.img\.xz' | sort -u | head -1)
    curl -fLO "$base/$release/$file"; curl -fLO "$base/$release/$file.sha256"
    sha256sum -c "$file.sha256"
    xz -dk -T0 "$file"
fi
image=$(ls "$PWD"/*.img | tail -1)
cd "$VM"
[ -f id_ed25519 ] || ssh-keygen -q -t ed25519 -N '' -f id_ed25519
# A private copy: the boot partition is edited, the download stays pristine.
cp --sparse=always "$image" base.img
start=$(sfdisk -d base.img | awk -F'[=,]' '/base.img1/{gsub(/ /,"",$2); print $2}')
boot="base.img@@$((start * 512))"
mcopy -o -n -i "$boot" ::/kernel8.img ::/bcm2710-rpi-3-b.dtb ::/initramfs8 ::/cmdline.txt .
cat > user-data <<EOF
#cloud-config
hostname: ipod
manage_etc_hosts: true
ssh_pwauth: false
users:
  - name: ipod
    gecos: iPod Smart System
    groups: [audio, plugdev, netdev, bluetooth, sudo, adm, systemd-journal]
    shell: /bin/bash
    lock_passwd: true
    sudo: "ALL=(ALL) NOPASSWD:ALL"
    ssh_authorized_keys: ["$(cat id_ed25519.pub)"]
runcmd:
  - [systemctl, enable, --now, ssh]
EOF
printf 'instance-id: ipod-vm-1\n' > meta-data
printf 'network:\n  version: 2\n  ethernets:\n    all:\n      match: {name: "e*"}\n      dhcp4: true\n' > network-config
mcopy -o -i "$boot" user-data meta-data network-config ::/
rm -f disk.qcow2
qemu-img create -q -f qcow2 -b base.img -F raw disk.qcow2 16G
echo "created $VM/disk.qcow2 from $(basename "$image")"
