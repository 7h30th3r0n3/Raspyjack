# First start and the GPS

[Back to the guide](README.md)

## Opening Quartermaster

Open **Quartermaster** from the launcher. A short animation of a ship plays first, while Quartermaster loads. Press any key while the ship sails to skip it. You can turn it off in **Settings > Boot animation**.

Then the menu shows eight tiles. Press the letter to jump straight to one:

| Key | Tile | What it is for |
| --- | --- | --- |
| **W** | Wardrive | Start a wardrive, or go back to the one running. |
| **R** | Recon | Look for cameras, trackers and other surveillance gear. See [Drive Alerts and Recon](alerts.md). |
| **L** | Logs | Your saved wardrives, a report on each one, and what has been sent to WiGLE, WDGWars and Wardrift. See [Logs screen](wardrive.md#logs-screen). |
| **A** | Radio | What the radios beside Wi-Fi and Bluetooth hear. With an RTL-SDR stick, the aircraft around you. With the LoRa cap, the mesh nodes around you. See [Aircraft and LoRa](aircraft-and-lora.md#aircraft-viewer). |
| **H** | Hardware | Everything that is plugged in, and any problem with it. |
| **S** | Settings | See [Settings](settings.md). |
| **T** | Stats | Your own numbers and ranks on WiGLE, WDGWars and Wardrift. See [Stats](stats.md). |
| **N** | Node | Your own ESP32 nodes and the node flasher, and the modes in which Quartermaster is the 6 GHz node of a Biscuit or a Dual Band Wardriver. See [Nodes](nodes.md), [Biscuit node](biscuit.md) and [JCMK node](jcmk.md). |

**About** is the last line of **Settings**, with the version, the credits and **T** for tips. To get there fast, press **S** and move up once: the list goes round to its last line. Before 1.4.0, About was a tile on the menu.

**Keys**, with your upload keys, is the line above About. Press **S** and move up twice. Before 1.4.17, Keys was a tile on the menu, with the key **K**. See [Uploads](uploads.md#where-keys-is).

**Uploads** was a tile of its own, with the key **U**, up to 1.4.23. It is now part of **Logs**, and **Radio** has its place on the menu. See [Uploads](uploads.md#uploads-on-the-logs-screen).

**Settings > Theme** changes the colors of every screen. See [Themes](settings.md#themes).

If you have not added any upload keys yet, a note says "Add your upload keys under Settings > Keys".

## Check your hardware first

Plug in your GPS, and any Wi-Fi adapters you have. Then press **H** for the Hardware screen. It lists:

- each Wi-Fi adapter, with the bands it covers (2.4, 5 or 6 GHz),
- your GPS, which turns green once it has a fix,
- Bluetooth,
- nodes, the RTL-SDR stick and the Cap LoRa-1262 when you have them.

Scroll with **F** and **X**. If something shows in amber, see [Troubleshooting](troubleshooting.md).

You need no Wi-Fi adapter at all to start. The built-in Wi-Fi, Bluetooth and a GPS are a full wardriver.

## The GPS

Quartermaster works with:

- any USB GPS that sends standard NMEA data (for example u-blox or Quectel LC29H),
- the GPS on the Cap LoRa-1262,
- a Grove GPS unit,
- gpsd (a Linux program that shares a GPS between apps).

With **Settings > GPS source** on **Auto** (the default), Quartermaster finds the GPS by itself. It only switches on power for the cap and the Grove port when it needs them. You can plug a GPS in at any time, also during a wardrive.

The top right of every screen shows the GPS:

- **GPS** and a number (green): it has a fix, with that many satellites.
- **GPS --** (amber): a GPS is there but has no fix yet.
- **NO GPS** (amber): no GPS found.

A first fix can take a few minutes. Give the GPS a clear view of the sky, for example on the dashboard.

## Waiting for a GPS fix

You can start a wardrive before the GPS has a fix. With **Settings > Logging > Record without GPS**
set to **Off**, its default, the wardrive waits until the first good fix:

- The radios start so that they are ready, but nothing is counted or logged, and no log file is made. Aircraft and mesh logs wait too.
- The screen says **Waiting for GPS fix**, with the GPS it is using and how many satellites it sees. With no GPS found, it tells you what to plug in.
- The top bar shows **GPS WAIT** instead of the timer.
- [Drive Alerts](alerts.md) already work, because they are there to warn you.

At the first fix, the timer starts at 00:00:00, the counters start from zero and the log opens.

"Good fix" means as good as **Settings > GPS accuracy needed** asks. The default is **Any fix**. A position also has to be fresh (under 5 seconds old) and the clock has to be set, so that WiGLE accepts every row.

If the fix is lost later in the drive, logging pauses and the screen says "GPS fix lost. Logging pauses until it is back." The timer keeps running.

If you stop a wardrive before there was ever a fix, nothing is saved. The summary says **Nothing: GPS never had a fix**.

To keep local Wi-Fi and Bluetooth observations before or between usable fixes, choose **Summary only**
or **Summary + local rows** instead. The timer and counts then start immediately, and the screen says
**No usable GPS fix. Keeping local records only.** Unlocated observations stay out of WiGLE uploads.
See [Record without a GPS fix](local-recordings.md) for files, downloads and the behavior when GPS returns.

## The country

Set **Settings > Country** to where you are if you use [nodes](nodes.md) or the [Cap LoRa-1262](aircraft-and-lora.md). It decides which Wi-Fi channels nodes may use and which LoRa band the cap listens on. Until you choose, Quartermaster uses United States. It asks you the first time you open **Node > My nodes**, or start a wardrive with the cap fitted.

The country setting never changes the country (regulatory domain) of the Cardputer's own Wi-Fi adapters. See [Getting the most networks](more-networks.md).

## Your first wardrive

1. On the menu, press **W** (or **Space**).
2. Wait for the GPS fix. Then the counters show Wi-Fi networks, Bluetooth devices and rows logged.
3. Drive.
4. Press **OK**, then **OK** again to confirm. The wardrive stops and the log is saved. If you have added keys, it is uploaded once the Cardputer is online.

Next: [The wardrive screen and keys](wardrive.md).

## Battery

The battery level is at the top of every screen. You get a notice at 20 % and at 10 %.

On the **CardputerZero**, the first reading of **5 % or less** off the charger triggers a red **LOW BATTERY** warning and three loud pairs of falling notes. The alarm uses the high volume setting even when drive alerts are off. The system speaker must be unmuted.

Quartermaster saves the current wardrive immediately and stops recording. There is no need to press a key. The warning tells you whether a log was saved. Press a key or wait ten seconds to see the summary. Check the summary for details if the log was empty or the save failed.

While the battery is this low, plug in a charger or charge above 5 % before starting another wardrive. This also applies to automatic starts. Plugging in keeps an active drive going. A stopped drive stays stopped until you start a new one.

At 3 % or less for 15 seconds off the charger, Quartermaster gives a closing notice and closes ten seconds later so the Cardputer can switch off safely. Plug in during the notice to keep it open.

## On a DIY Raspberry Pi

**Opening Quartermaster.** A ready SD card image opens Quartermaster by itself each time the Pi starts. The first start of a new card takes a few minutes, and the Pi may restart once. After a manual install, the [DIY guide](../diy.md) shows how to make it start by itself. Any button skips the boot animation.

**The menu** shows the same eight items in two columns. Move through it with the joystick, and press the joystick or **K1** to open one. The line under the grid tells you about the item you are on, as the tiles do on the CardputerZero. With a USB keyboard, the letters jump straight to an item. If you have not added any upload keys yet, the same note shows as on the CardputerZero: "Add your upload keys under Settings > Keys". **Keys** is the setting before **About**: open **Settings**, move the joystick up twice and press **OK**.

**The Hardware screen** shows one device at a time. Its place in the list is in the top right corner, such as "4 / 5". Move the joystick up and down to go through the devices.

| Waveshare 1.44inch LCD HAT | Waveshare 1.3inch LCD HAT |
| --- | --- |
| <img src="../screens/diy/128/hardware.png" width="256" alt="The Hardware screen on the 1.44inch HAT, showing the USB GPS with its fix"> | <img src="../screens/diy/240/hardware.png" width="240" alt="The Hardware screen on the 1.3inch HAT, showing the USB GPS with its fix"> |

**The GPS.** A Pi works with a USB GPS that sends standard NMEA data, or with gpsd. The Cap LoRa-1262 and the Grove port are parts of the CardputerZero. So on a Pi, **Settings > GPS source** has no **Cap / Grove** choice, and there is no **Cap and Grove power** setting. When no GPS is found, the Hardware screen says "Plug in a USB GPS or connect a receiver through gpsd." On a Zero, plug the GPS into the port marked **USB**. The port marked **PWR IN** is only for power.

**Where to see the GPS.** The Pi's small screen has no GPS mark at the top. On the menu, move to **Hardware**. The line under the list then says **GPS fix**, **GPS searching** or **No GPS**. When an adapter does not start, it says **Check adapter** instead. During a wardrive, the wardrive screen shows **GPS fix** or **No fix** beside the timer. While a wardrive waits for its first fix, it says **Waiting for GPS fix**, and on the menu the line under **Wardrive** says **No fix yet**.

**The country.** On a Pi, **Settings > Country** sets the Wi-Fi channels that nodes use and that [Deep scan](deep-scan.md) listens on. There is no LoRa band to set, because there is no LoRa cap. Quartermaster asks for it the first time you open **Node > My nodes**, and never when a wardrive starts. The Pi's own Wi-Fi country is a setting of the Pi, not of Quartermaster. Set it in Raspberry Pi Imager, or as the [DIY guide](../diy.md) shows.

**Your first wardrive.** On the menu, choose **Wardrive** and press **OK**. To stop, press **OK**, then **OK** again, because **Stop + save** is picked first. See [the wardrive screen on a Pi](wardrive.md#on-a-diy-raspberry-pi).

**Battery.** A Pi has no battery of its own. Battery notices and automatic low battery saves require a power supply that reports its level to Linux. After 15 seconds at 5 % or less off the charger, the Pi saves the wardrive and keeps recording, saving again every few seconds. When Quartermaster closes at 3 %, it stays closed until the Pi starts again.
