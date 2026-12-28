# Measurements

First what a real Raspberry Pi 4 Model B did, then what the virtual one tells about the parts.

## The image against Raspberry Pi OS

One Raspberry Pi 4 Model B, 8 GB, with the iPod on it, on 28 December 2026. *Before* is Raspberry Pi OS Lite (Debian 13) as its owner had set it up, with version 0.8.0 installed on it. *After* is the image of 1.0.0, started from a file on the same card (`image/try-on-a-pi.sh`). Idle: iPod connected, nothing plays, screen off; counted over 60 s, two minutes after the start.

| | before | after |
|---|---|---|
| Kernel and services started (`systemd-analyze`) | 21.8 s | **14.2 s**; 17.8 s the first time, when it makes its keys and fills the card |
| The service runs, counted from the kernel's start | 22 s | **10 s**, and 14 s until it looks for the iPod |
| Memory in use, whole system | 394 to 459 MB | **244 MB** |
| Processor, idle, of all four cores | 0.14 % | 0.12 to 0.15 % |
| Changes of task a second, idle | 413 | **72** |
| Packages | 861 | **604** |
| Timers that wake it | 9 | **2** |
| On the card | 5.5 GB | **1.5 GB** |
| Swap | on the card | in compressed memory only |
| Processor temperature, idle | 35 °C | 35.5 °C |

In the image the processor was at its lowest clock (600 MHz) for 84 % of the time, start included; the governor is the system's own `ondemand`. An iPod that has become a disk meanwhile takes another 20 s to come back, which is Apple's code.

**Not measured: current.** That takes a meter in the supply line. Fewer changes of task and less memory point the right way, but are no milliamperes. The largest consumer is the board itself.

## A long run on the real pair

| | |
|---|---|
| Two hours, then 1 hour 40, changing between the iPod and Spotify every eight minutes | 38 songs of Spotify began |
| The service's memory | 56.4 MB at the start, 58.0 MB at the end |
| Spotify's player beside it | 72 to 78 MB; for Mornye instead mpv, 125 MB |
| Everything else of the service's account | 42 MB |
| The service with a Mornye library of 7409 songs open | 89 to 91 MB |
| Processor while Spotify Lossless plays | load 0.00 to 0.13, of 4 |
| Temperature | 32 to 36 °C |
| Choosing a song | six seconds after the choice Now Playing stood at 0:05, with Spotify and with Mornye: about a second to begin, once their players run |

By the iPod's own count 4000 packets of sound came in every 4 s, one each millisecond, and none was lost in the last 35 starts.

## The parts, on the virtual Raspberry Pi

Taken on the virtual Raspberry Pi 3B, 26 December 2026, with `virtual-machine/integration-tests/measure.py` and the integration tests. QEMU imitates the processor in software on a desktop PC: **these are not the times of a real Raspberry Pi.** They show what costs relatively much, and that a change makes things better or worse.

### Waiting

| | |
|---|---|
| Service restarted until the iPod is greeted | 10 s |
| An album opened, from the wheel to its rows | 103 ms median of 10; worst 462 ms |
| First song, player asleep | 1.6 s; 4 to 16 s right after the system started or under other work, most of it mpv's own start |
| Next song | 0.16 to 0.5 s; 1.8 to 2.5 s when Next is pressed again at once, before the one after it was fetched ahead |
| Its cover in Now Playing, by way of lists with covers | 16 to 25 s: 2500 to 4000 packets at 150 to 210 a second. That is the imitated cable; most of the packets are pictures of the lists passed on the way |
| Previous song | 0.43 s |
| Play after a pause | 0.24 s |
| Silence where two songs join | 10 ms, which is the fade in the test files |
| Wi-Fi: networks on the screen | 7 to 13 s |
| Wi-Fi: joined, with an address | 11 to 23 s |
| Wi-Fi: wrong password told | 5 s |

### Processor and memory

Percent of one core, of the imitated processor.

| | service | mpv | PipeWire | messages in 30 s |
|---|---|---|---|---|
| Idle, iPod connected | 0.4 % | - | 0 % | 0 |
| Playing FLAC 44.1 kHz | 1.0 % | 9.8 % | 5.4 % | 7 |
| Just paused | 0.5 % | 0 % | 2.6 % | 0 |
| Two minutes after a pause | 0.4 % | gone | 0 % | 0 |

Memory of its own: service 33 MB idle and 49 MB in use, mpv 76 MB while it plays, PipeWire and WirePlumber 10 MB together. The whole system uses about 410 MB with a song paused, of 916.

### Network

A FLAC file is fetched once and unchanged. Three songs, the album lists and the covers took 34 requests. The beginning of the next song (at most 768 KB) is fetched ahead.

## On the iPod

The first two lines are what the build reports, the others were counted in the simulator, in the extension's own allocations. The iPod has 64 MB; with 20,000 songs on it some 6 MB are free, by RepriseOS' own measurement.

| | |
|---|---|
| Code and data, loaded always | 64 KB code, 34 KB data |
| Menu pictures and the texts of one language | 13 KB and 1.7 KB |
| Connected, nothing open | 24 KB |
| Cover Flow with the albums of a server, while a song plays | 440 KB, the most there is |
| Bluetooth headphones get the sound | 24 KB more |
| A list of albums with covers, while a song plays | 145 KB, at the end of a long list as at its start |
| Everything closed, a song plays | 56 KB |
| The cable out | two covers, 64 KB, which Apple's Now Playing may still draw; all else given back, tested |

A keyboard of our own would write faster than Apple's strip of letters: 0.64 against 0.81 s a letter by the model in `ipod/tests/keyboard_layouts.py`. DECISIONS.md, 12, says why it is not used.

## What this does not say

- Battery life. That takes a real board, a meter and an iPod.
- Dropouts. The emulator itself stops for up to 200 ms now and then. The samples that arrived were the file's own, bit for bit, for 3.4 seconds in one piece.
- The speed of Apple's screens. The emulated iPod runs on a clock of its own.
