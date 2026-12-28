# SPDX-License-Identifier: GPL-3.0-only
"""Headphones that are not there: BlueZ on the second virtual controller,
which bluetooth_up.sh makes, answers scans and pairing as a headset would.
Used by the tests and, as root, on its own: virtual_headphones.py [name]"""

import asyncio
import sys

from dbus_fast import BusType, DBusError, Variant
from dbus_fast.aio import MessageBus
from dbus_fast.service import ServiceInterface, method

ADAPTER = "/org/bluez/hci1"
AGENT = "/org/ipodlink/headphones"


class _Agent(ServiceInterface):
    def __init__(self, headphones):
        super().__init__("org.bluez.Agent1")
        self.headphones = headphones

    @method()
    def Release(self):
        pass

    @method()
    def Cancel(self):
        pass

    @method()
    def RequestConfirmation(self, device: "o", passkey: "u"):  # noqa: F821
        self.headphones.code = passkey
        if not self.headphones.agrees:
            raise DBusError("org.bluez.Error.Rejected", "refused")

    @method()
    def RequestAuthorization(self, device: "o"):  # noqa: F821
        pass

    @method()
    def AuthorizeService(self, device: "o", uuid: "s"):  # noqa: F821
        pass


class VirtualHeadphones:
    def __init__(self, name="Virtual Headphones"):
        self.name = name
        self.agrees = True  # whether they accept a pairing
        self.code = None  # the number of the last one

    async def _set(self, key, value):
        node = await self.bus.introspect("org.bluez", ADAPTER)
        properties = self.bus.get_proxy_object("org.bluez", ADAPTER, node).get_interface(
            "org.freedesktop.DBus.Properties")
        await properties.call_set("org.bluez.Adapter1", key, value)

    async def start(self):
        self.bus = await MessageBus(bus_type=BusType.SYSTEM).connect()
        self.bus.export(AGENT, _Agent(self))
        node = await self.bus.introspect("org.bluez", "/org/bluez")
        agents = self.bus.get_proxy_object("org.bluez", "/org/bluez", node).get_interface(
            "org.bluez.AgentManager1")
        await agents.call_register_agent(AGENT, "DisplayYesNo")
        await agents.call_request_default_agent(AGENT)
        await self._set("Alias", Variant("s", self.name))
        await self.power(True)

    async def power(self, on):
        await self._set("Powered", Variant("b", on))
        if on:
            await self._set("DiscoverableTimeout", Variant("u", 0))
            await self._set("Pairable", Variant("b", True))
            await self._set("Discoverable", Variant("b", True))

    async def stop(self):
        self.bus.disconnect()


async def _main():
    await VirtualHeadphones(*sys.argv[1:2]).start()
    print("in the air; Ctrl+C ends", flush=True)
    await asyncio.get_running_loop().create_future()


if __name__ == "__main__":
    asyncio.run(_main())
