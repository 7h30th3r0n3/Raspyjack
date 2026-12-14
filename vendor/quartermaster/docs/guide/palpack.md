# PALPack on CardputerZero

**Experimental support from 1.5.4, CardputerZero only.** It implements the first PALPack arrangement: **XIAO ESP32-C5 scanner
over USB, onboard GPS over the top connector's hardware UART**. Physical power, assembly,
antenna and sustained-drive acceptance remain pending. The two Waveshare DIY profiles and
R36MAX cannot activate this profile.

PALPack's repository describes a Cardputer ADV board. Comparing its published routing with the
CardputerZero connector supports this arrangement, but does not certify an assembled unit.
The application does not detect the passive PCB or change solder jumpers.

## Connections and firmware

```text
XIAO ESP32-C5 running Quartermaster Node -- native USB --> CardputerZero
ATGM336H GPS ------------------------ hardware UART --> CardputerZero
                                      observations + position --> existing logs and alerts
```

| Function | PALPack routing needed |
| --- | --- |
| GPS data to the Zero | GPS-to-host UART route only |
| C5 observations and commands | The XIAO's native USB connector |
| C5-to-host UART route | Isolated |
| GPS-to-C5 UART route | Isolated |

The published Gerber net metadata associates **JP1/JP2** with GPS-to-host, **JP3/JP4** with
C5-to-host, and **JP5/JP6** with GPS-to-C5. This is not a verified solder-pad photograph or a
MODE1/2/3 truth table. Identify the actual pad orientation and assembled jumper state before
changing anything. Multiple enabled routes can connect two transmit outputs together.

The host UART correspondence is:

| M5 EXT contact | ADV signal label in PALPack | CardputerZero signal | Direction |
| --- | --- | --- | --- |
| 12 | GPIO13, UART TX | GPIO14, UART TX | Host to GPS RX |
| 14 | GPIO15, UART RX | GPIO15, UART RX | GPS TX to host |

These are M5 EXT contact numbers, not the KiCad connector pad numbers in the Gerber. Keep the
normal TX-to-RX routing. The XIAO C5's D6/D7 correspond to GPIO11/GPIO12, but those UART pins are
isolated in this USB-scanner arrangement. Do not use another GPS on the shared Grove UART.

Use the existing **ESP32-C5 Quartermaster Node** firmware supported by the XIAO ESP32-C5.
Flash through the XIAO USB connection with the Zero and other board connections disconnected
as required by the board's verified power arrangement. This does not require a new Node binary
or GPS forwarding firmware. The current Node firmware does not forward GPS, and transmits its
normal Node protocol on its UART too; keeping that UART isolated matters even when using USB.
See [Nodes](nodes.md) and the [Node firmware documentation](../../firmware/README.md).

## Power qualification before connecting

The published board routes the host supply, XIAO 5 V and GPS VCC onto a common 5 V net. Before
connecting host power and USB together, verify the actual XIAO USB/header power path and a
suitable single-source or isolated power arrangement. Confirm that the **exact GPS breakout**
accepts its supplied voltage; a bare GNSS chip's specification is not a breakout specification.
Do not treat a shared net as evidence that two supplies may safely be tied together.

Quartermaster's **5 V: Off** is the host control's state. USB or another external supply may
still power PALPack. Disconnect every supply before fitting, removing or changing jumpers.
Software cannot isolate a PCB power path. Do not use an unverified USB/header arrangement for
the combined test below.

The SMA connectors need the correct pigtails and antennas for their destinations. The GPS
connection needs a suitable GNSS antenna; a Wi-Fi antenna is not interchangeable. Two SMA
connectors do not provide two C5 radios. This integration adds no 6 GHz, LoRa or PPS timing.

## Settings in 1.5.4

1. With no drive, Recon, node session or flash running, select **Settings > Top board > PALPack**.
   The star beside the choice means it will apply next launch. **Standard** remains the default.
2. Shut down before fitting the verified board. The application starts this profile with host
   top-port power off, selects GPIO routing, and keeps the supply under manual control.
3. Open **Settings > Top board status**. It should say **Active: PALPack** and
   **C5 via USB; GPS via GPIO UART**. Check the route and any error before enabling power with **P**.
   **R** retries GPIO setup with host power off. Do not assume external USB power is switched off.
4. Connect the C5's native USB data connection using the qualified power arrangement. Open
   **Node > My nodes** and add the detected C5 as with any other USB Quartermaster Node.
   **Adapter module** displays **USB scanner** in PALPack mode; the UART C5 option is inactive.
5. Set **GPS source > Auto**, or choose **PALPack GPIO** to use only the verified top UART.
   The latter reuses the stored Cap/Grove connector choice and resolves the actual Linux UART
   name. The GPS is read only when the profile has a valid GPIO route, host power is enabled,
   the path is a hardware UART character device, and it is not an explicit kernel console.
6. Confirm a fresh GPS fix outdoors before starting a drive. Existing Wi-Fi, Bluetooth, alert,
   recording protection and upload settings continue to apply to observations from the Node.

USB GPS and gpsd remain available through **GPS source**. The GPS source setting is preserved,
so a previously selected **Off**, USB receiver or gpsd is not silently replaced. In PALPack mode,
**Cap and Grove power** shows **Top board** because automatic GPS rail switching is suspended.

The PALPack profile reserves the connector: LoRa-cap probing, Stamp-C5 UART discovery and top
USB switching remain paused. USB peripherals connected through other ports continue to work.
The prior Standard-mode preferences are retained, including a saved Stamp C5 or top-USB choice.
Selecting **Standard** and relaunching restores those choices after the hardware is changed.

If the GPIO route or power disappears while reading, the GPS port is closed and its current fix
is invalidated. Wrong-protocol data must not become coordinates. The existing GPS checksum,
accuracy and age checks remain in use. Power changes are refused during recording or radio work.

## Bench acceptance and rollback

1. Verify the unpowered jumper connections, connector orientation, receiver voltage, power
   isolation and antenna routing. The repository review alone does not complete this step.
2. Verify the C5 over USB independently, including Node identification and Wi-Fi/BLE observations.
3. Verify GPIO GPS alone, with no UART Node traffic and no competing Grove GPS or gpsd owner.
4. Combine them and compare logs, GPS age, UI responsiveness, CPU load and battery use during a
   sustained drive. Confirm warning and save behaviour with the existing recording protections.
5. Test GPS power-off/reconnect while idle, a missing board, a rejected UART console, and USB GPS
   fallback. Missing hardware should show an error or no fix rather than guessed data.
6. Select **Standard**, shut down, change the hardware, and relaunch. Verify the existing LoRa cap,
   Grove GPS, Stamp C5 and USB-board arrangements applicable to the user's original setup.

No software-only checks prove RF reception, power delivery or physical GPS performance. Do not
promote the profile to stable until the assembled hardware passes the checks above.

## Sources

- [PALPack hardware repository](https://github.com/valleytechsolutions/PALPack)
- [Reviewed routing file](https://github.com/valleytechsolutions/PALPack/blob/bd19cf0d2848e7c1b2eb7a1006023b215c34d370/hardware/gerbers/cardputer_c5-F_Cu.gtl)
- [CardputerZero EXT connector](https://docs.m5stack.com/en/CardputerZero#ext-254-14p)
- [Cardputer ADV EXT connector](https://docs.m5stack.com/en/core/Cardputer-Adv#ext-254-14p)
- [Seeed XIAO ESP32-C5 pin map](https://wiki.seeedstudio.com/xiao_esp32c5_getting_started/)

[Back to the user guide](README.md)
