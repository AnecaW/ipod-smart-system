# Architecture

```
iPod Classic (RepriseOS)                       Raspberry Pi (64-bit)
+-----------------------------+                +------------------------------------------+
| Apple's own screens         |                | ipodlink, one Python process             |
|   Now Playing, Cover Flow,  |                |   service    answers the iPod            |
|   Search, lists, dialogs    |                |   transport  usbfs, hotplug              |
|        | ask                |                |   wifi       NetworkManager              |
| extension "wireless"        |   messages     |   bluetooth  BlueZ                       |
|   apple_*.c  answers them   | <============> |   mornye/    OpenSubsonic, WebDAV, SMB,  |
|   player, flow, lists, ...  |                |              Mornye Link                 |
|              decide what    |                |   spotify    Web API, Soloist            |
|        |                    |                |   phone      calls, Siri, contacts       |
|        |                    |                |   outputs    who gets the sound          |
|   link.c     messages       |                |   stream     loopback proxy, prefetch    |
|   port.c     USB, PCM       |                |   player     mpv, one queue              |
|        |                    |                |   artwork    scales, caches              |
| port_own_sound.c:           | <-- PCM -----  |   vault      settings, sealed secrets    |
|   Apple's EQ -> DAC         |   USB Audio    | mpv, Soloist -> PipeWire -> ALSA -> USB  |
|             \-> back        | --- PCM ---->  | sound.py     -> PipeWire -> Bluetooth    |
+-----------------------------+   endpoint 81  |                                          |
                                               +------------------------------------------+
```

## The iPod

One extension. RepriseOS lets one extension hold the USB port, so Spotify, Mornye and Wireless share one link and one package.

The screens are Apple's. Each has a pair of files: one that decides, in plain C that also runs in the simulator, and one that reaches into Apple's code and runs on the iPod and in the emulator alone.

| Decides | Reaches Apple's | |
|---|---|---|
| `player.c` | `apple_player.c` | Now Playing: the song, its time, cover, queue, Shuffle, Repeat, volume |
| `flow.c` | `apple_flow.c` | Cover Flow: albums, what is on the back of a cover |
| `typing.c` | `apple_typing.c` | Search, and passwords, names and addresses on its strip of letters |
| `lists.c`, `browse.c` | `apple_lists.c` | every list, with the rows of Apple's Albums, Artists, Playlists or Songs |
| `glyphs.c` | `apple_glyphs.c` | characters Apple's fonts have not drawn yet |
| `wireless.c` | - | Settings, dialogs, waiting, all from RepriseOS' API |
| `code.c` | - | the QR code: the one screen drawn here |

`apple_hooks.c` holds the places in the firmware the extension hooks through RepriseOS, all of them ones the core has a name for (DECISIONS 27), and `apple.h` the addresses, tables and offsets, each with where it was found. A table is compared with what the firmware should hold before it is touched. What does not match is left alone, and a plain list takes its place.

`model.c` keeps the state the Raspberry Pi tells, `link.c` makes messages of bytes, `main.c` ties them to the cable. `port.c` uses `rv_usb.h` and `rv_pcm.h` where the core has them and otherwise `port_own*.c`, the core's own code brought along.

Rows arrive twelve at a time. A list keeps five pages, so a library of 100,000 songs takes the memory of 60 rows. Covers are asked for once the wheel rests.

## The Raspberry Pi

`service.py` holds the parts together. No part imports another: each has actions, a state and `on_change`. Anything that costs time runs beside it; one slow server holds up nothing else.

A song goes like this:

