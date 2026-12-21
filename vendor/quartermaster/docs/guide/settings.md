# Settings

[Back to the guide](README.md)

Press **S** on the menu. Move with **F** and **X**. The line at the bottom explains the setting you are on.

- **Z** and **C** step through the choices.
- **OK** opens a list of choices when there are more than two, or switches between the two.
- Some lines open their own screen, such as **Ignored networks**, **Keys** and **About**. On those, the bottom of the screen says **OK** Open.

Settings are saved at once. The settings in **Scanning**, **Deep scan**, **Logging** and **GPS** cannot be changed while a wardrive runs (except **Ignored networks**). Stop the wardrive first. While Recon runs, the **Deep scan** settings cannot be changed: stop Recon first.

Defaults are shown in **bold**.

## Scanning

| Setting | Choices | What it does |
| --- | --- | --- |
| Wi-Fi adapters | **All**, USB only, Built-in only | Which Wi-Fi radios scan. All uses every adapter at once. |
| Radio assignments | Wi-Fi: **Auto**, **All supported bands**, supported USB band subsets, or **Disabled**. Bluetooth: **Auto**, **Use this radio**, or **Disabled** | Auto keeps automatic allocation. Explicit USB limits require an available adapter; they do not turn on Monitor mode. Bluetooth remains separate. [Automatic Wi-Fi and radio choices](wifi-adapters.md#automatic-wi-fi-and-radio-choices). |
| Wi-Fi bands kept | **All**, 2.4 GHz, 5 GHz, 6 GHz, 5 + 6 GHz | Networks on other bands are left out of the log. |
| Pause between sweeps | **None**, 1 s, 3 s, 10 s | A rest between scans. None finds the most. A pause saves battery. |
| Channel priority | **Auto**, Popular + full sweeps, Full + popular (2 USB) | All modes share enabled channels among eligible radios. Choose full assigned sweeps, USB revisits, or mixed USB cadence. Monitor and Direct scans remain independent; Radio tuning uses the shared scan owner. Locked until activity and saving stop. [Modes and coverage limits](channel-priority.md). |
| Power guard | **On**, Off | Starts USB radios one by one and eases extra adapters when USB power runs short, so the GPS keeps going. See [Power](power.md). |
| USB hub power | **Auto**, Hub has power | Pick Hub has power if your USB hub has its own power supply plugged in, even if the hub says it does not. |
| Weakest signal kept | **Everything**, -90 dBm, -85 dBm, -80 dBm, -70 dBm | Ignores sightings weaker than this. (dBm is signal strength: -50 is strong, -90 is weak.) |
| Bluetooth scan | **On**, Off | Logs Bluetooth LE and classic devices. |
| Bluetooth radio | **Auto**, USB only, Built-in only | Picks the BlueZ controller for wardriving and Recon. Nodes use their own Bluetooth radios. |
| Random BLE addresses | **Log**, Skip | Phones change their Bluetooth address often. Skip keeps logs smaller. |
| Bluetooth check | 0.5 s, **1 s**, 2 s, 5 s | How often Bluetooth results are read. |
| Aircraft (ADS-B) | **Auto**, On, Off | Logs aircraft with the selected receiver. Auto listens when it is plugged in. See [Aircraft](aircraft-and-lora.md). The [aircraft viewer](aircraft-and-lora.md#aircraft-viewer) on the Hardware screen works with any choice when no wardrive runs. |
| Aircraft source | **Default (RTL / system)**, HackRF (experimental) | The test build can explicitly select a compatible HackRF/PortaPack in HRF mode. Optional tools and extra CPU/USB load apply. See [HackRF setup](aircraft-and-lora.md#hackrf-and-portapack-hrf-mode-experimental). |
| HackRF receiver | **Only connected HackRF**, selected USB serial | Select one serial when several are attached. A saved choice remains selected while unplugged. Stop the wardrive and close Aircraft before changing it. |
| LoRa mesh | **Auto**, On, Off | Logs Meshtastic and MeshCore nodes with a Cap LoRa-1262. Auto listens when one is found. |
| Country | **United States**, 43 other countries, or Anywhere else | Where you are. Nodes use the Wi-Fi channels, and the cap the LoRa band, allowed there. |
| USB load warning | **1,000 mA**, 1,500 mA | Sets the warning for the estimated total USB draw on CardputerZero. The port capacity, hub warnings and Power guard stay the same. See [Power](power.md#usb-load-warning). |

## Deep scan

See [Deep scan and the radio helper](deep-scan.md) for the full story.

| Setting | Choices | What it does |
| --- | --- | --- |
| USB monitor mode | **Off**, On, Debug all USB | Off uses ordinary scans. On uses the saved passive-monitor policy. Debug all USB gives each eligible disconnected Auto USB radio its own complete enabled-channel sweep; CPU/power protections remain active. Explicit per-adapter band selections stay on managed scans and are excluded from monitoring. Saved preferences remain intact. [Debug details](deep-scan.md#usb-monitor-debug). |
| Listen pattern | **Balanced**, Flock first | Balanced also covers busy 5 GHz channels. Flock first stays on channels 1, 6 and 11. |
| All adapters listen | **Auto**, Off, All USB | Auto reserves ordinary coverage per band. Off uses one eligible monitor. All USB schedules every kernel-enabled channel on eligible USB radios when Monitor adapter is Auto. To disable monitoring entirely, set USB monitor mode Off. |
| Monitor adapter | **Auto**, or one of your USB adapters | Auto picks a spare adapter, and never the only 6 GHz one. |
| Direct scans | **Off**, On | USB adapters scan through Quartermaster's radio helper instead of NetworkManager, for fresher results. |
| Radio tuning | **Off**, During a wardrive | Turns power saving off on eligible USB adapters and requests the kernel's permitted transmit-power limit. Shared scans restore the recorded power-save state and return transmit-power policy to automatic. The country is never changed. |

If the radio helper is not ready, the help line says "Helper:" and what to do.

Quartermaster 1.5.6 includes the clearer USB monitor mode label and **Settings > Diagnostics**. See
[Drive performance and diagnostics](performance.md) for step-by-step controls, the saved report and its limits.

## Nodes

Nodes are not in Settings. Since version 1.4.10 they have their own menu: press **N** on the menu, or open **Node**, the last tile.

| In the Node menu | What it does |
| --- | --- |
| My nodes | ESP32 boards that scan Wi-Fi beside your adapters, on USB or wireless. Add, name or update them here. See [Nodes](nodes.md). |
| Flash a node | Puts the node firmware on an ESP32-C5, C3, C6 or S3 board, or updates a node. |
| Biscuit node | Makes Quartermaster a Pager 6 GHz node for a Biscuit, Biscuit Pro or Biscuit Ultra, with a 6 GHz USB adapter. **N** on its screen sets what it reports as. See [Biscuit node](biscuit.md). |
| JCMK node | Makes Quartermaster an external 6 GHz node for an ESP32 Dual Band Wardriver in Core mode, with a 6 GHz USB adapter. See [JCMK node](jcmk.md). |

## Logging

| Setting | Choices | What it does |
| --- | --- | --- |
| Rows per device | **Closest + furthest**, Full track | Closest + furthest keeps two rows per device: its strongest and its weakest sighting. Full track adds rows as you move. |
| Record without GPS | **Off**, Summary only, Summary + local rows | Optional local observations before or between usable GPS fixes. They never enter upload files. See [Local recordings](local-recordings.md). |
| Log when signal changes | 2 dB, **4 dB**, 6 dB, 10 dB | Full track only. A sighting this much stronger or weaker adds a row. |
| Log again after moving | 10 m, **25 m**, 50 m, 100 m | Full track only. Extra rows as you move help WiGLE place the device. |
| Shortest time between rows | 5 s, 10 s, **30 s**, 60 s | Full track only. Per device. Lower means bigger logs. |
| Hidden networks | **Log**, Skip | Networks that do not send a name. |
| Ignored networks | A list (empty) | Names or addresses that are never written to a log, such as your home network. Up to 64. **A** adds, **D** removes. They still show on screen. You can also paste a long list on the [phone setup page](uploads.md). |

## GPS

| Setting | Choices | What it does |
| --- | --- | --- |
| GPS source | **Auto**, gpsd, USB (ttyUSB0), USB (ttyACM0), Cap / Grove, Off | Auto finds a USB, Cap LoRa or Grove GPS by itself. Off prevents positioned WiGLE rows. Optional local recording still works. |
| Top board | **Standard**, BabelFin, CardConverter V2, PALPack | Experimental board support from 1.5.4. Applies next launch. Flipper adapters reserve the UART for the chosen module. PALPack uses a USB scanner and GPIO GPS, with manual power. Top USB and LoRa-cap probes pause in these profiles. Shut down before changing hardware. See [BabelFin](babelfin.md#settings-in-154) and [PALPack](palpack.md). |
| Top board status | Status and power controls | Draft build only. Active and pending board, GPIO/USB route and manual top-port power. Power starts off each launch; verify module wiring before enabling it. |
| Adapter module | **None**, C5 Node | Experimental board support from 1.5.4. Applies next launch. C5 Node uses the hardware UART at 921600 baud with Quartermaster Node firmware, after deliberate power-on. Marauder is not supported. The separate Stamp C5 setting keeps its 115200 baud behavior in Standard mode. |
| GPS accuracy needed | **Any fix**, Fair, Good, Best | Rows wait until the fix is at least this good. Fair, Good and Best mean an HDOP of 10, 5 and 2 or lower. (HDOP is a number for how precise the fix is. Lower is better.) |
| Cap and Grove power | **When needed**, Leave off | Switches on 5 V power for a GPS on the cap or the Grove port. |
| Top port TX/RX | **GPS**, Stamp C5 node | Stamp C5 node: a Stamp-C5 wired to 5V, GND, TX and RX of the top port joins **My nodes**, and can be the hub of wireless nodes. A Cap or Grove GPS is then not used. See [Nodes](nodes.md#a-stamp-c5-on-the-top-port). |
| Top port USB | **Off**, On | On: the D+ and D- pins of the top port become a USB port, with 5 V on the port, for a board that gives the top port a USB socket. What you plug into it shows up like any USB device. A Cap LoRa-1262 uses the same pins and comes first: with a cap fitted the pins stay as they are, so the setting can stay On. See [A USB port on the top port](power.md#a-usb-port-on-the-top-port). |

## Uploads

| Setting | Choices | What it does |
| --- | --- | --- |
| Home Wi-Fi | A list of networks | Joins a network with the built-in Wi-Fi, such as your home network, so logs can upload. **OK** on a network asks for its password and joins it. Saved networks join by themselves later. **D** forgets one that Quartermaster saved. Joining never runs during a wardrive, and a USB adapter is never used for it. See [Uploads](uploads.md#joining-your-home-wi-fi). |
| System clock | Open | Compares the device clock with fresh GPS time and shows network time and synchronization. Press **R** to recheck. When network time is off, stop recording and press **OK** to review the request to enable it. See [Clock recovery](uploads.md#wigle-clock-error). |
| Send logs | **Automatic**, Only when asked | Automatic sends finished logs whenever the Cardputer is online. See [Uploads](uploads.md). |

## Drive Alerts

See [Drive Alerts and Recon](alerts.md).

| Setting | Choices | What it does |
| --- | --- | --- |
| Alerts while wardriving | **On**, Off | Warns you about the devices you pick while you wardrive, from what the scan already hears. |
| Alert me about | A list | Which kinds of device alert, and the tone of each. By default: **Flock cameras, Axon body cams, Meta glasses, My alerts and KARR car alarms** (5 of 22). There are 22 tones and Silent. See [Choosing kinds and tones](alerts.md#choosing-kinds-and-tones). |
| My alert sounds | A list | Your own MP3 or WAV sounds, to pick as tones in **Alert me about**. **OK** plays one, **D** deletes it. See [Your own sounds](alerts.md#your-own-sounds). |
| Alert tones | **On**, Off | Off shows alerts on screen without a sound. |
| Tone volume | Loud, Kinda loud, **Medium**, Quiet, Silent | Sets the level for previews, wardrive alerts and Recon. The system volume can limit loudness. Silent keeps the on-screen alerts. |
| Alert position | **Bottom**, Top | Where alert banners show, in wardrive alerts and in Recon. |
| Alert from | **Medium evidence**, Strong only, Weak hints | How sure Quartermaster must be before a wardrive alert. Weaker finds are still saved. |
| Alert again (moving devices) | **After 15 min**, After 1 h, Once per drive | When a body camera or other moving device may alert again after it has gone. Fixed cameras alert once per drive. |
| Only when signal is above | **Any**, -85 dBm, -75 dBm | Weaker finds are saved but do not alert. |
| My alerts | A list (empty) | Up to 8 Wi-Fi or Bluetooth names, patterns or MAC addresses that always alert, each up to 32 characters. A plain name matches every name that starts with it, `*` and `?` match any text, and capitals do not matter. **A** adds, **D** removes. See [My alerts](alerts.md#my-alerts). |
| No alerts for | A list (empty) | Up to 32 devices you silenced from an alert with **N**, such as your own glasses. They are still logged. **D** removes one. |

## System alerts

| Setting | Choices | What it does |
| --- | --- | --- |
| Storage sounds | **On**, Off | Sounds a warning for low free space, read-only storage or a log write failure. The on-screen warning appears with either choice. |
| GPS fix sounds | On, **Off** | Sounds when an established GPS fix has been lost for 15 seconds, and when a usable fix has returned for 3 seconds. Initial GPS acquisition does not trigger a loss warning. |

These choices are separate from Drive Alerts and can be changed during a wardrive. Quiet leaves system warnings available.
On CardputerZero, the 5% battery alarm and save-and-stop protection remain active regardless of these choices.

## Recon

| Setting | Choices | What it does |
| --- | --- | --- |
| Show devices from | **Weak hints**, Medium evidence, Strong only | The weakest evidence listed in Recon. |
| Alert from | **Medium evidence**, Strong only, Weak hints | Evidence needed before Recon alerts you. |
| Alert sound | **On**, Off | Enable Recon sounds. Each kind uses its tone and mute from **Alert me about**. A kind with no tone there uses the Recon beep. |
| Watch list | A list | Kinds of device Recon looks for. By default 15 of 18: all but Proximity beacons, Smart speakers and Adult devices. |
| Fox hunt sound | **Medium**, Loud, Quiet, Off | How loud a [fox hunt](alerts.md#fox-hunt) beeps. **V** changes it during a hunt. |

## Screen

| Setting | Choices | What it does |
| --- | --- | --- |
| Theme | **Dark**, Light, BWM, WDGWars | The colors of every screen. Dark is the classic black and gold. See [Themes](#themes). |
| Language | **English** and separate translation preview packs | Changes interface text. Recordings, radio choices, GPS and upload data keep their original values. Press **L** anywhere in Settings to open the language list. See [Languages](languages.md). |
| Live list shows | **Wi-Fi + BLE**, Wi-Fi, Bluetooth | What scrolls on the wardrive screen. |
| Start wardrive on launch | **No**, Yes | Skip the menu and start scanning. |
| Boot animation | **On**, Off | Show the ship at launch. |

## Keys and About

| Setting | What it does |
| --- | --- |
| Diagnostics | Drive measurements and a support export. No keys, network names or locations. See [Drive performance and diagnostics](performance.md). |
| Check for updates | Asks the AppStore and GitHub for a newer version. Nothing is downloaded. See [Install and update](install.md). |
| Keys | Your WiGLE, WDGWars and Wardrift keys, and the setup page for a phone or PC. The line shows how many of the 3 sites have a key. The keys send your logs. The WiGLE and WDGWars keys also read your [stats](stats.md); for Wardrift stats you sign in on the Stats page. See [Uploads](uploads.md). Before 1.4.17, Keys was a tile on the menu. |
| About | The last line of Settings. It shows the version, who made Quartermaster, its license and the thanks. **T** on that screen opens the tips. Before 1.4.0, About was a tile on the menu. |

## Themes

**Settings > Theme** changes the colors of every screen. The change shows at once and is kept for the next start.

| Theme | What it looks like |
| --- | --- |
| Dark | Black and brass gold. This is the look Quartermaster has always had, and the one a new install starts with. |
| Light | A light ground with dark text, for bright daylight. |
| BWM | Black and red. |
| WDGWars | Black with the cyan, purple and pink of the WDGWars site. |

<table>
  <tr>
    <td><img src="../screens/theme-dark.png" width="320" alt="A wardrive in the Dark theme: black with brass gold"></td>
    <td><img src="../screens/theme-light.png" width="320" alt="The same wardrive in the Light theme: a light ground with dark text"></td>
  </tr>
  <tr>
    <td align="center">Dark</td>
    <td align="center">Light</td>
  </tr>
  <tr>
    <td><img src="../screens/theme-bwm.png" width="320" alt="The same wardrive in the BWM theme: black and red"></td>
    <td><img src="../screens/theme-wdgwars.png" width="320" alt="The same wardrive in the WDGWars theme: black with cyan, purple and pink"></td>
  </tr>
  <tr>
    <td align="center">BWM</td>
    <td align="center">WDGWars</td>
  </tr>
</table>

- A theme changes colors only. Every screen keeps its layout, and a screen takes the same time to draw in every theme.
- Each theme has its own color for good news, for a warning and for each Wi-Fi band, so the marks keep their meaning. In BWM a GPS fix is white, because red is the color of the theme.
- The boot animation is the same black and gold ship in every theme.

## Where settings are kept

Settings are in `~/.config/quartermaster/config.json`, your upload keys in `~/.config/quartermaster/accounts.json`. Only your user can read them. What [Stats](stats.md) read last is in `stats.json` in the same folder. See [Files and logs](files.md).

## On a DIY Raspberry Pi

The Settings screen is a list. Each row shows a setting and its value, under small gold section names such as **SCANNING**. The band at the bottom says what the chosen setting does. Move the joystick up and down to go from setting to setting, and left or right to step through the choices. **OK** works as on the CardputerZero. During a wardrive, a setting that cannot be changed says "Stop the wardrive to change this." During Recon, the Deep scan settings say "Stop Recon to change this."

| Waveshare 1.44inch LCD HAT | Waveshare 1.3inch LCD HAT |
| --- | --- |
| <img src="../screens/diy/128/settings.png" width="256" alt="Settings on the 1.44inch HAT: the Wi-Fi adapters setting on All, in the Scanning section"> | <img src="../screens/diy/240/settings.png" width="240" alt="Settings on the 1.3inch HAT: the Wi-Fi adapters setting on All, in the Scanning section"> |

What is different on a Pi:

- **USB load warning** and **System clock** are available only on CardputerZero.
- Version 1.5.4 adds a **WAVESHARE DIY** section: **Display rotation** (0, 90, 180 or 270 degrees),
  **Expansion board** (None or HG HAT for Zero 2 W) and **HG board status**. Rotation applies immediately;
  expansion selection applies next launch. HG support is experimental. See the
  [HG and rotation guide](../hg-hat.md). Neither CardputerZero nor R36MAX offers these controls.
- **LoRa mesh**, **Cap and Grove power**, **Top port TX/RX**, **Top port USB**, **Top board**, **Top board status** and **Adapter module** are not there, and **GPS source** has no **Cap / Grove** choice. They are for CardputerZero connector hardware.
- **Alert me about** has no **LoRaWAN networks**, because LoRaWAN needs the cap. It lists 20 kinds, and 4 of them are on by default.
- **Country** sets the Wi-Fi channels that nodes use and that [Deep scan](deep-scan.md) listens on. There is no LoRa band to set. It does not change the Pi's own Wi-Fi country. See [First start](first-start.md#on-a-diy-raspberry-pi).
- **Home Wi-Fi** joins a network with the Pi's own Wi-Fi. A ready SD card image allows it. On a Pi set up by hand, Quartermaster may not be allowed to change Wi-Fi; the screen then says to run `sudo nmtui`.
- **Send logs** on **Automatic** sends finished logs whenever the Pi is online.
- **Check for updates** asks GitHub for a newer Pi release. It does not ask the AppStore. See [Install and update](install.md#checking-for-updates-on-a-pi).
- **Keys** is the setting before **About**. **OK** opens the Keys screen. See [Uploads](uploads.md#on-a-diy-raspberry-pi).
- **About** is the last setting. **OK** opens it. On that screen, **K3** offers **Tips**.
- **Theme** changes the colors of the square screens too.
- The lists, such as **Ignored networks**, **My alerts**, **No alerts for** and **Alert me about**, are lists made for the HAT, like Settings itself. Their letter keys are in the **K3** list, such as **Add** and **Remove**. See [Drive Alerts](alerts.md#on-a-diy-raspberry-pi) for **Alert me about**.
- A ready SD card image keeps the settings in another folder. See [Files and logs](files.md#on-a-diy-raspberry-pi).
