<p align="center">
  <img src="https://img.shields.io/badge/platform-Raspberry%20Pi-red?style=flat-square&logo=raspberry-pi">
  <img src="https://img.shields.io/badge/M5Stack-CardputerZero-00ccff?style=flat-square">
  <img src="https://img.shields.io/badge/App%20Store-RJAK%20(one--tap)-success?style=flat-square">
  <img src="https://img.shields.io/badge/code-python3-yellow?style=flat-square&logo=python">
  <img src="https://img.shields.io/badge/license-MIT-green?style=flat-square">
  <img src="https://img.shields.io/badge/usage-authorized%20testing%20only-blue?style=flat-square">
</p>

<div align="center">
  <h1>RaspyJack</h1>
  <img src="github-img/logo.jpg" width="240" alt="RaspyJack logo"/>
  <p><strong>Portable Raspberry Pi &amp; M5Stack CardputerZero offensive security toolkit</strong> with LCD control, payload launcher, WebUI, and Payload IDE.</p>
  <p><em>A handheld pentest / red-team multi-tool for WiFi, NFC/RFID, Sub-GHz, SDR and Bluetooth, running on Raspberry Pi (Zero 2 W, 3B+, 4B) and the all-in-one M5Stack CardputerZero.</em></p>
</div>

> 🏪 **Now on the CardputerZero App Store.** If you have a **M5Stack CardputerZero**, install RaspyJack in one tap: open the App Store and search **RaspyJack** (share code **`RJAK`**). No flashing, no SSH. See [Install](#-install).
>
> ⌨️ **CardputerZero keys:** **KEY1 = Space** · **KEY2 = Tab** · **KEY3 = Esc** (KEY3 quits). Navigate with the arrow keys, select with Enter.

---

## ⚠️ Legal / Safety

RaspyJack is for **authorized security testing, research, and education only**.

- Do **not** use it on networks/systems you do not own or have explicit permission to test.
- You are solely responsible for how you use this project.
- The authors/contributors are not responsible for misuse.

---

## ✨ What RaspyJack includes

- LCD-driven handheld-style interface (Waveshare 1.44" or 1.3" HAT)
- **Dual-display support** — 128x128 (ST7735) and 240x240 (ST7789)
- **231 payloads** across 13 categories
- Loot collection + browsing
- WebUI remote control dashboard
- Payload IDE (browser editor + run flow)
- `EXTENSIONS/` work area for reusable trigger and dispatch helpers
- Vendored Ragnar port with native Raspyjack launcher
- Responder / DNS spoof / ARP MITM / handshake hunter tooling integration
- WiFi utilities + attack flows (deauth, evil twin, SSID injection, beacon flood)
- Evil portal with 84 captive portal templates + credential capture
- BLE scanner, spam, beacon flood, MITM, replay, audio inject, DoS
- Reverse shell, Discord C2, HTTPS stealth shell, DuckyScript generator
- Exfiltration via HTTP, DNS, BLE, Discord, SMB, FTP, USB, Dropbox
- Dead drop WiFi file sharing with dashboard
- 25 games including Pac-Man, Tetris, Tron, LLM adventure, labyrinth
- Media: YouTube search/stream player, local video player, and **RaspyJack TV** — a lean-back YouTube "channel" that endlessly rotates a JSON-defined lineup of shows + bumpers

Check the WIKI for more ! https://github.com/7h30th3r0n3/Raspyjack/wiki

---

## 🧱 Hardware

## ✅ Required Hardware
<table>
  <tr>
    <th>Item</th>
    <th>Description</th>
    <th>Buy</th>
  </tr>
  <tr>
    <td><strong>Waveshare 1.44" LCD HAT</strong> (128x128)</td>
    <td>SPI TFT ST7735 + joystick + 3 buttons</td>
    <td>
      <a href="https://s.click.aliexpress.com/e/_c3HTOQQn">Buy</a><br/>
      <a href="https://s.click.aliexpress.com/e/_EwDqSv4">Buy</a>
    </td>
  </tr>
  <tr>
    <td><strong>Waveshare 1.3" LCD HAT</strong> (240x240)</td>
    <td>SPI TFT ST7789 + joystick + 3 buttons</td>
    <td>
      <a href="https://s.click.aliexpress.com/e/_c3j1Wy4N">Buy</a>
    </td>
  </tr>
  <tr>
    <td><strong>Raspberry Pi Zero 2 WH</strong></td>
    <td>Quad-core 1 GHz, 512 MB RAM – super compact</td>
    <td><a href="https://s.click.aliexpress.com/e/_omuGisy">Buy</a></td>
  </tr>
  <tr>
    <td><strong>RPI 0W + Waveshare Ethernet/USB HUB HAT</strong></td>
    <td>3 USB + 1 Ethernet</td>
    <td><a href="https://s.click.aliexpress.com/e/_oDK0eYc">Buy</a></td>
  </tr>
  <tr>
    <td><strong>Alternative: Dual Ethernet/USB HUB HAT</strong></td>
    <td>2 USB + 2 Ethernet</td>
    <td><a href="https://s.click.aliexpress.com/e/_oCX3pUA">Buy</a></td>
  </tr>
</table>
<p><em>Note:</em> Raspyjack on RPI 0w1/2 can run headless trough WebUi, but need an ethernet module at least.</p>

---

## ➕ Other Hardware (Not Mandatory)
<table>
  <tr>
    <th>Item</th>
    <th>Description</th>
    <th>Buy</th>
  </tr>
   <tr>
    <td><strong>M5Stack CardputerZero</strong></td>
    <td>All-in-one handheld: Pi CM0 + keyboard + LCD + battery. RaspyJack installs in one tap from the <strong>CardputerZero App Store</strong> (share code <code>RJAK</code>)</td>
    <td><a href="https://shop.m5stack.com/products/m5stack-cardputer-zero?ref=7h30th3r0n3">Buy</a></td>
  </tr>
  <tr>
    <td><strong>LoRa and GPS receivers</strong></td>
    <td>Record Meshtastic and MeshCore packets with an Elecrow MeshStick SX1262, MeshToad E22, USB LoRaPipe, or the CardputerZero LoRa/GPS cap. A separate USB GPS works on CardputerZero and Waveshare DIY. Open Evil-LORA-Tunnel from the reconnaissance or hardware payload menu.</td>
    <td><a href="docs/evil-lora-tunnel.md">Recorder guide</a></td>
  </tr>
   <tr>
    <td><strong>Raspberry Pi 3 Model B</strong> </td>
    <td>Almost same specs as RPI 0w2</td>
    <td><a href="https://s.click.aliexpress.com/e/_c4k1RESn">Buy</a></td>
  </tr>
  <tr>
    <td><strong>Raspberry Pi 4 Model B</strong> (4 GB)</td>
    <td>Quad-core 1.5 GHz, full-size HDMI, GigE LAN</td>
    <td><a href="https://s.click.aliexpress.com/e/_oFOHQdm">Buy</a></td>
  </tr>
</table>

### Connecting a sub-GHz radio or NFC reader

- CardputerZero: Attach the compatible Cap HAT to the module connector. The Cap has two separate devices, a CC1101 sub-GHz radio on `SPI0.1` and an ST25R3916 NFC reader on `SPI0.2`. RaspyJack currently skips the ST25R3916 during NFC detection because activating its field can overload the power supply. Use an external reader for automatic detection.
- Raspberry Pi (sub-GHz): Connect a CC1101 to `SPI0.1` (chip select `CE1`). Check your display HAT's pinout for conflicts first. If the pins are in use, connect the radio over USB with an ESP32-C3 or ESP32-S3. The [USB bridge guide](EXTENSIONS/cc1101_usb/README.md) covers wiring, firmware and Pi setup.
- External NFC readers: Set a PN532 to match your connection. For UART, use a USB-to-serial adapter (`/dev/ttyUSB0` or `/dev/ttyUSB1`) or the onboard UART (`/dev/ttyAMA0`). For I2C, connect SDA and SCL to bus 1. The driver probes `0x24` and `0x48`. Alternatively, plug in an nfcpy-compatible USB reader such as the ACR122U or SCL3711. See the [NFC driver](payloads/nfc_rfid/_nfc_driver.py) for detection details.

---

## 📡 WiFi Attack Requirements
<strong>Important:</strong> The onboard Raspberry Pi WiFi (Broadcom 43430) cannot be used for WiFi attacks.

<table>
  <tr>
    <th>Dongle</th>
    <th>Chipset</th>
    <th>Monitor Mode</th>
  </tr>
  <tr>
    <td><strong>Alfa AWUS036ACH</strong></td>
    <td>Realtek RTL8812AU</td>
    <td>✅ Full support</td>
  </tr>
  <tr>
    <td><strong>TP-Link TL-WN722N v1</strong></td>
    <td>Atheros AR9271</td>
    <td>✅ Full support</td>
  </tr>
  <tr>
    <td><strong>Panda PAU09</strong></td>
    <td>Realtek RTL8812AU</td>
    <td>✅ Full support</td>
  </tr>
</table>

<ul>
  <li>Deauth attacks on 2.4 GHz and 5 GHz networks</li>
  <li>Multi-target attacks with interface switching</li>
  <li>Automatic USB dongle detection and setup</li>
</ul>

---

## 📡 WiFi attack requirement (important)

The onboard Pi WiFi chipset is limited for monitor/injection workflows.
For WiFi attack payloads, use a **compatible external USB WiFi adapter**.

Examples commonly used:
- Alfa AWUS036ACH (RTL8812AU)
- TP-Link TL-WN722N v1 (AR9271)
- Panda PAU09 (RTL8812AU)

---

## 🚀 Install

### 🏪 CardputerZero: one-tap from the App Store (easiest)

On a **M5Stack CardputerZero**, RaspyJack is published on the official **CardputerZero App Store**:

1. Connect the CardputerZero to WiFi.
2. Open the **App Store**, search **RaspyJack** (or enter share code **`RJAK`**).
3. Tap **Install**, then launch it.

No flashing, no SSH, no git. Updates are delivered through the store. You can still install manually on the CardputerZero if you prefer (skip the OS-flashing step, it already ships with Debian, and run the manual steps below). Full guide: [Installation wiki](https://github.com/7h30th3r0n3/Raspyjack/wiki/Installation).

> ⌨️ **CardputerZero keys:** the three function buttons are **KEY1 = Space**, **KEY2 = Tab**, **KEY3 = Esc** (KEY3 exits). Navigate with the arrow keys, select with Enter. Full map in [Input mapping](#-input-mapping).

> ⚠️ **Known issue: RaspyJack installs and runs once, but no longer launches from the icon after a reboot (CardputerZero).**
>
> RaspyJack needs root, so the launcher starts it with `sudo`. Some CardputerZero factory images do **not** grant the first user passwordless sudo, so at boot `sudo` asks for a password that nobody can type, the app exits immediately, and APPLaunch drops back to the menu. It works right after install (or when you launch it once over SSH) because sudo is still authenticated, but it does not survive a reboot. The app itself is fine, this is purely a sudo-permission difference between images.
>
> **Symptom:** the app closes right after you tap it, with no message. Since this version the launcher first checks that sudo can run RaspyJack without a password and with `SETENV` (or `ALL`); if not, it shows "RaspyJack cannot start" on the screen for a few seconds, writes `RaspyJack needs passwordless sudo with SETENV for user '<user>'` to stderr and to `/tmp/raspyjack/sudo-check.log`, and exits with code 78. This happens on images where the user is in the `sudo` group but sudo still asks for a password (e.g. GhostOS).
>
> **Fix (run once over SSH, no reboot needed):** allow the launcher command without a password. Run it as the user that launches the app:
>
> ```bash
> echo "$USER ALL=(root) NOPASSWD:SETENV: /usr/bin/python3 /usr/share/APPLaunch/apps/raspyjack/raspyjack.py" | sudo tee /etc/sudoers.d/010-raspyjack
> sudo chmod 0440 /etc/sudoers.d/010-raspyjack
> sudo visudo -c   # must report "parsed OK" for every file; if it errors, delete the file above before rebooting
> ```
>
> `SETENV` is required because the launcher passes `RJ_GPIO_BACKEND`, `PYTHONPATH` and the audio variables on the sudo command line. Keep in mind that this is not a least-privilege setup: RaspyJack runs payloads and shells as root, and `SETENV` lets that user choose `PYTHONPATH`, so in practice the rule gives that user passwordless root. It only avoids the blanket `NOPASSWD: ALL`.

### 🧱 Manual install (Raspberry Pi / other boards)

From a fresh Raspberry Pi OS Lite (64-bit) install:

```bash
sudo apt update
sudo apt install -y git
sudo -i
git clone https://github.com/7h30th3r0n3/raspyjack.git Raspyjack
cd Raspyjack
chmod +x install_raspyjack.sh
./install_raspyjack.sh
reboot
```

After reboot, RaspyJack should be available on-device.

### Quartermaster wardriving

Open **Payload → reconnaissance → Quartermaster** to use the full Quartermaster app on the handheld. It records geolocated Wi-Fi and Bluetooth observations, shows nearby devices and writes WiGLE-compatible logs. Plug in a GNSS receiver for position and time. The DIY build supports both Waveshare joystick HATs used by RaspyJack, the 1.44-inch ST7735S (128×128) and the 1.3-inch ST7789 (240×240). CardputerZero uses its own framebuffer and keyboard.

![Quartermaster menu on the 128-pixel Waveshare HAT](vendor/quartermaster/docs/screens/diy/128/menu.png)
![Quartermaster wardriving screen on the 240-pixel Waveshare HAT](vendor/quartermaster/docs/screens/diy/240/wardrive.png)

On first launch, choose **Yes** to install Quartermaster if prompted. RaspyJack builds the matching Debian package from the included Quartermaster 1.5.13 source, pinned to its upstream release commit. An installed standalone 1.5.13 or newer opens directly once any pending installer handoff is complete. APT may need network access to fetch dependencies from the configured Raspberry Pi OS or CardputerZero repositories. Setup grants regular local users the package's hardware and radio groups and enables its radio-helper socket. RaspyJack continues to start normally at boot. RaspyJack offers an update when an older Quartermaster Debian package is installed, including 1.5.12 and the 1.5.13 test candidates. Declining opens the installed version if its display integration is compatible. Both Waveshare profiles require the Pi package's shared-display bridge; an incomplete or older installation gets an error before RaspyJack releases any hardware. Save and quit other Quartermaster sessions before setup. A changed radio helper must finish its existing work naturally; a pending cleanup or interrupted installation stays visible on later retries. [Waveshare setup, repair and launch checks](docs/quartermaster-waveshare.md).

Version 1.5.11 gives both Waveshare displays a compact main-menu list and a clearer live wardrive view, while keeping CardputerZero's existing layout. It also adds optional recording without GPS: summary and local-row modes keep unlocated observations separate from WiGLE rows, without assigning a position or upload destination. The default remains Off, so geolocated WiGLE recording still waits for a usable fix. [DIY controls](vendor/quartermaster/docs/diy.md) · [Local recording choices](vendor/quartermaster/docs/guide/local-recordings.md).

The twelve optional non-English interface previews introduced in 1.5.9 remain available alongside the default English: Simplified Chinese, Traditional Chinese (Taiwan), Traditional Chinese (Hong Kong), Arabic, French, Spanish, German, Polish, Hindi, Bengali, Persian and Italian. The separate packs cover core screens and the applicable Scout, node, Recon and radio interfaces, with bundled script fonts. They remain draft translations pending fluent-speaker review and physical-display checks. Language selection does not translate received names or saved records and does not enable hardware features on another platform. [Language coverage and limits](vendor/quartermaster/docs/guide/languages.md).

Auto remains the default visit schedule. Auto, Popular + full sweeps and Full + popular (2 USB) divide permitted Wi-Fi frequencies between eligible USB adapters and verified supported nodes. Each receiver keeps its hardware capabilities, country limits and selected bands as constraints. In 1.5.13, controlled USB radios can share enabled 2.4 GHz work as well as 5 and 6 GHz; ordinary internal Wi-Fi scanning and internet stay independent, so that internal receiver can overlap the controlled shares. New or returning controlled receivers must complete fresh assignments before older coverage is reduced, so brief handoff overlap is intentional. Missing coverage and independent receivers remain visible. GPS, Bluetooth and saved Monitor choices are preserved. USB Monitor remains Off for new settings; Monitor and Direct scans use their separate owners. [Channel schedules and limits](vendor/quartermaster/docs/guide/channel-priority.md) · [Adapter choices](vendor/quartermaster/docs/guide/wifi-adapters.md).

Version 1.5.13 adds bounded long-recording memory and display work, exact saved-summary accounting, and upload-status refreshes that do not wait behind a busy receipt save. Aircraft uploads use WDGWars' complete request envelope and distinguish Wardrift's parsed aircraft from credited aircraft, including zero credit. Hardware and Diagnostics explain Linux-enabled, disabled and unknown 6 GHz channels, with cached OS country and driver details. One eligible tri-band dongle can use all three bands; the OS must enable them. This update does not replace the kernel, change the Linux regulatory country or promise higher RF counts. [Long-drive behavior](vendor/quartermaster/docs/guide/performance.md) · [Missing 6 GHz](vendor/quartermaster/docs/guide/six-ghz.md) · [Uploads](vendor/quartermaster/docs/guide/uploads.md).

Shared USB scans now apply and restore Radio tuning through the same owned helper lease. Stop, exit and recovery retain restoration records until cleanup is confirmed. An older helper reports unavailable tuning instead of opening a competing tuning session. USB connection protection pauses automatic connections only for eligible disconnected USB adapters during scanning and restores the previous behavior afterward. Sharing and popular-channel visits do not guarantee higher counts.

The experimental HackRF/PortaPack HRF receiver remains an explicit choice, requires compatible host tools, and leaves RTL/system reception as the default. **Radio → HackRF → Check** reports tool, permission and ownership readiness without opening the receiver. Stop + save retains the final accepted aircraft batch. RF reception, power and simultaneous scanning performance still need acceptance on each host. [HackRF host tools](vendor/quartermaster/docs/guide/hackrf-host-tools.md) · [Reception setup and limits](vendor/quartermaster/docs/guide/aircraft-and-lora.md#hackrf-and-portapack-hrf-mode-experimental).

A previously verified Scout connection can recover automatically after a supported interruption during recording, within a two-attempt activity budget. Stop, intentional disconnects and ownership changes prevent reopening; uncertain sessions retain the required quiet wait. Existing FLOW2 firmware, baud rates and the separate GPS connection are retained. The separate opt-in PINGEQUA Companion path now includes 0.4.1 / SYNC-2W v4 support, its Python worker and constrained native C worker source. An administrator can explicitly build and self-test the native worker; runtime ownership and source/binary checks determine whether it can be selected. Installation does not migrate FLOW2, change boot routing, approve a profile or flash Scout. Keep a working FLOW2 setup on its existing profile unless deliberately following the migration guide. This bundle is not a new RaspyJack Companion hardware acceptance result. [Scout recovery](vendor/quartermaster/docs/Scout-GPIO-Flow.md#automatic-recovery-of-a-previously-connected-scout) · [Companion setup and limits](vendor/quartermaster/docs/Scout-Companion.md).

**Upload all saved** keeps one bounded batch across service processing, retries and app restarts. Accepted WDGWars jobs no longer prevent later eligible files from being submitted. **Upload this log** limits the request to that file. Confirmed receipts and multipart progress are retained; changed files require review. Active recordings and local records without GPS remain excluded. Server rejection and exhausted retries remain visible. [Upload behavior](vendor/quartermaster/docs/guide/uploads.md).

Version 1.5.7 introduced an explicit **Scanner / Hub** role picker and an opt-in experimental Scout Cap GPIO profile for CardputerZero. A dedicated hub forwards wireless nodes and does not scan locally. The on-device flasher retains separate **Scout Cap USB** and **Scout Cap GPIO (experimental)** images. Both use the detached cap's USB socket for firmware installation and recovery; GPIO-only flashing is not supported. Enabling the reviewed host configuration requires the explicit administrator setup command and a manual normal boot. Installing the package does not enable it. [Scout installation, updates and rollback](vendor/quartermaster/docs/Scout-GPIO-Flow.md).

On CardputerZero, **Payload → hardware → Scout-Cap** shows the installed Quartermaster version, Scout host setup approval, expected UART presence and kernel match. Press **OK** to open Quartermaster for the live C5 connection and GPS status. This page does not open serial ports or change power or boot settings. Scout is omitted from DIY menus, favorites and autostart. [Scout Cap setup, flashing, use and return to RaspyJack](docs/scout-cap.md).

The [Scout maintainer guide](docs/scout-cap-internals.md) explains the separate C5/GPS signal paths, pin reservation, bounded GPIO protocol, shared power ownership, recording timing and keyboard/display return fix. It includes a source map, reproducible software checks, hardware acceptance results and the requirements for sharing passive observations with other RaspyJack features. The [user guide](docs/scout-cap.md#troubleshooting-without-disturbing-gps) covers firmware choices, rendered screen examples and recovery without changing the working GPS configuration.

Existing CardputerZero tone buffering and alert queues, delivery of newly received Bluetooth data and protection against delayed writes recreating discarded recordings remain available. Speaker behavior under hardware load still needs acceptance. AIR/MESH upload controls, recording recovery, node band settings and corrected ESP32 identities are retained.

Earlier CardputerZero hardware checks with Quartermaster 1.5.7 covered persistent normal-boot setup, repeated Scout connections, standalone recordings with USB Wi-Fi adapter replug, and a RaspyJack → Quartermaster recording → save → RaspyJack return followed by another successful Scout/GPS connection. These checks cover that tested Scout scanner setup, not new 1.5.13 hardware acceptance. They do not establish Recon, remote wireless-hub traffic or live Scout observations in other RaspyJack payloads. Timing-unknown GPIO relay observations remain unplaced. The Scout USB profile and both DIY display images retain their documented physical acceptance limits. [Scout connection choices and PINGEQUA attribution](vendor/quartermaster/docs/Scout-Cap.md).

Version 1.5.5 added smoother CardputerZero alert playback, system-clock recovery and clearer Bluetooth status. Optional All USB monitoring covers every kernel-enabled 2.4, 5 and 6 GHz frequency while leaving internal Wi-Fi and connected adapters alone. Deep scan stays off by default; full-channel monitoring still needs physical field acceptance and does not guarantee higher network counts.

Version 1.5.4 added optional CardputerZero expansion-board settings, PALPack USB scanner/GPIO GPS, and separate Waveshare display rotation and HG HAT status for Zero 2 W. Standard remains the CardputerZero default; the new board profiles are experimental and need physical qualification. The earlier 1.5.3 features remain available: recording-protection warnings, CardputerZero save-and-stop at 5% battery, public Meshtastic/MeshCore messaging with cap or USB LoRa selection on CardputerZero, Bluetooth radio selection, and short receive-only RTL-SDR/HackRF spectrum checks. Existing DIY LoRa defaults are unchanged. Automated tests passed; physical radio, USB power and both HATs still need confirmation. See the [radio guide](https://github.com/valleytechsolutions/Quartermaster/blob/v1.5.3/docs/guide/radio-1.5.3.md).

On a Waveshare HAT, press the joystick or K1 to select and K2 to go back. Tap K3 for Home and hold it for actions or the text keyboard. RaspyJack keeps the LCD and button mapping, including screen flip, for the whole session. While the starting notice is visible, K2 cancels a startup that has not delivered its first frame. Once Quartermaster opens, its normal controls apply: from the home screen press **K2** or **Esc** and confirm **Quit** to return to RaspyJack. The app keeps its settings, credentials and logs under the device owner's account. Recordings are in `~/quartermaster/logs/`.

When launched with sudo, RaspyJack uses the invoking user's account. A service installation with one regular login uses that account automatically. On a multi-user system, specify the Quartermaster account with `sudo systemctl edit raspyjack.service` and restart the service when ready.

```ini
[Service]
Environment=RJ_QUARTERMASTER_USER=your-login
```

The bundled source includes the package builder, node firmware and license notices. [Source and rebuild instructions](vendor/quartermaster/PROVENANCE.md) · [Quartermaster DIY hardware and controls](https://github.com/valleytechsolutions/Quartermaster/blob/pi-v1.5.13/docs/diy.md)

---

## 🔄 Update

```bash
sudo -i
cd /root
rm -rf Raspyjack
git clone https://github.com/7h30th3r0n3/raspyjack.git Raspyjack
cd Raspyjack
chmod +x install_raspyjack.sh
./install_raspyjack.sh
reboot
```

Before major updates, back up loot/config you care about.

---

## 🌐 WebUI + Payload IDE

RaspyJack includes a browser UI and IDE in `web/`.

- WebUI docs: `web/README.md`
- Main WebUI: `https://<device-ip>/` (or fallback `http://<device-ip>:8080`)
- Payload IDE: `https://<device-ip>/ide` (or `http://<device-ip>:8080/ide`)

### WebUI services mode

The WebUI HTTP server (`raspyjack-webui`), the device server (`raspyjack-device`) and the Caddy HTTPS proxy are controlled by the `WEBUI_MODE` key in `gui_conf.json`:

| Mode | At boot | While RaspyJack is running | When RaspyJack is closed |
|------|---------|----------------------------|--------------------------|
| `always` (default) | start | running | keep running |
| `with-app` | do not start on their own | started with the app | stopped with the app |
| `off` | do not start | stopped | stopped |

A missing or invalid `WEBUI_MODE` (including a missing or corrupt `gui_conf.json`) behaves as `always`.

`with-app` follows `raspyjack.service`, so it needs the systemd install done by `install_raspyjack.sh`. On the `.deb` / APPLaunch install, where the app is not a systemd service, the script prints a warning and uses `always` instead; `off` works on both.

On the device, pick the mode in **Other features → System → WebUI services**. It saves the key and applies it right away, and each choice shows a short explanation on screen:

| Menu entry | Mode | What it means |
|------------|------|---------------|
| Always on | `always` | WebUI runs at boot and stays up when the app is closed |
| Only with app | `with-app` | WebUI runs only while RaspyJack is open |
| Off | `off` | WebUI never runs (web access disabled) |
| Current mode? | | Shows the saved mode with its explanation |

To change the mode from a shell, set the key in `gui_conf.json` and apply it:

```bash
sudo bash /root/Raspyjack/scripts/set_webui_mode.sh with-app   # or: always | off
```

Running the script without an argument applies the mode stored in `gui_conf.json`. The installer and the `.deb` package do the same, so reinstalling or updating keeps your choice.

With `with-app` or `off` the WebUI is only reachable while the services run. If the app is closed, start it from the device or over SSH (`sudo systemctl start raspyjack`, systemd install only).

### Local JS sanity check (dev)

```bash
./scripts/check_webui_js.sh
```

This validates syntax for:
- `web/shared.js`
- `web/app.js`
- `web/ide.js`

---

## Ragnar Port

Raspyjack now includes a vendored port of
[`PierreGode/Ragnar`](https://github.com/PierreGode/Ragnar).

- Launch it from `Payload -> Utilities -> Ragnar`
- Ragnar runs as a separate headless stack on `http://<device-ip>:8091`
- The Raspyjack payload now acts as an on-device controller: status, readable URL, automation/manual toggles, network scan trigger, vulnerability scan trigger, and log view
- The upstream source lives in [`vendor/ragnar/`](vendor/ragnar/)
- If the launcher reports missing Python packages, install the optional bridge deps with:

```bash
./scripts/install_ragnar_port.sh
```

---

## 🎮 Input mapping

| Control | Action | CardputerZero key |
|---|---|---|
| UP / DOWN | Navigate | Arrow keys |
| LEFT | Back | ← |
| RIGHT / OK | Enter / Select | → / Enter |
| **KEY1** | Context/extra action (varies) | **Space** |
| **KEY2** | Secondary action (varies) | **Tab** |
| **KEY3** | Exit / Cancel | **Esc** |

> On the **M5Stack CardputerZero** there are no physical GPIO buttons: the three function buttons are the keyboard keys above. **KEY1 = Space**, **KEY2 = Tab**, **KEY3 = Esc**.
---

## 🖥️ Dual-Display Support

RaspyJack supports two LCD screens from the same codebase. The installer asks which screen you have.

| Display | Chip | Resolution | Config value |
|---------|------|------------|--------------|
| 1.44" (original) | ST7735S | 128x128 | `ST7735_128` |
| 1.3" | ST7789 | 240x240 | `ST7789_240` |

To switch screens, change `"type"` in `gui_conf.json` and reboot:
```json
"DISPLAY": { "type": "ST7789_240" }
```

---

## 🧩 Creating a Payload

1. Copy `payloads/examples/_payload_template.py` into the appropriate category folder
2. Use `ScaledDraw` and `scaled_font()` so it works on both screens
3. Keep `KEY3` as exit button
4. Add an icon in `menu_icons.json`

### Minimal template

```python
#!/usr/bin/env python3
import os, sys, time
sys.path.append(os.path.abspath(os.path.join(__file__, '..', '..', '..')))

import RPi.GPIO as GPIO
import LCD_1in44, LCD_Config
from PIL import Image, ImageDraw, ImageFont
from payloads._display_helper import ScaledDraw, scaled_font
from payloads._input_helper import get_button

PINS = {"UP": 6, "DOWN": 19, "LEFT": 5, "RIGHT": 26,
        "OK": 13, "KEY1": 21, "KEY2": 20, "KEY3": 16}
GPIO.setmode(GPIO.BCM)
for pin in PINS.values():
    GPIO.setup(pin, GPIO.IN, pull_up_down=GPIO.PUD_UP)

LCD = LCD_1in44.LCD()
LCD.LCD_Init(LCD_1in44.SCAN_DIR_DFT)
WIDTH, HEIGHT = LCD.width, LCD.height
font = scaled_font()

try:
    while True:
        btn = get_button(PINS, GPIO)
        if btn == "KEY3":
            break
        img = Image.new("RGB", (WIDTH, HEIGHT), "black")
        d = ScaledDraw(img)
        d.text((6, 6), "Hello Payload", font=font, fill="#00FF00")
        LCD.LCD_ShowImage(img, 0, 0)
        time.sleep(0.05)
finally:
    LCD.LCD_Clear()
    GPIO.cleanup()
```

### Extensions

Payloads can also import shared helpers from `EXTENSIONS.api` when they need a reusable gate or action.

```python
from EXTENSIONS.api import WAIT_FOR_PRESENT, REQUIRE_CAPABILITY

try:
    REQUIRE_CAPABILITY("binary", "bluetoothctl")
    WAIT_FOR_PRESENT(name="TestRJ", timeout_seconds=30)
    while True:
        btn = get_button(PINS, GPIO)
        if btn == "KEY3":
            break
finally:
    LCD.LCD_Clear()
    GPIO.cleanup()
```

These helpers do not change the display model. If a payload draws to the LCD, it should still use `ScaledDraw` and `scaled_font()` so the same code works on both supported screens.

---


### Adding an icon

Edit `menu_icons.json` and add your payload name in the `payloads` section:

```json
"payloads": {
    " my_payload": "\uf002",
}
```

Icons are FontAwesome 6 Solid. Browse available icons at https://fontawesome.com/v6/search?o=r&s=solid

### Display rules

- **UI/tool payloads**: Use `ScaledDraw` with 128-base coordinates (0-127). Never use `WIDTH`/`HEIGHT` in draw calls.
- **Game payloads**: Render at 128x128 with regular `ImageDraw.Draw`, then resize to `(WIDTH, HEIGHT)` before showing.

---

## 📦 Project layout

```text
Raspyjack/
├── raspyjack.py          # Main UI engine
├── gui_conf.json          # Display type, colors, pins, lock
├── menu_icons.json        # FontAwesome icons for menus
├── LCD_1in44.py           # LCD driver (ST7735 + ST7789)
├── LCD_Config.py          # SPI/GPIO config
├── web_server.py          # WebUI HTTP server
├── device_server.py       # WebSocket device server
├── rj_input.py            # Input handler
├── install_raspyjack.sh   # Installer
├── web/                   # WebUI frontend
├── payloads/
│   ├── _display_helper.py # ScaledDraw + scaled_font
│   ├── _input_helper.py   # GPIO + WebUI input
│   ├── reconnaissance/    # Nmap, Shodan, OSINT, AP/client stats, flock detection, Norse recon suite, pwnagotchi
│   ├── wifi/              # Deauth, evil twin, CIW Zeroclick (SSID injection), beacon flood, BLE spam, pwnagotchi
│   ├── network/           # ARP MITM, DNS spoof, handshake hunter with auto-upload, WPA cracking
│   ├── credentials/       # Responder, credential capture, hash harvesting
│   ├── bluetooth/         # Scanner, spam, beacon flood, MITM, replay, audio inject, DoS
│   ├── usb/               # DuckyScript generator, USB attacks
│   ├── exfiltration/      # HTTP, DNS, BLE, Discord, SMB, FTP, USB, Dropbox
│   ├── evasion/           # Evasion techniques
│   ├── remote_access/     # Reverse shell, Discord C2, HTTPS stealth shell
│   ├── ai/                # Offline voice journal, speech-to-text, object/bird detection
│   ├── evil_portal/       # Captive portal with 84 templates, whitelist, SSID editor, credential capture
│   ├── dead_drop/         # WiFi file sharing with dashboard
│   ├── utilities/         # Weather, IRC, morse, translator, video player, interface manager, system monitor
│   ├── hardware/          # Hardware interaction payloads
│   ├── games/             # 25 games including Pac-Man, Tetris, Tron, LLM adventure, labyrinth
│   └── examples/          # Payload templates
├── loot/                  # Captured data
├── config/                # Payload configs
├── DNSSpoof/
├── Responder/
└── wifi/                  # WiFi manager
```

---

## 🤝 Contributing

PRs are welcome.

If you submit UI changes, please include:
- short description + screenshots/gifs,
- any changed routes/workflows,
- output of `./scripts/check_webui_js.sh`.

---
## 🎬 Community Content

Videos made by the community about RaspyJack (Thanks to all of you💕):

### Videos

<div align="center">
  
[![](https://img.youtube.com/vi/CkR3xIpTVvI/mqdefault.jpg)](https://www.youtube.com/watch?v=CkR3xIpTVvI)<br>
**RaspyJack Makes the Cardputer Zero INSANE! Flipper One is left in the DUST**<br>
*Talking Sasquach*
  
[![](https://img.youtube.com/vi/i4CnRoA7Mt4/mqdefault.jpg)](https://www.youtube.com/watch?v=i4CnRoA7Mt4)<br>
**RASPYJACK - A Network Swiss Army Toolkit Based on the Raspberry Pi 2W**<br>
*Zeek*

[![](https://img.youtube.com/vi/tnyolkq7x8Y/mqdefault.jpg)](https://www.youtube.com/watch?v=tnyolkq7x8Y)<br>
**Raspyjack - Small Offensive Network Toolkit for Raspberry Pi**<br>
*HackedExistence*

[![](https://img.youtube.com/vi/YacMgTcv3wY/mqdefault.jpg)](https://www.youtube.com/watch?v=YacMgTcv3wY)<br>
**Raspyjack DIY Pentesting - Full Guide**<br>
*Valleytech Custom Solutions*

[![](https://img.youtube.com/vi/lhS0trmBAAU/mqdefault.jpg)](https://youtu.be/lhS0trmBAAU?t=388)<br>
**Linux in your palm / CardputerZero prototype sneak peek**<br>
*Sn0ren*

[![](https://img.youtube.com/vi/GJaftS1josM/mqdefault.jpg)](https://www.youtube.com/watch?v=GJaftS1josM)<br>
**Meet The RaspyJack, WiFi 5 GHz And Ethernet!**<br>
*Adventures of Illya*

[![](https://img.youtube.com/vi/tMegqVVEbhE/mqdefault.jpg)](https://www.youtube.com/watch?v=tMegqVVEbhE)<br>
**How to Auto Update Your RaspyJack + 135 Brand New Payloads**<br>
*UAgain Shadow*

[![](https://img.youtube.com/vi/DtClLoVjn5o/mqdefault.jpg)](https://www.youtube.com/watch?v=DtClLoVjn5o)<br>
**Raspyjack WebUI Payload Upload SUPER EASY**<br>
*UAgain Shadow*

[![](https://img.youtube.com/vi/JVVah3QnvH4/mqdefault.jpg)](https://www.youtube.com/watch?v=JVVah3QnvH4)<br>
**RaspyJack Just Got a MASSIVE Update... 135 NEW Payloads?!**<br>
*UAgain Shadow*

[![](https://img.youtube.com/vi/WHJHB-T4IsI/mqdefault.jpg)](https://www.youtube.com/watch?v=WHJHB-T4IsI)<br>
**How to Build a RaspyJack - Complete Guide Pi Zero 2W Setup**<br>
*UAgain Shadow*

[![](https://img.youtube.com/vi/ebhYca-BVCo/mqdefault.jpg)](https://www.youtube.com/watch?v=ebhYca-BVCo)<br>
**The M5Stack Cardputer Zero is INSANE For Pentesting**<br>
*Valleytech Custom Solutions*

[![](https://img.youtube.com/vi/BHkWpldi5hs/mqdefault.jpg)](https://www.youtube.com/watch?v=BHkWpldi5hs)<br>
**This $22 Adapter Unlocks Hidden Potential in Your RaspyJack**<br>
*Anubis Darkwatch (The Anubis Project)*

[![](https://img.youtube.com/vi/dv1O_OE2_M4/mqdefault.jpg)](https://www.youtube.com/watch?v=dv1O_OE2_M4)<br>
**RaspyJack - A Full Featured Network Testing Multi-tool**<br>
*Anubis Darkwatch (The Anubis Project)*

[![](https://img.youtube.com/vi/Puj0P42V0yI/mqdefault.jpg)](https://www.youtube.com/watch?v=Puj0P42V0yI)<br>
**RaspyJack project - Watch as I build!**<br>
*Hackazillarex*

[![](https://img.youtube.com/vi/YRK4447BMrs/mqdefault.jpg)](https://www.youtube.com/watch?v=YRK4447BMrs)<br>
**RaspyJack offensive tool kit.** - *m0usem0use*

</div>

### Shorts

<div align="center">

[![](https://img.youtube.com/vi/ApOcld565kM/mqdefault.jpg)](https://www.youtube.com/shorts/ApOcld565kM)<br>
**Best Linux Pentesting Tool 2026** - *Valleytech Custom Solutions*

[![](https://img.youtube.com/vi/knZrws2JcLQ/mqdefault.jpg)](https://www.youtube.com/shorts/knZrws2JcLQ)<br>
**Raspyjack Pentest Tool** - *Valleytech Custom Solutions*

[![](https://img.youtube.com/vi/p8x7pUi0JKE/mqdefault.jpg)](https://www.youtube.com/shorts/p8x7pUi0JKE)<br>
**Raspyjack Wardriving** - *Valleytech Custom Solutions*

[![](https://img.youtube.com/vi/4Ab6uLjFpXo/mqdefault.jpg)](https://www.youtube.com/shorts/4Ab6uLjFpXo)<br>
**Wardriving 2 - Full Build Vid Available Now** - *Valleytech Custom Solutions*

[![](https://img.youtube.com/vi/Ye6zDHK9Diw/mqdefault.jpg)](https://www.youtube.com/shorts/Ye6zDHK9Diw)<br>
**My Raspyjack Build** - *Valleytech Custom Solutions*

[![](https://img.youtube.com/vi/QMbCb2RfNRI/mqdefault.jpg)](https://www.youtube.com/shorts/QMbCb2RfNRI)<br>
**RaspyJack X305 & X306** - *Valleytech Custom Solutions*

[![](https://img.youtube.com/vi/yfecCug97tc/mqdefault.jpg)](https://www.youtube.com/shorts/yfecCug97tc)<br>
**RaspyJack Cardputer Zero** - *Valleytech Custom Solutions*

[![](https://img.youtube.com/vi/7O4izk9IfPA/mqdefault.jpg)](https://www.youtube.com/shorts/7O4izk9IfPA)<br>
**M5stack Cardputer Zero** - *Valleytech Custom Solutions*

[![](https://img.youtube.com/vi/9VvDdgp-e7c/mqdefault.jpg)](https://www.youtube.com/shorts/9VvDdgp-e7c)<br>
**Raspy Jack Is Flashed - WebUI feature!** - *Valleytech Custom Solutions*

[![](https://img.youtube.com/vi/__QNkm_jSWM/mqdefault.jpg)](https://www.youtube.com/shorts/__QNkm_jSWM)<br>
**Major Raspyjack Update** - *Valleytech Custom Solutions*

[![](https://img.youtube.com/vi/kXTqybQdVMM/mqdefault.jpg)](https://www.youtube.com/shorts/kXTqybQdVMM)<br>
**How to Auto Update Your RaspyJack + 135 Payloads** - *UAgain Shadow*

[![](https://img.youtube.com/vi/iT5EMMX8VBE/mqdefault.jpg)](https://www.youtube.com/shorts/iT5EMMX8VBE)<br>
**RaspyJack CCTV Viewer** - *Valleytech Custom Solutions*

[![](https://img.youtube.com/vi/nIggdr4mOb4/mqdefault.jpg)](https://www.youtube.com/shorts/nIggdr4mOb4)<br>
**RaspyJack MAJOR Update!** - *Valleytech Custom Solutions*

</div>

---

> 📹 Made a video about RaspyJack? Open an issue or PR to get featured here!

---

## 🙏 Acknowledgements

- [@dagnazty](https://github.com/dagnazty)
- [@Hosseios](https://github.com/Hosseios)
- [@m0usem0use](https://github.com/m0usem0use)

---

## 🔎 Keywords

RaspyJack is a portable penetration testing and red-team toolkit for the **Raspberry Pi** and the **M5Stack CardputerZero**. If you found this searching for a CardputerZero pentest tool, a Pi Zero 2 W hacking handheld, or a Flipper Zero / Hak5 alternative, you are in the right place.

<sub>Raspberry Pi pentest, CardputerZero, M5Stack Cardputer Zero, Pi Zero 2 W, handheld hacking tool, portable pentest device, red team toolkit, offensive security, WiFi deauth, evil twin, evil portal, captive portal, wardriving, handshake capture, Responder, ARP MITM, DNS spoofing, NFC RFID, Sub-GHz CC1101, SDR RTL-SDR, Bluetooth BLE, Nmap, reverse shell, DuckyScript, payload launcher, WebUI, Kali-style handheld, Flipper Zero alternative, Hak5 alternative, Sharkjack, Bash Bunny alternative, cybersecurity, ethical hacking, CTF.</sub>

---

<div align="center">
  Build responsibly. Test ethically. 🧌
</div>
