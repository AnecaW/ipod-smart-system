# Troubleshooting

## The iPod only shows "Connected" and nothing can be done

That is Apple's disk mode: a computer has the iPod's disk. Eject the iPod on the computer, or pull the cable; a few seconds later the menus are back. If they do not come, hold Menu and the center button until the Apple logo appears.

- **With a Raspberry Pi, or with *Always On*:** replace version 0.2.0 of `wireless.rvx` by 0.2.1 or newer. The old one needed places in RepriseOS that all extensions share, and beside others, such as Folder Sync and Skip, it could not hold the cable. It could also keep Folder Sync from starting.
- **After the Raspberry Pi restarted, with *Automatic*:** the service takes the iPod back by itself, within a minute of its start. That needs 0.5.0 on both sides, and 1.0.0 when it restarted twice in a row. With an older one: pull the cable and put it back.
- **With a Mac or PC and *Automatic*:** this is meant. A computer that does not speak within 8 seconds gets the disk.
- **With *Off*:** always.

## A Mac or PC does not see the iPod's disk

*Always On* keeps the disk on the iPod for every computer. Set **Settings > Wireless > Module** to *Automatic* or *Off*; the cable may stay in, and the disk comes within some seconds. Without the menus: hold **Previous** while the iPod starts, and RepriseOS loads no extension that time; or start it with the Hold switch on, for Apple's original system.

Until it gets the disk, the computer sees a sound card named iPod, as a Raspberry Pi does.

## Spotify and Mornye do not appear in the main menu

- The iPod was not restarted after `wireless.rvx` was copied: hold Menu and the center button.
- RepriseOS is older than 0.5.5 (extension API 2.21). Settings > CFW Info names the version. Version 0.1.0 of this extension asked for API 2.37, which no release has: replace it.
- Settings > Main Menu has them turned off.

## The iPod says "No Module Connected"

1. **Settings > Wireless > Module** must not be *Off*. A Raspberry Pi that starts together with the iPod needs *Always On*.
2. Does it say **"USB In Use"** there? Then another extension has the port. Take **USB Audio In** or **Extended USB** out of `/Reprise/Extensions/`; only one can have it.
3. On the Raspberry Pi, `lsusb` must show `05ac:1261`.
   - Nothing: the port is not host (`--usb-host`, then restart), the adapter is not OTG, or the cable only charges.
   - It is there and a disk appears: Automatic gave up after 8 seconds. Unplug and connect again with the service running.
   - It comes and goes: `sudo dmesg | tail -30` says what the kernel met. Send that along with a report.
4. `systemctl --user -M ipodlink@ status ipodlink` (with sudo) shows whether the service runs.

## Reading along

```
echo IPODLINK_OPTIONS=-v | sudo tee /etc/default/ipodlink
sudo systemctl --user -M ipodlink@ restart ipodlink
sudo journalctl _UID=$(id -u ipodlink) -f
```

Every request of the iPod then gives a line. Passwords are never logged.

## No sound

- `cat /proc/asound/cards` must name the iPod.
- `cat /proc/asound/iPod/pcm0p/sub0/status` says `RUNNING` while it plays.
- Bluetooth headphones that are connected get all sound, the iPod's own songs too. Disconnect them, or see the first line of the Bluetooth menu for where it goes.
- Starting a song from the iPod's own library pauses the stream, and the other way round.
- `sudo journalctl _UID=$(id -u ipodlink) | grep 'in 4 s of a song'` has what the iPod counted. *packets* 0: the sound never left the Raspberry Pi, and the lines after it say what the sound card did. *restarts* above 0: the iPod's USB port heard nothing. *played* below *blocks*: it came too late.

## The music stops after some minutes and a battery appears

Up to 0.6.1 the iPod did not know that our music played. Both halves must be 0.7.0 or newer. Without music the battery is right: that is what an iPod on power shows.

## Lock Screen shows no song of Spotify or Mornye

The changed version has to be there: `dist/lock-screen.rvx`, 1.2.1. An update from the catalog puts the original back.

## A download does not come

*Downloads* says how many are still to come. When a server is away it is tried again, at most five minutes apart, also after a restart. The Raspberry Pi keeps 1 GB of its disk free.

## A USB sound card is not in Sound Output

`cat /proc/asound/cards` must name it. Apple's USB-C adapter is a sound card only while a plug is in it. The buttons: `ls -l /dev/input/event*` must name the group `ipodlink`; if not, run `install.sh` again.

## The equaliser is not heard on Bluetooth headphones

