# SPDX-License-Identifier: GPL-3.0-only
"""Bluetooth through BlueZ: finding, pairing, connecting and forgetting
devices. Sound to headphones is PipeWire's part; see sound.py."""

import asyncio
import logging
from dataclasses import dataclass

from .background import background, unblock
from .model import Problem
from .protocol_ids import BtClass, Remote, Result

log = logging.getLogger("ipodlink.bluetooth")
BLUEZ = "org.bluez"
AGENT = "/org/ipodlink/agent"
PLAYER = "/org/ipodlink/player"
SCAN_S = 45
CLASSES = {
    "audio-headset": BtClass.HEADPHONES, "audio-headphones": BtClass.HEADPHONES,
    "audio-card": BtClass.SPEAKER, "audio-speakers": BtClass.SPEAKER, "phone": BtClass.PHONE,
    "computer": BtClass.COMPUTER, "input-keyboard": BtClass.INPUT, "input-mouse": BtClass.INPUT,
    "input-gaming": BtClass.INPUT, "multimedia-player": BtClass.OTHER,
}
AUDIO_SINK, GATEWAY = "0000110b-0000-1000-8000-00805f9b34fb", "0000111f-0000-1000-8000-00805f9b34fb"
HANDS_FREE = "0000111e-0000-1000-8000-00805f9b34fb"


@dataclass
class Device:
    address: str
    name: str
    kind: int = BtClass.OTHER
    paired: bool = False
    connected: bool = False
    battery: int = 255
    signal: int = -200


def _agent(owner):
    """The pairing agent: numbers to compare go to the iPod's screen."""
    from dbus_fast import DBusError
    from dbus_fast.service import ServiceInterface, method

    class Agent(ServiceInterface):
        def __init__(self):
            super().__init__("org.bluez.Agent1")

        @method()
        def Release(self):
            pass

        @method()
        def Cancel(self):
            owner.answer(False)

        @method()
        async def RequestConfirmation(self, device: "o", passkey: "u"):  # noqa: F821
            if not await owner.confirm(device, passkey):
                raise DBusError("org.bluez.Error.Rejected", "refused")

        @method()
        def RequestPinCode(self, device: "o") -> "s":  # noqa: F821
            return "0000"  # headphones from before 2.1

        @method()
        def RequestAuthorization(self, device: "o"):  # noqa: F821
            owner.only_asked(device)

        @method()
        def AuthorizeService(self, device: "o", uuid: "s"):  # noqa: F821
            pass

    return Agent()


def _player(owner):
    """What headphones and cars see of the music, and whom their buttons ask.
    BlueZ takes a player in the form of MPRIS."""
    from dbus_fast import PropertyAccess, Variant
    from dbus_fast.service import ServiceInterface, dbus_property, method

    class Player(ServiceInterface):
        def __init__(self):
            super().__init__("org.mpris.MediaPlayer2.Player")
            self.status, self.song = "Stopped", {}

        def values(self):
            return {"PlaybackStatus": Variant("s", self.status), "Metadata": Variant("a{sv}", self.song)} | {
                name: Variant("b", True) for name in ("CanPlay", "CanPause", "CanGoNext", "CanGoPrevious", "CanControl")}

        @method()
        def Play(self):
            owner.on_remote(Remote.PLAY)

        @method()
        def Pause(self):
            owner.on_remote(Remote.PAUSE)

        @method()
        def Stop(self):
            owner.on_remote(Remote.PAUSE)

        @method()
        def PlayPause(self):
            owner.on_remote(Remote.TOGGLE)

        @method()
        def Next(self):
            owner.on_remote(Remote.NEXT)

        @method()
        def Previous(self):
            owner.on_remote(Remote.PREVIOUS)

        @dbus_property(access=PropertyAccess.READ)
        def PlaybackStatus(self) -> "s":  # noqa: F821
            return self.status

        @dbus_property(access=PropertyAccess.READ)
        def Metadata(self) -> "a{sv}":  # noqa: F821, F722
            return self.song

    return Player()


