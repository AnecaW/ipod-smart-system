# SPDX-License-Identifier: GPL-3.0-only
"""The Raspberry Pi's service beside the emulated iPod, with pretended radios
and servers: the ones of raspberry-pi/tests. For looking at the real screens.

    desk.py <socket> [--usb] [--servers N] [--albums N] [--spotify] [--nearby]
            [--headphones FILE] [--tone] [--mornye PROGRAM] [--network wifi|cable]
            [--thumb SOCKET]

The socket is the machine's mailbox, or with --usb the port behind its USB
controller; the signal USR1 then pulls the cable out, or puts it in again.
--spotify is signed in to a pretended Spotify. --nearby also shows the servers
that the network around this computer announces. --headphones has Bluetooth
headphones connected: the iPod then sends what it plays, and it goes to FILE as
16-bit stereo; the signal USR2 disconnects them or connects them again. --phone has a pretended
iPhone connected, which calls when the thumb gets the line "ring"; with
--microphone, or headphones, it can be answered. --tone
sends four tones to the iPod for as long as it is connected. --mornye is the
program of scripts/build_mornye_host.sh: Mornye on this computer, whose owner
allows an iPod ten seconds after it asks.
"""

import argparse
import asyncio
import itertools
import logging
import queue
import signal
import socket
import struct
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "raspberry-pi" / "tests"))

import servers  # noqa: E402
from conftest import FakeBluetooth, FakeSound, FakeWifi  # noqa: E402
from ipodlink.protocol_ids import WifiStatus  # noqa: E402
from ipodlink.service import Hub  # noqa: E402
from ipodlink.transport import UsbTransport  # noqa: E402
from cable import Cable  # noqa: E402
from mailbox import Mailbox  # noqa: E402

sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "ipod" / "tests")]

NAMES = ["Thuis", "Muziekkamer", "Atelier", "Kantoor", "Zolder", "Studio", "Keuken", "Tuinhuis"]


async def nothing():
    pass


async def pretend_soloist(hub, spotify):
    """Songs of the pretended Spotify play on the iPod, without a sound."""
    import aiohttp

    soloist = hub.spotify.soloist
    program = Path(tempfile.mkdtemp()) / "soloist"
    fake = ROOT / "raspberry-pi/tests/fake_soloist.py"
    program.write_text(f'#!/bin/sh\nexec {sys.executable} {fake} "$@"\n')
    program.chmod(0o755)
    soloist.command = str(program)
    await soloist.save_key("solo-desk")
    (soloist.directory / "chosen").touch()

    class Begin:
        async def begin(self, body):
            port = (soloist.directory / "ws.port").read_text()
            async with aiohttp.ClientSession() as http:
                await http.post(f"http://127.0.0.1:{port}/begin", json=body)

    spotify.soloist = Begin()


async def pretend_phone(hub, microphone):
    from ipodlink.phone import contacts_of, plain
    from test_phone import CALLS, CARDS, Iphone

    phone, book = Iphone(), hub.phone.book

    async def read(address):
        book.contacts = sorted(contacts_of(CARDS), key=lambda c: c.name)
        book.recents = contacts_of(CALLS)
        book.by_number = {plain(n)[-9:]: c.name for c in book.contacts for _, n in c.numbers}

    book.read = read
    hub.phone.has_microphone = lambda: bool(microphone)
    hub.bluetooth.objects["phone"] = {"org.bluez.Device1": {"Address": "0C", "Name": "iPhone van Ann"}}
    hub.phone.connected("phone", phone.near)
    return phone


class Thumb:
    """scripts/ipod_remote.py for this iPod, over a socket: a line of steps, and
    what they print. "switching" is ipod/tests/switching.py. USB Debug has to be
    on in its settings."""

    def __init__(self, cable, path):
        self.cable, self.phone = cable, None
        path = Path(path)
        path.unlink(missing_ok=True)
        self.server = socket.socket(socket.AF_UNIX)
        self.server.bind(str(path))
        self.server.listen()
        threading.Thread(target=self._serve, daemon=True).start()

    def ctrl_transfer(self, kind, request, value, index, more, timeout):
        if kind & 0x80:
            return self.cable.port.control(kind, request, value, index, length=more)
        return self.cable.port.control(kind, request, value, index)

    def _serve(self):
        import ipod_remote
        import switching

        def log(line, **_):
            logging.info("switching %s", line)

        while True:
            client = self.server.accept()[0]
            steps = client.recv(65536).decode().split()
            try:
                ipod = ipod_remote.Ipod(self)
                if steps[0] == "ring":
                    self.phone.ring()
                    said = ""
                elif steps[0] == "switching":
                    said = str(switching.soak(ipod, int(steps[1]), dict(s.split("=", 1) for s in steps[2:]), log))
                else:
                    said = ipod_remote.walk(ipod, steps)
            except (Exception, SystemExit) as error:
                said = f"{type(error).__name__}: {error}"
            client.sendall((said or "ok").encode())
            client.close()


class Tape:
    """Headphones that write down what they hear."""

    def __init__(self, path):
        self.file, self.rate, self.number, self.lost = open(path, "ab", 0), 0, None, 0

    def take(self, block):
        if not block:
            return
        magic, number, rate = struct.unpack_from("<HHI", block)
        if self.number is not None:
            self.lost += (number - self.number - 1) & 0xFFFF
        self.number = number
        if rate != self.rate:
            self.rate = rate
            logging.info("the iPod sends its sound at %d Hz (%#x)", rate, magic)
        self.file.write(block[8:])

    def close(self):
        logging.info("the headphones missed %d blocks", self.lost)
        self.file.close()


