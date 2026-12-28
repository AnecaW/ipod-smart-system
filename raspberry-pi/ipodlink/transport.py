# SPDX-License-Identifier: GPL-3.0-only
"""The way to the iPod. UsbTransport drives a real USB device through usbfs,
so the same code serves an iPod on a port and the virtual one on USB/IP.
Tests plug in another object with the same three methods."""

import asyncio
import errno
import itertools
import logging
import socket
import struct
import threading
import time
from pathlib import Path

from . import protocol
from . import protocol_ids as ids

log = logging.getLogger("ipodlink.usb")

APPLE = 0x05AC
SOUND_BACK = 0x81
STALL_WAIT_S = 0.004
CONTROL_MS = 5000  # a busy Zero 2 W may take its time
STALL_LIMIT_S = 4.0
RETRY_S = 1.5


class Disconnected(Exception):
    pass


class UsbDevice:
    """One attached iPod in Wireless mode. Blocking; used from threads."""

    def __init__(self, device, interface):
        import usb.util

        self.device, self.interface = device, interface
        self.lock = threading.Lock()
        usb.util.claim_interface(device, interface)
        # Whether the iPod sends its sound back, for Bluetooth.
        self.gives_sound = any(e.bEndpointAddress == SOUND_BACK for c in device for i in c
                               if i.bInterfaceNumber == interface for e in i)

    @staticmethod
    def find():
        import usb.core

        def matches(device):
            try:
                return any(
                    i.bInterfaceClass == ids.INTERFACE_CLASS
                    and i.bInterfaceSubClass == ids.INTERFACE_SUBCLASS
                    and i.bInterfaceProtocol == ids.INTERFACE_PROTOCOL
                    for c in device
                    for i in c
                )
            except usb.core.USBError:
                return False

        for device in usb.core.find(find_all=True, idVendor=APPLE):
            if matches(device):
                return UsbDevice(device, 0)
        return None

    def reset(self):
        with self.lock:
            info = bytes(self.device.ctrl_transfer(0xA1, ids.REQUEST_INFO, 0, 0, 8, CONTROL_MS))
            if info[0] != ids.MAJOR:
                raise Disconnected(f"the iPod speaks protocol {info[0]}")
            self.device.ctrl_transfer(0x21, ids.REQUEST_RESET, 0, 0, None, CONTROL_MS)

    def send(self, message):
        """Sends one message. A stall is a full inbox: the segment waits."""
        import usb.core

        with self.lock:
            begin, stalls = time.monotonic(), 0
            deadline = begin + STALL_LIMIT_S
            for value, data in protocol.segments(message):
                while True:
                    try:
                        self.device.ctrl_transfer(0x21, ids.REQUEST_SEND, value, 0, data, CONTROL_MS)
                        break
                    except usb.core.USBError as error:
                        if error.errno != errno.EPIPE or time.monotonic() > deadline:
                            raise Disconnected(str(error)) from error
                        stalls += 1
                        time.sleep(STALL_WAIT_S)
            log.debug("message %#x of %d bytes: %.1f ms, %d stalls", message[1], len(message),
                      1000 * (time.monotonic() - begin), stalls)

    def receive(self):
        """The next packet, or None after two quiet seconds."""
        import usb.core

        try:
            return bytes(self.device.read(0x83, ids.PACKET_IN, 2000))
        except usb.core.USBTimeoutError:
            return None
        except usb.core.USBError as error:
            raise Disconnected(str(error)) from error

    def receive_sound(self):
        """The next block of the iPod's sound, or None after a quiet second."""
        import usb.core

        try:
            return bytes(self.device.read(SOUND_BACK, ids.SOUND_BACK, 1000))
        except usb.core.USBTimeoutError:
            return None
        except usb.core.USBError as error:
            raise Disconnected(str(error)) from error

    def sound_report(self):
        """What became of the sound on the iPod, as the protocol has it."""
        with self.lock:
            return bytes(self.device.ctrl_transfer(0xA1, ids.REQUEST_SOUND, 0, 0, 32, CONTROL_MS))

    def close(self):
        import usb.util

        usb.util.dispose_resources(self.device)


