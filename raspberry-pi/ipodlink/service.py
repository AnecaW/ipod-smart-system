# SPDX-License-Identifier: GPL-3.0-only
"""The hub: answers the iPod's requests and tells it what changed. The
modules behind it know nothing of the protocol, and the iPod nothing of them."""

import asyncio
import logging
import os
import secrets
import socket
import struct
import time
from pathlib import Path

from . import protocol_ids as ids
from .artwork import EDGE, Artwork
from .bluetooth import Bluetooth
from .buttons import Buttons
from .downloads import Downloads
from .language import Speaker
from .language import Text as T
from .model import LONGEST, Handles, Problem
from .mornye.servers import Servers, readable
from .mornye.subsonic import explain
from .options import Options, set_codecs
from .outputs import IPOD, Outputs
from .phone import Phone
from .player import Player
from .protocol import ProtocolError, Reader, Writer
from .protocol_ids import (ArtSize, CallState, Capability, Evt, ItemAction, ItemFlag, Liking, ListFlag, Look,
                           Msg, Output, PlayState, Repeat, Result, RowFlag, RowKind, Service, Shuffle,
                           TransportCommand)
from .signin import SignIn
from .sorting import SortNode
from .sound import Sound
from .spotify import AT_ONCE, Spotify
from .stream import Proxy
from .transport import UsbTransport, sound_cards
from .vault import Vault
from .wifi import Wifi

log = logging.getLogger("ipodlink")
TEXT = 63  # what a row of the iPod holds
ROOM = ids.MESSAGE_MAX - ids.HEADER_BYTES
PATIENCE_S = 0.3  # so long a picture holds up those asked for after it


def qr_matrix(text):
    import qrcode

    code = qrcode.QRCode(border=0, error_correction=qrcode.constants.ERROR_CORRECT_L)
    code.add_data(text)
    code.make(fit=True)
    return code.get_matrix()


