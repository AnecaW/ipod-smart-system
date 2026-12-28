# SPDX-License-Identifier: GPL-3.0-only
"""The service and the virtual iPod in one process. IPOD_SIM names the shared
object of ipod/simulator/build.py."""

import asyncio
import faulthandler
import os
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
for folder in (ROOT / "raspberry-pi", ROOT / "raspberry-pi" / "tests", ROOT / "ipod" / "simulator"):
    sys.path.insert(0, str(folder))

from ipodlink.bluetooth import Bluetooth, Device  # noqa: E402
from ipodlink.model import Problem  # noqa: E402
from ipodlink.protocol_ids import BtClass, Result, Security, WifiStatus  # noqa: E402
from ipodlink.service import Hub  # noqa: E402
from ipodlink.sound import Sound  # noqa: E402
from ipodlink.transport import UsbTransport  # noqa: E402
from ipodlink.wifi import Network, Wifi  # noqa: E402


class FakeWifi(Wifi):
    """A radio with three networks. The VM tests use a real supplicant."""

    def __init__(self, vault):
        super().__init__(vault)
        self.device, self.on, self.joined, self.cable = object(), True, "", False
        self.pace = 0.1
        self.air = {"Thuis": (82, Security.WPA, "correct horse"), "Cafe": (45, Security.OPEN, ""),
                    "Kantoor": (30, Security.ENTERPRISE, "")}
        self.known = set()

    async def start(self):
        pass

    async def status(self):
        if not self.on:
            return False, WifiStatus.OFF, 0, "", ""
        if self.joined:
            return True, WifiStatus.CONNECTED, 82, self.joined, "192.168.1.23"
        return True, WifiStatus.IDLE, 0, "", ""

    async def wired(self):
        return self.cable

    async def power(self, on):
        self.on, self.joined = on, self.joined if on else ""

    async def scan(self):
        await asyncio.sleep(0.1)
        return await self.networks()

    async def networks(self):
        return [Network(n, s, k, n in self.known, n == self.joined)
                for n, (s, k, _) in self.air.items()]

    async def connect(self, name, security, secret, hidden=False):
        await asyncio.sleep(self.pace)
        if name not in self.air:
            raise Problem(Result.NOT_FOUND, "The network is out of reach.")
        if self.air[name][2] != secret and name not in self.known:
            raise Problem(Result.BAD_SECRET, "Check the password and try again.")
        self.known.add(name)
        self.joined = name

    async def disconnect(self):
        self.joined = ""

    async def forget(self, name):
        self.known.discard(name)
        self.joined = "" if self.joined == name else self.joined


class FakeBluetooth(Bluetooth):
    def __init__(self):
        super().__init__()
        self.adapter, self.powered, self.searching = object(), False, False
        self.air = [Device("AA:BB:CC:00:00:01", "Koptelefoon", BtClass.HEADPHONES, battery=70),
                    Device("AA:BB:CC:00:00:02", "Telefoon", BtClass.PHONE)]
        self.seen = []

    async def start(self):
        pass

    on = property(lambda self: self.powered)
    scanning = property(lambda self: self.searching)

    def devices(self):
        return [d for d in self.air if d in self.seen or d.paired]

    async def power(self, on):
        self.powered = on

    async def scan(self, on):
        self.searching = on
        self.seen = list(self.air) if on else self.seen
        self.on_change()

    async def connect(self, address):
        device = next((d for d in self.air if d.address == address), None)
        if not device:
            raise Problem(Result.TIMEOUT, "The device did not answer. Is it on?")
        if not device.paired and device.kind == BtClass.PHONE:
            self.pairing = "path"
            self.objects = {"path": {"org.bluez.Device1": {"Name": device.name}}}
            if not await self.confirm("path", 123456):
                raise Problem(Result.FAILED, "Pairing was refused.")
        device.paired = device.connected = True

    async def disconnect(self, address):
        for device in self.air:
            device.connected &= device.address != address
        self.on_change()

    async def forget(self, address):
        for device in self.air:
            if device.address == address:
                device.paired = device.connected = False

    def is_audio(self, address):
        return address.endswith("01")

    async def connect_sound(self, address):
        self.asked_for_sound = address


