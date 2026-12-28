# SPDX-License-Identifier: GPL-3.0-only
"""The loopback proxy between the player and the music servers, after
Mornye's own: the player sees http://127.0.0.1/<token>/<number> and never an
address, a password or a certificate. On the way it

- keeps the first part of the next tracks, so a skip starts from memory,
- carries on where a broken download stopped, so a drop in the Wi-Fi is
  covered by the player's buffer."""

import asyncio
import logging
import re
import secrets
from collections import OrderedDict

from aiohttp import web

log = logging.getLogger("ipodlink.stream")
CHUNK = 64 * 1024
HEAD = 768 * 1024
HEADS = 4
RETRIES = 8


class Gone(Exception):
    """The server says that the track is not there or not allowed."""


class Source:
    """Bytes of one track. `open(start)` yields (size or None, async iterator)."""

    content_type = "application/octet-stream"

    async def open(self, start):
        raise NotImplementedError


class Proxy:
    def __init__(self):
        self.token = secrets.token_urlsafe(24)
        self.sources = OrderedDict()
        self.heads = OrderedDict()
        self.running = {}
        self.port = 0
        self.resumed = 0

    async def start(self):
        app = web.Application()
        app.router.add_get("/{token}/{number}", self._serve)
        self.runner = web.AppRunner(app, access_log=None)
        await self.runner.setup()
        site = web.TCPSite(self.runner, "127.0.0.1", 0)
        await site.start()
        self.port = site._server.sockets[0].getsockname()[1]

    async def stop(self):
        for task in self.running.values():
            task.cancel()
        await self.runner.cleanup()

    def url(self, key, source):
        number = secrets.token_hex(8)
        for old, (known, _) in self.sources.items():
            if known == key:
                number = old
        self.sources[number] = key, source
        self.sources.move_to_end(number)
        while len(self.sources) > 1000:
            self.sources.popitem(last=False)
        return f"http://127.0.0.1:{self.port}/{self.token}/{number}"

    def prefetch(self, key, source):
        """Fetches the head of a track that may play next."""
        if key in self.heads or key in self.running:
            return
        task = asyncio.create_task(self._head(key, source))
        self.running[key] = task
        task.add_done_callback(lambda _: self.running.pop(key, None))

    async def _head(self, key, source):
        try:
            size, body = await source.open(0)
            data = bytearray()
            async for chunk in body:
                data += chunk
                if len(data) >= HEAD:
                    break
            await body.aclose()
            if size is None and len(data) < HEAD:
                size = len(data)
            if size:
                self.heads[key] = size, bytes(data)
                while len(self.heads) > HEADS:
                    self.heads.popitem(last=False)
        except Exception as error:
            log.info("no head start: %s", type(error).__name__)

    async def _serve(self, request):
        entry = self.sources.get(request.match_info["number"])
        if not entry or not secrets.compare_digest(request.match_info["token"], self.token):
            raise web.HTTPNotFound()
        key, source = entry
        match = re.match(r"bytes=(\d+)-(\d*)$", request.headers.get("Range", ""))
        start = int(match[1]) if match else 0
        if key in self.running and start < HEAD:
            await asyncio.wait([self.running[key]], timeout=3)
        size, head = self.heads.get(key, (None, b""))
        body = None
        if start >= len(head):
            try:
                size, body = await self._open(source, start)
            except Gone as error:
                raise web.HTTPNotFound() from error
            except Exception as error:
                raise web.HTTPBadGateway() from error
        response = web.StreamResponse(status=206 if match else 200)
        response.content_type = source.content_type
        if size is not None:
            end = min(int(match[2]) + 1, size) if match and match[2] else size
            if start >= size:
                raise web.HTTPRequestRangeNotSatisfiable()
            response.content_length = end - start
            response.headers["Accept-Ranges"] = "bytes"
            if match:
                response.headers["Content-Range"] = f"bytes {start}-{end - 1}/{size}"
        else:
            end = None
        if request.method == "HEAD":
            return response
        try:
            await response.prepare(request)
            at = start
            if start < len(head):
                part = head[start : end]
                await response.write(part)
                at += len(part)
            async for chunk in self._resuming(source, at, end, body):
                await response.write(chunk)
            await response.write_eof()
        except ConnectionError:
            if request.transport and not request.transport.is_closing():
                raise
            # else mpv has gone to another song
        return response

    async def _open(self, source, start):
        for attempt in range(3):
            try:
                return await asyncio.wait_for(source.open(start), 15)
            except Gone:
                raise
            except Exception:
                if attempt == 2:
                    raise
                await asyncio.sleep(0.5 * 2**attempt)

    async def _resuming(self, source, at, end, body):
        failures = 0
        while end is None or at < end:
            try:
                if body is None:
                    _, body = await asyncio.wait_for(source.open(at), 15)
                while True:
                    try:
                        chunk = await asyncio.wait_for(anext(body), 20)
                    except StopAsyncIteration:
                        break
                    if end is not None:
                        chunk = chunk[: end - at]
                    at += len(chunk)
                    failures = 0
                    yield chunk
                    if end is not None and at >= end:
                        return
                if end is None:
                    return
                raise ConnectionError("the server ended early")
            except (Gone, asyncio.CancelledError, GeneratorExit):
                raise
            except Exception as error:
                failures += 1
                if failures > RETRIES or end is None:
                    raise
                self.resumed += 1
                log.info("stream broke at %d (%s): try %d", at, type(error).__name__, failures)
                body = None
                await asyncio.sleep(min(0.25 * 2**failures, 5))
