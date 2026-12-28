# The link between the iPod and the Raspberry Pi

Version 1.7. The numbers live in one file, `protocol/schemas/protocol.toml`. `protocol/generate.py` writes `ipod/protocol/link_protocol.h` and `raspberry-pi/ipodlink/protocol_ids.py` from it; `--check` fails when either is out of date. This page is the only thing the two halves share: neither knows how the other is built.

## Transport

The iPod is a USB device and the Raspberry Pi its host. RepriseOS' `rv_usb.h` (API 2.37) gives an extension one OUT endpoint (`0x02`), one IN endpoint (`0x83`), class requests on endpoint 0 of at most 64 bytes outward, and 247 bytes of descriptors. For a RepriseOS from before that API the extension brings the core's own code with it, so both look the same on the cable. Isochronous packets are served in the interrupt handler and bulk ones once per scheduler tick, which is too slow for PCM. That decides the split:

| What | Way |
|---|---|
| Messages to the iPod | class requests to interface 0, up to 64 bytes each |
| Messages to the Raspberry Pi | 64-byte packets on interrupt endpoint `0x83` |
| Sound to the iPod | USB Audio 2.0, isochronous, on `0x02` |
| Sound from the iPod, for Bluetooth headphones | bulk endpoint `0x81`, since 1.1 |

The configuration holds three interfaces:

| Interface | Class | |
|---|---|---|
| 0 | `0xff / 0x49 / 1` | messages, endpoint `0x83`; sound, endpoint `0x81` |
| 1 | audio control, UAC 2.0 | two fixed clocks |
| 2 | audio streaming | alternate 0 silent, 1 = 44.1 kHz, 2 = 48 kHz; 16-bit stereo |

Fixed clocks, one per alternate, let Linux' own `snd-usb-audio` pick the rate: an extension only receives class writes for interface 0, so a host could not have set a programmable clock.

### Class requests on interface 0

| bRequest | Direction | |
|---|---|---|
| 1 SEND | out | one segment. `wValue` = segment number, bit 15 on the last |
| 2 INFO | in, 8 bytes | major version, minor version, inbox size (u16), damaged messages so far (u32) |
| 3 RESET | none | the host starts afresh: both sides forget half a message, the iPod says HELLO |
| 4 SOUND | in, 32 bytes | since 1.2, what became of the sound, eight u32: packets and frames that came, packets without room, fresh starts of the endpoint, blocks the output asked for, blocks with the stream in them, frames in the ring, and streaming (bit 0) with the rate above bit 8. An older iPod stalls |

**A stall on SEND means that the inbox is full.** The host repeats that same segment after 4 ms, for at most 4 seconds. Nothing is lost and nothing is acknowledged a second time: the control transfer's own handshake is the acknowledgement.

### Packets from the iPod

Byte 0 is the packet's number within its message, bit 7 on the last one; up to 63 bytes of the message follow. A packet out of order drops the message.

### Sound from the iPod

While OUTPUT_STATE names another output than the iPod, the iPod sends what it plays, its own songs and those of the Raspberry Pi, after its equaliser and its other sound settings, and its jack is silent. Blocks of 4096 bytes on `0x81`:

| Offset | Size | |
|---|---|---|
| 0 | 2 | `0x5069` |
| 2 | 2 | the block's number, one more each time |
| 4 | 4 | frames a second |
| 8 | 4088 | 1022 frames, 16-bit stereo |

After three seconds in which nothing plays, blocks stop until something does. A host leaves the endpoint alone when no headphones are on. An iPod without the endpoint (protocol 1.0) gets no sound for Bluetooth from its host: the host plays to the headphones itself.

An iPod on RepriseOS' own `rv_usb.h` (API 2.37) has no such endpoint yet.

## Messages

Little-endian. At most 1024 bytes including the header.

| Offset | Size | |
|---|---|---|
| 0 | 1 | major version |
| 1 | 1 | type |
| 2 | 2 | id: chosen by the sender of a request, repeated in what answers it; 0 = unasked |
| 4 | 2 | payload length |
| 6 | 2 | CRC-16/CCITT-FALSE of bytes 0-5 and the payload |

`text` is a length byte and that many bytes of UTF-8. A receiver ignores bytes after the fields it knows, so a minor version may add fields at the end. Another major version ends the connection.

### From the iPod

