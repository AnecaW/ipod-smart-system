#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-only
# Virtual Wi-Fi with the kernel's own mac80211_hwsim: one radio stays with
# this Raspberry Pi as wlan0, the others become access points in a network
# namespace, with the real hostapd and a DHCP server. Root.
#   Thuis    WPA2, "correct horse"      Kelder  WPA3, "kelder-geheim"
#   Cafe     open                       "wifi_up.sh down" removes it all
set -euo pipefail
run=/run/hwsim
if [ "${1:-}" = down ]; then
    pkill -F $run/hostapd.pid 2> /dev/null || true
    pkill -F $run/dnsmasq.pid 2> /dev/null || true
    ip netns del air 2> /dev/null || true
    sleep 1; modprobe -r mac80211_hwsim || true
    rm -rf $run; exit 0
fi
[ ! -d $run ] || "$0" down
mkdir -p $run
modprobe mac80211_hwsim radios=4
sleep 2
rfkill unblock wifi || true
mapfile -t radios < <(for phy in /sys/class/ieee80211/*; do
    grep -q hwsim "$phy/device/uevent" "$phy/device/driver/module/uevent" 2> /dev/null ||
        [ "$(basename "$(readlink -f "$phy/device/driver")")" = mac80211_hwsim ] && basename "$phy"; done | sort -V)
ip netns add air
ip -n air link set lo up
names=(Thuis Cafe Kelder)
for i in 1 2 3; do
    phy=${radios[$i]}
    device=$(ls /sys/class/ieee80211/"$phy"/device/net | head -1)
    nmcli device set "$device" managed no 2> /dev/null || true
    iw phy "$phy" set netns name air 2> /dev/null ||
        ip netns exec air true
    ip -n air link set "$device" name "ap$i"
    ip -n air addr add "10.77.$i.1/24" dev "ap$i"
    {
        echo "interface=ap$i"; echo "driver=nl80211"; echo "ssid=${names[$((i - 1))]}"
        echo "hw_mode=g"; echo "channel=$((i * 5 - 4))"; echo "ctrl_interface=$run/ctl$i"
        case $i in
            1) printf 'wpa=2\nwpa_key_mgmt=WPA-PSK\nrsn_pairwise=CCMP\nwpa_passphrase=correct horse\n' ;;
            3) printf 'wpa=2\nwpa_key_mgmt=SAE\nrsn_pairwise=CCMP\nieee80211w=2\nsae_password=kelder-geheim\n' ;;
        esac
    } > $run/ap$i.conf
done
ip netns exec air hostapd -B -P $run/hostapd.pid $run/ap1.conf $run/ap2.conf $run/ap3.conf > $run/hostapd.log
ip netns exec air dnsmasq --conf-file=/dev/null --pid-file=$run/dnsmasq.pid --leasefile-ro --port=0 \
    --dhcp-range=10.77.1.10,10.77.1.50 --dhcp-range=10.77.2.10,10.77.2.50 --dhcp-range=10.77.3.10,10.77.3.50 \
    --dhcp-option=3 --dhcp-option=6 --log-facility=$run/dnsmasq.log
echo "networks in the air: ${names[*]}"
