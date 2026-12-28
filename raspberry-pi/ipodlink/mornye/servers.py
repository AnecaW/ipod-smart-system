# SPDX-License-Identifier: GPL-3.0-only
"""The list of servers: the saved ones and what the network announces."""

import asyncio
import contextlib
import ipaddress
import logging
import re
import uuid

from yarl import URL

from ..artwork import server_card
from ..background import background
from ..language import Text as T
from ..model import Art, Node, Problem, Row
from ..options import Options
from ..protocol_ids import Node as NodeId
from ..protocol_ids import Look, Result, RowFlag, RowKind, ServerKind
from . import link
from .files import FileLibrary, Smb, WebDav
from .subsonic import Library, SongSource, Subsonic, explain

log = logging.getLogger("ipodlink.mornye")
KIND_NAMES = {ServerKind.SUBSONIC: "Subsonic", ServerKind.WEBDAV: "WebDAV",
              ServerKind.SMB: "SMB", ServerKind.LINK: "Mornye"}  # the same in any language
SERVICES = {"_mornye._tcp.local.": ServerKind.LINK, "_subsonic._tcp.local.": ServerKind.SUBSONIC,
            "_smb._tcp.local.": ServerKind.SMB, "_webdav._tcp.local.": ServerKind.WEBDAV}


def _networks():
    """The networks this Raspberry Pi is on."""
    import ifaddr

    return [ipaddress.ip_network(f"{ip.ip}/{ip.network_prefix}", strict=False)
            for adapter in ifaddr.get_adapters() for ip in adapter.ips if ip.is_IPv4]


def readable(name):
    """Mornye calls itself after its computer. In a container that is twelve
    digits that say nothing."""
    return "Mornye" if re.fullmatch(r"[0-9a-f]{12}", name) else name


def nearest(addresses, networks):
    """A computer with virtual machines or a VPN has addresses that nobody else
    can reach: one on a network of ours goes first."""
    return next((a for a in addresses if any(ipaddress.ip_address(a) in n for n in networks)), addresses[0])


