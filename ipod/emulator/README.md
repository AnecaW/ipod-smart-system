# The emulated iPod

Apple's firmware with RepriseOS and the extension on it, in QEMU. The simulator beside this folder tells whether the code is right; here one sees whether Apple's screens and Apple's USB driver go along with it.

> **It takes the firmware of your own iPod.** Nothing of Apple is in this project, and nothing you make here may be passed on.

## Once

`QEMU` and `EMULATOR` are two folders of your choice.

1. **QEMU.** Clone [qemu-ipod-classic](https://github.com/davidmonterocrespo24/qemu-ipod-classic) (GPL-2.0; written against commit `1c33be8`) into `$QEMU`. `qemu/patch.py` adds a USB port and nothing else:
   ```
   python3 qemu/patch.py $QEMU
   mkdir -p $QEMU/build && cd $QEMU/build
   ../configure --target-list=arm-softmmu && ninja qemu-system-arm
   ```
2. **The firmware.** Copy `/Reprise/Firmware/reprise.bin` from your iPod and run `python3 prepare.py reprise.bin $EMULATOR`. It answers for four routines where the machine is not like an iPod yet; the file says which.
3. **The disk.** Make a FAT32 image of 128 MB with a folder `Reprise/Extensions`, take `Firmware-38.9.0.5` out of Apple's iPod software 2.0.5 (a zip file), and join them: `python3 $QEMU/tools/ipod_classic/mkdisk6g4k.py $EMULATOR/disk.img Firmware-38.9.0.5 fat32.img`.

## Then

```
export QEMU EMULATOR
./run.sh put ../../dist/wireless.rvx /Reprise/Extensions/wireless.rvx
./run.sh start
python3 desk.py $EMULATOR/run/usb --usb --servers 5 --spotify     # the Raspberry Pi's service
python3 remote.py $EMULATOR/run select wait:2 shot:menu           # a thumb, and run/menu.png
```

| | |
|---|---|
| `desk.py` | the service with pretended radios, music servers and Spotify, at the end of the cable. `--headphones FILE` writes down what Bluetooth headphones would get, `--tone` plays four tones, `--mornye PROGRAM` is a computer with Mornye that allows the iPod |
| `cable.py`, `usbport.py` | what Linux does with an iPod, for `desk.py`. `cable.py $EMULATOR/run/usb` alone is a computer that says nothing: see what *Automatic* and *Always On* make of it |
| `export.py` | gives the port to a Linux of its own over USB/IP: the virtual Raspberry Pi then runs the installed service and its own drivers against Apple's |
| `mailbox.py` | a way around USB, for an extension built with `make PORT=mailbox`. Quicker, and it tells faults in the screens from faults on the cable |
| `qemu/ipod_classic_usb.c` | the iPod's USB controller, as far as a device needs it |

**Not alone.** Put the other extensions of your iPod on the disk too (`run.sh put` for each), and some music. Extensions share the core's room for hooks, and what works alone can fail beside others: version 0.2.0 did (DECISIONS.md, 27).

## What it cannot tell

- The machine's clock and speed are not an iPod's: nothing about smoothness, battery or dropouts.
- Apple's disk mode with an empty disk image: it begins and does not end, with this extension or without. With a music library on the image it comes up, and ends when the cable goes.
- Whether Apple's code notices the cable each time. Here it misses one in every three or four that comes back after a few seconds, with this extension or without; pull it once more.
- The wheel moves one step for a key.
