# Nodes

[Back to the guide](README.md)

A **node** is a small ESP32 board running the Quartermaster Node firmware. In its **Scanner** role, it scans Wi-Fi (and Bluetooth if you ask) beside your adapters. Quartermaster shares eligible channels between supported scanner nodes. An ESP32-C5 scans 2.4 and 5 GHz. An ESP32-C3, C6 or S3 scans 2.4 GHz only. No supported ESP32 node scans 6 GHz. Country limits, advertised capabilities and saved band choices still restrict each assignment. A **Hub** forwards observations from wireless nodes and does not scan itself. Nodes have no GPS and keep no logs: Quartermaster adds its own position and writes the log.

Native node status uses the same ESP32 band limits as channel planning: only a recognized C5 board can show advertised 5 GHz support. Unknown board names cannot acquire C5 capabilities from the display or LED defaults. Existing C3, C6 and S3 profiles and flasher targets remain available. External Linux receivers in the [Biscuit](biscuit.md) and [JCMK](jcmk.md) modes retain their separate 6 GHz support when their radio supports it.

You can use up to **20 nodes** in all, in any mix of chips: up to **8 on USB**, and up to **17 wireless nodes** through one hub.

Everything about nodes is in the **Node** menu: press **N** on the menu, or open **Node**, the last tile. **My nodes** lists your nodes and new ones to add, and **Flash a node** puts the firmware on a board. The same menu has the two modes in which Quartermaster is itself a 6 GHz node: [Biscuit node](biscuit.md) and [JCMK node](jcmk.md). In versions before 1.4.10, **Nodes** and **Flash a node** are in **Settings**.

<p align="center">
  <img src="../screens/node-menu.png" width="320" alt="The Node menu: My nodes, Flash a node, Biscuit node and JCMK node">
</p>

## Quick start: flash, add, see

1. Stop any wardrive or Recon, and plug the board in.
2. Open **Node > Flash a node**, pick the board and press **OK**. It takes about a minute.
3. When it is done, the board starts again as a node. As soon as it is back, the screen says **Done. It is back as a node** with its name. Press **OK** to add it.
4. **My nodes** opens with your new node chosen. It says **Ready**, and **Scanning** while a wardrive or Recon runs.

A board that already runs the node firmware needs no flashing: Quartermaster says **New node found** when you plug it in. Open **Node > My nodes** and press **OK** on it. With no nodes yet, **OK** on **My nodes** opens **Flash a node**.

<p align="center">
  <img src="../screens/flashed.png" width="320" alt="Flashing done: the board is back as a node, and OK adds it">
  <img src="../screens/nodes.png" width="320" alt="My nodes: a new node to add, and a node that scans">
</p>

## Supported boards

- **Seeed XIAO ESP32-C5**
- **Espressif ESP32-C5-DevKitC-1**, with a chip of revision v1.0 or later. Early boards carry a v0.1 sample chip, which cannot run the node firmware.
- **M5Stack Stamp-C5**
- **Seeed XIAO ESP32-C3**
- **Espressif ESP32-C3-DevKitM-1**
- **ESP32-C3 Super Mini**
- **Seeed XIAO ESP32-C6**
- **Espressif ESP32-C6-DevKitC-1**
- **Seeed XIAO ESP32-S3**
- **Espressif ESP32-S3-DevKitC-1**

Other boards with one of these chips and 4 MB of flash or more may work too. An ESP32-C3 needs a chip of revision v0.3 or later.

## Step 1: put the firmware on the board (flashing)

### From the Cardputer

1. Stop any wardrive or Recon. Flashing restarts the board.
2. Plug the board in.
3. Open **Node > Flash a node** and pick the board. Quartermaster finds out which chip it has and writes that chip's firmware.
   - A board without the node firmware gets **Install**. This erases the board and takes about a minute.
   - A node you already have can choose **Update**, which keeps its settings, or **First install**, which erases it.
