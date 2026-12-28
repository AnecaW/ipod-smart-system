# Decision log

Newest last. Each entry: what was found, what was chosen, what was left.

**1. One extension instead of four.** RepriseOS gives the USB port to one extension (`rv_usb_watch` has a single picker). Separate Wireless, Spotify and Mornye packages would need a shared library that owns the port, and each package its own copy of lists and keyboard. One package, separate source files.

**2. Class requests for messages, isochronous for sound.** `rv_usb.h` has one OUT endpoint. The core polls bulk OUT once per scheduler tick and moves isochronous packets in its interrupt handler, so sound must have the endpoint. Endpoint 0 accepts class requests of 64 bytes, on paper enough to bring a 29 KB cover in well under a second; an iPod has yet to show it. Serial over USB would have needed the same endpoint. *Left:* one bulk pipe for both.

**3. A standard sound card.** UAC 2.0 with two fixed clocks works with Linux' own driver: no kernel module on any Raspberry Pi. Class writes reach only interface 0, so a programmable clock is impossible; two alternates, one per rate, replace it.

**4. The iPod's DAC, at the file's own rate.** `rv_pcm` plays a ring that the host fills and follows the host's clock. Hi-res files are converted to 16-bit 44.1 or 48 kHz: what the DAC takes. *Left:* sending compressed files, because the extension cannot give Apple's decoder a stream.

**5. Eight seconds, then a disk.** A Raspberry Pi looks like any computer until it speaks. *Automatic* waits for its first message and otherwise becomes a disk, so iTunes and Finder keep working. *Always On* for a built-in Raspberry Pi. Who changes the setting with a computer on the cable sees it at once: from *Always On* to *Automatic* or *Off*, and the computer has the disk.

**6. Python for the service, C programs for the work.** The service waits for networks and people. Decoding is mpv's, mixing PipeWire's. Every package comes from Debian; nothing is compiled on the Raspberry Pi. *Left:* Mornye's Rust backend as a library. Its servers' half, `crates/link`, is built for a desktop app that serves, not for a client; its player sits in the Flutter app. The protocols were read from its source and written anew, and are tested against `crates/link` itself.

**7. Mornye's servers, not its downloads.** Mornye reaches OpenSubsonic, SMB and WebDAV servers and pairs with a computer. Those work here. Its providers and downloader are not used.

**8. A proxy between mpv and the servers.** It hides passwords from mpv's command line, pins certificates, resumes after a break and fetches the next song's beginning early.

**9. Official Spotify only.** The Web API gives lists and remote control and never sound. Sound comes from Soloist, which Spotify released for personal use on Linux. *Left:* librespot and other reimplementations: they are not a way in that Spotify offers. Without Soloist the iPod controls another device and says so. Spotify's policy also asks that its content is not mixed with another service's: it is its own app and one service plays at a time.

**10. Spotify's keys through a page on the phone.** A Client ID of 32 characters and an API key are no work for a clickwheel. The iPod shows a QR code; the page lives ten minutes at a random address over HTTPS.

**11. No Wi-Fi password on the card in clear text.** NetworkManager writes them so. The service gives NetworkManager profiles that live in memory, and keeps the secret encrypted (AES-256-GCM); for WPA2 the derived key, not the password. The key is on the same card: this protects against a copied file, not against someone with the card. A Raspberry Pi has no secure element for more.

**12. Text on Apple's own strip of letters.** *Replaces a keyboard of 3 rows by 9 letters.* Apple's Search has a way to write with the wheel, and whoever has an iPod knows it: the wheel to a letter, the center button, Next for a space, Previous to delete. Passwords, names and addresses are written on the same strip, with keys at its left end that turn it to capitals, digits and signs; Play turns it too, and holding the center button is Done. `ipod/tests/keyboard_layouts.py` counts what that costs: 0.81 s a letter against 0.64 s on a grid. *Left:* that grid. It was faster and looked like nothing Apple made.

**13. Apple's screens themselves, not copies of them.** *Replaces Cover Flow, Now Playing and a keyboard of our own.* Where the iPod has a screen for something, that very screen is used and asked for our contents:

