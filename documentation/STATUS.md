# Status

What each part does, and on what it was seen to work. The report of the tests of this release is [TESTING](TESTING.md).

Three levels, never mixed:

- **Automatic**: the extension's own C code and the service together, on a PC (*PC*) and on a virtual Raspberry Pi 3B with virtual radios (*virtual Pi*).
- **Emulated iPod**: the real firmware with RepriseOS 0.5.5 in QEMU, so that Apple's own screens and USB driver take part.
- **Real**: one Raspberry Pi 4 Model B and one iPod Classic 7G with 44 extensions, driven through USB Debug or by its owner's hands. The number is the version it was last seen with.

| | Automatic | Emulated iPod | Real pair |
|---|---|---|---|
| Image: first start, next starts, radios, SSH by key, comes back by itself | builds; start on an emulated Pi 3 | | 1.0.0, from a file on the card |
| Installer on Raspberry Pi OS (Debian 13) | virtual Pi | | 1.0.0 |
| Loading in RepriseOS beside 43 other extensions | | yes | 1.0.0 |
| The link: Automatic, Always On, disk and back, a Raspberry Pi that restarts | PC, virtual Pi | yes | 1.0.0 |
| **One Now Playing** for the iPod, Spotify and Mornye, by every way in | PC | 40 changes | 1.0.0, all three |
| Music Recap, Playback Queue and others starting a song after a stream | | yes | 1.0.0 |
| **Spotify**: lists, covers, sound up to Lossless, likes, shuffle, repeat | PC, stand-ins | lists | 1.0.0, liking not |
| Spotify lets go when another source starts; pause keeps the session | PC, a stand-in | | 1.0.0 |
| *Get Spotify's Player* | PC, a stand-in | | fetched and started, as a command |
| **Mornye** and OpenSubsonic: library, Cover Flow, search, playlists, history | PC, virtual Pi | yes | 1.0.0, 7409 songs; Cover Flow and search 0.6.1 |
| Mornye Link: finding, by address, allowed or PIN | PC, Mornye's own server code | yes | 0.4 |
| Downloads from a server | PC | | 0.7.0 |
| Windows share, WebDAV | virtual Pi, PC | | - |
| **Sound** to the iPod's DAC, 16-bit, 44.1 and 48 kHz, through its equaliser | bit for bit, gapless | yes | bit for bit, 0.8.0 |
| The iPod's own songs and streams on **Bluetooth headphones** | virtual Pi | up to the cable | 0.5.0, WH-1000XM6 |
| **Sound Output** by itself and by hand; USB sound card | PC, virtual Pi | | 0.5.0 |
| Buttons on Bluetooth headphones | virtual Pi | | 0.5.0 |
| **Battery of headphones** | PC | yes | - |
| **Phone**: hands-free link, name, carrier, Siri offered, Phone row | PC | yes | 1.0.0, an iPhone |
| Phone: a call with speech, answer, decline, end | PC, virtual Pi (both codecs) | the screens | - |
| Phone: contacts, recent calls | PC | yes | asked and empty: *Sync Contacts* was off |
| Phone: Siri by voice | PC | | the iPhone took the command and stayed silent |
| **Wi-Fi**: search | virtual Pi | yes | 1.0.0 |
| Wi-Fi: joining (WPA2, WPA3, open), wrong password, loss, forget | virtual Pi | WPA3 | - |
| **Bluetooth**: search | virtual Pi | with a pretended radio | 1.0.0 |
| Bluetooth: pairing, forgetting, adapter gone | virtual Pi | | 0.5.0, pairing |
| Lock Screen with every source; connections in the status bar | PC | yes | 0.8.0; the Hold switch itself not |
| English and Dutch | in part | yes | English |
| Zero 2 W, 3, 5, Compute Modules | | | - |

## The first real iPod, version 0.2

An iPod Classic 7G with RepriseOS 0.5.5 and 43 other extensions got version 0.2.0. It loaded, its rows stood in Settings, and Module could be set. The cable did not work: with *Always On* the iPod went into Apple's *Connected* screen and stayed there. The same 44 extensions in the emulator showed the same, and why: DECISIONS.md, 27. Version 0.2.0 had only been tried alone.

Version 0.2.1 holds the cable beside all of them, first in the emulator and then on the iPod itself.

![Always On with a silent computer, with the Raspberry Pi's service, and a song from it](screenshots/always-on.png)

*Always On* in the emulator with those 44 extensions: with a computer that says nothing, with the Raspberry Pi's service, and a song that comes from it.

## What the emulator cannot show

- **Time.** An emulated processor is not an iPod's. How smooth Cover Flow is, how the wheel feels, and whether sound ever drops out can only be seen on one. With Linux' drivers in one emulator and the iPod in another the sound had holes: the network between the two lost and repeated packets. With the service beside the emulator it had none.
- **The connection itself.** The emulator's USB controller was written for this project from what Apple's driver does with it. A real one may differ.
- **What a computer does with the disk.** With a music library on the emulated disk, Apple's disk mode comes up fully and ends when the cable goes. No Mac or PC has read it there.
- **How fast pictures come.** They go in packets of 64 bytes, 512 for a cover. The virtual Raspberry Pi manages some 200 a second; a real port should do thousands.
- **Power, heat, the dock connector.**

**Start on an iPod whose music you have elsewhere.**

## Does not work, and why

- **Spotify's sound without Premium and Soloist.** Spotify offers no other official way. Without them a song says what is missing; another of Spotify's devices can be chosen under *Play On*.
- **Downloading from Spotify.** Only Spotify's own apps may.
- **Songs of playlists that are not yours**, more than ten search results: limits of Spotify's personal tier.
- **Next to another extension on the USB port**, such as USB Audio In or Extended USB. One can hold it; the menus then say *USB In Use*.
- **Networks with a user name** (802.1X), and login pages in hotels.
- **The microphone of headphones in the iPod's own jack**, and so calls and Siri through them. The iPod's USB sound goes one way for that, and nothing documented reads it.
- **Messages and notifications of a phone.** A hands-free unit gets calls, contacts and the phone's own assistant. More would take an app on the phone.
- **Small letters in a search.** Apple's Search writes capitals and finds without looking at case, so nothing is lost.
- **The letter that Apple shows over a list while the wheel spins fast.** Our lists scroll as fast, without that letter.
- **Shutting the Raspberry Pi down with the iPod.** Not built; see HARDWARE.md.
- **Tags of files on WebDAV and Windows shares.** Names come from the files, as reading tags would mean opening every file.

One screen is not Apple's: the QR code for signing in to Spotify. Apple has none.
