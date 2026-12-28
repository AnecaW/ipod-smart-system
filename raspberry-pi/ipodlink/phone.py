# SPDX-License-Identifier: GPL-3.0-only
"""A phone at the Raspberry Pi: who calls, answering, Siri, its contacts.

The phone sees a hands-free unit, the profile (HFP) that cars and headsets use;
it takes no app. BlueZ hands over the line for commands and the phone opens the
one for speech itself. PipeWire keeps the other half of the profile, for
headsets. Contacts and calls come through the phone book profile (PBAP) once
the phone allows it, and stay in memory: nothing of them is written down."""

import asyncio
import csv
import ctypes
import ctypes.util
import logging
import os
import quopri
import re
import socket
import struct
import subprocess
import threading
import time
from dataclasses import dataclass, field

from .bluetooth import HANDS_FREE
from .language import Text as T
from .model import Node, Problem, Row, StaticNode
from .protocol_ids import CallState, Look, Result, RowKind

log = logging.getLogger("ipodlink.phone")
PROFILE = "/org/ipodlink/handsfree"
# What this unit can do, as its first command says it: caller's number, voice
# recognition, volume, standing of calls, choice of codec.
CAN = 1 << 2 | 1 << 3 | 1 << 4 | 1 << 5 | 1 << 7
# The same for the record a phone looks at before it connects: there bit 5 is wideband speech.
CAN_IN_RECORD = 1 << 2 | 1 << 3 | 1 << 4 | 1 << 5
PHONE_CHOOSES_CODEC, PHONE_HAS_VOICE = 1 << 9, 1 << 2
CVSD, MSBC = 1, 2
SELF = "1D6B-0246-0552"  # as BlueZ itself names a computer in its record; Siri is told of to those who say it
SOL_BLUETOOTH, BT_DEFER_SETUP, BT_VOICE, TRANSPARENT = 274, 7, 11, 3
ANSWER_S = 5
DIGITS = 9  # as many of a number's last ones name its owner, whatever stands before


LABELS = {"CELL": T("mobile"), "WORK": T("work"), "HOME": T("home")}
CALLS = {"MISSED": T("Missed"), "DIALED": T("Outgoing")}


@dataclass
class Contact:
    name: str
    numbers: list = field(default_factory=list)  # (label, number)
    when: tuple | None = None  # of a call: which way it went, and 20261231T235959


@dataclass
class Call:
    state: int = CallState.NONE
    number: str = ""
    name: str = ""
    since: float = 0.0  # when somebody answered


def plain(number):
    return re.sub(r"[^0-9+*#]", "", number)


# The commands ----------------------------------------------------------------


class Line:
    """HFP's commands over a socket: one at a time, each ends with OK or ERROR;
    what the phone says of itself comes in between."""

    def __init__(self, stream, on_word, on_end):
        self.stream, self.on_word, self.on_end = stream, on_word, on_end
        self.rest, self.said, self.waiting = b"", [], None
        self.turn, self.closed = asyncio.Lock(), False
        stream.setblocking(False)
        asyncio.get_running_loop().add_reader(stream, self._read)

    async def ask(self, command):
        """The lines of the answer; None when the phone refuses."""
        async with self.turn:
            if self.closed:
                return None
            self.said, self.waiting = [], asyncio.get_running_loop().create_future()
            log.debug("> %s", re.sub(r"(ATD)[^;]*", r"\1...", command))
            try:
                await asyncio.get_running_loop().sock_sendall(self.stream, command.encode() + b"\r")
                return self.said if await asyncio.wait_for(self.waiting, ANSWER_S) else None
            except (OSError, asyncio.TimeoutError):
                return None
            finally:
                self.waiting = None

    def _read(self):
        try:
            data = self.stream.recv(1024)
        except BlockingIOError:
            return
        except OSError:
            data = b""
        if not data:
            self.close()
            return
        *lines, self.rest = re.split(rb"[\r\n]+", self.rest + data)
        for line in filter(None, lines):
            self._hear(line.decode("utf-8", "replace").strip())

    def _hear(self, word):
        log.debug("< %s", re.sub(r"(\+(?:CLIP|CCWA|CLCC|CNUM): ?).*", r"\1...", word))
        waiting = self.waiting and not self.waiting.done()
        if waiting and (word in ("OK", "ERROR") or word.startswith("+CME ERROR")):
            self.waiting.set_result(word == "OK")
            return
        if waiting:
            self.said.append(word)
        self.on_word(word)

    def close(self):
        if self.closed:
            return
        self.closed = True
        asyncio.get_running_loop().remove_reader(self.stream)
        self.stream.close()
        if self.waiting and not self.waiting.done():
            self.waiting.set_result(False)
        self.on_end()


