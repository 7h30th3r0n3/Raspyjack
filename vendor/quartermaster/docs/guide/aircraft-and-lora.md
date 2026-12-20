# Aircraft and LoRa mesh

[Back to the guide](README.md)

## Aircraft (ADS-B)

Aircraft send out their position with a signal called ADS-B. With an **RTL-SDR stick** (a cheap USB radio with the RTL2832U chip), Quartermaster logs the aircraft around you, for **WDGWars and Wardrift**. WiGLE does not take aircraft, so they are never sent there.

1. Nothing to install. The radio tools (the `rtl-sdr` package) come with Quartermaster. They add no service, so nothing runs until a wardrive listens or you open the [aircraft viewer](#aircraft-viewer).
2. Restart the Cardputer once after the first install. This keeps the TV driver off the stick and gives you access to it.
3. Plug in the stick, before or during a wardrive.
4. Start a wardrive. The wardrive screen counts the aircraft, and the Hardware screen shows the stick.

**Settings > Aircraft (ADS-B)**:

- **Auto** (default): listens whenever a stick is plugged in.
- **On**: always listens, and says when the stick is missing.
- **Off**: never listens.

During a wardrive Quartermaster starts `rtl_adsb` (the decoder from rtl-sdr) at a low priority and stops it with the wardrive. Wi-Fi and Bluetooth come first: when the air is very busy, some aircraft messages are skipped rather than slow the wardrive.

**You do not need to install readsb.** Quartermaster uses `rtl_adsb`, which comes with it. Only when `rtl_adsb` is missing does it start a readsb, and only one built with RTL-SDR support. On the CardputerZero, Debian's readsb package has been found to lack RTL-SDR support, so it cannot open the stick. If a readsb or dump1090 that you set up yourself already runs, and its `aircraft.json` in `/run` is up to date, Quartermaster reads that and does not start anything.

Each aircraft is kept once, with its closest and its furthest position. When the wardrive stops, an `.aircraft.json.gz` file goes beside the WiGLE log and is sent to WDGWars and Wardrift. Wardrift only gives points for aircraft heard in the last 3 days, so keep uploads on.

What the Hardware screen says about the stick:

| Message | Meaning |
| --- | --- |
| Ready. It listens in the next wardrive. | All is fine. |
| Running | It is listening now. |
| Uses the aircraft program that already runs | A readsb or dump1090 of your own is used. |
| Not plugged in | No stick found (with the setting on On). |
| Off in Settings | The setting is Off. |
| No permission yet. Restart the Cardputer once. | Restart once after installing. |
| Restart the Cardputer once to use it | The TV driver still holds the stick. Restart once. |
| In use by another program | Close the other program that uses the stick. |
| rtl-sdr is missing. Reinstall Quartermaster | Reinstall with `apt` (see [Install](install.md)). |
| It stopped. Trying again soon. | It restarts by itself. |
| Removed. Listens again once it is back. | The cap was pulled off during a wardrive. Put it back and LoRa listens again within about 5 seconds. |

## HackRF and PortaPack HRF mode (experimental)

Quartermaster 1.5.11 adds **Radio > HackRF > Check**. Opening the page does nothing until
Check is selected. It checks the selected serial, current user's USB-node permissions, the cooperative
Quartermaster reservation, and bounded help/version responses from the host tools. A free reservation
does not prove that another program has released USB. A successful check is not a reception test or
confirmation of matching Pro firmware and host-library versions. No radio is opened by this check.
Spectrum-tool availability is reported separately and is optional for aircraft reception.

For the same local report from a CardputerZero terminal:

```sh
cd /usr/share/APPLaunch/apps/quartermaster
python3 -m quartermaster.sdr.hackrf_check
```

Use `--serial` followed by the full 32-character serial when more than one receiver is attached.
This command does not change the saved aircraft source. Its exit status is 0 when the listed host
checks pass and 1 when setup is incomplete. A disconnected receiver is an incomplete check, not a fault.

Quartermaster **1.5.6** adds an optional experimental HackRF aircraft source. It receives 1090 MHz ADS-B through the
existing aircraft decoder, wardrive log and viewer. The default **Aircraft source > Default (RTL / system)**
keeps the existing RTL-SDR and system-feed behavior. Physical reception and simultaneous scanning performance
still require acceptance on each host.

1. Connect the HackRF to a Linux host. On a PortaPack, enter **HRF / HackRF USB mode**; the standalone ADS-B
   application on the PortaPack does not expose the host receiver. HackRF Pro and H4M Pro must present a
   compatible HackRF USB identity and a complete USB serial number.
2. Install the optional **hackrf** host tools and a compatible **FlightAware dump1090-fa** build for your host.
   Quartermaster looks for `hackrf_transfer` and `dump1090-fa` (or a FlightAware build named `dump1090`).
   Distribution packages differ; use the distribution or FlightAware installation instructions if the decoder
   is absent. An arbitrary `dump1090` fork is not interchangeable. Quartermaster checks the required file input,
   raw output and version capabilities before opening USB.
   HackRF Pro requires host tools and libhackrf with Pro support; older distribution packages may predate it.
   See [isolated HackRF host-tool setup](hackrf-host-tools.md) for a pinned, reversible installation and firmware compatibility limits.
3. Stop the wardrive and close the aircraft viewer. In **Settings > Aircraft source**, select
   **HackRF (experimental)**. Under **HackRF receiver**, choose the connected serial, or use **Only connected
   HackRF** when exactly one is attached. A saved serial is retained when unplugged and is never silently
   replaced by another receiver.
4. Leave **Aircraft (ADS-B)** on **Auto**, or select **On** to see status even when unplugged. Open
   **Radio > Aircraft** to listen, or start a normal wardrive to record uploadable AIR logs. A usable GPS fix
   and **Stop + save** retain the existing wardrive requirements.
5. During a wardrive, the viewer shares the same receiver and frames. Close the viewer without ending the
   wardrive; reception continues. Save and stop before a Spectrum check. Both features share a serial lock,
   and other programs holding USB are reported rather than terminated.

This profile uses **2.4 MS/s**, or **4.8 MB/s of IQ bytes**, at 1090 MHz. Signed samples are converted in bounded
memory chunks to the unsigned samples expected by the decoder; no IQ file is written. The RF amplifier and
antenna power stay off. The decoder uses CRC checks without two-bit error correction, and Quartermaster keeps
its existing valid-frame admission rules. A missing, incompatible, busy or disconnected receiver is shown
explicitly; selecting HackRF does not silently switch to an unrelated RTL receiver or system feed.

An increasing raw-frame count alone does not establish an aircraft sighting. The viewer and wardrive retain
the existing CRC and two-valid-frame checks. Wardrive records also retain the normal GPS and counting rules;
opening the viewer does not bypass them. **Stop + save** includes the final complete decoded frames still
waiting in the receiver before it finishes the AIR log.

The 2.4 MS/s profile follows the working low-rate integration, but HackRF's hardware documentation recommends
at least 8 MS/s because of ADC and analog-filter behavior. It is not a claim of maximum sensitivity.
Higher-rate sampling with filtered decimation would add load and is not part of this profile.
See the [HackRF sampling-rate guidance](https://hackrf.readthedocs.io/en/latest/sampling_rate.html) and
[FlightAware decoder source](https://github.com/flightaware/dump1090).

On a **CardputerZero or Zero 2 W**, this receiver adds CPU work and USB traffic alongside Wi-Fi, Bluetooth and
GPS. Software tests do not establish RF reception, power stability or wardrive throughput. Use an appropriate
1090 MHz antenna and suitable USB power, and compare the saved performance report, GPS freshness, screen/audio
responsiveness and network collection before relying on it. Switch **Aircraft source** back to **Default** to
return to the existing receiver path. Optional tools do not become mandatory dependencies for regular users.

For a host acceptance check, first confirm that **Radio > Aircraft** shows aircraft with the selected HackRF.
Then start a wardrive with a valid GPS fix, reopen the viewer, and confirm that aircraft also enter the wardrive
count. Close the viewer and check that counting continues. **Stop + save** should leave an aircraft log under
**Upload logs** when an aircraft was admitted. Finally, remove and reconnect the selected receiver during a
new session: reception should resume for that serial without changing the session or selecting another device.
Record the host, tool versions, antenna and power arrangement alongside the result; a pass on one host does
not establish reception or scanning performance on the others.

Hackberry Pi needs a Quartermaster Lite build containing its native HackRF adapter; Quartermaster Desktop
has its own Linux adapter. The CardputerZero package alone does not update either application. Their own
development guides identify the matching integration and test status. Native Windows reception is not
provided by this Linux backend.

## Aircraft viewer

The viewer shows the aircraft the stick hears right now. It works with or without a wardrive.

1. Press **A** on the menu for **Radio**. The **Aircraft** line says "Ready" when the stick can listen.
2. Press **OK**. When the stick cannot listen, a note tells you why, with the same messages as the table above.

The viewer also opens from **Hardware**: when the RTL-SDR card says "Ready" or "Running", the bottom line shows **A Aircraft**. Press **A**. On a DIY Raspberry Pi, see [The aircraft viewer on a Pi](#the-aircraft-viewer-on-a-pi).

**The list.** One row per aircraft: its callsign (or its ICAO code in blue when it sent no callsign), height in feet, speed in knots, distance and direction from you, and how long ago it was last heard. The nearest aircraft is first. Aircraft with no known distance follow, the latest first. **Tab** changes the order to the latest first. Distance needs a GPS fix and a position from the aircraft in the last minute. A dash means "not heard".

**One aircraft.** Press **OK** on a row. You see everything it sent: ICAO code, callsign, squawk, category, barometric and GNSS height, ground speed, heading, vertical rate, position, distance from you, message count, and when it was first and last heard. A field the aircraft did not send says "Unknown". Quartermaster never fills in a guess. An aircraft that stands still has a ground speed of 0 kt and no direction, so its heading says "Unknown". An aircraft heard again after five minutes of silence starts afresh: only what it sends from then on is shown. Signal strength says "Unknown" with `rtl_adsb`, which does not report it.

**The track.** Press **OK** again. The north-up diagram fits the received aircraft positions, with a scale bar in metres or kilometres. A hollow marker identifies the first retained position; the latest position is cyan, or amber when older than a minute. A direction arrow uses the aircraft's reported true ground track; when that is unknown, a diamond marks its position. A green cross shows you only when your GPS position is inside the fitted view; otherwise the screen says you are off map or have no fix. The position list is newest first. Gaps longer than two minutes stay disconnected. The diagram retains up to 240 positions; older points are thinned on long tracks. It is a local ground-track diagram, with approximate scale over large areas, not a basemap or an extrapolated route.

Origin and destination are not sent by aircraft. The route is only the part of the flight you heard.

### Saving a capture

Press **S** in the list to start a capture. Everything still in memory goes into it first: the track of every aircraft in the list and the last 20,000 frames. From then on every position and every frame is written to disk. Press **S** again to end it. Leaving the viewer ends it too. Press **L** to see the captures, and **D** there to delete one.

A capture is two files in `~/quartermaster/aircraft`:

| File | What is in it |
| --- | --- |
| `quartermaster_<date>-<time>.track.csv` | One line per position: `Time` (UTC), `ICAO`, `Callsign`, `Latitude`, `Longitude`, `AltitudeFt`, `SpeedKt`, `Heading`, `VerticalRateFpm`, `Squawk`. A field not heard is empty. |
| `quartermaster_<date>-<time>.frames.avr` | Every raw Mode S frame heard, one per line, in the AVR format with timestamps: `@`, 12 hex digits of time, the frame in hex, `;`. |

The time in an AVR line counts in steps of 1/12,000,000 second from the second in the file name (UTC). dump1090 and readsb read these lines on their raw input port, for example `nc localhost 30001 < file.frames.avr`.

Good to know:

- Times are UTC from the GPS. The Cardputer has no battery clock, so the time the GPS gave is kept for as long as Quartermaster runs, also when the fix is lost.
- Before the GPS has told the time, the Cardputer's own clock is used. When the GPS then tells the time and the two differ by 2 seconds or more, the capture is moved to the GPS's time: its files get that time in their name, and every time in them moves by the same number of seconds.
- With no GPS time and a clock that was never set, a capture does not start. It says "The time is not known yet. Wait for a GPS fix."
- The files are written under hidden names and put on disk every few seconds. After a crash or a power cut, the capture is finished the next time the viewer opens.
- A capture ends by itself at 128 MB, or when storage is almost full.
- Captures are never uploaded.
- In Quartermaster 1.5.6, **U > Upload logs** from the aircraft list or **Local Captures** opens saved wardrive AIR logs. It does not upload the track/frame capture. See [Find aircraft and mesh uploads](uploads.md#find-aircraft-and-mesh-uploads).
- When a readsb or dump1090 of your own holds the stick, the viewer shows its aircraft. There are no raw frames then, so a capture has only the track file.

### The viewer and a wardrive

One stick has one reader. During a wardrive that listens for aircraft, the viewer reuses the existing receiver and reads the same frames. Reception remains subject to host load and radio conditions. A wardrive with **Aircraft (ADS-B)** set to Off does not listen, and the viewer says "This wardrive does not listen for aircraft". Starting a wardrive closes the viewer first, so the wardrive gets the stick.

## Listen

**Radio > Listen** plays one frequency through the speaker with an RTL-SDR stick. Listen is receive only: it never transmits. What you may listen to, record or pass on differs by country, and the first time you open Listen it says so and asks you to continue.

1. Press **A** on the menu for **Radio**, move to **Listen** and press **OK**. It starts playing where you left it, the first time on FM radio.
2. Press **P** for the presets: FM radio, Airband, Air emergency (121.5 MHz), Marine VHF and 2 m ham radio everywhere, Weather radio and FRS and GMRS in the United States and Canada, PMR446 in Europe. The list follows the country in Settings.
3. Press **Z** and **C** to tune. In a preset with channels they go to the next channel, and around at the end. The frequency changes on the screen at once, and the stick follows about a second after you stop pressing. Type a number to tune straight to a frequency in MHz, from 24 to 1766. A typed frequency takes the preset it lies in, so the arrows keep stepping the way that band is spaced.
4. Press **F** and **X** to set the squelch from off to 9. Under the squelch the speaker is silent. The bar shows the level and a mark on it shows the squelch. FM radio has no squelch.
5. Press **R** to record what you hear, and **R** again to save it. **L** lists the recordings, and **D** there deletes one. The one still being recorded is marked and stays until you stop it.
6. Press **OK** to stop and to start again. **O** lists every command, with **Mode** (AM, FM or FM radio), **Step**, **Gain** and **Volume** among them. **M**, **S**, **G** and **V** are the same commands as keys.

![Listen in Radio: marine channel 16 playing, with the level and the squelch](../screens/listen.png)

The bar means something different in each mode, because the stick's sound is all there is to measure. On AM it is how strong the carrier is. On FM it is how clear the signal is: an empty channel is all hiss and reads near zero. On FM radio it is only how loud the programme is. None of them is a calibrated strength.

A recording is a WAV file in `~/quartermaster/listen`, named after the time, the frequency and the mode. It holds only what came through the squelch, with a short silence where the squelch was closed. A recording ends by itself after 30 minutes or 64 MB, when the storage is almost full, and when you tune away. Recordings are never uploaded.

Listen opens the stick, so it follows the same rule as the check below: it only plays while nothing else has the stick, and never during a wardrive, Recon or a fox hunt. Leave the screen and it stops. If you start a wardrive while it plays, the radio is stopped first and the wardrive starts by itself. Alert tones belong to a wardrive and to Recon, and Listen is stopped while those run, so it never plays over one.

Aircraft speak AM in channels 25 kHz apart, and in Europe 8.33 kHz apart, where Listen shows the channel's name beside the frequency. A stick whose clock is far off can miss such a narrow channel, so measure the clock once in **Radio > Stick** and keep the correction: Listen uses it. The marine preset tunes the ship side of each channel. On channels where the coast station answers on a second frequency, you hear only the ships.

## The stick itself

**Radio > Stick** says which RTL-SDR stick is plugged in, who is using it and whether it is healthy. Looking at the screen never opens the stick, so it is safe to open during a wardrive.

1. Press **A** on the menu for **Radio**, move to **Stick** and press **OK**.
2. The screen shows the stick's name, its serial number, its USB port, and who is using it: "Free", the wardrive, the aircraft viewer or another program. An RTL-SDR Blog V4 is named as one.
3. Press **T** to check the stick. Quartermaster reads it for 5 seconds with `rtl_test`, then says "Good" or what is wrong: samples lost on the way, where another USB port or a shorter cable helps, a stick that another program holds, a stick without a tuner, or an rtl-sdr that is too old for a Blog V4. Under the verdict are the tuner and its gains.
4. Press **M** to measure how far off the stick's clock runs, in ppm. The first reading takes 15 seconds, the number settles after about a minute, and the measurement ends by itself after 2 minutes. **M** again ends it sooner.
5. Press **S** to keep the measured number as the correction, or to go back to none. The correction is kept for the radio tools that tune the stick to a frequency. Hearing aircraft does not need it.

![Stick in Radio: an RTL-SDR Blog V4 after a check and a clock measurement](../screens/stick.png)

One stick has one reader. So a check or a measurement only runs while nothing else has the stick, and never during a wardrive, Recon or a fox hunt: the scan comes first. Leave the screen and the check ends. If you start a wardrive while a check runs, the check is stopped first, the stick rests for half a second, and the wardrive starts by itself. A program that reads the stick is always asked to stop and given time to let go, because a stick whose reader was cut off can stay stuck until it is unplugged.

With two sticks plugged in, **Z** and **C** switch between them, and the check runs on the one shown.

## LoRa mesh: Meshtastic and MeshCore

With the **M5Stack Cap LoRa-1262** fitted, Quartermaster also logs the Meshtastic and MeshCore nodes around you (small long-range radios people use to chat without phone networks), for **WDGWars and Wardrift**. WiGLE does not take them. A wardrive only listens. It never sends anything on LoRa.

1. Nothing to install.
2. Restart the Cardputer once after the first install.
3. Fit the cap. Quartermaster checks that the radio on the cap answers when it opens, and on **Auto** it keeps looking while the cap is not found: a cap fitted while Quartermaster runs is found within about 10 seconds, during a wardrive too, and says "LoRa cap found". The wardrive then listens on it, whichever GPS gives the position, such as a USB GPS.
4. **Settings > LoRa mesh** is on **Auto**, so every wardrive listens when the cap was found. **On** always listens and says when the cap is missing. **Off** never listens.
5. Set **Settings > Country**. Quartermaster asks the first time you start a wardrive with the cap.

The country picks the band:

| Country | Meshtastic (LongFast, default channel) | MeshCore (public) |
| --- | --- | --- |
| United States, Canada, Mexico | 906.875 MHz | 910.525 MHz |
| Europe and the United Kingdom | 869.525 MHz | 869.618 MHz |
| Australia | 919.875 MHz | 915.800 MHz |
| New Zealand | 919.875 MHz | 917.375 MHz |
| South Korea | 922.875 MHz | |
| Brazil | 903.875 MHz | 923.125 MHz |

Brazil's MeshCore channel is receive-only. It is above the cap's [published 923 MHz range](https://docs.m5stack.com/en/cap/Cap_LoRa-1262); reception was verified on one cap and may vary by unit.

The cap cannot reach the bands of other countries (such as Japan, Taiwan or India), and has no band for the Country choice **Anywhere else**. There it does not listen, and the Hardware screen says "No LoRa band for this country". One radio cannot hear Meshtastic and MeshCore at the same time, so where there are both, Quartermaster listens to each in turn, 30 seconds at a time.

What is kept:

- **Meshtastic:** every node heard on the default channel. Its name, role and position come only from the public default channel. Messages that came over the internet (MQTT) are skipped.
- **MeshCore:** nodes that send an advert with a correct signature.
- Each node once, with its closest and furthest sighting, the signal and how many hops away it was.

When the wardrive stops, a `.mesh.json.gz` file goes beside the WiGLE log:

- **WDGWars** gets each node at the position the node gives out about itself. Nodes that give no position are not sent.
- **Wardrift** gets every node, with its position when it gives one.

What the Hardware screen says about the cap:

| Message | Meaning |
| --- | --- |
| Ready. It listens in the next wardrive. | All is fine. |
| The channel and frequency, in green, such as "Meshtastic LongFast 906.875 MHz", with a packet count | It is listening now, on that channel. |
| Starting | The listener is starting. |
| Off in Settings | **LoRa mesh** is set to Off. |
| Set your country in Settings. | Choose a country first. |
| Looking for it | It is being checked. |
| Not found. Plug it in, then switch on. | No cap answered. On **Auto**, Quartermaster looks again every 10 seconds. |
| No permission yet. Restart once. | Restart once after installing. |
| In use by another app | Close the other app. |
| Parts are missing. Reinstall Quartermaster. | Reinstall with `apt`. |
| No LoRa band for this country | The cap cannot listen in your country. |
| It stopped. Trying again soon. | It restarts by itself. |

The wardrive screen may say "LoRa uses the US 915 band. Set your country in Settings." until you choose a country.

### A USB LoRa stick instead of the cap

Without the cap, a USB LoRa stick does the same: the **Elecrow MeshStick**, the **MeshToad** and the **MeshTadpole**, and sticks made like them, such as the **Glytch Mesh Mod**. Each is an SX1262 radio behind a CH341 USB bridge, the sticks Meshtastic's own Linux program uses. Plug it into the Cardputer's USB port:

- On **Auto**, the stick is found within about 10 seconds and the toast says, for example, "MeshStick found". Wardrives, the LoRa wardrive and **Radio > LoRa** then use it as they use the cap, sending included.
- **Radio > LoRa > Radio device** selects **Auto**, **LoRa cap only** or **USB LoRa only**. Auto keeps using a fitted cap first. Choose USB LoRa only to use a stick while the cap supplies GPS. Save and stop a wardrive before changing its radio. One LoRa radio is used at a time.
- Pull one out during a wardrive and LoRa pauses. Plug the cap or a stick back in and it listens again within about 5 seconds.
- The Hardware screen shows the stick by its name, such as "MeshStick for mesh nodes", with the same messages as the cap.
- "In use by another app" means a program such as `meshtasticd` holds the stick. Stop it first.
- "No permission yet. Restart once." can show the first time after installing. Plug the stick in again, or restart once.
- A stick that does not answer as a LoRa radio is left alone until it is plugged in again. Quartermaster only reads from it, so a CH341 that is something else, such as a flash programmer, is never written to.
- A MeshToad can draw more than a USB port gives, so it sends at a lower power than the cap. Listening is the same.

## LoRa in Radio

**Radio > LoRa** shows the mesh nodes and packets as the cap hears them. It only listens, until you turn on [sending](#sending-a-message) and send a message yourself. A wardrive never sends anything.

1. Press **A** on the menu for **Radio**, then move to **LoRa**. The line says "Ready" when the cap can listen, and "No cap" when none is fitted.
2. Press **OK**, then choose **Mesh nodes**. The list shows every node heard, the latest first: its name, how many nodes passed it on, how strong it was, and how long ago it was heard. **MT** is Meshtastic and **MC** is MeshCore. A node that has not told its name yet shows its ID. **Messaging** opens the public chat directly and lets you choose a network to stay on. **Packets** opens the packet feed directly.
3. Press **OK** on a node for its details: network, name, ID, kind, signal, and the position the node gives of itself.
4. Press **Tab** for **Chat**: the public messages heard, the newest first, with who sent each one. Press **OK** on a message to read it whole.
5. Press **Tab** again for the packets, the newest first, with what each one is, such as "Node info", "Position", "Message", "Advert" or "Channel message". Press **Tab** once more for the nodes.

![LoRa in Radio: the mesh nodes heard, latest first](../screens/lora.png)

![The public chat heard, newest first](../screens/lora-chat.png)

![The packets heard, newest first](../screens/lora-packets.png)

![One mesh node with its name, ID, kind and signal](../screens/lora-node.png)

Outside a wardrive, the screen listens by itself for as long as it is open, to Meshtastic and MeshCore in turn. It keeps what it hears in memory only: nothing is written to a file and nothing is uploaded. Leave the screen and it stops.

Press **L** to choose what it listens to: **All in turn**, **Meshtastic LongFast**, **Meshtastic LongTurbo** or **MeshCore**, each with its frequency for your country. One network all the time hears every message on it, where taking turns misses what is sent during the other's turn. LongTurbo is listed where the band has room for it, so not in Europe. The choice is kept. A wardrive always listens to LongFast and MeshCore in turn, whatever is chosen here.

During a wardrive, the screen shows what the wardrive already hears. It starts nothing, changes nothing and writes nothing, so the wardrive is not slowed and logs the same nodes. Nodes are counted once the wardrive has its GPS fix. Starting a wardrive while the screen listens closes that listening first, so the wardrive gets the cap.

Chat shows only what anyone can read: Meshtastic messages on the public default channels and MeshCore messages on its Public channel. Private channels and direct messages stay private. Messages are read only while this screen is open, are kept in memory, and are gone when you leave it. A wardrive never reads them, and no message is ever written to a log or uploaded. One radio hears one network at a time, 30 seconds each in turn, so some messages are missed. Press **L** and pick one network to hear all of its messages.

When nothing listens, the screen says why: "No LoRa cap", "LoRa is off", "Set your country" or "No LoRa band".

### Sending a message

You can send a public message from the chat, on Meshtastic LongFast, Meshtastic LongTurbo or MeshCore's Public channel. Sending is off until you turn it on. Nothing is ever sent by itself.

Fit the antenna before you send. Sending without an antenna can damage the cap.

1. Open **Radio > LoRa > Messaging** outside a wardrive and choose a public network. It stays on that network to listen for replies. **Tab** still switches between Chat, Packets and Nodes.
2. Press **S**. The first time, Quartermaster asks "Turn on LoRa sending?". Choose **Turn on**.
3. Pick the network. The list shows the name your message goes out under.
4. Type the message and press **OK**.

![The networks a message can be sent on](../screens/lora-send.png)

![Typing a message](../screens/lora-compose.png)

Your message shows in the chat as **You**, with how it stands:

| It says | What it means |
|---|---|
| Sending | It waits for a free moment on that network. |
| Sent | The radio sent it. |
| Repeated by 2 | Two relays were heard passing it on, so it reached the mesh. |
| No repeat heard | It was sent, and no relay was heard within 30 seconds. It may still have been received. |
| Not sent | It did not go out. Press **OK** on the message to read why. |

What to know:

- **It is public.** Anyone with a Meshtastic or MeshCore radio nearby can read it. Do not send anything private.
- **Your name.** The first time, Quartermaster makes a Meshtastic node number and names for the Cardputer, such as "Quartermaster 5678" and "QM-9f3c". They hold nothing of you or the device. To change them, press **S** and pick **Names and power**. Do not use your own name. The node number stays the same, so the mesh knows you again.
- **The first message tells your name.** On Meshtastic, a short note with your name goes out before your first message, and again after 3 hours, as every Meshtastic node does. MeshCore puts the name in each message.
- **Power.** **Names and power > Power** sets **Low** (10 dBm), **Normal** (17 dBm) or **High** (22 dBm). Normal is the default. Low is enough in a town with relays.
- **Limits.** Quartermaster keeps to your country's band, sends at most 6 minutes in an hour (3 in Europe), and leaves 3 seconds between two messages. The typing box shows the time used.
- **Where it works.** The United States, Canada, Mexico, Europe, Australia, New Zealand and Brazil. Other countries need the radio to listen before it talks, which this version does not do, so sending is not offered there.
- **To send on a network, listen to it.** A message goes out on a network while the cap listens to it. With **L** on **All in turn**, LongFast and MeshCore can be sent on, and a message waits up to a minute for its network's turn. To send on LongTurbo, press **L** and pick it.
- **MeshCore needs the time.** A message uses GPS time first. Without it, chat can use the system clock only when the OS confirms internet time synchronization. Otherwise the screen says "MeshCore needs GPS time or an internet-synchronized clock". This does not change wardrive GPS requirements.
- **A send can cut off a packet.** One radio cannot hear while it sends. A packet that arrives during those moments is missed.
- **A wardrive never sends.** During a wardrive **S** is not offered, and the Cardputer's own node is left out of the mesh log.
- **To turn it off,** press **S**, pick **Names and power**, then **Sending**.

### A LoRa wardrive

A LoRa wardrive logs mesh nodes and nothing else. Wi-Fi and Bluetooth are not scanned, nodes and the RTL-SDR stick are left alone, and nothing is sent over the air.

1. Open **Radio > LoRa** and wait until it says it is listening.
2. On the list of nodes, press **W**, then **Start**.
3. The screen says **LORA WARDRIVE** and counts the mesh nodes and packets, with the nodes latest first. As on any wardrive, nothing is counted before the GPS has a fix.
4. Press **OK** to stop and save.

It saves the same `.mesh.json.gz` and `.mesh.csv` files as any wardrive, and sends them to WDGWars and Wardrift. No WiGLE log is made, because there is no Wi-Fi or Bluetooth in it. When no node was heard, nothing is saved.

Your settings stay as they are: the next wardrive you start from the menu is a whole one again, with Wi-Fi and Bluetooth. **W** on the summary of a LoRa wardrive starts another LoRa wardrive. A LoRa wardrive listens to each network in turn, whatever **L** is set to. Alerts for LoRaWAN networks work on it as on any wardrive.

## LoRaWAN networks

LoRaWAN is used by sensors and meters that report over long distances. Turn on **LoRaWAN networks** in **Settings > Alert me about**, and keep **Settings > Alerts while wardriving** on (it is on by default). If Drive Alerts are off, LoRaWAN is not listened to. Then, while you wardrive with the cap, Quartermaster also listens for LoRaWAN messages for 30 seconds after each Meshtastic and MeshCore turn. It is off by default.

Each message carries a device address, and the start of that address names the network operator, such as The Things Network, Helium or a utility. Quartermaster alerts once per operator, not once per device. The content stays encrypted and is never read. LoRaWAN devices are not mesh nodes, so they are not written to the mesh file and are not uploaded.

Limits: it listens on one channel and one data rate only (903.9 MHz in the US, 868.1 MHz in Europe, 916.8 MHz in Australia, New Zealand and Brazil, 922.1 MHz in South Korea), so networks that use other channels or slower rates may not be heard.

## On a DIY Raspberry Pi

### Aircraft on a Pi

Aircraft work as on the CardputerZero. Plug the RTL-SDR stick into a USB port of the Pi. A Zero has only one USB port for data, so use an OTG hub when the GPS is plugged in too. The `rtl-sdr` package comes with the Pi package and with the ready SD card images.

A ready image already has what the stick needs, so you do not need to restart for it. After a manual install, the restart at the end of the [DIY guide](../diy.md#assemble-and-install-manually) does the same as the restart in step 2 above. On a Pi, two of the Hardware screen's messages about the stick name the Pi instead of the Cardputer: "No permission yet. Restart the Pi once." and "Restart the Pi once to use it". For either one, restart the Pi with `sudo reboot`.

### The aircraft viewer on a Pi

1. On the menu, choose **Hardware** and press **OK**.
2. Move to the card **Radio for aircraft (RTL-SDR)**. When the stick is ready, the card shows **K3: Aircraft**. Hold **K3** and choose **Aircraft**.
3. When the stick cannot listen, **K3** does not offer **Aircraft**, and the card says why, with the messages in the table above. With **Settings > Aircraft (ADS-B)** on **Auto** and no stick plugged in, there is no card.

**The list** has one aircraft per row. Under the list are the height, speed, distance and direction of the aircraft you are on, and how long ago it was heard. **REC** shows while a capture runs. **K3** offers **Save capture** (or **End capture**), **Sort** and **Captures**.

**One aircraft.** Press **OK** on a row. Move the joystick up and down to read everything it sent. Press **OK** again for the route.

**The track.** The north-up track fills the screen, with a scale bar and first/latest-position markers. Move the joystick down for the positions, newest first, and up again for the track. The receiver is marked only when it falls inside the fitted view.

**Captures.** In the list of captures, **K3** offers **Delete**.

| Waveshare 1.44inch LCD HAT | Waveshare 1.3inch LCD HAT |
| --- | --- |
| <img src="../screens/diy/128/aircraft.png" width="256" alt="The aircraft viewer on the 1.44inch HAT: callsigns in a list, and the height, speed and distance of the one picked"> | <img src="../screens/diy/240/aircraft.png" width="240" alt="The aircraft viewer on the 1.3inch HAT: callsigns in a list, and the height, speed and distance of the one picked"> |
| <img src="../screens/diy/128/aircraft-detail.png" width="256" alt="One aircraft on the 1.44inch HAT: its ICAO code, callsign, squawk, category and height"> | <img src="../screens/diy/240/aircraft-detail.png" width="240" alt="One aircraft on the 1.3inch HAT: its ICAO code, callsign, squawk, category, height, speed and position"> |
| <img src="../screens/diy/128/aircraft-route.png" width="256" alt="The route of an aircraft on the 1.44inch HAT: its received track, north arrow, scale bar and first/latest-position markers"> | <img src="../screens/diy/240/aircraft-route.png" width="240" alt="The route of an aircraft on the 1.3inch HAT: its received track, north arrow, scale bar and first/latest-position markers"> |

### Listen on a Pi

**Radio > Listen** works as on the CardputerZero, with the screen shown as a window you move with the joystick. Moving the joystick left and right tunes, up and down sets the squelch, and **OK** stops and starts. **K3** offers **Rec** and **More**, and **More** lists every command, with **Presets** and **Type a frequency** among them. The Pi needs a speaker that PipeWire plays through.

### The stick on a Pi

**Radio > Stick** works as on the CardputerZero. On the menu, choose **Radio**, then **Stick**, and press **OK**. **K3** offers **Check**, **Measure** and **Correct**, and **Stop** while one of them runs. With two sticks plugged in, move the joystick left or right to switch between them.

### No LoRa on a Pi

LoRa mesh and LoRaWAN need the Cap LoRa-1262, which only fits the CardputerZero. So a Pi has no **LoRa mesh** setting, no **LoRaWAN networks** alert, no **LoRa** line in Radio and no LoRa card on the Hardware screen. Its wardrives make no mesh files.