4. A progress bar shows how far it is.
5. After the write is verified, Quartermaster waits for the node to start. A board you have not added yet is offered right there: press **OK** to add it, and **My nodes** opens with it chosen. **Esc** leaves it for later. If the automatic reset fails or the board has not appeared after 30 seconds, press RESET with BOOT released or reconnect the board. When it starts, it appears in **My nodes**.

A node whose firmware is older than the one that came with Quartermaster shows **Old firmware**, and **Update firmware** on its own screen in **Node > My nodes**.

### From a computer or an Android phone

The [flasher web page](https://valleytechsolutions.github.io/Quartermaster/flasher/) works in Chrome or Edge on a computer, or Chrome on Android. Safari and every browser on iPhone and iPad cannot flash a board.

1. Plug the board into the computer or phone.
2. Press **First install** for a new board, or **Update, keep settings** for a board that already runs Quartermaster Node.
3. Pick the board in the list.

### By hand

If you use the ESP32 tools yourself, write the merged image of the board's chip at offset 0, for example on an ESP32-C5:

```sh
esptool.py --chip esp32c5 write_flash 0x0 quartermaster-node-1.3.1-esp32c5.bin
```

For an ESP32-C3, C6 or S3, use `esp32c3`, `esp32c6` or `esp32s3` and that chip's image. The images are in [docs/flasher](../flasher/): use the file without `-app` in its name. More details are in [firmware/README.md](../../firmware/README.md).

### If the board does not answer

Put it in download mode and try again:

- **Seeed XIAO boards and the ESP32-C3 Super Mini:** hold BOOT while you plug it in.
- **M5Stack Stamp-C5:** hold G28 to GND while you plug it in.
- **Espressif DevKit boards:** hold BOOT and press RESET.

Messages you may see while flashing:

| Message | What to do |
| --- | --- |
| No ESP32 answered. Hold BOOT, plug the board in again, and retry. | Use download mode, above. |
| This is not an ESP32-C5, C3, C6 or S3. | Use a board with one of these chips. |
| The board answered but would not get ready for flashing. Plug it in again and retry. | Plug it in again and retry. |
| A part of Quartermaster is missing (python3-serial). Reinstall Quartermaster. | Reinstall with `apt` (see [Install](install.md)). |
| The node firmware does not fit on this board. | Use a board with more flash. |
| The flash chip of this board did not answer. | Plug it in again and retry. If it stays, the board may be faulty. |
| The board's port could not be opened. / The board stopped answering. | Plug it in again and retry. |
| Something else is using this board's port. | Plug it in again and retry. |
| This ESP32-... is an early sample (revision ...) and cannot run the node firmware. | This board cannot be a node. |
| This ESP32-... is a newer revision (...) than the node firmware knows. Update Quartermaster. | Update Quartermaster. |
| This board has ... of flash. A node needs 4 MB or more. | Use a board with more flash. |
| This ESP32-... is locked against flashing (secure download mode). | This board cannot be flashed. |
| This ESP32-... uses Secure Boot / flash encryption. | This board cannot use Quartermaster's unsigned, plain node image. No flash write is attempted. |
| The board's security settings could not be checked. Nothing was written. | Reconnect the board and retry; keep its current firmware if its security state remains unreadable. |
| Selected ESP32-..., but found ESP32-.... Nothing was written. | Choose Auto-detect for a generic board, or correct the selected chip. |
| Scout needs its native USB port. GPIO flashing is not supported. | Use the Scout's C5 USB socket with the board detached for first installation. |
| This port belongs to a GPS. Select the ESP32 USB port instead. | Leave the GPS port alone and select the board's C5 USB connection. |
| This node was set up another way. Use a first install, which also clears its settings. | Press **OK** for a first install. |
| Writing the firmware failed. Plug the board in again and retry. / The firmware on the board did not check out after writing. Retry. | Plug it in again and retry. |
| The node firmware that came with Quartermaster is damaged. Reinstall Quartermaster. | Reinstall. |

## Step 2: add the node

If you flashed the board with Quartermaster and pressed **OK** when it was done, it is added already. Otherwise:

1. Plug the board in. Quartermaster says **New node found. Node > My nodes to add it.**
2. Open **Node > My nodes** and press **OK** on the new node.
3. It scans in every wardrive and in Recon from then on.

The first time you open **Node > My nodes**, Quartermaster asks for your country. The country decides which Wi-Fi channels the nodes may use. Until you choose, it uses United States.

If gpsd is installed, plug a node in by its own USB port, not a serial (UART) port, because gpsd may take a serial port for a GPS.

## A node's screen

Press **OK** on a node in **Node > My nodes**:

Choose **Role > Scanner / Hub**. A ready hub's detail screen also offers **Add a wireless node**.
The rendered previews below use sample nodes.

<p align="center">
  <img src="../screens/node-role.png" width="320" alt="Choose Scanner or Hub as the node's role">
  <img src="../screens/node-hub.png" width="320" alt="Ready hub with Add a wireless node on its own detail screen">
</p>

| Row | What it does |
| --- | --- |
| Name | The name shown in lists and on the Hardware screen. |
| Bluetooth | Lets the node scan Bluetooth too. This halves its time for Wi-Fi. |
| Wi-Fi bands | All supported (default), 2.4 GHz only, or 5 GHz only on a capable C5. The country and global wardrive band setting still apply. This row is hidden for the hub. |
| Light | Which light the board has. A node uses no light until you choose one. |
| Identify | Blinks its light for 5 seconds, to tell it from the others. |
| Role | Choose **Scanner** to collect observations or **Hub** to forward wireless nodes. Available for a managed wired node with hub support. A hub does not scan itself. |
| Add a wireless node | Opens pairing through this hub. Appears on its detail screen only when the selected hub is connected and ready. |
| Update firmware | Shows when the node's firmware is older than Quartermaster's, and only while the node is plugged in by USB. A wireless node must be plugged in first. Settings stay. |
| Remove | Quartermaster stops using it. Add it back from My nodes. |

The selected **Role** is a saved setting, separate from the node's current connection and readiness. **Hub role
selected** confirms the choice was saved; it does not confirm a live hub. Wait for the hub to become ready before
pairing. Choosing **Scanner** does not start a scan: a ready scanner collects observations when a wardrive or Recon
starts. Quartermaster asks for confirmation when changing roles would leave wireless nodes without their hub or
require them to be added again.

The Hardware screen shows each node's current state and, for scanners, its assigned channels.
**Nodes** at the right of the wardrive's band counters counts confirmed active scanners
for that drive, including wireless scanners. Saved or disconnected nodes and the relay-only hub do not increase
this count. The hub's own detail screen shows how many wireless nodes are connected through it.

### PINGEQUA Scout Cap

Scout support is exclusive to the **CardputerZero image**. Waveshare DIY, R36Max and other hosts keep the standard
ESP32 node options and do not offer the Scout profile. A known Scout cannot fall back to a standard image there.

Quartermaster 1.5.7 offers two separate Scout firmware choices in **Node > Flash a node**:
**Scout Cap USB** for detached USB node operation, and **Scout Cap GPIO (experimental)** for seated C5 data
through the top connector. Both images are flashed through the Scout's own USB socket while the cap is detached.
Power the CardputerZero fully off before detaching the cap. To use the CardputerZero as the USB flashing host,
power it back on with the cap still detached; a PC is not required.
GPIO-only flashing is not supported.

For seated operation, follow the [first-installation guide](../Scout-GPIO-Flow.md#first-installation-on-cardputerzero).
It covers the explicit read-only setup check, enabling the reviewed host configuration, USB flashing and
manual normal boot. Package installation does not enable the boot changes automatically. Setup is limited
to the reviewed kernel/overlay configuration and reserves BCM7/22; it has an exact-owned rollback.

After setup, **Node > My nodes > Scout Cap > Connect C5** connects the installed GPIO image explicitly.
Leave Scout USB unplugged while seated, and retain the working GPS source/baud rate. The saved Scout entry
keeps its settings when disconnected; it does not create an extra entry for the same known board. Distinct
Scout identities and generic C5 nodes remain separate. **Settings > Scout Cap status** and the Scout shortcut
lead to the same entry. Merely opening a page does not probe, flash or start the board.

Use **Role > Scanner** for local observations or **Role > Hub** for a dedicated relay. A hub does not scan
locally; its detail page offers **Add a wireless node**. A chosen role or saved band preference is separate
from live readiness. **GPIO link** shows cached counters and whether the latest status is live.
**Interrupted / Recovery required** means the link stopped after an ambiguous transfer; it does not mean
the cap was physically unplugged. There is no automatic retry and saved node settings remain intact.
After **Stop + save**, open the Scout's **Connection status** and choose **Recover C5**. This explicit action
waits about 32 seconds, then verifies a new connection without changing GPS, power or pin routing. It can be
cancelled. If recovery fails, close Quartermaster and use the physical power-off procedure in the
[Scout recovery guide](../Scout-GPIO-Flow.md#if-the-link-is-interrupted). A UART clock warning concerns the
serial link's host timing, not the date/NTP setting used by uploads.

The current GPIO protocol has a 65,535-record session limit, including native status/control records as well
as observations. Reaching it shows **Session limit reached** and requires saving and explicit recovery;
automatic session renewal is not implemented. Ordinary USB adapters and the separate GPS keep their existing
operation when the Scout link stops.

The original Pingequa `1.1.0` firmware has a separate **Check** operation on a prepared host. It verifies C5
identity while reading the existing GPS status; it does not create a scanning node or pair a hub.
**Last verified** is a cached explicit identity check, not continuous node traffic. A GPS fix belongs to the
separate GPS receiver and does not establish a C5 scan. The historical one-boot check is documented in the
[factory trial guide](../Scout-GPIO-Trial.md).

Press **U** for **Scout USB** in **My nodes** to check a detached Scout without reflashing it. Stop scanning,
power off the CardputerZero and detach the Scout, then connect the Scout's USB socket to a CardputerZero USB host
port. Select its native USB port, verify it is detached and powered only over USB, then choose **Check**.
The screen shows firmware and any available hardware details. An existing Quartermaster Scout is identified
from its normal node connection. This check changes no settings and does not add factory-firmware scanning or
cluster support. Power off and unplug Scout USB before reseating the board for GPS use.
See the [connection check steps](../Scout-Cap.md#check-the-scout-without-reflashing), the manufacturer's
[firmware repository](https://github.com/pingequalab/scout-cap-firmware) and
[official Scout flasher](https://flash.pingequa.com/devices/scout-cap). No reflash is needed for this check.

Choose the Scout image explicitly on first installation: ROM chip identity cannot distinguish a blank Scout
from a generic C5. **Update** preserves the identified USB/GPIO firmware family and its settings. Switching
families uses **First install** and erases the board/settings. Every Scout write asks for detached-USB
confirmation. The generic browser flasher continues to supply standard boards only.

The GPIO exp.3 profile at 38400 baud passed a five-minute idle check and a short wardrive with one USB adapter
removal/reinsertion, with GPS retained. The combined saved rows do not prove how many were supplied by Scout.
Persistent setup after a normal cold boot, wireless hub traffic, Recon and broader loads still need physical
acceptance. Only observations with a bounded time and covering GPS history can become geotagged GPIO rows;
BLE and legacy relay timing remains unknown on that route. Counts may therefore include unplaced observations.
See [FLOW behavior and limits](../Scout-GPIO-Flow.md) before relying on a new configuration.

The [Scout guide](../Scout-Cap.md) includes PINGEQUA credit, separate C5/GPS contacts, USB recovery and firmware
choices. GPIO light and Identify controls are hidden for Scout. Do not select **Stamp C5 node** or change the
working GPS baud to match the C5. If a verified flash does not restart the detached cap, unplug USB for five
seconds and reconnect. Keep it detached for USB use; power the host fully off and unplug Scout USB before
reseating. [Disable the host setup](../Scout-GPIO-Flow.md#updates-and-disabling-the-host-setup) to restore its
saved boot configuration; this does not restore a different firmware image on the cap.

## A Stamp-C5 on the top port

The [CardConverter V2 integration plan](cardconverter-v2.md) covers the separate JustCallMeKoko C5 Flipper adapter target. Its UART routing and accessory profile are still under review; the Stamp-C5 option below does not establish converter compatibility.

A Stamp-C5 can also be wired to the top port of the CardputerZero instead of USB, the way Evil-M5 wires its C5 slave: Stamp-C5 **G6** to the Cardputer's **TX** (G14), **G7** to its **RX** (G15), **5V** to **5V** and **GND** to **GND**. It needs node firmware 1.3.0 or newer. Flash it first over its USB-C port, then wire it.

1. Set **Settings > Top port TX/RX** to **Stamp C5 node**. Quartermaster switches on the 5 V of the top port and talks to the Stamp-C5 at 115200 baud.
2. It shows up as **New node found**, like a node on USB. Press **OK** to add it. Its screen says **on the top port**.
3. To use it as the bridge to a cluster of wireless ESP32 nodes over ESP-NOW, open it in **Node > My nodes** and choose **Role > Hub**, then add the wireless nodes as in [Wireless nodes](#wireless-nodes).

The top port shares its UART with the Cap and the Grove port, so while it is set to **Stamp C5 node** a GPS on the cap or the Grove port is not used. A USB GPS works as before. Its firmware is updated over its USB-C port, not over the top port. The top port is slower than USB, so a busy cluster can report sightings later. Buffers are finite: sustained traffic can drop observations, which the node counts in its status reports.

## Wireless nodes

Nodes do not have to be plugged in. One node stays on the Cardputer as the **hub**. Up to 17 more run on a battery or a USB charger and send what they hear to the hub by radio.

With a verified Scout bridge or USB hub, native leaves can join the [shared USB/node channel plan](../design/shared-channels.md) only when both ends support `coord1` and return current matching plan receipts. Each C5 leaf is limited to its permitted 2.4/5 GHz channels; C3, C6 and S3 leaves remain limited to 2.4 GHz. The hub itself receives no scan share. Expired or mismatched receipts cannot keep a leaf's channels reserved, and rejoining needs fresh evidence. Internal Wi-Fi continues scanning independently and can overlap these controlled shares. This host protocol support does not establish RF coverage or physical Scout cluster reliability.

1. Open the node that stays plugged in and choose **Role > Hub**. The hub does not scan itself. There is one hub: selecting another node moves that role. It needs node firmware 1.1.0 or later. Wait for a live, ready hub; the saved role alone does not establish a connection.
2. Open that ready hub's detail screen and choose **Add a wireless node**. The same action remains available in **Node > My nodes**. Pairing stays open for 60 seconds. Press **OK** to open it again.
3. Power the new node from a battery or a USB charger, **not from the Cardputer**, and hold its **BOOT** button for 2 seconds (on a Stamp-C5, hold G28 to GND). It shows up as **New wireless node**. Press **OK** to add it.

   On a Stamp-C5 whose **Light** is set to G28, this button no longer works, so holding it cannot add the node. Quartermaster warns you before you pick G28. To add such a node, plug it in and set its **Light** to something other than G28 first. (People with a serial terminal can instead send it `#UNPAIR` while it is plugged in. See the [node firmware notes](../../firmware/README.md).)

Good to know:

- **Power:** wireless nodes take no power from the Cardputer. This is the easiest way to add scanning without a bigger USB hub. See [Power](power.md).
- Wireless nodes start and stop with every wardrive and Recon.
- A node not heard for 30 seconds says "Not heard for 30 s. Out of range or off?" and hands its channels to the others until it is heard again.
- When the hub is unplugged, wireless nodes wait for it ("Waiting for the hub. Plug it in.") and the USB nodes scan every channel.
- A wireless node is somewhere within radio range of the hub, not at the Cardputer. Its rows get the Cardputer's position, with an accuracy 50 m wider, and are never used as a device's furthest row.
- Removing a wireless node makes the hub forget it. Hold BOOT on it for 2 seconds to add it again.
- Moving the hub to another node means adding every wireless node again. Quartermaster asks first.
- A wireless node that cannot reach the hub reaches it through other wireless nodes, up to 3 hops. It picks the path with the fewest hops and the strongest weakest link, and goes back to the hub as soon as the hub answers it again. Its screen says which node it is heard through. It gets a slightly smaller share of the channels, as it has further to send.
- Relaying, and 17 wireless nodes on one hub, need node firmware 1.2.0 or newer. A node with 1.1.x keeps working, and a hub with 1.1.x takes 8 wireless nodes. Update them with **Flash a node**.

### Dual Band Wardriver and Piglet nodes

The hub also takes nodes of JustCallMeKoko's [ESP32 Dual Band Wardriver](https://github.com/justcallmekoko/ESP32DualBandWardriver), in node mode with encryption off, and Hamspiced's [Piglet](https://github.com/Hamspiced/piglet) mesh nodes. They show up while pairing is open, named **C5 Wardriver** or **Piglet**, and are added like any wireless node. Quartermaster gives each one a range of channels to scan, as a Dual Band Wardriver core does for its own nodes. They keep their own lights and settings, they do not relay, and they count towards the 17 wireless nodes. The hub needs node firmware 1.2.0 or newer for them. Like every wireless node, they talk to the hub on 2.4 GHz channel 6. To make Quartermaster a 6 GHz node of a Dual Band Wardriver instead, see [JCMK node](jcmk.md).

## Node messages

| Message | What to do |
| --- | --- |
| Needs a firmware update / Old firmware | Update it from its screen or with Flash a node. |
| Update Quartermaster to use this node | The node's firmware is newer than Quartermaster. Update Quartermaster. |
| Stopped answering. Plug it in again. | Replug it. |
| Not plugged in | It is in your list but not connected. |
| Did not take its channels | Replug it. If it stays, flash it again. |
| No Bluetooth: the node is short of memory | Boards without extra memory (PSRAM), such as the Stamp-C5, may scan Wi-Fi only. |
| Quartermaster takes up to 20 nodes / Quartermaster takes up to 8 plugged-in nodes / The hub takes up to 17 wireless nodes | Remove one first. A hub with node firmware 1.1.x takes only 8 wireless nodes: update it. |
| No hub. Make a plugged-in node the hub. | Choose Role > Hub on a managed wired node. Wait for it to become ready. |
| Not on this hub. Add it again. | Hold BOOT for 2 seconds and add it again. |
| Needs a firmware update to be a hub | Update the node's firmware. |
| Could not start as a hub. Plug it in again. | Replug it. |

<a id="node-identity-corrections-in-rc4"></a>

## Node identity corrections

Quartermaster `1.5.6` pairs with standard node firmware `1.3.1` and the separate Scout
firmware `1.3.1-scout.1`. These correct the C5/C6 ID reported to Quartermaster. The radio's actual address and
stored wireless pairing data stay the same. Install the accompanying Quartermaster application before updating
a node. C3 and S3 node IDs are unchanged. The corrected Scout firmware has not yet been physically flashed;
software checks do not establish hardware acceptance.

An **Update** performed inside Quartermaster can carry a saved node's name, Bluetooth and band choices, LED
setting and hub role to the corrected ID when Quartermaster verifies the same native USB device returning from
the update. The cluster key and wireless node entries are retained. This automatic transfer requires the device's
stable native USB name, a successful image verification and an unambiguous saved entry. **First install** still
erases the board; it is not a way to preserve its pairing data.

For a node updated externally, through a USB-to-serial bridge, or after Quartermaster was restarted during an
update, the old saved entry is kept. If **My nodes** shows **Identity changed**, select that connected node and
choose **Use saved node settings?** only after checking the saved name, IDs and current USB port shown. This is an
explicit confirmation that it is the same physical board. Cancel leaves the saved settings unchanged. A failed
settings save also retains the old entry; reconnect and review it again.

Quartermaster refuses to combine ambiguous IDs, an already configured corrected ID, or an old entry that belongs
to a wireless node. A saved hub also needs its existing cluster key; identity repair never generates a replacement
key that could discard its peer list. It does not guess from a reused serial port or USB bridge serial number.
If it cannot safely match the selected node, check which boards are connected and keep the old entry until the
mismatch is resolved.
This correction does not enable Scout on DIY platforms or provide GPIO flashing.

## On a DIY Raspberry Pi

The experimental Scout profile is CardputerZero-only and is excluded from DIY images. The standard node images,
USB scanning and wireless hub support described below remain available.

Nodes work the same way on a Pi. Choose **Node**, the last item of the menu. Every node screen has its own layout on both HATs: the Node menu, **My nodes** with the state of each node, a node's screen, **Flash a node**, flashing with its progress bar, and adding a wireless node. Every step uses the joystick and **OK**, and **K2** goes back. When flashing ends and the board is back as a node, **OK** adds it and **K2** leaves it for later. To type a node's name, hold **K3** for the keyboard on the screen. See [Typing in a text box on a Pi](wardrive.md#typing-in-a-text-box-on-a-pi). **K3** also offers **Pan details**, which shows the wider CardputerZero layout of the same screen.

On a Zero, plug USB nodes, and the node that is the hub for wireless nodes, into the OTG hub. Wireless nodes need no USB port on the Pi.

| Waveshare 1.44inch LCD HAT | Waveshare 1.3inch LCD HAT |
| --- | --- |
| <img src="../screens/diy/128/node-menu.png" width="256" alt="The Node menu on the 1.44inch HAT: My nodes, Flash a node, Biscuit node and JCMK node, and how many nodes there are"> | <img src="../screens/diy/240/node-menu.png" width="240" alt="The Node menu on the 1.3inch HAT: My nodes, Flash a node, Biscuit node and JCMK node, and how many nodes there are"> |
| <img src="../screens/diy/128/nodes.png" width="256" alt="My nodes on the 1.44inch HAT: a new node to add, and a node that scans"> | <img src="../screens/diy/240/nodes.png" width="240" alt="My nodes on the 1.3inch HAT: a new node to add, and a node that scans"> |
| <img src="../screens/diy/128/node-detail.png" width="256" alt="A node's screen on the 1.44inch HAT: its state, channels and settings"> | <img src="../screens/diy/240/node-detail.png" width="240" alt="A node's screen on the 1.3inch HAT: its state, channels, networks heard and settings"> |
| <img src="../screens/diy/128/flashing.png" width="256" alt="Flashing a board on the 1.44inch HAT, with its progress bar"> | <img src="../screens/diy/240/flashing.png" width="240" alt="Flashing a board on the 1.3inch HAT, with its progress bar"> |
| <img src="../screens/diy/128/flashed.png" width="256" alt="Flashing done on the 1.44inch HAT: OK adds the node"> | <img src="../screens/diy/240/flashed.png" width="240" alt="Flashing done on the 1.3inch HAT: OK adds the node"> |
| <img src="../screens/diy/128/pairing.png" width="256" alt="Adding a wireless node on the 1.44inch HAT, with the time left to pair"> | <img src="../screens/diy/240/pairing.png" width="240" alt="Adding a wireless node on the 1.3inch HAT, with the time left to pair"> |
