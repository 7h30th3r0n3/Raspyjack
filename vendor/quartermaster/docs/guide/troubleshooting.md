# Troubleshooting

[Back to the guide](README.md)

Start with the **Hardware** screen (**H** on the menu). It lists everything that is plugged in, and says in plain words when something is wrong. Lines in amber need your attention. Scroll with **F** and **X**.

When something goes wrong inside the app, the reason is written to `~/quartermaster/errors.log`. Attach that file when you report a problem.

In a terminal on the Cardputer, or over SSH, this command lists the adapters and GPS ports Quartermaster can see, and whether the Cap LoRa-1262 answers:

```sh
/usr/share/APPLaunch/bin/quartermaster --probe
```

## Hardware screen messages

For a Kali CardputerZero launch that stays at the launcher spinner, see [framebuffer startup diagnostics](framebuffer-startup.md). The reported `FBIOGET_FSCREENINFO` buffer error is a display initialization issue; changing GPS or scan settings does not repair it.

For a listed Wi-Fi adapter that never receives networks, check for a hardware or software radio block in the [Wi-Fi adapter guide](wifi-adapters.md#an-adapter-is-present-but-never-finds-networks). A disconnected radio is not necessarily disabled, and an empty successful scan alone does not prove a fault.

### Wi-Fi adapters that do not start

An adapter that is plugged in but has not started after 10 seconds gets a line with its name and one of these:

| Message | What to do |
| --- | --- |
| Wi-Fi adapter in setup mode. It shows as a driver disc. Replug it. | Unplug it and plug it in again. See ["Driver CD" adapters](wifi-adapters.md#driver-cd-adapters). |
| No USB driver listed. | The running kernel's module list has no driver for this Realtek USB family. Check the OS image and running kernel in the [adapter guide](wifi-adapters.md#checking-a-realtek-usb-adapter). |
| Driver lacks this USB ID. | This Realtek family has a driver, but the installed driver does not list this product ID. Compare the ID from `lsusb` with the guide. |
| Driver index unavailable. | Quartermaster could not read the installed module list for the running kernel. Check `uname -r` and `/lib/modules/<that release>/modules.alias`. |
| No driver for it here. It needs Linux X. | This chip needs a newer Linux than the Cardputer has. Use another adapter for now. |
| This system has no driver for it. | This chip has no driver in this Linux. See [Wi-Fi adapters](wifi-adapters.md). |
| This model is too new for the driver here. | The chip is supported, but this model came out later than Linux 6.18. |
| Firmware missing. Install X. | Run `sudo apt install X` while online, then replug the adapter. |
| Firmware missing. This system needs newer firmware. | The firmware package is there but too old for this adapter. |
| Needs more power. Use a powered hub. | See [Power and USB hubs](power.md). |
| On USB but not starting. Replug it or use a powered hub. | Replug it. If it happens again, use a powered hub. |

The wardrive screen also says "X is not starting. See Hardware."

### Wi-Fi adapters that work

For a tri-band adapter missing 6 GHz, check **Settings > Diagnostics > Wi-Fi availability** and follow the [6 GHz diagnostic guide](six-ghz.md). An OS-disabled channel, an unreported capability and an empty successful scan are different conditions. Quartermaster's Country setting does not change the Pi's own Wi-Fi country.

| Message | Meaning |
| --- | --- |
| Bands (2.4, 5, 6 GHz) and a number of sweeps | It scans. |
| No usable bands reported | The adapter reports no band it can use. Replug it. |
| Check OS Wi-Fi country for 6 GHz | Linux reports disabled 6 GHz channels and a world regulatory domain. Check the operating system's actual country; see the [6 GHz guide](six-ghz.md). |
| 6 GHz disabled by Linux | The current driver report disables every reported 6 GHz frequency. Inspect the OS country, driver and firmware. Other enabled bands can continue scanning. |
| Paused to save USB power | Power guard paused it. See [Power](power.md). |
| Tuning undone to save USB power | Power guard turned Radio tuning off on it. |
| Power save off · tx N dBm (limit N) | Radio tuning is on for it. |
| An error after the adapter name | The last scan failed. It tries again by itself. |
| No Wi-Fi adapter found. Bluetooth still scans. Plug in a USB adapter any time. | No Wi-Fi at all. |

Deep scan lines (**MON** and **DEEP**) are explained in [Deep scan](deep-scan.md#on-the-hardware-screen).

### USB power

| Message | Meaning |
| --- | --- |
| USB power: about X of Y mA. Estimate. Within what the Cardputer's port gives. | All fits. |
| USB power: about X of Y mA. Estimate. Peaks to Z mA; radios start one by one. | It fits, but start-up peaks would not, so radios start one by one. |
| Too many adapters for USB power | Use a powered USB hub. |
| Unpowered hub: about X of 900 mA | That hub is overloaded. Use a powered hub. |
| Node on the crowded hub | Run the node on its own battery, as a [wireless node](nodes.md#wireless-nodes). |
| Adapters: N active, est. X A, hub: powered / unpowered / none | The summary line during a wardrive. "none" means no hub is plugged in. Its detail line says "Estimate. Listening adapters draw less." |
| USB power ran short (adapters eased, or N adapters paused) | Power guard saw trouble. The reason follows, for example "The Pi reports under-voltage", "USB over-current", "The USB hub dropped off with its devices", "The USB hub lost a device" or "Battery voltage dipped under load". |
| USB port at its limit | The USB port ran out of channels, or adapters show USB errors (-71). Extra adapters are eased. |
| X. Dropped out. USB reset N of 3. | An adapter stopped working and is being reset. |
| X needs power. Reset 3 times, still off. Use a powered USB hub. | Move it to a powered hub. |

### Nodes

| Message | Meaning |
| --- | --- |
| New node found. Node > My nodes to add it. (On the Hardware screen: New node found, then Add it under Node > My nodes.) | Press **OK** on it in Node > My nodes. Right after flashing, **OK** on the flashing screen adds it. |
| Ready. It scans in the next wardrive or Recon. | All is fine. |
| Channels (ch 1 6 11 ...) and sweeps | It scans. |
| Hub for N wireless nodes. It does not scan. | This node is the hub. |
| Old firmware. Update it under Node > My nodes. | Update it. |
| Being updated | Wait. |
| Not plugged in | Plug it in, or remove it from the list. |
| Other node messages | See [Node messages](nodes.md#node-messages). |

### GPS

| Message | Meaning |
| --- | --- |
| The GPS name and your position, with HDOP | It has a fix. |
| No fix yet. It needs a view of the sky. | Move it near a window, or outside. |
| X found. Waiting for it to send a position. | A USB GPS is plugged in but sends nothing yet. Wait, or replug it. |
| No GPS found. Plug in a USB GPS, the LoRa cap or a Grove GPS. | Plug one in. Check **Settings > GPS source**. |
| GPS is off in Settings. Rows cannot be logged without a position. | Set **Settings > GPS source** to **Auto**. |

### Bluetooth

| Message | Meaning |
| --- | --- |
| Bluetooth scanning is enabled | Linux sees the controller and the wardrive Bluetooth setting is on. |
| Bluetooth scan is off in Settings | Turn **Settings > Bluetooth scan** on. |
| No Bluetooth adapter found. Bluetooth devices cannot be logged. | Check whether Linux lists a controller under `/sys/class/bluetooth/`. A USB Wi-Fi adapter adds Bluetooth only if it also exposes a Bluetooth controller. |

While a wardrive or Recon is running, use the controller name from Hardware in place of `hci0` below. BlueZ reports `b true` for both properties when that controller is powered and discovery is active. Repeat for each controller.

```sh
busctl --system get-property org.bluez /org/bluez/hci0 org.bluez.Adapter1 Powered
busctl --system get-property org.bluez /org/bluez/hci0 org.bluez.Adapter1 Discovering
```

#### Built-in Bluetooth on Gh0st OS

Gh0st OS ships with Bluetooth off and remembers the radio setting across restarts. If the built-in radio appears disabled, check both the OS and the app.

1. In **Gh0st OS > Settings > Bluetooth**, check the first switch. Turn it on if you want Bluetooth enabled.
2. In **Quartermaster > Settings**, check **Bluetooth scan** and **Bluetooth radio**. **USB only** excludes the built-in controller. **Auto** allows either type. **Built-in only** selects the internal one.
3. If Bluetooth works in the OS but Quartermaster cannot access it, check **Gh0st OS > Settings > Apps > Quartermaster > Network**. For isolated apps, turning Network off also removes access to BlueZ, the Linux Bluetooth service. This permission also grants network access. After changing it, fully close and reopen Quartermaster.

In 1.5.3 and 1.5.4, **Bluetooth scanning is enabled** on the Hardware screen reflects the app setting. It does not confirm that the OS has powered the radio. If the problem persists, report the exact Hardware message, the Gh0st OS and Quartermaster versions, and whether the controller appears in Gh0st OS.

On Gh0st OS, the Hardware screen now distinguishes an app setting, a controller excluded by the radio choice, and a block reported by Linux. **Enabled in Quartermaster settings** describes the app preference only. A hardware block and an OS setting require different checks. The screen only reads the status.

[Gh0st OS radio defaults](https://github.com/therezor/CardPuterZeroOS/blob/7c848f586df5f3fee87c8674f5f3a85508b30bc0/docs/beta.md#L74-L77) · [App permissions](https://github.com/therezor/CardPuterZeroOS/blob/7c848f586df5f3fee87c8674f5f3a85508b30bc0/docs/isolation.md#L22-L30)

### Aircraft and LoRa

See the message tables in [Aircraft and LoRa mesh](aircraft-and-lora.md).

- The Hardware screen shows no **A Aircraft** key: the stick cannot listen now. Press **A** anyway and it says why.
- "This wardrive does not listen for aircraft": **Settings > Aircraft (ADS-B)** is Off, or no stick was found. Stop the wardrive to change the setting.
- The viewer shows an aircraft with dashes or "Unknown": it has not sent that field yet. Position needs two messages, so it comes a few seconds after the callsign.
- No distance in the list: there is no GPS fix, or the aircraft sent no position in the last minute.
- Heading says "Unknown" at 0 kt: an aircraft that stands still has no direction.
- "The time is not known yet. Wait for a GPS fix.": a capture needs the time. Wait until the GPS has a fix, then press **S** again.
- "Capture ended: storage is almost full" or "Capture ended: it reached 128 MB": what was captured until then is saved.

## Wardrive screen messages

| Message | What to do |
| --- | --- |
| Waiting for GPS fix | Normal at the start. See [First start](first-start.md#waiting-for-a-gps-fix). |
| No GPS found. Logging pauses until one has a fix. | Plug in a GPS. |
| GPS fix lost. Logging pauses until it is back. | Give the GPS a view of the sky. |
| GPS fix is too weak. Logging waits for a better one. | Wait, or lower **Settings > GPS accuracy needed**. |
| X is not starting. See Hardware. | See the adapter table above. |
| X paused to save USB power. Use a powered hub. | See [Power](power.md). |
| The LoRa cap stopped listening. See Hardware. | It restarts by itself. |
| LoRa uses the X band. Set your country in Settings. | Choose your country. |
| No speaker found: alerts show on screen only | Alerts still show. |
| Bluetooth is switched off: run sudo rfkill unblock bluetooth | Run that command in a terminal. |
| Bluetooth adapter is not ready: run sudo rfkill unblock bluetooth | Run that command in a terminal. If it stays, restart the Cardputer. |
| No Bluetooth permission: reboot once after installing | Restart the Cardputer once. |
| Bluetooth service (bluetoothd) is not running | Restart the Cardputer. |
| Cannot write the log: ... | Storage is full or broken. Free some space. |
| LOW STORAGE | Stop and save before the log volume fills. Back up older logs before freeing space. |
| READ-ONLY STORAGE, STORAGE FULL or LOG WRITE FAILED | Stop and check the summary. Copy readable files to another device before troubleshooting the storage. Some rows may be missing. See [Recording warnings](wardrive.md#recording-warnings). |
| Some files of this wardrive could not be removed | A wardrive was thrown away, but storage kept some of its files. They can come back as a log at the next start. Delete it on the Logs screen. |

## Stats messages

| Message | What it means |
| --- | --- |
| No internet connection | The Cardputer is offline. Join Wi-Fi in the CardputerZero settings, then press **R**. The page keeps the numbers it read last. |
| No answer in time | The site was too slow. Quartermaster asks again after a minute. |
| The clock is not set yet | [Check the system clock and network time](uploads.md#wigle-clock-error). A certificate date error can also cause this message. |
| TIME! or Check date/time for secure uploads | On CardputerZero, press **I** in Logs or go to **Settings > System clock**. [Compare the dates and check network time](uploads.md#wigle-clock-error). A site can also have an expired certificate. |
| WiGLE did not accept the name and token | Check your WiGLE API name and token under **Settings > Keys**. |
| WDGWars did not accept the key | Check your WDGWars API key under **Settings > Keys**. WiGLE can say the same: check its API name and token. |
| WiGLE asks to wait a while | WiGLE allows each account only a few questions a day. Quartermaster asks again in 15 minutes. WDGWars and Wardrift can say the same. |
| WiGLE is busy (503) | The site has a problem of its own. Quartermaster asks again in 5 minutes. WDGWars and Wardrift can say the same. |
| Wardrift did not accept that username and password | Check both, then press **OK** on the Wardrift page and sign in again. |
| Wardrift ended the sign-in. Sign in again | Press **OK** on the Wardrift page and sign in again. |
| Wardrift turned the question away | Wardrift did not answer the question this time. Quartermaster asks again in 5 minutes. |
| Wardrift turned the sign-in away. Try again later | Wardrift did not take the sign-in this time. It is not about your name or password. Wait a few minutes, then press **OK** on the Wardrift page again. |
| WiGLE answered 404 | The site answered with an error of its own, here number 404. Quartermaster asks again later. WDGWars and Wardrift can say the same. |
| WiGLE sent an answer this version cannot read | The site changed what it sends. Look for a newer version with **Settings > Check for updates**. WDGWars and Wardrift can say the same. |
| Just asked. Try again in a minute | **R** asks each site at most once a minute. After a site asked to wait, it says how long is left, such as "Try again in 14 min" or, at the end, "Try again in a minute". After a try without internet, **R** asks again after 5 seconds, and until then it says "Just asked. Try again in a moment". |
| It is asked again in 15 min. | The site asked to be left alone for a while and nothing is saved from it yet. Leave Stats open, or come back later. |
| Waiting to ask | You changed a key less than a minute after the site was last asked. Leave Stats open: the site is asked with the new key by itself within a minute. |
| Already signing in | A sign-in to Wardrift is on its way. Wait a few seconds. |
| Secure connection failed | The secure connection to the site could not be made. Check the date and time of the Cardputer, and the Wi-Fi you are on. An upload says "Secure connection failed. Will try again" for the same reason. |
| Connection problem: the site closed the connection | The site, or the network on the way, ended the connection. Quartermaster asks again after a minute. "The answer could not be read" means the same for an answer that came only in part or made no sense. |
| Storage problem. Wardrift is back after a restart | A sign-out or an erase could not be written to storage, which is full or broken. Free some space, then press **D** on the Wardrift page again. |
| Add a key under Settings > Keys first | No site is linked yet. See [Stats](stats.md#link-your-sites). |

A site's logo that stays a lettered badge is not a fault. The WiGLE and WDGWars logos are read the first time that site sends your stats, and tried again after an hour when that did not work. A site you have no key for keeps its badge, and so does a site that is busy or does not accept your key. See [Stats](stats.md#the-logos).

## Common problems

**The wardrive will not start.**

- "Storage is almost full (under 32 MB free)": delete old logs (Logs, open one, **D**), or copy them off and delete them.
- "No Wi-Fi adapter found and Bluetooth is off": plug in an adapter, or turn **Settings > Bluetooth scan** on.
- "Stop Recon first?": Recon and a wardrive never run together. Confirm to switch.

**Nothing is logged.** With **Record without GPS** set to **Off**, nothing is counted or logged before the first usable GPS fix. See [First start and the GPS](first-start.md). To retain local Wi-Fi and Bluetooth observations without coordinates, see [Record without a GPS fix](local-recordings.md).

**The summary says "Nothing: GPS never had a fix".** With **Record without GPS** set to **Off**, the wardrive was stopped before the first fix. Start again once the GPS has one, or enable an optional [local recording](local-recordings.md) mode for observations without coordinates.

**Adapters keep dropping off, or the hub disconnects.** Power, cables, hubs, adapter firmware and drivers can all cause disconnects. Check the current boot's kernel messages and the Hardware screen before choosing a remedy; a disconnect alone does not identify the cause. Explicit under-voltage or over-current alarms support checking the power supply and using a suitable powered hub or fewer adapters. See [Wi-Fi availability](wifi-adapters.md#wi-fi-availability) and [Power and USB hubs](power.md).

**Messages ask you to restart once.** The install added permissions that only apply after a restart. Restart the Cardputer once.

**The phone setup page says "Not on a network".** Join Wi-Fi in the CardputerZero settings first. The screen updates by itself.

**Uploads do not go out.** Check the line over the Logs screen (**L**), then its upload sites (**S**). See [Uploads](uploads.md#common-upload-messages).

**WiGLE stays orange and the key test reports a clock error.** [Check network time and retry the saved log](uploads.md#wigle-clock-error). Keep your existing key and log.

**Alerts break up during a wardrive but previews sound clean.** Note the tone, volume, connected adapters and
whether external power changes it. A test must include an active wardrive: an idle preview cannot check playback
under scanning load. Playback now starts before the detector lowers its CPU priority, while detection itself
continues to run in the background. The volume settings and emergency warning priorities are unchanged.

**The AppStore shows "not found" right after a release.** This has been seen when a new version had just come out. Wait a few minutes and try again.

**Some features do not work after installing with dpkg.** Install with `sudo apt install -y /tmp/quartermaster.deb`, or run `sudo apt install -f`. See [Install](install.md#use-apt-not-dpkg).

**"That screen hit a problem. Back at the menu."** A screen failed. Scanning goes on. If it happens again, send `~/quartermaster/errors.log`.

**"The settings could not be saved."** The home folder may be full or read-only. Free some space.

**Deep scan does not listen.** Check the **DEEP** line on the Hardware screen. Most often you need a second USB adapter that can listen, or a restart after the first install. See [Deep scan](deep-scan.md).

## On a DIY Raspberry Pi

See also [Troubleshooting](../diy.md#troubleshooting) in the DIY guide.

**The Hardware screen** shows one device at a time. Move the joystick up and down to go through them.

**Commands.** [Log in to the Pi](../diy.md#log-in), then use these:

| What | On a ready SD card image | After a manual install |
| --- | --- | --- |
| What Quartermaster can see | `quartermaster --probe` | `quartermaster --probe` |
| The reason, when something goes wrong | `sudo cat ~/quartermaster/errors.log` | `cat ~/quartermaster/errors.log` |
| The app's own log | `sudo journalctl -b -u quartermaster@_quartermaster.service` | `journalctl -b -u "quartermaster@$USER.service"` |

`quartermaster --probe` lists the adapters and GPS ports. On a Pi it has no line for the Cap LoRa-1262.

**Messages that are different on a Pi:**

| Message | What to do |
| --- | --- |
| No GPS found. Plug in a USB GPS or connect a receiver through gpsd. | Plug in a USB GPS. On a Zero, use the port marked **USB**. Check **Settings > GPS source**. |
| USB power: about X of Y mA. Estimate. Within what the Pi's USB ports give. | All fits. |
| Connect the Pi and phone to the same network. | The phone setup screen says this while the Pi is not on a network. See [Uploads](uploads.md#on-a-diy-raspberry-pi). |

**Stats messages** are the same on a Pi. To join a network, [log in to the Pi](../diy.md#log-in) and run `sudo nmtui`. To ask a site again, hold **K3** and choose **Refresh**.

**Messages that ask you to restart, update or reinstall.** On a Pi, do this:

| Where a message says | What to do on a Pi |
| --- | --- |
| Restart the Pi once | Restart the Pi with `sudo reboot`. |
| Update Quartermaster | Install the newest Pi package, as **Updating** under [Good to know](../diy.md#good-to-know) in the DIY guide shows. Run only step 3 of the manual install, then restart the Pi. |
| Reinstall Quartermaster | Run the commands of step 3 of the [manual install](../diy.md#assemble-and-install-manually), but type the last one with `--reinstall`: `sha256sum --check SHA256SUMS && sudo apt install --reinstall ./quartermaster-pi_1.5.13_all.deb`. Without it, apt does nothing when this version is already installed. Then restart the Pi. |
| Radio helper not found. Reinstall the Pi package from GitHub. | Switch the radio helper on with `sudo systemctl enable --now quartermaster-radio.socket`. If the message stays, reinstall the Pi package as the line above shows. |

**Quartermaster closed.** After **Quit** on the menu, Quartermaster stays closed until the Pi starts again. Restart the Pi to open it. If Quartermaster stops because of an error, it opens again by itself after a few seconds.