class Bluetooth:
    def __init__(self):
        self.on_remote = lambda remote: None
        self.player = None
        self.on_change = lambda: None
        self.on_adapter = None  # a coroutine: for what else needs one
        self.on_prompt = lambda code, name: None
        self.adapter = self.bus = None
        self.objects, self.scan_task, self.pending, self.pairing = {}, None, None, None
        self.scan_lock, self.choosing = asyncio.Lock(), asyncio.Lock()
        self.daemon = None  # its name on the bus

    @property
    def available(self):
        return self.adapter is not None

    async def start(self):
        from dbus_fast import BusType
        from dbus_fast.aio import MessageBus

        try:
            self.bus = await MessageBus(bus_type=BusType.SYSTEM, negotiate_unix_fd=True).connect()
            manager = await self._get("/", "org.freedesktop.DBus.ObjectManager")
            manager.on_interfaces_added(self._added)
            manager.on_interfaces_removed(self._removed)
            self.bus.add_message_handler(self._signal)
            self.bus.export(AGENT, _agent(self))
            self.player = _player(self)
            self.bus.export(PLAYER, self.player)
            await self._match()
            await self._load()
        except Exception as error:
            log.warning("BlueZ is not available: %s", error)

    async def _load(self):
        """What BlueZ knows; again when its daemon was restarted."""
        manager = await self._get("/", "org.freedesktop.DBus.ObjectManager")
        for path, interfaces in (await manager.call_get_managed_objects()).items():
            self._store(path, interfaces)
        await self._choose_adapter()

    async def _match(self):
        from dbus_fast import Message

        for rule in ("type='signal',sender='org.bluez',member='PropertiesChanged',"
                     "interface='org.freedesktop.DBus.Properties'",
                     "type='signal',sender='org.freedesktop.DBus',member='NameOwnerChanged',"
                     "arg0='org.bluez'"):
            await self.bus.call(Message(
                destination="org.freedesktop.DBus", path="/org/freedesktop/DBus",
                interface="org.freedesktop.DBus", member="AddMatch", signature="s", body=[rule]))

    def _daemon_changed(self, owner):
        """What it knew goes with it, before the first word of a new one."""
        log.info("BlueZ %s", "is back" if owner else "has gone")
        self.daemon, self.objects, self.adapter = owner, {}, None
        if self.scan_task:
            self.scan_task.cancel()
        self.on_change()
        if owner:
            background(self._settle(owner))

    async def _settle(self, owner):
        """Until it has found its adapters."""
        for wait in (1, 2, 4, 8):
            await asyncio.sleep(wait)
            if self.adapter or self.daemon != owner:
                return
            try:
                await self._load()
            except Exception as error:
                log.warning("BlueZ came back without an answer: %s", error)

    async def _choose_adapter(self):
        async with self.choosing:
            path = next((p for p, i in sorted(self.objects.items()) if "org.bluez.Adapter1" in i), None)
            if not path or self.adapter:
                return
            adapter = await self._get(path, "org.bluez.Adapter1")
            agents = await self._get("/org/bluez", "org.bluez.AgentManager1")
            if path not in self.objects:
                return  # it went meanwhile
            self.adapter_path, self.adapter = path, adapter
            log.info("the adapter is %s", path.rsplit("/", 1)[1])
            try:
                await agents.call_register_agent(AGENT, "DisplayYesNo")
                await agents.call_request_default_agent(AGENT)
            except Exception as error:  # registered with an adapter that went
                log.debug("agent: %s", error)
            try:
                media = await self._get(path, "org.bluez.Media1")
                await media.call_register_player(PLAYER, self.player.values())
            except Exception as error:
                log.warning("the buttons of headphones have no player: %s", error)
            if self.on_adapter:
                await self.on_adapter()
        self.on_change()

    async def _adapter_came(self):
        await asyncio.sleep(0.5)  # they come together in any order, and the first is meant
        try:
            await self._choose_adapter()
        except Exception as error:  # it went while it was looked at
            log.warning("an adapter came without an answer: %s", error)

    async def _get(self, path, interface):
        node = await self.bus.introspect(BLUEZ, path)
        return self.bus.get_proxy_object(BLUEZ, path, node).get_interface(interface)

    # BlueZ's objects, followed through its signals

    def _store(self, path, interfaces):
        kept = self.objects.setdefault(path, {})
        for name, values in interfaces.items():
            kept.setdefault(name, {}).update({k: v.value for k, v in values.items()})

    def _added(self, path, interfaces):
        self._store(path, interfaces)
        if "org.bluez.Adapter1" in interfaces and not self.adapter:
            background(self._adapter_came())
        self.on_change()

    def _removed(self, path, interfaces):
        kept = self.objects.get(path, {})
        for name in interfaces:
            kept.pop(name, None)
        if not kept:
            self.objects.pop(path, None)
        if self.adapter and path == self.adapter_path and "org.bluez.Adapter1" in interfaces:
            self.adapter = None
        self.on_change()

    def _signal(self, message):
        if message.member == "NameOwnerChanged" and message.body[0] == BLUEZ:
            self._daemon_changed(message.body[2])
            return
        if message.member != "PropertiesChanged" or message.path not in self.objects:
            return
        name, changed, _ = message.body
        self._store(message.path, {name: changed})
        if set(changed) - {"RSSI", "TxPower", "ManufacturerData", "ServiceData"}:
            self.on_change()

    def _of_adapter(self, key, default=None):
        return self.objects.get(self.adapter_path, {}).get("org.bluez.Adapter1", {}).get(
            key, default) if self.adapter else default

    @property
    def on(self):
        return bool(self._of_adapter("Powered", False))

    @property
    def scanning(self):
        return self.scan_task is not None and not self.scan_task.done()

    def devices(self):
        """Known devices first, then what the scan found by signal. A device
        that gives only its address is left out until it has a name."""
        found = []
        for interfaces in self.objects.values():
            d = interfaces.get("org.bluez.Device1")
            if not d or d.get("Adapter") != getattr(self, "adapter_path", None):
                continue
            name = d.get("Name") or ""
            if not name and not d.get("Paired"):
                continue
            battery = interfaces.get("org.bluez.Battery1", {}).get("Percentage", 255)
            found.append(Device(d["Address"], name or d["Address"],
                                CLASSES.get(d.get("Icon"), BtClass.OTHER), d.get("Paired", False),
                                d.get("Connected", False), battery, d.get("RSSI", -200)))
        return sorted(found, key=lambda d: (not d.connected, not d.paired, -d.signal, d.name))

    # Actions

    def _need(self):
        if not self.adapter:
            raise Problem(Result.UNAVAILABLE, "This Raspberry Pi has no Bluetooth.")
        if not self.on:
            raise Problem(Result.UNAVAILABLE, "Bluetooth is off.")

    async def power(self, on):
        if not self.adapter:
            raise Problem(Result.UNAVAILABLE, "This Raspberry Pi has no Bluetooth.")
        if on:
            await unblock("bluetooth")
        else:
            await self.scan(False)
        try:
            await self.adapter.set_powered(on)
        except Exception as error:
            raise Problem(Result.FAILED, "The Bluetooth radio is blocked.") from error

    async def scan(self, on):
        async with self.scan_lock:  # BlueZ takes one start and one stop at a time
            if on and self.scanning:
                return
            if self.scan_task:
                self.scan_task.cancel()
                await asyncio.gather(self.scan_task, return_exceptions=True)
                self.scan_task = None
            if on:
                self._need()
                self.scan_task = asyncio.create_task(self._scan())
        self.on_change()

    async def _scan(self):
        """Scanning costs the most power of all Bluetooth does: it ends."""
        try:
            await self.adapter.call_start_discovery()
            await asyncio.sleep(SCAN_S)
        except Exception as error:
            log.warning("scan: %s", error)
        finally:
            try:
                await self.adapter.call_stop_discovery()
            except Exception:
                pass
            asyncio.get_running_loop().call_soon(self.on_change)

    def _path(self, address):
        for path, interfaces in self.objects.items():
            if interfaces.get("org.bluez.Device1", {}).get("Address") == address:
                return path
        raise Problem(Result.NOT_FOUND, "The device is out of reach.")

    async def connect(self, address):
        self._need()
        path = self._path(address)
        device = await self._get(path, "org.bluez.Device1")
        state = self.objects[path]["org.bluez.Device1"]
        await self.scan(False)  # radios that scan pair badly
        self.pairing = path
        try:
            if not state.get("Paired"):
                await asyncio.wait_for(device.call_pair(), 40)
            await device.set_trusted(True)
            # A phone would play its music here, and nothing takes that.
            await asyncio.wait_for(device.call_connect_profile(GATEWAY) if self.is_phone(address)
                                   else device.call_connect(), 30)
        except asyncio.TimeoutError:
            raise Problem(Result.TIMEOUT, "The device did not answer.") from None
        except Exception as error:
            raise self._reason(error) from error
        finally:
            self.pairing = None
            if not self.objects.get(path, {}).get("org.bluez.Device1", {}).get("Paired"):
                try:  # the radio link outlives a refused pairing
                    await device.call_disconnect()
                except Exception:
                    pass

    @staticmethod
    def _reason(error):
        kind = getattr(error, "type", "") or ""
        if "Authentication" in kind or "Rejected" in kind:
            return Problem(Result.FAILED, "Pairing was refused.")
        if "ConnectionAttemptFailed" in kind or "Timeout" in kind or "UnknownObject" in kind or any(
                sign in str(error) for sign in ("page-timeout", "host-down", "le-connection-abort")):
            return Problem(Result.TIMEOUT, "The device did not answer. Is it on?")
        if "NotAvailable" in kind or "profile" in str(error):
            return Problem(Result.UNSUPPORTED, "The device offers nothing the iPod can use.")
        return Problem(Result.FAILED, "The device did not connect.")

    async def connect_sound(self, address):
        try:
            device = await self._get(self._path(address), "org.bluez.Device1")
            await asyncio.wait_for(device.call_connect_profile(AUDIO_SINK), 20)
        except Exception as error:  # it is, or PipeWire is not ready for it
            log.debug("sound: %s", error)

    async def disconnect(self, address):
        self._need()
        await (await self._get(self._path(address), "org.bluez.Device1")).call_disconnect()

    async def forget(self, address):
        self._need()
        await self.adapter.call_remove_device(self._path(address))

    def offers(self, address, service):
        for interfaces in self.objects.values():
            d = interfaces.get("org.bluez.Device1", {})
            if d.get("Address") == address:
                return service in [u.lower() for u in d.get("UUIDs", [])]
        return False

    def is_audio(self, address):
        return self.offers(address, AUDIO_SINK)

    def is_phone(self, address):
        return self.offers(address, GATEWAY) and not self.is_audio(address)

    def tell_song(self, playing, title="", artist="", album="", length_ms=0):
        """For the headphones: one button of theirs plays or pauses by what
        they think it does. A car shows the song."""
        from dbus_fast import Variant

        if not self.player:
            return
        status = "Playing" if playing else "Paused"
        song = {"mpris:trackid": Variant("o", "/org/ipodlink/song"), "xesam:title": Variant("s", title),
                "xesam:artist": Variant("as", [artist] if artist else []), "xesam:album": Variant("s", album),
                "mpris:length": Variant("x", length_ms * 1000)}
        changed = {}
        if status != self.player.status:
            changed["PlaybackStatus"] = self.player.status = status
        if song != self.player.song:
            changed["Metadata"] = self.player.song = song
        if changed:
            self.player.emit_properties_changed(changed)

    def volume_of(self, address):
        """In percent, as a dial on the headphones has it, or None."""
        for interfaces in self.objects.values():
            transport = interfaces.get("org.bluez.MediaTransport1")
            if transport and "Volume" in transport and str(transport.get("Device", "")).endswith(
                    address.replace(":", "_")):
                return round(transport["Volume"] / 1.27)
        return None

    # Comparing the code

    async def confirm(self, path, code):
        if path != self.pairing:
            return False  # nobody here asked for this device
        name = self.objects.get(path, {}).get("org.bluez.Device1", {}).get("Name", "")
        self.pending = asyncio.get_running_loop().create_future()
        self.on_prompt(code, name)
        try:
            return await asyncio.wait_for(self.pending, 30)
        except asyncio.TimeoutError:
            return False
        finally:
            self.pending = None

    def answer(self, yes):
        if self.pending and not self.pending.done():
            self.pending.set_result(yes)

    def only_asked(self, path):
        from dbus_fast import DBusError

        if path != self.pairing:
            raise DBusError("org.bluez.Error.Rejected", "not asked for")
