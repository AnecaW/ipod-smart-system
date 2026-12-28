# Building

Everything is made from this repository and what `scripts/setup.sh` fetches. Linux or WSL with `git`, `curl`, `gcc` and Python 3.11 or newer; no root but for the image.

```
scripts/setup.sh
```

fetches into `upstream/` RepriseOS (the RVX SDK), its extensions and Mornye, at the revisions named in the script, and into `$IPOD_VM_HOME` (`/var/tmp/ipod-smart-system`) a Python environment for the tests and Rockbox' compiler for the iPod, which takes half an hour the first time. The script begins with the packages it wants.

## Both halves

```
scripts/build.sh
```

| | |
|---|---|
| `dist/wireless.rvx` | the extension |
| `dist/lock-screen.rvx` | the Lock Screen extension that knows our songs |
| `dist/ipodlink-raspberry-pi.tar.gz` | the service with its installer |
| `dist/SHA256SUMS` | |

The same source gives the same bytes; `SOURCE_DATE_EPOCH` is the time of the last commit.

After a change in `protocol/schemas/protocol.toml`: `python3 protocol/generate.py`. The build stops when that was forgotten. The pictures come from `scripts/make_icons.py` and `scripts/status_icons.py`.

## The image

```
sudo image/build.sh
```

takes the official Raspberry Pi OS Lite, checks its sum, removes all packages but those in `image/keep.txt` and what they need, installs the service with `install.sh --image`, turns off what has no use here (`image/inside.sh`), and packs the result as small as it goes: `dist/ipod-smart-system-<version>-arm64.img.xz` and the list of its packages. 25 minutes on a PC, where the ARM programs run in QEMU, and 8 GB of room. On a PC it needs `qemu-user-static`.

The service and the settings in it are the same each time. The packages are those that Debian and Raspberry Pi offer that day.

| `image/` | |
|---|---|
| `build.sh`, `inside.sh` | outside and inside the image |
| `keep.txt` | what it is for |
| `files/config.txt` | the boards |
| `files/ipod.txt`, `files/root/` | what the owner may set; the journal in memory, SSH by key |
| `try-on-a-pi.sh` | boots an image once on a Raspberry Pi 4 or 5 that has another system, without writing over that |

**Trying an image** without giving up the card:

```
xz -dk ipod-smart-system-1.0.0-arm64.img.xz
sudo MINUTES=30 ./try-on-a-pi.sh ipod-smart-system-1.0.0-arm64.img ~/.ssh/id_ed25519.pub
sudo reboot "0 tryboot"
```

The image is a file on the card then. After half an hour, or when it does not come up, the Raspberry Pi goes back to its own system.

## Tests

```
scripts/test.sh                                    # on this computer: 159 tests, 5 minutes
virtual-machine/qemu/create.sh                     # the virtual Raspberry Pi, once
virtual-machine/integration-tests/run.sh           # all on it: radios, headphones, USB
TARGET=pi@raspberrypi.local virtual-machine/integration-tests/run.sh test_usb.py test_music.py
```

`ipod/tests/switching.py` changes between the sources of a real iPod over and over by its own menus and looks each time whether Now Playing shows the one that plays; `scripts/ipod_remote.py` presses its buttons and reads its screen, through RepriseOS' USB Debug.

To look at Apple's real screens you need the firmware of your own iPod: [ipod/emulator](../ipod/emulator/README.md).
