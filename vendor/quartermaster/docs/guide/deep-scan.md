# Deep scan and the radio helper

[Back to the guide](README.md)

## What Deep scan is

Normally each Wi-Fi adapter **scans**: it asks the air, channel by channel, which networks are there. With Deep scan, an eligible USB adapter **listens** instead, in "monitor mode": it hears every Wi-Fi message on its channel, not only the answers to a scan.

Deep scan is **off** until you turn it on in **Settings > Deep scan**. It runs during a wardrive and during Recon.

In Quartermaster 1.5.6, the switch is labeled **USB monitor mode** inside this section. Select
**Off** to use ordinary scans on USB radios, or **On** to enable eligible listeners. **All adapters listen > Off**
only limits the number of listeners; it does not disable monitor mode. See [the controls and measurements](performance.md).

**It only listens. It never sends a single frame** (a frame is one Wi-Fi message).

## What it needs

- A USB Wi-Fi adapter whose driver supports monitor mode: MediaTek MT7921AU, MT7925U, MT7612U or MT7610U, Realtek RTL8812BU / 8822BU or RTL8811CU / 8821CU, or Atheros AR9271.
- The built-in Wi-Fi (a Broadcom chip) cannot listen this way. It always scans normally.
- With **All adapters listen > Auto** or **Off**, usually a second USB adapter or some nodes, so that every band stays covered by normal scans. **All USB** can use one eligible USB adapter by itself. See "Which adapter listens" below.
- The radio helper, which the install adds. Restart the Cardputer once after the first install.

## What it finds

- **Networks it hears use the same logging rules as ordinary scans**, including configured filters and a usable GPS fix. A network also found by a normal scan still counts once. Switching an adapter to listening can change which networks it hears.
- **Flock cameras from their probes.** Flock cameras send short "probe requests" as they hop between channels, even when they show no network of their own. A normal scan cannot hear these. A probe from a Flock address with the Flock fingerprint is medium evidence and alerts. Without the fingerprint it is a weak hint, unless the same sender is heard on two channels far apart (such as 1 and 6) within 3 seconds, as Flock cameras do when they hop. Then it alerts too.
- **Cameras, doorbells, body cameras and drones that are Wi-Fi clients.** Many of them never show a network of their own: they join one, so a normal scan never hears them. Deep scan looks up the sender of every probe request and both ends of every data frame in the same maker prefixes a normal scan uses, and passes a match on by its address alone, at most every 2 seconds for each device. Random and locally administered addresses are never looked up.
- **Pwnagotchis.** A Pwnagotchi's beacon carries its name and is a strong signature.
- **Disconnect floods (deauth).** Any one of these, within 3 seconds, alerts as a deauth flood: 12 disconnect messages from one sender, or 6 messages "to everyone" from one sender, or 24 messages "to everyone" from any senders together. Both kinds of disconnect message count. After an alert, the next one waits at least 15 seconds. Such floods can be an attack that knocks people off their Wi-Fi.
- **Drones over Wi-Fi.** Drones that send Remote ID in Wi-Fi beacons or Wi-Fi NAN frames are heard, with their ID and position, in Recon and Drive Alerts.
- **More evidence for evil twins.** An evil twin is one network name that is open on one access point and protected on another, which can be a fake network set up to trick people. The evil twin check runs on every normal sweep, with or without Deep scan. Deep scan adds evidence to such an alert, such as the same access point heard on two channels at once, or both open and protected. On its own, this never alerts. Two access points from the same maker are never called twins.

The wardrive screen shows **DEEP** while it listens, and **F** with a number: how many times it heard Flock frames. This is not a count of cameras. One camera can raise it several times. The Hardware screen shows the same number as "N Flock".

## Listen pattern

**Settings > Listen pattern**, when **All adapters listen** is **Auto** or **Off**:

- **Balanced** (default): channels 11, 6 and 1 for 250 ms each, then the other 2.4 GHz channels by how busy they are, then the busy 5 GHz channels.
- **Flock first**: stays on 11, 6 and 1, with a pass over the other 2.4 GHz channels every fourth round.

Under **Auto** or **Off**, a single listener does not listen on 6 GHz. Multiple listeners in **Auto** can also listen on the main 6 GHz channels while another 6 GHz adapter scans normally. **All USB** uses every enabled channel on each supported band, including 6 GHz with just one tri-band USB adapter, regardless of Listen pattern.

## Which adapter listens

These rules describe the existing **Auto** and **Off** choices under **All adapters listen**. The **All USB** test
option described below can also use the only tri-band adapter.