def tones(rate=44100, hertz=(60, 440, 2000, 9000), level=0.1):
    """A second of them together, a little louder on the left."""
    import math

    return b"".join(struct.pack("<hh", int(both), int(both * 0.8)) for both in (
        sum(32767 * level * math.sin(2 * math.pi * f * i / rate) for f in hertz) for i in range(rate)))


def mornye_of_an_owner(program, folder):
    """Mornye itself, to be paired with by its address."""
    from test_mornye_link import Computer

    test_mornye_link = sys.modules[Computer.__module__]
    test_mornye_link.PROGRAM = program
    computer = Computer(folder, "PC van Ann")

    def owner():
        while True:
            try:
                asked = computer.asked()
            except queue.Empty:
                continue
            logging.info("Mornye asks: allow %s, code %s?", asked["name"], asked["code"])
            time.sleep(10)
            computer.tell(f"allow {asked['requestId']}")

    threading.Thread(target=owner, daemon=True).start()


async def main(options):
    ipod = (Cable if options.usb else Mailbox)(options.socket)
    if options.usb:
        states = itertools.cycle((False, True))

        def plug():
            there = next(states)
            logging.info("the cable goes %s", "in" if there else "out")
            ipod.port.cable(there)

        asyncio.get_running_loop().add_signal_handler(signal.SIGUSR1, plug)
    with tempfile.TemporaryDirectory(prefix="ipod-desk-") as folder:
        folder = Path(folder)
        hub = Hub(folder / "state", folder / "run", folder / "cache", UsbTransport(ipod.find),
                  bluetooth=FakeBluetooth(), sound=FakeSound(), player_options=["--ao=null"])
        hub.wifi = FakeWifi(hub.vault)
        if not options.nearby:
            hub.servers.start = nothing
        hub._wire()
        if options.mornye:
            mornye_of_an_owner(options.mornye, folder / "mornye")

            async def at_home():
                return True, WifiStatus.CONNECTED, 82, "Thuis", "127.0.0.2"

            hub.wifi.status = at_home
        if options.network:
            hub.wifi.joined, hub.wifi.cable = "Thuis", options.network == "cable"
        if options.headphones:
            sound, bluetooth = hub.sound, hub.bluetooth
            both_ways = itertools.cycle((True, False))

            async def use(address, name, by_ipod=False):
                sound.output, sound.name = sound.BLUETOOTH, name
                sound.back = Tape(options.headphones) if by_ipod else None
                logging.info("the headphones get %s", "the iPod's sound" if by_ipod else "nothing")
                return True

            async def wear():
                on = next(both_ways)
                await (bluetooth.connect if on else bluetooth.disconnect)(bluetooth.air[0].address)
                logging.info("the headphones are %s", "connected" if on else "gone")
                await hub.send_bluetooth()

            sound.use_bluetooth = use
            bluetooth.powered = True
            asyncio.get_running_loop().add_signal_handler(signal.SIGUSR2, lambda: asyncio.ensure_future(wear()))
            asyncio.get_running_loop().call_later(8, lambda: asyncio.ensure_future(wear()))
        if options.tone:
            find, sample = ipod.find, tones()

            def find_and_play():
                device = find()
                threading.Timer(3, device.sound, (44100, sample)).start()
                return device

            hub.link.find = find_and_play
        thumb = Thumb(ipod, options.thumb) if options.thumb else None
        await hub.start()
        if options.phone:
            phone = await pretend_phone(hub, options.headphones or options.microphone)
            if thumb:
                thumb.phone = phone
        for number in range(options.servers):
            music = servers.MusicServer(albums=options.albums, songs=7, seconds=options.seconds)
            _, port = await servers.serve(music.app())
            library = await hub.servers.add(0, f"http://127.0.0.1:{port}", servers.USER,
                                            servers.PASSWORD)
            hub.servers.saved[library.id]["name"] = library.name = NAMES[number % len(NAMES)]
        if options.spotify:
            spotify = servers.SpotifyServer()
            _, port = await servers.serve(spotify.app())
            spotify.url = f"http://127.0.0.1:{port}"
            hub.spotify.web.accounts, hub.spotify.web.api = spotify.url, spotify.url + "/v1"
            hub.vault.set("spotify_client", "0" * 32)
            hub.vault.set("spotify_refresh", hub.vault.seal("refresh-1"))
            await pretend_soloist(hub, spotify)
        logging.info("ready")
        await hub.link.run()


parser = argparse.ArgumentParser()
parser.add_argument("socket")
parser.add_argument("--usb", action="store_true")
parser.add_argument("--servers", type=int, default=5)
parser.add_argument("--albums", type=int, default=40)
parser.add_argument("--seconds", type=int, default=60)
parser.add_argument("--spotify", action="store_true")
parser.add_argument("--thumb", metavar="SOCKET")
parser.add_argument("--phone", action="store_true")
parser.add_argument("--microphone", action="store_true")
parser.add_argument("--network", choices=("wifi", "cable"))
parser.add_argument("--nearby", action="store_true")
parser.add_argument("--headphones", metavar="FILE")
parser.add_argument("--tone", action="store_true")
parser.add_argument("--mornye", metavar="PROGRAM")
parser.add_argument("--name", default=socket.gethostname(), help="what the Raspberry Pi is called")
logging.basicConfig(level=logging.DEBUG, format="%(asctime)s %(name)s %(message)s")
logging.getLogger("asyncio").setLevel(logging.INFO)
logging.getLogger("PIL").setLevel(logging.INFO)
arguments = parser.parse_args()
socket.gethostname = lambda: arguments.name
asyncio.run(main(arguments))
