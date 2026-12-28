# SPDX-License-Identifier: GPL-3.0-only
"""Wi-Fi with NetworkManager, wpa_supplicant and hostapd over the kernel's
virtual radios: everything but the antenna."""

import time

import pytest
from conftest import ROOT, vm
from ipod_sim import CENTER

UP = f"{ROOT}/virtual-machine/hardware-simulation/wifi_up.sh"


@pytest.fixture(scope="module")
def air(bench):
    vm("for n in Thuis Cafe Kelder; do while nmcli connection delete $n; do :; done; done", check=False)
    print(vm(UP))
    ipod = bench.ipod
    ipod.open_entry("Wireless")
    ipod.choose("Wi-Fi", 30)
    if ipod.wait(lambda: ipod.rows(), 20, "a Wi-Fi switch")[0][0] == "Wi-Fi: Off":
        ipod.choose("Wi-Fi: Off")
    yield bench
    bench.ipod.home()
    vm(f"{UP} down", check=False)


def open_wifi(ipod):
    ipod.home()
    ipod.open_entry("Wireless")
    ipod.choose("Wi-Fi", 30)


def connected(ipod, name, timeout=60):
    ipod.wait(lambda: any(r[0] == name and r[1].startswith("Connected") for r in ipod.rows()),
              timeout, f"{name} connected")


def test_the_scan_finds_the_networks(air):
    ipod = air.ipod
    open_wifi(ipod)
    start = time.monotonic()
    found = ipod.wait(lambda: len([r for r in ipod.rows() if r[0] in ("Thuis", "Cafe", "Kelder")]) == 3
                      and dict(ipod.rows()), 90, "three networks")
    print(f"scan: {time.monotonic() - start:.1f} s", found)
    assert "WPA2" in found["Thuis"] and "Open" in found["Cafe"] and "WPA3" in found["Kelder"]


def test_a_wrong_password_is_told_apart(air):
    ipod = air.ipod
    open_wifi(ipod)
    ipod.choose("Thuis", 40)
    ipod.type("wrong horse")
    ipod.accept()
    start = time.monotonic()
    ipod.wait_screen("alert", 60)
    print(f"refused after {time.monotonic() - start:.1f} s: {ipod.message}")
    assert ipod.message[0] == "Wrong Password"
    assert "Thuis" not in vm("nmcli -t -f NAME connection show")


def test_wpa2_connects_and_leaves_no_password_on_disk(air):
    ipod = air.ipod
    open_wifi(ipod)
    ipod.choose("Thuis", 40)
    ipod.type("correct horse")
    ipod.accept()
    start = time.monotonic()
    connected(ipod, "Thuis")
    print(f"connected after {time.monotonic() - start:.1f} s")
    assert "10.77.1." in vm("ip -4 -br addr show")
    where = vm("grep -rlE 'correct horse' /etc/NetworkManager /var/lib/NetworkManager /var/lib/ipodlink "
               "/run/NetworkManager/system-connections 2> /dev/null", check=False)
    assert not where.strip(), where
    ipod.choose("Thuis")
    ipod.wait(lambda: any(r[1].startswith("10.77.1.") for r in ipod.rows()), 10, "the address")


def test_wpa3(air):
    ipod = air.ipod
    open_wifi(ipod)
    ipod.choose("Kelder", 40)
    ipod.type("kelder-geheim")
    ipod.accept()
    connected(ipod, "Kelder")
    assert "10.77.3." in vm("ip -4 -br addr show")
    where = vm("grep -rl --exclude-dir=apt --exclude-dir=dpkg 'kelder-geheim' /etc/NetworkManager /var/lib "
               "/home /opt 2> /dev/null | grep -v deploy", check=False)
    assert not where.strip(), where


def test_an_open_network_needs_no_keyboard(air):
    ipod = air.ipod
    open_wifi(ipod)
    ipod.choose("Cafe", 40)
    connected(ipod, "Cafe")


def test_the_access_point_goes_and_comes_back(air):
    ipod = air.ipod
    open_wifi(ipod)
    ipod.choose("Thuis", 40)
    ipod.wait_screen("network")
    ipod.choose("Connect")
    ipod.wait_screen("wait", 5)
    ipod.wait_screen("network", 60)
    open_wifi(ipod)
    connected(ipod, "Thuis")
    vm("ip netns exec air hostapd_cli -p /run/hwsim/ctl1 -i ap1 disable")
    start = time.monotonic()  # the kernel misses it first, then NetworkManager waits 15 s more
    ipod.wait(lambda: ipod.rows()[0][1] != "Thuis", 90, "the loss of Thuis")
    print(f"lost after {time.monotonic() - start:.1f} s")
    vm("ip netns exec air hostapd_cli -p /run/hwsim/ctl1 -i ap1 enable")
    ipod.wait(lambda: ipod.rows()[0][1] in ("Thuis", "Cafe", "Kelder"), 90, "a saved network again")


def test_saved_networks_survive_a_restart(air):
    air.restart_service()
    names = vm("nmcli -t -f NAME connection show")
    assert {"Thuis", "Kelder", "Cafe"} <= set(names.split("\n")), names


def test_network_manager_stops_and_starts(air):
    """The service of the image starts sooner than NetworkManager, too."""
    ipod = air.ipod
    open_wifi(ipod)
    vm("systemctl stop NetworkManager")
    ipod.wait(lambda: len(ipod.rows()) <= 1, 20, "a menu without networks")
    vm("systemctl start NetworkManager")
    time.sleep(5)
    open_wifi(ipod)
    ipod.wait(lambda: len(ipod.rows()) > 3, 60, "the networks again")


def test_forgetting_forgets(air):
    ipod = air.ipod
    open_wifi(ipod)
    ipod.choose("Kelder", 40)
    ipod.wait_screen("network")
    ipod.choose("Forget This Network")
    ipod.wait(lambda: any(r[0] == "Kelder" and "Saved" not in r[1] and "Connected" not in r[1]
                          for r in ipod.rows()), 30, "Kelder forgotten")
    assert "Kelder" not in vm("cat /var/lib/ipodlink/.local/state/ipodlink/settings.json")


def test_wifi_off_and_on(air):
    ipod = air.ipod
    open_wifi(ipod)
    ipod.choose("Wi-Fi: On")
    ipod.wait(lambda: len(ipod.rows()) == 1, 20, "Wi-Fi off")
    assert vm("nmcli radio wifi").strip() == "disabled"
    ipod.key(CENTER)
    ipod.wait(lambda: len(ipod.rows()) > 3, 60, "Wi-Fi on")