- Never the built-in Wi-Fi.
- Never an adapter that is connected to a network.
- Never the only adapter that can scan 6 GHz.
- Every band of the listening adapter must still be covered. 6 GHz must always be scanned normally by another adapter. For 2.4 and 5 GHz, nodes count too, so one USB adapter plus nodes can be enough.

Example with **Auto** or **Off**: with an ALFA AWUS036AXM and a second USB adapter, the second one listens and the ALFA keeps 2.4, 5 and 6 GHz. With only the ALFA, these choices keep ordinary scanning. Select **All USB** and leave **Monitor adapter** on **Auto** to use that single eligible adapter for full channel listening.

**Settings > Monitor adapter** can pick one adapter instead of **Auto**, using the spare-adapter rules above. Leave it on **Auto** for **All USB**, even when only one USB adapter is attached.

### All adapters listen

With **Settings > All adapters listen** on **Auto** (the default), **Settings > Monitor adapter** on **Auto**, and two or more USB adapters that can listen, Quartermaster keeps the fewest adapters scanning normally that still cover every band, with 6 GHz always on a 6 GHz adapter that scans normally. Every other USB adapter listens on its own share of the channels. One keeps 11, 6 and 1 for Flock cameras. The busy 5 GHz channels are spread out over the rest.

At the start of a drive, at most 3 adapters listen. Once Quartermaster has measured how much processor time reading their frames costs, the limit can rise to 6. Nodes do not count toward band coverage in this mode. The rest keep scanning normally. A listening adapter that drops out hands its channels to the others at once, and listens again 1.5 seconds after it is back.

**Off** keeps one listening adapter. If you pick one adapter in **Monitor adapter**, only that adapter listens, whatever this setting says.

### Automatic USB monitor mode

Quartermaster 1.5.5 extends **All USB** under **All adapters listen** to all enabled channels. This optional mode remains experimental pending physical field acceptance.
Stop the drive or Recon before changing these settings.

1. Set **USB monitor mode** to **On** in the Deep scan section. Version 1.5.5 packages label this switch **Deep scan**.
2. Set **All adapters listen** to **All USB**.
3. Leave **Monitor adapter** on **Auto** and **Listen pattern** on **Balanced**.
4. Start a wardrive or Recon. Check **Hardware** for **MON** on the USB radios.

Capable USB radios switch to passive monitor mode automatically when scanning starts or when plugged in during
the session, including when no USB radio was connected at startup. The internal Wi-Fi stays in its original mode
and remains available for internet access. A USB adapter connected to a network or carrying a default route is
also preserved. Other USB devices, including GPS receivers, are unaffected.

This option uses the Linux driver's reported monitor capability. Some drivers advertise the capability but
refuse to start it. Quartermaster then resumes ordinary scanning and retries later. The Hardware screen shows
the failure. Stop the drive or Recon to restore the USB radios to normal mode.

The listening channels are divided between adapters to avoid duplicate work. All USB uses every enabled
2.4, 5 and 6 GHz frequency reported by the kernel, including non-preferred 6 GHz channels. A missing channel
report returns the adapter to ordinary scans. Disabled frequencies remain excluded. The special 6 GHz channel 2
at 5935 MHz is also supported when enabled by the kernel.

One eligible USB adapter is enough. A tri-band radio covers its enabled 2.4, 5 and 6 GHz channels; a dual-band or
2.4 GHz radio covers its own supported bands. The built-in radio is optional and remains in its original mode.

Each radio receives at most 64 steps per plan. When there are more channels, subsequent plans prioritize those
not yet visited, so the end of the channel list is not permanently skipped. Two matching tri-band adapters can
share a full channel sweep and alternate their channel assignments on successive rounds. Each antenna then has
a chance to hear each channel. All USB uses full channel coverage even if **Listen pattern** was left on **Flock first**.
CPU and power limits can return adapters to normal scanning.

Full channel coverage describes the scheduled frequencies. It cannot guarantee every nearby network will be
heard. A monitor radio listens on one channel at a time, and longer channel lists take more time to revisit.
**USB monitor mode Off keeps ordinary network scanning on the selected adapters**, and may produce higher network counts.
Keep that setting for a baseline drive and compare similar routes before adopting monitor mode. **Auto** uses
the earlier combination of ordinary scanning and spare monitor adapters.

Existing saved choices remain unchanged. **Auto** retains the previous combination of ordinary scans and spare
monitor adapters. **Off** retains the previous single-monitor behavior. All USB is included in the 1.5.6
CardputerZero and DIY downloads, with the physical field-test limits described above.

### USB monitor debug

For an explicit full-band hardware check, stop Wardrive or Recon and choose
**Settings > USB monitor mode > Debug all USB**. This is a third choice on the existing monitor selector.
It uses the All USB policy and automatic monitor selection for that session without replacing the saved
**All adapters listen**, **Monitor adapter**, **Listen pattern**, or radio enable/disable preferences.

