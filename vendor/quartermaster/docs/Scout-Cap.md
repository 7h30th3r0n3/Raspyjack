# PINGEQUA Scout Cap on CardputerZero

**Quartermaster's Scout profile is exclusive to the CardputerZero image.** The Waveshare DIY images, R36Max and other hosts do not offer Scout installation or use; their standard ESP32-C3, C5, C6 and S3 nodes remain available. A Scout identified on another host is excluded from scanning and flashing, rather than being offered a generic image. The Pi and R36Max packages omit the Scout firmware assets.

The [PINGEQUA Scout Cap](https://www.pingequa.com/products/cardputer-adv-scout-cap) combines an ESP32-C5
with a GNSS receiver. PINGEQUA specifies the board for Cardputer ADV. Quartermaster's CardputerZero adaptation
is experimental. **Scout Cap** is the product covered here. PINGEQUA's Scout Lite is a separate Flipper Zero accessory.

Quartermaster 1.5.6 adds a factory-firmware connection check under **Node > My nodes > Scout Cap** on a
separately prepared CardputerZero. Installing the application alone does not prepare that GPIO connection.
The following table describes the available paths and their acceptance status.

| Connection and firmware | Available in Quartermaster | Hardware acceptance |
| --- | --- | --- |
| Seated cap, existing host GPS setup | GPS status and positions through the host GPS reader | GPS lock retained during a factory C5 identification check |
| Seated cap, Pingequa `1.1.0`, prepared GPIO UART | Explicit C5 identity check and host GPS status | Verified on one CardputerZero with a one-boot host configuration |
| Seated cap, Pingequa firmware | Factory Wi-Fi records, scanning-node operation and ESP-NOW hub operation over GPIO | Not implemented |
| Detached cap, Pingequa firmware, USB | Explicit firmware and hardware information check | Factory `1.1.0` identified through native USB |
| Detached cap, Quartermaster Scout node firmware, USB | Experimental scanner and cluster-hub software profile | Earlier Scout image writes and restarts checked; current `1.3.1-scout.1` image and remote-node traffic still need physical acceptance |
| Top-connector firmware flashing | No GPIO flashing path | Not implemented |

The GPIO identification trial retained GPS lock and normal display and controls. This establishes the short
factory identification exchange. It does not establish sustained radio-data reception or hub operation.
The application version and Scout node firmware version are separate.

## Board, firmware and credits

- [PINGEQUA Scout Cap product page](https://www.pingequa.com/products/cardputer-adv-scout-cap) provides the board specifications, connector map and purchase information.
- [PINGEQUA Scout firmware source and releases](https://github.com/pingequalab/scout-cap-firmware) provide the factory firmware and checksums.
- [PINGEQUA's official Scout web flasher](https://flash.pingequa.com/devices/scout-cap) provides factory updates and recovery.

Credit to **PINGEQUA Lab** for the Scout Cap hardware and its board-specific factory firmware work.
The factory firmware builds on **7h30th3r0n3's Evil-M5Project ESP32-C5 companion firmware**, with contributions
credited to both authors under the [upstream MIT license](https://github.com/pingequalab/scout-cap-firmware/blob/main/LICENSE).
Quartermaster's experimental CardputerZero integration and its separate Scout node image are maintained in
this repository. These credits describe the components' origins and do not imply vendor endorsement of the adaptation.

## Before connecting

**Power off the host and detach Scout Cap before connecting the cap's USB-C port. Keep its USB socket unplugged
while it is seated.** PINGEQUA requires this power arrangement in its
[flashing instructions](https://flash.pingequa.com/devices/scout-cap).

Keep a GPS source and baud rate that already work. The Scout status pages use Quartermaster's existing GPS
reader and leave its settings in place. For a seated check, open **Hardware** and wait for a fresh GPS fix
outdoors before checking the C5. A GPS fix alone does not establish a C5 connection.

## Check the Scout without reflashing

On a CardputerZero with the prepared GPIO connection, open **Node > My nodes > Scout Cap**.
The **Factory GPIO** entry opens the top-connector details, including the C5 link, factory firmware and host GPS.
It starts at **Check**; after a successful check, **Last verified** describes the result from this app session.
The row represents a prepared host connection. Use **Check** to verify the attached board.
Opening the list or its details does not query or flash the board.
The Scout shortcut and **Settings > Scout Cap status** lead to this entry when it is available;
the separate detached USB check remains accessible.
Factory `1.1.0` identity has been checked through detached native USB and the separately prepared top connector.

### Seated top-connector check

1. Keep the Scout seated with its USB socket unplugged. Stop and save any active wardrive, then leave Recon.
2. Open **Node > My nodes > Scout Cap**. The entry is labeled **Factory GPIO**.
3. Press **OK** to run **Check**. The check takes a few seconds and leaves GPS running.
4. Look for **C5 link — Verified at last check**, **Firmware — Pingequa 1.1.0**, and **Host GPS — Locked**.
   GPS may still say **Acquiring** until it obtains a fix.
5. Press **Esc** to return to My nodes. The row now says **Last verified**. This describes the check during
   the current app session. Press **OK** in the details again to check a newly connected or restarted board.

If the Scout entry is absent, review the [host-setup prerequisite](#factory-firmware-identification-over-gpio).
A normal reboot ends a one-boot trial. The factory GPIO row can then disappear until the host connection is
prepared again. Installing Quartermaster or flashing a different C5 image does not enable the host UART.

The following examples show the list and details after a successful check. Their values are rendered sample data.

<p>
  <img src="screens/nodes-scout-verified.png" width="320" alt="My nodes lists Scout Cap as Factory GPIO with Last verified status">
  <img src="screens/scout-gpio-verified.png" width="320" alt="Scout Cap details show the last C5 check, Pingequa firmware version and host GPS status">
</p>

The C5 and GPS use separate contacts on the top connector. The independent status rows help distinguish a
GPS fix from a successful C5 identity check. The separate Quartermaster Scout node image currently uses the
cap's own USB socket for C5 data. See [PINGEQUA's connector map](https://www.pingequa.com/products/cardputer-adv-scout-cap)
and [M5Stack's CardputerZero expansion interface](https://docs.m5stack.com/en/CardputerZero).

### Detached USB check

1. Stop any wardrive or Recon. Power off the CardputerZero and detach the Scout before connecting its USB cable.
2. Connect the detached Scout's USB socket to a CardputerZero USB host port, then start Quartermaster.
3. Open **Node > My nodes** and press **U** for **Scout USB**. Select the Scout's native USB port. Many ESP32 devices
   use the same USB ID. If you cannot tell them apart, connect only the Scout for this check.
4. For an unidentified board, verify that the selected Scout is detached and powered only over USB.
   Choose **Check** and press **OK**. The default is **Cancel**.
5. Read the reported version. A factory Scout can also report its hardware revision, UART state, uptime and
   free memory. Press **OK** to return to the list or **Esc** to leave.

A Scout already running Quartermaster is identified from its existing USB node connection without sending
factory queries. For a selected unknown port, the check requests only `PING`, `IDENT` and, after identification,
`INFO`. A missing or inconsistent identity stops the check. If the port is busy, wait for the other operation
to finish and select the port again. A failed check alone is no reason to flash the board.

This check does not request a reset, flash, configure or pair the Scout. This USB page cannot import radio
observations, create a node link or test the top connector.
Power everything off and disconnect Scout USB before reseating it for GPS use. Leave the working GPS
configuration unchanged.

The manufacturer's [Scout firmware repository](https://github.com/pingequalab/scout-cap-firmware) and
[official Scout web flasher](https://flash.pingequa.com/devices/scout-cap) document its factory firmware and recovery.
Flashing is a separate operation. You can skip it for this check.

## Install the experimental Quartermaster USB node image

Use this path when testing Quartermaster's separate node firmware over USB. First installation replaces the
factory C5 firmware and settings. Factory-firmware identification and seated GPS use do not require this step.
The bundled Scout node image is `1.3.1-scout.1`; physical acceptance of this exact image remains open.

1. Power off the CardputerZero, disconnect its power, remove the Scout from the top connector and connect only the Scout's C5 USB socket to the flashing host. Keep it detached throughout USB flashing and USB node operation.
2. In Quartermaster 1.5.6, open **Node > Flash a node**, choose the Scout's native USB serial port, then select **Scout Cap / Pro C5**. This label identifies the Scout-specific image.
3. The flasher checks the ROM-reported chip. The Scout profile requires an ESP32-C5 and native USB; selecting it cannot override a different detected chip. GPS-marked ports are refused before flashing. Failure screens identify the stage and reason.
4. After writing and verifying, let the board restart. The native-USB C5 path uses a full-system watchdog reset. If the flasher says it is verified but the node still does not appear, keep it detached from the CardputerZero, unplug its USB for five seconds, and reconnect. Add it under **Node > My nodes**. It should identify as **Scout Cap**, with the node firmware version from the selected Scout image.
5. For USB node communication, keep the Scout detached and attach its C5 USB socket to a CardputerZero USB host port. Use a separate GPS source for this detached arrangement. To reseat the Scout for its existing GPS connection, power everything off and unplug the Scout USB cable first.
6. The top connector alone is not an implemented C5 programming or node-data route in this candidate. Keep the GPS configuration that already works when reseated; check Hardware for a fresh fix and verify logged positions before relying on it.

An unknown USB port cannot distinguish a blank Scout from another native USB C5. Select the Scout profile explicitly for its first install. Once identified as a Scout, updates use its separate image automatically. The generic web flasher continues to offer the standard node images; it is not a Scout installer.

If the Scout already runs generic Quartermaster C5 firmware, select it in **Flash a node**, choose **First install**,
then choose **Scout Cap / Pro C5** and confirm the erase. This deliberately replaces its firmware and settings.
Ordinary **Update** keeps the existing profile and settings. Once the node identifies as Scout, its app flashing
flow retains the Scout profile, including when USB discovery finishes after the port list was opened.

During the bench tests, an ordinary RTS reset left the C5 answering its ROM download protocol rather than
starting the application. Espressif's supported watchdog reset restored application greetings without another
firmware write or a physical replug. Its [C5 reset documentation](https://docs.espressif.com/projects/esptool/en/latest/esp32c5/esptool/advanced-options.html)
explains why USB Serial/JTAG core resets can retain download mode. The app applies this reset only to a native-USB
C5 after its chip and security checks; other chips and serial bridges keep their existing reset paths.

## Top-connector transport status

The [manufacturer's pin table](https://www.pingequa.com/products/cardputer-adv-scout-cap) places the C5 UART1 TX (GPIO7) on EXT contact 5 and RX (GPIO6) on EXT contact 13, at 115200 baud. GPS uses separate EXT contacts 12 and 14. On CardputerZero the C5 contacts lead to host GPIO22 and GPIO7, not its usual GPIO14/15 UART. Selecting **Stamp C5 node** therefore does not provide the Scout connection and can take the working GPS UART away.

### Factory firmware identification over GPIO

The **Node > My nodes > Scout Cap** status page can identify original Pingequa `1.1.0` firmware
through a separately prepared `/dev/ttyRFU0` connection. Choose **Check** explicitly. A successful result
shows the factory version and a verified top-GPIO connection; it does not add a scanning node or pair a hub.
The page also reads Quartermaster's existing GPS status without reopening or reconfiguring its GPS port.
The factory entry is kept separate from saved scanner nodes, channel assignments and hub counts.
Ordinary USB and wireless nodes keep their existing controls.

The hardware trial used Raspberry Pi's firmware UART driver with host TX on BCM7 and RX on BCM22.
The unused SPI CS1 connection was reserved for that UART; the display retained CS0. GPS remained on BCM14/15.
The tested host was a Raspberry Pi Compute Module 0 Rev 1.0 running kernel `6.18.39+rpt-rpi-v8`.
The original normal boot configuration was retained, with the trial settings applied for one boot only.
Installing this application does not install an overlay, alter boot configuration, switch top-port routing,
or turn on top-port power. **Scout GPIO link is not configured.** means the separate host setup is absent or does not match the checked profile.
The optional [GPIO identification trial](Scout-GPIO-Trial.md) documents setup, the supported host profile and
rollback using a source-only helper. The helper refuses incompatible or customized boot configurations and
creates a one-boot trial. It is not installed or run by the Quartermaster package. Different kernels and
vendor overlays require their own display, pin-ownership and clock validation before this UART profile can be enabled.

The check sends one short `PING` and then `QUIET`, verifies the factory replies, and closes the connection.
It requires the expected UART driver and GPIO mapping, an intact display connection, the checked GPS clock,
and an already powered cap. It never uses the GPS UART or changes the Scout's firmware or saved preferences.
The response parser accounts for the single trailing byte observed when this factory version releases TX.

Full factory node data requires further transport work. The current Raspberry Pi driver has a fixed
32-slot receive ring and polls it every 50 ms. The short PONG fits, while longer replies can overflow at
115200 baud. A larger Python buffer does not resolve that limit. See the
[Raspberry Pi UART driver](https://github.com/raspberrypi/linux/blob/rpi-6.18.y/drivers/tty/serial/rpi-fw-uart.c)
and its [original implementation discussion](https://github.com/raspberrypi/linux/pull/6502).

Quartermaster's separate Scout node image still uses native USB and leaves this application UART disabled.
GPIO flashing is not implemented. The C5 ROM download UART is a different interface; a working factory
application UART does not provide initial or recovery flashing.

## Test the experimental USB cluster hub

These steps apply to Quartermaster's node firmware over detached USB. A physical Scout cluster with remote
nodes still needs acceptance testing. The factory GPIO identification check does not provide ESP-NOW pairing
or a Quartermaster hub connection.

1. Add the USB-connected Scout in **Node > My nodes** and select it.
2. Turn **Hub for wireless nodes** on. Quartermaster keeps the chosen hub and pairing key in its existing node settings. It does not replace a different hub merely because the Scout was plugged in.
3. Use **Add a wireless node** and the existing pairing flow. Supported Quartermaster remote nodes request pairing by holding their own BOOT button for two seconds. The Scout's own GPIO button is disabled by this profile.
4. Start a short wardrive and confirm that remote-node sightings reach the log with the host's GPS position. Check reconnection after unplugging and reconnecting the hub.

A hub dedicates its radio to relaying the cluster; it does not also scan Wi-Fi. The other USB adapters and remote scanning nodes keep doing the scanning. Quartermaster supports one hub, up to 17 wireless nodes and up to 20 nodes overall. Changing hubs can require pairing the remote nodes again; the existing confirmation explains this.

## Per-node Wi-Fi bands

For a scanning node, **Node > My nodes > select node > Wi-Fi bands** offers **All supported**, **2.4 GHz only**, and, for a C5 that reports 5 GHz capability, **5 GHz only**. The choice is saved for that node and applied when channel assignments are recalculated. It is also limited by the wardrive's global band setting and the selected country.

ESP32-C3, C6 and S3 nodes remain limited to 2.4 GHz. ESP32-C5 does not provide 6 GHz scanning. Existing nodes default to all their supported bands. A C5 restricted to 5 GHz leaves 2.4 GHz coverage to other radios; with no other 2.4 GHz radio, that choice deliberately gives up that coverage. Wireless C5 nodes still use the cluster's 2.4 GHz transport channel to deliver observations even when their scan assignment is 5 GHz only.

## Firmware profile and build

The Scout application uses native USB Serial/JTAG. It does not initialize UART0, the Stamp-C5 GPIO UART, LED output pins or the GPIO button. It ignores saved LED pin choices and does not automatically become a wireless node when the USB host is absent. USB scanning and the existing USB hub protocol remain available.

This application restriction does not change the chip's ROM boot behavior or eFuses. It is not evidence of board-level electrical isolation. GPIO-only flashing and automatic boot/reset through the top connector remain unimplemented. Simultaneous USB and top-connector power is prohibited by the manufacturer.

From an activated ESP-IDF 5.5 environment:

```sh
cd firmware/quartermaster-node
sh build-scout.sh
```

The Scout candidate was compiled with ESP-IDF 5.5.5, matching its earlier firmware's SDK. Standard node firmware
`1.3.1` retains its separate ESP-IDF 5.5.6 build. The Scout script uses a separate `build-scout-c5` directory and
packages only into `quartermaster/assets/node/scout/` by default. An optional output directory, such as
`sh build-scout.sh ../../build/scout-node`, keeps a review build outside the bundled assets. Its manifest carries
the Scout profile and native-USB transport. Packaging rejects mixing Scout and standard builds; the four-chip
images and generic web flasher continue to use the standard profile.

The firmware workflow has a separate Scout build job. Its compiled-object check refuses application UART/GPIO
setup in the entry point and USB transport, requires native USB input/output, and checks that the application
and bootloader UART consoles are disabled. These checks protect the software profile; they do not establish
electrical isolation of the physical PCB.

The outstanding physical checks for this experimental image are a complete write and restart, GPS lock and
positions after reseating, hub pairing and reconnection, 5 GHz-only scan assignments, and coexistence with
external Wi-Fi adapters on the actual board. Earlier `1.3.0-scout` images completed USB writes and restarts,
but those results do not verify the current image or network-discovery performance.

Scout node firmware `1.3.1-scout.1` corrects the C5 node ID reported to Quartermaster. Update the host application
first. A verified native-USB **Update** can keep the saved node settings under the corrected ID. After an external
flash, **My nodes > Identity changed** offers an explicit **Use saved node settings?** check showing the saved
name, old and new IDs, and current USB port. Ambiguous matches and failed saves keep the original settings.
See [Node identity corrections](guide/nodes.md#node-identity-corrections-in-rc4).
The correction leaves the radio's actual address, hub key and peer records unchanged; it does not add GPIO
flashing or change the requirement to detach Scout before using its USB connector.
