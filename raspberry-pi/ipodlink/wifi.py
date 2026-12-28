# SPDX-License-Identifier: GPL-3.0-only
"""Wi-Fi through NetworkManager, which Raspberry Pi OS runs since Bookworm.

NetworkManager would write a password in clear text to its own files. The
connections made here live in its memory only: the vault keeps the encrypted
secret and hands it over again after a restart. For WPA2 even that is the
derived key and not what the listener typed."""

import asyncio
import hashlib
import logging
import time
from dataclasses import dataclass

from .background import background, unblock
from .model import Problem
from .protocol_ids import Result, Security, WifiStatus

log = logging.getLogger("ipodlink.wifi")
NM = "org.freedesktop.NetworkManager"
PATH = "/org/freedesktop/NetworkManager"
LISTEN_S = 45


@dataclass
class Network:
    name: str
    signal: int
    security: int
    saved: bool = False
    connected: bool = False


def derive_key(name, secret):
    """The WPA2 pairwise master key NetworkManager takes in place of a
    passphrase; 64 hex digits are one already."""
    if len(secret) == 64 and all(c in "0123456789abcdefABCDEF" for c in secret):
        return secret.lower()
    return hashlib.pbkdf2_hmac("sha1", secret.encode(), name.encode(), 4096, 32).hex()


def security_of(flags, wpa, rsn):
    """From an access point's NM80211 flags."""
    keys = wpa | rsn
    if keys & 0x200:
        return Security.ENTERPRISE
    if keys & 0x100:
        return Security.WPA
    if keys & 0x400:
        return Security.WPA3
    return Security.WEP if flags & 1 else Security.OPEN


