# CardConverter V2: integration work

**Status: experimental adapter settings from 1.5.4 and C5 Node transport. CardConverter V2 is not yet a tested Quartermaster accessory.** The first target is the **JustCallMeKoko C5 Flipper adapter** with its ESP32-C5 development board. No physical converter was available for this review. The [Rabbit-Labs BabelFin comparison and settings instructions](babelfin.md) describe the matching 18-pin reference, shared-pin reservation and manual power controls. Select **CardConverter V2** for this board. Module data defaults to **None**; the separate **C5 Node** profile needs the verified GPIO11/12 link and matching Node firmware. These settings are included in 1.5.4.

[CardConverter V2 hardware and pinout](https://github.com/valleytechsolutions/CardConverter-V2) · [Hardware license](https://github.com/valleytechsolutions/CardConverter-V2/blob/main/LICENSE) · [JustCallMeKoko C5 target](https://github.com/justcallmekoko/ESP32Marauder/wiki/ESP32%E2%80%90C5%E2%80%90DevKitC%E2%80%901)

## Intended result

Use the C5 as an additional Wi-Fi/Bluetooth LE scanner. Quartermaster remains responsible for its channel plan, GPS tagging, log files, alerts and uploads. The accessory would appear under **Node → My nodes**, like the existing USB nodes. It would communicate over the top-port UART through the converter.

The converter adapts connector signals; it does not implement the Flipper operating system or translate an accessory's firmware protocol. A board running Marauder does not currently speak the Quartermaster Node protocol. The proposed first integration uses Quartermaster Node firmware on the C5. That replaces the accessory's existing firmware and therefore needs an explicit flashing choice, a documented recovery route and the correct board profile. Keeping a different companion firmware would require a separate, bounded scanning/status adapter and is not implemented here.

## Shared UART compatibility requirement on CardputerZero

**CardConverter V2 and BabelFin publish the same 18-pin signal mapping.** There is no UART routing difference between their published tables. The concern below is specific to direct use of the Zero's hardware UART with an accessory following Flipper's host pin convention; it is not a finding that one adapter is correctly wired and the other is not.

Flipper's primary UART is **header pin 13 = host TX, pin 14 = host RX**, according to the [official Flipper hardware table](https://developer.flipper.net/flipperzero/doxygen/expansion_protocol.html). Its accessory receives on header 13 and transmits on header 14.

A TX label can describe the host's output or the accessory's output. For a working link, follow the complete connection: **Zero GPIO14 TX must reach the accessory RX, and Zero GPIO15 RX must reach the accessory TX**. The published adapter routes are:

| A1 contact | Published V2 and BabelFin connection | Host role expected by a standard Flipper UART accessory |
| --- | --- | --- |
| 13, labeled TX | Zero GPIO15 / UART RX; EXT 14 | Zero GPIO14 / UART TX; EXT 12 |
| 14, labeled RX | Zero GPIO14 / UART TX; EXT 12 | Zero GPIO15 / UART RX; EXT 14 |

The [front copper Gerber](https://github.com/valleytechsolutions/CardConverter-V2/blob/main/gerbers/CARD_CONVERTER_V2-F_Cu.gtl) labels A1 pad 13 `USART1.TX_13` on net `/G15`, and pad 14 `USART1.RX_14` on `/G13`. Those net names follow ADV numbering; the hardware README maps them to Zero GPIO15 RX and GPIO14 TX respectively.

Rabbit-Labs also lists GPS and ESP32 serial use on CardputerZero as unsupported in its [module-settings table](https://rabbit-labs.com/product/the-babel-fin/), with a TX/RX caveat. Its ADV instructions explicitly select host RX on GPIO13 and TX on GPIO15; the Zero's ordinary UART uses GPIO15 RX and GPIO14 TX. An ADV pin-selection recipe is not a tested Zero configuration.

**The end-to-end C5 connection remains unmeasured.** Verify the accessory contact numbering, mating orientation and continuity to its actual RX/TX pads before a powered UART test. A table or matching TX/RX labels alone is not a measurement. If its UART follows Flipper's documented directions, the routes above would join RX to RX and TX to TX with the Zero's ordinary UART. A verified crossover fixture or an electrically compatible accessory firmware/pin arrangement is then needed. Changing baud rate does not change signal direction; remapping C5 application pins also needs a boot-time UART review. No board redesign is prescribed by this review.

The repository currently provides fabrication outputs and a routing description, but no editable schematic/project or regulator bill of materials. This review does not modify production Gerbers or certify the board's power capacity.

## Other shared resources

| Resource | Published Zero routing | Integration consequence |
| --- | --- | --- |
| UART | GPIO14/15, EXT 12/14 | Shared with Cap/Grove GPS. Use a USB GPS while the C5 owns it. |
| A1 C3 | GPIO23 / HAT_P1, EXT 3 | Must stay GPIO, not top-port USB D−. |
| IR receiver / J2 pin 3 | GPIO26 / HAT_P0, EXT 1, selected by S1 | Must stay GPIO, not top-port USB D+. |
| SPI | GPIO10 MOSI, GPIO9 MISO, GPIO11 clock, GPIO7 CS1 | Shares the host SPI controller with the display. Do not start arbitrary SPI probes. Separate driver work is needed for each SPI accessory. |
| I²C | GPIO2/3 | Shares existing host I²C devices. Address and voltage compatibility need review for each accessory. |
| A1 5 V | EXT 6, 5VOUT | Needs a coordinated rail owner and an actual current budget. |
| A1 3.3 V | Converter U2 regulator | Part identity, available current and accessory jumper behavior need verification. |
| A1 10, 12, 17 | Unconnected | No SWD/iButton signals on these contacts. |

S1 selects the converter's IR receiver signal or the auxiliary-header signal; it does not disconnect receiver power. The receiver still uses 3.3 V. Its GPIO3 silkscreen uses ADV numbering; the Zero signal is GPIO26.

A remembered **Top port USB On** preference must not be applied to an installed converter. The converter has no documented identification EEPROM, so a failed LoRa-cap probe cannot establish that the connector is empty. The new mode must explicitly reserve its pins before other discovery begins.

## Existing firmware we can reuse

- [`hardware.cardputer_uart()`](https://github.com/valleytechsolutions/Quartermaster/blob/v1.5.3/quartermaster/system/hardware.py) resolves the top UART without selecting the Bluetooth UART.
- [`NodeManager`](https://github.com/valleytechsolutions/Quartermaster/blob/v1.5.3/quartermaster/nodes/esp32.py) already coordinates the UART with GPS, enables the top supply, discovers a node, shares its channels and closes it when the UART is released.
- The [node protocol](https://github.com/valleytechsolutions/Quartermaster/blob/v1.5.3/firmware/PROTOCOL.md) has identity, capabilities, acknowledgments, sequence numbers, sample ages and dropped-line counts.
- Existing generic C5 firmware uses UART0 GPIO11 TX / GPIO12 RX at **921600 baud**. The existing **Stamp C5 node** top-port setting instead uses **115200 baud**, matching the Stamp's separate GPIO7 TX / GPIO6 RX link. These are different paths; the existing Stamp option is not a verified C5 Flipper adapter profile.

The C5 adapter's actual traces from Flipper contacts to ESP32 pins, fitted DevKit revision, memory configuration and power jumpers must be checked before selecting or building a matching node image. Do not infer a pin map from the chip name alone. GPIO6/7 are also used by the C5 target's optional SD wiring, so the Stamp-C5 pin choice is not a generic substitute.

## Implementation sequence

Version 1.5.4 implements explicit board/module selection, connector reservation, manual power and the C5 Node UART transport described in [BabelFin setup](babelfin.md#c5-node-bench-sequence). The steps below remain the hardware acceptance plan; successful CardConverter V2 operation is not established by passing host simulations.

1. **Confirm the electrical profile.** Verify the complete UART path; record board revision, header continuity, ESP32 RX/TX, logic levels, regulator and jumper/power paths. Do this before connecting powered boards.
2. **Add explicit accessory selection.** Proposed choices should distinguish the existing setup from CardConverter V2. Selecting the converter must request GPIO mode on HAT_P0/P1, suppress LoRa-cap SPI probes, reserve the UART and explain the GPS conflict. Apply this before discovery at startup; changing only an in-memory `on` flag is insufficient when the OS switch was left in USB mode by another app. If routing cannot be applied, leave discovery stopped and show the failure. Save the user's other preferences for restoration when they switch back.
3. **Add the C5 transport profile.** Keep the existing Stamp baud/pins and normal USB paths intact. Use a board-specific, explicit baud rate on the hardware UART after pin verification. Do not toggle modem reset lines on the bare GPIO connection. Keep the wire protocol common so the current planner, alerts and log writers can be reused.
4. **Add firmware selection and recovery.** Provide a clearly named board target if the existing C5 image needs different UART configuration. Reserve UART/SD pins from LED settings. Flash through the C5's own USB connection initially, with the converter disconnected; do not assume BOOT/EN or a safe second power source is available through the converter.
5. **Expose useful status.** Show the accessory/profile, UART state, baud, node firmware and last error. Distinguish no response, wrong protocol, disconnect and queue pressure. Never claim a passive adapter was automatically identified.
6. **Validate before promotion.** Keep the profile out of normal releases until simulator coverage and the physical acceptance below establish that it is usable.

## Performance targets

Let the C5 do the radio scanning and send structured observations to the host's existing worker. Avoid continuous raw-packet streaming for the first integration. UART traffic should remain bounded so screen updates, GPS, saving and protection alarms stay responsive.

An 8N1 UART has a theoretical ceiling of roughly 11,520 payload bytes/s at 115200 baud, or 92,160 at 921600, before protocol overhead. Those are ceilings, not measured rates for this board. Sequence gaps and the node's dropped-line counter must remain visible; do not promise lossless operation under saturation. The existing node firmware has finite queues.

Start with one C5. Compare a fixed replay and then comparable drives with the extra node enabled/disabled: GPS freshness, loop latency, CPU use, serial errors, queued/dropped observations and save completion matter alongside network counts. Higher baud requires a stable clock and reliable electrical connection; do not change the existing Cardputer UART/clock configuration without checking effects on other features.

## Acceptance when hardware arrives

1. With power off, check continuity, orientation, no shorts and the actual TX/RX routes. Record the converter revision and C5 adapter/DevKit revision.
2. Verify the converter's 5 V and regulated 3.3 V rails, allowed load and jumper configuration. Avoid powering through the C5 USB and converter simultaneously until the power paths are understood.
3. Verify bidirectional UART identity/status with the intended node firmware and no radio collection. Confirm that reconnecting does not reset an unrelated node.
4. Confirm the converter mode forces GPIO routing even after USB mode was previously used, and does not probe the cap SPI pins. Verify the old USB board and LoRa-cap paths again after changing modes with power off.
5. Check USB GPS alongside the UART node, and confirm Cap/Grove GPS is not concurrently opening the same UART.
6. Check 2.4/5 GHz and BLE observations, timestamps, disconnect recovery, normal save/stop and emergency recording protection. Use reported capabilities; 6 GHz is not a C5 capability.
7. Run a sustained collection with the intended power arrangement. Check serial errors, dropped records, GPS freshness and host responsiveness. Verify restart and returning to the previous accessory profile.

The converter can later host other compatible UART boards, but SPI radios, IR reception and additional board firmwares each need their own reviewed driver and resource handling. Their physical fit is not a claim of software support.