| Screen of Apple's | Shows | How |
|---|---|---|
| Now Playing, the row in the Main Menu and the symbol beside the battery | the Raspberry Pi's song | a copy of the player's table of methods answers while the Raspberry Pi plays (`apple_player.c`) |
| Cover Flow, with covers that turn | albums (servers too, until 0.3.0; see 29) | its model, its controller and the view with the covers (`apple_flow.c`) |
| Search | Spotify and Mornye, while one types | its service, its controller and the strip's alphabet (`apple_typing.c`) |
| the rows of Albums, Artists, Playlists and an album | the same things on a server | the style of the row in the list's resources (`apple_lists.c`) |
| dialogs, waiting, Settings | the rest | RepriseOS' API, which builds them out of Apple's |

Each table is compared with what it should hold before it is touched, and put back when the extension goes. When one does not match, the extension falls back to a plain list. *Own drawing is left in one place:* the QR code for signing in, for which Apple has no screen.

**14. Two virtual iPods.** The simulator (`ipod/simulator`) compiles the extension's sources unchanged and imitates RepriseOS' API and what Apple's screens ask, so the C code runs in every test, also with address and undefined-behaviour checks. It cannot say how a screen looks or whether Apple's code goes along. That takes the emulator (`ipod/emulator`): QEMU with the firmware of one's own iPod and RepriseOS on it.

**15. Bluetooth plays what the Raspberry Pi streams.** The iPod's own library cannot go to Bluetooth headphones: the extension API has no way to take the sound of Apple's player out of the iPod. *Until 0.3.0; see 28.*

**16. A connection without polling.** The kernel's hotplug events wake the service; the iPod sends a message when something is wanted. mpv leaves after a minute of silence or two of pause (it keeps PipeWire awake at 3 % of a core, and Play goes on at the same place), Soloist after ten, a Bluetooth search ends after 45 seconds, Wi-Fi power save is on.

**17. A search stays open for late networks.** A radio that just came up reports networks one by one. The list counts as ready when it stops growing, and later ones still join it for 45 seconds. *Found by* the virtual access points.

**18. The sound follows headphones that connect.** Also when they connect by themselves. When they go, the music pauses and does not jump to the iPod's jack. A song that was still starting did, until 0.2.1: the pause now counts for it too. *Found by* a test that failed now and then on the virtual Raspberry Pi, whose player is slow to start.

**19. For RepriseOS 0.5.5, with the port's code inside.** The newest release has API 2.21. `rv_usb.h` and `rv_pcm.h` came with 2.37, which no release has yet, so an extension that asks for it is turned away by every iPod that is out there. The extension asks for 2.21 and brings the core's own USB and PCM code with it, made to go without the core's hooks (`port_own.c`, `port_own_function.c`, `port_own_sound.c`; see 27). On a core with the API that part stays unused. *Found on the way:* Apple's handler for isochronous packets clears the mark by which a packet is told from the one of a frame later, so the packet's own interrupt has to be served before Apple's.

**20. Numbers count for one session.** The Raspberry Pi numbers its lists, and a service that starts afresh numbers them anew: an open list then showed another one's rows. WELCOME names the session; another one sends the iPod back to its Main Menu, as a sync does.

**21. A song first, its list after.** A song out of a list of 1200 used to queue the 200 around it. Now the 40 that are at hand start at once and the whole list, up to 5000, follows while the song plays, so "501 of 1200" is right and Shuffle draws from all of them.

**22. The iPod's Shuffle and Repeat are the only ones.** They stand in Settings and in Now Playing. A song that is chosen carries them along, and a change in Now Playing goes to the Raspberry Pi. *Albums* shuffles by album with Mornye. Spotify has no such order and plays the album through.

**23. A song that already plays goes on.** Choosing it again in the list it came from opens Now Playing and starts nothing: so do Apple's lists.

**24. Apple's fonts hold the characters of the iPod's own songs.** After a sync Apple draws the characters that occur in the library, and others show as nothing. The titles that come in are looked through, and Apple's code is asked to draw what is missing (`glyphs.c`).

**25. The length of a list the server does not tell.** OpenSubsonic pages through albums without a total, and a scroll bar that grows is no scroll bar. The service looks where the list ends, in one request for up to 310 albums and by halves beyond that, and the first rows wait for it 0.3 seconds at most.