1. SELECT names a row. The iPod shows it in Now Playing at once. The service finds its list and hands the player the songs around it; the rest of a long list follows while it plays.
2. mpv gets addresses of `stream.py`, a proxy that only listens on this machine and only with a secret in the address. mpv never sees a server password.
3. The proxy fetches the file as stored, without transcoding, and starts with the next song's first 768 KB before this one ends. If the connection breaks it carries on at the same byte.
4. mpv decodes and joins the songs without a gap. PipeWire passes 44.1 and 48 kHz on untouched and converts anything else.
5. Linux' own USB audio driver sends the samples; the iPod puts them in a ring. Each block goes through Apple's equaliser and the sound extensions, then to the DAC. The wheel sets the volume there, behind the full-scale samples.
6. With Bluetooth headphones the block goes back to the Raspberry Pi instead, as do the blocks of the iPod's own songs. `sound.py` hands them to `aplay`, for PipeWire's output to those headphones, and evens out the two clocks (DECISIONS 28).

Spotify's sound takes the same way from step 4. Its player is Spotify's.

## Who has the sound

There is one session, as on an iPhone. Its owner is `Hub.active` on the Raspberry Pi: Spotify, Mornye, or nobody, and then the sound and Now Playing are the iPod's own player's.

| When | then |
|---|---|
| a song starts anywhere, by a menu, a phone with Spotify Connect, a button or another extension | its source becomes the owner; the one before pauses, keeps its song and place, and lets go of what it held (Spotify: its place as the active device) |
| a song of the iPod itself starts | the extension takes its table away from Apple's player and tells the Raspberry Pi (OWN_PLAYER), whose source pauses in the same way |
| Pause | nobody changes: Play goes on at once |
| a call comes or Siri listens | the owner pauses and goes on afterwards, if it played |
| headphones or a sound card go | the owner pauses; the output is the next one there is |
| new ones come | the output changes, the music plays on |

`outputs.py` knows the places and which was chosen by hand; `sound.py` does what it says in PipeWire. Whether there is a microphone is a property of a place, and what needs one is offered by that alone.

## The phone

`phone.py` is a hands-free unit as a car has one: a profile registered with BlueZ, the commands of HFP 1.8 over it, and speech over a synchronous link of its own (SCO), at 16 kHz with mSBC or at 8 kHz. PipeWire holds the other end: the headphones in their mode for calls, or the sound card. Contacts and recent calls come from BlueZ' `obexd` when the phone connects, stay in memory, and `obexd` ends when it has them.

## The image

`image/build.sh` takes Raspberry Pi OS Lite apart by a list of what to keep, runs the same `install.sh` as on any system, and sets what an appliance needs: no first-start questions, no account with a password, a journal in memory, swap in compressed memory, drivers that start side by side, and a service that does not wait for the network. `ipod-boot` reads the two files on the boot partition that the owner may write. `image/try-on-a-pi.sh` starts such an image once from a file on a Raspberry Pi that runs another system, and goes back by itself.

## Virtual and real

The hardware layer is Linux: NetworkManager, BlueZ, ALSA and usbfs look the same over a virtual radio and a real one. No code asks which it is. In the virtual Raspberry Pi

| Hardware | is played by |
|---|---|
| Wi-Fi and access points | the kernel's `mac80211_hwsim`, with hostapd in a network namespace |
| Bluetooth and headphones | BlueZ' `btvirt`, with a second controller |
| USB and the iPod | the extension's C code in `ipod/simulator`, or the emulated iPod below, over USB/IP |
| the DAC | the simulator keeps every sample for the tests to judge |

There are two virtual iPods, for two questions.

**The simulator** (`ipod/simulator`) is for *does the code do what it should*. It compiles the extension unchanged for the PC or the Raspberry Pi. `sim.c` follows the documented behaviour of the RVX API, `apple.c` asks what Apple's screens ask. Every automatic test uses it.

**The emulator** (`ipod/emulator`) is for *does Apple's code go along*. It runs the firmware of one's own iPod with RepriseOS in QEMU, on the machine of `qemu-ipod-classic` with a USB port added. Its screens are the real ones, and so is Apple's USB driver. It needs a firmware that this project does not contain; see `ipod/emulator/README.md`.
