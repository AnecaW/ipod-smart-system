# Test report, version 1.0.0

28 December 2026. What was tested, on what, how, and what came of it. **Physical** is real hardware, **virtual** the virtual Raspberry Pi or the emulated iPod, **automatic** the suites. What nobody tried stands at the end, under *Not tested*.

## On what

| | |
|---|---|
| iPod | Classic 7G, 160 GB, RepriseOS 0.5.5 with 44 extensions, 1117 songs; its buttons pressed and its screen read through RepriseOS' *USB Debug* (`scripts/ipod_remote.py`) |
| Raspberry Pi | 4 Model B, 8 GB; its own Debian 13 (64-bit), and the image of this release |
| Phone | an iPhone, already paired by its owner |
| PC | Windows 11 with Ubuntu 24.04 in WSL 2 |
| Virtual | QEMU 8 `raspi3b` with Raspberry Pi OS, virtual radios and USB/IP; QEMU of `qemu-ipod-classic` with that iPod's firmware and set of extensions |

The `wireless.rvx` of the release is the file that was on the iPod at the end (SHA-256 `cef615b58a732a022f38e822d65b50cf12786fc2b869e30a579274a150d5bc40`), and the image is the one that ran on the Raspberry Pi. The image was tested with the extension as it was before the changes 8 and 9 below, which are on the iPod's side alone. All sums are in `SHA256SUMS` of the release.

## Automatic

| Test | How | Expected | Actual | |
|---|---|---|---|---|
| Suite on the PC | `scripts/test.sh`: service and extension in one, 160 tests | all | 159 passed, 1 skipped | pass |
| The same with address and undefined-behaviour checks | `ipod-asan.so` | nothing reported | 159 passed, 1 skipped, nothing reported | pass |
| Suite on the virtual Raspberry Pi | `integration-tests/run.sh`, with NetworkManager, BlueZ, PipeWire, mpv, Samba and hostapd themselves | all 43 | 43 passed in 9:59 | pass |
| Speech codecs, mSBC and CVSD | `test_phone.py` on the virtual Pi, which has libsbc | all 7 | 7 passed | pass |
| Protocol files up to date | `protocol/generate.py --check` | nothing to do | nothing to do | pass |
| Same source, same bytes | `scripts/build.sh` twice, `sha256sum` | the same sums | the same | pass |

The skipped test needs libsbc, which the PC lacks; it is the one repeated on the virtual Pi.

## Physical: the image

Started twice in a row from a file on the card (`image/try-on-a-pi.sh`), so that the owner's system stayed as it was.

| Test | How | Expected | Actual | |
|---|---|---|---|---|
| First start | start; look over SSH | fills the card, makes its keys, no failed unit | 17.8 s; 5.4 GB root out of 2.9; 0 failed | pass |
| Second start | restart | faster, the iPod comes along | 14.2 s; iPod there after 34 s from the kernel's start | pass |
| Both radios on by themselves | `rfkill` after both starts | nothing blocked | nothing blocked | pass (failed at first: 1) |
| Start without the network ready | journal of the service | Wi-Fi appears when NetworkManager does | *Wi-Fi adapter ready* | pass (failed at first: 2) |
| NetworkManager stopped and started | `systemctl restart NetworkManager` | Wi-Fi back in the menu | back after 2 s, no error in the journal | pass |
| Search for networks, on the iPod | Settings > Wireless > Wi-Fi | the networks around | three, with their strength | pass |
| Search for devices, on the iPod | Settings > Wireless > Bluetooth | the devices around | a phone in the room | pass |
| It ends well when it does not come up | `try-on-a-pi.sh`, a timer and the watchdog | back in the other system | back each time | pass |
| Idle: memory, processor, packages | `PERFORMANCE.md` | less than before | 244 MB for 394 to 459, 604 packages for 861 | pass |

## Physical: the iPod and the Raspberry Pi

| Test | How | Expected | Actual | |
|---|---|---|---|---|
| Installing the extension | copy to the iPod's disk, read back, restart | same sum; loads; no new crash report | so | pass |
| Local song, then Spotify | Music > Songs, then Spotify > Recently Played | Now Playing changes to Spotify's song and cover | so, *Spotify Lossless* under it | pass |
| *Now Playing* in the Main Menu while Spotify plays | choose it | Spotify's song, which plays on | so | pass (failed in 0.8.0: 5) |
| Back to a local song | Music > Songs | its title and cover; Spotify stops | so | pass |
| Spotify lets go | `active device` of Soloist after that change | no | no | pass |
| Pause keeps the session | Play/Pause twice | goes on, still the active device | so | pass |
| Music Recap after Spotify, on a fresh start | choose a song there | it plays | it plays | pass (failed at first: 6) |
| The Raspberry Pi restarts, iPod on it | restart | the iPod is back by itself | after some 20 s | pass |
| It restarts while the iPod is its disk | two starts with the service off, then on | the iPod is back by itself | 20 s after the disk was given back | pass (failed at first: 3) |
| Quota of Spotify used up | open Playlists | a sentence, not an error; other lists work | *Try again in 9 hours.*; Recently Played opened and played | pass (improved: 4) |
| Mornye, a real computer that had been paired before | Mornye > Songs, then Spotify, then Mornye | title, cover and sound of each | so, 7409 songs in the library | pass (covers failed at first: 8) |
| *Get Spotify's Player* | the service's own function, in an empty folder | fetched from Spotify, runs | 34 MB in 1.0 s, tells its version | pass |
| Phone: link | the paired iPhone chosen in Bluetooth | *Extras > Phone* appears | it appears, with name and carrier, and goes with the phone | pass |
| Phone: Siri | *Extras > Phone > Siri* | Siri listens | the iPhone took the command and opened no sound | **open** |
| Phone: contacts | connect | the names | none: *Sync Contacts* is off on it, the menu says where | not shown |
| Temperature, idle and playing | `vcgencmd` | far from 80 °C | 33 to 37 °C | pass |
| Supply | `vcgencmd get_throttled` | `0x0` | `0x50000`: too low a voltage, throughout | the supply, not the software |

