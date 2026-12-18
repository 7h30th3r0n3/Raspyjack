# BabelFin and CardConverter V2 bench work

**Status: experimental adapter settings from 1.5.4 and C5 Node transport; physical UART operation is not yet verified.** Rabbit-Labs BabelFin and the JustCallMeKoko C5 Flipper adapter are the first available bench combination. Version 1.5.4 adds explicit adapter and module selection, shared-pin reservation, manual power controls and a read-only diagnostic tool. C5 data requires the separate **C5 Node** choice and Quartermaster Node firmware. CC1101/nRF24 drivers and Marauder support are not included.

## Settings in 1.5.4

1. Open **Settings > Top board** and choose **BabelFin**. **Standard** is the default; it retains the existing USB-board, LoRa-cap and GPS behavior. **CardConverter V2** has a separate selection. An asterisk means the saved choice differs from the active choice.
2. Stop Quartermaster and shut down the CardputerZero before fitting or changing boards. Do not attach an unverified C5 UART connection. Check the complete path described below first.
3. Launch Quartermaster again. The board selection applies at launch, not during a wardrive. For an adapter profile, Quartermaster first confirms top-port 5 V is off, then selects GPIO routing. Power starts **Off** each launch.
4. Open **Settings > Top board status**. It shows the active choice, any next-launch choice, actual GPIO/USB route and reported 5 V control. With **Adapter module > None**, it says **Module data: not enabled**. A passive adapter is selected manually, never detected from these readings.
5. Only after verifying the fitted module's wiring, voltage and power arrangement, press **P** and confirm **Power on**. Press **P** again to turn it off. Power control is blocked during recording, node operation, flashing or a fox hunt. **R** retries setup with power off if a control failed. Power is also switched off when Quartermaster exits normally.
6. To return to a USB board, LoRa cap or Grove GPS, select **Standard**, shut down, change the hardware, and relaunch. The previous USB, UART and GPS preferences have been retained.

While an adapter profile is active:

- Top-port USB switching and all Quartermaster LoRa-cap SPI probes are paused, including retries and the command-line `--probe` cap test.
- Quartermaster does not open the Cap/Grove UART for GPS or Stamp C5 discovery. An explicitly saved Cap/Grove GPS choice is shown as **Paused**; choose USB GPS or **Auto** to use a USB receiver. With **C5 Node** explicitly selected, the verified, powered hardware UART is offered only to the Quartermaster Node driver.
- The top-port supply is excluded from GPS/LoRa power management. Only the board's deliberate power action controls it during this session.
- USB Wi-Fi, USB GPS, USB nodes and USB LoRa remain available through the other USB connections. Existing radio-source preferences still apply; select **Auto** or **USB LoRa only** if the LoRa source was explicitly set to the cap.
- **Adapter module > None** opens no adapter UART. **C5 Node** uses the existing bounded Node identity exchange and observation protocol; it does not interpret Marauder commands. Neither choice adds SPI peripheral transactions or GPIO flashing. No background software UART is used.

These controls manage Quartermaster's own use of the connector. They do not stop another application, reconfigure an external gpsd service, disconnect externally supplied power or prove that power actually reached a module. The power display reads the host control, not a voltmeter. An abrupt process termination or power loss cannot guarantee normal shutdown cleanup. Board current limits and the full C5 path still require physical qualification before a stable release.

## Marauder or Quartermaster Node?

The first available C5 is running **Marauder**. Leave it installed while checking the disconnected hardware. The BabelFin setting does not interpret Marauder serial output, and **Stamp C5 node** is not a Marauder mode.

Quartermaster Node is the first data protocol for a C5 dedicated to Quartermaster: it already integrates with the channel planner, observations and log writers. Flashing it replaces Marauder on the C5, but does not remove CardputerZero application features. The C5 Node profile uses the existing generic ESP32-C5 Node firmware: **UART0 GPIO11 TX / GPIO12 RX, 921600 baud, 8N1**. It does not remap pins. Verify the complete connection to those actual pins and the module's power arrangement before fitting it. The Stamp's additional GPIO7/6 UART at 115200 is a different connection.