def values(word):
    """What follows the colon: +CLIP: "0470",129,,,"Ann" gives five."""
    return next(csv.reader([word.partition(":")[2].strip()], skipinitialspace=True), [""])


# Speech ------------------------------------------------------------------------


class _Sbc(ctypes.Structure):
    _fields_ = [("flags", ctypes.c_ulong), ("frequency", ctypes.c_uint8), ("blocks", ctypes.c_uint8),
                ("subbands", ctypes.c_uint8), ("mode", ctypes.c_uint8), ("allocation", ctypes.c_uint8),
                ("bitpool", ctypes.c_uint8), ("endian", ctypes.c_uint8), ("priv", ctypes.c_void_p),
                ("priv_alloc_base", ctypes.c_void_p)]


def _library():
    try:
        library = ctypes.CDLL(ctypes.util.find_library("sbc") or "libsbc.so.1")
        for work in (library.sbc_decode, library.sbc_encode):
            work.restype = ctypes.c_ssize_t
            work.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_char_p,
                             ctypes.c_size_t, ctypes.c_void_p]
        return library if library.sbc_init_msbc else None
    except (OSError, AttributeError):
        return None


class Msbc:
    """Speech at 16 kHz: 7.5 ms in 57 bytes, behind two that count the frames."""

    RATE, PCM, FRAME = 16000, 240, 57
    COUNT = (0x08, 0x38, 0xC8, 0xF8)
    library = None

    @classmethod
    def there(cls):
        cls.library = cls.library or _library()
        return cls.library is not None

    def __init__(self):
        self.there()
        self.ear, self.mouth = _Sbc(), _Sbc()
        for half in (self.ear, self.mouth):
            self.library.sbc_init_msbc(ctypes.byref(half), 0)
        self.rest, self.number, self.last = b"", 0, bytes(self.PCM)

    def decode(self, data):
        self.rest += data
        out = b""
        while True:
            at = next((i for i in range(len(self.rest) - 2) if self.rest[i] == 1 and self.rest[i + 1] in self.COUNT
                       and self.rest[i + 2] == 0xAD), None)
            if at is None:
                self.rest = self.rest[-2:]
                return out
            if len(self.rest) < at + 2 + self.FRAME:
                self.rest = self.rest[at:]
                return out
            pcm, done = ctypes.create_string_buffer(self.PCM), ctypes.c_size_t()
            frame = self.rest[at + 2 : at + 2 + self.FRAME]
            if self.library.sbc_decode(ctypes.byref(self.ear), frame, len(frame), pcm, self.PCM,
                                       ctypes.byref(done)) == self.FRAME and done.value == self.PCM:
                self.last = pcm.raw
            out += self.last  # a broken frame repeats the one before
            self.rest = self.rest[at + 2 + self.FRAME :]

    def encode(self, pcm):
        out, done = ctypes.create_string_buffer(64), ctypes.c_ssize_t()
        self.library.sbc_encode(ctypes.byref(self.mouth), pcm, self.PCM, out, 64, ctypes.byref(done))
        head = bytes((1, self.COUNT[self.number & 3]))
        self.number += 1
        return head + out.raw[: self.FRAME] + b"\0"

    def close(self):
        for half in (self.ear, self.mouth):
            self.library.sbc_finish(ctypes.byref(half))


