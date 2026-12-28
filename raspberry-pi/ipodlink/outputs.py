# SPDX-License-Identifier: GPL-3.0-only
"""Where the sound goes: the iPod's own jack, Bluetooth headphones or a USB
sound card. As a phone does it: what connects gets the sound, what goes takes
the music along into a pause, and the listener may choose another one."""

import asyncio
import logging
import time
from dataclasses import dataclass

from .bluetooth import HANDS_FREE
from .protocol_ids import Output
from .sound import is_ipod

log = logging.getLogger("ipodlink.outputs")
SETTLE_S = 15  # after the start: what comes then was there before
VOLUMES = {Output.BLUETOOTH: 50, Output.USB: 35}


@dataclass(frozen=True)
class Place:
    kind: int
    key: str
    name: str
    where: str = ""  # an address, or PipeWire's name for a sound card


IPOD = Place(Output.IPOD, "ipod", "iPod")


class Outputs:
    def __init__(self, sound, bluetooth, link, vault):
        self.sound, self.bluetooth, self.link, self.vault = sound, bluetooth, link, vault
        self.current, self.wanted = IPOD, IPOD
        self.known, self.cards, self.volumes = {}, {}, {}
        self.microphones = {}  # on USB: PipeWire's number of the card, and its name
        self.speaks_by = None  # the headphones that are in their mode for calls
        self.jack = None  # whether a plug is in the iPod's; None until it tells
        self.begin = time.monotonic()
        self.turn = asyncio.Lock()
        self.turned_at = 0.0
        self.on_change = lambda: None
        self.on_new = lambda: None  # something was connected, and gets the sound
        self.hush = None  # a coroutine: what plays pauses
        self.spawn = asyncio.ensure_future

    def places(self):
        """The iPod first, then the others by name."""
        found = [IPOD]
        if self.bluetooth.available:
            found += [Place(Output.BLUETOOTH, f"bluetooth/{d.address}", d.name, d.address)
                      for d in self.bluetooth.devices() if d.connected and self.bluetooth.is_audio(d.address)]
        found += [Place(Output.USB, f"usb/{node}", name, node) for node, name in sorted(self.cards.items())]
        return found

    async def look_at_cards(self):
        self.cards, self.microphones = await self.sound.cards(), await self.sound.microphones()
        await self.look()

    async def look(self):
        """Something connected or went."""
        now = {p.key: p for p in self.places()}
        new = [p for key, p in now.items() if key not in self.known and p is not IPOD]
        same = now.keys() == self.known.keys()
        self.known = now
        if self.current.key not in now:
            await self._gone()
        if new:
            self._take(new)
        if not same:
            self.on_change()

    def _take(self, new):
        """The last to come, and just after a start the one that had it last."""
        last = self.vault.get("output")
        if time.monotonic() - self.begin < SETTLE_S and last:
            new = [p for p in new if p.key == last]
        if new:
            self.on_new()
            self.spawn(self.use(new[-1]))

    async def _gone(self):
        """As headphones pulled from the jack: the music stops."""
        log.info("%s has gone", self.current.name)
        self.current = self.wanted = IPOD
        try:
            if self.hush:
                await self.hush()
        finally:
            self.link.listen(None)
            self.sound.at_ipod()
            self.on_change()  # at once: the iPod's own song pauses too
            self.spawn(self.use(IPOD, chosen=False))

    async def use(self, place, chosen=True):
        """True once `place` has the sound. For as long as it is there and
        nothing else is wanted: PipeWire may need a while to see it, and some
        headphones connect for calls alone until they are asked for sound."""
        self.wanted = place
        async with self.turn:
            while self.wanted is place and (place is IPOD or place.key in self.known):
                if await self._try(place):
                    self.current = place
                    if chosen:
                        self.vault.set("output", place.key)
                    log.info("the sound goes to %s", place.name)
                    self.on_change()
                    return True
                if place is IPOD:
                    return False  # it is not on the cable
                log.info("no sound from %s yet", place.name)
                if place.kind == Output.BLUETOOTH:
                    await self.bluetooth.connect_sound(place.where)
        return False

    async def _try(self, place):
        """By way of the iPod, when it sends back what it plays."""
        self.link.listen(None)
        if place is IPOD:
            self.sound.at_ipod()
            return await self.sound.use_ipod()
        self.sound.volume = self.volumes.get(place.key, VOLUMES[place.kind])
        use = self.sound.use_bluetooth if place.kind == Output.BLUETOOTH else self.sound.use_card
        done = await use(place.where, place.name, self.link.gives_sound)
        if done and self.sound.back:
            self.link.listen(self.sound.back.take)
        if done and place.kind == Output.BLUETOOTH and self.bluetooth.scanning:
            await self.bluetooth.scan(False)  # a search and music share one radio
        return done

    async def again(self):
        """The iPod is new on the cable."""
        await self.use(self.current, chosen=False)

    def plug(self, there):
        """The iPod told of its own jack."""
        came, self.jack = self.jack is False and there, there
        if came:
            self.on_new()
        if came and self.current is not IPOD:
            self.spawn(self.use(IPOD))

    # Calls

    def _headsets(self):
        """Bluetooth headphones with a microphone, those that have the sound first."""
        found = [p for p in self.places() if p.kind == Output.BLUETOOTH
                 and self.bluetooth.offers(p.where, HANDS_FREE)]
        return sorted(found, key=lambda p: p.key != self.current.key)

    def has_microphone(self):
        return bool(self.microphones or self._headsets())

    async def for_a_call(self):
        """(output, microphone) as PipeWire names them. Who wears headphones with
        a microphone talks through them; others hear the call where the music
        was. The Raspberry Pi cannot reach a microphone at the iPod's own jack."""
        headsets = self._headsets()
        if headsets and (self.current.kind == Output.BLUETOOTH or not self.microphones):
            place = headsets[0]
            self.link.listen(None)
            if await self.sound.for_calls(place.where, True):
                self.speaks_by = place
                mark = place.where.replace(":", "_")
                microphone = await self.sound.name_of("Audio/Source", "bluez_input.", mark)
                speaker = await self.sound.name_of("Audio/Sink", "bluez_output.", mark)
                if microphone and speaker:
                    return (speaker if self.current.key == place.key else await self._speaker()), microphone
                await self.call_over()
        if self.microphones:
            return await self._speaker(), next(iter(self.microphones.values()))
        return None

    async def _speaker(self):
        if self.current.kind == Output.USB:
            return self.current.where
        return await self.sound.name_of("Audio/Sink", "", "", is_ipod)

    async def call_over(self):
        place, self.speaks_by = self.speaks_by, None
        if place:
            await self.sound.for_calls(place.where, False)
            if self.current.key == place.key and place.key in self.known:
                self.spawn(self.use(place, chosen=False))

    async def set_volume(self, percent):
        self.volumes[self.current.key] = max(0, min(100, percent))
        self.turned_at = time.monotonic()
        await self.sound.set_volume(self.volumes[self.current.key])

    def headphones_turned(self, percent):
        """By a button or a dial on the headphones themselves."""
        if self.current.kind != Output.BLUETOOTH or percent is None or time.monotonic() - self.turned_at < 2 \
                or abs(percent - self.sound.volume) < 2:
            return
        self.sound.volume = self.volumes[self.current.key] = percent
        self.on_change()