## C5 Node bench sequence

1. With all boards disconnected from power, verify Zero GPIO14 TX reaches C5 GPIO12 RX and Zero GPIO15 RX reaches C5 GPIO11 TX through the actual adapter assembly. Check the documented power and jumper requirements of the C5 adapter. Matching printed TX/RX labels alone does not establish the complete path.
2. Keep the C5 removed from BabelFin. Preserve anything needed from Marauder and keep the [manufacturer's C5 recovery/install instructions](https://github.com/justcallmekoko/ESP32Marauder/wiki/ESP32%E2%80%90C5%E2%80%90DevKitC%E2%80%901) available. Use only the C5's USB connection for flashing. Quartermaster's [Node > Flash a node](nodes.md) or the [Quartermaster Node web flasher](https://valleytechsolutions.github.io/Quartermaster/flasher/) can install the **ESP32-C5** target. Select **First install** when replacing Marauder; the two firmwares have different flash layouts. No adapter GPIO flashing is added here.
3. First confirm that the newly flashed C5 appears under **Node > My nodes** on USB. This tests firmware identity independently of the GPIO connection. Do not keep both USB and adapter power attached unless the hardware explicitly supports it.
4. In CardputerZero version 1.5.4, select **Top board > BabelFin** and **Adapter module > C5 Node**. Stop Quartermaster, shut down, fit the verified assembly, then boot and launch Quartermaster.
5. Open **Top board status**. Power starts off. Press **P**, confirm **Power on**, and wait for **Connected**. Quartermaster requires a hardware UART character device and refuses an explicit kernel-console UART. A missing UART or failed identity reply is shown as an error, never as a connected node.
6. Open **Node > My nodes** and add the discovered C5. Choose whether it should scan Bluetooth along with Wi-Fi. Run a short wardrive with a working USB GPS, stop and save, then inspect the log. Check reconnects, alerts and UI responsiveness before sustained use.
7. Return to **Standard** with power off and repeat USB-board and LoRa-cap regression checks before relying on this experimental profile. For node firmware updates, remove the module and use USB again.

The transport reuses the existing Node parser, queues, planner and log sinks. This avoids a second polling/scanning stack. Added UART traffic and an extra powered radio can still affect CPU load and battery life; sustained physical timing, dropped-record counts and GPS freshness remain acceptance tests. Simulations do not certify that 921600 baud is reliable through a particular adapter assembly.

## The 18-pin headers match

The [Rabbit-Labs pin table](https://rabbit-labs.com/product/the-babel-fin/) and [CardConverter V2 A1 table](https://github.com/valleytechsolutions/CardConverter-V2#flipper-style-header-a1) assign the same host signals to all 18 contacts. These are connector contact numbers, not ESP32 GPIO numbers. Ground contacts are grouped below. The 3.3 V regulators and power capacity are not established as identical by a pinout match.

| Flipper-style contact | Signal on both adapters | ADV GPIO | Zero GPIO |
| --- | --- | --- | --- |
| 1 | 5 V output | 5VOUT | 5VOUT |
| 2 | MOSI | 14 | 10 |
| 3 | MISO | 39 | 9 |
| 4 | SPI CS | 5 | 7 |
| 5 | SPI clock | 40 | 11 |
| 6 | B2 | 6 | 22 |
| 7 | C3 | 4 | 23 |
| 8, 11, 18 | Ground | GND | GND |
| 9 | Regulated 3.3 V | 3.3 V | 3.3 V |
| 10, 12, 17 | Unconnected | NC | NC |
| 13 | Header TX label | 15 | 15 |
| 14 | Header RX label | 13 | 14 |
| 15 | SDA | 8 | 2 |
| 16 | SCL | 9 | 3 |

Rabbit-Labs marks Zero GPS/ESP32 serial use as unsupported with a TX/RX caveat. See the [complete UART-path review](cardconverter-v2.md#shared-uart-compatibility-requirement-on-cardputerzero). Matching tables establish equal routing, not successful communication with a particular accessory.

The required end-to-end connection is Zero GPIO14 TX to C5 RX, and Zero GPIO15 RX to C5 TX. The C5 adapter's header-to-chip routes must be verified before selecting firmware or prescribing a crossover. Labels alone do not establish that path.

## The 2-by-4 connectors differ

Do not substitute a CardConverter V2 J2 pin-number recipe for BabelFin's radio socket. Use each manufacturer's indicated connector view; rotating a diagram is not a compatibility check.

| Contact | BabelFin radio socket | CardConverter V2 J2 |
| --- | --- | --- |
| 1 | GND | 3.3 V |
| 2 | 3.3 V | GND |
| 3 | Zero GPIO23 | Zero GPIO26, with IR disabled |
| 4 | Zero GPIO26 | Zero GPIO23 |
| 5 | Clock, GPIO11 | MOSI, GPIO10 |
| 6 | MOSI, GPIO10 | Clock, GPIO11 |
| 7 | MISO, GPIO9 | Unconnected |
| 8 | Unconnected | MISO, GPIO9 |

CardConverter V2 also has its switchable IR receiver. These differences need separate accessory profiles even though the 18-pin header matches. SPI peripherals need their own drivers and display-bus coordination; this work does not add CC1101 or nRF24 operation.

## Read the host state without changing it

Use [`tools/flipper_adapter_check.py`](../../tools/flipper_adapter_check.py) from this branch. It runs with standard Python 3 and does not require root or a firmware installation. The adapter can stay disconnected for this check.

From a repository checkout on the CardputerZero:

```sh
python3 tools/flipper_adapter_check.py --adapter babelfin --json
```

Select `--adapter cardconverter-v2` for that board. The selection is a label for the report, not automatic detection of a passive PCB. A downloaded copy can also run directly as `python3 flipper_adapter_check.py --adapter babelfin --json`.

The report reads the existing GPIO/USB switch and expansion-power controls, resolves the UART using device metadata and reports a matching kernel-console assignment. It never opens a serial device, changes power or pin routing, changes Quartermaster settings, starts a radio probe or flashes the C5. It omits unrelated kernel boot arguments.

An exit status of zero means a report was produced. It does not mean a board passed. `uart_qualified` remains false even when the host controls look normal. It cannot measure voltage, current capacity or continuity, identify the installed PCB, or establish which applications own the serial port.

## First physical checks

1. Remove the adapter from the host, disconnect the C5 and all power cables. Record the adapter and C5 DevKit revisions. Use a meter on the disconnected adapter, not a powered system.
2. Check the published UART routes: header 13 to EXT 14, and header 14 to EXT 12. Also check for an unintended short between those contacts. Report measurements separately from the manufacturer's table.
3. With the C5 adapter separately unpowered, trace header 13 and 14 to the DevKit's actual RX/TX contacts. Record GPIO numbers and firmware pin assignments. This establishes whether the complete connection meets TX-to-RX in both directions.
4. Verify power and jumper requirements against the actual module before joining powered boards. Do not assume safe simultaneous USB and header power.
5. After a compatible UART path is established, qualify the bounded C5 Node identity/status exchange before radio collection. The settings profile reserves the UART from Quartermaster GPS, keeps the shared pins in GPIO mode and prevents cap probes. Leave **Adapter module > None** until the hardware and matching firmware are ready.
6. Validate logging, alerts, USB GPS, saving and reconnect recovery, then compare sustained-load responsiveness with the existing setup. Keep the normal USB board and LoRa-cap regression checks from the [integration plan](cardconverter-v2.md).

An accessory already running Marauder does not become a Quartermaster Node merely by fitting the connector. Use the C5 Node bench sequence above for firmware replacement, recovery and host setup.