class Pcm:
    """CVSD is the radio's own work: 8 kHz comes out of it as it is."""

    RATE, PCM = 8000, 96

    def decode(self, data):
        return data

    def encode(self, pcm):
        return pcm

    def close(self):
        pass


class Speech:
    """Both ways of a call on one thread: what the phone sends goes to the
    output, and for each packet that comes one of the microphone goes back."""

    BEHIND = 0.12  # seconds of the microphone that may wait

    def __init__(self, line, codec, play, record):
        self.line, self.codec, self.rate = line, Msbc() if codec == MSBC else Pcm(), 0
        self.rate = self.codec.RATE
        form = ["-q", "-t", "raw", "-f", "S16_LE", "-c", "1", "-r", str(self.rate), "-D", "pipewire"]
        near = {**os.environ, "PIPEWIRE_ALSA": "{ media.role = Communication }"}
        self.player = subprocess.Popen(["aplay", *form, "--buffer-time=80000", "-"], stdin=subprocess.PIPE,
                                       env={**near, "PIPEWIRE_NODE": play}, bufsize=0)
        self.recorder = subprocess.Popen(["arecord", *form, "--buffer-time=40000", "-"], stdout=subprocess.PIPE,
                                         env={**near, "PIPEWIRE_NODE": record}, bufsize=0)
        os.set_blocking(self.recorder.stdout.fileno(), False)
        os.set_blocking(self.player.stdin.fileno(), False)
        self.heard = self.sent = 0
        self.thread = threading.Thread(target=self._run, daemon=True, name="speech")
        self.thread.start()

    def _run(self):
        voice, ready = b"", b""
        self.line.settimeout(3)
        try:
            while True:
                packet = self.line.recv(1024)
                if not packet:
                    break
                self.heard += len(packet)
                sound = self.codec.decode(packet)
                try:
                    if sound:
                        os.write(self.player.stdin.fileno(), sound)
                except BlockingIOError:
                    pass  # late already
                try:
                    voice += os.read(self.recorder.stdout.fileno(), 65536)
                except BlockingIOError:
                    pass
                voice = voice[-int(self.rate * self.BEHIND) * 2 :]
                while len(ready) < len(packet):
                    size = self.codec.PCM
                    ready += self.codec.encode(voice[:size].ljust(size, b"\0"))
                    voice = voice[size:]
                self.line.send(ready[: len(packet)])
                self.sent += len(packet)
                ready = ready[len(packet) :]
        except OSError as error:
            log.debug("speech: %s", error)

    def close(self):
        try:
            self.line.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.thread.join(2)
        self.line.close()
        for process in (self.player, self.recorder):
            process.terminate()
            process.wait()
        self.codec.close()
        log.info("speech ended: %d bytes heard, %d sent, at %d Hz", self.heard, self.sent, self.rate)


# The phone book ----------------------------------------------------------------


def contacts_of(cards):
    """Of vCards 2.1 or 3.0: [Contact], by name."""
    found = []
    for card in re.split(r"(?im)^BEGIN:VCARD\s*$", re.sub(r"\r?\n[ \t]|=\r?\n", "", cards))[1:]:
        name, numbers, when = "", [], None
        for line in card.splitlines():
            head, _, value = line.partition(":")
            key, *more = head.upper().rpartition(".")[2].split(";") if ";" not in head.partition(".")[0] \
                else head.upper().split(";")
            if any("QUOTED-PRINTABLE" in m for m in more):
                value = quopri.decodestring(value.encode()).decode("utf-8", "replace")
            value = value.replace("\\,", ",").replace("\\;", ";").strip()
            if key == "FN" and value:
                name = value
            elif key == "N" and not name:
                last, first, *_ = (value.split(";") + ["", ""])[:3]
                name = f"{first} {last}".strip()
            elif key == "TEL" and plain(value):
                kinds = " ".join(more)
                label = next((said for sign, said in LABELS.items() if sign in kinds), T("phone"))
                numbers.append((label, value))
            elif key == "X-IRMC-CALL-DATETIME":
                kinds = " ".join(more)
                when = (next((said for sign, said in CALLS.items() if sign in kinds), T("Incoming")), value)
        if numbers or when:
            found.append(Contact(name or (numbers[0][1] if numbers else ""), numbers, when))
    return found


