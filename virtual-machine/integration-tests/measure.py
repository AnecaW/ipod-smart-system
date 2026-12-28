# SPDX-License-Identifier: GPL-3.0-only
"""The numbers of documentation/PERFORMANCE.md: python3 measure.py, as root on
the Raspberry Pi, virtual or real. The iPod is the pretended one."""

import os
import statistics
import time

import conftest
import servers
from conftest import vm
from ipod_sim import MENU, NEXT, PLAY
from test_music import album, open_album, wait_for_song  # noqa: F401

TICK = os.sysconf("SC_CLK_TCK")
made = conftest.bench
bench = next(getattr(made, "__wrapped__", made)())
ipod = bench.ipod
music = servers.MusicServer(albums=200, seconds=60)
for number in range(3):  # made now, not while the clock runs
    music.audio[f"so-10-{number}"] = servers.tone(220 * 2 ** ((40 + number) % 24 / 12), 60)
music.port = bench.serve(music.app())
music.address = f"http://127.0.0.1:{music.port}"


def processes():
    """{name: (seconds of processor, MB of its own, MB with shared pages)} of the service's user."""
    found = {}
    for line in vm("ps -u ipodlink -o pid=,comm=").splitlines():
        pid, name = line.split(None, 1)
        try:
            fields = open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()
            sizes = dict(l.split(":") for l in open(f"/proc/{pid}/smaps_rollup").read().splitlines()[1:])
        except (OSError, IndexError):
            continue
        used = (int(fields[11]) + int(fields[12])) / TICK
        own = sum(int(sizes[k].split()[0]) for k in ("Private_Clean", "Private_Dirty")) / 1024
        before = found.get(name, (0, 0, 0))
        found[name] = used + before[0], own + before[1], int(sizes["Rss"].split()[0]) / 1024 + before[2]
    return found


def watch(title, seconds):
    before, start = processes(), time.monotonic()
    wire = bench.usb.stats.copy()
    time.sleep(seconds)
    after, took = processes(), time.monotonic() - start
    print(f"\n{title}, {took:.0f} s")
    for name, (used, own, rss) in sorted(after.items()):
        spent = used - before.get(name, (0, 0, 0))[0]
        if name.strip("()") not in ("sd-pam", "systemd", "dbus-daemon"):
            print(f"  {name:16} {100 * spent / took:5.1f} % of one core  {own:5.1f} MB own  {rss:5.1f} MB rss")
    print("  usb", {k: v - wire[k] for k, v in bench.usb.stats.items() if isinstance(v, int) and v != wire[k]})


def times(title, work, count=10):
    taken = []
    for n in range(count):
        start = time.monotonic()
        work(n)
        taken.append(1000 * (time.monotonic() - start))
    print(f"{title}: median {statistics.median(taken):.0f} ms, worst {max(taken):.0f} ms of {count}")


start = time.monotonic()
bench.restart_service()
print(f"service restarted until the iPod is greeted: {time.monotonic() - start:.2f} s")
time.sleep(5)
watch("idle, iPod attached", 30)
album.__wrapped__(bench, music)


def opened(n):
    ipod.choose(f"Album {n:04d}", 30)
    ipod.wait(lambda: ipod.title == f"Album {n:04d}" and len(ipod.rows()) == 4, 20, "the album")
    ipod.key(MENU)
    ipod.wait(lambda: ipod.title == "Albums", 5, "the albums again")


ipod.home()
ipod.open_library()
ipod.choose("Albums")
ipod.wait(lambda: ipod.title == "Albums" and len(ipod.rows()) > 9, 20, "the albums")
times("an album opened: wheel, Select, four rows on the screen", opened, 10)
open_album(ipod, "Album 0010")
ipod.choose("Song 1 of 0010")
print(f"first song with mpv asleep: {wait_for_song(ipod, 'so-10-0'):.2f} s")
time.sleep(45)  # the picture is across by then
watch("playing FLAC 44.1 kHz to the iPod", 30)
for song in ("so-10-1", "so-10-2"):
    start = time.monotonic()
    ipod.key(NEXT)
    wait_for_song(ipod, song)
    print(f"next song: {time.monotonic() - start:.2f} s")
    time.sleep(5)
ipod.key(PLAY)
print(f"requests to the music server so far: {len(music.calls)}, bytes streamed {sum(s[1] if isinstance(s[1], int) else 0 for s in music.streams)}")
time.sleep(10)
watch("just paused", 20)
time.sleep(100)
watch("two minutes later", 20)
print(vm("free -m | head -2"))
os._exit(0)
