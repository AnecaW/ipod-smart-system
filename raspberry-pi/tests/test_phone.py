# SPDX-License-Identifier: GPL-3.0-only
"""Calls, Siri and contacts, with a pretended iPhone on the line for commands.
Its answers are those a real one gave (iOS, December 2026)."""

import math
import socket
import struct
import threading
import time

import pytest

from ipodlink.bluetooth import HANDS_FREE
from ipod_sim import MENU
from ipodlink.phone import Msbc, contacts_of, plain, values
from test_together import KOPTELEFOON, music, playing, wear_headphones  # noqa: F401

CARDS = """BEGIN:VCARD\r
VERSION:3.0\r
FN:Ann De Smet\r
N:De Smet;Ann;;;\r
item1.TEL;type=CELL;type=VOICE:+32 470 12 34 56\r
TEL;TYPE=WORK:02 555 01 23\r
END:VCARD\r
BEGIN:VCARD\r
VERSION:3.0\r
FN:Nobody\\, really\r
END:VCARD\r
BEGIN:VCARD\r
VERSION:2.1\r
N;CHARSET=UTF-8;ENCODING=QUOTED-PRINTABLE:Peeters;Zo=C3=AB=\r
\r
TEL;HOME:0470998877\r
END:VCARD\r
"""
CALLS = """BEGIN:VCARD\r
VERSION:3.0\r
N:;;;;\r
TEL;type=CELL:0470123456\r
X-IRMC-CALL-DATETIME;type=MISSED:20261227T201500\r
END:VCARD\r
"""


class Iphone:
    ANSWERS = {
        "AT+BRSF": ["+BRSF:4079"], "AT+CIND=?": [
            '+CIND: ("service",(0-1)),("call",(0-1)),("callsetup",(0-3)),("battchg",(0-5)),("signal",(0-5)),'
            '("roam",(0-1)),("callheld",(0-2))'], "AT+CIND?": ["+CIND: 1,0,0,2,2,0,0"],
        "AT+XAPL": ["+XAPL=iPhone,7"], "AT+COPS?": ['+COPS: 0,0,"WiFi Calling"'], "AT+APLSIRI?": ["+APLSIRI:1"],
    }
    CALL, SETUP = 2, 3  # places in its list, from 1

    def __init__(self):
        self.near, self.far = socket.socketpair()
        self.heard = []
        threading.Thread(target=self._run, daemon=True).start()

    def say(self, *lines):
        self.far.sendall("".join(f"\r\n{line}\r\n" for line in lines).encode())

    def _run(self):
        rest = b""
        while True:
            try:
                data = self.far.recv(256)
            except OSError:
                return
            if not data:
                return
            *commands, rest = (rest + data).split(b"\r")
            for command in map(bytes.decode, commands):
                self.heard.append(command)
                self.say(*next((a for k, a in self.ANSWERS.items() if command.startswith(k)), []), "OK")
                if command == "ATA":
                    self.say(f"+CIEV: {self.CALL},1", f"+CIEV: {self.SETUP},0")
                elif command == "AT+CHUP":
                    self.say(f"+CIEV: {self.CALL},0", f"+CIEV: {self.SETUP},0")

    def go(self):
        self.far.shutdown(socket.SHUT_RDWR)
        self.far.close()

    def ring(self, number="+32470123456"):
        self.say(f"+CIEV: {self.SETUP},1", "RING", f'+CLIP: "{number}",145,,,""')


@pytest.fixture
def iphone(ipod, pair, monkeypatch):
    phone, hub = Iphone(), pair.hub

    async def read(address):
        book = hub.phone.book
        book.contacts = sorted((c for c in contacts_of(CARDS)), key=lambda c: c.name)
        book.recents = contacts_of(CALLS)
        book.by_number = {plain(n)[-9:]: c.name for c in book.contacts for _, n in c.numbers}

    async def come():
        monkeypatch.setattr(hub.phone.book, "read", read)
        hub.bluetooth.objects["phone"] = {"org.bluez.Device1": {"Address": "0C", "Name": "iPhone van Ann"}}
        hub.phone.connected("phone", phone.near)

    pair.call(come())
    ipod.wait(lambda: hub.phone.there and hub.phone.book.contacts, 5, "the phone")
    yield phone
    if hub.phone.there:
        phone.go()
    ipod.wait(lambda: not hub.phone.there, 5, "the end of the phone")


def headset(pair, monkeypatch, there=True):
    monkeypatch.setattr(pair.hub.bluetooth, "offers", lambda address, service: there and service == HANDS_FREE)
    pair.call(_changed(pair.hub))


async def _changed(hub):
    hub._outputs_changed()


def message(ipod):
    with ipod.lock:
        return ipod.message


def test_what_a_phone_writes():
    assert values('+CLIP: "0470, x",129,,,"Ann"') == ["0470, x", "129", "", "", "Ann"]
    people = contacts_of(CARDS)
    assert [(c.name, [(str(label), n) for label, n in c.numbers]) for c in people] == [
        ("Ann De Smet", [("mobile", "+32 470 12 34 56"), ("work", "02 555 01 23")]),
        ("Zoë Peeters", [("home", "0470998877")])]
    assert plain("+32 (470) 12-34") == "+324701234"
    (call,) = contacts_of(CALLS)
    assert str(call.when[0]) == "Missed" and call.numbers[0][1] == "0470123456"


