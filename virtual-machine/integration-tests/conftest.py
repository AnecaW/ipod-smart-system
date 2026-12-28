# SPDX-License-Identifier: GPL-3.0-only
"""The installed service, the virtual iPod on this Raspberry Pi's USB and a
music server beside it. Runs as root on the virtual Raspberry Pi (run.sh) and
as well on a real one, where only the iPod is pretended."""

import asyncio
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
for folder in (ROOT / "raspberry-pi", ROOT / "raspberry-pi" / "tests", ROOT / "ipod" / "simulator"):
    sys.path.insert(0, str(folder))
HOST = "127.0.0.1"


def vm(script, timeout=120, check=True):
    """Runs a shell script here, as root, and returns what it prints."""
    done = subprocess.run(["bash", "-c", script], text=True, capture_output=True, timeout=timeout)
    if check and done.returncode:
        raise RuntimeError(f"{done.stdout}\n{done.stderr}")
    return done.stdout


def service(action):
    vm(f"systemctl --user -M ipodlink@ {action} ipodlink")


def journal(lines=40):
    return vm("journalctl _UID=$(id -u ipodlink) --no-pager -o short-monotonic "
              f"| grep python3 | tail -n {lines} | cut -c1-240")


class Bench:
    def __init__(self):
        from ipod_sim import Ipod
        from usbip import UsbipServer

        self.ipod = Ipod(os.environ["IPOD_SIM"])
        # Module: Always On, the setting for a built-in Raspberry Pi. The
        # emulated one takes longer than Automatic waits.
        self.ipod.lib.rv_setting_set_int(None, 1, 1)
        self.ipod.run()
        self.usb = UsbipServer(self.ipod, int(os.environ.get("USBIP_PORT", 3240)))
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self.loop.run_forever, daemon=True).start()

    def call(self, work, timeout=60):
        return asyncio.run_coroutine_threadsafe(work, self.loop).result(timeout)

    def serve(self, app):
        import servers

        _, port = self.call(servers.serve(app))
        return port

    def plug(self):
        self.ipod.plug()
        vm(f"{ROOT}/usbip_relay 127.0.0.1 {self.usb.port}")
        self.wait_module()

    def restart_service(self):
        """Restarts the service under a connected iPod and waits until it has
        greeted the iPod anew."""
        import ctypes

        service("stop")
        with self.ipod.lock:  # `welcome`, the first byte of struct state
            ctypes.c_uint8.in_dll(self.ipod.lib, "state").value = 0
        service("start")
        self.wait_module()

    def wait_module(self, timeout=60):
        """Until the pane beside Module says so."""
        def welcomed():
            with self.ipod.lock:
                if self.ipod.screen != "wireless":
                    self.ipod.home()
                    self.ipod.open_entry("Wireless")
                    self.ipod.wheel(3)
                return self.ipod.caption == "Connected"

        self.ipod.wait(welcomed, timeout, "a welcome from the Raspberry Pi")
        self.ipod.home()

    def unplug(self):
        self.ipod.plug(False)
        self.usb.drop()
        time.sleep(1)


@pytest.fixture(scope="session")
def bench():
    bench = Bench()
    vm("""systemctl --user -M ipodlink@ stop ipodlink
rm -rf /var/lib/ipodlink/.local/state/ipodlink /var/lib/ipodlink/.cache/ipodlink
systemctl --user -M ipodlink@ start ipodlink""")
    bench.plug()
    yield bench
    bench.unplug()


@pytest.fixture
def ipod(bench):
    yield bench.ipod
    bench.ipod.home()


@pytest.fixture(scope="session")
def music(bench):
    import servers

    server = servers.MusicServer(albums=200, seconds=20)
    server.port = bench.serve(server.app())
    server.address = f"http://{HOST}:{server.port}"
    return server
