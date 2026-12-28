# SPDX-License-Identifier: GPL-3.0-only
"""What Settings > Wireless > Module does to the cable, and what the menus say
without a Raspberry Pi. The extension keeps its state in statics, so each of
these iPods has a process of its own."""

import json
import os
import subprocess
import sys
from pathlib import Path


def ask_an_ipod(program, **environment):
    simulator = Path(__file__).resolve().parents[2] / "ipod" / "simulator"
    begin = "import json, os\nfrom ipod_sim import Ipod\nipod = Ipod(os.environ['IPOD_SIM'])\n"
    done = subprocess.run([sys.executable, "-c", begin + program], capture_output=True, text=True, timeout=60,
                          check=True, env={**os.environ, "PYTHONPATH": str(simulator), **environment})
    return json.loads(done.stdout)


MENUS = """
ipod.open_entry("Wireless")
captions = [ipod.caption]
ipod.wheel(2)
captions.append(ipod.caption)
ipod.home()
ipod.open_entry("Mornye")
ipod.lib.sim_advance(200)
print(json.dumps([captions, ipod.screen, ipod.message]))
"""


def test_the_menus_say_that_another_extension_has_the_port():
    captions, screen, message = ask_an_ipod(MENUS, SIM_PORT_TAKEN="1")
    assert captions == ["USB In Use", "USB In Use"]
    assert screen == "alert"
    assert message[0] == "USB In Use" and "Settings > Extensions" in message[1]


def test_and_otherwise_that_there_is_no_module():
    captions, screen, message = ask_an_ipod(MENUS)
    assert captions == ["No Module Connected", "No Module Connected"]
    assert screen == "alert" and message == ["No Module Connected", ""]


CABLE = """
from ipod_sim import DISK, FUNCTION
AUTOMATIC, ALWAYS_ON, OFF = 0, 1, 2
seen = []

def choose(mode):
    ipod.lib.rv_setting_set_int(None, 1, mode)

def after(seconds):
    ipod.lib.sim_advance(round(seconds * 1000))
    seen.append({FUNCTION: "wireless", DISK: "disk"}.get(ipod.usb_state, ipod.usb_state))

"""


def on_the_cable(steps):
    """What a computer that says nothing gets, at each `after`."""
    return ask_an_ipod(CABLE + steps + "\nprint(json.dumps(seen))")


def test_automatic_gives_a_silent_computer_the_disk():
    assert on_the_cable("ipod.plug()\nafter(1)\nafter(6)\nafter(3)\nafter(60)") == [
        "wireless", "wireless", "disk", "disk"]
    assert on_the_cable("ipod.plug()\nafter(10)\nipod.plug(False)\nafter(1)\nipod.plug()\nafter(1)") == [
        "disk", 0, "wireless"], "the next cable is a new chance"


def test_always_on_never_gives_the_disk():
    assert on_the_cable("choose(ALWAYS_ON)\nipod.plug()\nafter(1)\nafter(600)") == ["wireless", "wireless"]


def test_off_gives_the_disk_also_with_the_cable_in():
    assert on_the_cable("choose(OFF)\nipod.plug()\nafter(1)") == ["disk"]
    assert on_the_cable("choose(ALWAYS_ON)\nipod.plug()\nafter(20)\nchoose(OFF)\nafter(0.5)\nafter(1)\nafter(60)") == [
        "wireless", "wireless", "disk", "disk"]


def test_from_always_on_to_automatic_with_the_cable_in():
    """The eight seconds are over by then."""
    assert on_the_cable("choose(ALWAYS_ON)\nipod.plug()\nafter(20)\nchoose(AUTOMATIC)\nafter(1)") == [
        "wireless", "disk"]
