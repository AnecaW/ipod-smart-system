# SPDX-License-Identifier: GPL-3.0-only
import argparse
import asyncio
import logging
import signal

from .service import Hub, directories


async def serve():
    hub = Hub(*directories())
    task = asyncio.create_task(hub.run())
    loop = asyncio.get_running_loop()
    for number in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(number, task.cancel)
    try:
        await task
    except asyncio.CancelledError:
        pass


def main():
    parser = argparse.ArgumentParser(prog="ipodlink", description="The iPod's wireless module.")
    parser.add_argument("-v", "--verbose", action="store_true")
    arguments = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    if arguments.verbose:  # this program's own; libraries would drown it
        logging.getLogger("ipodlink").setLevel(logging.DEBUG)
    asyncio.run(serve())


if __name__ == "__main__":
    main()