**26. A USB port for the emulator.** Whether Apple's USB code goes along with ours cannot be read from the sources. `ipod/emulator/qemu/ipod_classic_usb.c` adds the iPod's USB controller to the emulator, as far as a device needs it, and a socket for a host. So the real path can be walked: the iPod comes as Apple's disk, the extension has it come again as Wireless, and messages, covers and sound go through Apple's driver.

**27. No hooks at places without a name.** RepriseOS 0.5.5 has room for 256 hooks and keeps 248 for places it knows by name. The other eight are for all extensions together. Version 0.2.0 wanted seven of them. Beside Folder Sync (five) and Skip (two) there was no room: Folder Sync did not start, and Wireless could not hold the cable, so the iPod went into Apple's *Connected* screen, also with *Always On*. *Found on* the first real iPod this extension ran on, and repeated in the emulator with the 44 extensions of that iPod; until then it had only been tried alone. Since 0.2.1 it takes none of the eight:

| Was a hook | Is now |
|---|---|
| Apple's request for the disk | one of the events the app hears: a copy of its table of methods, put there when the first message comes |
| Apple's USB loop, and what a computer reads from the iPod | the loop's own things, lent ours between two of its rounds: the objects in its slots, their order, two strings, the device class. An option of Apple's (`usb_swap_configs`) makes it offer one configuration |
| the text of a key on the strip of letters | the answer of our alphabet: it gives the text itself and goes on behind Apple's lookup |
| the picture of a cover | a copy of the view's table: the covers get their pictures before a frame is drawn |
| the loader of covers | a provider that is not there, at a place that has a name |

*Left:* asking RepriseOS for names for those places. Better for everyone, but every iPod would have to wait for a release. *Also:* when another extension does have the port, the menus now say so.

**28. The iPod's sound settings for every song, and every song on the headphones.** *Replaces the second half of 15.* A stream used to go past Apple's equaliser to the DAC, and to headphones without touching the iPod at all. The iPod's own songs could not reach headphones. Now there is one way for everything:

- The Raspberry Pi always plays to the iPod. There its samples go through Apple's own effects, with the preset chosen in Settings, and through the other extensions that change the sound, before the DAC gets them.
- With headphones on, the iPod sends that same end result back over a bulk endpoint, and the Raspberry Pi hands it to them. The jack is silent.
- What the iPod plays from its own disk goes the same way.

*The price:* a song from a server crosses the cable twice, and starts some tenths of a second later on headphones. The clocks of the iPod and of the headphones differ, so now and then a frame is left out or repeated. A sample that crosses Bluetooth is compressed anyway. *Left:* imitating Apple's equaliser on the Raspberry Pi: a copy that would never be quite the same, and nothing for the iPod's own songs.

**29. Servers in a list.** The listener asked for it. Cover Flow stays for albums, inside a server. `Remove Server` is a row of that list, beside the long press that was there.

**30. Pairing with Mornye by its address.** Mornye 5.6 can ask its owner to allow a device, where both sides show the same six digits. So an IP address is enough, without a port: the iPod tries the twenty that Mornye may use. When the owner has the window with a PIN open, the iPod asks for that PIN. Neither side is trusted before both have agreed.

**31. Every list twice.** RepriseOS keeps one title and one count for a screen's name. A list over another of the same look (a folder in a folder, the servers to remove over the servers) showed the other's title and too few rows. Each look now has two names that take turns. *Found in* the emulator; the simulator did not know, and now stops when a list opens over itself.

**32. What stands under a picture is about the picture.** All of them had the name of the Raspberry Pi. Now: the account for Spotify, the server for Mornye, the number of songs beside a library, the network for Wireless.

**33. Spotify's own icon.** Its guidelines ask for it beside what comes from Spotify and allow the icon alone as an app icon. It is used as they give it: green on black in the Main Menu, white in Settings, without the bevel the others have. It is not under this project's licence.

**34. In the order the listener did it.** Everything that has to do with playing goes through one lock at the Raspberry Pi, and the iPod does not let older news undo a press of Play. *Found by* the shorter wait of the extension (12 ms while something is asked, 40 before): Next went astray while a song was still being found and emptied the queue, and Play after a pause became a pause. mpv's events now count for the file they are about.