class Book:
    """The phone book of one phone, over PBAP by BlueZ's obexd."""

    def __init__(self):
        self.contacts, self.recents, self.by_number = [], [], {}
        self.refused = False

    def clear(self):
        self.__init__()

    def name_of(self, number):
        return self.by_number.get(plain(number)[-DIGITS:], "")

    async def read(self, address):
        from dbus_fast import BusType, InterfaceNotFoundError, Variant
        from dbus_fast.aio import MessageBus

        bus = await MessageBus(bus_type=BusType.SESSION).connect()
        try:
            async def get(path, interface):
                node = await bus.introspect("org.bluez.obex", path)
                return bus.get_proxy_object("org.bluez.obex", path, node).get_interface(interface)

            for wait in (0.5, 1, 2, 0):
                try:
                    client = await get("/org/bluez/obex", "org.bluez.obex.Client1")
                    break
                except InterfaceNotFoundError:  # its daemon starts with the first question
                    if not wait:
                        raise
                    await asyncio.sleep(wait)
            session = await asyncio.wait_for(
                client.call_create_session(address, {"Target": Variant("s", "PBAP")}), 40)
            try:
                access = await get(session, "org.bluez.obex.PhonebookAccess1")
                people = contacts_of(await self._pull(get, access, "pb"))
                self.contacts = sorted((c for c in people if c.name), key=lambda c: c.name.casefold())
                self.by_number = {plain(number)[-DIGITS:]: c.name for c in self.contacts for _, number in c.numbers}
                self.recents = contacts_of(await self._pull(get, access, "cch", 60))
                self.refused = not self.contacts  # what an iPhone gives until its owner allows it
                log.info("the phone gives %d contacts and %d calls", len(self.contacts), len(self.recents))
            finally:
                await client.call_remove_session(session)
        except Exception as error:
            self.refused = True
            log.info("no phone book: %s", error)
        finally:
            bus.disconnect()
            # Its daemon would stay for good, with 18 MB. The next question starts it again.
            stop = await asyncio.create_subprocess_exec(
                "systemctl", "--user", "--no-block", "stop", "obex.service",
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
            await stop.wait()

    @staticmethod
    async def _pull(get, access, which, most=0):
        from dbus_fast import Variant

        await access.call_select("int", which)
        filters = {"Format": Variant("s", "vcard30"),
                   "Fields": Variant("as", ["FN", "N", "TEL", "X-IRMC-CALL-DATETIME"])}
        if most:
            filters["MaxCount"] = Variant("q", most)
        path, facts = await access.call_pull_all("", filters)
        file = facts["Filename"].value
        try:
            transfer = await get(path, "org.bluez.obex.Transfer1")
            for _ in range(600):
                status = await transfer.get_status()
                if status in ("complete", "error"):
                    break
                await asyncio.sleep(0.1)
        except Exception:  # a finished transfer goes at once
            pass
        try:
            with open(file, encoding="utf-8", errors="replace") as cards:
                text = cards.read()
            log.debug("%s: %d bytes, %d cards", which, len(text), text.count("BEGIN:VCARD"))
            return text
        finally:
            os.unlink(file)


# The whole ---------------------------------------------------------------------


def _profile(owner):
    from dbus_fast.service import ServiceInterface, method

    class Profile(ServiceInterface):
        def __init__(self):
            super().__init__("org.bluez.Profile1")

        @method()
        def Release(self):
            pass

        @method()
        def NewConnection(self, device: "o", fd: "h", facts: "a{sv}"):  # noqa: F821, F722
            owner.connected(device, socket.socket(fileno=fd))

        @method()
        def RequestDisconnection(self, device: "o"):  # noqa: F821
            owner.leave()

    return Profile()


class Phone:
    def __init__(self, bluetooth, ends):
        """`ends` is a coroutine: (output, microphone) as PipeWire names them,
        ready to talk, or None without a microphone. `let_go` undoes it."""
        self.bluetooth, self.ends = bluetooth, ends
        self.on_change = lambda: None
        self.on_call = lambda busy: None  # music pauses, and goes on afterwards
        self.let_go = None
        self.has_microphone = lambda: False
        self.line, self.path, self.address = None, None, ""
        self.name, self.carrier = "", ""
        self.features, self.places, self.standing = 0, [], {}
        self.siri, self.has_siri = False, False
        self.call, self.codec = Call(), CVSD
        self.book, self.speech = Book(), None
        self.ear, self.tasks, self.busy, self.exported = None, set(), False, False
        self.opening = asyncio.Lock()

    @property
    def there(self):
        return self.line is not None and bool(self.places)

    def _spawn(self, work):
        task = asyncio.ensure_future(work)
        self.tasks.add(task)
        task.add_done_callback(self._ended)

    def _ended(self, task):
        self.tasks.discard(task)
        if not task.cancelled() and task.exception():
            log.error("the phone", exc_info=task.exception())

    async def begin(self):
        """With each adapter, and again with each BlueZ."""
        from dbus_fast import Variant

        bus = self.bluetooth.bus
        if not self.exported:
            bus.export(PROFILE, _profile(self))
            self.exported = True
        node = await bus.introspect("org.bluez", "/org/bluez")
        manager = bus.get_proxy_object("org.bluez", "/org/bluez", node).get_interface("org.bluez.ProfileManager1")
        try:
            await manager.call_register_profile(PROFILE, HANDS_FREE, {
                "Name": Variant("s", "iPod"), "Version": Variant("q", 0x0107),
                "Features": Variant("q", CAN_IN_RECORD), "AutoConnect": Variant("b", True),
                "RequireAuthentication": Variant("b", True)})
        except Exception as error:  # it is, already
            log.debug("the hands-free profile: %s", error)
        self._listen()

    def _listen(self):
        """The phone opens the line for speech. Bound to the adapter itself, this
        is asked before PipeWire, which listens for headsets on any."""
        self._deaf()
        adapter = self.bluetooth.objects.get(self.bluetooth.adapter_path, {}).get("org.bluez.Adapter1", {})
        try:
            self.ear = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_SEQPACKET, socket.BTPROTO_SCO)
            self.ear.bind(adapter["Address"].encode())
            self.ear.setsockopt(SOL_BLUETOOTH, BT_DEFER_SETUP, struct.pack("I", 1))
            self.ear.listen(1)
            self.ear.setblocking(False)
            asyncio.get_running_loop().add_reader(self.ear, self._spoken_to)
        except (OSError, KeyError, AttributeError) as error:
            log.warning("no speech over Bluetooth here: %s", error)
            self._deaf()

    def _deaf(self):
        if self.ear:
            try:
                asyncio.get_running_loop().remove_reader(self.ear)
            except (ValueError, OSError):
                pass
            self.ear.close()
        self.ear = None

    # A phone comes and goes

    def connected(self, path, stream):
        if self.line:
            self.line.close()
        self.path = path
        facts = self.bluetooth.objects.get(path, {}).get("org.bluez.Device1", {})
        self.address, self.name = facts.get("Address", ""), facts.get("Name", "")
        log.info("%s is here, hands-free", self.name or path)
        self.line = Line(stream, self._word, self._gone)
        self._spawn(self._introduce(self.line, self.address))

    async def _introduce(self, line, address):
        """In the order the profile asks for."""
        said = await line.ask(f"AT+BRSF={CAN}")
        found = [int(values(w)[0]) for w in said or [] if w.startswith("+BRSF")]
        if not found:
            line.close()
            return
        self.features = found[0]
        if self.features & PHONE_CHOOSES_CODEC:
            await line.ask("AT+BAC=1,2" if Msbc.there() else "AT+BAC=1")
        places = await line.ask("AT+CIND=?")
        now = await line.ask("AT+CIND?")
        names = re.findall(r'\("([a-z]+)"', " ".join(w for w in places or [] if w.startswith("+CIND")))
        state = [int(v) for w in now or [] if w.startswith("+CIND") for v in values(w)]
        await line.ask("AT+CMER=3,0,0,1")
        if not names:
            line.close()
            return
        self.places, self.standing = names, dict(zip(names, state))
        for command in ("AT+CLIP=1", "AT+CMEE=1", f"AT+XAPL={SELF},0", "AT+COPS=3,0"):
            await line.ask(command)
        for word in await line.ask("AT+COPS?") or []:
            self.carrier = values(word)[-1] if word.startswith("+COPS") and len(values(word)) > 2 else ""
        siri = await line.ask("AT+APLSIRI?") or []
        self.has_siri = any(w.startswith("+APLSIRI") and values(w)[0] == "1" for w in siri) or (
            not siri and bool(self.features & PHONE_HAS_VOICE))
        self._judge()
        self.on_change()
        await self.book.read(address)
        self.call.name = self.book.name_of(self.call.number) or self.call.name
        self.on_change()

    def _gone(self):
        log.info("the phone has gone")
        self.line, self.places, self.siri = None, [], False
        self.book.clear()
        self.call = Call()
        self._spawn(self._quiet())
        self._busy()
        self.on_change()

    def leave(self):
        if self.line:
            self.line.close()

    async def close(self):
        self._deaf()
        self.leave()
        await self._quiet()
        for task in list(self.tasks):
            task.cancel()

    # What it says

    def _word(self, word):
        if word.startswith("+CIEV"):
            place, value = (int(v) for v in values(word)[:2])
            if 0 < place <= len(self.places):
                self.standing[self.places[place - 1]] = value
                self._judge()
        elif word.startswith(("+CLIP", "+CCWA")):
            facts = values(word)
            self.call.number = facts[0]
            self.call.name = self.book.name_of(facts[0]) or (facts[4] if len(facts) > 4 else "")
            self.on_change()
        elif word.startswith("+BVRA"):
            self.siri = values(word)[0] == "1"
            self._judge()
        elif word.startswith("+BCS"):
            self.codec = int(values(word)[0])
            self._spawn(self.line.ask(f"AT+BCS={self.codec}"))

    def _judge(self):
        """What goes on, by the standing of the phone."""
        call, setup = self.standing.get("call", 0), self.standing.get("callsetup", 0)
        state = (CallState.INCOMING if setup == 1 and not call else CallState.WAITING if setup == 1
                 else CallState.OUTGOING if setup else CallState.ACTIVE if call
                 else CallState.SIRI if self.siri else CallState.NONE)
        if state == self.call.state:
            return
        log.info("the phone: %s", state.name.lower())
        if state == CallState.NONE:
            self.call = Call()
        elif state == CallState.ACTIVE and not self.call.since:
            self.call.since = time.monotonic()
        self.call.state = state
        self._busy()
        self.on_change()

    def _busy(self):
        busy = self.call.state != CallState.NONE
        if busy != self.busy:
            self.busy = busy
            self.on_call(busy)

    # Speech

    def _spoken_to(self):
        try:
            line, _ = self.ear.accept()
        except OSError:
            return
        self._spawn(self._speak(line))

    async def _speak(self, line):
        """Without a microphone the phone keeps the call itself."""
        async with self.opening:
            ends = await self.ends() if not self.speech and self.has_microphone() else None
            if not ends:
                log.info("the phone keeps its sound: no microphone here")
                line.close()
                return
            try:
                if self.codec == MSBC:
                    line.setsockopt(SOL_BLUETOOTH, BT_VOICE, struct.pack("H", TRANSPARENT))
                line.setblocking(True)
                line.recv(1)  # says yes to it
                speech = self.speech = Speech(line, self.codec, *ends)
            except OSError as error:
                log.warning("speech did not begin: %s", error)
                line.close()
                await self._release()
                return
        await asyncio.to_thread(speech.thread.join)
        if self.speech is speech:
            await self._quiet()

    async def _quiet(self):
        async with self.opening:
            speech, self.speech = self.speech, None
            if speech:
                await asyncio.to_thread(speech.close)
                await self._release()

    async def _release(self):
        if self.let_go:
            await self.let_go()

    # What the listener does

    async def _tell(self, command, why):
        if not self.there:
            raise Problem(Result.NOT_FOUND, "No phone is connected.")
        if await self.line.ask(command) is None:
            raise Problem(Result.FAILED, why)

    async def answer(self):
        if not self.has_microphone():
            raise Problem(Result.UNAVAILABLE, "Connect headphones with a microphone to talk.")
        await self._tell("ATA", "The call could not be answered.")

    async def hang_up(self):
        if self.call.state == CallState.SIRI:
            await self.ask_siri(False)
        else:
            await self._tell("AT+CHUP", "The call could not be ended.")

    async def dial(self, number):
        if not self.has_microphone():
            raise Problem(Result.UNAVAILABLE, "Connect headphones with a microphone to talk.")
        await self._tell(f"ATD{plain(number)};", "The phone did not dial.")

    async def ask_siri(self, on=True):
        if on and not self.has_microphone():
            raise Problem(Result.UNAVAILABLE, "Connect headphones with a microphone to talk.")
        await self._tell(f"AT+BVRA={int(on)}", "Siri is turned off on the phone.")
        self.siri = on
        self._judge()

    # The menu under Phone

    def root(self):
        return Menu(self)


