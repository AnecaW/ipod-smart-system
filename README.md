# iPod Smart System

**Wi-Fi, Bluetooth, Spotify, Mornye and your phone's calls on an iPod Classic, in Apple's own screens.**

An iPod Classic with [RepriseOS](https://github.com/RepriseOS) stays the player: its wheel, its Now Playing, its Cover Flow, its Search, its equaliser and its DAC. A 64-bit Raspberry Pi on its USB port does the rest: networks, servers, streaming, decoding, pictures. Nothing on the iPod looks added.

![Twelve screens](documentation/screenshots/overview.png)

*The iPod's real firmware with the extension on it, in an emulator. Songs and covers are made up.*

| | |
|---|---|
| **One Now Playing** | Whatever plays is there: a song on the iPod's disk, from Spotify or from a server. The one before lets go of the sound |
| **Spotify** | Search, library, playlists, likes, queue, Play On, up to Lossless, through Spotify's own player. Needs Premium |
| **Mornye** | Mornye on a computer, Navidrome and other OpenSubsonic servers, WebDAV, Windows shares. Cover Flow, playlists, downloads |
| **Sound Output** | The iPod's jack, Bluetooth headphones or a sound card on USB, by itself or by hand. The iPod's sound settings count for all of them |
| **Phone** | Who calls, Answer, Decline, Siri, contacts and recent calls, over Bluetooth and without an app |
| **Settings > Wireless** | Wi-Fi with passwords by the wheel, Bluetooth with the battery of your headphones |

Current release: **1.0.0**. [What is new](CHANGELOG.md) · [What was tested, and on what](documentation/TESTING.md)

## What you need

- An iPod Classic 6G, 6.5G or 7G with RepriseOS 0.5.5 or newer. Tested on a 7G.
- A 64-bit Raspberry Pi: Zero 2 W, 3, 4, 5, or a Compute Module (CM0, CM3, CM4, CM5). **Tested on a Pi 4 Model B**; [HARDWARE](documentation/HARDWARE.md) says what is known of the others.
- A USB cable for the iPod, and a good supply for the Raspberry Pi: 5.1 V, 3 A for a Pi 4.

## Install

1. **The card.** Download `ipod-smart-system-1.0.0-arm64.img.xz` from [Releases](https://github.com/AnecaW/ipod-smart-system/releases) and write it with [Raspberry Pi Imager](https://www.raspberrypi.com/software/) (*Use custom*, no OS customisation) or balenaEtcher. Put it in the Raspberry Pi. That is all there is to do on it.
2. **The iPod.** Connect it to a computer as a disk, copy `wireless.rvx` to `/Reprise/Extensions/`, eject, restart.
3. **Together.** iPod on the Raspberry Pi, power on. After about half a minute **Settings > Wireless** says *Connected*. Choose Wi-Fi there.

Do you have a Raspberry Pi OS already? `ipodlink-raspberry-pi.tar.gz` installs the same service on it. More, and Spotify's first time, in [INSTALL](documentation/INSTALL.md).

## How it works

```
iPod Classic (RepriseOS)                    Raspberry Pi
  Apple's screens and equaliser               ipodlink: networks, servers, Spotify, phone
  extension "wireless"        <== USB ==>     BlueZ, NetworkManager, PipeWire, mpv
  DAC and headphone jack                      Bluetooth headphones, USB sound cards
```

The iPod is a USB device with messages and plain 16-bit PCM, bit for bit; no picture and no menu is drawn on the Raspberry Pi. [ARCHITECTURE](documentation/ARCHITECTURE.md) has the parts, [PROTOCOL](protocol/specification/PROTOCOL.md) the link and [DECISIONS](documentation/DECISIONS.md) the reasons.

## Know before you begin

- **Calls and Siri need a microphone at the Raspberry Pi**: Bluetooth headphones or a USB sound card with one. The microphone of headphones in the iPod's own jack cannot be reached.
- **Spotify can be neither downloaded nor played without Premium**, and its player comes from Spotify itself: the iPod fetches it when you ask.
- One extension can hold the USB port: take out *USB Audio In* or *Extended USB*.
- All of it: [STATUS](documentation/STATUS.md), *Does not work, and why*.

## Documentation

| | |
|---|---|
| [INSTALL](documentation/INSTALL.md) | the card, the iPod, Spotify, a phone, writing with the wheel, removal |
| [HARDWARE](documentation/HARDWARE.md) | boards, USB, power, building it in |
| [TROUBLESHOOTING](documentation/TROUBLESHOOTING.md) | when something does not work |
| [TESTING](documentation/TESTING.md) | the report: what was tested, how, on what, and what was not |
| [STATUS](documentation/STATUS.md) | each part, version by version, and the limits |
| [PERFORMANCE](documentation/PERFORMANCE.md) | start, memory, processor, before and after |
| [BUILD](documentation/BUILD.md) | both halves, the image, the tests |

## Build

Linux or WSL:

```
scripts/setup.sh                       # RepriseOS, Mornye, Python, compiler; no root
scripts/build.sh                       # dist/wireless.rvx, dist/ipodlink-raspberry-pi.tar.gz
scripts/test.sh                        # service and extension together, on this computer
sudo image/build.sh                    # dist/ipod-smart-system-1.0.0-arm64.img.xz
```

| Folder | |
|---|---|
| `raspberry-pi/` | the service, one module per task, its settings for Linux, its tests |
| `ipod/extensions/` | the RepriseOS extension, and a changed Lock Screen |
| `ipod/simulator`, `ipod/emulator` | the extension on a computer, and the iPod's own firmware in QEMU |
| `protocol/` | the numbers both halves share, and their specification |
| `image/` | the image for the card |
| `virtual-machine/` | a virtual Raspberry Pi with virtual radios, and the integration tests |

## Licence

GPL-3.0-only, as RepriseOS asks of extensions. [NOTICE](NOTICE) names what it builds on. Not connected to Apple, Spotify, RepriseOS or Mornye, whose names and marks are their own. It contains no firmware of Apple's and no software of Spotify's.
