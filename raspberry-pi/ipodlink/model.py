# SPDX-License-Identifier: GPL-3.0-only
"""What the iPod browses. The Raspberry Pi names every list, row and picture
with a number; the iPod knows nothing else about them."""

import asyncio
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any

from . import protocol_ids as ids
from .protocol_ids import ListFlag, Look, Result, RowFlag, RowKind


class Problem(Exception):
    """A failure the listener sees: a result code and one plain sentence."""

    def __init__(self, code=Result.FAILED, text=""):
        super().__init__(text or code.name)
        self.code, self.text = code, text


@dataclass(frozen=True)
class Art:
    """A picture: `key` names it for the caches, `load` fetches its bytes."""

    key: str
    load: Any = field(compare=False, hash=False)


def length(ms):
    """How long a song is: 3:45, or 1:02:03."""
    minutes, seconds = divmod(ms // 1000, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{seconds:02}" if hours else f"{minutes}:{seconds:02}"


@dataclass
class Track:
    key: str  # stable, such as "server-id/song-id"
    title: str
    artist: str = ""
    album: str = ""
    duration_ms: int = 0
    art: Art | None = None
    quality: str = ""
    source: Any = None  # what the player's owner needs to play it
    suffix: str = ""
    album_node: Any = None  # makes the Node of its album, or of its artist
    artist_node: Any = None
    favourite: bool | None = None  # None: nobody knows, or it cannot be liked
    like: Any = None  # a coroutine function that takes a bool
    playlists: Any = None  # makes the Node of the playlists it can go to


@dataclass
class Row:
    kind: RowKind
    title: str
    detail: str = ""
    item: Any = None  # a Node, a Track, a callable or a plain number
    art: Art | None = None
    flags: int = 0
    facts: dict = field(default_factory=dict)  # what sorting.py goes by


LONGEST = 5000  # songs in a queue


class Node:
    """A list. `key` keeps its number stable while the listener moves around."""

    cover_flow = False
    look = Look.LINES  # which of Apple's own lists it looks like
    plain = None  # the same when the listener wants no covers in lists
    sorter = None  # the sorting.Sorted that gives its rows
    at_hand = LONGEST  # the rows around one that cost no wait
    downloadable = False  # its songs can be kept here together

    def __init__(self, key, title, look=None):
        self.key, self.title = key, title
        if look is not None:
            self.look = look

    async def rows(self, offset, count):
        """(total, rows): `total` may grow while the server has not said it."""
        raise NotImplementedError

    async def many(self, offset, count):
        """Rows for a queue rather than for the screen."""
        return (await self.rows(offset, count))[1]

    async def tracks_around(self, index, limit):
        """The tracks to queue when row `index` plays, and its place in them."""
        start = max(0, index - limit // 4)
        rows = await self.many(start, limit)
        tracks = [(start + i, r.item) for i, r in enumerate(rows)
                  if r.kind == RowKind.TRACK and not r.flags & RowFlag.UNAVAILABLE]
        place = next((i for i, (at, _) in enumerate(tracks) if at == index), 0)
        return [t for _, t in tracks], place

    async def everything(self):
        """All its rows, to put them in another order."""
        return (await self.rows(0, 1 << 30))[1]

    @property
    def flags(self):
        return ((ListFlag.COVER_FLOW if self.cover_flow else 0)
                | (ListFlag.SORTABLE if self.sorter else 0))


class StaticNode(Node):
    def __init__(self, key, title, rows, look=None, cover_flow=False):
        super().__init__(key, title, look)
        self._rows, self.cover_flow = rows, cover_flow

    async def rows(self, offset, count):
        rows = self._rows() if callable(self._rows) else self._rows
        return len(rows), rows[offset : offset + count]


class OnceNode(Node):
    """A list the server sends whole; read once while the node lives."""

    def __init__(self, key, title, fetch, look=None):
        super().__init__(key, title, look)
        self.fetch, self.loaded = fetch, None

    async def rows(self, offset, count):
        if self.loaded is None:
            self.loaded = await self.fetch()
        return len(self.loaded), self.loaded[offset : offset + count]


class HeadedNode(Node):
    """A list below one more row: Apple's lists begin with All Songs."""

    def __init__(self, head, node):
        super().__init__(f"{node.key}/headed", node.title, node.look)
        self.head, self.node = head, node
        self.plain, self.sorter = node.plain, node.sorter

    @property
    def flags(self):
        return super().flags | ListFlag.HEADED

    async def rows(self, offset, count):
        own = [self.head] if offset == 0 and count else []
        total, rows = await self.node.rows(max(0, offset - 1), count - len(own))
        return total + 1, own + rows


class PagedNode(Node):
    """Rows from a server that pages: fetched in larger blocks than the iPod
    asks for, and kept, so scrolling and going back cost no request."""

    block = 60
    blocks_kept = 12
    at_hand = 40
    most = 250  # in one request
    patience_s = 0.3  # so long the first rows wait for the length of the list

    def __init__(self, key, title, fetch, total=None, look=None, cover_flow=False):
        super().__init__(key, title, look)
        self.fetch, self.total, self.cover_flow = fetch, total, cover_flow
        self.cache = OrderedDict()
        self.counting = None

    async def _count(self):
        """Finds the end of a list whose length the server does not tell: at
        once when it is near, else by halves."""
        low, high = self.block, None  # row `low` - 1 is there, row `high` is not
        rows = await self.fetch(low, self.most)
        if len(rows) == self.most:
            low += self.most
            while high is None or high - low > self.most:
                at = 2 * low if high is None else (low + high) // 2
                if await self.fetch(at, 1):
                    low = at + 1
                else:
                    high = at
            rows = await self.fetch(low, self.most)
        self.total = low + len(rows)

    async def _block(self, n):
        if n in self.cache:
            self.cache.move_to_end(n)
            return self.cache[n]
        rows = await self.fetch(n * self.block, self.block)
        if self.total is None and len(rows) < self.block:
            self.total = n * self.block + len(rows)
        self.cache[n] = rows
        while len(self.cache) > self.blocks_kept:
            self.cache.popitem(last=False)
        return rows

    async def rows(self, offset, count):
        found, n = [], offset // self.block
        while len(found) < count:
            rows = await self._block(n)
            part = rows[offset - n * self.block :] if n == offset // self.block else rows
            found += part
            if len(rows) < self.block:
                break
            n += 1
        found = found[:count]
        if self.total is None and found:
            self.counting = self.counting or asyncio.ensure_future(self._count())
            await asyncio.wait({self.counting}, timeout=self.patience_s)
        if self.total is not None:
            return self.total, found
        known = max((k * self.block + len(v) for k, v in self.cache.items()), default=0)
        return known + self.block, found

    async def everything(self):
        """In requests as large as they may be, a few at a time."""
        found = {0: await self.fetch(0, self.most)}
        at = self.most
        while at < self.total if self.total is not None else len(found[at - self.most]) == self.most:
            if self.total is None:
                starts = [at]
            else:
                starts = range(at, min(self.total, at + 4 * self.most), self.most)
            parts = await asyncio.gather(*(self.fetch(start, self.most) for start in starts))
            found.update(zip(starts, parts))
            at = starts[-1] + self.most
        return [row for start in sorted(found) for row in found[start]]

    async def many(self, offset, count):
        if count <= self.at_hand:
            return await super().many(offset, count)
        found = []
        while len(found) < count:
            wanted = min(self.most, count - len(found))
            rows = await self.fetch(offset + len(found), wanted)
            found += rows
            if len(rows) < wanted:
                break
        return found


class Handles:
    """Numbers for objects, the same number for the same key."""

    def __init__(self, limit=6000):  # a page of the iPod holds 12, and it keeps few
        self.limit, self.next = limit, int(ids.Node.GIVEN)
        self.by_id, self.by_key = OrderedDict(), {}

    def put(self, key, value):
        number = self.by_key.get(key)
        if number is None:
            number, self.next = self.next, self.next + 1
            self.by_key[key] = number
        self.by_id[number] = (key, value)
        self.by_id.move_to_end(number)
        while len(self.by_id) > self.limit:
            _, (old, _) = self.by_id.popitem(last=False)
            self.by_key.pop(old, None)
        return number

    def get(self, number):
        entry = self.by_id.get(number)
        if entry is None:
            raise Problem(Result.NOT_FOUND, "")
        self.by_id.move_to_end(number)
        return entry[1]