class FakeSound(Sound):
    late = 0  # so many times PipeWire does not know the headphones yet
    plugged = {}  # sound cards on USB

    async def use_ipod(self):
        self.at_ipod()
        return True

    async def cards(self):
        return dict(self.plugged)

    async def _use(self, output, name, by_ipod, matches):
        if self.late:
            self.late -= 1
            await asyncio.sleep(0.05)
            return False
        self._leave()
        self.output, self.name = output, name
        self.back = Headphones() if by_ipod else None
        return True

    async def set_volume(self, percent):
        self.volume = percent


class Headphones:
    """What the iPod sent for them."""

    def __init__(self):
        self.blocks = []

    def take(self, block):
        if block:
            self.blocks.append(block)

    def close(self):
        pass

    def heard(self):
        """(samples of the left channel, rate) of the last blocks."""
        import numpy as np

        last = self.blocks[-20:]
        rate = int.from_bytes(last[-1][4:8], "little") if last else 0
        return np.frombuffer(b"".join(b[8:] for b in last), np.int16)[::2].astype(float), rate


class Loop:
    """An event loop on a thread of its own."""

    def __init__(self):
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self.loop.run_forever, daemon=True).start()

    def call(self, work, timeout=30):
        try:
            return asyncio.run_coroutine_threadsafe(work, self.loop).result(timeout)
        except TimeoutError:
            faulthandler.dump_traceback(all_threads=True)  # a loop that hangs shows where
            raise

    def end(self):
        self.loop.call_soon_threadsafe(self.loop.stop)


class Pair(Loop):
    """The service on a loop of its own, and the iPod. `nearby`: with the
    servers that the network around this computer really announces."""

    def __init__(self, ipod, directory, nearby=False, **options):
        from ipod_sim import DirectDevice

        super().__init__()
        self.ipod = ipod
        transport = UsbTransport(DirectDevice.finder(ipod))

        async def make():
            hub = Hub(directory / "state", directory / "run", directory / "cache", transport,
                      bluetooth=FakeBluetooth(), sound=FakeSound(),
                      player_options=["--ao=null"], **options)
            hub.wifi = FakeWifi(hub.vault)
            if not nearby:
                hub.servers.start = self._nothing
            hub._wire()
            return hub

        self.hub = self.call(make())
        self.call(self.hub.start())
        self.running = None

    @staticmethod
    async def _nothing():
        pass

    async def _begin(self):
        return asyncio.create_task(self.hub.link.run())

    async def _end(self):
        task, self.running = self.running, None
        task.cancel()
        await asyncio.wait([task])

    def connect(self):
        self.ipod.plug()
        self.ipod.wait(lambda: self.ipod.usb_state == 4, 5, "Wireless on the cable")
        if not self.running:
            self.running = self.call(self._begin())
        self.ipod.wait(lambda: self.hub.link.connected, 5, "a connection")

        def welcomed():
            with self.ipod.lock:
                self.ipod.open_entry("Wireless")
                self.ipod.wheel(2)
                caption = self.ipod.caption
                self.ipod.home()
            return caption != "No Module Connected"

        self.ipod.wait(welcomed, 10, "a welcome")

    def close(self):
        if self.running:
            self.call(self._end())
        self.call(self.hub.stop())
        self.call(asyncio.sleep(0.05))
        self.end()


@pytest.fixture(scope="session")
def ipod():
    """One iPod for the session: the extension holds its state in statics, as
    on a device that stays on."""
    from ipod_sim import Ipod

    ipod = Ipod(os.environ["IPOD_SIM"])
    ipod.run()
    yield ipod
    ipod.stop()


@pytest.fixture
def pair(request, ipod, tmp_path):
    made = Pair(ipod, tmp_path, nearby=getattr(request.module, "NEARBY", False))
    made.connect()
    yield made
    made.close()
    ipod.home()
    ipod.plug(False)