![The USB monitor selector includes an explicit Debug all USB choice](../screens/settings-monitor-debug.png)

Each eligible external USB radio independently visits all its kernel-enabled frequencies. Unlike normal
All USB, this diagnostic mode does not divide the channel list between adapters. A tri-band radio can test
2.4, 5 and 6 GHz; a dual-band radio tests only its enabled bands. Product names such as AC1200 do not determine
the capability. No country, regulatory setting, or disabled channel is changed.

- Keep **Wi-Fi adapters** on **All** or **USB only** so the radios are included. A radio set to **Disabled** in
  Radio assignments remains disabled. **Wi-Fi bands kept** still controls which received networks are recorded.
- Keep each adapter's Radio assignment on **Auto** to include it in monitor planning. An explicit band choice,
  including All supported bands, keeps that adapter on normal managed scans and leaves other Auto radios eligible.
- A connected USB radio or one carrying the default route keeps its ordinary scanning and connection. Internal Wi-Fi
  stays managed for internet access. GPS, Scout, Bluetooth and ESP32 node choices are unchanged.
- **Hardware** marks listening radios as Debug. **Settings > Diagnostics** shows each monitor's enabled channels,
  current plan, actual visited channels per band, tune failures, receive drops and measurement age. A planned
  channel is not proof it was visited. An older helper without measurements shows that it is waiting for data.
- Each plan remains limited to 64 channels; subsequent plans cover omitted channels. Hotplugged eligible radios
  join the same test. Existing CPU and power protections can limit listeners or return a radio to ordinary scans.
- Stop and save normally to restore monitor interfaces. The setting remains selected for another test until
  you choose **On** or **Off**. **On** resumes the saved monitor policy; **Off** uses normal
  scans. The separate saved preferences have not been overwritten.

This mode does more duplicate work and can use more CPU, USB bandwidth and power. It is for comparing radio
coverage and diagnosing failures, not a promise of faster scanning or higher network counts. After stopping,
export Diagnostics for a report containing channel counts and frequencies without network names, MAC addresses,
USB serials, credentials or GPS coordinates. Wardrive logs retain the debug measurements in their Performance
view; the most recent Recon debug measurements remain available until the app closes.

### When the processor gets busy

On a very busy street, listening adapters go back to normal scans one at a time. Under **Auto** or **Off**, a single listener first skips data frames, then reads beacons less often, then switches to the Flock first pattern (11, 6 and 1, with a pass over the other 2.4 GHz channels, and no 5 GHz), and at last returns to normal scans. The Hardware screen says so, for example "Busy CPU: Flock channels only".

**All USB** keeps its full channel plan while reducing frame processing. If the remaining listener still costs too much processor time, it returns to ordinary scans. Hardware then says "Busy CPU: full-channel monitor stopped. Scanning normally."

## On the Hardware screen

A listening adapter shows **MON**. Its line says what it listens on, how many frames per second it reads and how many it dropped, for example "Deep scan: ch 11·6·1 + 2.4 + 5 GHz busy". Adapters that scan normally say why, for example:

| Message | Meaning |
| --- | --- |
| Built-in: always scans normally | The built-in Wi-Fi never listens. |
| Only 6 GHz radio: scans normally | It keeps 6 GHz covered. |
| Keeps 6 GHz | It keeps 6 GHz covered while another adapter listens. |
| No monitor mode in this driver | This adapter cannot listen. |
| Connected to a network: left alone | It is in use for your internet connection. |
| Needed to keep its bands scanned | No other adapter covers its bands. |
| Keeps its bands in normal scans | Chosen to cover its bands normally. |
| Another adapter listens | One listener is enough (All adapters listen is Off). |
| Not the adapter picked in Settings | You chose another Monitor adapter. |
| Listen limit for this CPU reached | More listeners would slow the wardrive. |
| Paused to save USB power | Power guard paused it. |
| Could not listen: tried again soon | The adapter refused. It is tried again. |
| Starts listening in a moment | It is about to listen. |

When Deep scan cannot run at all, a **DEEP** line says why, for example "Needs a USB Wi-Fi adapter with monitor mode", "Needs a second USB adapter; X keeps 6 GHz" or "No spare adapter can listen without losing a band".

## The radio helper

Listening, Direct scans, Radio tuning, the Biscuit and JCMK node modes and resetting a stuck adapter need system rights that an app should not have. The install adds a small **radio helper** that does only those steps.

What the install adds:

