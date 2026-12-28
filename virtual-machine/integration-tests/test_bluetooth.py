# SPDX-License-Identifier: GPL-3.0-only
"""Bluetooth with BlueZ over two virtual controllers, sound included:
everything but the antenna."""

import sys
import time

import pytest
from conftest import ROOT, vm
from ipod_sim import PLAY
from test_music import album, expected, heard, open_album, pitch, wait_for_song  # noqa: F401

FOLDER = f"{ROOT}/virtual-machine/hardware-simulation"
sys.path.insert(0, FOLDER)
NAME = "Virtual Headphones"
HEADPHONES = "bluez_output.00_AA_01_01_00_01.1"


# PipeWire plays the headphones' part too. What they receive must not come out
# of the same Raspberry Pi's default output, the iPod: it would go in a circle.
EAR_SINK = """
context.objects = [
  { factory = adapter
    args = {
      factory.name = support.null-audio-sink
      node.name = virtual_ears
      media.class = Audio/Sink
      audio.position = [ FL FR ]
      priority.session = 1
    }
  }
]
"""
EAR_RULE = """
monitor.bluez.properties = { bluez5.roles = [ a2dp_source a2dp_sink ] }
monitor.bluez.rules = [
  {
    matches = [ { node.name = "~bluez_input.*" } ]
    actions = { update-props = { target.object = virtual_ears node.dont-fallback = true } }
  }
]
"""


def ears(bench, there):
    configuration = "/var/lib/ipodlink/.config"
    files = {f"{configuration}/pipewire/pipewire.conf.d/90-virtual-ears.conf": EAR_SINK,
             f"{configuration}/wireplumber/wireplumber.conf.d/90-virtual-ears.conf": EAR_RULE}
    for path, content in files.items():
        if there:
            vm(f"install -Dm644 -o ipodlink /dev/stdin {path} <<'EOF'\n{content}\nEOF")
        else:
            vm(f"rm -f {path}")
    vm("systemctl --user -M ipodlink@ restart pipewire wireplumber")
    bench.restart_service()


@pytest.fixture(scope="module")
def ether(bench):
    from virtual_headphones import VirtualHeadphones

    ears(bench, True)
    print(vm(f"{FOLDER}/bluetooth_up.sh"))
    ipod = bench.ipod
    open_bluetooth(ipod)
    ipod.wait(lambda: ipod.rows(), 20, "a Bluetooth switch")
    headphones = VirtualHeadphones(NAME)
    bench.call(headphones.start())
    yield bench, headphones
    bench.call(headphones.stop())
    ipod.home()
    vm(f"{FOLDER}/bluetooth_up.sh down", check=False)
    ears(bench, False)


def open_bluetooth(ipod):
    ipod.home()
    ipod.open_entry("Wireless")
    ipod.choose("Bluetooth", 30)


def detail(ipod, name=NAME):
    return dict(ipod.rows()).get(name, "")


def switch(ipod, on):
    row = ipod.wait(lambda: ipod.rows(), 20, "a Bluetooth switch")[0][0]
    if (row == "Bluetooth: On") != on:
        ipod.choose("Bluetooth: ")
        ipod.wait(lambda: (ipod.rows()[0][0] == "Bluetooth: On") == on, 20, "the switch to turn")


def find(ipod):
    """Opens Bluetooth and searches until the headphones are listed."""
    open_bluetooth(ipod)
    switch(ipod, True)
    for _ in range(3):
        if NAME in dict(ipod.rows()):
            return
        if dict(ipod.rows()).get("Scan Devices") == "":
            ipod.choose("Scan Devices")
        try:
            ipod.wait(lambda: NAME in dict(ipod.rows()), 30, NAME)
            return
        except AssertionError:
            continue
    raise AssertionError(ipod.rows())


def test_the_switch(ether):
    ipod = ether[0].ipod
    open_bluetooth(ipod)
    switch(ipod, False)
    assert len(ipod.rows()) == 1
    switch(ipod, True)


