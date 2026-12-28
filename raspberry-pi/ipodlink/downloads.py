# SPDX-License-Identifier: GPL-3.0-only
"""Songs of a music server kept on the Raspberry Pi, for when there is no
network. A song that is here plays from here, whichever list it is chosen in.

Songs of Spotify are not among them: Spotify keeps downloads to its own apps,
and Soloist has none."""

import asyncio
import hashlib
import json
import logging
import os
import shutil
import time
from pathlib import Path

from .language import Text as T
from .model import Art, HeadedNode, Node, Problem, Row, StaticNode, Track, length
from .protocol_ids import Look, Result, RowKind, RowMark
from .stream import CHUNK, Gone, Source

log = logging.getLogger("ipodlink.downloads")
SPARE = 1 << 30  # bytes the disk keeps free
AGAIN_S = (5, 15, 60, 300)  # between two tries, while a server is away
OWN = "downloads/"  # begins the keys of the lists here
KEPT = ("title", "artist", "album", "duration_ms", "quality", "suffix")


class FileSource(Source):
    def __init__(self, path):
        self.path = path

    async def open(self, start):
        file = await asyncio.to_thread(open, self.path, "rb")
        size = os.fstat(file.fileno()).st_size
        file.seek(start)

        async def body():
            try:
                while chunk := await asyncio.to_thread(file.read, 4 * CHUNK):
                    yield chunk
            finally:
                file.close()

        return size, body()


