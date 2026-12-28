#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
# Removes the service. --purge also removes its settings, keys and caches.
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "Run this with sudo." >&2; exit 1; }
systemctl --user -M ipodlink@ stop ipodlink || true
loginctl disable-linger ipodlink || true
rm -rf /opt/ipodlink /etc/systemd/user/ipodlink.service /etc/polkit-1/rules.d/50-ipodlink.rules \
    /etc/udev/rules.d/70-ipodlink.rules /usr/local/bin/ipodlink-get-soloist \
    /var/lib/ipodlink/.config/systemd/user/default.target.wants/ipodlink.service
if [ "${1:-}" = --purge ]; then
    if uid=$(id -u ipodlink 2> /dev/null); then
        systemctl stop "user@$uid.service" || true
        pkill -KILL -u ipodlink || true
        sleep 1
        userdel --remove ipodlink 2> /dev/null || true
        ! id ipodlink > /dev/null 2>&1 || { echo "The user ipodlink could not be removed." >&2; exit 1; }
    fi
fi
