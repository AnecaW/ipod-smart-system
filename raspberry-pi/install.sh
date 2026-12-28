#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
# Installs the service on a 64-bit Raspberry Pi OS (Bookworm or Trixie).
#
#   sudo ./install.sh [--country BE] [--usb-host] [--image]
#
# --country   the Wi-Fi country; Raspberry Pi OS keeps the radio off until
#             one is set
# --usb-host  for boards whose one USB port must act as host for the iPod
#             (Zero 2 W, Compute Module Zero, 3A+ without a hub)
# --image     in the root of an image that does not run: see image/build.sh
set -euo pipefail
cd "$(dirname "$0")"
[ "$(id -u)" = 0 ] || { echo "Run this with sudo." >&2; exit 1; }
[ "$(dpkg --print-architecture)" = arm64 ] || { echo "This needs the 64-bit Raspberry Pi OS." >&2; exit 1; }
country="" usb_host="" image=""
while [ $# -gt 0 ]; do
    case "$1" in
        --country) country=$2; shift 2 ;;
        --usb-host) usb_host=yes; shift ;;
        --image) image=yes; shift ;;
        *) echo "unknown option $1" >&2; exit 1 ;;
    esac
done

export DEBIAN_FRONTEND=noninteractive
packages=(python3-aiohttp python3-dbus-fast python3-spake2 python3-zeroconf python3-pil python3-numpy
          python3-usb python3-qrcode python3-cryptography python3-smbc fonts-dejavu-core
          mpv alsa-utils pipewire pipewire-alsa pipewire-pulse wireplumber libspa-0.2-bluetooth
          eject network-manager bluez bluez-obexd avahi-daemon polkitd rtkit rfkill curl)
if ! dpkg -s "${packages[@]}" > /dev/null 2>&1; then
    apt-get update
    apt-get install -y --no-install-recommends "${packages[@]}"
fi

id ipodlink > /dev/null 2>&1 || useradd --create-home --home-dir /var/lib/ipodlink \
    --shell /usr/sbin/nologin --comment "iPod Smart System" ipodlink
for group in audio plugdev netdev bluetooth; do usermod -aG "$group" ipodlink; done

rm -rf /opt/ipodlink.new
mkdir -p /opt/ipodlink.new
cp -r ipodlink /opt/ipodlink.new/
cp COPYING NOTICE /opt/ipodlink.new/ 2> /dev/null || cp ../COPYING ../NOTICE /opt/ipodlink.new/
find /opt/ipodlink.new -name __pycache__ -prune -exec rm -rf {} +
find /opt/ipodlink.new -type d -exec chmod 755 {} + -o -type f -exec chmod 644 {} +
python3 -m compileall -q /opt/ipodlink.new
rm -rf /opt/ipodlink.old
[ ! -d /opt/ipodlink ] || mv /opt/ipodlink /opt/ipodlink.old
mv /opt/ipodlink.new /opt/ipodlink
rm -rf /opt/ipodlink.old

install -Dm644 system/50-ipodlink.rules /etc/polkit-1/rules.d/50-ipodlink.rules
install -Dm644 system/70-ipodlink.rules /etc/udev/rules.d/70-ipodlink.rules
install -Dm644 system/ipodlink.service /etc/systemd/user/ipodlink.service
install -Dm755 system/ipodlink-get-soloist /usr/local/bin/ipodlink-get-soloist
# For this user alone: another account's sound stays as it is.
configuration=/var/lib/ipodlink/.config
install -Dm644 system/pipewire.conf $configuration/pipewire/pipewire.conf.d/50-ipodlink.conf
install -Dm644 system/wireplumber.conf $configuration/wireplumber/wireplumber.conf.d/50-ipodlink.conf
mkdir -p $configuration/systemd/user/default.target.wants
# These come with BlueZ and PipeWire for a desktop, and do nothing here but work.
for unneeded in mpris-proxy filter-chain; do ln -sf /dev/null "$configuration/systemd/user/$unneeded.service"; done
ln -sf /etc/systemd/user/ipodlink.service $configuration/systemd/user/default.target.wants/ipodlink.service
chown -R ipodlink: $configuration
if [ -n "$image" ]; then
    mkdir -p /var/lib/systemd/linger
    touch /var/lib/systemd/linger/ipodlink # as loginctl enable-linger does
    exit 0
fi

if [ -n "$country" ] && command -v raspi-config > /dev/null; then
    raspi-config nonint do_wifi_country "$country"
fi
rfkill unblock wifi bluetooth 2> /dev/null || true
if [ -n "$usb_host" ]; then
    config=/boot/firmware/config.txt
    grep -q '^dtoverlay=dwc2,dr_mode=host' $config || printf '\n[all]\ndtoverlay=dwc2,dr_mode=host\n' >> $config
    echo "The USB port acts as host after a restart."
fi

udevadm control --reload
udevadm trigger --subsystem-match=usb --subsystem-match=block --subsystem-match=input || true
systemctl reload polkit 2> /dev/null || systemctl restart polkit 2> /dev/null || true
loginctl enable-linger ipodlink
uid=$(id -u ipodlink)
systemctl start "user@$uid.service"
systemctl --user -M ipodlink@ daemon-reload
systemctl --user -M ipodlink@ restart pipewire wireplumber ipodlink
echo "Installed. The iPod finds this Raspberry Pi when the cable is in."