class Downloads:
    def __init__(self, directory, servers):
        self.directory, self.servers = Path(directory), servers
        self.directory.mkdir(parents=True, exist_ok=True)
        self.index = self.directory / "songs.json"
        try:
            kept = json.loads(self.index.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            kept = {}
        self.songs = kept.get("songs", {})  # by the key of a track; "size" is there once the file is
        self.lists = kept.get("lists", {})  # albums and playlists, by the key of their node
        for key, song in self.songs.items():
            if "size" in song and not self._whole(key):
                del song["size"]  # the power went, or somebody cleaned up: it comes again
        self.task = None
        self.done = self.asked = 0  # of the songs that were asked for together
        self.on_change = lambda: None
        self.on_problem = lambda text: None

    # What is here

    def _file(self, key, suffix=""):
        return self.directory / (hashlib.sha256(key.encode()).hexdigest()[:32] + suffix)

    def _whole(self, key):
        try:
            return self._file(key).stat().st_size == self.songs[key]["size"]
        except OSError:
            return False

    def has(self, key):
        return "size" in self.songs.get(key, ())

    def source(self, track):
        """Where the player gets a track from."""
        return FileSource(self._file(track.key)) if self.has(track.key) and self._whole(track.key) else track.source

    def mark(self, item):
        """What the menu of a row offers."""
        key = getattr(item, "key", "").removeprefix(OWN)
        if key in self.songs or key in self.lists:
            return RowMark.DOWNLOADED
        if key.startswith("mornye/") and (getattr(item, "downloadable", False) or getattr(item, "source", None)):
            return RowMark.DOWNLOADABLE
        return 0

    @property
    def count(self):
        return sum("size" in song for song in self.songs.values())

    @property
    def bytes(self):
        return sum(song.get("size", 0) for song in self.songs.values())

    def _save(self):
        new = self.index.with_suffix(".new")
        new.write_text(json.dumps({"songs": self.songs, "lists": self.lists}, ensure_ascii=False, indent=1),
                       encoding="utf-8")
        os.replace(new, self.index)

    # Asking for songs, and removing them

    async def add(self, item):
        """A song, or all those of an album or a playlist. What to tell."""
        if self.mark(item) != RowMark.DOWNLOADABLE:
            raise Problem(Result.UNSUPPORTED, "")
        if not isinstance(item, Node):
            self._want([item])
            return T("Downloading %s.", item.title)
        tracks = [row.item for row in await item.everything() if row.kind == RowKind.TRACK]
        if not tracks:
            raise Problem(Result.NOT_FOUND, T("There are no songs in it."))
        art = next((track.art.key for track in tracks if track.art), "")
        self.lists[item.key] = {"title": str(item.title), "songs": [track.key for track in tracks], "art": art,
                                "album": item.look == Look.TITLES}
        self._want(tracks)
        return T("Downloading 1 song.") if len(tracks) == 1 else T("Downloading %s songs.", len(tracks))

    def _want(self, tracks):
        new = 0
        for track in tracks:
            if track.source is None or track.key in self.songs:
                continue
            song = {name: getattr(track, name) for name in KEPT}
            self.songs[track.key] = song | {"art": track.art.key if track.art else "", "asked": time.time(),
                                            "bytes": getattr(track.source, "size", None)}
            new += 1
        self.asked = self.asked + new if self.task else new
        self._save()
        self.on_change()
        self.begin()

    def remove(self, key):
        """A song, or a list with the songs that no other list has."""
        key = key.removeprefix(OWN)
        gone = [key]
        if key in self.lists:
            gone = self.lists.pop(key)["songs"]
            gone = [song for song in gone if not any(song in other["songs"] for other in self.lists.values())]
        else:
            for kept in self.lists.values():
                kept["songs"] = [song for song in kept["songs"] if song != key]
            self.lists = {name: kept for name, kept in self.lists.items() if kept["songs"]}
        for song in gone:
            if self.songs.pop(song, None):
                self._file(song).unlink(missing_ok=True)
                self._file(song, ".part").unlink(missing_ok=True)
        used = {self._file(song["art"], ".cover") for song in self.songs.values()}
        for cover in self.directory.glob("*.cover"):
            if cover not in used:
                cover.unlink()
        self._save()
        self.on_change()

    def clear(self):
        self.stop()
        shutil.rmtree(self.directory, ignore_errors=True)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.songs, self.lists = {}, {}
        self._save()
        self.on_change()

    # Fetching

    def _next(self):
        waiting = [(song["asked"], key) for key, song in self.songs.items() if "size" not in song]
        return min(waiting)[1] if waiting else None

    def begin(self):
        """Goes on with what is still to come, also after a restart."""
        if not self.task and self._next():
            self.done = 0
            self.asked = sum("size" not in song for song in self.songs.values())
            self.task = asyncio.ensure_future(self._work())

    def stop(self):
        if self.task:
            self.task.cancel()
            self.task = None

    async def _work(self):
        failed = 0
        while key := self._next():
            title = self.songs[key]["title"]
            if shutil.disk_usage(self.directory).free < SPARE:
                self.on_problem(T("The Raspberry Pi has no room for more songs."))
                break
            try:
                await self._fetch(key)
                self.done, failed = self.done + 1, 0
                self.on_change()
            except Exception as error:
                if key not in self.songs:
                    continue  # it was removed while it came
                log.info("a download waits: %s %s", type(error).__name__, error)
                if isinstance(error, Gone) or isinstance(error, Problem) and error.code == Result.NOT_FOUND:
                    self.remove(key)
                    self.on_problem(T("%s could not be downloaded.", title))
                    continue
                if failed == len(AGAIN_S):  # this one waits longest: the others get their turn
                    self.songs[key]["asked"] = time.time()
                failed = min(failed + 1, len(AGAIN_S))
                await asyncio.sleep(AGAIN_S[failed - 1])
        self.task = None
        self.on_change()

    async def _fetch(self, key):
        song = self.songs[key]
        size, body = await self.servers.source_of(key, song.get("bytes")).open(0)
        part, got = self._file(key, ".part"), 0
        with open(part, "wb") as file:
            async for chunk in body:
                await asyncio.to_thread(file.write, chunk)
                got += len(chunk)
        if not got or size is not None and got != size:
            raise ConnectionError(f"{got} of {size} bytes")
        await self._fetch_art(song["art"])
        if self.songs.get(key) is not song:
            part.unlink(missing_ok=True)
            raise ConnectionError("removed")
        os.replace(part, self._file(key))
        song["size"] = got
        self._save()

    async def _fetch_art(self, art):
        path = self._file(art, ".cover")
        if not art or path.exists():
            return
        try:
            if data := await self.servers.picture_of(art):
                await asyncio.to_thread(path.write_bytes, data)
        except Exception as error:  # a song without its cover is still a song
            log.info("no cover: %s", error)

    # The lists

    def _art(self, key):
        path = self._file(key, ".cover")
        if not key or not path.exists():
            return None

        async def load():
            return await asyncio.to_thread(path.read_bytes)

        return Art(key, load)

    def track(self, key):
        song = self.songs[key]
        return Track(key, song["title"], song["artist"], song["album"], song["duration_ms"],
                     self._art(song["art"]), song["quality"], FileSource(self._file(key)), song["suffix"])

    def _rows(self, keys, detail):
        tracks = [self.track(key) for key in keys if self.has(key)]
        return [Row(RowKind.TRACK, track.title, detail(track), track, track.art) for track in tracks]

    def _all(self):
        keys = sorted(self.songs, key=lambda key: self.songs[key]["title"].casefold())
        return self._rows(keys, lambda track: track.artist)

    def _list(self, key):
        kept = self.lists[key]

        def rows():
            return self._rows(self.lists.get(key, kept)["songs"], lambda track: (
                length(track.duration_ms) if kept["album"] else track.artist))

        node = StaticNode(OWN + key, kept["title"], rows, Look.TITLES if kept["album"] else Look.SONGS)
        node.plain = Look.TITLES if kept["album"] else Look.LINES
        return node

    def _lists(self):
        rows = []
        for key, kept in sorted(self.lists.items(), key=lambda entry: entry[1]["title"].casefold()):
            here = [song for song in kept["songs"] if self.has(song)]
            if here:
                detail = self.songs[here[0]]["artist"] if kept["album"] else self._count(len(here))
                rows.append(Row(RowKind.NODE, kept["title"], detail, self._list(key), self._art(kept["art"])))
        return rows

    def node(self):
        songs = StaticNode(OWN + "songs", T("Songs"), self._all, Look.SONGS)
        songs.plain = Look.LINES
        lists = StaticNode("downloads", T("Downloads"), self._lists, Look.COVERS)
        return Kept(self, Row(RowKind.NODE, T("All Songs"), self._count(self.count), songs), lists)

    @staticmethod
    def _count(songs):
        return T("1 Song") if songs == 1 else T("%s Songs", songs)

    def summary(self):
        """For the row that leads here."""
        if self.task:
            return T("Downloading %s of %s", min(self.done + 1, self.asked), self.asked)
        return self._count(self.count)

    def size(self):
        return f"{self.bytes / 1e9:.1f} GB" if self.bytes >= 1e9 else f"{self.bytes / 1e6:.0f} MB"


class Kept(HeadedNode):
    def __init__(self, downloads, head, lists):
        super().__init__(head, lists)
        self.key, self.downloads = lists.key, downloads

    async def rows(self, offset, count):
        return await super().rows(offset, count) if self.downloads.count else (0, [])
