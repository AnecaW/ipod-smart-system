# SPDX-License-Identifier: GPL-3.0-only
"""Stands in for Spotify's `soloist` program: the same options, files and
WebSocket API, no sound and nothing of Spotify's. SOLOIST_EXIT ends it with
that code, as an expired build does with 10."""

import argparse
import asyncio
import os
import sys
from pathlib import Path

from aiohttp import web
from servers import SoloistServer, serve


async def run(options):
    folder = Path(options.data_dir)
    if not (folder / "api-key").exists():
        sys.exit(3)
    if "SOLOIST_EXIT" in os.environ:
        sys.exit(int(os.environ["SOLOIST_EXIT"]))
    soloist = SoloistServer(logged_in=(folder / "chosen").exists())
    app = soloist.app()

    async def begin(request):  # what Spotify's servers do in reality
        await soloist.begin(await request.json())
        return web.Response()

    async def choose(request):  # the listener picks the device in the app
        (folder / "chosen").touch()
        soloist.logged_in = True
        await soloist.tell(soloist._auth())
        return web.Response()

    async def commands(request):
        return web.json_response(soloist.commands)

    app.router.add_post("/begin", begin)
    app.router.add_post("/choose", choose)
    app.router.add_get("/commands", commands)
    _, port = await serve(app)
    (folder / "ws.port").write_text(str(port))
    await asyncio.get_running_loop().create_future()


parser = argparse.ArgumentParser()
parser.add_argument("action", nargs="?")
for name in ("--device-name", "--data-dir", "--cache-dir", "--cache-size", "--ws", "--initial-volume", "--volume-normalization"):
    parser.add_argument(name)
parser.add_argument("--volume-passthrough", action="store_true")
parser.add_argument("--version", action="version", version="soloist 0 (pretended)")
options = parser.parse_args()
if options.action == "setup-api-key":
    key = sys.stdin.readline().strip()
    if not key.startswith("solo-"):
        sys.exit(2)
    (Path(options.data_dir) / "api-key").write_text(key)
else:
    asyncio.run(run(options))
