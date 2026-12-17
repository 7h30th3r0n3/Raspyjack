# Power and USB hubs

[Back to the guide](README.md)

## Why power matters

Quartermaster uses 1,000 mA as a conservative estimate for the Cardputer's USB port. Actual draw varies with the devices and their workload. If the supply falls short, the GPS and other devices can disconnect.

## USB load warning

On CardputerZero, open **Settings > USB load warning** under **Scanning** while stopped. The default warns above **1,000 mA**. Choose **1,500 mA** to keep an estimate such as 1,250 mA visible in **Hardware** without the startup warning. The warning returns above 1,500 mA. Switch back at any time while stopped.

The display estimates current in milliamps (mA) from device types. This setting cannot increase the port's capacity. [M5Stack's specifications](https://docs.m5stack.com/en/CardputerZero) do not guarantee 1,500 mA of USB output. Separate unpowered-hub warnings, power fault responses and battery protection still apply. Use a powered hub for demanding combinations.

## What things draw

These are typical estimates. Quartermaster uses the same numbers on the Hardware screen.

| Device | Typical | Peak (at start-up) |
| --- | --- | --- |
| MT7921AU tri-band adapter (ALFA AWUS036AXM and others) | 600 mA | 900 mA |
| MT7925U adapter | 650 mA | 950 mA |
| RTL8814AU adapter (ALFA AWUS1900) | 650 mA | 900 mA |
| RTL8812AU, RTL8812BU (AC1200 adapters) | 500 mA | 700 mA |
| MT7612U adapter | 450 mA | 650 mA |
| RTL8811CU / 8821CU nano adapter | 350 mA | 500 mA |
| RTL-SDR stick (aircraft) | 300 mA | 300 mA |
| AR9271 or RTL8192EU 2.4 GHz adapter | 250 mA | 400 mA |
| ESP32 node | 150 mA | 350 mA |
| USB GPS | 50 mA | 50 mA |

In the summary line during a wardrive ("Adapters: ...", below), a listening adapter ([Deep scan](deep-scan.md)) counts at about 60 % of its typical draw, because it never transmits. The "USB power" estimate and Power guard count every adapter at its full typical draw.

## Use a powered hub for more than one big adapter

A **powered USB hub** has its own power supply. Devices on it take nothing from the Cardputer's port. For more than one big adapter, use a powered hub that can give **3 to 4 A**.

An **unpowered** hub only shares the Cardputer's own power. The hub itself counts as about 50 mA (100 mA at start-up). Quartermaster takes about 900 mA as the most an unpowered hub can pass on to the devices on it. When they add up to more, the Hardware screen says "Unpowered hub: about X of 900 mA" and "Use a powered USB hub for the adapters."

Some powered hubs wrongly tell Linux they have no power of their own. If yours is plugged into its power supply, set **Settings > USB hub power** to **Hub has power**. Then the devices on it are no longer counted against the Cardputer's port.

## A USB port on the top port

The CardputerZero's own USB hub has a fourth port. The Valleytech **USB-EXPANSION** board connects its **D+**, **D-**, **5VOUT** and **GND** contacts to a female USB-A socket, with a **10 µF capacitor across 5 V and GND**. The CardputerZero supplies the USB controller and switch; the board adds a socket, not another controller or power supply. See the [board guide](top-port-usb.md) for connector numbers, the capacitor connection, firmware implementation and compatibility limits.

![A USB-EXPANSION board on the top port of a CardputerZero, with a USB Wi-Fi adapter in its socket](../screens/top-usb-board.jpg)

The pins are GPIO pins until they are switched to USB, so a board on them shows nothing at first. To use one:

1. Shut the CardputerZero down and remove external power before fitting the board. Align its **5V**, **GND**, **D-** and **D+** with the matching contacts, then start the device. M5Stack does not support hot-swapping top-port caps.
2. Set **Settings > GPS > Top port USB** to **On**. Quartermaster switches the pins to USB and turns on the 5 V of the top port. The switch goes back to GPIO when the CardputerZero restarts, so Quartermaster switches it again each time it starts.
3. Plug a device into the board's socket. It shows up like a device on any other USB port: a Wi-Fi adapter scans, a node joins **My nodes**, and the Hardware screen (**H**) lists it. A USB hub in the socket works too, for more than one device.

What works there:

- **An ALFA tri-band adapter (MT7921U) was reported working at high speed (`480M`).** Its 2.4, 5 and 6 GHz scanning uses the same Linux driver and Quartermaster paths as on another USB port. Other devices need individual verification; bus speed alone does not prove compatibility.
- **Use a regular USB port for the reported CP2104 GPS.** It was found on the board but could not be opened there, and it left the hub unable to find newly connected devices until a restart. The same GPS works on a regular port. This observation does not establish that every 12 Mbit/s device fails. If the hub stops finding devices, stop recording, remove the problematic peripheral and restart.

What to know:

- The port shares the CardputerZero's USB bandwidth and power budget. The 10 µF capacitor provides local decoupling, not additional sustained current. Use a powered hub for demanding combinations, as above.
- While **Top port USB** is **On**, the 5 V of the top port stays on. Without it, Quartermaster switches that 5 V off and on again while GPS **Auto** looks for a Cap or Grove GPS, and a USB board on the top port would lose its device each time.
- **A Cap LoRa-1262 comes first.** The cap uses the same two pins, so only one of the two can be on the top port. You can leave **Top port USB** **On** when exchanging those boards with power off: at each start Quartermaster first looks for the cap, and makes the pins a USB port only when no cap answers. With a cap fitted the pins stay GPIO. Turning the setting **On** with a cap fitted says "A LoRa cap is fitted. It uses these pins."
- **CardConverter V2 needs GPIO mode too.** Its presence is not detected by the LoRa-cap check. Keep **Top port USB Off** for it; converter support is still in [design review](cardconverter-v2.md).
- To check from a terminal, run `lsusb -t`: the board's device is on **Port 004** of the hub, with **480M** at the end of its line for a fast device.
- **Top port USB** is only on the CardputerZero. A DIY Pi has USB sockets of its own.

## Signs that power runs short (brownout)

- Adapters drop off and come back, or stop scanning.
- The USB hub disconnects, with everything on it.
- The GPS drops out.
- The Hardware screen says "USB power ran short" or "USB port at its limit".

The fix is almost always a powered hub, or fewer or smaller adapters.

## What the Hardware screen shows

Open the Hardware screen with **H**.

- "USB power: about X of Y mA": everything fits. "Peaks to Z mA; radios start one by one" means start-up peaks would be too much together, so Quartermaster starts them one after another.
- "Too many adapters for USB power" means the estimate exceeds your selected warning threshold. A powered hub can reduce the load.
- "Unpowered hub: about X of 900 mA": an unpowered hub is over its limit.
- "Node on the crowded hub. Run the node on its own battery. It works wirelessly.": see [wireless nodes](nodes.md#wireless-nodes).
- During a wardrive, one line sums it up, for example "Adapters: 4 active, est. 2.1 A, hub: unpowered". The hub part says **powered**, **unpowered** or **none** (no hub plugged in). Below it: "Estimate. Listening adapters draw less."

## Power guard

Power guard is **on** by default (**Settings > Power guard**). When power is fine it changes nothing: every adapter scans, and the logs are the same. During a wardrive it:

1. **Starts radios one by one.** When two or more power-hungry devices (USB Wi-Fi adapters, the RTL-SDR stick, nodes) take power from the Cardputer's port or an unpowered hub, they start about 1.5 seconds apart, so their start-up peaks do not add up. An adapter plugged in during the drive then waits 1.5 seconds too. With only one of them, or with everything on a powered hub, nothing waits.
2. **Watches for trouble.** Signs are: a device restarting on the same port, an adapter that goes away and comes back, a hub dropping off, the system's under-voltage alarm, power errors in the system log, and sharp dips in battery voltage. It needs two weak signs from separate checks within 60 seconds. One strong sign is enough on its own: the system's under-voltage alarm, or a system log line about under-voltage or over-current. Unplugging something by hand does not count.
3. **Eases the extra adapters, step by step, only while trouble lasts.** First it undoes [Radio tuning](more-networks.md#radio-tuning) on them, then it spaces out their scans, then it pauses the adapter whose bands the others cover best. The adapter that keeps 6 GHz is not paused while another can be. The GPS, the built-in Wi-Fi and the nodes are never touched.
4. **Tries again.** After a few minutes of steady power it tries a paused adapter once more. If trouble comes back, that adapter stays paused while it is plugged in. Unplug it, or move it to a powered hub, and it scans again.
5. **Resets a stuck adapter.** If an adapter that worked earlier stays on USB but stops working, as after a power dip, the [radio helper](deep-scan.md#the-radio-helper) resets its USB port: up to 3 tries, after 10, 30 and 90 seconds. After that the Hardware screen says "X needs power". This needs the radio helper to be running, which happens when Deep scan, Direct scans or Radio tuning is on, or an explicit Wi-Fi band assignment needs it. The helper can only reset the 7 adapters that can listen: MT7921AU, MT7925U, MT7612U, MT7610U, RTL8812BU, RTL8811CU and AR9271. For any other adapter the reset is refused, but each refusal still counts as a try, so after 3 tries it also says "X needs power".

The wardrive screen tells you once with a short pop-up, such as "X paused: not enough USB power", "USB power ran short: extra adapters eased", "The USB port is at its limit: extra adapters eased", "Too many adapters for USB power. Use a powered hub." or "X needs power". While an adapter is paused, an amber line also stays on the wardrive screen: "X paused to save USB power. Use a powered hub." The Hardware screen shows what was eased and why. If nothing could be eased, for example with only one USB adapter, it tells you to use a powered USB hub.

Power guard never changes the country, never fakes power limits and never adds a node. A paused adapter still draws a little power while plugged in, so for many adapters the real fix is a powered hub.

## How many adapters?

A practical limit is **about 4 to 6 Wi-Fi adapters**. All USB devices share one USB 2.0 connection, and the Cardputer has a small processor that must read everything they hear. More adapters than that rarely find more networks.

To scale further, add [nodes](nodes.md). Each node scans its own share of the channels. Wireless nodes run on their own battery, so they take no power from the Cardputer at all.

## On a DIY Raspberry Pi

**Powering the Pi.** A Pi has no battery of its own. Run it from a power supply, or from a USB battery that gives enough current for the Pi and everything plugged into it. See [First start](first-start.md#on-a-diy-raspberry-pi) for what Quartermaster shows about a battery on a Pi.

**On a Zero,** plug the power into the port marked **PWR IN**. The port marked **USB** is the only one for data, so a GPS and a Wi-Fi adapter together need an OTG hub. A hub with its own power supply keeps the adapters from drawing on the Pi.

**The estimate.** Quartermaster uses the same numbers on a Pi. It counts about 1,000 mA for the Pi's USB ports, as for the Cardputer's port. When everything fits, the Hardware screen says "Estimate. Within what the Pi's USB ports give."

**Under-voltage.** When the Pi's power supply is too weak, the Pi raises its under-voltage alarm. During a wardrive, Power guard takes that as a strong sign. The Hardware screen then shows "USB power ran short", with the reason "The Pi reports under-voltage". A powered hub helps the adapters, but the Pi itself still needs a power supply that is strong enough.
