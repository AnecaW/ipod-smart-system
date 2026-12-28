# SPDX-License-Identifier: GPL-3.0-only
"""Plays Mornye's tracks with mpv, the player Mornye uses on Linux too: every
format, gapless, and the next track opened before the current one ends. mpv
reports through its socket, so nothing here polls. It runs while there is
something to play and quits after a quiet minute, or two when it is paused."""

import asyncio
import itertools
import json
import logging
import os
import random
import time
from dataclasses import dataclass
from pathlib import Path

from .background import background
from .language import Text as T
from .model import Node, Row
from .protocol_ids import PlayState, Repeat, RowKind, Shuffle

log = logging.getLogger("ipodlink.player")
QUIET_S, PAUSED_S = 60, 120  # an open mpv keeps PipeWire awake too
RESTART_MS = 3000
START_S = 30  # the first start after the system's, from a slow card


@dataclass
class Position:
    ms: int = 0
    at: float = 0.0
    running: bool = False

    def now(self):
        return self.ms + int((time.monotonic() - self.at) * 1000) if self.running else self.ms


class Mpv:
    """mpv's JSON protocol on a Unix socket."""

    def __init__(self, path, options):
        self.path, self.options = path, options
        self.process = self.writer = None
        self.waiting, self.ids = {}, itertools.count(1)
        self.on_event = lambda event: None

    async def start(self):
        Path(self.path).unlink(missing_ok=True)
        self.process = await asyncio.create_subprocess_exec(
            "mpv", "--idle=yes", "--no-config", "--no-video", "--no-terminal",
            f"--input-ipc-server={self.path}", *self.options,
            stdin=asyncio.subprocess.DEVNULL)
        patience = time.monotonic() + START_S
        while not self.writer:
            try:
                reader, self.writer = await asyncio.open_unix_connection(self.path, limit=2**20)
            except (FileNotFoundError, ConnectionRefusedError):
                if self.process.returncode is not None or time.monotonic() > patience:
                    await self.stop()
                    raise RuntimeError("mpv does not answer") from None
                await asyncio.sleep(0.05)
        self.task = asyncio.create_task(self._read(reader))

    async def _read(self, reader):
        while line := await reader.readline():
            event = json.loads(line)
            if "request_id" in event and "event" not in event:
                future = self.waiting.pop(event["request_id"], None)
                if future and not future.done():
                    future.set_result(event)
            else:
                self.on_event(event)
        for future in self.waiting.values():
            future.cancel()
        self.on_event({"event": "gone"})

    async def command(self, *arguments):
        number = next(self.ids)
        future = self.waiting[number] = asyncio.get_running_loop().create_future()
        self.writer.write(json.dumps({"command": arguments, "request_id": number}).encode() + b"\n")
        answer = await asyncio.wait_for(future, 10)
        return answer.get("data")

    async def stop(self):
        if self.process and self.process.returncode is None:
            self.process.terminate()
            await self.process.wait()
        if self.writer:
            self.writer.close()


class QueueNode(Node):
    """The song that plays and those after it."""

    def __init__(self, player):
        super().__init__("queue", T("Up Next"))
        self.player = player

    async def rows(self, offset, count):
        queue, index = self.player.queue, self.player.index
        return len(queue) - index, [Row(RowKind.TRACK, t.title, t.artist, t, t.art)
                                    for t in queue[index + offset : index + offset + count]]


