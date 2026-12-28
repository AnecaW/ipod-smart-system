# SPDX-License-Identifier: GPL-3.0-only
"""Lists in the order the listener wants. A server gives a list in its own
order, and few can give another; so any other order asks for the whole list
once and is made here. The choice is kept for each list."""

import asyncio
import time
import unicodedata

from .language import Text as T
from .model import LONGEST, Node, Row
from .protocol_ids import Look, RowKind

KEEP_S = 600  # so long a sorted list is not asked for again
OWN = "own"  # the order the list comes in
NAMES = {"title": T("Title"), "artist": T("Artist"), "album": T("Album"), "added": T("Date Added"),
         "year": T("Year")}
NEWEST = {"added", "year"}  # these begin with the newest
ARTICLES = ("the ", "a ", "an ")


def spelled(text):
    """As Apple sorts: without accents, capitals and an article in front."""
    text = "".join(c for c in unicodedata.normalize("NFKD", str(text)) if not unicodedata.combining(c))
    text = text.casefold().strip()
    article = next((a for a in ARTICLES if text.startswith(a)), "")
    text = text[len(article):]
    return not text[:1].isalpha(), text  # digits and signs come last


def _key(order):
    def of(row):
        if order in NEWEST:
            return str(row.facts.get(order) or "")
        if order == "title":
            return spelled(row.title)
        artist = spelled(getattr(row.item, "artist", None) or row.detail)
        album = spelled(getattr(row.item, "album", None) or row.title)
        return (artist, album) if order == "artist" else (album, artist)

    return of


class Sorted(Node):
    """`node` in another order. `own` names the order it has by itself."""

    def __init__(self, node, orders, vault, own=T("Automatic")):
        super().__init__(node.key, node.title, node.look)
        self.node, self.orders, self.vault, self.own = node, (OWN, *orders), vault, own
        self.plain, self.cover_flow, self.sorter = node.plain, node.cover_flow, self
        self.downloadable = node.downloadable
        self.whole, self.read, self.order = None, 0, None
        self.lock = asyncio.Lock()

    @property
    def wish(self):
        """(order, whether it goes backwards)"""
        order, backwards = self.vault.get("sort", {}).get(self.key, (OWN, False))
        return (order, bool(backwards)) if order in self.orders else (OWN, False)

    def choose(self, order, backwards):
        kept = {k: v for k, v in self.vault.get("sort", {}).items() if k != self.key}
        if (order, backwards) != (OWN, False):
            kept[self.key] = [order, backwards]
        self.vault.set("sort", kept)

    @property
    def is_own(self):
        return self.wish == (OWN, False)

    @property
    def at_hand(self):
        return self.node.at_hand if self.is_own else LONGEST

    @property
    def total(self):
        return getattr(self.node, "total", None) if self.is_own else len(self.whole or ())

    async def _rows(self):
        async with self.lock:
            if self.whole is None or time.monotonic() - self.read > KEEP_S:
                rows = await self.node.everything()
                self.whole = [row for row in rows if row.kind != RowKind.HEADER]
                self.read, self.order = time.monotonic(), None
            if self.order is None or self.order[0] != self.wish:
                order, backwards = self.wish
                rows = self.whole if order == OWN else sorted(
                    self.whole, key=_key(order), reverse=order in NEWEST)
                self.order = self.wish, rows[::-1] if backwards else rows
            return self.order[1]

    async def rows(self, offset, count):
        if self.is_own:
            return await self.node.rows(offset, count)
        rows = await self._rows()
        return len(rows), rows[offset : offset + count]

    async def many(self, offset, count):
        if self.is_own:
            return await self.node.many(offset, count)
        return (await self.rows(offset, count))[1]

    def sort_node(self):
        return SortNode(self)


class SortNode(Node):
    """Two rows, as in Apple's Settings: by what, and which way."""

    def __init__(self, target):
        super().__init__(f"{target.key}/sort", T("Sort"), Look.VALUES)
        self.target = target

    def _way(self, order, backwards):
        if order == OWN:
            return T("Reversed") if backwards else T("Normal")
        if order in NEWEST:
            return T("Oldest First") if backwards else T("Newest First")
        return T("Z to A") if backwards else T("A to Z")

    async def rows(self, offset, count):
        order, backwards = self.target.wish
        orders = self.target.orders

        async def by():
            self.target.choose(orders[(orders.index(order) + 1) % len(orders)], False)

        async def way():
            self.target.choose(order, not backwards)

        name = self.target.own if order == OWN else NAMES[order]
        rows = [Row(RowKind.SETTING, T("Sort By"), name, by),
                Row(RowKind.SETTING, T("Order"), self._way(order, backwards), way)]
        return len(rows), rows[offset : offset + count]
