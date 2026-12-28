# SPDX-License-Identifier: GPL-3.0-only
"""Where the sound goes, and the buttons of what it goes to."""

import asyncio
import ctypes
import time

from ipodlink.buttons import Clicks, is_headphones
from ipodlink.protocol_ids import Output, Remote
from ipodlink.transport import ipods_disk
from test_together import KOPTELEFOON, music, playing, wear_headphones  # noqa: F401

DAC = "alsa_output.usb-Maker_DAC-00.analog-stereo"


def simulated(ipod, name, value=None):
    place = ctypes.c_int.in_dll(ipod.lib, f"simulated_{name}")
    if value is not None:
        place.value = value
    return place.value


def cards(pair, **names):
    """What is on the Raspberry Pi's USB ports now."""
    pair.hub.sound.plugged = {DAC.replace("DAC", key): name for key, name in names.items()}
    pair.call(pair.hub.outputs.look_at_cards())


def outputs(ipod):
    """[(name, detail, whether it has the sound)], as the iPod shows them."""
    with ipod.lock:  # another screen may come up between two rows
        if ipod.screen != "outputs":
            return []
        return [(*ipod.row(i)[:2], bool(ipod.row(i)[2])) for i in range(ipod.count)]


def settled(pair):
    pair.hub.outputs.begin -= 100  # the service runs for a while


def test_a_dac_takes_the_sound_and_gives_it_back(ipod, pair, playing):  # noqa: F811
    settled(pair)
    hub = pair.hub
    ipod.wait(lambda: hub.player.state.name == "PLAYING", 15, "the song")
    cards(pair, DAC="Pocket DAC")
    ipod.wait(lambda: hub.sound.output == Output.USB and hub.sound.back, 5, "the sound on the DAC")
    ipod.wait(lambda: len(hub.sound.back.blocks) >= 0 and hub.outputs.current.name == "Pocket DAC", 5, "its name")
    assert ipod.now.playing, "it plays on"
    cards(pair)
    ipod.wait(lambda: hub.sound.output == Output.IPOD, 5, "the iPod again")
    ipod.wait(lambda: not ipod.now.playing, 5, "the pause, as with a plug pulled out")


def test_the_listener_chooses(ipod, pair):
    settled(pair)
    wear_headphones(ipod, pair)
    cards(pair, DAC="Pocket DAC")
    ipod.open_entry("Wireless")
    ipod.choose("Sound Output")
    ipod.wait(lambda: outputs(ipod) == [("iPod", "Headphone Jack", False), ("Koptelefoon", "Bluetooth, Battery 70%", False),
                                        ("Pocket DAC", "USB", True)], 5, "the last that came has it")
    ipod.choose("Koptelefoon")
    ipod.wait(lambda: [row[2] for row in outputs(ipod)] == [False, True, False], 5, "the headphones")
    assert pair.hub.sound.output == Output.BLUETOOTH and pair.hub.sound.back
    ipod.choose("iPod")
    ipod.wait(lambda: [row[2] for row in outputs(ipod)] == [True, False, False], 5, "the iPod")
    assert pair.hub.sound.output == Output.IPOD and not pair.hub.sound.back
    time.sleep(0.5)
    pair.call(pair.hub.outputs.look())
    assert pair.hub.sound.output == Output.IPOD, "nothing new came, so the choice stands"
    ipod.home()


def test_after_a_start_the_last_choice_has_the_sound(ipod, pair):
    pair.hub.vault.set("output", "ipod")
    cards(pair, DAC="Pocket DAC")
    time.sleep(0.5)
    assert pair.hub.sound.output == Output.IPOD
    pair.hub.outputs.known, pair.hub.vault.data["output"] = {}, f"usb/{DAC}"
    pair.call(pair.hub.outputs.look())
    ipod.wait(lambda: pair.hub.sound.output == Output.USB, 5, "the DAC")


def test_a_plug_in_the_ipods_own_jack(ipod, pair, playing):  # noqa: F811
    settled(pair)
    hub = pair.hub
    try:
        ipod.wait(lambda: ipod.now.playing and hub.outputs.jack is True, 15, "the song")
        simulated(ipod, "jack", 0)
        ipod.wait(lambda: not ipod.now.playing and playing.state.name == "PAUSED", 5, "the pause")
        cards(pair, DAC="Pocket DAC")
        ipod.wait(lambda: hub.sound.output == Output.USB, 5, "the sound on the DAC")
        simulated(ipod, "jack", 1)
        ipod.wait(lambda: hub.sound.output == Output.IPOD, 5, "the plug that came takes it")
    finally:
        simulated(ipod, "jack", 1)