| Type | Payload | Answer |
|---|---|---|
| HELLO `01` | minor u8, locale text (`nl_NL`) | WELCOME, then all state |
| PING `02` | | RESULT |
| GET_STATUS `03` | | WIFI_STATE, BT_STATE, BT_LIST, OUTPUT_STATE |
| WIFI_POWER `10` | on u8 | RESULT, WIFI_STATE |
| WIFI_SCAN `11` | | WIFI_LIST, RESULT |
| WIFI_CONNECT `12` | network u16, security u8, name text (only for network 0, a hidden one), secret text | WIFI_STATE, WIFI_LIST, RESULT |
| WIFI_DISCONNECT `13` | | RESULT, WIFI_LIST |
| WIFI_FORGET `14` | network u16 | RESULT, WIFI_LIST |
| BT_POWER `18`, BT_SCAN `19` | on u8 | RESULT, BT_STATE, BT_LIST |
| BT_CONNECT `1a`, BT_DISCONNECT `1b`, BT_FORGET `1c` | device u16 | RESULT, BT_LIST; perhaps BT_PROMPT first |
| BT_CONFIRM `1d` | yes u8, the answer to BT_PROMPT | RESULT |
| BROWSE `20` | node u32, first row u32, count u8 | LIST, or RESULT with the reason |
| SELECT `21` | node u32, row u32, item u32, shuffle u8, repeat u8: Settings of the iPod, for a song | RESULT, NODE or LINK_CODE |
| SEARCH `22` | service u8, words text | NODE, or RESULT NOT_FOUND |
| ACTION `23` | action u8, item u32 | RESULT; NODE for the album or the artist of a song, and since 1.4 for the playlists it can go to and for the order of a list, whose number is then the item; since 1.5 to keep a song or the songs of a list on the Raspberry Pi, or no longer |
| GET_ART `24` | picture u32, size u8 | ART_BEGIN, ART_DATA... |
| SERVER_ADD `25` | kind u8, address, user, password text. For Mornye on a computer the address alone | NODE or RESULT; BT_PROMPT or SERVER_PIN first for a computer that does not know this iPod |
| SERVER_PAIR `26` | item u32, PIN text | NODE or RESULT |
| TRANSPORT `30` | command u8 | RESULT |
| SEEK `31` | milliseconds u32 | RESULT |
| SET_MODE `32` | shuffle u8, repeat u8 | RESULT, NOW_PLAYING |
| VOLUME `33` | percent u8, for Bluetooth; the iPod sets its own | RESULT |
| OUTPUT `34` | iPod 0, Bluetooth 1, USB 2; since 1.3 the id of an entry of OUTPUTS, u32 | OUTPUT_STATE, OUTPUTS, RESULT |
| JACK `36` | since 1.3: whether a plug is in the iPod's own jack, u8 | |
| OWN_PLAYER `37` | since 1.3: whether a song of the iPod itself plays, u8 | |
| GET_NOW_PLAYING `35` | | NOW_PLAYING |
| PHONE `38` | since 1.7: command u8: answer 0, hang up 1 (also decline, and the end of Siri), Siri 2 | RESULT |

### From the Raspberry Pi

| Type | Payload |
|---|---|
| WELCOME `81` | capabilities u8, host name text, session u32; again when an adapter comes or goes |
| RESULT `82` | code u8, one sentence for the listener in the iPod's language text |
| WIFI_STATE `90` | on u8, status u8, signal u8, name text, address text, since 1.6 cable u8: whether the Raspberry Pi has the network by Ethernet, which goes before Wi-Fi |
| WIFI_LIST `91` | first u8, final u8, count u8, then per network: number u16, signal u8, security u8, flags u8, name text |
| BT_STATE `94` | on u8, searching u8 |
| BT_LIST `95` | first u8, final u8, count u8, then per device: number u16, class u8, flags u8, battery u8 (255 unknown), name text |
| BT_PROMPT `96` | code u32, name text, who asks u8: 0 a Bluetooth device, 1 a computer with Mornye. Does it show the same digits? |
| SERVER_PIN `97` | item u32, name text: the computer shows a PIN, for SERVER_PAIR |
| SERVICES `98` | what stands under the picture of Spotify, of Mornye, and beside the menu of the open library: three texts |
| LIST `a0` | node u32, total u32, first row u32, count u8, flags u8, title text, then per row: item u32, kind u8, flags u8, look u8 of the list behind it, picture u32, title text, detail text |
| NODE `a1` | node u32, title text, look u8: open this list |
| ART_BEGIN `a2` | picture u32, size u8, width u16, height u16, bytes u32 (0: there is none) |
| ART_DATA `a3` | picture u32, size u8, offset u32, up to 960 bytes of RGB565 |
| LIST_CHANGED `a4` | node u32: read its rows again |
| NOW_PLAYING `b0` | state u8, service u8, shuffle u8, repeat u8, item u32, position u32, duration u32, picture u32, place u16, count u16, title, artist, album, quality text, since 1.4 liking u8: unknown 0, no 1, yes 2, since 1.5 mark u8 |
| PROGRESS `b1` | state u8, position u32, duration u32 |
| ALERT `b2` | text |
| LINK_CODE `b3` | size u8, the QR code's bits, address text, hint text. Size 0 and an empty hint: the listener is done |
| OUTPUT_STATE `b4` | output u8, volume u8, name text |
| OUTPUTS `99` | since 1.3: count u8, then for each id u32, kind u8 (as OUTPUT), flags u8 (connected: it has the sound), name text |
| REMOTE `9a` | since 1.3, a button of headphones at the Raspberry Pi: toggle, play, pause, next, previous, louder, softer, u8 |
| PHONE_STATE `9b` | since 1.7: there u8, call u8 (none 0, incoming 1, waiting 2, outgoing 3, active 4, Siri 5), microphone u8, seconds u32, the phone's name, who it is, and the number when the name is known, texts |

