#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
# The first part of build.sh that runs inside the image: what goes and what comes.
set -euo pipefail
cd /tmp/ipod
export DEBIAN_FRONTEND=noninteractive
apt-get -q update

echo "== what goes"
mapfile -t keep < <(sed 's/#.*//' keep.txt | tr -s ' ' '\n' | grep .)
there=()
for name in "${keep[@]}"; do
    if dpkg -s "$name" > /dev/null 2>&1; then there+=("$name"); else echo "not in the base image: $name"; fi
done
apt-mark -qq auto '~i' > /dev/null
apt-mark -qq manual "${there[@]}" > /dev/null
apt-get -q -y -o APT::AutoRemove::RecommendsImportant=false -o APT::AutoRemove::SuggestsImportant=false \
    autoremove --purge | tail -3
# Their settings outlive some of them.
dpkg -l | awk '/^rc/{print $2}' | xargs -r dpkg --purge > /dev/null
rm -rf /etc/cloud /var/lib/cloud /boot/firmware/{user-data,meta-data,network-config}

echo "== what comes"
./raspberry-pi/install.sh --image
apt-get -q clean
