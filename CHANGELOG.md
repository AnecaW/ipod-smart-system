# What is new

## 1.0.0 - 28 December 2026

The first release for others.

**New**

- **An image for the card.** Write it, put it in, done. One image for every 64-bit Raspberry Pi and Compute Module; no account, no password, no screen needed. 604 packages instead of 861, and on a Pi 4 the service runs ten seconds after the kernel starts.
- **Your phone**, over Bluetooth and without an app: who calls, *Answer*, *Decline*, *End*; Siri; contacts and recent calls. *Extras > Phone* is there while a phone is. What needs a microphone is offered only when headphones or a sound card with one are connected.
- **The battery of Bluetooth headphones**, beside their name in *Bluetooth* and *Sound Output*, when they tell it.
- ***Get Spotify's Player*** on the iPod fetches Soloist from Spotify. No command line any more; a build that has run out is followed by the next one by itself.

**Better**

- **One Now Playing.** Opening it from the main menu keeps the song of Spotify or Mornye that plays. It used to go back to the iPod's last own song.
- **Spotify lets go** when another source starts: your phone or a speaker can take over at once. Pause keeps the session as before.
- **Lists of Spotify open without asking again** for ten minutes, the list of playlists for an hour, also after a restart. They stay readable when Spotify refuses or the network is gone, and the iPod says how long a refusal lasts.
- **Louder.** *Volume Level* of Spotify is *Off* unless you choose otherwise: songs come at full scale instead of about 8 dB lower.
- A song that has no cover shows Apple's note and never the cover of another song.
- Less memory: a third of the numbers the service kept, and none that stay with every thread.

**Mended**

- **The iPod restarted itself** when Music Recap, Playback Queue or iAP2 started a song after Spotify or Mornye had played and nothing of the iPod's own yet.
- **The iPod stayed a charging disk** when the Raspberry Pi restarted at the wrong moment, until the cable was pulled.
- **A cover stayed away** when the song before the last one had the same: back to an album after another, or after Spotify.
- The first second of a stream had a hole of up to 0.4 s when a song of the iPod had just played.
- Wi-Fi was missing when NetworkManager came later than the service, or restarted.
- The speaker sign stood beside a song of Spotify's while the iPod played one of its own.
- A sound card without its plug was asked for sound dozens of times a second.
- Work in the background could be lost by Python before it was done.

**Changed:** both halves speak version 1.7 of the link; 0.8 and 1.0 understand each other, without the phone. The extension takes 9 KB more.

## Before

| | |
|---|---|
| 0.8 | Lock Screen with songs of Spotify and Mornye; Wi-Fi, Ethernet and Bluetooth in the status bar |
| 0.7 | Downloads from your servers; music goes on after minutes without a touch |
| 0.6 | Likes, playlists, covers in lists, sorting, Lossless, Spotify's Shuffle and Repeat |
| 0.5 | Sound Output, sound cards on USB, buttons of headphones |
| 0.4 | Spotify's sound on the iPod |
| 0.3 | The iPod's equaliser for everything, its own songs on Bluetooth headphones |
| 0.2 | Apple's own screens: Now Playing, Cover Flow, Search |