class Hub:
    def __init__(self, state, runtime, cache, transport=None, wifi=None, bluetooth=None,
                 sound=None, player_options=(), spotify_options=None, signin_options=None):
        state, runtime, cache = Path(state), Path(runtime), Path(cache)
        runtime.mkdir(parents=True, exist_ok=True)
        self.vault = Vault(state)
        self.art = Artwork(cache / "art")
        self.handles = Handles()
        self.link = transport or UsbTransport()
        self.wifi = wifi or Wifi(self.vault)
        self.bluetooth = bluetooth or Bluetooth()
        self.sound = sound or Sound()
        self.proxy = Proxy()
        self.player = Player(self.proxy, runtime, player_options)
        self.options = Options(self.vault)
        self.servers = Servers(self.vault, self.options)
        self.downloads = self.options.downloads = Downloads(state / "downloads", self.servers)
        self.spotify = Spotify(self.vault, state, cache, options=self.options, **(spotify_options or {}))
        self.signin = SignIn(self.spotify, state, **(signin_options or {}))
        self.networks, self.active, self.told = {}, None, None
        self.session = 1 + secrets.randbelow(0xFFFFFFFF)  # the numbers count for this one alone
        self.speaker = Speaker()
        self.comparing = None  # the listener looks whether a computer shows the same digits
        self.outputs = Outputs(self.sound, self.bluetooth, self.link, self.vault)
        self.buttons = Buttons()
        self.phone = Phone(self.bluetooth, self.outputs.for_a_call)
        self.after_call = None  # what goes on once the call is over
        self.own_song = False  # the iPod plays one of its own
        self.tasks, self.changes, self.turn = set(), {}, asyncio.Lock()
        self.nodes = {}
        self.lines = None  # what the iPod shows under Spotify and Mornye
        self.sounding = None  # the look at whether the iPod hears a song
        # Next may come while the song that was chosen is still being found:
        # what the listener does with music happens in the order it was done.
        self.controls = asyncio.Lock()
        self._wire()

    def _wire(self):
        self.link.on_message = lambda m: self.spawn(self._answer(m))
        self.link.on_connect = self._connected
        self.link.on_disconnect = lambda: self.spawn(self._left())
        self.wifi.on_change = lambda: self.soon("wifi", self.send_wifi)
        self.wifi.on_networks = lambda: self.soon("networks", self.send_networks)
        self.bluetooth.on_change = lambda: self.soon("bt", self.send_bluetooth)
        self.bluetooth.on_prompt = lambda code, name: self.link.send(
            Evt.BT_PROMPT, Writer().u32(code).text(name).u8(ids.Prompt.BLUETOOTH))
        self.outputs.on_change = self._outputs_changed
        self.bluetooth.on_adapter = self.phone.begin
        self.phone.has_microphone, self.phone.let_go = self.outputs.has_microphone, self.outputs.call_over
        self.phone.on_change, self.phone.on_call = self._phone_changed, self._phone_busy
        self.outputs.hush = self._hush
        self.outputs.on_new = self._output_came
        self.options.on_change["bluetooth_quality"] = self._bluetooth_quality
        self.spotify.on_told = lambda: self._playback_told(self.spotify)
        self.outputs.spawn = self.spawn
        self.buttons.on_press = self.bluetooth.on_remote = self._pressed
        self.servers.on_change = self._servers_changed
        self.player.on_change = lambda track: self._playback(self.player, track)
        self.player.on_error = self.downloads.on_problem = self._alert
        self.player.source_of = self.downloads.source
        self.downloads.on_change = lambda: self.soon("downloads", self._downloads_changed, 0.5)
        self.player.on_started = lambda t: self._scrobble(t, False)
        self.player.on_finished = lambda t: self._scrobble(t, True)
        self.spotify.on_change = lambda track: self._playback(self.spotify, track)
        self.spotify.on_taken = lambda: self.spawn(self._take(self.spotify))
        self.spotify.on_menu = self._spotify_menu
        self.spotify.needed = lambda: self.link.connected
        self.signin.on_done = self._signed_in

    def spawn(self, work):
        task = asyncio.ensure_future(work)
        self.tasks.add(task)
        task.add_done_callback(self._ended)
        return task

    def _ended(self, task):
        self.tasks.discard(task)
        if not task.cancelled() and task.exception():
            log.error("a task failed", exc_info=task.exception())

    def _alert(self, text):
        self.link.send(Evt.ALERT, Writer().text(self.speaker.say(text)))

    def soon(self, name, work, delay=0.15):
        """Runs `work` once for a burst of changes."""
        if name in self.changes:
            return

        async def run():
            await asyncio.sleep(delay)
            self.changes.pop(name, None)
            if self.link.connected:
                await work()

        self.changes[name] = self.spawn(run())

    # Life

    async def start(self):
        await self.proxy.start()
        await asyncio.gather(self.wifi.start(), self.bluetooth.start(), self.servers.start())
        self.downloads.begin()
        self.spawn(self._watch_cards())

    async def _watch_cards(self):
        """Sound cards on USB, and the buttons on them. PipeWire takes a moment
        to see one."""
        self.buttons.look()
        await self.outputs.look_at_cards()
        async for _ in sound_cards():
            for wait in (0.7, 2):
                await asyncio.sleep(wait)
                self.buttons.look()
                await self.outputs.look_at_cards()

    async def run(self):
        await self.start()
        try:
            await self.link.run()
        finally:
            await self.stop()

    async def stop(self):
        tasks = [t for t in self.tasks if t is not asyncio.current_task()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.downloads.stop()
        self.link.listen(None)
        self.buttons.close()
        await self.phone.close()
        self.sound.close()
        await self.player.close()
        await self.spotify.close()
        await self.signin.close()
        await self.servers.stop()
        await self.proxy.stop()

    def _connected(self):
        log.info("iPod attached; waiting for its hello")

    async def _left(self):
        """Without the iPod nobody listens."""
        self.told = None
        await self._hush()
        if self.bluetooth.available and self.bluetooth.scanning:
            await self.bluetooth.scan(False)

    # Requests

    async def _answer(self, message):
        try:
            kind = Msg(message.type)
        except ValueError:
            self.result(message.id, Result.UNSUPPORTED)
            return
        log.debug("%s", kind.name)
        try:
            await getattr(self, f"do_{kind.name.lower()}")(Reader(message.payload), message.id)
        except Problem as problem:
            log.info("%s: %s %s", kind.name, problem.code.name, problem.text)
            self.result(message.id, problem.code, problem.text)
        except ProtocolError as error:
            log.warning("%s: %s", kind.name, error)
            self.result(message.id, Result.FAILED)
        except Exception as error:
            problem = explain(error)
            if problem is None:
                log.exception("%s failed", kind.name)
                problem = Problem(Result.FAILED, "")
            self.result(message.id, problem.code, problem.text)

    def result(self, message_id, code=Result.OK, text=""):
        text = self.speaker.say(text if isinstance(text, T) else T(text))
        self.link.send(Evt.RESULT, Writer().u8(code).text(text, 127), message_id)

    def _capabilities(self):
        return ((Capability.WIFI if self.wifi.available else 0)
                | (Capability.BLUETOOTH if self.bluetooth.available else 0)
                | Capability.AUDIO | Capability.SPOTIFY | Capability.MORNYE)

    def _welcome(self, message_id=0):
        self.told = self._capabilities()
        self.link.send(Evt.WELCOME, Writer().u8(self.told).text(socket.gethostname(), TEXT)
                       .u32(self.session), message_id)

    def _adapters_changed(self):
        """An adapter on USB may come and go; the iPod shows what is there."""
        if self.told is not None and self.told != self._capabilities():
            self._welcome()

    async def do_hello(self, r, message_id):
        r.u8()  # the minor version, which changes nothing yet
        self.speaker = Speaker(r.text())
        self._welcome(message_id)
        self.lines = None
        await self.do_get_status(r, 0)
        self.send_services()
        self.send_now(True)
        self.spawn(self.outputs.again())
        if self.spotify.soloist.has_key:
            self.spawn(self.spotify.wake())  # a phone then finds the iPod in its list

    async def do_ping(self, r, message_id):
        self.result(message_id)

    async def do_get_status(self, r, message_id):
        await self.send_wifi()
        await self.send_bluetooth()
        self.send_output()
        self.send_phone()

    def send_services(self):
        """Under the pictures of Spotify and Mornye: whose account it is, and
        which server."""
        web, servers = self.spotify.web, self.servers
        spotify = (web.vault.get("spotify_user") or T("Connected")) if web.signed_in else T("Not Signed In")
        saved = servers.saved.get(self.vault.get("last_server")) or next(iter(servers.saved.values()), None)
        count = servers.state.get(saved["id"], ("", None))[1] if saved else None
        lines = [spotify, readable(saved["name"]) if saved else T("Add a Server"),
                 T("%s Songs", count) if count else T("Connected")]
        lines = [self.speaker.say(line) for line in lines]
        if self.link.connected and lines != self.lines:
            self.lines = lines
            writer = Writer()
            for line in lines:
                writer.text(line, TEXT)
            self.link.send(Evt.SERVICES, writer)

    def send_output(self):
        self.link.send(Evt.OUTPUT_STATE, Writer().u8(self.sound.output).u8(self.sound.volume)
                       .text(self.sound.name, TEXT))
        places = self.outputs.places()[:8]
        writer = Writer().u8(len(places))
        for place in places:
            here = place.key == self.outputs.current.key
            writer.u32(self.handles.put(("output", place.key), place)).u8(place.kind).u8(
                ItemFlag.CONNECTED if here else 0).text(place.name, TEXT)
        self.link.send(Evt.OUTPUTS, writer)

    # Wi-Fi

    async def send_wifi(self):
        self._adapters_changed()
        on, status, signal, name, address = await self.wifi.status()
        self.link.send(Evt.WIFI_STATE, Writer().u8(on).u8(status).u8(signal).text(name, 33)
                       .text(address, 39).u8(await self.wifi.wired()))

    async def do_wifi_power(self, r, message_id):
        await self.wifi.power(bool(r.u8()))
        self.result(message_id)
        await self.send_wifi()

    async def do_wifi_scan(self, r, message_id):
        try:
            networks = await self.wifi.scan()
        except Exception:  # the adapter may have gone meanwhile
            self._send_parts(Evt.WIFI_LIST, [])
            raise
        self._send_networks(networks)
        self.result(message_id)

    async def send_networks(self):
        if self.wifi.available:
            self._send_networks(await self.wifi.networks())

    def _send_networks(self, networks):
        items = []
        for network in networks[:24]:
            handle = 1 + int.from_bytes(network.name.encode()[:33], "big") % 65521
            self.networks[handle] = network
            flags = (ItemFlag.SAVED if network.saved else 0) | (
                ItemFlag.CONNECTED if network.connected else 0)
            items.append(bytes(Writer().u16(handle).u8(network.signal).u8(network.security)
                               .u8(flags).text(network.name, 33)))
        self._send_parts(Evt.WIFI_LIST, items)

    def _send_parts(self, event, items):
        """A list in as many messages as it needs: first, final, count, items."""
        parts, room = [[]], ROOM - 3
        for item in items:
            if sum(map(len, parts[-1])) + len(item) > room:
                parts.append([])
            parts[-1].append(item)
        for n, part in enumerate(parts):
            self.link.send(event, Writer().u8(n == 0).u8(n == len(parts) - 1).u8(len(part))
                           .raw(b"".join(part)))

    async def do_wifi_connect(self, r, message_id):
        handle, security, name, secret = r.u16(), r.u8(), r.text(), r.text()
        known = self.networks.get(handle)
        if handle and not known:
            raise Problem(Result.NOT_FOUND, "Scan for networks again.")
        try:
            await self.wifi.connect(known.name if known else name,
                                    known.security if known else security, secret, hidden=not known)
        finally:  # what is saved and connected changed either way
            await self.send_wifi()
            self._send_networks(await self.wifi.networks())
        self.result(message_id)

    async def do_wifi_disconnect(self, r, message_id):
        await self.wifi.disconnect()
        self.result(message_id)
        self._send_networks(await self.wifi.networks())

    async def do_wifi_forget(self, r, message_id):
        network = self.networks.get(r.u16())
        if not network:
            raise Problem(Result.NOT_FOUND, "Scan for networks again.")
        await self.wifi.forget(network.name)
        self.result(message_id)
        self._send_networks(await self.wifi.networks())

    # Bluetooth

    async def send_bluetooth(self):
        self._adapters_changed()
        if not self.bluetooth.available:
            self.link.send(Evt.BT_STATE, Writer().u8(0).u8(0))
            return
        self.link.send(Evt.BT_STATE, Writer().u8(self.bluetooth.on).u8(self.bluetooth.scanning))
        items = []
        for device in self.bluetooth.devices()[:24]:
            flags = (ItemFlag.SAVED if device.paired else 0) | (
                ItemFlag.CONNECTED if device.connected else 0)
            items.append(bytes(Writer().u16(self._device_handle(device.address)).u8(device.kind)
                               .u8(flags).u8(device.battery).text(device.name, TEXT)))
        self._send_parts(Evt.BT_LIST, items)
        # The sound follows headphones that connect, asked for here or not.
        await self.outputs.look()
        if self.outputs.current.kind == Output.BLUETOOTH:
            self.outputs.headphones_turned(self.bluetooth.volume_of(self.outputs.current.where))

    def _device_handle(self, address):
        return self.handles.put(("bt", address), address) & 0xFFFF

    def _address(self, handle):
        for device in self.bluetooth.devices():
            if self._device_handle(device.address) == handle:
                return device
        raise Problem(Result.NOT_FOUND, "The device is out of reach.")

    # The phone

    def _outputs_changed(self):
        self.send_output()
        self._phone_changed()  # a microphone came or went

    def _phone_changed(self):
        self.send_phone()
        self.list_changed(ids.Node.PHONE)

    def send_phone(self):
        phone, call = self.phone, self.phone.call
        seconds = int(time.monotonic() - call.since) if call.since else 0
        self.link.send(Evt.PHONE_STATE, Writer().u8(phone.there).u8(call.state).u8(phone.has_microphone())
                       .u32(seconds).text(phone.name if phone.there else "", TEXT)
                       .text(call.name or call.number, TEXT).text(call.number if call.name else "", TEXT))

    def _phone_busy(self, busy):
        """As on a phone: a call or Siri pauses the music, and it goes on
        afterwards when it played before."""
        self.spawn(self._make_room() if busy else self._go_on())

    async def _make_room(self):
        async with self.controls:
            plays = self.active and self.active.state in (PlayState.PLAYING, PlayState.BUFFERING)
            self.after_call = self.active if plays else "iPod" if self.own_song else None
            if plays:
                await self.active.pause(True)
            elif self.own_song:
                self.link.send(Evt.REMOTE, Writer().u8(ids.Remote.PAUSE))

    async def _go_on(self):
        async with self.controls:
            waits, self.after_call = self.after_call, None
            if waits == "iPod":
                self.link.send(Evt.REMOTE, Writer().u8(ids.Remote.PLAY))
            elif waits and waits is self.active and waits.state == PlayState.PAUSED:
                await waits.pause(False)

    async def do_phone(self, r, message_id):
        command = ids.PhoneCommand(r.u8())
        if command == ids.PhoneCommand.ANSWER:
            await self.phone.answer()
        elif command == ids.PhoneCommand.HANG_UP:
            await self.phone.hang_up()
        else:
            await self.phone.ask_siri()
        self.result(message_id)

    async def _hush(self):
        """What plays pauses, and a song that is still starting too."""
        if self.active and self.active.state in (PlayState.PLAYING, PlayState.BUFFERING):
            await self.active.pause(True)

    async def do_bt_power(self, r, message_id):
        await self.bluetooth.power(bool(r.u8()))
        self.result(message_id)
        await self.send_bluetooth()

    async def do_bt_scan(self, r, message_id):
        await self.bluetooth.scan(bool(r.u8()))
        self.result(message_id)

    async def do_bt_connect(self, r, message_id):
        device = self._address(r.u16())
        await self.bluetooth.connect(device.address)
        self.result(message_id)
        await self.send_bluetooth()

    async def do_bt_disconnect(self, r, message_id):
        await self.bluetooth.disconnect(self._address(r.u16()).address)
        self.result(message_id)

    async def do_bt_forget(self, r, message_id):
        await self.bluetooth.forget(self._address(r.u16()).address)
        self.result(message_id)
        await self.send_bluetooth()

    async def do_bt_confirm(self, r, message_id):
        yes = bool(r.u8())
        if not self.comparing:
            self.bluetooth.answer(yes)
        elif not self.comparing.done():
            self.comparing.set_result(yes)
        self.result(message_id)

    # Lists

    def _node(self, number):
        if number == ids.Node.SPOTIFY:
            return self.spotify.root()
        if number == ids.Node.SERVERS:
            return self.servers.node()
        if number == ids.Node.PHONE:
            return self.phone.root()
        if number == ids.Node.SERVERS_REMOVE:
            return self.servers.removing()
        if number == ids.Node.MORNYE:
            if not self.servers.current:
                raise Problem(Result.NOT_FOUND, "Choose a server first.")
            return self.servers.current.root()
        if number == ids.Node.QUEUE:
            if not self.active:
                raise Problem(Result.NOT_FOUND, "Nothing is playing.")
            return self.active.queue_node()
        return self.handles.get(number)

    def _number(self, node):
        fixed = getattr(node, "fixed_id", None)
        return int(fixed) if fixed else self.handles.put(("node", node.key), node)

    def _look(self, node):
        """Covers in lists are the listener's choice."""
        plain = getattr(node, "plain", None)
        return getattr(node, "look", Look.LINES) if self.options.covers or plain is None else plain

    def _pack(self, node_key, row):
        item = row.item
        flags = (row.flags | (RowFlag.FAVOURITE if getattr(item, "like", None) and self._likes(item) else 0)
                 | (RowFlag.LIKABLE if getattr(item, "like", None) else 0))
        if hasattr(item, "rows"):
            number = self._number(item)
        elif hasattr(item, "duration_ms"):
            number = self.handles.put(("track", item.key), item)
        elif isinstance(item, int):
            number = item
        elif item is None:
            number = 0
        else:
            number = self.handles.put(("item", node_key, repr(item)), item)
        art = self.handles.put(("art", row.art.key), row.art) if row.art else 0
        return bytes(Writer().u32(number).u8(row.kind).u8(flags)
                     .u8(self._look(item) | self.downloads.mark(item)).u32(art)
                     .text(self.speaker.say(row.title), TEXT).text(self.speaker.say(row.detail), TEXT))

    async def do_browse(self, r, message_id):
        number, offset, count = r.u32(), r.u32(), min(r.u8(), 40)
        node = self._node(number)
        if number == ids.Node.SPOTIFY and self.spotify.soloist.has_key:
            self.spawn(self.spotify.wake())
        total, rows = await node.rows(offset, count)
        packed = [self._pack(node.key, row) for row in rows]
        title = bytes(Writer().text(self.speaker.say(node.title), TEXT))
        at = 0
        while True:
            part, used = [], 14 + len(title)
            while at + len(part) < len(packed) and used + len(packed[at + len(part)]) <= ROOM:
                used += len(packed[at + len(part)])
                part.append(packed[at + len(part)])
            self.link.send(Evt.LIST, Writer().u32(number).u32(total).u32(offset + at).u8(len(part))
                           .u8(node.flags | ListFlag.FINAL).raw(title).raw(b"".join(part)),
                           message_id)
            at += len(part)
            if at >= len(packed) or not part:
                break

    def _servers_changed(self):
        self.list_changed(ids.Node.SERVERS)
        self.list_changed(ids.Node.SERVERS_REMOVE)
        self.send_services()

    async def _downloads_changed(self):
        """The row that leads to them says how far they are, and the lists
        behind it grow."""
        nodes = ["downloads", "downloads/songs"]
        if self.servers.current:
            nodes += [f"mornye/{self.servers.current.id}", f"mornye/{self.servers.current.id}/settings"]
        numbers = [self.handles.by_key.get(("node", key)) for key in nodes]
        for number in [ids.Node.SERVERS, *filter(None, numbers)]:
            self.list_changed(number)

    def list_changed(self, number):
        self.link.send(Evt.LIST_CHANGED, Writer().u32(number))

    async def _list_changed(self, number):
        self.list_changed(number)

    def _open(self, message_id, node):
        self.link.send(Evt.NODE, Writer().u32(self._number(node)).text(self.speaker.say(node.title), TEXT)
                       .u8(self._look(node)), message_id)

    async def do_select(self, r, message_id):
        list_number, index, number = r.u32(), r.u32(), r.u32()
        node, shuffle, repeat = self._node(list_number), Shuffle(r.u8()), Repeat(r.u8())
        async with self.controls:
            if list_number == ids.Node.QUEUE:
                await self.active.jump(self.handles.get(number))
                self.result(message_id)
                return
            _, rows = await node.rows(index, 1)
            if not rows:
                raise Problem(Result.NOT_FOUND, "The list has changed.")
            row = rows[0]
            if row.kind == RowKind.TRACK:
                await self._play(node, index, row, shuffle, repeat)
                self.result(message_id)
                return
        if row.kind == RowKind.SERVER:
            place, key = row.item
            if place == "found":
                await self._meet(message_id, key)
            else:
                self._enter(message_id, await self.servers.open(key))
        elif row.kind == RowKind.LOGIN:
            await self._sign_in(message_id)
        elif row.kind == RowKind.SETTING:
            await row.item()
            self.result(message_id)
            self.list_changed(list_number)
            if isinstance(node, SortNode):
                changed = self._number(node.target)
                self.soon("sorted", lambda: self._list_changed(changed), 0.6)
        elif row.kind == RowKind.ACTION:
            self.result(message_id, Result.OK, await row.item() or "")
            self.list_changed(ids.Node.SPOTIFY)
            if list_number != ids.Node.SPOTIFY:
                self.list_changed(list_number)
        else:
            raise Problem(Result.UNSUPPORTED, "")

    def _warm(self):
        async def warm():
            try:
                await self.player.warm()
            except (OSError, RuntimeError) as error:
                log.warning("mpv does not start: %s", error)

        self.spawn(warm())

    def _spotify_menu(self):
        if self.spotify.soloist.logged_in:
            self._signed_in()  # the code goes away: the iPod was chosen
        else:
            self.list_changed(ids.Node.SPOTIFY)

    def _signed_in(self):
        self.link.send(Evt.LINK_CODE, Writer().u8(0).text("").text(""))
        self.list_changed(ids.Node.SPOTIFY)
        settings = self.handles.by_key.get(("node", "spotify/settings"))
        if settings:
            self.list_changed(settings)
        self.send_services()

    async def _sign_in(self, message_id):
        address = await self.signin.open()
        words = T("Scan this with your phone's camera, on the same Wi-Fi. Your phone "
                  "warns about the certificate: it is this iPod's own.")
        if self.spotify.web.signed_in and self.spotify.waits_for_choice:
            self.spawn(self.spotify.wake())
            words = T("Open Spotify on your phone, start a song and choose the device iPod. "
                      "No iPod there? Scan this and give the key again.")
        matrix = await asyncio.to_thread(qr_matrix, address)
        bits = "".join("1" if cell else "0" for row in matrix for cell in row)
        bits += "0" * (-len(bits) % 8)
        self.link.send(Evt.LINK_CODE, Writer().u8(len(matrix))
                       .raw(bytes(int(bits[i : i + 8], 2) for i in range(0, len(bits), 8)))
                       .text(address, 127)
                       .text(self.speaker.say(words), 159), message_id)

    async def do_search(self, r, message_id):
        service, query = r.u8(), r.text().strip()
        if service == Service.SPOTIFY:
            node = self.spotify.search_node(query)
        elif self.servers.current:
            node = self.servers.current.search_node(query)
        else:
            raise Problem(Result.NOT_FOUND, "Choose a server first.")
        total, _ = await node.rows(0, 1)
        if not total:
            raise Problem(Result.NOT_FOUND, T("Nothing found for %s.", query))
        self._open(message_id, node)

    async def do_action(self, r, message_id):
        action, number = r.u8(), r.u32()
        if action == ItemAction.SORT:
            sorter = self._node(number).sorter
            if not sorter:
                raise Problem(Result.UNSUPPORTED, "")
            self._open(message_id, SortNode(sorter))
            return
        item = self.handles.get(number)
        if action == ItemAction.FAVOURITE:
            await self._favour(item)
        elif action == ItemAction.PLAYLISTS:
            if not getattr(item, "playlists", None):
                raise Problem(Result.UNSUPPORTED, "")
            self._open(message_id, item.playlists())
            return
        elif action == ItemAction.REMOVE:
            if isinstance(item, tuple) and item[0] == "server":
                await self.servers.remove(item[1])
            elif item == ("downloads",):
                self.downloads.clear()
        elif action in (ItemAction.DOWNLOAD, ItemAction.REMOVE_DOWNLOAD):
            said = ""
            if action == ItemAction.DOWNLOAD:
                said = await self.downloads.add(item)
            else:
                self.downloads.remove(item.key)
            self.result(message_id, Result.OK, said)
            if self.active:
                self.send_now(True)  # its menu offers the other half
            return
        elif action in (ItemAction.VIEW_ALBUM, ItemAction.VIEW_ARTIST):
            make = getattr(item, "album_node" if action == ItemAction.VIEW_ALBUM else "artist_node", None)
            node = make and make()
            if asyncio.iscoroutine(node):
                node = await node
            if not node:
                raise Problem(Result.NOT_FOUND, "")
            self._open(message_id, node)
            return
        elif hasattr(item, "duration_ms"):
            await self._owner(item).add(item, action == ItemAction.PLAY_NEXT)
        self.result(message_id)

    def _likes(self, track):
        """None when nobody knows yet."""
        playing = self.active.track if self.active else None
        if track.key in self.spotify.liked:
            return self.spotify.liked[track.key]
        return playing.favourite if playing and playing.key == track.key else track.favourite

    async def _favour(self, track):
        """Likes a song, or no longer. The one that plays may be another object
        for the same song."""
        if not getattr(track, "like", None):
            raise Problem(Result.UNSUPPORTED, "")
        on = not self._likes(track)
        await track.like(on)
        track.favourite = on
        playing = self.active.track if self.active else None
        if playing and playing.key == track.key:
            playing.favourite = on
            self.send_now(True)

    def _output_came(self):
        """Headphones that were just connected are for this iPod's music."""
        if self.spotify.target:
            self.spotify.target = None
            self._spotify_menu()

    async def _bluetooth_quality(self):
        async def settle():
            place = self.outputs.current
            if not await set_codecs(self.options.bluetooth) or place.kind != Output.BLUETOOTH:
                return
            await asyncio.sleep(3)
            if place.key in self.outputs.known:
                await self.outputs.use(place)
            else:
                await self.bluetooth.connect(place.where)

        self.soon("codecs", settle, 2)

    def _enter(self, message_id, library):
        self._open(message_id, library.root())
        self._warm()

    async def do_server_add(self, r, message_id):
        kind, address, user, secret = r.u8(), r.text(), r.text(), r.text()
        if kind == ids.ServerKind.LINK:
            await self._meet(message_id, await self.servers.write_down(address))
        else:
            self._enter(message_id, await self.servers.add(kind, address, user, secret))

    async def _meet(self, message_id, key):
        """The computer asks its owner to allow this iPod, or shows a PIN."""
        name = self.servers.computer(key)["name"]
        library = await self.servers.meet(key, lambda code: self._compare(code, name))
        if library:
            self._enter(message_id, library)
            return
        item = self.handles.put(("computer", key), ("computer", key))
        self.link.send(Evt.SERVER_PIN, Writer().u32(item).text(name, TEXT), message_id)

    async def _compare(self, code, name):
        """Whether the listener sees the same digits at the computer."""
        self.comparing = asyncio.get_running_loop().create_future()
        self.link.send(Evt.BT_PROMPT, Writer().u32(code).text(name, TEXT).u8(ids.Prompt.COMPUTER))
        try:
            return await self.comparing
        finally:
            self.comparing = None

    async def do_server_pair(self, r, message_id):
        item, pin = self.handles.get(r.u32()), r.text()
        self._enter(message_id, await self.servers.pair(item[1], pin))

    # Pictures

    async def do_get_art(self, r, message_id):
        number, size = r.u32(), ArtSize(r.u8())
        picture = asyncio.ensure_future(self.art.get(self.handles.get(number), size))
        async with self.turn:  # in the order asked: the one in the middle came first
            await asyncio.wait({picture}, timeout=PATIENCE_S)
        pixels = await picture
        edge = EDGE[size]
        self.link.send(Evt.ART_BEGIN, Writer().u32(number).u8(size).u16(edge).u16(edge)
                       .u32(len(pixels) if pixels else 0), message_id, urgent=False)
        if not pixels:
            return
        step = ids.ART_CHUNK
        for at in range(0, len(pixels), step):
            head = struct.pack("<IBI", number, size, at)
            self.link.send(Evt.ART_DATA, head + pixels[at : at + step], 0, urgent=False)

    # Playback

    def _owner(self, track):
        return self.spotify if track.key.startswith("spotify:") else self.player

    async def _take(self, owner):
        """One service plays at a time; the other stops."""
        other = self.player if owner is self.spotify else self.spotify
        self.active = owner
        await other.stop()

    async def _play(self, node, index, row, shuffle, repeat):
        track = row.item
        owner = self._owner(track)
        await self._take(owner)
        if owner is self.spotify:
            songs = ()
            if not track.source or node.sorter and not node.sorter.is_own:
                songs, _ = await node.tracks_around(index, AT_ONCE)  # an order Spotify does not know
            await self.spotify.play(track, None if songs else track.source, songs)
        else:
            tracks, place = await node.tracks_around(index, node.at_hand)
            await self.player.play(tracks, place, shuffle, repeat)
            if node.at_hand < LONGEST and getattr(node, "total", None) != len(tracks):
                self.spawn(self._fill(node, index, tracks[place]))

    async def _fill(self, node, index, track):
        """The rest of a long list, once its song has begun."""
        tracks, place = await node.tracks_around(index, LONGEST)
        await self.player.fill(track, tracks, place)

    def _playback_told(self, owner):
        if owner is self.active:
            self.send_now(True)

    def _playback(self, owner, track_changed):
        if owner is not self.active:
            return
        self.send_now(track_changed)
        self.tell_headphones()
        if track_changed:
            self.list_changed(ids.Node.QUEUE)
        if owner is self.spotify and not track_changed:
            self.send_services()
        if owner.state == PlayState.PLAYING and (self.sounding is None or track_changed):
            if self.sounding:
                self.sounding.cancel()
            self.sounding = self.spawn(self._is_heard(owner))
        elif owner.state != PlayState.PLAYING:
            self.sounding = None

    async def _is_heard(self, owner):
        """Some seconds into a song: whether its sound reached the iPod. If not,
        the players are led to it once more and the journal says what each part
        did. Spotify may play on another device, and nothing is due here."""
        if getattr(owner, "elsewhere", ""):
            return
        begin = await self.link.sound_report()
        if begin is None:
            return
        await asyncio.sleep(4)
        end = await self.link.sound_report()
        if end is None or owner.state != PlayState.PLAYING or owner is not self.active:
            return
        came = {name: (end[name] - begin[name]) & 0xFFFFFFFF
                for name in ("packets", "frames", "dropped", "restarts", "blocks", "played")}
        log.info("the iPod in 4 s of a song: %s, level %d, stream %#x", came, end["level"], end["stream"])
        if not came["packets"]:
            log.warning("no sound reaches the iPod\n%s", await self.sound.explain())
            await self.sound.play_to_ipod()

    def _scrobble(self, track, finished):
        source = getattr(track, "source", None)
        if track and hasattr(source, "song"):
            self.spawn(source.server.scrobble(source.song, finished))

    def send_now(self, full):
        owner = self.active
        track = owner.track if owner else None
        state = owner.state if owner else PlayState.STOPPED
        if not track:
            self.link.send(Evt.NOW_PLAYING, Writer().u8(PlayState.STOPPED).u8(0).u8(0).u8(0).u32(0)
                           .u32(0).u32(0).u32(0).u16(0).u16(0).text("").text("").text("").text(""))
            return
        position = owner.position.now()
        if not full:
            self.link.send(Evt.PROGRESS, Writer().u8(state).u32(position).u32(owner.duration_ms))
            return
        place, count = 0, 0
        if owner is self.player:
            place, count = self.player.index + 1, len(self.player.queue)
        service = Service.SPOTIFY if owner is self.spotify else Service.MORNYE
        art = self.handles.put(("art", track.art.key), track.art) if track.art else 0
        self.link.send(Evt.NOW_PLAYING, Writer().u8(state).u8(service).u8(owner.shuffle)
                       .u8(owner.repeat).u32(self.handles.put(("track", track.key), track))
                       .u32(position).u32(owner.duration_ms).u32(art).u16(place).u16(count)
                       .text(track.title, 127).text(track.artist, TEXT).text(track.album, TEXT)
                       .text(track.quality, 39)
                       .u8(Liking.UNKNOWN if track.favourite is None or not track.like
                           else Liking.YES if track.favourite else Liking.NO)
                       .u8(self.downloads.mark(track)))

    async def do_get_now_playing(self, r, message_id):
        self.send_now(True)

    async def do_transport(self, r, message_id):
        command = TransportCommand(r.u8())
        async with self.controls:
            if not self.active:
                raise Problem(Result.NOT_FOUND, "Nothing is playing.")
            if command == TransportCommand.PLAY:
                await self.active.pause(False)
            elif command == TransportCommand.PAUSE:
                await self.active.pause(True)
            else:
                await getattr(self.active, command.name.lower())()
        self.result(message_id)

    async def do_seek(self, r, message_id):
        async with self.controls:
            if self.active:
                await self.active.seek(r.u32())
        self.result(message_id)

    async def do_set_mode(self, r, message_id):
        if self.active:
            await self.active.set_mode(Shuffle(r.u8()), Repeat(r.u8()))
            self.send_now(True)
        self.result(message_id)

    async def do_volume(self, r, message_id):
        await self.outputs.set_volume(r.u8())
        self.result(message_id)

    async def do_output(self, r, message_id):
        kind, number = r.u8(), r.u32() if r.at < len(r.data) else 0
        places = self.outputs.places()
        chosen = self.handles.get(number) if number else None
        place = next((p for p in places if (p.key == chosen.key if chosen else p.kind == kind)), None)
        if not place:
            raise Problem(Result.NOT_FOUND, "The device is out of reach.")
        if not await self.outputs.use(place):
            raise Problem(Result.FAILED, "The device did not connect.")
        self.result(message_id)

    # Buttons and plugs

    async def do_jack(self, r, message_id):
        there = bool(r.u8())
        self.outputs.plug(there)
        self.result(message_id)

    async def do_own_player(self, r, message_id):
        self.own_song = bool(r.u8())
        if self.own_song:
            await self.spotify.stop()
        self.tell_headphones()
        self.result(message_id)

    def _pressed(self, remote):
        """A button of headphones at this side. The iPod knows whose song plays
        and does what its own button would."""
        log.debug("a button: %s", remote.name)
        if self.phone.call.state != CallState.NONE and remote in (
                ids.Remote.TOGGLE, ids.Remote.PLAY, ids.Remote.PAUSE):
            waits = self.phone.call.state == CallState.INCOMING
            self.spawn(self._by_button(self.phone.answer if waits else self.phone.hang_up))
            return
        if remote in (ids.Remote.LOUDER, ids.Remote.SOFTER) and self.outputs.current is not IPOD:
            step = 5 if remote == ids.Remote.LOUDER else -5
            self.spawn(self._turn(self.sound.volume + step))
        else:
            self.link.send(Evt.REMOTE, Writer().u8(remote))

    async def _by_button(self, act):
        try:
            await act()
        except Problem as problem:
            log.info("the button: %s", problem.text)

    async def _turn(self, percent):
        await self.outputs.set_volume(percent)
        self.send_output()

    def tell_headphones(self):
        track = self.active.track if self.active else None
        playing = bool(track) and self.active.state in (PlayState.PLAYING, PlayState.BUFFERING)
        if track and not (self.own_song and not playing):
            self.bluetooth.tell_song(playing, track.title, track.artist, track.album, track.duration_ms)
        else:
            self.bluetooth.tell_song(self.own_song, "iPod")


def directories():
    """systemd's directories, or the user's own."""
    home = Path.home()
    state = Path(os.environ.get("STATE_DIRECTORY", home / ".local/state/ipodlink"))
    cache = Path(os.environ.get("CACHE_DIRECTORY", home / ".cache/ipodlink"))
    runtime = Path(os.environ.get("RUNTIME_DIRECTORY",
                                  Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp")) / "ipodlink"))
    return state, runtime, cache
