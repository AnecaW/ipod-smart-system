# SPDX-License-Identifier: GPL-3.0-only
"""Pairing and playing with Mornye itself: its own `mornye-link` server, found
over the network, as the desktop app runs it. MORNYE_HOST names the program of
scripts/build_mornye_host.sh; without it these tests are skipped."""

import io
import json
import os
import queue
import subprocess
import threading
import time

import pytest
import servers
from ipod_sim import MENU
from ipodlink.model import Problem
from ipodlink.mornye import link

NEARBY = True  # it is found as in reality
PROGRAM = os.environ.get("MORNYE_HOST")
pytestmark = pytest.mark.skipif(not PROGRAM, reason="MORNYE_HOST is not set")


class Computer:
    """A computer with Mornye open and `albums` albums of two songs."""

    def __init__(self, folder, name="Studio Mac", albums=30):
        self.folder, self.name = folder, name
        songs = folder / "music"
        songs.mkdir(parents=True)
        rows = [{"catalogVersion": 1, "generatedMs": 1700000000000, "count": 2 * albums}]
        for i in range(albums):
            (songs / f"{i}.jpg").write_bytes(servers.cover(i))
            for n in range(2):
                path = songs / f"{i}-{n}.flac"
                path.write_bytes(servers.tone(220 + 20 * i, 4) if i < 2 else b"fLaC")
                rows.append({"id": f"s{i}-{n}", "title": f"Track {n + 1} of {i:02d}", "artist": "Dorothea",
                             "album": f"Link {i:02d}", "track": n + 1, "durationMs": 4000, "path": str(path),
                             "size": path.stat().st_size, "suffix": "flac", "sampleRate": 44100, "bitDepth": 16,
                             "coverPath": str(songs / f"{i}.jpg")})
        (folder / "catalog.ndjson").write_text("\n".join(map(json.dumps, rows)))
        self.start()

    def start(self):
        self.process = subprocess.Popen([PROGRAM, self.folder / "state", self.folder / "catalog.ndjson", self.name],
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.lines = queue.Queue()
        threading.Thread(target=self._read, args=(self.process.stdout,), daemon=True).start()
        self.info = self.expect("ready")

    def _read(self, out):
        for line in out:
            self.lines.put(json.loads(line))

    def expect(self, key):
        while True:
            line = self.lines.get(timeout=15)
            if key in line:
                return line

    def tell(self, command):
        self.process.stdin.write(command + "\n")
        self.process.stdin.flush()

    def open_pairing(self):
        """What its screen shows: the PIN."""
        self.tell("pair")
        return self.expect("pin")["pin"]

    def asked(self):
        """The dialog "Allow iPod?" on its screen."""
        while True:
            line = self.expect("event")
            if line["event"] == "linkPairRequest":
                return line["args"]

    def stop(self):
        self.process.stdin.close()
        self.process.wait(10)


@pytest.fixture
def computer(tmp_path):
    made = Computer(tmp_path / "computer")
    yield made
    made.stop()


def pair_up(ipod, computer):
    ipod.open_entry("Mornye")
    ipod.wait_screen("covers")
    ipod.wait(lambda: any(r[0] == computer.name for r in ipod.rows()), 20, "the computer nearby")
    pin = computer.open_pairing()
    ipod.choose(computer.name)
    ipod.wait_screen("typing", 20)
    ipod.type(pin)
    ipod.accept()
    ipod.wait_screen("menu", 20)
    computer.expect("event")


def write_address(ipod, address):
    ipod.open_entry("Mornye")
    ipod.choose("Add Server")
    ipod.wait_screen("kinds")
    ipod.choose("Mornye")
    ipod.wait_screen("typing")
    ipod.clear()
    ipod.type(address)
    ipod.accept()


def test_an_ip_address_is_enough_and_the_computer_asks_to_allow_it(ipod, pair, computer):
    """No port, no PIN: the owner allows the iPod, and both show the same digits."""
    write_address(ipod, "127.0.0.1")
    asked = computer.asked()
    assert asked["name"] == "iPod"
    ipod.wait_screen("pair", 20)
    assert ipod.message == ("Same Code?", f"Mornye on Studio Mac asks to allow this iPod. Does it show {asked['code']}?")
    ipod.choose("Pair")
    ipod.wait_screen("wait", 5)
    assert ipod.message == ("Allow This iPod There", "Studio Mac")
    computer.tell(f"allow {asked['requestId']}")
    ipod.wait(lambda: ipod.screen == "menu" and ipod.title == "Studio Mac" and ipod.count == 9, 20, "the library")
    ipod.key(MENU)
    ipod.wait(lambda: ipod.screen == "covers" and ipod.row(0)[0] == "Studio Mac", 5, "the list with the computer")
    names = [r[0] for r in ipod.rows()]  # other computers around may be there too
    assert names.count("Studio Mac") == 1 and names[-2:] == ["Add Server", "Remove Server"]


def test_allowed_before_the_listener_agrees(ipod, pair, computer):
    ipod.open_entry("Mornye")
    ipod.wait(lambda: any(r[0] == "Studio Mac" for r in ipod.rows()), 20, "the computer nearby")
    ipod.choose("Studio Mac")
    asked = computer.asked()
    computer.tell(f"allow {asked['requestId']}")
    ipod.wait_screen("pair", 20)
    time.sleep(1)
    assert ipod.screen == "pair" and not pair.hub.servers.saved, "both have to agree"
    ipod.choose("Pair")
    ipod.wait_screen("menu", 20)


def test_a_computer_that_refuses_and_a_listener_who_does(ipod, pair, computer):
    write_address(ipod, "127.0.0.1")
    asked = computer.asked()
    ipod.wait_screen("pair", 20)
    computer.tell(f"deny {asked['requestId']}")
    ipod.wait_screen("alert", 20)
    assert ipod.message[1] == "The computer did not allow this iPod."
    ipod.home()
    write_address(ipod, "127.0.0.1")
    computer.asked()
    ipod.wait_screen("pair", 20)
    ipod.choose("Cancel")
    ipod.wait(lambda: ipod.screen != "pair", 5, "the question gone")
    time.sleep(1)
    assert not pair.hub.servers.saved


def test_an_open_pairing_window_asks_for_its_pin(ipod, pair, computer):
    pin = computer.open_pairing()
    write_address(ipod, f"https://127.0.0.1:{computer.info['ready']}")
    ipod.wait(lambda: ipod.screen == "typing" and ipod.title == "Pairing PIN", 20, "the PIN")
    ipod.type(pin)
    ipod.accept()
    ipod.wait_screen("menu", 20)
    assert len(pair.hub.servers.saved) == 1


def test_an_address_without_mornye(ipod, pair):
    write_address(ipod, "127.0.0.1:9")
    ipod.wait_screen("alert", 20)
    assert ipod.message == ("Not Found", "No Mornye answers at 127.0.0.1. Is Mornye open there, with sharing on?")


def test_the_digits_are_those_of_mornye():
    """The known values of compare.rs."""
    fingerprint, counting = "ab" * 32, bytes(range(64))
    assert link.commitment("phone-1", fingerprint, counting[:32]).hex() == (
        "6f2d0df701e56ac811e9ac60e4f88eafd0ef94c8332828d5e6eb589339095f93")
    assert link.code("phone-1", fingerprint, counting[:32], counting[32:]) == 189987


def test_the_computer_is_found_and_pairs_with_its_pin(ipod, pair, computer, tmp_path):
    ipod.open_entry("Mornye")
    ipod.wait_screen("covers")
    ipod.wait(lambda: ("Studio Mac", "Found nearby, select to pair") in ipod.rows(), 20, "the computer nearby")
    pin = computer.open_pairing()
    wrong = f"{(int(pin) + 1) % 1000000:06}"
    ipod.choose("Studio Mac")
    ipod.wait_screen("typing", 20)
    assert ipod.strip() == [*"0123456789", "Done"], "a PIN has digits alone"
    ipod.type(wrong)
    ipod.accept()
    ipod.wait_screen("alert", 20)
    assert ipod.message[1] == "The PIN is not right.", ipod.message
    ipod.home()
    time.sleep(1.1)  # one attempt a second
    pair_up(ipod, computer)
    assert ipod.wait(lambda: len(ipod.rows()) == 9, 10, "the library")
    server = next(iter(pair.hub.servers.saved.values()))
    assert server["fingerprint"] == computer.info["fingerprint"].lower()
    assert '"secret": ""' not in (tmp_path / "state" / "settings.json").read_text()


def test_its_library_covers_and_songs(ipod, pair, computer):
    pair_up(ipod, computer)
    ipod.choose("Albums")
    ipod.wait(lambda: ipod.title == "Albums" and ipod.count == 1 + 30, 10, "All Songs and 30 albums")
    ipod.choose("Link 01")
    ipod.wait(lambda: [r[0] for r in ipod.rows()] == ["Track 1 of 01", "Track 2 of 01"], 10, "the album")
    library = pair.hub.servers.current
    songs = pair.call(library.client.call("search3", query="Track 1 of 01", songCount=5, albumCount=0,
                                          artistCount=0))["searchResult3"]["song"]
    track = library.track(next(s for s in songs if s["album"] == "Link 01"))

    async def fetch(start):
        _, body = await track.source.open(start)
        return b"".join([chunk async for chunk in body])

    file = (computer.folder / "music" / "1-0.flac").read_bytes()
    assert pair.call(fetch(0)) == file, "the file itself, not a transcode"
    assert pair.call(fetch(30000)) == file[30000:], "and from any place in it"
    from PIL import Image

    picture = pair.call(track.art.load())
    with Image.open(io.BytesIO(picture)) as image:
        assert image.width >= 120


def test_an_impostor_with_another_certificate_gets_nothing(pair, computer, tmp_path):
    address = f"https://127.0.0.1:{computer.info['ready']}"
    with pytest.raises(Problem, match="certificate"):
        pair.call(link.probe(address, "00" * 32))
    info = pair.call(link.probe(address, computer.info["fingerprint"]))
    pin = computer.open_pairing()
    with pytest.raises(Exception):  # the key exchange is bound to the certificate
        pair.call(link.pair(address, {**info, "fingerprint": "11" * 32}, pin, "device"))


def test_it_needs_its_pairing_window(pair, computer):
    address = f"https://127.0.0.1:{computer.info['ready']}"
    info = pair.call(link.probe(address))
    with pytest.raises(Problem) as told:
        pair.call(link.pair(address, info, "123456", "device"))
    assert "Open pairing" in told.value.text


def test_the_computer_restarts(ipod, pair, computer):
    pair_up(ipod, computer)
    computer.stop()
    ipod.home()
    ipod.open_entry("Mornye")
    ipod.wait_screen("covers")
    ipod.choose("Studio Mac")
    ipod.wait_screen("alert", 40)
    computer.start()
    time.sleep(2)
    ipod.home()
    ipod.open_library(timeout=30)
    assert ipod.count == 9, "the library without a new PIN"


def test_the_address_on_our_own_network_goes_first():
    from ipaddress import ip_network

    from ipodlink.mornye.servers import nearest

    ours = [ip_network("127.0.0.0/8"), ip_network("192.168.1.0/24")]
    assert nearest(["172.27.64.1", "192.168.1.142", "100.89.243.66"], ours) == "192.168.1.142"
    assert nearest(["10.1.1.1", "172.27.64.1"], ours) == "10.1.1.1"
