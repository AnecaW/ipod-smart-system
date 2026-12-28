# SPDX-License-Identifier: GPL-3.0-only
"""What Linux makes of the iPod on its port."""

from conftest import vm


def test_the_kernel_knows_the_ipod(bench):
    assert "05ac:1261" in vm("lsusb")
    tree = vm("lsusb -t")
    assert tree.count("Driver=snd-usb-audio") == 2


def test_the_sound_card_has_both_rates(bench):
    stream = vm("cat /proc/asound/iPod/stream0")
    assert "Rates: 44100" in stream and "Rates: 48000" in stream
    assert "ADAPTIVE" in stream and "S16_LE" in stream


def test_pipewire_uses_the_ipod(bench):
    status = vm("runuser -u ipodlink -- env XDG_RUNTIME_DIR=/run/user/$(id -u ipodlink) wpctl status", check=False)
    assert "iPod" in status, status
