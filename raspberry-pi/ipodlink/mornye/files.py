# SPDX-License-Identifier: GPL-3.0-only
"""Folders of music on WebDAV and Windows shares. Mornye shows them as
folders too; tags would mean reading every file, so names come from the
file names and pictures from cover.jpg beside them."""

import asyncio
import base64
import re
from urllib.parse import quote, unquote
from xml.etree import ElementTree

import aiohttp
from yarl import URL

from ..model import Art, Node, Problem, Row, Track
from ..protocol_ids import Look, Result, RowKind, Service
from ..stream import CHUNK, Gone, Source
from .subsonic import STREAM, TIMEOUT

AUDIO = {"flac", "mp3", "m4a", "aac", "alac", "ogg", "opus", "wav", "aif", "aiff", "wv", "ape",
         "wma", "dsf"}
COVERS = ("cover.jpg", "folder.jpg", "front.jpg", "cover.png", "folder.png")


class WebDav:
    def __init__(self, address, user="", secret=""):
        self.root = URL(address if address.endswith("/") else address + "/")
        if not self.root.host:
            raise Problem(Result.NOT_FOUND, "The address is not complete.")
        headers = {}
        if user:
            sign_in = base64.b64encode(f"{user}:{secret}".encode()).decode()
            headers["Authorization"] = f"Basic {sign_in}"
        self.http = aiohttp.ClientSession(timeout=TIMEOUT, headers=headers)

    async def close(self):
        await self.http.close()

    def _url(self, path):
        return URL(str(self.root) + quote(path), encoded=True)

    async def list(self, path):
        """[(name, is_folder, size)] of a folder; `path` ends with "/" or is ""."""
        body = ('<?xml version="1.0"?><propfind xmlns="DAV:"><prop><resourcetype/>'
                "<getcontentlength/></prop></propfind>")
        async with self.http.request("PROPFIND", self._url(path), data=body,
                                     headers={"Depth": "1"}, allow_redirects=False) as r:
            if r.status in (401, 403):
                raise Problem(Result.BAD_SECRET, "Check the user name and password.")
            if r.status != 207:
                raise Problem(Result.NOT_FOUND, "There is no WebDAV folder at that address.")
            tree = ElementTree.fromstring(await r.read())
        here = unquote(self._url(path).raw_path).rstrip("/")
        found = []
        for entry in tree.iter("{DAV:}response"):
            href = unquote(URL(entry.findtext("{DAV:}href", ""), encoded=True).raw_path)
            if href.rstrip("/") == here or not href.startswith(here):
                continue
            folder = entry.find(".//{DAV:}collection") is not None
            size = entry.findtext(".//{DAV:}getcontentlength")
            found.append((href.rstrip("/").rsplit("/", 1)[1], folder, int(size or 0)))
        return found

    async def read(self, path):
        async with self.http.get(self._url(path)) as r:
            return await r.read() if r.status == 200 else None

    def source(self, path, size):
        return HttpSource(self.http, self._url(path), size)


class HttpSource(Source):
    def __init__(self, http, url, size):
        self.http, self.url, self.size = http, url, size

    async def open(self, start):
        headers = {"Range": f"bytes={start}-"} if start else {}
        r = await self.http.get(self.url, headers=headers, timeout=STREAM)
        if r.status in (401, 403, 404, 410):
            r.close()
            raise Gone()
        if r.status != (206 if start else 200):
            r.close()
            raise ConnectionError(f"server returned {r.status}")

        async def body():
            try:
                async for chunk in r.content.iter_chunked(CHUNK):
                    yield chunk
            finally:
                r.close()

        size = self.size or (r.content_length + start if r.content_length else None)
        return size, body()


