# Installing

## The card for the Raspberry Pi

1. Download `ipod-smart-system-1.0.0-arm64.img.xz` from the release, and `SHA256SUMS` if you want to check it: `sha256sum -c SHA256SUMS --ignore-missing`, or in PowerShell `Get-FileHash`.
2. Write it to a card of 4 GB or more with [Raspberry Pi Imager](https://www.raspberrypi.com/software/): *Choose OS > Use custom*, and **no** to the question about OS customisation, which this image has no use for. balenaEtcher and `xzcat ... | sudo dd of=/dev/... bs=4M` do as well. A Compute Module with eMMC: connect it with `rpiboot` first, then the same.
3. Card in, power on. The first start takes some seconds longer: it makes the system fill the card.

**That is all.** There is no screen to look at, no password and no account. All settings are on the iPod.

Two files on the card's boot partition, which any computer can open, are for those who want more:

| | |
|---|---|
| `ipod.txt` | `country=BE` for all Wi-Fi channels your country allows, and `hostname=` for another name than *ipod* |
| `ssh-key.txt` | your public SSH key. While the file is there, `ssh ipod@ipod.local` gets you in, with `sudo`. Take it away and restart, and the door is closed |

Updating: write the new image, or keep your settings and run `install.sh` of the new `ipodlink-raspberry-pi.tar.gz` over SSH.

## Or: on a Raspberry Pi OS you have

A 64-bit Raspberry Pi OS Lite, Bookworm or Trixie, with SSH on for this one time.

```
tar xzf ipodlink-raspberry-pi.tar.gz
cd ipodlink-raspberry-pi
sudo ./install.sh --country BE
```

| Option | |
|---|---|
| `--country BE` | your Wi-Fi country. Raspberry Pi OS keeps the radio off until it has one |
| `--usb-host` | for boards whose only data port must be host: Zero 2 W, Compute Module Zero, 3A+ on its own port. Works after a restart |

It installs Debian packages, makes a user `ipodlink` without login, and puts the service in `/opt/ipodlink`. The service starts with the Raspberry Pi and restarts when it fails. Running the script again updates it; settings stay.

Until Wi-Fi is set up on the iPod, the Raspberry Pi needs a network only for the packages. Networks you set with Raspberry Pi Imager keep working and appear on the iPod as saved.

Remove it with `sudo ./uninstall.sh`; `--purge` also removes passwords and caches.

## The iPod

RepriseOS 0.5.5 or newer on the iPod (extension API 2.21).

1. Connect the iPod to a computer as a disk.
2. Turn off any other extension that uses the USB port, such as **USB Audio In** or **Extended USB**: move its `.rvx` out of `/Reprise/Extensions/`. Only one extension can hold the port.
3. Copy `wireless.rvx` to `/Reprise/Extensions/`, over an older one.
4. Eject the iPod and restart it: hold Menu and the center button until the Apple logo comes.

Should it ever fail to start: hold **Previous** during the start, and RepriseOS comes up without extensions.

**Settings > Wireless > Module** decides what the USB port does:

| | |
|---|---|
| Automatic | looks for a Raspberry Pi for 8 seconds, then is a disk as before. A Mac or PC still syncs |
| Always On | for a Raspberry Pi built into the iPod, which starts later than that. A Mac or PC gets no disk: choose *Automatic* before you sync, which works with the cable in too |
| Off | always a disk |

Settings > Main Menu chooses whether Spotify and Mornye stand in the main menu. They are also under Settings > Music Services.

## Writing with the wheel

Passwords, names and addresses are written as in Apple's Search:

| | |
|---|---|
| wheel, center button | choose a letter |
| Play | the next set: small letters, capitals, digits and signs. They also stand at the left end of the strip |
| Next | a space; a period in an address |
| Previous | deletes the last letter; held down, all of them |
| center button held down | done |
| Menu | away from the letters, to the rows *Done* and *Show Password* |

## A Mornye server

Open **Mornye** for the list of your servers. Choose one and its library opens, with Cover Flow for its albums at the top.

- **Mornye on a computer** (sharing on, in Mornye): it often appears by itself. If not, choose *Add Server > Mornye* and give its IP address; the beginning is there already, a port is not needed. Mornye then asks at the computer whether to allow the iPod. When both show the same six digits, choose *Pair* on the iPod and *Allow* there. If the window with a PIN is open in Mornye, the iPod asks for that PIN instead.
- **Navidrome, Subsonic, another OpenSubsonic server, WebDAV or a Windows share**: choose it under *Add Server*. A share is written as `smb://server/share`.

To take one away: *Remove Server*, or hold the center button on it.

## Lists and songs

Hold the center button on a row for its menu:

- **Sort By...** in lists of songs, albums, artists and playlists: title, artist, album, date added or year, and which way. Each list keeps its own order, and plays in it.
- **Add to Liked Songs** (Spotify) or **Add to Favourites** (servers), and **Add to Playlist**. The same rows are in the menu of Now Playing.

- **Download** on a song, an album, a playlist or a folder of a server keeps it on the Raspberry Pi, as the original file. The row is in the menu of Now Playing too. *Downloads* then stands in the library and in the list of servers, and plays without a network. **Remove Download** takes it away, *Remove Downloads* in the library's Settings all of them. Songs of Spotify cannot be downloaded: Spotify allows it only in its own apps.

**The status bar** shows the connections: Wi-Fi with its strength, or Ethernet when a cable is in the Raspberry Pi, and Bluetooth when headphones are connected. Beside a menu the bar is half as wide, and an icon that does not fit next to the title is left out.

**Lock Screen**, if you use that extension: replace its file in `/Reprise/Extensions/` with `dist/lock-screen.rvx`. It then also shows songs of Spotify and Mornye, with cover and progress. Your settings stay.

In Now Playing, Select leads to the bar for the time and then to the one for Shuffle. Over a song of Spotify that one has *Off*, *Repeat* and *Shuffle*, which count for Spotify alone. *Smart Shuffle* can only be turned on in the Spotify app; the bar then says so.

**Settings**, at the end of Spotify's menu and of a Mornye library:

| | |
|---|---|
| Sound Quality | what Spotify sends now: Low, Normal, High, Very High or Lossless. Change it in the Spotify app on your phone: the list of devices, **iPod**, the quality. It counts from the next song |
| Volume Level | how Spotify evens out loud and quiet songs |
| Streaming Quality | Original, or MP3 of at most 320, 192 or 128 kbps when the server can make it |
| Bluetooth Quality | Best adds LDAC and aptX HD. With the Raspberry Pi on Wi-Fi it can make the sound break up |
| Artwork in Lists | covers beside songs and playlists |

## Headphones and sound settings

With Bluetooth headphones connected, everything goes to them: Spotify, Mornye and the iPod's own songs. The wheel sets their volume. Without them everything comes from the iPod's own output. The equaliser in Settings > Music counts for all of it, both ways. When the headphones go, the music pauses.

**Settings > Wireless > Sound Output** lists where the sound can go: the iPod's own jack, Bluetooth headphones, a USB sound card or USB headphones at the Raspberry Pi. The speaker stands beside the one that has it. Choose another there, or hold the center button in Now Playing and choose *Sound Output*.

By itself it goes as on a phone:

- what you connect last gets the sound; a plug that goes into the iPod's jack too
- when that one goes, the music pauses and the iPod's own jack is next
- after a start the output you used last gets it back

**Buttons.** Play, pause, next and previous on Bluetooth headphones work for every song, the iPod's own too. USB headphones with one button: once for play and pause, twice for the next song, three times for the one before. The remote in the cable of Apple's earphones, in the iPod's own jack, is read by Apple's software as always.

A USB-C adapter for headphones counts as a sound card only while a plug is in it.

**The battery** of Bluetooth headphones stands beside their name in *Bluetooth* and in *Sound Output*, when the headphones tell it. Many do in steps of ten percent; some do not at all, and then nothing stands there.

**As loud as is clean.** At the top of the wheel the DAC gets its full scale and nothing is amplified before it. *Volume Level* in Spotify's Settings turns loud songs down when it is not *Off*. An iPod sold in Europe has a limit of its own: Settings > Volume Limit, or RepriseOS' extension *EU Volume Limit*.

## A phone

**Settings > Wireless > Bluetooth**, choose your phone, compare the code. From then on **Extras > Phone** is there while the phone is connected.

- **A call** pauses the music and comes over whatever is on the screen: who it is, *Answer* and *Decline*, then the time and *End*. Menu leaves the dialog while you go on talking; *Extras > Phone* brings it back. A button of the headphones answers and ends too. After it the music goes on.
- **Contacts and recent calls.** On an iPhone turn on *Settings > Bluetooth > (i) beside the iPod > Sync Contacts*, then choose *Allow Contacts* on the iPod. They stay in the memory of the Raspberry Pi and are gone with the phone.
- **Siri.** *Extras > Phone > Siri*, then speak. *Settings > Siri > Allow Siri When Locked* must be on when the phone is locked. The phone does the listening and answering.

**All of this but seeing who calls needs a microphone**: Bluetooth headphones with one, or a USB sound card or headset at the Raspberry Pi. Without, the iPod shows who calls, offers *Decline*, and leaves out what would not work; the phone keeps the call. The microphone of headphones in the iPod's own jack cannot be used.

Music from the phone does not play here: that is what Spotify and Mornye on the iPod are for.

## Spotify

Spotify lets a personal project in only with the listener's own keys. You do this once, on a phone or computer.

1. On the iPod open **Spotify > Sign In** and scan the code. Your phone must be on the same Wi-Fi. It warns about the certificate, because the Raspberry Pi made its own; continue.
2. The page tells you to make an app in Spotify's [developer dashboard](https://developer.spotify.com/dashboard) and shows the redirect address to give it. Paste the app's Client ID and sign in. The app's owner must have Premium, and you sign in as that owner or as someone the owner added under *User Management*. Choose *Agree* at the end.

You can now browse and search. **To hear it on the iPod you need Spotify Premium and Soloist**, Spotify's own headless player:

3. On the iPod choose **Spotify > Get Spotify's Player**, or press the button on that same page. It comes from Spotify, on Spotify's terms; this project may not contain it.
4. In the same dashboard open **Spotify Soloist API Key** and generate one. On the iPod choose **Spotify > Play on iPod**, scan the code and paste the key.
5. Open the Spotify app on your phone, on the same network. Start a song, open the list of devices and choose **iPod**. Once is enough.

*Play on iPod* then makes way for **Play On**, where you may choose another of Spotify's devices. Songs play on the iPod unless you did. From then on everything starts from the iPod; no phone is needed, also after a restart.

To like songs or put them into playlists with a sign-in from before 0.6: **Spotify > Settings > Sign In Again**.

A build of it stops working after 90 days. The next one is then fetched by itself.

Spotify counts how often a personal app asks for lists, and refuses for some hours when it was too often. The iPod then shows the lists as they were last.

Spotify's rules for personal apps: no commercial use, at most five users, ten results per search, and the songs of your own playlists only.
