# Nodes

[Back to the guide](README.md)

A **node** is a small ESP32 board running the Quartermaster Node firmware. It scans Wi-Fi (and Bluetooth if you ask) beside your adapters. Quartermaster shares the channels out between the nodes, so with more nodes each channel is heard more often. An ESP32-C5 scans 2.4 and 5 GHz. An ESP32-C3, C6 or S3 scans 2.4 GHz only, so Quartermaster gives those the 2.4 GHz channels and the C5s are free for the many 5 GHz channels. Nodes have no GPS and keep no logs: Quartermaster adds its own position and writes the log.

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
esptool.py --chip esp32c5 write_flash 0x0 quartermaster-node-1.3.0-esp32c5.bin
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

| Row | What it does |
| --- | --- |
| Name | The name shown in lists and on the Hardware screen. |
| Bluetooth | Lets the node scan Bluetooth too. This halves its time for Wi-Fi. |
| Light | Which light the board has. A node uses no light until you choose one. |
| Identify | Blinks its light for 5 seconds, to tell it from the others. |
| Hub for wireless nodes | Makes this node the hub (see below). |
| Update firmware | Shows when the node's firmware is older than Quartermaster's, and only while the node is plugged in by USB. A wireless node must be plugged in first. Settings stay. |
| Remove | Quartermaster stops using it. Add it back from My nodes. |

The Hardware screen has a card for each node with the channels it scans.

## A Stamp-C5 on the top port

The [CardConverter V2 integration plan](cardconverter-v2.md) covers the separate JustCallMeKoko C5 Flipper adapter target. Its UART routing and accessory profile are still under review; the Stamp-C5 option below does not establish converter compatibility.

A Stamp-C5 can also be wired to the top port of the CardputerZero instead of USB, the way Evil-M5 wires its C5 slave: Stamp-C5 **G6** to the Cardputer's **TX** (G14), **G7** to its **RX** (G15), **5V** to **5V** and **GND** to **GND**. It needs node firmware 1.3.0 or newer. Flash it first over its USB-C port, then wire it.

1. Set **Settings > Top port TX/RX** to **Stamp C5 node**. Quartermaster switches on the 5 V of the top port and talks to the Stamp-C5 at 115200 baud.
2. It shows up as **New node found**, like a node on USB. Press **OK** to add it. Its screen says **on the top port**.
3. To use it as the bridge to a cluster of wireless ESP32 nodes over ESP-NOW, open it in **Node > My nodes** and turn on **Hub for wireless nodes**, then add the wireless nodes as in [Wireless nodes](#wireless-nodes).

The top port shares its UART with the Cap and the Grove port, so while it is set to **Stamp C5 node** a GPS on the cap or the Grove port is not used. A USB GPS works as before. Its firmware is updated over its USB-C port, not over the top port. The top port is slower than USB, so a busy cluster can report sightings later. Buffers are finite: sustained traffic can drop observations, which the node counts in its status reports.

## Wireless nodes

Nodes do not have to be plugged in. One node stays on the Cardputer as the **hub**. Up to 17 more run on a battery or a USB charger and send what they hear to the hub by radio.

1. Open the node that stays plugged in and turn on **Hub for wireless nodes**. The hub does not scan itself. There is one hub: turning it on for one node turns it off for the others. It needs node firmware 1.1.0 or later.
2. In **Node > My nodes**, choose **Add a wireless node**. Pairing stays open for 60 seconds. Press **OK** to open it again.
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
| No hub. Make a plugged-in node the hub. | Turn on Hub for wireless nodes on a USB node. |
| Not on this hub. Add it again. | Hold BOOT for 2 seconds and add it again. |
| Needs a firmware update to be a hub | Update the node's firmware. |
| Could not start as a hub. Plug it in again. | Replug it. |

## On a DIY Raspberry Pi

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