class Smb:
    """A share through libsmbclient. Its context is not made for threads, so
    one worker thread owns it."""

    def __init__(self, address, user="", secret=""):
        from concurrent.futures import ThreadPoolExecutor

        match = re.match(r"smb://([^/]+)/(.+?)/*$", address)
        if not match:
            raise Problem(Result.NOT_FOUND, "Write the address as smb://server/share.")
        self.root = f"smb://{match[1]}/{match[2]}/"
        self.user, self.secret, self.context = user, secret, None
        self.worker = ThreadPoolExecutor(1, "smb")

    async def close(self):
        self.worker.shutdown(wait=False)

    async def _run(self, work, *arguments):
        import smbc

        def call():
            if self.context is None:
                self.context = smbc.Context(
                    auth_fn=lambda *_: ("", self.user or "guest", self.secret))
                self.context.optionNoAutoAnonymousLogin = bool(self.user)
                self.context.timeout = 10000
            return work(self.context, *arguments)

        try:
            return await asyncio.get_running_loop().run_in_executor(self.worker, call)
        except smbc.PermissionError as error:
            raise Problem(Result.BAD_SECRET, "Check the user name and password.") from error
        except smbc.NoEntryError as error:
            raise Problem(Result.NOT_FOUND, "There is no such share or folder.") from error
        except (smbc.TimedOutError, smbc.ConnectionRefusedError) as error:
            raise ConnectionError(str(error)) from error

    async def list(self, path):
        def work(context):
            folder = self.root + quote(path.rstrip("/"))
            found = []
            for entry in context.opendir(folder.rstrip("/")).getdents():
                if entry.name in (".", "..") or entry.smbc_type not in (7, 8):
                    continue
                is_folder, size = entry.smbc_type == 7, 0
                if not is_folder and entry.name.rsplit(".", 1)[-1].lower() in AUDIO:
                    size = context.stat(self.root + quote(path + entry.name))[6]
                found.append((entry.name, is_folder, size))
            return found

        return await self._run(work)

    async def read(self, path):
        def work(context):
            file = context.open(self.root + quote(path))
            try:
                return file.read(12 * 1024 * 1024)
            finally:
                file.close()

        return await self._run(work)

    def source(self, path, size):
        return SmbSource(self, path, size)


class SmbSource(Source):
    def __init__(self, share, path, size):
        self.share, self.path, self.size = share, path, size

    async def open(self, start):
        def begin(context):
            file = context.open(self.share.root + quote(self.path))
            if start:
                file.lseek(start, 0)
            return file

        try:
            file = await self.share._run(begin)
        except Problem as error:
            raise Gone() from error

        async def body():
            try:
                while chunk := await self.share._run(lambda _: file.read(4 * CHUNK)):
                    yield chunk
            finally:
                await self.share._run(lambda _: file.close())

        return self.size, body()


class FolderNode(Node):
    look = Look.ICONS
    downloadable = True

    def __init__(self, library, path, title):
        super().__init__(library._key("folder", path), title)
        self.library, self.path, self.loaded = library, path, None

    async def rows(self, offset, count):
        if self.loaded is None:
            self.loaded = await self._load()
        return len(self.loaded), self.loaded[offset : offset + count]

    async def _load(self):
        library, path = self.library, self.path
        entries = await library.client.list(path)
        names = {name.lower(): name for name, folder, _ in entries if not folder}
        cover = next((names[c] for c in COVERS if c in names), None)
        art = cover and Art(library._key("cover", path + cover),
                            lambda: library.client.read(path + cover))
        order = {"key": lambda e: [int(p) if p.isdigit() else p.lower()
                                   for p in re.split(r"(\d+)", e[0])]}
        rows = [Row(RowKind.NODE, name, "", FolderNode(library, f"{path}{name}/", name))
                for name, folder, _ in sorted((e for e in entries if e[1]), **order)
                if not name.startswith(".")]
        for name, _, size in sorted((e for e in entries if not e[1]), **order):
            stem, _, suffix = name.rpartition(".")
            if suffix.lower() not in AUDIO or name.startswith("."):
                continue
            title = re.sub(r"^\d{1,3}([-.]\d{1,3})?[\s._-]+(?=\D)", "", stem) or stem
            track = Track(library._key("file", path + name), title, "", self.title, 0, art or None,
                          suffix.upper(), library.client.source(path + name, size), suffix)
            rows.append(Row(RowKind.TRACK, title, suffix.upper(), track, art or None))
        return rows


class FileLibrary:
    service = Service.MORNYE

    def __init__(self, server_id, name, client):
        self.id, self.name, self.client = server_id, name, client

    def _key(self, *parts):
        return "/".join(("mornye", self.id, *parts))

    def root(self):
        return FolderNode(self, "", self.name)

    def search_node(self, query):
        raise Problem(Result.UNSUPPORTED, "Folders have no search.")