Both halves must be 0.3.0 or newer: update the Raspberry Pi with `install.sh` and copy the new `wireless.rvx`. `lsusb -v -d 05ac:1261 | grep 0x81` on the Raspberry Pi shows the endpoint that brings the sound back. When a song ends, the journal has a line *the way to the headphones closes*, with what was lost on it.

## Sound breaks up

`sudo journalctl _UID=$(id -u ipodlink) | grep -iE 'underrun|xrun|resume'`. *Resume* lines mean the network drops out: the player carries on where it broke. Underruns without them mean the Raspberry Pi is too busy or throttles for heat or a weak supply: `vcgencmd get_throttled` should say `0x0`.

## Wi-Fi

| The iPod says | |
|---|---|
| No networks at all | the country is not set. With the image: `country=BE` in `ipod.txt` on the boot partition. Otherwise: `sudo raspi-config nonint do_wifi_country BE` |
| This Raspberry Pi has no Wi-Fi | no radio, or it is blocked: `rfkill list` |
| Wrong Password | the network refused it |
| The network gave no address | joined, but the router's DHCP does not answer |
| Not Supported | networks with a user name (802.1X) are not supported |

A 5 GHz network does not appear on a Zero 2 W: it has no 5 GHz radio.

## Bluetooth

**No battery beside the headphones:** they do not tell it, or they are connected for music alone. Disconnect and connect them once.

A device must be in pairing mode to appear. If pairing keeps failing, choose *Forget This Device* and let the headphones forget the iPod too.

## Phone

| | |
|---|---|
| Extras has no *Phone* | the phone is not connected: Settings > Wireless > Bluetooth, choose it |
| *Allow Contacts* and nothing else | that, on the phone: Settings, Bluetooth, the (i) beside the iPod, *Sync Contacts*. Then choose it again |
| No *Answer*, no *Siri* | no microphone at the Raspberry Pi. Bluetooth headphones must be connected for calls too, not for media alone |
| Siri starts and hears nothing | the phone is locked and Siri not allowed then: Settings > Siri |
| The headphones sound thin during a call | in the mode for calls Bluetooth has 16 kHz in one channel at most. After the call they are as before |

## Mornye

| | |
|---|---|
| The computer does not appear | give its IP address: *Add Server > Mornye* |
| No Mornye answers at that address | same network, Mornye open, its sharing on; the computer's firewall must let it in. Guest networks often keep devices apart |
| The computer did not allow this iPod | *Deny* was chosen there, or nobody answered |
| The PIN is not right | the code on the computer changes; read it again |
| The server's certificate changed | Mornye was installed again. Remove the server, pair again |
| The server's certificate is not trusted | a self-signed HTTPS server. Use `http://` inside your home, or a real certificate |

## Spotify

| | |
|---|---|
| The phone cannot open the page | the phone needs the same Wi-Fi, and must know `.local` names. Older Androids do not |
| INVALID_CLIENT: Insecure redirect or mismatch | the redirect address in the dashboard must be the one on the page, letter for letter |
| The page says that Spotify did not sign you in | it gives Spotify's own reason. *access_denied*: choose *Agree* at the end. *server_error*: add your account under *User Management* of the app, also when it is your own app. Otherwise see the next two lines, then *Try again* |
| This account may not use your Spotify app | sign in as the owner of the app, or add the account under *User Management* in the dashboard |
| Spotify Premium is needed | the owner of the app needs it too, since 2026 |
| Get Spotify's Player | choose it: the player is not there, or too old. It could not be downloaded: no network, or Spotify has no build for this board (it has one for 64-bit) |
| Spotify's limit for personal apps is reached | Spotify asks to wait as long as it says there, nine hours at times. It counts each kind of list for itself: others may still open. Lists that were open before open as they were, and songs in them play |
| Choose Play on iPod first | Spotify's own player has no key yet: INSTALL.md, Spotify, steps 3 to 5 |
| The phone does not list *iPod* as a device | same network, no VPN on the phone. Close and open the Spotify app. Still not: *Play on iPod* again and give the key anew, as Soloist only finds out about a wrong one when it is chosen |
| The sound stays on High | Spotify keeps the quality for each device. In its app: the list of devices, *iPod*, the quality |
| A song plays on another device | *Spotify > Play On* and choose *This iPod* |

## Start over

`sudo ./uninstall.sh --purge`, then install again. On the iPod, remove `wireless.rvx` from `/Reprise/Extensions/`.

**If the iPod does not start with it**, restart it (hold Menu and the center button) and hold **Previous** while it starts: RepriseOS then loads no extensions. Holding Menu instead starts Apple's own system. From either one the iPod can be connected as a disk, and the file removed.
