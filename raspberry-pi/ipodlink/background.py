# SPDX-License-Identifier: GPL-3.0-only
"""Work nobody waits for. asyncio itself keeps no hold of a task, and one that
nothing refers to may end half-way; what goes wrong in it is told here."""

import asyncio
import logging

log = logging.getLogger("ipodlink")
_running = set()


def background(work):
    task = asyncio.ensure_future(work)
    _running.add(task)
    task.add_done_callback(_ended)
    return task


def _ended(task):
    _running.discard(task)
    if not task.cancelled() and task.exception():
        log.error("a task failed", exc_info=task.exception())


async def unblock(radio):
    """Raspberry Pi OS keeps a radio off until somebody wants it: `wifi` or
    `bluetooth`. The group netdev may turn it on."""
    try:
        process = await asyncio.create_subprocess_exec(
            "/usr/sbin/rfkill", "unblock", radio, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
        await process.wait()
    except OSError as error:
        log.debug("rfkill: %s", error)