def test_the_search_finds_the_headphones(ether):
    ipod = ether[0].ipod
    start = time.monotonic()
    find(ipod)
    print(f"found after {time.monotonic() - start:.1f} s: {ipod.rows()}")


def test_refusing_the_code_pairs_nothing(ether):
    ipod = ether[0].ipod
    find(ipod)
    ipod.choose(NAME)
    ipod.wait_screen("pair", 30)
    ipod.choose("Cancel")
    ipod.wait_screen("alert", 30)
    print(ipod.message)
    ipod.home()
    open_bluetooth(ipod)
    assert "Paired" not in detail(ipod)


def test_pairing_shows_the_same_code_on_both_sides(ether):
    bench, headphones = ether
    ipod = bench.ipod
    find(ipod)
    ipod.wait(lambda: detail(ipod) and "Connected" not in detail(ipod), 20, "a free device")
    ipod.choose(NAME)
    ipod.wait_screen("pair", 30)
    assert f"{headphones.code:06}" in ipod.message[1], (headphones.code, ipod.message)
    print(ipod.message)
    ipod.choose("Pair")
    start = time.monotonic()
    ipod.wait_screen("wait", 10)
    ipod.wait(lambda: ipod.screen != "wait", 60, "the end of pairing")
    print(f"{time.monotonic() - start:.1f} s,", ipod.screen,
          ipod.rows() if ipod.screen == "bluetooth" else ipod.message)
    open_bluetooth(ipod)
    ipod.wait(lambda: "Paired" in detail(ipod) or "Connected" in detail(ipod), 20, "a paired device")


def as_service(command):
    return vm("export XDG_RUNTIME_DIR=/run/user/$(id -u ipodlink); "
              f"runuser -u ipodlink -- env XDG_RUNTIME_DIR=$XDG_RUNTIME_DIR {command}", check=False)


def bluetooth_sound(seconds=1.5):
    """What PipeWire hands to the A2DP encoder: (samples, rate)."""
    import soundfile

    as_service(f"timeout {seconds + 1.5} pw-record -P stream.capture.sink=true "
               f"--target {HEADPHONES} /tmp/a2dp.wav")
    samples, rate = soundfile.read("/tmp/a2dp.wav", dtype="int16")
    vm("rm -f /tmp/a2dp.wav")
    return samples[-int(seconds * rate):].astype(float), rate


def wait_for_bluetooth_sound(song, timeout=60):
    """The first song after a start waits for mpv to come from the card. The
    clocks of an emulated board and its headphones may differ by half a percent."""
    start = time.monotonic()
    while True:
        samples, rate = bluetooth_sound()
        peak = abs(samples).max() if samples.size else 0
        seconds = time.monotonic() - start
        if peak and abs(pitch(samples[:, 0], rate) / expected(song) - 1) < 0.01:
            print(f"{song} on the headphones within {seconds:.1f} s")
            return samples
        found = pitch(samples[:, 0], rate) if peak else 0
        print(f"after {seconds:.1f} s: {found:.1f} Hz, peak {peak:.0f}")
        assert seconds < timeout, (f"no {song} on the headphones: {samples.shape}, peak {peak}, {found:.1f} Hz "
                                   f"instead of {expected(song):.1f}")


def simulated(ipod, name, value):
    import ctypes

    with ipod.lock:
        ctypes.c_int.in_dll(ipod.lib, f"simulated_{name}").value = value


def volume_of_the_headphones():
    """PipeWire's own, 1.0 is full."""
    import json

    for entry in json.loads(as_service("pw-dump Node") or "[]"):
        if ((entry.get("info") or {}).get("props") or {}).get("node.name") == HEADPHONES:
            steps = entry["info"]["params"]["Props"][0]["channelVolumes"]
            return steps[0] ** (1 / 3)
    return None


