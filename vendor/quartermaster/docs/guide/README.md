# Quartermaster user guide

This guide covers Quartermaster 1.5.13 on the M5Stack CardputerZero and the shared application features. The update reduces long-drive memory retention and display stalls, keeps final summary counts with their original visits, and corrects aircraft upload requests and receipts. [Controlled channel assignments](channel-priority.md) cover every eligible band while internal Wi-Fi continues scanning independently, with its overlap reported separately. Popular choices add a learned 5 GHz revisit focus and bounded optional monitor dwell. [Wi-Fi availability](six-ghz.md) explains the OS country and Linux band limits without changing them.

Saved preferences, including Monitor On/Off, are preserved; Auto and Monitor Off remain the defaults for a new installation. Long-drive hardware acceptance is still required. Interface translations and the native HackRF receiver retain their separate acceptance limits. The [HackRF host-tools guide](hackrf-host-tools.md) covers One and Pro setup. The [Scout GPIO guide](../Scout-GPIO-Flow.md) covers the existing FLOW2 path. The separate [Pingequa Companion path](../Scout-Companion.md) includes Python SYNC-2W v4 support and source for an explicitly built, verified native worker; migration remains experimental and explicit.

Its screenshots use rendered sample data. The installation pages link to the platform-specific downloads.
CardputerZero and Waveshare DIY have separate packages and downloads. The DIY images remain marked
**Pre-release** while physical image acceptance continues. Scout Cap support is experimental and specific to CardputerZero.

The AppStore and the one command install stable CardputerZero builds. Store publication can take time after a GitHub release. Check **Settings > About** for your installed version and the [changelog](../../CHANGELOG.md) for its features. About is the last line of **Settings**. In versions before 1.4.0 it is a tile on the menu.