def test_buttons_control_whatever_plays(ipod, pair, playing):  # noqa: F811
    ipod.wait(lambda: ipod.now.playing and playing.state.name == "PLAYING", 15, "the song")
    press = lambda remote: pair.loop.call_soon_threadsafe(pair.hub.bluetooth.on_remote, remote)  # noqa: E731
    press(Remote.TOGGLE)
    ipod.wait(lambda: playing.state.name == "PAUSED" and not ipod.now.playing, 5, "the pause")
    press(Remote.TOGGLE)
    ipod.wait(lambda: playing.state.name == "PLAYING", 5, "the song again")
    title = ipod.now.title
    press(Remote.NEXT)
    ipod.wait(lambda: ipod.now.title != title and ipod.now.playing, 10, "the next song")
    pair.call(playing.stop())
    ipod.wait(lambda: not ipod.lib.sim_now_ours(), 5, "nothing of the Raspberry Pi's")
    simulated(ipod, "player_playing", 1)
    ipod.wait(lambda: pair.hub.own_song, 5, "word of the iPod's own song")
    press(Remote.PAUSE)
    ipod.wait(lambda: not simulated(ipod, "player_playing"), 5, "the iPod's own song paused")
    ipod.wait(lambda: not pair.hub.own_song, 5, "word of that")


def test_volume_buttons_turn_what_has_the_sound(ipod, pair):
    settled(pair)
    cards(pair, DAC="Pocket DAC")
    ipod.wait(lambda: pair.hub.sound.output == Output.USB, 5, "the DAC")
    before = pair.hub.sound.volume
    pair.loop.call_soon_threadsafe(pair.hub.buttons.key, 115, 1)
    ipod.wait(lambda: pair.hub.sound.volume == before + 5, 5, "louder")
    ipod.wait(lambda: ipod.lib.sim_now_volume() == before + 5, 5, "and the iPod shows it")


def test_one_button_three_meanings():
    async def clicked(times):
        heard = []
        clicks = Clicks(heard.append)
        for _ in range(times):
            clicks.press()
            await asyncio.sleep(0.05)
        await asyncio.sleep(0.5)
        return heard

    for times, meant in ((1, Remote.TOGGLE), (2, Remote.NEXT), (3, Remote.PREVIOUS)):
        assert asyncio.run(clicked(times)) == [meant]


def test_only_headphones_have_buttons_for_music(tmp_path):
    def device(event, name, *interfaces):
        usb = tmp_path / "devices" / event
        inside = usb / "1-1:1.3" / "input" / "input7"
        inside.mkdir(parents=True)
        (inside / "name").write_text(name + "\n")
        if interfaces:
            (usb / "idVendor").write_text("05ac\n")
        for number, kind in enumerate(interfaces):
            folder = usb / f"1-1:1.{number}"
            folder.mkdir(exist_ok=True)
            (folder / "bInterfaceClass").write_text(kind + "\n")
        place = tmp_path / "class/input" / event
        place.mkdir(parents=True)
        (place / "device").symlink_to(inside)

    device("event1", "Pocket DAC", "01", "01", "03")
    device("event2", "Keyboard", "03")
    device("event3", "WH-1000XM6 (AVRCP)")
    device("event4", "vc4-hdmi")
    assert [is_headphones(f"event{n}", tmp_path) for n in (1, 2, 3, 4, 5)] == [True, False, True, False, False]


def test_an_ipod_that_became_a_disk_is_found(tmp_path):
    usb = tmp_path / "devices/usb1/1-4"
    disk = usb / "host0/block/sda"
    disk.mkdir(parents=True)
    (usb / "idVendor").write_text("05ac\n")
    (usb / "idProduct").write_text("1261\n")
    (disk / "size").write_text("0\n")
    (tmp_path / "sys/block").mkdir(parents=True)
    (tmp_path / "sys/block/sda").symlink_to(disk)
    (tmp_path / "proc").mkdir()
    mounts = tmp_path / "proc/mounts"
    mounts.write_text("/dev/mmcblk0p2 / ext4 rw 0 0\n")
    assert ipods_disk(tmp_path) == "", "it spins up"
    (disk / "size").write_text("312188088\n")
    assert ipods_disk(tmp_path) == "/dev/sda"
    mounts.write_text("/dev/sda1 /mnt vfat rw 0 0\n")
    assert ipods_disk(tmp_path) is None, "somebody uses it"
    (usb / "idProduct").write_text("1234\n")
    assert ipods_disk(tmp_path) is None
