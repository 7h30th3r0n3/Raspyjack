# Drive Alerts and Recon

[Back to the guide](README.md)

The [December 19 passive detection review](detection-review.md) lists additional
vendor signatures, their confidence limits, and ambiguous rules deliberately left
out. These additions use existing categories and do not turn on Monitor mode.

Quartermaster can warn you about cameras, trackers and other gear it hears. There are two ways:

- **Drive Alerts** run during a normal wardrive, from what the wardrive already hears. They use no radio of their own and never change your logs. The one exception is LoRaWAN: when **LoRaWAN networks** is on, the Cap LoRa-1262 adds a 30-second LoRaWAN turn to its listening, which leaves a little less time for Meshtastic and MeshCore.
- **Recon** is a separate mode (**R** on the menu) that only looks for such devices, with a list and a fox hunt to find a device. Recon and a wardrive never run together.

A match is broadcast evidence. It is not proof that a device is recording, who owns it, or what it is for. Many products share radio parts, so weak hints are common.

## The 22 kinds of device

The first 20 are SquachWatch's detection types, with its names and in its order. **Adult devices** and **KARR car alarms** are Quartermaster's own.

| Kind | What it covers | Drive Alerts default | In Recon |
| --- | --- | --- | --- |
| Flock cameras | Flock cameras, batteries and accessories | On | On |
| Axon body cams | Evidence associated with Axon, WatchGuard and Digital Ally equipment | On | On |
| Meta glasses | Ray-Ban Meta, Oakley Meta, Snap Spectacles and other camera glasses | On | On |
| Card skimmers | Serial Bluetooth modules found in card skimmers | Off | On |
| Raven sensors | Raven gunshot sensors | Off | On |
| AirTags | AirTags and other Find My accessories | Off | On |
| Drones | Remote ID broadcasts and drone makers | Off | On |
| ALPR cameras | License plate readers other than Flock | Off | On |
| Cameras | Security cameras, dashcams and hidden camera hotspots | Off | On |
| Samsung tags | Samsung SmartTag | Off | On |
| Google tags | Find Hub trackers such as Chipolo, Pebblebee and Moto Tag | Off | On |
| Tile trackers | Tile | Off | On |
| Ring cameras | Ring doorbells and cameras | Off | On |
| Deauth floods | Bursts of Wi-Fi disconnect messages | Off | Wardrive only |
| Evil twin APs | One network name open on one access point and protected on another | Off | Wardrive only |
| Proximity beacons | iBeacons | Off | Off |
| Hacker hardware | Flipper Zero, Pwnagotchi, WiFi Pineapple, deauthers and the like, and bursts of fake Bluetooth adverts | Off | On |
| LoRaWAN networks | The operator of a LoRaWAN network in range, with the Cap LoRa-1262 | Off | Wardrive only |
| My alerts | Your own names and addresses | On | Wardrive only |
| Smart speakers | Sonos, HomePod, and Echo or Google speakers in setup | Off | Off |
| Adult devices | Connected adult toys and the remotes of LoveSpouse toys, such as Lovense, We-Vibe, Kiiroo, The Handy and Satisfyer. See [Adult devices](#adult-devices) | Off | Off |
| KARR car alarms | The remote module of a KARR Security car alarm, which car dealers fit to the cars they sell. See [KARR car alarms](#karr-car-alarms) | On | On |

## Drive Alerts

Turn them on or off with **Settings > Alerts while wardriving** (on by default).

### Choosing kinds and tones

Open **Settings > Alert me about**:

| Key | What it does |
| --- | --- |
| **OK** | Turn alerts for this kind on or off |
| **Z** / **C** | Pick a tone. It plays as you pick |
| **P** | Play the tone again |
| **T** | Turn the tone of this kind off (the alert still shows) |
| **D** | Restore the defaults |

On CardputerZero, changing tones quickly lets the current preview play until you settle on a selection. It then fades into the new choice. Rapid repeat presses are ignored while the same preview starts. Press **P** again after it starts to replay it. Ordinary queued sounds can share one player. Battery and recording failure alarms can still interrupt them.

A new CardputerZero player starts with 100 ms of silence to protect the opening of the tone while the audio output
starts. That guard is paid once for a continuous burst, with no extra silence inserted between its queued tones.
The app prepares the selected wardrive sounds at startup and refreshes them after idle sound-setting changes.
Starting immediately after a cold launch can still outrun that background preparation.

Fresh settings use **Crow caw** for Flock cameras, **Siren** for Axon body cams, **Ping** for Meta glasses, **Oo la la** for adult devices and **Blip** for the other kinds. An upgrade keeps every saved tone, including Chirp. The one exception: if adult devices still have **Wolf whistle**, their old tone, 1.4.19 gives them **Oo la la**. To change just the Flock tone, highlight **Flock cameras** in **Alert me about** and select **Crow caw**.

There are 22 tones to choose from, and **Silent**:

| Tone | What you hear |
| --- | --- |
| Siren | A loud police wail, twice: it climbs, holds a moment and falls away |
| Yelp | A fast siren that rises and falls four times |
| Chirp | Three short high chirps, then one that falls |
| Crow caw | Two rough caws of a crow |
| Shutter | Two clicks of a camera, then a rising whirr |
| Ping | Two notes of a glass bell, the second one higher |
| Blip | Two short, quiet beeps |
| Scream | One long "aaaa", like the scream from the meme |
| Hi-lo | A two-note siren, high then low, three times |
| Sonar | A ping with two echoes that fade |
| Laser | Three quick zaps that fall |
| Owl hoot | Two short hoots and a long one |
| Ship horn | One long, deep horn |
| Wolf whistle | A whistle that rises, then one that rises and falls |
| Oo la la | A voice that sings "oo-la-la": a low "oo", a high "la" and a lower one |
| Power up | An 8-bit power-up: four quick runs up the scale, then a sparkle |
| Arcade alarm | An 8-bit alarm that jumps between two notes, four times |
| Pixel sprint | A syncopated pulse-wave tune with a high closing note |
| Bit boost | Three groups of rising 8-bit notes with a ringing finish |
| Beacon fanfare | A five-note brass call with a sustained final note |
| Wrist call | Two pairs of short electronic chirps that answer each other |
| Yes! Oh my God! | A synthesized voice speaking the phrase |
| Silent | Nothing. The alert still shows. |

**Scream**, **Hi-lo**, **Sonar**, **Laser**, **Owl hoot**, **Ship horn** and **Wolf whistle** are new in 1.4.0. **Oo la la**, **Power up** and **Arcade alarm** are new in 1.4.19. Power up and Arcade alarm sound like an 80s video game. They and the Siren are the loudest tones. Quartermaster synthesizes the musical tones. The spoken alert uses an offline render of the standard American English voice in eSpeak NG 1.52.0, at 162 words per minute, pitch 64 and pitch range 69. The app plays the bundled voice without a speech engine. [eSpeak NG](https://github.com/espeak-ng/espeak-ng/tree/1.52.0)

#### Your own sounds

You can add your own MP3 or WAV files and pick them as tones, up to 20 sounds. Each plays its first 6 seconds, as loud as the other tones.

- **Copy them in.** Put the files in the **tones** folder, inside the **quartermaster** folder in your home folder (`~/quartermaster/tones`), for example with SFTP or WinSCP. On a DIY Pi flashed from a ready image, the folder is `/var/lib/quartermaster/quartermaster/tones`. The file's name, without `.mp3` or `.wav`, is the tone's name. MP3 files need `ffmpeg`. If an MP3 does not show up, install it with `sudo apt install ffmpeg`, or use a WAV file.
- **Or add one from your phone.** Open **Settings > Keys**, then **Set up from a phone or PC**. Under **Alert sounds**, choose the file, give it a name and press **Add sound**.

In **Alert me about**, your sounds come after the built-in tones, just before **Silent**. **Settings > My alert sounds** lists them and the kinds that play each one. **OK** plays it, **A** opens the setup page and **D** deletes it. Kinds that played a deleted sound go back to their default tone. Only add sounds you have the right to use.

- **Settings > Alert tones** turns off Drive Alerts audio. Alerts still show on screen.
- **Settings > Tone volume** applies to previews, Drive Alerts and Recon. Choose Loud, Kinda loud, Medium (the default), Quiet or Silent. Silent keeps the on-screen alerts. The system speaker volume and mute still apply.
- On CardputerZero, the launcher speaker volume and the selected Tone volume work together. **Loud** uses the highest ordinary alert level; raise the launcher volume when more output is needed. Ordinary tones no longer stop getting louder above a 60% launcher setting. The fallback player uses the same tone levels. System mute stays muted. Battery, storage and GPS warnings keep their own levels.
- If no speaker is found, a note says "No speaker found: alerts show on screen only".

### The banner

An alert shows as a card at the bottom of the screen, above the key hints, for 6 seconds (10 for a body camera). **Settings > Alert position** can put it at the **Top** instead. It never covers the counters, and **OK** still stops the wardrive.

- More of the same kind add to the card (for example ×3) instead of replacing it.
- A more urgent kind takes its place at once. Several waiting together show as one card, such as "3 new alerts".
- **A** on the wardrive screen lists the alerts of the drive, newest first. It keeps the newest 100. Older ones leave the list but stay in the drive's file in `recon/` (see [Files and logs](files.md)). **OK** on one shows its details: kind, evidence, name, address, signal, when and where.

### Dismiss, quiet and silence

| Key | Where | What it does |
| --- | --- | --- |
| **Del** | While a banner shows | Hides it now. It stays in the alert list. |
| **Q** | Wardrive screen, alert list, or while a banner shows | No tones and no banners for 10 minutes. The wardrive screen shows the time left, such as **Q 9m**. Alerts are still listed and logged. **Q** again ends it. |
| **N** | On an alert's details screen (press **OK** on the alert in the list first) | No more alerts for that device. It is still logged and uploaded. **N** does nothing on the list itself, and it is not offered for floods (such as "30 flock cameras in 1 min"), deauth floods or bursts of fake adverts. |

After **N**, the device's address is kept in **Settings > No alerts for** (up to 32). If its Bluetooth address keeps changing, its name is kept instead, and anything with that name stops alerting. A device with a changing address and no name, like most Meta glasses, is silenced for this drive only. Remove an entry with **D** in that list.

### Not too many alerts

- A device alerts once while it is around. Flock and other fixed cameras alert once per drive. Moving devices, such as body cameras, may alert again after they have been gone for 15 minutes (**Settings > Alert again (moving devices)**).
- Weak hints are saved but do not alert (**Settings > Alert from**). Weak signals below **Settings > Only when signal is above** are saved but do not alert.
- A new device requests its tone as soon as the detector recognizes it. The tones of the kinds you picked are prepared when the wardrive starts. Playback runs separately from detection and logging.
- Bluetooth identifying data can arrive after the first signal reading. New names, manufacturer data and service data are processed even when that signal reading stays unchanged. Repeated identical cached observations retain the normal repeat-device rules; a repeated broadcast does not by itself request another tone.
- One complete tone plays at a time. Several detections together wait for the current tone to finish; the speaker cannot play every distinct full tone at the same instant. Waiting ordinary categories take turns, with priority breaking ties. Up to 3 tones of one kind wait their turn. Further requests do not add more playback while that queue is full. A waiting batch expires 30 seconds after its first request instead of playing a stale alarm. Alerts remain in the list and log even when no extra tone is queued. **Settings > Diagnostics** shows tones waiting, started, refused because the queue was full, and expired. Battery and storage warnings can interrupt an ordinary tone.
- A flood of new devices of one kind mutes that kind for 5 minutes. Flock cameras, body cameras, Meta glasses and My alerts are never muted.

### My alerts

**Settings > My alerts** holds up to 8 Wi-Fi or Bluetooth names, patterns or addresses (MAC addresses) that always alert, whatever kind of device they are. Each entry can be up to 32 characters. Press **A** to add, **D** to remove.

- A plain name matches every name that starts with it: `veh` matches every name that starts with veh.
- `*` matches any text and `?` matches any one character.
- Capitals do not matter.

### Dragon Detector

Plug a Dragon Detector into USB and its alerts join in. Quartermaster says "Dragon Detector found. Its alerts join wardrive alerts."

## Recon

Press **R** on the menu. The first screen shows your radios, how many kinds it watches, the GPS and where flagged devices are logged.

| Key | What it does |
| --- | --- |
| **Space** | Start or stop Recon |
| **T** (before starting) | Watch list: **OK** turns a kind on or off, **A** turns all on |
| **A** | Show only flagged devices, or all devices heard |
| **S** | Sort by threat, signal or most recent |
| **OK** | Details of a device |
| **H**, or **OK** again in details | [Fox hunt](#fox-hunt) the device. Recon stops while you hunt |
| **T** (in details) | The signal finder: a big meter to walk toward the device while Recon keeps running. **R** resets the peak |
| **Esc** | Back to the menu. Recon keeps running |

Each match is graded as a **Weak indicator**, **Medium evidence** or **Strong signature**, and the details show what matched. A device heard at several places you have been, over ten minutes or more, is marked **FOLLOWING**.

For **Axon body cams** and **Flock cameras**, read the evidence in the details screen. A vendor match can come from a related device, such as a Flock battery. A name alone is a weak hint. The alert does not establish the camera model, whether it is recording, or who is nearby.

On other screens, a Recon alert shows as a card at the bottom (or top), like Drive Alerts. **Del** hides it. A device that stays nearby alerts once, and again only after it has been gone for 15 minutes, or when it starts to follow you. Recon uses the tone and the mute each kind has in **Alert me about**. A kind with no tone there uses the Recon beep. **Settings > Alert sound** turns Recon audio on or off. Recon prepares its tones when it starts to reduce the first alert's playback delay.

Recon hears Wi-Fi and Bluetooth only (plus nodes and Deep scan), so its watch list leaves out deauth floods, evil twins, LoRaWAN networks and My alerts.

### Fox hunt

Pick a device in Recon and press **H**, or open its details and press **OK**. Recon stops, so that every radio can listen for that one device, and the fox hunt screen opens. Walk, and watch the heat.

- **The heat scale** across the screen goes **VERY COLD**, **COLD**, **WARM**, **WARMER**, **HOT**, **VERY HOT** and **HOLY MOLY!** The big word says where you are, the gauge and the small arrow over the scale show how far through that level, and every level has its own look: snow when it is very cold, a sun when it is warm, heat haze when it is hot, flames when it is very hot, and a flashing frame when you are right on top of it.
- **The beeps** come faster and higher as you get closer, from one slow beep every second and a half to a fast buzz, and a short fanfare plays once **HOLY MOLY!** has held for a second. It plays once for each time you get there, not again while you stay close. No sound means the device is not being heard. **V** goes through Medium, Loud, Quiet and Off; **Settings > Fox hunt sound** keeps the choice. Loud is as loud as the speaker goes, whatever the speaker volume is set to.
- **Up close**, **HOLY MOLY!** gets a bar of its own that keeps filling from **STEPS AWAY** through **WITHIN REACH** to **RIGHT HERE**, almost touching the device, and the beeps keep closing in to nearly a steady tone. So the last few steps still tell you hotter or colder.
- **The numbers**: the smoothed signal in dBm, whether it is getting **WARMER** or **COLDER**, and the strongest signal so far. With a GPS fix, the peak line also says how far away and in which direction the hottest spot is. **R** resets the peak and the trail.
- **The map**: press **M**. With a GPS fix, every few meters you walk is drawn, north up, in the color of the heat heard there. A ring marks the hottest spot, the middle of everywhere the signal came within 3 dB of its strongest, and a dotted line leads from you to it. The side says how far and in which direction it is. Walk a loop around the area and the map shows which side is hot.
- **The last 30 seconds** are drawn along the bottom, in the color of each level, with the radio that steers the meter and how many readings a second it gets.
- **+** and **-** move the whole scale by 4 dB: **+** makes every reading count as hotter, for a quiet device that never gets off the cold end, and **-** as colder, for a loud one that reads hot from far away. The bottom line shows how far the scale was moved.
- **D** lists the radios that listen, how often each hears the device, and where **HOLY MOLY!** begins for this device. **Esc** ends the hunt and starts Recon again.

| Every heat level |
| --- |
| <img src="../screens/fox-hunt-0.png" width="320" alt="Fox hunt at VERY COLD, with snow falling"> |
| <img src="../screens/fox-hunt-1.png" width="320" alt="Fox hunt at COLD, with a few snowflakes"> |
| <img src="../screens/fox-hunt-2.png" width="320" alt="Fox hunt at WARM, with a small sun"> |
| <img src="../screens/fox-hunt-3.png" width="320" alt="Fox hunt at WARMER, with a bigger sun"> |
| <img src="../screens/fox-hunt-4.png" width="320" alt="Fox hunt at HOT, with heat haze around the gauge"> |
| <img src="../screens/fox-hunt-5.png" width="320" alt="Fox hunt at VERY HOT, with flames and a pulsing frame"> |
| <img src="../screens/fox-hunt-6.png" width="320" alt="Fox hunt at HOLY MOLY!, with flames, a starburst and a flashing frame"> |
| <img src="../screens/fox-hunt-close.png" width="320" alt="Fox hunt at HOLY MOLY! almost touching the device, its close-range bar saying RIGHT HERE"> |
| <img src="../screens/fox-hunt-map.png" width="320" alt="The fox hunt map, a trail turning from blue to white with the hottest spot ringed"> |
| <img src="../screens/fox-hunt-lost.png" width="320" alt="Fox hunt with SIGNAL LOST, not heard for 39 seconds"> |

Which radios listen:

- **A Wi-Fi device** is heard best by a USB adapter in monitor mode that waits on the device's own channel and hears every beacon it sends, about ten a second. The hunt sets this up by itself, whatever **Deep scan** is set to, and puts the adapter back when it ends. Every other adapter that covers the device's band scans for it too, the built-in Wi-Fi included, and the USB adapters scan only the device's channel, several times a second. If the radio helper is missing, the adapters scan as usual, every few seconds, and the screen says why.
- **A Bluetooth device** is heard by the built-in Bluetooth and by any USB Bluetooth adapter at once, read ten times a second.
- The radio that hears the device most often steers the meter, because two radios of different strength would make it jump. If it goes quiet, the next one takes over from where the meter stood. An adapter plugged in or pulled out during a hunt joins or leaves it within a few seconds.
- A USB Wi-Fi adapter hears louder than the built-in radio, so its readings are brought down to the built-in radio's scale: by 8 dB to begin with, and by the real difference once both have heard the device together. **D** shows it for each radio.

Good to know:

- Readings are smoothed, so the meter moves about a second after you do. Turn slowly, and stop for a moment when it changes.
- Your body blocks the signal. If it gets colder when you turn around, the device is behind you.
- **HOLY MOLY!** begins where a usual device reads from about a meter away: -36 dBm for Wi-Fi, which sends louder, and -48 dBm for Bluetooth. Every level under it is 8 dB, about twice as far each time, so **VERY HOT** is a couple of meters, **HOT** the same room and **WARMER** the next one. A Bluetooth device that says how loud it sends moves its levels to match.
- No device tells its true power, and a loud one reads hot from further away. So **HOLY MOLY!** also never begins more than 8 dB under the strongest signal the hunt has heard: once you have passed close to the device, the top level means back at that spot. **R** sets that back along with the peak, as after a reflection that read stronger than the device ever does.
- Once a hunt has its first few readings, a single odd reading never moves a level. A radio that hears the device often changes a level only after two readings in a row ask for it. The first two or three readings of a hunt, or after **SIGNAL LOST**, set the level directly.
- Phones, AirTags and many trackers change their Bluetooth address every 15 minutes or so. When such a device goes quiet for 6 seconds, the screen says **SEARCHING** and the hunt listens for a new address that advertises just as the device did. When it finds one, it follows it and says "It changed its address. Still following it." If several lookalikes are around, such as a few iPhones, it waits for the one whose signal matches the last reading. If that never comes clear, go back to Recon and pick the device again.
- **SIGNAL LOST** means it has not been heard for a few seconds. Keep moving; the hunt picks it up again when it is heard.
- The fox hunt only listens. Nothing is sent to the device.
- On a DIY Pi, **OK** twice in Recon still opens the signal finder. The fox hunt comes to the square screens in a later version.


## How Flock cameras are found

A Flock camera is quiet most of the time, so Quartermaster uses every sign that a scan can hear. It works in two steps.

**With Deep scan off,** a normal wardrive and Recon find a Flock camera from the Bluetooth adverts of its battery and from its own Wi-Fi network. Nothing needs to be set up. The check for the maker ID is the one that ESP32 Marauder's Flock Sniff makes.

| What is heard | Graded as |
| --- | --- |
| A Bluetooth advert with the service of a Flock accessory | Strong signature |
| A Bluetooth advert with the maker ID of Flock's batteries (Xuntong, 0x09C8), with no name or with a battery, serial number, `FS-` or Flock name | Medium evidence |
| A Bluetooth battery name: `Penguin-` and 10 digits, or `FS Ext Battery` | Medium evidence |
| A Bluetooth name of exactly 10 digits, the serial number of a battery, with no maker ID and on a random address that stays the same | Medium evidence |
| A Wi-Fi network named `Flock-` and the last six characters of its own address, the name of a camera's own access point | Medium evidence |
| A Wi-Fi network or Bluetooth device with the address prefix of Flock Safety itself (B4:1E:52) | Strong signature |
| A Wi-Fi network named `Flock Camera` | Medium evidence |
| Only a name with "Flock" or "Penguin" in it, a 10-digit name on any other kind of address, or an address prefix that Flock shares with other makers | Weak hint |

Medium evidence and strong signatures alert with the settings a new install has. Weak hints are saved without an alert, because fitness machines, office gear and home networks match them too. A 10-digit name or an `FS-` name that comes with the maker ID of another company is not listed at all.

**With Deep scan on,** all of that still works, and a spare USB adapter also hears the probe requests a camera sends while it looks for its network. A normal scan cannot hear those. This is the method of flock-you, and it finds cameras that show no network and no Bluetooth of their own. See [Deep scan](deep-scan.md). A Dragon Detector on USB hears the probes too.

## How sure a match is

- **An address prefix** is graded by who it is registered to in the IEEE list: a block registered to the maker of the device itself, such as Axon, Flock Safety, Motorola's ALPR blocks, Hikvision, Dahua, Axis, Ring or Skydio, is a **Strong signature**. A block of a parent company whose range is much wider than the product, such as Amazon's Ring blocks, Luxottica or DJI, is **Medium evidence**. A block of a chip or module maker that many products share is a **Weak indicator**. A random or locally administered address is never matched to a maker.
- **Strong signatures** also include: the Axon and TASER maker ID or services, a `BWCDEVICE` advert and a `BodyWorn` name, an Axon camera's own network (`AB2-`, `AB3-`, `AB4-` or `AXON-`), the Flock accessory service, a Flipper Zero's own Bluetooth services (3081 to 3083), a Pwnagotchi beacon, Tile and SmartTag services, the maker IDs of Arlo, Hikvision, Yi and GoPro cameras, a HomePod's Hey Siri advert, a decoded drone Remote ID, and an evil twin.
- **Medium evidence** includes the name `Flipper`, the networks `Pineapple_` and `pwned`, Chipolo tags, HeyCyan camera glasses and a deauth flood.
- **Kept lower on purpose.** A Bluetooth name that only says Axon or Flock, an `FS-` name without Flock's battery maker ID, a network named just `Flock`, a single Meta identifier (Meta's IDs are on Quest headsets too), dashcam hotspot names and an AirTag that is with its owner stay weak hints. Most of them were heard on real drives on things that were not cameras.
- **Not used.** Flipper Devices' maker ID and Wi-Fi prefix only ever came from the BUSY Bar desk sign, so they are no longer called a Flipper. An Apple pairing advert is AirPods unless it carries the AirTag's model.

## KARR car alarms

**KARR car alarms** covers the remote module of a KARR Security car alarm. Car dealers fit these modules to the cars they sell, so there are many of them, above all in the southwestern United States. It is on from the start, in Drive Alerts and in Recon. Its alert says **KARR car alarm** and its tone is **Blip**, which you can change in **Settings > Alert me about**.

- A module is known by its Bluetooth name: `QT ` and eight characters for the Bluetooth model, `DR ` and eight characters for the model with Bluetooth and a cellular modem. The pattern comes from the wardriving survey in the paper "BLE Theft Auto" by researchers at UC San Diego.
- The match is on the name alone, so it is graded medium: another device could use such a name. Quartermaster only listens. It never connects to a module and never sends it anything.
- Like the other kinds outside the first four, a module alerts once it has been heard twice, at least two seconds apart.
- A car lot can have dozens of them. When more than 15 new ones are heard within a minute, the kind goes quiet for five minutes, as for every kind. To switch it off for good, turn it off in **Settings > Alert me about**, and in the **Watch list** for Recon.
- If you already used Quartermaster, an update switches this kind on once. Switched off after that, it stays off.

## Adult devices

**Adult devices** covers connected adult toys and the remotes of LoveSpouse toys. It is off until you turn it on: in **Settings > Alert me about** for Drive Alerts, and in the **Watch list** for Recon. Its alert says **ADULT DEVICE**. Its tone is **Oo la la**, in Drive Alerts and in Recon, and you can pick another one in **Alert me about**. In Drive Alerts it needs two sightings before it alerts, like most kinds. Recon alerts at the first sighting, as it does for every kind. Until 1.4.19 this kind was called **18+**.

| What is heard | Graded as |
| --- | --- |
| The Bluetooth service that Lovense toys, and toys made from the same parts, advertise | Strong signature |
| A LoveSpouse command: the advert that the LoveSpouse phone app sends to these toys, and that radio tools such as a PortaPack with Mayhem or a Flipper Zero with BLE Spam send too | Strong signature |
| The Bluetooth service of a We-Vibe, Satisfyer, MysteryVibe or Kiiroo toy | Medium evidence |
| The maker data of a Lovense or Svakom toy | Medium evidence |
| A product name that only such a toy uses, such as a name that starts with `LVS-`, `We-Vibe` or `OhMiBod`, or names such as `The Handy` and `KEON` | Medium evidence |
| A Lovense name: `LOVE-` and then only letters and digits, such as `LOVE-Lush`, together with the serial service of Lovense toys | Medium evidence |
| A Kiiroo name that other products use too, such as `Cliona` or `Pearl 3`, together with Kiiroo's service | Medium evidence |
| A Satisfyer name, which starts with `SF` and a space, together with the maker ID of its Bluetooth chip | Medium evidence |

- LoveSpouse toys only listen. What Quartermaster hears is their remote: the phone app, or a radio tool that sends the same commands. So that alert means someone nearby is sending commands to such a toy, or trying out a tool that sends them.
- The signatures come from Dragon Detector, the Adult Toys app of Mayhem for the PortaPack, and the device list of the open source buttplug.io project. Short and common names, such as "Lush", "Pearl" or "Wand", are left out on purpose, because other products use them too. A `LOVE-` name or a Kiiroo name such as `Cliona` counts only together with the toy's own service, for the same reason.
- Quartermaster only hears the adverts these toys and remotes send to everyone nearby. It never connects to one and cannot control one.
- An alert tells you something private about a person nearby, so use it with care. The wardrive log is the same with adult devices on or off.

## What cannot be detected

- **Flock cameras** often show no network or Bluetooth signal of their own as you pass. Without [Deep scan](deep-scan.md) (or a Dragon Detector) they are only found when they do. See [How Flock cameras are found](#how-flock-cameras-are-found).
- **Meta glasses** and other Bluetooth devices are only seen while they send Bluetooth adverts. A device that is not advertising as you pass is missed.
- **Silent devices** that send nothing while you pass cannot be seen at all. A camera recording to a memory card, with its radio off, is invisible.
- **LoRaWAN** is heard on one channel and one data rate only, so many networks are missed. See [LoRaWAN](aircraft-and-lora.md#lorawan-networks).
- Detection is best effort. A device may simply be quiet as you pass it.

## On a DIY Raspberry Pi

Drive Alerts and Recon work as on the CardputerZero. These things are different:

- **LoRaWAN networks** is not offered, because it needs the Cap LoRa-1262. **Settings > Alert me about** lists the other 20 kinds.
- The HATs have no speaker. Quartermaster plays alert tones on the Pi's default sound output, if there is one. Alerts always show on the screen.
- An alert shows as a box with a short line, such as "Flock camera", at the bottom of the screen. **Settings > Alert position** can put it at the top.
- The small wardrive screen does not show the number of alerts or the quiet time left. Hold **K3** and choose **Alerts** to see the alerts of the drive.
- **Alert me about**, **My alerts**, **No alerts for** and the Recon watch list are lists made for the HAT: each row is a kind with **On** or **Off**, or an entry, and the band under the list says what the chosen row does. In **Alert me about** the band shows the tone of the chosen kind. On the 1.44inch HAT the rows of **My alerts** and **No alerts for** leave out whether an entry is a name or an address, so a whole address fits.
- The alert list and Recon show the CardputerZero layout. See [What fits on the small screen](wardrive.md#what-fits-on-the-small-screen).

With the buttons of the HAT, a quiet time starts from the **K3** list while an alert shows, or from the alert list.

| On the CardputerZero | On a DIY Raspberry Pi |
| --- | --- |
| **Del** while a banner shows | **K3**, then **Dismiss alert** |
| **Q** while a banner shows | **K3**, then **Quiet 10 min** |
| **Q** on the wardrive screen during a quiet time | **K3**, then **End quiet** |
| **A** on the wardrive screen | **K3**, then **Alerts** |
| **Q** in the alert list | **K3**, then **Quiet 10 min**, or **End quiet** with the time left, such as **End quiet (9m)** |
| **N** on an alert's details screen | **K3**, then **No alerts** |
| **Z** / **C** in **Alert me about** | Move the joystick left or right |
| **P**, **T** and **D** in **Alert me about** | **K3**, then **Play**, **Mute** or **Defaults** |
| **A** and **D** in **My alerts** | **K3**, then **Add** or **Remove** |
| **D** in **No alerts for** | **K3**, then **Remove** |
| **R** on the menu | Choose **Recon** and press **OK** |
| **Space** in Recon | **K3**, then **Start** or **Stop** |
| **T** in Recon, before starting | **K3**, then **Watch list**. In the watch list, **K3** offers **All on**. |
| **A** in Recon | **K3**, then **All** or **Flagged** |
| **S** in Recon | **K3**, then the sort, such as **Threat**. Choosing it moves to the next sort. |
| **R** in the signal finder | **K3**, then **Reset peak** |

| Waveshare 1.44inch LCD HAT | Waveshare 1.3inch LCD HAT |
| --- | --- |
| <img src="../screens/diy/128/alert.png" width="256" alt="A wardrive on the 1.44inch HAT with an alert box at the bottom that says Flock camera"> | <img src="../screens/diy/240/alert.png" width="240" alt="A wardrive on the 1.3inch HAT with an alert box at the bottom that says Flock camera"> |
| <img src="../screens/diy/128/recon.png" width="256" alt="Recon on the 1.44inch HAT in the CardputerZero layout, with flagged devices and their kinds"> | <img src="../screens/diy/240/recon.png" width="240" alt="Recon on the 1.3inch HAT in the CardputerZero layout, with flagged devices and their kinds"> |
