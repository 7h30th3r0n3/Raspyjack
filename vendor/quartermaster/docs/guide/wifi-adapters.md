# Wi-Fi adapters

[Back to the guide](README.md)

## The short version

- The chip inside the adapter matters, not the brand. Look up the chip of a model before you buy it.
- Ordinary scanning uses any wireless interface Linux brings up. Support depends on the installed kernel module, its USB ID table, and the adapter firmware.
- Small "nano" adapters are the safest choice for power. Big adapters with several antennas may need a [powered USB hub](power.md).
- Plug adapters in or out at any time, even during a wardrive. They join or leave within seconds.

## Which chips work

| Chip | Example adapters | Works? |
| --- | --- | --- |
| MediaTek MT7921AU | ALFA AWUS036AXM / AXML, Netgear A8000, COMFAST CF-952AX, HackerGadgets AC1200 USB-C | Yes, 2.4, 5 and 6 GHz |
| MediaTek MT7925U | Netgear A9000 | Yes, 2.4, 5 and 6 GHz |
| MediaTek MT7612U, MT7610U, MT7601U | ALFA AWUS036ACM, Netgear A6210, ALFA AWUS036ACHM | Yes, after installing firmware-misc-nonfree |
| Realtek RTL8812AU, RTL8811AU / 8821AU | ALFA AWUS036ACH, TP-Link Archer T2U, Netgear A6100 | Yes |
| Realtek RTL8814AU | ALFA AWUS1900, Netgear A7000 | Yes, with enough power |
| Realtek RTL8812BU / 8822BU, RTL8822CU | TP-Link Archer T3U / T3U Plus | Yes |
| Realtek RTL8811CU / 8821CU, RTL8723DU | Most "AC600" and "AC650" nano adapters | Yes |
| Realtek RTL8851BU, RTL8832BU / RTL8852BU | TP-Link Archer TX10UB Nano, TX20U, ALFA AWUS036AXER | Driver available for listed IDs, including the ALFA's `0bda:b832` on CardputerZero 6.18.39 |
| Realtek RTL8192EU, RTL8188EU, RTL8192CU, RTL8192FU and other N150 / N300 chips | TP-Link TL-WN722N v2/v3, TL-WN822N, Edimax EW-7811Un | Yes, 2.4 GHz |
| Atheros AR9271, AR9170 | ALFA AWUS036NHA | Yes, 2.4 GHz |
| Ralink RT2800 family (RT3070, RT5370, RT5572) | ALFA AWUS036NH, Panda PAU09 | Yes, after installing firmware-misc-nonfree |
| Realtek RTL8852AU / RTL8832AU | ASUS USB-AX56 (`0b05:1997`), D-Link DWA-X1850 A1 (`2001:3321`) | Absent on stock 6.18.39. Present for both IDs in Raspberry Pi OS 6.18.60 arm64 and mainline Linux 6.19 |
| Realtek RTL8852CU / RTL8832CU | TP-Link Archer TX50U (`37ad:0103`) | Absent on stock 6.18.39. The mainline chip driver arrived in 6.19. The TX50U's ID arrived in 7.1 |
| Realtek RTL8922AU / RTL8912AU (Wi-Fi 7) | Selected ASUS (`0b05:1bcf`, `0b05:1bd2`) and Edimax (`7392:3822`, `7392:4822`, `7392:5822`) models | Absent on stock 6.18.39. These IDs are in mainline Linux 7.2 |

## Checking a Realtek USB adapter

Run `uname -r` for the running kernel, `lsusb` for the adapter's vendor and product ID, `lsusb -t` for its bound driver, and `iw dev` for the resulting wireless interface. In Quartermaster, open **Hardware** to see which bands the interface reports. The ALFA AWUS036AXER uses the BU driver. The Archer TX50U is a dual-band 2.4/5 GHz product. [ALFA specifications](https://www.alfa.com.tw/products/awus036axer?variant=39648597278792) · [TP-Link specifications](https://www.tp-link.com/us/home-networking/usb-adapter/archer-tx50u/)