class UsbTransport:
    """Finds the iPod, keeps the connection, and orders what goes out:
    answers and state first, pictures behind them."""

    def __init__(self, find=UsbDevice.find):
        self.find = find
        self.device = None
        self.queue = asyncio.PriorityQueue()
        self.order = itertools.count()
        self.calls = set()  # blocking calls that still use the device
        self.on_message = self.on_connect = self.on_disconnect = lambda *a: None
        self.listener = None

    @property
    def connected(self):
        return self.device is not None

    @property
    def gives_sound(self):
        return bool(self.device and getattr(self.device, "gives_sound", False))

    async def sound_report(self):
        """The iPod's own count of the sound it got, or None from an older one."""
        device = self.device
        if not hasattr(device, "sound_report"):
            return None
        try:
            report = await self._call(device.sound_report)
        except Exception as error:  # USB errors of every kind, and an older iPod's stall
            log.debug("no sound report: %s", error)
            return None
        names = ("packets", "frames", "dropped", "restarts", "blocks", "played", "level", "stream")
        return dict(zip(names, struct.unpack("<8I", report))) if len(report) == 32 else None

    def listen(self, take):
        """From now on `take(block)` gets the iPod's sound, on a thread of its
        own, and None after each second without; `listen(None)` ends it."""
        if self.listener:
            self.listener.set()
            self.listener = None
        if take and self.gives_sound:
            self.listener = threading.Event()
            self._keep(asyncio.to_thread(self._listen, self.device, self.listener, take))

    @staticmethod
    def _listen(device, ended, take):
        while not ended.is_set():
            try:
                block = device.receive_sound()
            except Disconnected:
                return
            if not ended.is_set():
                take(block)

    def send(self, kind, payload=b"", message_id=0, urgent=True):
        if self.connected:
            data = protocol.encode(kind, bytes(payload), message_id)
            self.queue.put_nowait((0 if urgent else 1, next(self.order), data))

    async def run(self):
        with _uevents() as events:
            while True:
                device, again = await asyncio.to_thread(self._open)
                if again:
                    await asyncio.sleep(RETRY_S)
                    continue
                if not device:
                    await asyncio.wait({asyncio.ensure_future(self._give_back_disk())})
                    await _wait_event(events)
                    continue
                await self._serve(device)

    async def _give_back_disk(self):
        """An iPod that waited in vain for this Raspberry Pi to start has become
        a disk. Once that is ejected it looks again."""
        for _ in range(20):
            disk = ipods_disk()
            if disk is None:
                return
            if disk:
                log.info("the iPod is a disk here; it is asked to come as itself")
                done = await asyncio.create_subprocess_exec("eject", disk, stderr=asyncio.subprocess.DEVNULL)
                await done.wait()
                return
            await asyncio.sleep(1)  # it still spins up

    def _open(self):
        try:
            device = self.find()
            if device:
                device.reset()
            return device, False
        except Exception as error:  # still settling, or gone while probed
            log.warning("cannot open the iPod: %s", error)
            return None, True

    async def _serve(self, device):
        log.info("iPod connected")
        self.device, self.queue = device, asyncio.PriorityQueue()
        self.on_connect()
        tasks = [asyncio.create_task(self._send(device)), asyncio.create_task(self._read(device))]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            self.listen(None)
            self.device = None
            for task in tasks:
                task.cancel()
            results = await asyncio.gather(*tasks, return_exceptions=True)
            log.info("iPod disconnected: %s", next((r for r in results if r), ""))
            await self._close(device)
            self.on_disconnect()

    async def _close(self, device):
        """A thread cannot be cancelled: a read still running would take the
        first packet of the next connection, or use a closed device."""
        if self.calls:
            await asyncio.wait(set(self.calls))
        await asyncio.to_thread(device.close)

    async def _call(self, work, *arguments):
        return await asyncio.shield(self._keep(asyncio.to_thread(work, *arguments)))

    def _keep(self, work):
        call = asyncio.ensure_future(work)
        self.calls.add(call)
        call.add_done_callback(self._called)
        return call

    def _called(self, call):
        self.calls.discard(call)
        call.cancelled() or call.exception()  # seen, also when nobody waits

    async def _send(self, device):
        while True:
            _, _, data = await self.queue.get()
            await self._call(device.send, data)

    async def _read(self, device):
        assembler = protocol.Assembler()
        while True:
            packet = await self._call(device.receive)
            if not packet:
                continue
            try:
                message = assembler.feed(packet)
            except protocol.ProtocolError as error:
                log.warning("dropped a message: %s", error)
                continue
            if message:
                self.on_message(message)


def _uevents():
    """The kernel's hotplug events: a connection without polling the bus."""
    sock = socket.socket(socket.AF_NETLINK, socket.SOCK_RAW, 15)  # NETLINK_KOBJECT_UEVENT
    sock.bind((0, 1))
    sock.setblocking(False)
    return sock


def ipods_disk(root="/"):
    """Its device when an iPod is a disk that nobody has mounted, "" while it
    is not ready, None when there is none."""
    root = Path(root)
    for block in (root / "sys/block").glob("sd*"):
        for folder in block.resolve().parents:
            if (folder / "idVendor").exists():
                break
        else:
            continue
        if (folder / "idVendor").read_text().strip() != "05ac" or (folder / "idProduct").read_text().strip() != "1261":
            continue
        if any(line.startswith(f"/dev/{block.name}") for line in (root / "proc/mounts").read_text().splitlines()):
            return None
        return f"/dev/{block.name}" if int((block / "size").read_text()) else ""
    return None


async def sound_cards():
    """Yields when a sound card or a set of buttons comes or goes."""
    loop = asyncio.get_running_loop()
    with _uevents() as events:
        while True:
            data = await loop.sock_recv(events, 8192)
            if (b"SUBSYSTEM=sound\0" in data and b"/controlC" in data) or (
                    b"SUBSYSTEM=input\0" in data and b"/event" in data):
                await asyncio.sleep(0.3)  # they come in a bunch
                while True:
                    try:
                        events.recv(8192)
                    except BlockingIOError:
                        break
                yield


async def _wait_event(sock):
    loop = asyncio.get_running_loop()
    while True:
        data = await loop.sock_recv(sock, 8192)
        if b"SUBSYSTEM=usb\0" in data and (b"ACTION=add" in data or b"ACTION=bind" in data):
            await asyncio.sleep(0.4)  # the interfaces and permissions settle
            return