def test_the_sound_goes_to_the_headphones(ether, album, music):  # noqa: F811
    """From the server to the iPod, through its sound settings, back over
    another endpoint of the cable, and to the headphones."""
    ipod = album.ipod
    open_bluetooth(ipod)
    ipod.wait(lambda: ipod.rows()[0][1] == NAME, 20, "the headphones as the output")
    open_album(ipod, "Album 0006")
    ipod.choose("Song 1 of 0006")
    loud = abs(wait_for_bluetooth_sound("so-6-0")).max()
    states = vm("for t in $(busctl tree --list org.bluez | grep hci0/dev.*/fd); do "
                "busctl get-property org.bluez $t org.bluez.MediaTransport1 State; done")
    assert '"active"' in states, states
    assert not ipod.heard or abs(heard(ipod, 0.1)[0]).max() == 0, "the iPod itself is silent"
    assert ipod.lib.sim_now_volume() == 50
    ipod.wheel(-10)  # the wheel turns the headphones down
    ipod.wait(lambda: volume_of_the_headphones() == pytest.approx(0.4, abs=0.01), 15, "the volume")
    assert "bluez" not in as_service("wpctl inspect @DEFAULT_AUDIO_SINK@"), "the players play to the iPod"
    print("peak", loud)


def holes(left, rate):
    """How long the silences of more than 2 ms are, in milliseconds."""
    silent, found = 0, []
    for sounds in [*(abs(left) > 100), True]:
        if sounds and silent > rate * 0.002:
            found.append(round(silent * 1000 / rate))
        silent = 0 if sounds else silent + 1
    return found


def on_the_headphones(frequency, seconds):
    samples, rate = bluetooth_sound(seconds)
    found = pitch(samples[:, 0], rate) if samples.size else 0
    assert abs(found / frequency - 1) < 0.01, f"{found} Hz instead of {frequency}: {samples.shape}"
    return samples, rate


def test_the_ipods_equaliser_is_heard_on_the_headphones(ether, album, music):  # noqa: F811
    ipod = album.ipod
    open_album(ipod, "Album 0010")
    ipod.choose("Song 1 of 0010")
    wait_for_bluetooth_sound("so-10-0")
    plain, rate = on_the_headphones(expected("so-10-0"), 4)
    print("holes in 4 s, ms:", holes(plain[:, 0], rate))
    simulated(ipod, "equaliser", 1)  # it halves the level
    try:
        time.sleep(1)
        equalised, _ = on_the_headphones(expected("so-10-0"), 2)
    finally:
        simulated(ipod, "equaliser", 0)
    ratio = (equalised ** 2).mean() ** 0.5 / (plain ** 2).mean() ** 0.5
    print(f"level with the equaliser: {ratio:.3f}")
    assert ratio == pytest.approx(0.5, rel=0.05)


def test_the_ipods_own_song_is_heard_on_the_headphones(ether, album, music):  # noqa: F811
    """A song from the iPod's own disk, for as long as it plays. An emulated
    processor misses a block of 23 ms now and then."""
    ipod = album.ipod
    simulated(ipod, "player_playing", 1)
    try:
        time.sleep(4)
        samples, rate = on_the_headphones(ipod.rate / 64, 8)
        found = holes(samples[:, 0], rate)
        print("holes in 8 s, ms:", found)
        assert sum(found) < 80
        assert not ipod.heard or abs(heard(ipod, 0.1)[0]).max() == 0, "the iPod itself is silent"
    finally:
        simulated(ipod, "player_playing", 0)
    open_album(ipod, "Album 0006")
    ipod.choose("Song 1 of 0006")
    wait_for_bluetooth_sound("so-6-0")


def headphone_button(name):
    """Over AVRCP, from the headphones' own controller."""
    paths = vm("busctl tree --list org.bluez | grep -E 'hci1/dev_[0-9A-F_]+$'").split()
    said = [vm(f"busctl call org.bluez {path} org.bluez.MediaControl1 {name} 2>&1", check=False) for path in paths]
    assert "" in [line.strip() for line in said], (paths, said)