The 6.18.60 Raspberry Pi OS arm64 kernel package contains the AU module with the ASUS and D-Link IDs above. The 6.18.39 CardputerZero image uses a different kernel build. Kernel modules must match the running kernel. The Hardware screen checks the installed driver list, including distribution backports. The mainline version is a reference point. [Raspberry Pi OS 6.18.60 v8 package](https://archive.raspberrypi.com/debian/pool/main/l/linux/linux-image-6.18.60%2Brpt-rpi-v8_6.18.60-1%2Brpt1_arm64.deb) · [TX50U driver entry](https://github.com/torvalds/linux/commit/6678828eb78f3ae0bc6db90436068d5fd0387703) · [Linux 7.2 Wi-Fi 7 USB IDs](https://github.com/torvalds/linux/blob/v7.2/drivers/net/wireless/realtek/rtw89/rtw8922au.c)

For image builders keeping a vendor kernel, the community rtw89 backport built against the 6.18.39 CardputerZero kernel headers and matched the listed AU, CU and Wi-Fi 7 USB IDs. In an offline copy of the stock image, staging its USB modules also changed which shared driver components the existing BU USB and 8852CE PCI drivers would load. Integrate and test the whole driver family at the image level, including scans with the intended adapters. Quartermaster leaves the running kernel and its modules to the OS. [rtw89 driver source](https://github.com/morrownr/rtw89/tree/f2ce66eda6277e5505d5914a8a08454440518702)

## Choose bands for each radio

**Auto remains the default for every radio.** With no assignments, Quartermaster keeps the existing behavior and
saved Wi-Fi and Bluetooth preferences. These optional assignments apply to wardriving and Recon; ESP32 nodes
keep their separate settings in **My nodes**.

The Wi-Fi picker distinguishes a single band from a combination:

| Choice | Meaning |
| --- | --- |
| **Auto (no limit)** | No per-radio band limit. The global band filter and normal monitor policy still apply. |
| **2.4 GHz only**, **5 GHz only**, **6 GHz only** | Scan the one named band. |
| **2.4 + 5 GHz**, **2.4 + 6 GHz**, **5 + 6 GHz** | Scan both named bands. The help text says **Scan both bands**. |
| **Disabled** | Leave this adapter out of scanning; do not disconnect its Wi-Fi connection. |

Only supported choices appear. Saved assignments retain the same meaning; these labels do not change scan
behavior. **Debug all USB** temporarily tests the full enabled-frequency list on eligible USB monitors without
changing saved assignments. Returning to On or Off restores those assignments. Monitor Off remains the default.

For a CardputerZero with a tri-band USB adapter:

1. Stop the wardrive or Recon. Leave **Settings > Wi-Fi adapters** on **All** and **Wi-Fi bands kept** on **All**
   if you want to collect all three bands.
2. Open **Hardware**, highlight the built-in Wi-Fi radio and press **OK**. Choose **2.4 GHz only**. You can also open
   **Settings > Scanning > Radio assignments** and select it there.
3. Select the USB Wi-Fi adapter and choose **5 + 6 GHz**. Only combinations supported by that radio are offered.
4. Select **Built-in Bluetooth** and choose **Use this radio** to keep host Bluetooth scanning on that controller.
   Leave the main Bluetooth scan switch on. This does not change Bluetooth settings on external scanner nodes.
5. Start the next wardrive. To restore the old automatic behavior, set each assignment back to **Auto**.

An explicit Wi-Fi band assignment constrains the radio's channels. With **USB monitor mode On** and
**All adapters listen All USB**, an eligible disconnected USB radio keeps listening passively and hops only
through its assigned, enabled frequencies. All enabled channels in those bands are covered over successive
rounds, including non-preferred 6 GHz channels. A connected radio or one carrying the internet connection stays
in normal scanning mode. The built-in Wi-Fi connection and Scout/GPS settings are unchanged.

When USB monitoring is off, unavailable, or using the older balanced Deep scan policy, assigned radios use
normal scans restricted to those bands. A busy NetworkManager scan is given a short chance to finish; Quartermaster
does not disconnect the network or change NetworkManager ownership to enforce the assignment. If the helper or
driver cannot perform the bounded scan, its reason appears instead of silently scanning all bands.
**Wi-Fi bands kept** is still a separate filter on recorded results. Disabled or unavailable channels remain
excluded by the kernel; a product name such as AC1200 does not grant 6 GHz support.
Partial band limits are offered for USB adapters. Built-in radios offer their full supported band set, Auto and
Disabled; CardputerZero's built-in set is 2.4 GHz. The helper's USB-only permission boundary is unchanged.

If the status says the **radio helper needs updating**, finish and save the drive, close Quartermaster and any
other Quartermaster sessions, then install the current package and reopen it. The app and helper must come from
the same package. If it still reports an old helper, restart the device after saving and closing the apps.
**Radio busy; retrying the selected bands** means another scan is in flight; it retries without changing the
assignment. A missing-helper or permission message identifies the install/restart action that is needed.

Assignments follow the radio's permanent address, then its USB serial when available, rather than assuming that
`wlan0`, `wlan1` or `hci0` always belongs to the same device. Without those identifiers, the preference follows its
physical connection. Unplugged assignments stay listed and can be removed with **Auto**. A selected Bluetooth
controller that is unplugged does not silently switch to another controller.
If two physical devices report the same identity, an explicit assignment is refused until they can be distinguished.
These choices govern Quartermaster's scan requests; other applications and OS background scanning remain separate.

For a hardware coverage test, **USB monitor mode > Debug all USB** temporarily gives each eligible disconnected
USB monitor a full sweep of its enabled bands. It preserves these saved assignments, Disabled radios and internet
connections. Return to **On** or **Off** to use the normal preferences. The [debug guide](deep-scan.md#usb-monitor-debug)
explains the additional load and how to compare planned channels with actual visits in Diagnostics.

## 6 GHz

To scan 6 GHz, look for **6 GHz** in the adapter's supported bands on the Hardware screen. The **MediaTek MT7921AU** and **MT7925U** are examples. A Wi-Fi 6 or Wi-Fi 7 label alone does not specify the bands enabled for that model and country. The CardputerZero's built-in Wi-Fi covers 2.4 GHz.

In the United States, 6 GHz may only be scanned by listening: the adapter waits to hear each network instead of calling out to it. Linux enforces this rule, and Quartermaster leaves it alone.

With **All adapters listen > Auto** or **Off**, [Deep scan](deep-scan.md) retains ordinary coverage when
there is only one 6 GHz adapter. **All USB** and **Debug all USB** can instead use that eligible,
disconnected adapter for passive monitoring. These explicit choices still protect internet connections.

## "Driver CD" adapters

Many cheap Realtek adapters first show up as a small disc with a Windows driver on it, not as Wi-Fi. Quartermaster installs **usb-modeswitch**, a small tool that switches most of them to Wi-Fi by themselves after a few seconds.

If one stays a disc, the Hardware screen says "Wi-Fi adapter in setup mode. It shows as a driver disc. Replug it." If replugging does not help, the tool does not know that model yet. For the RTL8192FU disc (USB id `0bda:a192`), run this once in a terminal:

```sh
sudo usb_modeswitch -v 0bda -p a192 -K
```

## Firmware

Most adapters need a small file called firmware to start. The install brings the firmware packages for MediaTek Wi-Fi 6 chips, Realtek and Atheros (firmware-mediatek, firmware-realtek, firmware-atheros).

The **MT7601U, MT7610U, MT7612U** and **Ralink** adapters need **firmware-misc-nonfree**, which the CardputerZero image leaves out. Quartermaster does not install it for you, so that its own install never fails when that package cannot be fetched. Install it once, while online:

```sh
sudo apt install firmware-misc-nonfree
```

Then unplug the adapter and plug it in again. The Hardware screen names the package when one is missing: "Firmware missing. Install firmware-misc-nonfree." If it says "Firmware missing. This system needs newer firmware.", the package is there but too old for this adapter.

## Which adapters can listen (for Deep scan)

Quartermaster 1.5.6 includes [automatic USB monitor mode](deep-scan.md#automatic-usb-monitor-mode)
to every enabled channel reported by the adapter, including non-preferred 6 GHz channels.
Select **USB monitor mode On**, **All adapters listen All USB**, and **Monitor adapter Auto** to use each capable USB
radio during a wardrive or Recon. This mode checks the driver's reported monitor capability, including drivers
outside the list below. It preserves internal Wi-Fi and connected USB adapters. Ordinary scanning resumes if
monitor setup fails. Upgrades preserve existing saved settings; monitor mode remains optional.

[Deep scan](deep-scan.md) needs an adapter whose driver supports monitor mode (listening to all radio traffic). Quartermaster uses it with:

- MediaTek MT7921AU, MT7925U, MT7612U and MT7610U,
- Realtek RTL8812BU / 8822BU and RTL8811CU / 8821CU,
- Atheros AR9271.

Normal wardriving needs no monitor mode. Every adapter marked Yes above scans normally.

## Recommended

- **Wi-Fi:** an MT7921AU adapter, such as the HackerGadgets AC1200 USB-C WiFi Card, for 2.4, 5 and 6 GHz in one.
- **Simple extras:** TP-Link Archer T2U or T3U, TP-Link Archer TX10UB Nano, RTL8811CU nano adapters.

## How many adapters?

See [Power and USB hubs](power.md#how-many-adapters).

## On a DIY Raspberry Pi

**Kernel version.** On a DIY Pi, run `uname -r` to see which Raspberry Pi OS kernel is running. Mainline Linux gained drivers for the MT7925U in 6.7, the RTL8812AU and RTL8811AU / 8821AU in 6.13, the RTL8814AU in 6.15, and the RTL8851BU and RTL8852BU in 6.17. Distribution kernels can backport drivers. For the Realtek AU, CU and Wi-Fi 7 models above, the Hardware screen uses the installed driver list to check your adapter's USB ID.

**The built-in Wi-Fi** of a Zero W, Zero 2 W or 3B covers 2.4 GHz. A 3B+ or 4B also covers 5 GHz. None of them covers 6 GHz. For 6 GHz, add an MT7921AU or MT7925U adapter, and set the Pi's own Wi-Fi country. See [Getting the most networks](more-networks.md#on-a-diy-raspberry-pi).

**Firmware and driver discs.** The Pi package brings the same firmware packages and the same **usb-modeswitch** as the CardputerZero package. When an adapter needs **firmware-misc-nonfree** and the Pi does not have it, the Hardware screen names it. Install it as shown above.

**On a Zero,** there is only one USB port for data, so the adapters go on an OTG hub. See [Power and USB hubs](power.md#on-a-diy-raspberry-pi).
