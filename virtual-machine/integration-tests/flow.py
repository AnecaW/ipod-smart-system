# SPDX-License-Identifier: GPL-3.0-only
"""How steadily this machine feeds the iPod, without mpv and PipeWire and
with them: python3 flow.py. Tells a slow emulator from a fault in the way."""

import math
import struct
import time
import wave

import conftest
from conftest import vm

made = next(conftest.bench.__wrapped__())
stop = ("systemctl --user -M ipodlink@ stop ipodlink wireplumber pipewire.socket "
        "pipewire-pulse.socket pipewire pipewire-pulse")
with wave.open("/tmp/flow.wav", "wb") as out:
    out.setparams((2, 2, 44100, 0, "NONE", ""))
    out.writeframes(b"".join(struct.pack("<hh", int(13000 * math.sin(i * 0.06)),
                                         int(13000 * math.sin(i * 0.09))) for i in range(44100 * 10)))
AS = "runuser -u ipodlink -- env XDG_RUNTIME_DIR=/run/user/$(id -u ipodlink) "
for name, command in (
    ("aplay", "aplay -q -D hw:iPod /tmp/flow.wav"),
    ("aplay, 23 ms periods", "aplay -q -D hw:iPod --period-size=1024 --buffer-size=8192 /tmp/flow.wav"),
    ("PipeWire", AS + "pw-play /tmp/flow.wav"),
    ("mpv through PipeWire", AS + "mpv --really-quiet --no-config --no-video --ao=pipewire /tmp/flow.wav"),
):
    if name == "aplay":
        vm(stop, check=False)
    if name == "PipeWire":
        vm("systemctl --user -M ipodlink@ start pipewire.socket pipewire wireplumber; sleep 8")
    for key in made.usb.stats:
        made.usb.stats[key] = 0
    before, start = made.ipod.underruns, time.monotonic()
    said = vm(command + " 2>&1 | tail -3", 90, check=False).strip()
    took = time.monotonic() - start
    s = made.usb.stats
    print(f"{name:22} {took:5.1f} s for 10 s, {s['iso_packets']} packets, {s['iso_dropped']} dropped, "
          f"longest gap {s['iso_gap_ms']} ms, "
          f"{made.ipod.underruns - before} underruns, load {vm('cat /proc/loadavg').split()[0]} {said}", flush=True)
vm("systemctl --user -M ipodlink@ start ipodlink")