### Long runs on the real pair

`ipod/tests/switching.py` goes to a source by the iPod's own menus, reads Now Playing, now and then pauses, skips or leaves and comes back, lets the music play on, wakes the iPod and reads again.

| Run | Changes | Right | Service's memory | |
|---|---|---|---|---|
| iPod and Spotify, 8 minutes each, 2 hours | 13 | 12, one reading empty | 56.4 to 57.1 MB | see below |
| the same, 1 hour 40 | 10 | 10 | 57.1 to 58.0 MB | pass |
| the same, 15 s each | 20 | 20 | | pass |
| iPod, Spotify and Mornye, 45 s each, with the final extension | 24 | 24 | 88.7 to 91.2 MB, with 5000 songs of a list in it | pass |

Over the first two runs, 3 hours 40 of music: 38 starts of a stream, none without sound, no break of the link, no error in the journal, 32 to 36 °C. The empty reading was looked into: with a picture taken at that moment the right song stood there and played; the tool had met a redraw of the time bar alone, and has more patience now. Spotify's place as the active device was free after each change to the iPod.

*Journal, one start as the iPod counts it:* `the iPod in 4 s of a song: {'packets': 4003, 'frames': 176532, 'dropped': 0, 'restarts': 0, 'blocks': 173, 'played': 173}`

## Virtual only

Seen to work there and not on real hardware in this release: joining Wi-Fi networks (WPA2, WPA3, open, wrong password, loss, forgetting), pairing and forgetting Bluetooth devices, a call with speech in both directions, a phone that goes during a call, an adapter that goes, a Windows share, and the image on another board: it starts on QEMU's Raspberry Pi 3B with 1 GB and without radios, no failed unit, and the service says that there is no Wi-Fi adapter.

Changes between sources in the emulated iPod: 40 in a row, Now Playing right each time.

## Found, mended, tried again

1. **Bluetooth stayed blocked in the image.** `systemd-rfkill` put back the state from before, after `ipod-boot` had unblocked it. *Journal:* `0 bluetooth hci0 blocked unblocked`. Masked in the image, and the switch given to the service's group (DECISIONS 69). Again, both starts: unblocked.
2. **No Wi-Fi when the service was there before NetworkManager.** *Journal:* `NetworkManager is not available: The name ... was not provided`. The service now hears when it comes, goes and restarts (68). A new test on the virtual Pi stops and starts it.
3. **The iPod stayed a charging disk after two quick restarts of the Raspberry Pi.** The state read from the iPod's memory: `stage READY`, with the disk ejected and nobody asked. Repeated at will with the old extension, `READY` and stuck; with the mended one `DISK`, then `FUNCTION`, and *iPod connected* (70).
4. **Spotify's quota.** Used up by the endless changes of an earlier long run. The service now keeps the time Spotify gives, does not ask before, says it on the iPod, and keeps the list of playlists for an hour (71). *Journal:* `Spotify's quota for /me/playlists is used up; it asks to wait 32310 s`.
5. **Now Playing went back to the iPod's last song** when opened from the Main Menu (58).
6. **The iPod restarted itself** when Music Recap started a song after Spotify. A data abort, twice in its crash reports. Found with breakpoints in the emulator (59); no crash report since.
7. **The speaker sign stood beside a song of Spotify's that did not play**, while a song of the iPod did. It follows Now Playing now; the suite looks for it.
8. **A cover did not come back** after another source, on the real iPod with Mornye, Spotify, Mornye (73). A new test failed before the change and passes since; again on the iPod: there.
9. **Sound lost just after a start.** The iPod's own count: `'dropped': 377` in the first 4 s, in 11 of 38 starts (72). Again: 0 in ten of ten.
10. **The PC suite itself crashed now and then.** The simulator wrote through a pointer it had not set. Found with a write-protected page; six runs in a row passed since.

In one run on the virtual Pi its two pretended Bluetooth adapters vanished, as BlueZ' emulator `btvirt` ended, and three tests with them. BlueZ and the service ran on. Those 15 tests passed right after, and all 43 in the full run after that.

## Not tested

Nobody has seen these on real hardware. They are built, and tested automatically where the tables say so:

- **A real call**: speech, *Answer*, *Decline*, *End*, the sound of it in headphones. **Siri** by voice. **Contacts** and recent calls with content.
- **The battery** and the **microphone** of real Bluetooth headphones, and their switch between music and calls. Bluetooth headphones and a USB sound card were last heard with 0.5.0, not with this release.
- **Joining a Wi-Fi network** from the iPod with a real access point. Searching was.
- **Writing the image to a card and starting from it alone.** It was started from a file on the card, by the boot loader's one-time start, with its own kernel, start files and root. The way from the card's own start sector was not taken.
- **Every board but the Raspberry Pi 4 Model B**: Zero 2 W, 3, 5, 400, 500, all Compute Modules.
- **Pairing with a Mornye** anew, and downloads (last with 0.7.0). Playing from one was tried.
- **The Hold switch**, a plug in and out of the iPod's jack, by hand.
- **Current** and battery life. **Loudness** and distortion with a meter.
- How it **looks and feels** in the hand: pictures were read from the iPod, motion was not judged.
