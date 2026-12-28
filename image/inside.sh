#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
# The second part of build.sh that runs inside the image: the service and the
# settings.
set -euo pipefail
cd /tmp/ipod

echo "== the service"
./raspberry-pi/install.sh --image

echo "== what does nothing here but work"
off=(apt-daily.timer apt-daily-upgrade.timer dpkg-db-backup.timer e2scrub_all.timer e2scrub_reap.service
     man-db.timer logrotate.timer rpi-zram-writeback.timer NetworkManager-wait-online.service
     NetworkManager-dispatcher.service console-setup.service keyboard-setup.service userconfig.service
     sshswitch.service rpi-eeprom-update.service cron.service udisks2.service systemd-pstore.service
     ssh.service ssh.socket ModemManager.service triggerhappy.service)
for unit in "${off[@]}"; do
    systemctl disable "$unit" > /dev/null 2>&1 || true
    echo "disable $unit" # the first start turns on what Debian wants on
done > /tmp/ipod.preset
install -D -m 644 /tmp/ipod.preset /etc/systemd/system-preset/00-ipod.preset
rm /tmp/ipod.preset
# It would ask at a keyboard that is not there.
systemctl mask systemd-firstboot.service > /dev/null 2>&1
systemctl mask NetworkManager-wait-online.service systemd-networkd-wait-online.service > /dev/null 2>&1
# Agents for keys, of every user that is signed in.
systemctl --global mask dirmngr.socket gpg-agent.socket gpg-agent-browser.socket gpg-agent-extra.socket \
    gpg-agent-ssh.socket keyboxd.socket ssh-agent.socket > /dev/null 2>&1 || true

echo "== this image's own settings"
(cd files/root && find . -type f) | while read -r file; do
    install -D -m 644 "files/root/$file" "/$file"
done
chmod 755 /usr/local/sbin/ipod-boot
systemctl enable ipod-boot.service > /dev/null 2>&1
userdel -rf pi 2> /dev/null || true # the one of Raspberry Pi OS, for its own first start
useradd --create-home --shell /bin/bash --comment "For looking what is wrong" --groups sudo,adm,systemd-journal ipod
passwd -q -l ipod
echo 'ipod ALL=(ALL) NOPASSWD: ALL' > /etc/sudoers.d/010_ipod
chmod 440 /etc/sudoers.d/010_ipod
echo ipod > /etc/hostname
sed -i 's/^127\.0\.1\.1.*/127.0.1.1\tipod/' /etc/hosts
echo "$VERSION" > /etc/ipod-smart-system
# Raspberry Pi OS keeps the radio off until somebody chooses a country.
# systemd would put that back at every start, after ipod-boot turned it on;
# whether a radio is on is for NetworkManager and the service to remember.
systemctl mask systemd-rfkill.service systemd-rfkill.socket > /dev/null 2>&1
rm -f /var/lib/systemd/rfkill/*
# The service greets the iPod while the network still comes up.
sed 's/ network\.target//' /usr/lib/systemd/system/systemd-user-sessions.service \
    > /etc/systemd/system/systemd-user-sessions.service
mkdir -p /var/lib/NetworkManager
printf '[main]\nNetworkingEnabled=true\nWirelessEnabled=true\nWWANEnabled=true\n' > /var/lib/NetworkManager/NetworkManager.state

cat files/config.txt > /boot/firmware/config.txt
# The root's number stays as it is; the console and the texts of the boot go.
# Drivers start side by side: they would wait for the iPod's disk to turn.
sed -i -E 's/console=serial0,[0-9]+ //; s/$/ quiet loglevel=3 systemd.show_status=0 module.async_probe=1/' /boot/firmware/cmdline.txt
cp files/ipod.txt /boot/firmware/ipod.txt
apt-get -q clean