**Pictures** are RGB565, row after row, in the two sizes Apple's screens draw: 1 is 128 x 128, for Cover Flow and Now Playing; 2 is 55 x 55 for a row of a list, where each row ends with one pixel of nothing, since a picture of Apple's has an even number of them.

**Looks.** `look` says which of Apple's own lists a list looks like. The songs of one album have look 1 (`titles`) and their length as the detail, for which the back of a cover in Cover Flow has a column. Flag 32 marks an artist, so that a row without a cover gets Apple's picture of one; flag 64 the server that was used last, flag 8 a song that is liked and 128 one that can be. Look 6 (`songs`) is covers without the arrow; look 7 (`values`) a name with its value, whose rows of kind 10 (`setting`) go to the next value when chosen. A row of kind 9 (`forget`) asks whether the server goes, and ACTION removes it; kind 11 (`clear`) does so for all downloads. Since 1.5 the two high bits of `look` are the row's mark: 0x40 can be downloaded, 0x80 is.

**Numbers.** The Raspberry Pi numbers every list, row and picture; the iPod sends those numbers back and knows nothing else of them. Nodes 1 to 6 are fixed: Spotify, the server's library, the servers, the queue, the servers to remove, the phone. The others begin at 256 and count for one `session`: a WELCOME with another session number tells the iPod that a service started afresh, and that the lists it has open lead nowhere. It then goes back to the Main Menu.

**The queue**, node 4, is the song that plays and those after it. SELECT on one of its rows jumps there. LIST_CHANGED names node 4 when another song begins.

**Choosing a song.** The iPod shows it in Now Playing at once and passes over what it still hears of the song before, until NOW_PLAYING names the new one, RESULT says that it failed, or ten seconds are over. SELECT carries the iPod's own Shuffle and Repeat, so those in Apple's Settings count here too; SET_MODE follows when they are changed while a song plays.

## Rules

- **No polling.** The iPod's clock runs between two PROGRESS events; the Raspberry Pi sends one when something changes. The extension looks at its inbox every 40 ms while it waits for something and every 250 ms otherwise.
- **Order.** State and answers go before pictures. A picture's chunks arrive in order; a chunk with another offset is ignored.
- **Lists** are asked for twelve rows at a time, as they come into view. An unanswered page is asked again after six seconds.
- **Time.** A request the listener waits for ends after 45 seconds on the iPod.
- **A break** on either side leads to RESET and HELLO. The Raspberry Pi keeps what was playing and pauses it.
- **Passwords** travel over the cable in the clear, and over nothing else.
- **A computer** that is no Raspberry Pi never sends a message. With Module: Automatic the iPod waits 8 seconds and becomes a disk.

## How the names of the brief map

GET_SERVICES is WELCOME's capabilities. SPOTIFY_* and MORNYE_* are BROWSE, SELECT and SEARCH on their nodes: one browser serves both, and a new service needs no new message. PLAYBACK_STARTED, PAUSED, STOPPED and TRACK_CHANGED are the `state` and `item` of NOW_PLAYING and PROGRESS. SERVER_DISCOVERED and SERVER_CONNECTION_CHANGED are LIST_CHANGED on the node of the servers.
