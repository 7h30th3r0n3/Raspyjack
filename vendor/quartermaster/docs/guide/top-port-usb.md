# Valleytech top-port USB expansion board

The Valleytech **USB-EXPANSION** board brings the CardputerZero's existing fourth USB hub port out to a female USB-A socket. The board consists of the expansion connector, USB socket and a **10 µF capacitor across 5 V and GND**, as confirmed by its designer. Quartermaster already supports it in 1.5.3.

![The USB-EXPANSION board on CardputerZero](../screens/top-usb-board.jpg)

## How it becomes a USB port

The CardputerZero contains the USB host controller, hub and GPIO/USB switch. The expansion board connects the selected data pair and power to the socket. It has no USB firmware to flash and does not create USB by bit-banging GPIO.

The top connector's HAT_P0 and HAT_P1 normally carry GPIO26 and GPIO23. M5Stack's switch can route the fourth hub port to those same contacts instead. These are the **CardputerZero EXT connector numbers**, not Raspberry Pi header numbers or labels for the Cardputer ADV. [M5Stack EXT pin map](https://docs.m5stack.com/en/CardputerZero#ext-254-14p)

| CardputerZero EXT contact | Signal in USB mode | USB-A socket contact |
| --- | --- | --- |
| 1: HAT_P0 / GPIO26 | USB4 D+ | 3: D+ |
| 3: HAT_P1 / GPIO23 | USB4 D− | 2: D− |
| 6: 5VOUT | Switched 5 V supply | 1: VBUS |
| 4: GND | Ground | 4: GND |

Use the socket manufacturer's contact numbering: the physical view reverses when looking at its mating face instead of its solder connections. **EXT pin 2 is 5VIN; it is not the switched 5VOUT contact used here.**

The 10 µF capacitor connects **in parallel across VBUS and GND**, not in series with either data line. It provides local power decoupling; it does not increase the available current or add a separate power supply. Use a capacitor rated for the 5 V rail and observe polarity if it is polarized. The board does not gain overcurrent, backfeed or ESD protection merely from having this capacitor.

```mermaid
flowchart LR
    hub[CardputerZero internal USB hub: port 4] --> mux[CardputerZero GPIO / USB switch]
    mux -->|EXT 1 D+ and EXT 3 D−| socket[USB-A socket]
    supply[EXT 6: switched 5 V] -->|VBUS| socket
    ground[EXT 4: GND] --- socket
    supply --- capacitor[10 µF]
    capacitor --- ground
```

## Install and use it

From 1.5.4, in **Settings > Top board**, use **Standard** for this USB board. BabelFin, CardConverter V2 and PALPack profiles reserve these contacts for GPIO and pause top-port USB. Change the selection, shut down before swapping hardware, and relaunch. Version 1.5.3 has the existing USB setting without this additional selector.

1. Save and stop a drive, shut the CardputerZero down, and remove external power before fitting or removing the expansion board. M5Stack does not support hot-swapping the top-port caps.
2. Align the board's **5V**, **GND**, **D−** and **D+** labels with the matching contacts. Do not fit a Cap LoRa-1262 or CardConverter V2 on the same connector.
3. Start the CardputerZero and Quartermaster. Set **Settings → GPS → Top port USB → On**.
4. Plug the USB peripheral into the socket. Check **Hardware** for the device and its driver. Wi-Fi adapters, receivers and nodes use their usual Quartermaster screens after Linux recognizes them.

The preference is saved. Quartermaster requests USB mode again on later starts after its cap check. A USB peripheral can be connected to the installed socket normally; the power-off rule above is for attaching or removing the expansion board itself.

## What Quartermaster does

This is the implementation in [release 1.5.3](https://github.com/valleytechsolutions/Quartermaster/tree/v1.5.3):

| Component | Responsibility |
| --- | --- |
| [`system/config.py`](https://github.com/valleytechsolutions/Quartermaster/blob/v1.5.3/quartermaster/system/config.py) | Saves `top_usb`; its default is Off. |
| [`lora/topusb.py`](https://github.com/valleytechsolutions/Quartermaster/blob/v1.5.3/quartermaster/lora/topusb.py) | Waits for the LoRa-cap check before selecting USB. A detected cap takes priority. When LoRa is off, a background check still looks for a cap. |
| [`system/hardware.py`](https://github.com/valleytechsolutions/Quartermaster/blob/v1.5.3/quartermaster/system/hardware.py) | `set_top_usb()` enables the top 5 V supply when needed, then selects the USB or GPIO route through the OS controls below. |
| [`system/power.py`](https://github.com/valleytechsolutions/Quartermaster/blob/v1.5.3/quartermaster/system/power.py) | Keeps the top 5 V supply on while the switch reports USB mode, so GPS power cleanup does not disconnect the USB peripheral. |
| [`ui/app.py`](https://github.com/valleytechsolutions/Quartermaster/blob/v1.5.3/quartermaster/ui/app.py) | Applies the saved setting, synchronizes it with cap discovery, and displays the cap-conflict notice. |

The CardputerZero OS exposes `/sys/class/leds/ext_usb_gpio_fun/brightness` for routing and `/sys/class/leds/ext_5v_out/brightness` for power. Quartermaster writes `255` to request USB mode and `0` to request GPIO mode. When enabling USB, it writes `255` to the power control if that control currently reads `0`. Turning the USB setting off requests GPIO mode; it does not itself issue a power-off command.

Missing or unwritable OS controls cause the hardware setter to return failure. The simple board has no identity chip, so the app cannot identify the adapter PCB itself. The setting expresses the requested mode; **actual USB enumeration is the useful confirmation** that the peripheral is connected.

Use the app setting instead of manually forcing these sysfs controls: manual writes bypass Quartermaster's LoRa-cap coordination.

## Compatibility and power

The existing project notes record successful operation of an MT7921U-family tri-band Wi-Fi adapter at USB high speed (`480M`). This is the bus's negotiated speed, not a promise of 480 Mbit/s application throughput. Adapter features still depend on the Linux driver, radio hardware and selected country.

The notes also record a **CP2104 USB GPS that enumerated but could not be opened on this port**, followed by the hub failing to discover newly attached devices until a restart. The same GPS worked on a regular port. This is a known device/setup limitation; it does not establish that every 12 Mbit/s device fails or that every 480 Mbit/s device succeeds. Use a normal USB port for that GPS. Treat other USB serial bridges, ESP32 USB interfaces, LoRa sticks and receivers as requiring individual testing on this expansion port.

All ports share the CardputerZero's USB bandwidth and power budget. A second socket adds neither extra host bandwidth nor extra power. The capacitor cannot sustain a high-current adapter. Use an appropriately powered hub for demanding combinations, and avoid simultaneous external power arrangements unless their backfeed protection is known. Quartermaster's existing [Power guard](power.md) still applies to devices on this port.

## Shared pins and other boards

- **Cap LoRa-1262:** uses the shared contacts as GPIO. A detected cap keeps USB mode off. Change top-port hardware with power off.
- **CardConverter V2:** uses GPIO23 for A1 C3 and GPIO26 for its switchable IR/auxiliary signal. Its presence is not detected by the LoRa-cap check. Keep **Top port USB Off** and treat converter support as pending the [integration review](cardconverter-v2.md).
- **Top-port TX/RX:** the UART on GPIO14/15 is a different pair from USB D+/D−. An ESP32 node wired to the UART is not a USB device and will not appear in `lsusb`.
- **DIY Raspberry Pi:** has a separate installation and USB arrangement; this CardputerZero switch is not offered there.

## Check and troubleshoot

Run this read-only command in a terminal:

```sh
lsusb -t
```

Look for the peripheral under port 4 of the CardputerZero's internal hub. Linux bus and device numbers can change. `480M` means high speed; `12M` means full speed. Confirm the device in Quartermaster's Hardware screen as well.

| Symptom | What to check |
| --- | --- |
| No peripheral appears | Setting On, correct connector orientation, adequate power, working data connection, and no conflicting top-port cap. |
| “A LoRa cap is fitted. It uses these pins.” | Power off before replacing the cap with the USB board. |
| USB device appears but its function does not work | Its Linux driver, firmware and Quartermaster support; enumeration alone does not prove compatibility. |
| New USB devices stop appearing after connecting a problematic peripheral | Stop recording, remove that peripheral, restart, and retry it on a regular USB port. |
| Disconnects or under-voltage during a drive | Reduce the load or use a powered hub; the 10 µF capacitor does not replace sufficient power. |
| Setting unavailable | Check the application version and that this is the CardputerZero build. |

The observed adapter and GPS behavior comes from the project's existing [power guide](power.md#a-usb-port-on-the-top-port). No new physical USB test was performed for this documentation update.