class Player:
    def __init__(self, proxy, runtime, options=()):
        self.proxy, self.runtime = proxy, Path(runtime)
        self.options = ["--ao=pipewire,alsa,null",
                        # Gapless while the format stays; "yes" would resample a
                        # 48 kHz song to the rate of the one before it.
                        "--gapless-audio=weak",
                        "--prefetch-playlist=yes", "--cache=yes", "--cache-pause-initial=no",
                        "--demuxer-max-bytes=24MiB", "--demuxer-max-back-bytes=8MiB",
                        "--audio-client-name=iPod Smart System", "--volume=100", *options]
        self.mpv = self.quiet = None
        self.lock = asyncio.Lock()
        self.queue, self.index = [], 0
        # mpv numbers what it loads. Its positions move when entries go; the
        # numbers do not, so an event always names the song it is about.
        self.current_id = self.next_id = None
        self.open_id = self.heard_id = None  # the file mpv has open, and the last that sounded
        self.next_index = 0
        self.shuffle, self.repeat = Shuffle.OFF, Repeat.OFF
        self.source_of = lambda track: track.source  # or the copy that is kept here
        self.unshuffled = None
        self.chosen = None, 0  # the song `play` was given, and with how many
        self.paused = self.buffering = False
        self.playing = False  # a file is open
        self.position, self.duration_ms = Position(), 0
        self.errors = 0
        self.on_change = lambda track_changed: None
        self.on_error = lambda text: None
        self.on_started = self.on_finished = lambda track: None
        self.started_at = self.first_sound_ms = 0

    @property
    def track(self):
        return self.queue[self.index] if self.queue else None

    @property
    def state(self):
        if not self.queue:
            return PlayState.STOPPED
        if self.paused:
            return PlayState.PAUSED
        return PlayState.PLAYING if self.playing and not self.buffering else PlayState.BUFFERING

    # The queue

    async def play(self, tracks, index, shuffle=None, repeat=None):
        async with self.lock:
            if shuffle is not None:
                self.shuffle, self.repeat = Shuffle(shuffle), Repeat(repeat)
            self.queue, self.index, self.unshuffled = list(tracks), index, None
            self.chosen = self.track, len(self.queue)
            if self.shuffle:
                self._shuffle()
            self.errors = 0
            await self._load()

    async def fill(self, chosen, tracks, place):
        """The whole list, of which `play` had only what was at hand around the
        song that was chosen. What plays goes on."""
        async with self.lock:
            if self.chosen[0] is not chosen or self.chosen[1] != len(self.queue):
                return  # something else plays by now, or songs were added
            await self._drop_next()
            near, current = self.unshuffled or self.queue, self.track
            first = place - next(i for i, t in enumerate(near) if t is chosen)
            tracks[first : first + len(near)] = near
            if self.shuffle == Shuffle.SONGS:
                heard = self.queue[: self.index + 1]
                known = {id(t) for t in heard}
                others = [t for t in tracks if id(t) not in known]
                random.shuffle(others)
                self.queue, self.unshuffled = heard + others, tracks
            else:
                self.queue, self.unshuffled = tracks, None
                self.index = next(i for i, t in enumerate(tracks) if t is current)
                if self.shuffle:
                    self._shuffle()
            if self.mpv:
                await self._append_next()
        self.on_change(True)

    def queue_node(self):
        return QueueNode(self)

    async def jump(self, track):
        """To a song that comes later."""
        place = next((i for i in range(self.index, len(self.queue)) if self.queue[i] is track), None)
        if place is not None:
            await self.go(place)

    def _shuffle(self):
        """As the iPod does it: the other songs in any order behind this one,
        or whole albums, each in its own order, starting with this one's."""
        self.unshuffled = list(self.queue)
        current = self.track
        if self.shuffle == Shuffle.ALBUMS:
            albums = {}
            for track in self.queue:
                albums.setdefault(track.album, []).append(track)
            first = albums.pop(current.album)
            others = list(albums.values())
            random.shuffle(others)
            self.queue = [track for album in (first, *others) for track in album]
            self.index = next(i for i, track in enumerate(first) if track is current)
        else:
            self.queue.pop(self.index)
            random.shuffle(self.queue)
            self.queue.insert(0, current)
            self.index = 0

    def _where(self, track):
        """A copy that is kept here has its own name: it may be another file
        than the one a server sends, and the proxy keeps the head of either."""
        source = self.source_of(track)
        return (track.key if source is track.source else f"{track.key}/kept"), source

    def _url(self, track):
        return self.proxy.url(*self._where(track))

    async def _load(self, at=0):
        """Starts the current track, with the rest of the queue behind it."""
        await self._need()
        await self.mpv.command("set_property", "start", f"{at / 1000:.3f}" if at else "none")
        self.started_at, self.first_sound_ms = time.monotonic(), 0
        self.playing, self.paused = False, False
        self.position, self.duration_ms = Position(at), self.track.duration_ms
        self.on_change(True)
        await self.mpv.command("set_property", "pause", False)
        self.current_id = self.next_id = None
        self.current_id = await self._loadfile(self.track, "replace")
        if self.heard_id == self.current_id:
            self._begun()  # sooner than mpv's answer was read
        await self._append_next()

    async def _loadfile(self, track, how):
        answer = await self.mpv.command("loadfile", self._url(track), how)
        return (answer or {}).get("playlist_entry_id")

    async def _append_next(self):
        """Keeps one track ahead in mpv: enough for gapless, and a changed
        queue has little to undo."""
        await self._drop_next()
        following = self._after(self.index, automatic=True)
        if following is not None:
            self.next_index = following
            self.next_id = await self._loadfile(self.queue[following], "append")
        for place in (self._after(self.index), self.index - 1):
            if place is not None and 0 <= place < len(self.queue) and place != self.index:
                self.proxy.prefetch(*self._where(self.queue[place]))

    async def _drop_next(self):
        if self.next_id is None:
            return
        dropped, self.next_id = self.next_id, None
        entries = await self.mpv.command("get_property", "playlist") or []
        place = next((i for i, e in enumerate(entries) if e.get("id") == dropped), None)
        if place is not None and not entries[place].get("current"):
            await self.mpv.command("playlist-remove", place)

    def _after(self, index, automatic=False):
        if automatic and self.repeat == Repeat.ONE:
            return index
        if index + 1 < len(self.queue):
            return index + 1
        return 0 if self.repeat == Repeat.ALL and self.queue else None

    async def _changed_queue(self):
        """The track after the current one may be another now."""
        if self.mpv and self.queue:
            await self._append_next()
        self.on_change(False)

    async def add(self, track, next_up):
        async with self.lock:
            if not self.queue:
                self.queue, self.index = [track], 0
                await self._load()
                return
            self.queue.insert(self.index + 1 if next_up else len(self.queue), track)
            await self._changed_queue()

    async def set_mode(self, shuffle, repeat):
        async with self.lock:
            changed = shuffle != self.shuffle
            self.shuffle, self.repeat = Shuffle(shuffle), Repeat(repeat)
            if changed and self.queue:
                if self.unshuffled:
                    current = self.track
                    self.queue, self.unshuffled = self.unshuffled, None
                    self.index = next((i for i, t in enumerate(self.queue) if t is current), 0)
                if self.shuffle:
                    self._shuffle()
            await self._changed_queue()

    async def go(self, index, at=0):
        async with self.lock:
            if 0 <= index < len(self.queue):
                self.index = index
                await self._load(at)

    async def next(self):
        place = self._after(self.index)
        if place is None:
            await self.stop()
        else:
            await self.go(place)

    async def previous(self):
        if self.position.now() > RESTART_MS or self.index == 0:
            await self.seek(0)
        else:
            await self.go(self.index - 1)

    async def pause(self, paused):
        async with self.lock:  # a song that is being started has mpv by then
            if self.queue and self.mpv:
                await self.mpv.command("set_property", "pause", paused)
            elif self.queue and paused:
                self.paused = True
                self.on_change(False)
            elif self.queue:  # it quit during a long pause
                await self._load(self.position.now())

    async def toggle(self):
        await self.pause(not self.paused)

    async def seek(self, ms):
        if self.mpv and self.queue:
            await self.mpv.command("seek", ms / 1000, "absolute")

    async def stop(self):
        async with self.lock:
            self.queue, self.index, self.playing, self.paused = [], 0, False, False
            self.position, self.current_id, self.next_id = Position(), None, None
            if self.mpv:
                await self.mpv.command("stop")
            self.on_change(True)

    async def warm(self):
        """The listener opened a library: a song is likely next, and mpv's
        start is most of the wait for the first one."""
        if not self.mpv:
            async with self.lock:
                await self._need()
            self._go_quiet()

    # mpv

    async def _need(self):
        if self.quiet:
            self.quiet.cancel()
            self.quiet = None
        if self.mpv:
            return
        mpv = Mpv(str(self.runtime / f"mpv-{os.getpid()}.sock"), self.options)
        mpv.on_event = self._event
        begin = time.monotonic()
        await mpv.start()
        log.info("mpv is there after %.1f s", time.monotonic() - begin)
        self.mpv = mpv
        # Each mpv numbers its files from one: the last one's say nothing here.
        self.current_id = self.next_id = self.open_id = self.heard_id = None
        for number, name in enumerate(("pause", "paused-for-cache", "duration", "idle-active"), 1):
            await mpv.command("observe_property", number, name)

    async def close(self):
        if self.quiet:
            self.quiet.cancel()
        if self.mpv:
            # A song that is paused is not open any more. The next mpv begins
            # idle, which would else be taken for the end of the queue.
            mpv, self.mpv, self.playing = self.mpv, None, False
            await mpv.stop()

    def _event(self, event):
        kind = event.get("event")
        if kind == "property-change":
            self._property(event["name"], event.get("data"))
        elif kind == "start-file":
            self.open_id = event.get("playlist_entry_id")
            if self.next_id is not None and event.get("playlist_entry_id") == self.next_id:
                self._went_on()
        elif kind == "playback-restart":
            # It may still be about a song that Next has just passed over.
            self.heard_id = self.open_id
            if self.open_id == self.current_id:
                self._begun()
        elif kind == "end-file" and event.get("reason") == "error" and \
                event.get("playlist_entry_id") == self.current_id:
            self.errors += 1
            title = self.track.title if self.track else ""
            log.warning("cannot play %s: %s", title, event.get("file_error"))
            self.on_error(T("%s could not be played.", title))
            if self.errors >= 3:
                background(self.stop())
        elif kind == "gone" and self.mpv:
            log.warning("mpv ended")
            self.mpv, self.playing = None, False
            self.position = Position(self.position.now())
            self.on_change(False)
            if self.queue and not self.paused:
                background(self._revive())

    def _begun(self):
        """The current song sounds, for the first time or after a seek."""
        if not self.playing and self.track:
            self.playing = True
            self.errors = 0
            background(self._from_the_top())
            if not self.first_sound_ms:
                self.first_sound_ms = int((time.monotonic() - self.started_at) * 1000)
            self.on_started(self.track)
        self._anchor()

    async def _revive(self):
        """mpv failed during a song, which goes on where it was."""
        await asyncio.sleep(1)  # or this whole service is being stopped
        self.errors += 1
        if self.errors >= 3:
            await self.stop()
        elif self.queue and not self.mpv and not self.paused:
            await self.go(self.index, self.position.now())

    async def _from_the_top(self):
        """The place to start at was for one song only."""
        try:
            await self.mpv.command("set_property", "start", "none")
        except (AttributeError, asyncio.TimeoutError, asyncio.CancelledError, ConnectionError):
            pass

    def _property(self, name, value):
        if name == "pause":
            self.paused = bool(value)
            self._anchor()
            if self.paused:
                self._go_quiet()
        elif name == "paused-for-cache":
            self.buffering = bool(value)
            self._anchor()
        elif name == "duration" and value:
            self.duration_ms = int(value * 1000)
            self.on_change(False)
        elif name == "idle-active" and value and self.playing:
            self.on_finished(self.track)
            self.playing = False
            self.queue, self.index = [], 0
            self.on_change(True)
            self._go_quiet()

    def _went_on(self):
        """mpv began the next track by itself, without a gap."""
        self.on_finished(self.track)
        self.current_id, self.next_id = self.next_id, None
        self.index = self.next_index
        self.position = Position(0, time.monotonic(), True)
        self.duration_ms = self.track.duration_ms
        self.playing = False
        self.on_change(True)
        background(self._advance(self.current_id))

    async def _advance(self, entry):
        async with self.lock:
            if self.mpv and self.queue and self.current_id == entry:
                await self._append_next()

    def _anchor(self):
        background(self._read_position())

    async def _read_position(self):
        if not self.mpv:
            return
        try:
            seconds = await self.mpv.command("get_property", "time-pos")
        except (asyncio.TimeoutError, asyncio.CancelledError, ConnectionError):
            return
        if seconds is not None:  # else it is still being opened, perhaps far from its beginning
            self.position = Position(int(seconds * 1000), time.monotonic(),
                                     self.state == PlayState.PLAYING)
        if self.queue:  # an mpv that has just started has nothing to tell yet
            self.on_change(False)

    def _go_quiet(self):
        async def wait():
            await asyncio.sleep(QUIET_S if not self.queue else PAUSED_S)
            self.quiet = None
            await self.close()

        if self.quiet:
            self.quiet.cancel()
        self.quiet = asyncio.create_task(wait())