There is also a DIY version of Quartermaster, for a Raspberry Pi with a Waveshare LCD HAT. It has the same screens and nearly the same settings, with other controls. This guide is written for the CardputerZero. Where the DIY version works differently, the page ends with a section called **On a DIY Raspberry Pi**. The [DIY guide](../diy.md) explains how to build and install the DIY version, its controls and what is different. To tell the two versions apart, see [The CardputerZero version and the DIY version](#the-cardputerzero-version-and-the-diy-version) below.

A few words used everywhere in this guide:

- **Wardrive:** a drive (or walk) where Quartermaster records the Wi-Fi networks and Bluetooth devices it hears, with their GPS positions.
- **Adapter:** a Wi-Fi radio. The Cardputer has one built in. You can plug in more on USB.
- **Log:** the file a wardrive makes. Upload sites such as WiGLE read it.
- **GPS fix:** the moment your GPS knows where you are. Uploadable WiGLE rows require a usable fix. Optional [local recording](local-recordings.md) can preserve unlocated observations separately.

## Start here

1. [Install and update](install.md)
2. [First start and the GPS](first-start.md)
3. [The wardrive screen and keys](wardrive.md)

## Everything else

- [Settings](settings.md): every setting, what it does and its default, and the four themes.
- [Languages](languages.md): separate packs, regional Chinese variants, text rendering, English fallback and translation review.
- [Wi-Fi adapters](wifi-adapters.md): which ones work, 6 GHz, "driver CD" adapters and firmware.
- [6 GHz availability on Linux](six-ghz.md): OS Wi-Fi country, enabled and disabled channels, driver limits and DIY setup.
- [Power and USB hubs](power.md): how much power radios need, signs of trouble, Power guard.
- [Valleytech top-port USB board](top-port-usb.md): wiring, the 10 µF capacitor and how Quartermaster enables the extra socket.
- [CardConverter V2 integration](cardconverter-v2.md): C5 Flipper adapter work, the UART routing review and planned acceptance checks.
- [BabelFin comparison and bench checks](babelfin.md): matching 18-pin routes, different auxiliary sockets and read-only host diagnostics.
- [PALPack USB scanner and GPIO GPS](palpack.md): CardputerZero-only draft settings, wiring review and bench acceptance.
- [Getting the most networks](more-networks.md): what helps, what does not, and how to compare two drives.
- [Channel priority and radio coordination](channel-priority.md): optional learned-channel revisits, full sweeps, coverage tradeoffs and how to return to Auto.
- [Drive performance and diagnostics](performance.md): monitor Off/On controls, measurements and support export.
- [Recording durability and recovery](recording-recovery.md): recording protections for interrupted saves and large log details.
- [Local recordings without GPS](local-recordings.md): opt-in summaries and observation rows, missing-position handling and local file controls.
- [Deep scan and the radio helper](deep-scan.md)
- [Drive Alerts and Recon](alerts.md): warnings about cameras, trackers and more.
- [Detection sources and confidence](detection-review.md): reviewed signatures, attribution and the limits of vendor evidence.
- [Nodes](nodes.md): extra ESP32-C5, C3, C6 and S3 scanners, plugged in or wireless.
- [PINGEQUA Scout Cap](../Scout-Cap.md): board and firmware links, factory connection checks, experimental USB nodes, GPIO trial setup and acceptance limits.
- [Pingequa Companion integration](../Scout-Companion.md): the separate opt-in GPIO transport, native hub controls, firmware-family boundaries and remaining observation-timing and hardware checks. Existing Scout installations remain on their working profile.
- [Scout GPIO identification trial](../Scout-GPIO-Trial.md): optional one-boot setup and rollback for the exact tested CardputerZero profile.
- [Biscuit node](biscuit.md): scan 6 GHz for a Biscuit, Biscuit Pro or Biscuit Ultra.
- [JCMK node](jcmk.md): scan 6 GHz for an ESP32 Dual Band Wardriver in Core mode.
- [Aircraft and LoRa mesh](aircraft-and-lora.md): ADS-B, Meshtastic, MeshCore and LoRaWAN.
- [Uploads](uploads.md): WiGLE, WDGWars and Wardrift keys, and the phone setup page.
- [Stats](stats.md): your own numbers and ranks on WiGLE, WDGWars and Wardrift.
- [Files and logs](files.md): where everything is kept.
- [Troubleshooting](troubleshooting.md): every Hardware screen message, and common problems.
- [CardputerZero framebuffer startup on Kali](framebuffer-startup.md): the display buffer correction, diagnostic command and validation limits.
- [Build a DIY Quartermaster](../diy.md): a Raspberry Pi with a Waveshare joystick screen, the same parts as Raspyjack.
- [License and credits](license.md)

## The CardputerZero version and the DIY version

Both versions are Quartermaster, made from the same code. They run on different devices and are installed in different ways, so keep them apart.

| | CardputerZero version | DIY version |
| --- | --- | --- |
| Device | The M5Stack CardputerZero, with its 320×170 screen and its keyboard | A Raspberry Pi Zero W or WH, Zero 2 W or WH, 3B, 3B+ or 4B, with a Waveshare 1.44inch LCD HAT (128×128) or a Waveshare 1.3inch LCD HAT (240×240) |
| Controls | The keys of the Cardputer | The joystick and the buttons **K1**, **K2** and **K3** on the HAT, or a USB keyboard |
| How to install | From the CardputerZero AppStore (share code **WARD**), or with the one command in [Install and update](install.md) | With a ready SD card image for your HAT, or with the Pi package. See [Install and update](install.md#on-a-diy-raspberry-pi). |
| Package | `quartermaster`, downloaded as `quartermaster.deb` | `quartermaster-pi`, downloaded as `quartermaster-pi_1.5.13_all.deb` |
| Releases on GitHub | Stable tags start with `v`. The newest stable build has GitHub's **Latest** badge. Previews are marked **Pre-release**. | Their tags start with `pi-v`, such as [pi-v1.5.13](https://github.com/valleytechsolutions/Quartermaster/releases/tag/pi-v1.5.13), and their names end in "for Raspberry Pi". They never have the **Latest** badge. |
| Cap LoRa-1262 (Meshtastic, MeshCore and LoRaWAN) and a Grove GPS | Yes | No |
| The **About** screen says | "for the CardputerZero" | "Raspberry Pi DIY" |

On the Pi, you move with the joystick. Press the joystick or **K1** for **OK**. **K2** goes back, like **Esc**. Tap **K3** for Home. Hold **K3** for 0.6 seconds to open a list of the actions of the screen you are on, which the CardputerZero has on letter keys. [The wardrive screen and keys](wardrive.md#on-a-diy-raspberry-pi) lists every key of the Pi.

Where a page says "the Cardputer", the same goes for your Pi, unless the page's section **On a DIY Raspberry Pi** says otherwise.

This is the DIY menu on both HATs. The 1.44inch HAT is drawn at twice its size.

| Waveshare 1.44inch LCD HAT | Waveshare 1.3inch LCD HAT |
| --- | --- |
| <img src="../screens/diy/128/menu.png" width="256" alt="The DIY menu on the 1.44inch HAT: a list that starts with Wardrive, Recon, Logs and Radio"> | <img src="../screens/diy/240/menu.png" width="240" alt="The DIY menu on the 1.3inch HAT: a list that starts with Wardrive, Recon, Logs, Radio and Hardware"> |

## Good to know

- Quartermaster only listens and scans. It never joins a network by itself and never pairs with a Bluetooth device. It sends only what you ask for: a public LoRa message that you type yourself, after you turn that on, and joining the network you choose in **Settings > Home Wi-Fi**, with the built-in Wi-Fi and never during a wardrive.
- Record only what is legal where you are, and follow the rules of the sites you upload to.
- Every screen shows its own keys along the bottom. When in doubt, look there.