def test_a_call_is_answered_and_ended(ipod, pair, iphone, monkeypatch, playing):  # noqa: F811
    hub = pair.hub
    ipod.wait(lambda: hub.player.state.name == "PLAYING", 15, "the song")
    wear_headphones(ipod, pair)
    headset(pair, monkeypatch)
    iphone.ring()
    ipod.wait_screen("ringing", 5)
    ipod.wait(lambda: message(ipod)[0] == "Ann De Smet" and "+32470123456" in message(ipod)[1], 5, "who it is")
    ipod.wait(lambda: hub.player.state.name == "PAUSED", 5, "the pause for the call")
    ipod.choose("Answer")
    ipod.wait_screen("talking", 5)
    assert "ATA" in iphone.heard
    ipod.wait(lambda: message(ipod)[1] == "0:01", 5, "the seconds")
    ipod.choose("End")
    ipod.wait(lambda: ipod.screen not in ("talking", "ringing"), 5, "the end of the call")
    ipod.wait(lambda: hub.player.state.name == "PLAYING", 5, "the music again")


def test_without_a_microphone_only_what_works_is_offered(ipod, pair, iphone):
    assert not pair.hub.phone.has_microphone()
    ipod.open_entry("Phone")
    ipod.wait(lambda: ipod.count and ipod.rows()[0][0] != "Loading...", 5, "the menu")
    assert [r[0] for r in ipod.rows()] == ["Contacts", "Recents"]
    ipod.home()
    iphone.ring("+3225550123")
    ipod.wait_screen("elsewhere", 5)
    assert "no microphone" in message(ipod)[1]
    ipod.choose("Decline")
    ipod.wait(lambda: ipod.screen != "elsewhere", 5, "the end of it")
    assert "AT+CHUP" in iphone.heard and "ATA" not in iphone.heard


def test_the_menu_with_a_microphone(ipod, pair, iphone, monkeypatch):
    wear_headphones(ipod, pair)
    headset(pair, monkeypatch)
    ipod.open_entry("Phone")
    ipod.wait(lambda: [r[0] for r in ipod.rows()] == ["Siri", "Contacts", "Recents"], 5, "the menu")
    ipod.choose("Contacts")
    ipod.choose("Ann De Smet")
    ipod.choose("+32 470 12 34 56")
    ipod.wait(lambda: "ATD+32470123456;" in iphone.heard, 5, "the call")
    ipod.home()
    ipod.open_entry("Phone")
    ipod.choose("Recents")
    ipod.wait(lambda: ipod.rows()[0][:2] == ("Ann De Smet", "Missed, 27/12 20:15"), 5, "the call that was missed")
    ipod.home()
    ipod.open_entry("Phone")
    ipod.choose("Siri")
    ipod.wait_screen("talking", 5)
    assert "AT+BVRA=1" in iphone.heard and message(ipod)[0] == "Speak to Siri"
    iphone.say("+BVRA: 0")
    ipod.wait(lambda: ipod.screen != "talking", 5, "the end of Siri")
    ipod.home()


def test_menu_leaves_a_call_that_goes_on(ipod, pair, iphone, monkeypatch):
    wear_headphones(ipod, pair)
    headset(pair, monkeypatch)
    iphone.ring()
    ipod.wait_screen("ringing", 5)
    ipod.choose("Answer")
    ipod.wait_screen("talking", 5)
    ipod.key(MENU)
    ipod.wait(lambda: ipod.screen != "talking", 5, "the menu")
    time.sleep(1.5)
    assert ipod.screen != "talking"
    ipod.open_entry("Phone")
    ipod.wait_screen("talking", 5)
    iphone.say(f"+CIEV: {iphone.CALL},0")
    ipod.wait(lambda: ipod.screen != "talking", 5, "the end, by the other")


def test_the_phone_goes(ipod, pair, iphone):
    iphone.ring()
    ipod.wait_screen("elsewhere", 5)
    iphone.go()
    ipod.wait(lambda: ipod.screen != "elsewhere", 5, "the end")
    assert not pair.hub.phone.book.contacts, "nothing of the phone stays"


@pytest.mark.skipif(not Msbc.there(), reason="no libsbc here")
def test_wideband_speech_comes_through():
    near, far = Msbc(), Msbc()
    tone = [int(9000 * math.sin(2 * math.pi * 1000 * i / Msbc.RATE)) for i in range(120 * 60)]
    pcm = struct.pack(f"<{len(tone)}h", *tone)
    line = b"".join(near.encode(pcm[at : at + Msbc.PCM]) for at in range(0, len(pcm), Msbc.PCM))
    assert len(line) == 60 * 60
    out = b"".join(far.decode(line[at : at + 48]) for at in range(0, len(line), 48))  # as a radio cuts it
    heard = struct.unpack(f"<{len(out) // 2}h", out)[1200:-240]
    assert 7000 < max(heard) < 11000
    crossings = sum((a < 0) != (b < 0) for a, b in zip(heard, heard[1:]))
    assert abs(crossings / 2 / (len(heard) / Msbc.RATE) - 1000) < 25