class Menu(Node):
    def __init__(self, phone):
        super().__init__("phone", T("Phone"), Look.MENU)
        self.phone = phone

    async def rows(self, offset, count):
        phone, rows = self.phone, []
        if phone.there:
            if phone.has_microphone() and phone.has_siri:
                rows.append(Row(RowKind.ACTION, "Siri", item=phone.ask_siri))
            if phone.book.contacts:
                rows.append(Row(RowKind.NODE, T("Contacts"), item=StaticNode(
                    "phone/contacts", T("Contacts"), self._people, Look.NAMES)))
            if phone.book.recents:
                rows.append(Row(RowKind.NODE, T("Recents"), item=StaticNode(
                    "phone/recents", T("Recents"), self._recents, Look.LINES)))
            if phone.book.refused:
                rows.append(Row(RowKind.ACTION, T("Allow Contacts"), item=self._how))
        else:
            rows.append(Row(RowKind.HEADER, T("No Phone")))
        return len(rows), rows[offset : offset + count]

    async def _how(self):
        await self.phone.book.read(self.phone.address)
        if self.phone.book.refused:
            raise Problem(Result.IN_THE_APP, "Settings, Bluetooth, the (i) beside this iPod: turn on Sync Contacts.")
        self.phone.on_change()

    def _dial(self, number):
        async def dial():
            await self.phone.dial(number)

        return dial

    def _people(self):
        return [Row(RowKind.NODE, c.name, item=StaticNode(
            f"phone/contact/{i}", c.name, lambda c=c: self._numbers(c), Look.LINES))
            for i, c in enumerate(self.phone.book.contacts)]

    def _numbers(self, contact):
        talks = self.phone.has_microphone()
        return [Row(RowKind.ACTION if talks else RowKind.HEADER, number, label, self._dial(number) if talks else None)
                for label, number in contact.numbers]

    def _recents(self):
        talks, rows = self.phone.has_microphone(), []
        for c in self.phone.book.recents:
            number = c.numbers[0][1] if c.numbers else ""
            kind, at = c.when or (T("Incoming"), "")
            stamp = f"{at[6:8]}/{at[4:6]} {at[9:11]}:{at[11:13]}" if len(at) >= 13 else ""
            rows.append(Row(RowKind.ACTION if talks and number else RowKind.HEADER,
                            self.phone.book.name_of(number) or c.name or T("Unknown"),
                            T.joined(kind, stamp), self._dial(number) if talks and number else None))
        return rows