**35. A third of a second for headphones.** Four blocks waited before the first one played, less than aplay's own buffer, so every delay beyond that was heard. Now fourteen wait, and a block is stretched instead of repeating a frame. A search for devices ends when headphones connect, and LDAC and aptX HD are left out: Wi-Fi and Bluetooth share an antenna on these boards.

**36. The iPod counts the sound.** Whether samples reach it could only be guessed from outside. It now tells how many packets came and what it did with them, and four seconds into a song the journal has that. When none came, the players are led to the iPod once more, with the state of the sound card in the journal.

**37. Two faults that only the real chip had.** Measured on an iPod Classic 7G on a Raspberry Pi 4, through USB Debug and usbmon.

- *No sound at all.* An isochronous endpoint hears the even or the odd microframes, and the Raspberry Pi 4 sends in the odd ones. The extension began with the even ones and could not change: the controller lets an OUT endpoint go only while a global NAK is on, which the code left out (RepriseOS' own `usb_function.c`, where it comes from, leaves it out too). Now it asks for that NAK, looks for the right microframes within some milliseconds and remembers them.
- *Lists that stood on "Loading...", and hiccups on headphones.* The task that sends waited with a time limit on Apple's semaphore. A post that comes just as the limit runs out leaves the count one too low, and the next post then wakes nobody: a message lay there until another followed. Now the USB interrupt wakes the task and nothing waits with a limit.

The emulator's USB chip did neither. It now refuses to let an endpoint go without the NAK and sends in the odd microframes, and 0.4.0 is silent on it as it was on the iPod.

**38. The sender goes before the background.** At the lowest level it got no turn for up to 0.33 s when a song began. One level below Apple's USB task the longest gap was 37 ms, and sixteen blocks wait instead of six.

**39. Outputs as on a phone.** What connects gets the sound; what goes takes the music into a pause, and the iPod's own jack never starts to play by surprise. The listener chooses another one in *Sound Output*, also from Now Playing. Just after a start only the output that was used last takes the sound. Each keeps its own volume. A USB sound card gets the sound by the same way as Bluetooth headphones, through the iPod's equaliser (28).

**40. Buttons go through the iPod's player.** BlueZ gets a player in the form of MPRIS, and USB headphones are read as the keyboards they are. The Raspberry Pi only passes the button on: the iPod asks Apple's player table, which knows whether its own song or one from elsewhere plays. *Found in* the virtual Raspberry Pi: Raspberry Pi OS gives every input device to the group `input` after our own rule, so the rule is now final (`:=`).

**41. A Raspberry Pi that starts later than the iPod.** With *Automatic* the iPod is a disk by the time the service runs, and stayed in Apple's *Connected* screen. The service now ejects that disk, unless it is mounted, and after an ejection with the cable in the extension asks the computer once more. A computer that ejects and stays silent gets a charging iPod, not a circle. *Tried* on an iPod Classic 7G and a Raspberry Pi 4: back some 43 s after the Raspberry Pi's start.

**42. A Spotify song never starts in another room by itself.** Without Soloist the Web API's Play went to whichever device was active, a phone or a computer. Now a song plays on this iPod or says what is missing. Another device only plays when it was chosen under *Play On*. Soloist runs as long as the iPod is there, so a phone finds it in its list too: 25 MB of memory and next to no processor time.

**43. Another order is made here.** Spotify's Web API and OpenSubsonic give a list in their own order. For another one the Raspberry Pi reads the whole list once, keeps it for ten minutes and sorts it as Apple does, without articles and accents. The choice is kept for each list. *Sort By* stands in the menu under the center button and opens two rows that change their value, as Apple's Settings do; there is nothing new in the lists themselves. A song started from such a list goes to Spotify with the 100 songs around it, as Spotify does not know that order.

**44. Covers beside songs.** Apple has a style of row with a picture and no arrow; the song lists of Mornye and Spotify now use it, with the speaker at the song that plays. An album keeps Apple's list of titles. *Artwork in Lists* turns it off.

**45. Play on the iPod means the iPod.** When a phone has taken Spotify over, Play goes on with the song on the iPod's screen, from where it stopped, on the iPod. Another device only plays when it was chosen under *Play On*, and headphones that are connected end that choice.

**46. What can be set about quality, and what not.** Soloist chooses Spotify's quality itself and has no option for it; the iPod shows what it gets. Its volume normalization can be set. Mornye and OpenSubsonic servers turn a song into MP3 on request (*Streaming Quality*). LDAC and aptX HD, left out in 35 for boards on Wi-Fi, are behind *Bluetooth Quality: Best*.

**47. Likes need a new permission.** Versions before 0.6 asked Spotify only to read the library. Rather than ending those sign-ins, *Sign In Again* appears in Spotify's settings until the permission is there.

**48. Spotify's quality is set in Spotify's app.** Corrects the first half of 46. Soloist's preferences have a quality, and other projects write it. On Soloist 2.1.1.16 it no longer counts: with 2, 3 and 4 in it (normal, high, very high) songs came as lossless each time, which is what Spotify keeps for this device at its own side. Its app sets that, for each device: the list of devices, *iPod*, the quality. Projects that set it by themselves do so through an interface Spotify has not opened, with keys that are not theirs; this one does not. The iPod shows what it gets, and *Sound Quality* says where to change it.

**49. Spotify's own words in Apple's bar.** The bar that Select leads to in Now Playing has *Off, Repeat, Shuffle* over a song of Spotify, and Apple's *Off, Songs, Albums* over all others. Apple's view has room for three, fixed in its record. The choice goes to Spotify alone: Apple's code would store it as the iPod's own Shuffle, for all its music, so the mark that makes it do so is taken away. Spotify's choice is kept for the next list. *Smart Shuffle* cannot be turned on from here, as neither Soloist nor the Web API has a command for it; when a phone turned it on, the third word says so.

**50. Apple's power control is told of our music.** The iPod decides by itself when its screen goes dark and what follows. It only knew of its own player: two minutes after the light went out it paused our music and showed the battery. The states and events of that part of the firmware were read, and the extension now sends the two that Apple's player sends, *plays* and *plays no longer*, looked at twice a second. For a while it also asked for Apple's own lock screen after a minute in the dark, the clock with the play symbol. That covered the Lock Screen extension, so since 0.8.0 it does not: our music is treated as the iPod's own. Without music the battery comes as it always did.

**51. Downloads are on the Raspberry Pi.** An extension cannot add songs to the iPod's own library, and its disk is not to be written by two at once. The Raspberry Pi has room and plays them without a network. A song that is there plays from there in whichever list it is chosen. The file is the server's own, whatever *Streaming Quality* says. **Songs of Spotify cannot be downloaded:** Spotify allows that in its own apps alone, Soloist has no command for it, and taking the stream apart is against its terms. Soloist does keep up to 2 GB of what was heard, for itself, now on the disk instead of in memory.

**52. A new mpv counts from one again.** After a long pause mpv is started anew and its first file has a number that an earlier one had. The player took the song for one that sounded already and began it from the top. The numbers now go with the mpv they came from.

**53. Nothing is told of an empty queue.** Where mpv took more than ten seconds to start, the first of its reports went to the iPod as *nothing plays*, and Now Playing closed just before the song began. This was the one test on the virtual Raspberry Pi that failed right after it had started, in 0.6.1 as well, and it was not the slowness of the set-up.

**54. Lock Screen, changed.** The extension of that name by Dr.RetroMod asked Apple's player by the address of its functions and not through the table of methods where our song answers. The current song could be answered for even so; its position, its cover and whether it plays could not, short of replacing Apple's player object. So `ipod/extensions/lock-screen` is a copy of 1.2.0 (GPL-3.0-only) that asks through the table, called 1.2.1; two files differ. Its settings stay. A newer version from the catalog replaces it, unless its author takes the change over. Our side gives the cover as Apple's code hands it out and a song ID that changes with every song.

**55. The connections stand in Apple's status bar.** Its parts are chained: battery, play symbol, the lock of the Hold switch, title. The lock's view is empty most of the time and as wide as its picture. It is given a wider size and draws the icons left of the lock, through a copy of its class's table, so Apple's layout makes the room and moves them in transitions. No hook is needed, and Battery Percentage keeps the battery's view to itself. The title goes first: in the half bar beside a menu an icon that does not fit is left out. With a cable in, the Ethernet icon takes the place of the Wi-Fi one, as NetworkManager prefers it. The icon is the one macOS uses for Ethernet, drawn anew (`scripts/status_icons.py`).

**56. Nothing is compressed between the two.** Both ways it is plain PCM: 16 bits, stereo, 44.1 or 48 kHz. That is all the iPod's USB sound function takes, so 24-bit songs are rounded and higher rates converted, once, at the Raspberry Pi. Measured on the real pair with Spotify Lossless: 12 of 12 pieces of 512 frames read from the iPod's memory were the same, bit for bit, as what PipeWire had sent. Bluetooth headphones are another matter: every A2DP codec compresses, LDAC at up to 990 kbps the least. *Volume Level* is no compression, but it does change the numbers; *Off* leaves them.

**57. One session has the sound, as on an iPhone.** On iOS one app's audio session is the one of Now Playing; another that begins to play interrupts it, and a cable pulled out pauses ([interruptions](https://developer.apple.com/library/archive/documentation/Audio/Conceptual/AudioSessionProgrammingGuide/HandlingAudioInterruptions/HandlingAudioInterruptions.html), [routes](https://developer.apple.com/documentation/avfaudio/responding-to-audio-route-changes)). Here the owner is `Hub.active` on the Raspberry Pi, and on the iPod whichever table of methods Apple's player has. Three things may own it: the iPod's own player, Mornye, Spotify. Whoever starts a song takes it; the one before pauses, keeps its song and place, and lets go of what it held. Headphones that go pause it; new ones get the sound and it plays on. A call or Siri interrupts it, and it goes on afterwards only when it played before.

**58. Now Playing asks for song -1.** Opened from the Main Menu it tells the player to play the current song again, through the table for the screens (slot 0xa4) that 0.8.0 left to Apple. So Apple's player went on with its own last song and Spotify's was gone from the screen. Both tables answer now: -1 is the song that is there.

**59. Emptying the playing list must leave a source.** Music Recap, Playback Queue and iAP2 start a song by emptying Apple's playing list first. Apple's code for that asks whether the player stands still, and if not, stops it, which empties the list on its way. While our song plays our table said it does not stand still; the stop then found Apple's player idle and did nothing. Its next song began without a source: a data abort, twice on the real iPod. Our stop now empties the list itself when Apple's player is idle. Found with breakpoints in the emulator, on the iPod's own set of 44 extensions.

**60. Spotify is let go, not only paused.** Pause keeps the session: Play goes on at once. When another source starts, or the iPod's own song, Soloist gets its own command `deactivate`; Spotify then shows no active device and a phone or a speaker can take over. The song and the place are kept here, and Play takes the session back. An event of a song that another device plays changes nothing on the iPod.

**61. Spotify counts how often one asks.** Its quota for personal apps ran out during the tests of this version, for hours. Answers about lists are kept, without what is not shown, for ten minutes; a list that was just open costs no request, also after a restart. When Spotify refuses or is out of reach the last answer stands in, however old. Signing out deletes them.

**62. A hands-free unit of our own.** PipeWire has the profile (HFP) and an interface for calls, but no command for Siri. `phone.py` registers the profile with BlueZ, as BlueZ means it to be done, and speaks its commands: who calls, answer, hang up, dial, voice recognition (`AT+BVRA`), and Apple's published question whether Siri is on (`AT+APLSIRI?`). Speech is at 16 kHz where the phone agrees (mSBC, by libsbc) and at 8 kHz otherwise. PipeWire keeps the other half of the profile, for headsets. No app is needed on the phone. **Siri answers in the phone**, never here; an assistant of another phone answers to the same command.

**63. No microphone, no Answer.** The Raspberry Pi hears through Bluetooth headphones in their mode for calls or through a sound card on USB. The microphone of Apple's headphones in the iPod's own jack cannot be reached: the USB function has no way back for it, and none is documented. Without a microphone the iPod shows who calls and offers *Decline*; Siri and dialling are left out, and the phone is refused when it wants to send the call here, so that it keeps it itself. Headphones make music (A2DP) or calls (HFP), never both; they are switched for a call and back after it.

**64. Contacts stay in memory.** They come through the phone book profile (PBAP) with BlueZ's own program for it. An iPhone answers with an empty book until its owner turns on *Sync Contacts*; the menu says where. They are read when the phone connects, never written to the card, and gone when it goes. Numbers are matched by their last nine digits.

**65. The battery is what the headphones say.** Over the line for calls, by the two ways headphones have (`AT+BIEV`, Apple's `AT+IPHONEACCEV`), or by the battery service of Bluetooth LE; BlueZ gathers all three. PipeWire only opens that line when it may act as a phone, so it does since 1.0.0. No value, no line on the iPod: nothing is estimated. Sony's own protocol, which its app uses, is not published and not used.

**66. As loud as is clean.** Full scale is never passed and never left without need. The stream to the iPod is at 0 dB and the wheel turns Apple's own amplifier, after the equaliser; at a sound card on USB 100 % is 0 dB, its own control where it has one (PipeWire takes no more than that). Nothing is amplified in software, so nothing clips here. *Volume Level* of Spotify is **Off** from now on: its *Normal* turned loud songs down by about 8 dB. Two things are the iPod's own: its equaliser stands before its amplifier, and what a preset that raises a band does to a song at full scale was not measured here; and an iPod sold in Europe has a volume limit of Apple's, for which RepriseOS has an extension of its own. More than the amplifier gives cannot be had by software.

**67. One image for every board.** Raspberry Pi OS boots all 64-bit boards with one kernel set; what differs stands in `config.txt` in a part for each board. All else is found out while it runs. The image is Raspberry Pi OS Lite with a list of what to keep (`image/keep.txt`) rather than a list of what to remove: a new base cannot bring something along unseen. No account has a password, and SSH runs only while a key lies on the boot partition. Spotify's player may not be passed on, so the iPod fetches it from Spotify when asked (*Get Spotify's Player*).

**68. The service does not wait for the network, nor for the iPod's disk.** Two things held up a start. Linux loads its next driver only after the disks it has just found are there, and one of those is the iPod, whose disk must first turn: `module.async_probe=1` ends that wait. And a user's services wait for NetworkManager, which reads its settings through netplan for three seconds: the unit that says so is copied without that line. The service therefore starts before NetworkManager and hears on D-Bus when that comes, goes or restarts. 23.8 s became 17.8 s for the first start of a card, 16.5 s became 14.2 s for the others.

**69. The radio's switch is nobody else's.** Raspberry Pi OS keeps both radios blocked until somebody sits at a keyboard, and systemd stores that and puts it back at every start, after ours had unblocked them. In the image systemd no longer does (`systemd-rfkill` is masked): NetworkManager and the service remember what the listener chose. The switch itself, `/dev/rfkill`, belongs to the service's group.

**70. Apple's disk mode may outlive a cable.** A Raspberry Pi that restarts while the iPod is its disk takes the power off the cable for a moment. The extension then took the computer for gone and stopped looking, while Apple's disk mode went on and served the next start without asking the app. The service ejected the disk, and nobody was there to come back: the iPod charged until the cable was pulled. Found on the real pair and made to happen at will there, with the service off for two starts. The extension now keeps looking for as long as Apple's disk mode runs.

**71. When Spotify says how long, that long.** A refusal for the quota (61) comes with a time, nine hours the first time it was read. It is counted for each kind of request: with the list of playlists used up, all others still answered. The service keeps that time over a restart, does not ask before, and the iPod says how long it takes. The list of playlists itself is kept for an hour instead of ten minutes. [Spotify's page on it](https://developer.spotify.com/personal/documentation/web-api/concepts/rate-limits-personal).

**72. While nothing plays yet, the oldest sound makes room.** After a song of the iPod its output takes up to half a second to begin again, and the ring from the Raspberry Pi holds 93 ms. New packets were dropped meanwhile, so the song began with old sound and then jumped: 11 of 38 starts on the real pair lost packets that way. Now the oldest go until the output begins. The song starts as late as before, without a hole; none of the next ten starts lost one.

**73. Two covers, and the one in reserve may be the right one.** Apple's screen draws from the memory a cover came in, so the next comes into the other. When that other already held the wanted cover, nothing was asked for, nothing came, and nobody showed it. It is looked at now as well as asked for.