- the helper itself, `quartermaster-radio` (a system service with a socket at `/run/quartermaster/radio.sock`),
- a group called **quartermaster-radio**, with every normal user added to it, so your Quartermaster may talk to the helper,
- a group called **quartermaster-usbreset**, which only the helper is in,
- a dedicated **quartermaster-radio-helper** system account with no login shell or home directory,
- a rule that keeps some devices from going to sleep while plugged in: the 7 adapters that can listen (MT7921AU, MT7925U, MT7612U, MT7610U, RTL8812BU, RTL8811CU and AR9271), u-blox GPS receivers, and nodes plugged in by the ESP32's own USB port. Other adapters, other GPS receivers and nodes on a USB-serial chip are not covered. The rule also lets the helper reset those 7 adapters, and no others.

How it is kept safe:

- It starts only when Quartermaster asks for it. Monitor listening requires Deep scan and a wardrive or Recon. Shared channel assignments and explicit USB band subsets also use its managed scan reservations with Monitor Off. Shared Radio tuning uses that same owner. Biscuit and JCMK node modes use their separate helper sessions.
- It runs as its own user without special rights, except the two network rights it needs and the quartermaster-usbreset group, which lets it reset the 7 known adapters after a brownout.
- It answers only members of the quartermaster-radio group, and only a fixed list of commands.
- It has no way to change the country. The only frames it sends are the messages of [Biscuit node](biscuit.md) and [JCMK node](jcmk.md) mode to the Biscuit or the Dual Band Wardriver, on 2.4 GHz channel 6, while one of those modes runs. It never touches the built-in Wi-Fi.
- It restores the changes it owns when the wardrive stops, when the app closes or crashes, and when the helper itself stops. If restoration cannot be confirmed, its recovery record remains pending; the app does not treat that adapter as safely released. Shared scan and tuning restoration checks the physical adapter's identity before applying saved state.

**Restart the Cardputer once after the first install**, so that your user joins the new group. Until then, Settings and the Hardware screen say "Restart the Cardputer once so the new permission applies."

### Helper service identity

Both the CardputerZero and Pi packages create the nonlogin `quartermaster-radio-helper` account
before enabling the helper socket. The unit retains `DynamicUser=yes` and its existing sandbox;
systemd uses the already-created account instead of allocating a temporary UID. The account has
no home directory, no interactive shell and no NetworkManager control permission grant.

This fixed identity lets the system bus authenticate the helper when it reads NetworkManager's
device ownership for selected-band scan safety checks and ownership recovery. Some `dbus-daemon` configurations
deliberately exclude dynamic-user lookups to avoid a deadlock. Installing the NSS module alone
does not resolve that case. A helper that answers its own socket can therefore still fail its
ownership check. Ordinary scans remain available; a "Radio helper ready" message alone does not
confirm that a selected-band reservation is ready or that recovery has completed. See [systemd's account-selection rules](https://www.freedesktop.org/software/systemd/man/248/systemd.exec.html#User=)
and [the system-bus compatibility issue](https://github.com/systemd/systemd/issues/22737).

The installer checks that an existing account with this name is a local nonlogin system account
with the expected private group. An unexpected account or group stops installation instead of
being modified or adopted. Updates retain the service account and recovery directory. The helper
keeps its limited network capabilities, and the app user's existing permissions still control
temporary NetworkManager changes. Saved Wi-Fi profiles are not edited by this setup.

Other helper messages:

| Message | What to do |
| --- | --- |
| Radio helper not installed. Update Quartermaster in the AppStore. | The helper is missing. Install or update Quartermaster. |
| Radio helper failed: ... | Something went wrong. Restart the Cardputer. If it stays, report it with `errors.log` (see [Files and logs](files.md)). |
| Starts with the next wardrive or Recon. | All is fine. |
| The radio helper stopped. Scanning normally. | The wardrive goes on with normal scans. |

## On a DIY Raspberry Pi

Deep scan works the same way on a Pi. The Pi package and the ready SD card images have the radio helper.

- The built-in Wi-Fi of a Pi never listens either. Deep scan needs a USB adapter from the list above. On a Zero, plug the adapters into an OTG hub.
- On a ready image, Quartermaster's own account is already in the **quartermaster-radio** group, so you do not need to restart for it. After a manual install, the package adds your user to the group, and the restart at the end of the [DIY guide](../diy.md#assemble-and-install-manually) makes it apply.
- Until that restart, Settings and the Hardware screen say "Restart the Pi once so the new permission applies." Restart the Pi with `sudo reboot`.
- When the helper is missing, they say "Radio helper not found. Reinstall the Pi package from GitHub." First switch the helper on with `sudo systemctl enable --now quartermaster-radio.socket`. If the message stays, reinstall the Pi package as [Troubleshooting](troubleshooting.md#on-a-diy-raspberry-pi) shows.