class Servers:
    def __init__(self, vault, options=None):
        self.options = options or Options(vault)
        self.vault = vault
        self.libraries, self.found, self.state = {}, {}, {}
        self.typed = {}  # computers of which the listener wrote the address
        self.on_change = lambda: None
        self.current = None
        self.zeroconf = self.browser = None

    # Finding

    async def start(self):
        try:
            from zeroconf import IPVersion
            from zeroconf.asyncio import AsyncServiceBrowser, AsyncZeroconf

            self.zeroconf = AsyncZeroconf(ip_version=IPVersion.V4Only)
            self.browser = AsyncServiceBrowser(self.zeroconf.zeroconf, list(SERVICES),
                                               handlers=[self._announced])
        except OSError as error:
            log.warning("no discovery: %s", error)

    async def stop(self):
        if self.browser:
            await self.browser.async_cancel()
            await self.zeroconf.async_close()
        for library in self.libraries.values():
            await library.client.close()

    def _announced(self, zeroconf, service_type, name, state_change):
        background(self._resolve(service_type, name, state_change.name == "Removed"))

    async def _resolve(self, service_type, name, removed):
        from zeroconf.asyncio import AsyncServiceInfo

        if removed:
            if self.found.pop(name, None):
                self.on_change()
            return
        info = AsyncServiceInfo(service_type, name)
        if not await info.async_request(self.zeroconf.zeroconf, 3000):
            return
        addresses = [a for a in info.parsed_addresses() if ":" not in a]
        if not addresses:
            return
        text = {k.decode(): (v or b"").decode("utf-8", "replace")
                for k, v in info.properties.items()}
        self.announce(name, SERVICES[service_type], name.removesuffix("." + service_type),
                      nearest(addresses, _networks()), info.port, text)

    def announce(self, key, kind, title, host, port, text=None):
        text = text or {}
        if kind == ServerKind.LINK:
            address = f"https://{host}:{port}"
        elif kind == ServerKind.SMB:
            address = f"smb://{host}/"
        else:
            address = f"http://{host}:{port}{text.get('path', '')}"
        self.found[key] = {"kind": int(kind), "name": title, "address": address,
                           "link_id": text.get("id"), "fingerprint": text.get("fp")}
        # A computer that moved to another address is still the same one.
        for server in self.saved.values():
            if server.get("link_id") and server["link_id"] == text.get("id") \
                    and server["address"] != address:
                server["address"] = address
                self.vault.save()
                self.libraries.pop(server["id"], None)
        self.on_change()

    # The list

    @property
    def saved(self):
        return self.vault.data.setdefault("servers", {})

    def _unsaved(self):
        known = {s.get("link_id") for s in self.saved.values()} - {None}
        addresses = {s["address"].rstrip("/") for s in self.saved.values()}
        return {k: f for k, f in self.found.items()
                if f["link_id"] not in known and f["address"].rstrip("/") not in addresses}

    def node(self):
        return ServersNode(self)

    def removing(self):
        return RemoveNode(self)

    def _card(self, name, kind):
        said = KIND_NAMES[ServerKind(kind)] if len(name) > 1 or name.isalnum() else ""

        async def load():
            return await asyncio.to_thread(server_card, name, said)

        return Art(f"card/{said}/{name}", load)

    def rows(self):
        rows = []
        for server in sorted(self.saved.values(), key=lambda s: s["name"].lower()):
            standing, count = self.state.get(server["id"], ("", None))
            detail = [standing, T("%s Songs", count) if count else "",
                      server["address"].split("://", 1)[-1].rstrip("/")]
            flags = RowFlag.REMOVABLE | (RowFlag.OFFLINE if standing == "Offline" else 0)
            if server["id"] == self.vault.get("last_server"):
                flags |= RowFlag.LAST_USED
            name = readable(server["name"])
            rows.append(Row(RowKind.SERVER, name, T.joined(*detail),
                            ("server", server["id"]), self._card(name, server["kind"]),
                            flags))
        for key, found in sorted(self._unsaved().items(), key=lambda f: f[1]["name"].lower()):
            if found["kind"] == ServerKind.LINK:
                name = readable(found["name"])
                rows.append(Row(RowKind.SERVER, name, T("Found nearby, select to pair"),
                                ("found", key), self._card(name, found["kind"])))
        for row in self.options.downloads_row():
            row.art = self._card("\u2193", None)
            rows.append(row)
        rows.append(Row(RowKind.ADD_SERVER, T("Add Server"), T("Enter an address"), None,
                        self._card("+", ServerKind.SUBSONIC)))
        if self.saved:
            rows.append(Row(RowKind.NODE, T("Remove Server"), "", self.removing(), self._card("\u2212", None)))
        return rows

    def removable(self):
        return [Row(RowKind.FORGET, readable(server["name"]), server["address"].split("://", 1)[-1].rstrip("/"),
                    ("server", server["id"]), self._card(readable(server["name"]), server["kind"]))
                for server in sorted(self.saved.values(), key=lambda s: s["name"].lower())]

    # Connecting

    def _build(self, server):
        secret = self.vault.unseal(server.get("secret", ""))
        kind = ServerKind(server["kind"])
        if kind in (ServerKind.SUBSONIC, ServerKind.LINK):
            client = Subsonic(server["address"], server.get("user", ""), secret,
                              server.get("auth", "token"), server.get("fingerprint"))
            return Library(server["id"], readable(server["name"]), client, self.options)
        make = WebDav if kind == ServerKind.WEBDAV else Smb
        return FileLibrary(server["id"], server["name"],
                           make(server["address"], server.get("user", ""), secret))

    async def _sign_in(self, library, server):
        try:
            if isinstance(library, Library):
                await library.client.connect()
                server["auth"] = library.client.auth
                return library.client.count
            await library.client.list("")
            return None
        except Exception as error:
            problem = explain(error)
            if problem is None:
                raise
            raise problem from error

    async def open(self, server_id):
        """The library of a saved server, signed in."""
        server = self.saved.get(server_id)
        if not server:
            raise Problem(Result.NOT_FOUND, "")
        library = self.libraries.get(server_id)
        if library is None:
            library = self._build(server)
        try:
            count = await self._sign_in(library, server)
        except Problem as problem:
            self.state[server_id] = (T("Offline") if problem.code in (Result.OFFLINE, Result.TIMEOUT)
                                     else T("Sign-in failed"), None)
            if server_id not in self.libraries:
                await library.client.close()
            self.on_change()
            raise
        self.libraries[server_id] = library
        self.state[server_id] = T("Connected"), count
        self.current = library
        self.vault.data["last_server"] = server_id
        self.vault.save()
        self.on_change()
        return library

    async def add(self, kind, address, user, secret, **extra):
        kind = ServerKind(kind)
        address = address.strip()
        if "://" not in address:
            address = ("smb://" if kind == ServerKind.SMB else "http://") + address
        server = {"id": uuid.uuid4().hex[:12], "kind": int(kind), "address": address,
                  "user": user, "secret": self.vault.seal(secret) if secret else "",
                  "name": extra.pop("name", "") or address.split("://", 1)[1].split("/")[0].split(":")[0],
                  **{k: v for k, v in extra.items() if v}}
        library = self._build(server)
        try:
            count = await self._sign_in(library, server)
        except Problem:
            await library.client.close()
            raise
        self.saved[server["id"]] = server
        self.libraries[server["id"]] = library
        self.state[server["id"]] = T("Connected"), count
        self.current = library
        self.vault.data["last_server"] = server["id"]
        self.vault.save()
        self.on_change()
        return library

    # Mornye on a computer

    async def write_down(self, text):
        """The key of the computer at an address the listener wrote: an IP
        address or a name, with a port or without."""
        try:
            url = URL("//" + text.strip().split("://", 1)[-1])
            host, port = url.host, url.explicit_port
        except ValueError:
            host = None
        if not host:
            raise Problem(Result.FAILED, "The address is not complete.")
        near = next((f for f in self.found.values()
                     if f["kind"] == ServerKind.LINK and URL(f["address"]).host == host), None)
        if near and not port:
            port = URL(near["address"]).port
        with _explained():
            address, info = await link.locate(host, port)
        key = f"written/{info['serverId']}"
        self.typed[key] = {"kind": int(ServerKind.LINK), "name": info.get("name") or host, "address": address,
                           "link_id": info["serverId"], "fingerprint": info["fingerprint"].lower()}
        return key

    def computer(self, key):
        found = self.found.get(key) or self.typed.get(key)
        if not found:
            raise Problem(Result.NOT_FOUND, "The computer is out of reach.")
        return found

    def _device_id(self):
        if not self.vault.get("device_id"):
            self.vault.set("device_id", uuid.uuid4().hex)
        return self.vault.get("device_id")

    async def meet(self, key, compare):
        """Has the computer ask its owner to allow this iPod: the library. None
        when it shows a PIN instead, which `pair` takes."""
        found = self.computer(key)
        with _explained():
            info = await link.probe(found["address"], found["fingerprint"])
            if info.get("pairing"):
                return None
            if link.COMPARE_FEATURE not in (info.get("features") or []):
                raise Problem(Result.UNAVAILABLE, "Open pairing in Mornye on the computer first.")
            api_key = await link.ask(found["address"], info, self._device_id(), compare)
        return await self._paired(found, info, api_key)

    async def pair(self, key, pin):
        found = self.computer(key)
        with _explained():
            info = await link.probe(found["address"], found["fingerprint"])
            api_key = await link.pair(found["address"], info, pin, self._device_id())
        return await self._paired(found, info, api_key)

    async def _paired(self, found, info, api_key):
        for known in [s for s in self.saved.values() if s.get("link_id") == info["serverId"]]:
            await self.remove(known["id"])  # its key counts no longer
        return await self.add(ServerKind.LINK, found["address"], "", api_key, auth="apikey",
                              name=info.get("name") or found["name"], link_id=info["serverId"],
                              fingerprint=info["fingerprint"].lower())

    def _library_of(self, key):
        """(library, kind, name) for the key of a track or a picture."""
        _, server_id, kind, name = key.split("/", 3)
        server = self.saved.get(server_id)
        if not server:
            raise Problem(Result.NOT_FOUND, "The server is out of reach.")
        library = self.libraries.get(server_id)
        if library is None:
            library = self.libraries[server_id] = self._build(server)
        return library, kind, name

    def source_of(self, key, size=None):
        """Where a song comes from, known by its key alone."""
        library, kind, name = self._library_of(key)
        return (SongSource(library.client, name, original=True) if kind == "song"
                else library.client.source(name, size))

    async def picture_of(self, art):
        library, _, name = self._library_of(art)
        return await (library.client.picture(name) if isinstance(library, Library) else library.client.read(name))

    async def remove(self, server_id):
        self.saved.pop(server_id, None)
        self.state.pop(server_id, None)
        library = self.libraries.pop(server_id, None)
        if library:
            if self.current is library:
                self.current = None
            await library.client.close()
        self.vault.save()
        self.on_change()


@contextlib.contextmanager
def _explained():
    """What went wrong on the network, in words for the listener."""
    try:
        yield
    except Exception as error:
        problem = explain(error)
        if problem is None:
            raise
        raise problem from error


class ServersNode(Node):
    fixed_id = NodeId.SERVERS

    def __init__(self, servers):
        super().__init__("servers", T("Servers"))
        self.servers = servers

    async def rows(self, offset, count):
        rows = self.servers.rows()
        return len(rows), rows[offset : offset + count]


class RemoveNode(Node):
    """The servers once more, to choose the one that goes."""

    fixed_id = NodeId.SERVERS_REMOVE

    def __init__(self, servers):
        super().__init__("servers/remove", T("Remove Server"), Look.COVERS)
        self.servers = servers

    async def rows(self, offset, count):
        rows = self.servers.removable()
        return len(rows), rows[offset : offset + count]
