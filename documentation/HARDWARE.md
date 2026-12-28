# Hardware

**Tested: one Raspberry Pi 4 Model B (8 GB) and one iPod Classic 7G.** For the other boards this page says what the image does for them and why it should work. Nobody has tried it on them for this project.

## Boards

It takes a 64-bit processor, a USB port as host, and about 200 MB of memory for the service with a player. One image serves them all: Raspberry Pi OS has one set of kernels and a description of each board, the firmware picks the right ones, and `config.txt` has a part for what differs.

| Board | The port for the iPod | Radio | In `config.txt` | Level |
|---|---|---|---|---|
| **4 Model B** | any USB port | Wi-Fi 2.4 and 5 GHz, Bluetooth 5.0 | - | **tested**: image and installer, with the iPod |
| 400, 4 Model A | any | the same | - | the same chip and drivers; not tried |
| 3 Model B, B+, A+ | any | Wi-Fi, Bluetooth 4.2 | - | image and service ran on QEMU's 3B, without radios; no real one |
| Zero 2 W | its data port, with an OTG adapter | Wi-Fi 2.4 GHz, Bluetooth 4.2 | `[pi02]` makes the port host | not tried; 512 MB |
| **Compute Module Zero** | USB on the carrier | by variant | `[cm0]` makes the port host | not tried; the likely one to build in |
| Compute Module 3, 3+ | USB on the carrier | none: USB adapter | - | not tried |
| Compute Module 4, 4S | USB 2.0 on the carrier | by variant (4S: none) | `[cm4]` puts it on the faster controller | not tried |
| 5, 500 | any | Wi-Fi, Bluetooth 5.0 | `[pi5]` | not tried; draws the most |
| Compute Module 5 | USB on the carrier | by variant | `[cm5]` makes the port host | not tried |
| Zero W, 1, 2 (first) | - | - | - | no: 32-bit |

Nothing in the service asks which board it is on. It asks the system what is there, while it runs: without Wi-Fi or Bluetooth that menu says so and the rest works; adapters and sound cards on USB may come and go. The boards' own sound outputs, camera and display are off in the image, as nothing uses them.

**A carrier of your own** needs: USB D+ and D- of the module to the iPod's dock lines, 5 V as below, the SD card or eMMC, and an antenna. No GPIO, I2S, I2C, SPI or display is used: the iPod is the display, the wheel and the DAC. Nothing has to be configured for it beyond the part for the module.

**The supply matters.** The Pi 4 used here reported *undervoltage* throughout (`vcgencmd get_throttled` says `0x50000`), on a supply not made for it. It worked, but the processor may be slowed and USB devices lost. 5.1 V and 3 A for a Pi 4, 5 A for a Pi 5, 2.5 A for a 3 or Zero 2 W with accessories.

## iPod

iPod Classic 6G, 6.5G and 7G are what RepriseOS supports; the 7G is the target. The link runs at USB 2.0 full or high speed through the dock connector.

What the extension takes of the iPod's 64 MB: about 97 KB of code and data while loaded, and up to about 450 KB while Cover Flow is open with a song playing, given back when it closes. PERFORMANCE.md has the details.

## Building it in

- The iPod must see USB data and 5 V on its dock lines, or charge apart from the Raspberry Pi. **The iPod charges from USB**: a Raspberry Pi fed by the iPod's battery that offers 5 V back to it would charge the battery from itself. Feed only what USB needs to detect a host, or cut VBUS after detection. This needs a circuit and a measurement; the software cannot solve it.
- Set Module to *Always On*. The iPod waits on the bus for as long as the Raspberry Pi needs to start; two minutes were tried in the emulator. With *Automatic* it becomes a disk after eight seconds, and Apple's code takes 20 s to come back from that: that is most of the half minute after a start.
- Power that goes while the card is written can spoil it. The image writes little: its journal stays in memory, no updates come by themselves, and what is to be written waits 15 seconds and goes together. The file system keeps a journal and is checked at the start. Shutting down with the iPod is not built: the iPod gives no signal that it turns off.
- An aluminium and steel case weakens both radios. Plan an antenna outside the metal.