def test_the_buttons_on_the_headphones(ether, album, music):  # noqa: F811
    ipod = album.ipod
    open_album(ipod, "Album 0010")
    ipod.choose("Song 1 of 0010")
    ipod.wait(lambda: ipod.now.title == "Song 1 of 0010" and ipod.now.playing, 20, "the song")
    print(ipod.now)
    wait_for_bluetooth_sound("so-10-0")
    headphone_button("Pause")
    ipod.wait(lambda: not ipod.now.playing, 15, "the pause")
    headphone_button("Play")
    ipod.wait(lambda: ipod.now.playing, 15, "the music again")
    headphone_button("Next")
    ipod.wait(lambda: ipod.now.title == "Song 2 of 0010", 15, "the next song")
    wait_for_bluetooth_sound("so-10-1")
    headphone_button("Previous")
    ipod.wait(lambda: ipod.now.position < 3000, 15, "the song from its beginning")
    assert ipod.now.title == "Song 2 of 0010"
    headphone_button("Previous")
    ipod.wait(lambda: ipod.now.title == "Song 1 of 0010", 15, "the song before")


def test_the_output_by_hand(ether, album, music):  # noqa: F811
    """From the headphones to the iPod's own jack and back, while it plays."""
    ipod = album.ipod
    open_album(ipod, "Album 0006")
    ipod.choose("Song 1 of 0006")
    wait_for_bluetooth_sound("so-6-0")
    for name in ("iPod", NAME):
        ipod.home()
        ipod.open_entry("Wireless")
        ipod.choose("Sound Output")
        ipod.wait_screen("outputs")
        assert [row[0] for row in ipod.rows()] == ["iPod", NAME]
        ipod.choose(name)
        ipod.wait(lambda: ipod.screen == "outputs" and ipod.row(0 if name == "iPod" else 1)[2], 30, name)
        if name == "iPod":
            wait_for_song(ipod, "so-6-0", 20)
        else:
            wait_for_bluetooth_sound("so-6-0")


def test_headphones_that_go_pause_the_music(ether, album, music):  # noqa: F811
    bench, headphones = ether
    ipod = bench.ipod
    bench.call(headphones.power(False))
    open_bluetooth(ipod)
    ipod.wait(lambda: ipod.rows()[0][1] != NAME, 30, "the iPod as the output")
    time.sleep(3)
    ipod.heard.clear()
    time.sleep(1)
    assert not ipod.heard or abs(heard(ipod, 0.5)[0]).max() == 0, "no surprise from the jack"
    ipod.open_now_playing()
    ipod.wait(lambda: not ipod.now.playing, 40, "the pause")
    ipod.key(PLAY)
    wait_for_song(ipod, "so-6-0", 30)
    bench.call(headphones.power(True))


def test_the_pairing_survives_a_restart(ether):
    bench, _ = ether
    bench.restart_service()
    open_bluetooth(bench.ipod)
    bench.ipod.wait(lambda: detail(bench.ipod), 20, "the paired headphones")


def test_headphones_that_are_off(ether):
    bench, headphones = ether
    ipod = bench.ipod
    bench.call(headphones.power(False))
    open_bluetooth(ipod)
    ipod.wait(lambda: "Connected" not in detail(ipod), 20, "the loss of the headphones")
    ipod.choose(NAME)
    ipod.wait_screen("device")
    ipod.choose("Connect")
    ipod.wait_screen("alert", 60)
    print(ipod.message)
    bench.call(headphones.power(True))


def test_forgetting(ether):
    ipod = ether[0].ipod
    open_bluetooth(ipod)
    ipod.choose(NAME)
    ipod.wait_screen("device")
    ipod.choose("Forget This Device")
    ipod.wait(lambda: "Paired" not in detail(ipod) and "Connected" not in detail(ipod), 20,
              "the headphones forgotten")


def test_bluez_restarting(ether):
    ipod = ether[0].ipod
    open_bluetooth(ipod)
    vm("systemctl restart bluetooth")
    ipod.wait(lambda: ipod.rows() and ipod.rows()[0][0].startswith("Bluetooth"), 40, "BlueZ again")


def test_an_adapter_that_is_pulled_out(ether):
    ipod = ether[0].ipod
    open_bluetooth(ipod)
    vm(f"{FOLDER}/bluetooth_up.sh down")
    ipod.wait(lambda: not ipod.rows(), 20, "no Bluetooth")