class Wifi:
    def __init__(self, vault):
        self.vault = vault
        self.on_change = self.on_networks = lambda: None
        self.listen_until = 0
        self.device = self.bus = self.manager = None
        self.failed = False
        self.cables = {}  # Ethernet, which the iPod shows and does not set
        self.adopting = asyncio.Lock()

    @property
    def available(self):
        return self.device is not None

    async def start(self):
        from dbus_fast import BusType
        from dbus_fast.aio import MessageBus

        try:
            self.bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
            names = self.bus.get_proxy_object(
                "org.freedesktop.DBus", "/org/freedesktop/DBus",
                await self.bus.introspect("org.freedesktop.DBus", "/org/freedesktop/DBus"),
            ).get_interface("org.freedesktop.DBus")
            names.on_name_owner_changed(self._owner_changed)
            running = await names.call_name_has_owner(NM)
        except Exception as error:
            log.warning("no system bus for the network: %s", error)
            return
        if running:
            await self._manager_came()
        else:  # this service starts sooner than NetworkManager
            log.info("waiting for NetworkManager")

    def _owner_changed(self, name, before, after):
        if name != NM:
            return
        self._manager_gone()
        if after:
            background(self._manager_came())

    def _manager_gone(self):
        """It stopped, and with it every device it knew."""
        self.device = None
        self.cables.clear()
        self.on_change()

    async def _manager_came(self):
        async with self.adopting:
            if not self.manager:  # these outlive a restart of NetworkManager
                self.settings = await self._get(PATH + "/Settings", NM + ".Settings")
                properties = await self._get(PATH, "org.freedesktop.DBus.Properties")
                manager = await self._get(PATH, NM)
                manager.on_device_added(self._device_came)
                manager.on_device_removed(self._device_gone)
                properties.on_properties_changed(
                    lambda _, changed, __: "WirelessEnabled" in changed and self.on_change()
                )
                self.manager = manager
        await self._adopt()
        await self._look_at_cables()
        if not self.device:
            log.info("no Wi-Fi adapter")

    async def _devices(self):
        try:
            return await self.manager.call_get_devices()
        except Exception as error:  # NetworkManager stops; its return is heard
            log.debug("no answer from NetworkManager: %s", error)
            return []

    def _device_came(self, path):
        background(self._adopt())
        background(self._look_at_cables())

    async def _look_at_cables(self):
        for path in await self._devices():
            try:
                device = await self._get(path, NM + ".Device")
                if path in self.cables or await device.get_device_type() != 1:
                    continue
            except Exception:
                continue
            self.cables[path] = device
            device.on_state_changed(lambda new, old, reason: self.on_change())
            self.on_change()

    async def wired(self):
        """Whether the network comes by cable. NetworkManager then prefers it."""
        for device in list(self.cables.values()):
            try:
                if await device.get_state() == 100:
                    return True
            except Exception:  # an adapter on USB that has just gone
                continue
        return False

    async def _adopt(self):
        """Takes the first Wi-Fi adapter NetworkManager looks after; one on
        USB may come at any time."""
        async with self.adopting:
            if not self.device:
                await self._adopt_one()

    async def _adopt_one(self):
        for path in await self._devices():
            try:
                device = await self._get(path, NM + ".Device")
                if await device.get_device_type() != 2 or not await device.get_managed():
                    continue
                radio = await self._get(path, NM + ".Device.Wireless")
            except Exception:  # it went as fast as it came
                continue
            self.device, self.device_path, self.radio = device, path, radio
            break
        else:
            return
        self.device.on_state_changed(lambda new, old, reason: self.on_change())
        self.radio.on_access_point_added(self._heard)
        known = await self._saved_paths()
        for name, saved in self.vault.get("wifi", {}).items():
            if name not in known:
                await self._restore(name, saved)
        log.info("Wi-Fi adapter ready")
        self.on_change()

    def _heard(self, path):
        """A network the radio hears just after a scan still joins the list."""
        if time.monotonic() < self.listen_until:
            self.on_networks()

    def _device_gone(self, path):
        if self.cables.pop(path, None):
            self.on_change()
        if self.device and path == self.device_path:
            self.device = None
            self.on_change()
            background(self._adopt())

    async def _get(self, path, interface):
        node = await self.bus.introspect(NM, path)
        return self.bus.get_proxy_object(NM, path, node).get_interface(interface)

    async def _restore(self, name, saved):
        try:
            settings = self._profile(name, saved["security"], self.vault.unseal(saved["secret"]))
            await self.settings.call_add_connection_unsaved(settings)
        except Exception as error:
            log.warning("cannot restore a saved network: %s", error)

    # State

    async def status(self):
        """(on, WifiStatus, signal, name, address)"""
        from dbus_fast import DBusError

        try:
            return await self._status()
        except DBusError as error:
            if not error.type.endswith((".NoReply", ".ServiceUnknown", ".NameHasNoOwner")):
                raise
            return False, WifiStatus.MISSING, 0, "", ""  # NetworkManager stopped just now

    async def _status(self):
        device = self.device  # it may be pulled out while this waits
        if not device:
            return False, WifiStatus.MISSING, 0, "", ""
        if not await self.manager.get_wireless_enabled():
            return False, WifiStatus.OFF, 0, "", ""
        state = await device.get_state()
        if state == 100:
            point = await self._active_point()
            if not point:  # out of reach; NetworkManager looks for it a while
                return True, WifiStatus.CONNECTING, 0, "", ""
            address = await self._address()
            name, signal = point
            return True, WifiStatus.CONNECTED, signal, name, address
        if 40 <= state < 100:
            return True, WifiStatus.CONNECTING, 0, "", ""
        return True, WifiStatus.FAILED if self.failed else WifiStatus.IDLE, 0, "", ""

    async def _active_point(self):
        path = await self.radio.get_active_access_point()
        if path == "/":
            return None
        point = await self._get(path, NM + ".AccessPoint")
        return (await point.get_ssid()).decode("utf-8", "replace"), await point.get_strength()

    async def _address(self):
        path = await self.device.get_ip4_config()
        if path == "/":
            return ""
        config = await self._get(path, NM + ".IP4Config")
        data = await config.get_address_data()
        return data[0]["address"].value if data else ""

    async def power(self, on):
        self._need()
        if on:
            await unblock("wifi")
        await self.manager.set_wireless_enabled(on)

    def _need(self):
        if not self.device:
            raise Problem(Result.UNAVAILABLE, "This Raspberry Pi has no Wi-Fi.")

    async def _saved_paths(self):
        """{name: [(path, connection)]}; a network may have several profiles."""
        found = {}
        for path in await self.settings.call_list_connections():
            try:
                connection = await self._get(path, NM + ".Settings.Connection")
                settings = await connection.call_get_settings()
            except Exception:
                continue
            wireless = settings.get("802-11-wireless")
            if wireless and settings["connection"].get("type"):
                name = wireless["ssid"].value.decode("utf-8", "replace")
                found.setdefault(name, []).append((path, connection))
        return found

    async def scan(self):
        """Asks the radio for a fresh scan and returns the networks, the
        strongest first and one row for each name."""
        self._need()
        if not await self.manager.get_wireless_enabled():
            raise Problem(Result.UNAVAILABLE, "Wi-Fi is off.")
        before = await self.radio.get_last_scan()
        try:
            await self.radio.call_request_scan({})
            for _ in range(60):
                await asyncio.sleep(0.2)
                if await self.radio.get_last_scan() != before:
                    break
        except Exception as error:  # one just ran; its results are fresh
            log.debug("scan: %s", error)
        # The networks come in one by one, and to a radio that just came up
        # slowly: the list is ready when it stops growing.
        networks, quiet = await self.networks(), 0
        for _ in range(12):
            await asyncio.sleep(0.6)
            again = await self.networks()
            quiet = quiet + 1 if len(again) == len(networks) else 0
            networks = again
            if quiet >= (2 if len(networks) > 1 else 5):
                break
        self.listen_until = time.monotonic() + LISTEN_S
        return networks

    async def networks(self):
        """What the radio heard last, without asking it again."""
        saved = await self._saved_paths()
        active = await self._active_point()
        networks = {}
        for path in await self.radio.call_get_all_access_points():
            try:
                point = await self._get(path, NM + ".AccessPoint")
                name = (await point.get_ssid()).decode("utf-8", "replace")
                signal = await point.get_strength()
                security = security_of(await point.get_flags(), await point.get_wpa_flags(),
                                       await point.get_rsn_flags())
            except Exception:
                continue  # it went out of reach
            if not name or name in networks and networks[name].signal >= signal:
                continue
            networks[name] = Network(name, signal, security, name in saved,
                                     bool(active and active[0] == name))
        return sorted(networks.values(), key=lambda n: (not n.connected, -n.signal))

    # Connecting

    def _profile(self, name, security, secret, hidden=False):
        from dbus_fast import Variant

        profile = {
            "connection": {
                "id": Variant("s", name),
                "type": Variant("s", "802-11-wireless"),
                "autoconnect": Variant("b", True),
            },
            "802-11-wireless": {
                "ssid": Variant("ay", name.encode()),
                "hidden": Variant("b", hidden),
                "powersave": Variant("u", 3),
            },
            "ipv4": {"method": Variant("s", "auto")},
            "ipv6": {"method": Variant("s", "auto")},
        }
        if security == Security.WPA3:
            profile["802-11-wireless-security"] = {
                "key-mgmt": Variant("s", "sae"), "psk": Variant("s", secret)}
        elif security == Security.WPA:
            profile["802-11-wireless-security"] = {
                "key-mgmt": Variant("s", "wpa-psk"), "psk": Variant("s", secret)}
        elif security == Security.WEP:
            profile["802-11-wireless-security"] = {
                "key-mgmt": Variant("s", "none"), "wep-key0": Variant("s", secret)}
        return profile

    async def connect(self, name, security, secret, hidden=False):
        """Joins a network. Without a secret it joins a saved or open one."""
        self._need()
        saved = (await self._saved_paths()).get(name)
        if saved and not secret:
            active = await self.manager.call_activate_connection(saved[0][0], self.device_path, "/")
            await self._follow(active)
            return
        if security in (Security.WPA, Security.WPA3) and not 8 <= len(secret) <= 64:
            raise Problem(Result.BAD_SECRET, "A Wi-Fi password has 8 to 63 characters.")
        if security == Security.WPA:
            secret = derive_key(name, secret)
        for _, connection in saved or []:
            await connection.call_delete()
        from dbus_fast import Variant

        path, active, _ = await self.manager.call_add_and_activate_connection2(
            self._profile(name, security, secret, hidden), self.device_path, "/",
            {"persist": Variant("s", "memory")})
        try:
            await self._follow(active)
        except Problem:
            try:
                await (await self._get(path, NM + ".Settings.Connection")).call_delete()
            except Exception:
                pass
            raise
        networks = dict(self.vault.get("wifi", {}))
        networks[name] = {"security": int(security), "secret": self.vault.seal(secret)}
        self.vault.set("wifi", networks)

    async def _follow(self, active):
        """Waits until the connection is up, or says why it is not."""
        ended = asyncio.get_running_loop().create_future()
        self.failed = False
        seen = {"begun": False, "secrets": False}

        def changed(new, old, reason):
            # The network before this one says goodbye first: 100, 110, 30.
            # Only what follows 40, "preparing", is about the new one.
            if 40 <= new < 100:
                seen["begun"] = True
            # 7: no secrets, 8 to 10: the supplicant gave up on the password.
            if new == 60 and old >= 50 or seen["begun"] and reason in (7, 8, 9, 10):
                seen["secrets"] = True
            if ended.done() or not seen["begun"]:
                return
            if new == 100:
                ended.set_result(None)
            elif new in (30, 120):
                ended.set_exception(self._reason(reason, seen["secrets"]))

        self.device.on_state_changed(changed)
        try:
            if await self.device.get_state() == 100:
                current = await self.device.get_active_connection()
                if current == active:
                    return
            await asyncio.wait_for(ended, 40)
        except asyncio.TimeoutError:
            self.failed = True
            raise Problem(Result.TIMEOUT, "The network did not answer.") from None
        except Problem:
            self.failed = True
            raise
        finally:
            self.device.off_state_changed(changed)
            self.on_change()

    @staticmethod
    def _reason(reason, secrets):
        if reason in (5, 15, 16, 17):
            return Problem(Result.FAILED, "The network gave no address.")
        if reason == 53:
            return Problem(Result.NOT_FOUND, "The network is out of reach.")
        if secrets or reason in (7, 8, 9, 10):
            return Problem(Result.BAD_SECRET, "Check the password and try again.")
        return Problem(Result.FAILED, "The connection was refused.")

    async def disconnect(self):
        self._need()
        await self.device.call_disconnect()

    async def forget(self, name):
        self._need()
        for _, connection in (await self._saved_paths()).get(name, []):
            await connection.call_delete()
        networks = dict(self.vault.get("wifi", {}))
        if networks.pop(name, None):
            self.vault.set("wifi", networks)
