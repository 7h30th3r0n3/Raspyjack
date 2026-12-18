# HG HAT on a Waveshare DIY Quartermaster

Experimental support from 1.5.4 for the **Raspberry Pi Zero 2 W** with the **Waveshare 1.44inch LCD HAT
(st7735-128)** or **1.3inch LCD HAT (st7789-240)**. Use the 1.5.6 Pi package or images. Physical acceptance is still pending.
CardputerZero and R36MAX do not offer or activate this profile.

## What works through each connection

| Part | Connection | Quartermaster integration |
| --- | --- | --- |
| HG GPS | CH340 USB serial, normally 9600 baud | Existing NMEA discovery, fix validation and geotagging; choose GPS source **Auto** |
| Wi-Fi/Bluetooth | Onboard USB hub | Existing Linux adapter discovery and scanning; use **HUB** mode |
| Battery controller | I2C bus 1, address 0x50 | Opt-in battery percentage, charging, cell voltage, external power and USB mode readings |
| PCF85063A clock | I2C bus 1, address 0x51 | Linux RTC overlay; the status page identifies the RTC by its driver |
| 18650 carrier | Battery connection to the HG HAT | Powers the assembly; follow HG's cell and polarity specifications |

The vendor guide identifies the wireless module as M7921AU1 and lists 2.4/5 GHz. Some MT7921AU
devices expose 6 GHz through `mt7921u`. Quartermaster uses the bands the installed driver reports;
it does not infer 6 GHz from the board name. Check **Hardware** and `iw list` on the assembled
unit. Keep the correct regulatory country set. No country or channel restriction is bypassed.

The supplied files identify I2C on the Pi's normal GPIO2/3 bus, the controller interrupt on GPIO22
and the RTC interrupt on GPIO23. These are separate from the Waveshare SPI/display and button
pins. This initial integration polls status and does not claim either interrupt. The physical
stack, connector clearance and power delivery still need bench verification.

## Install on a Quartermaster DIY image

Use the HG board's assembly guide with all power and the battery disconnected. Fit the GPS and
Wi-Fi antennas to their matching connectors. Keep USB in **HUB** mode for wardriving. On the
Zero 2 W, HG's guide says its Zero/Zero W USB mode daemon is not needed.

Do not run the Pwnagotchi installer on Quartermaster: its plugin, service paths and USB setup
belong to a different application. Quartermaster reads the GPS itself; a second GPS plugin must
not open the same serial port.

After installing the 1.5.6 Pi package:

1. Stop any active drive. SSH into the Pi over its normal network connection.
2. Enable I2C and grant the image's application account access:

   ```sh
   sudo raspi-config nonint do_i2c 0
   sudo usermod -aG i2c _quartermaster
   ```

   Ready Quartermaster images use `_quartermaster`. A manual installation may run the service
   under another account; grant the group to that account instead. The Pi package already
   depends on `python3-smbus` or `python3-smbus2`.
3. For the RTC, back up the boot configuration and open it:

   ```sh
   sudo cp -an /boot/firmware/config.txt /boot/firmware/config.txt.before-hg
   sudo nano /boot/firmware/config.txt
   ```

   On an older installation whose configuration is `/boot/config.txt`, use that path instead.
   In an effective `[all]` section, ensure these lines are present once:

   ```ini
   dtparam=i2c_arm=on
   dtoverlay=i2c-rtc,pcf85063a
   ```

   Keep existing SPI/display settings. If another RTC overlay is already configured, resolve
   that configuration before adding a second one at address 0x51. This uses Raspberry Pi's
   standard RTC overlay, not HG's interrupt/wake overlay. Scheduled power-on is not qualified.
4. Reboot:

   ```sh
   sudo reboot
   ```

5. In Quartermaster open **Settings > WAVESHARE DIY > Expansion board**, select **HG HAT
   (Zero 2 W)**, then relaunch Quartermaster. A star beside the choice means a relaunch is pending.
   On a ready image, after stopping any drive, relaunch over SSH with:

   ```sh
   sudo systemctl restart quartermaster@_quartermaster.service
   ```

6. Open **HG board status**. Check the percentage against the board, cell voltage, charging
   indicator, **HUB** mode and the detected RTC. **GPS: Fix** refers to Quartermaster's active
   GPS source, and **USB Wi-Fi** counts all detected external adapters, not just the HG module.
7. Leave **GPS source > Auto** and verify a fresh fix outdoors. Check the onboard Wi-Fi adapter
   in **Hardware**. Existing Wi-Fi band, Bluetooth, logging and alert settings remain available.

## Initialise and verify the RTC

Read the RTC name from **HG board status** or run:

```sh
grep . /sys/class/rtc/rtc*/name
date -u
timedatectl status
```

Only after the system time is correct, write it to the **HG clock's** device. If the status screen
identifies `rtc0`, use:

```sh
sudo hwclock --systohc --rtc=/dev/rtc0
sudo hwclock --show --rtc=/dev/rtc0
```

Use `/dev/rtc1` instead if that is the HG clock. A clock being detected does not prove its time
is valid. Verify the time again after a reboot without a network, then after removing main power
with the RTC backup supply fitted. Quartermaster does not set the RTC or schedule wake alarms.

## Battery behaviour and limits

HG status is read on the existing hardware worker every five seconds. Reads require the selected
Waveshare profile, a Zero 2 W model and the controller signature `0x6c` at register `0x08`.
Invalid readings and failed reads are not interpreted as zero battery; the battery indication is
removed until a valid read returns. Status also marks old samples as stale.

The percentage feeds the existing DIY battery display and protection: sustained low battery
checkpoints the drive; the existing near-empty path closes Quartermaster after saving. This does
**not** shut down Linux or cut HG power. No MCU shutdown timer or USB-role register is written.
Before powering down normally, stop/save the drive and run `sudo systemctl poweroff`, then wait
for Linux to halt before using HG's power controls. Do not rely on the new integration for
unattended battery shutdown until the complete shutdown sequence has been qualified on hardware.

HUB and OTG share one USB data path. Switching to OTG removes onboard GPS, Wi-Fi/Bluetooth and
hub peripherals. Stop the drive before changing modes. Keep **Power guard** enabled while checking
current capacity and brownouts; an 18650 cell does not establish the available USB current by itself.

## Rotate for antenna placement

On either Waveshare image, **Settings > WAVESHARE DIY > Display rotation** offers **0, 90, 180
and 270 degrees**, clockwise relative to the original view. It applies immediately and is saved.
The GPIO joystick follows the rotated picture. K1/K2/K3 and the joystick press keep their actions;
USB keyboard arrows remain ordinary screen directions. The native 128x128 or 240x240 layout is
preserved. Rotation also applies while Quartermaster uses a RaspyJack HAT connection; it does not
change the parent application's settings.

Set **0 degrees** to restore the original view. If needed, stop the application and change only
`hat_rotation` to `0` in its existing `config.json`; preserve all other settings and upload keys.
On a ready image the file is `/var/lib/quartermaster/.config/quartermaster/config.json`.

## Acceptance before a stable image

1. Test all four orientations on both displays, including held joystick directions, USB keyboard,
   startup animation, menus, warnings and saved settings after restart.
2. Verify HG identity and battery readings on battery, charging and external power. Disconnecting
   the read path must show unavailable status, not a fabricated 0% reading.
3. Verify fresh GPS fixes, GPS disconnect/reconnect and Linux-reported Wi-Fi bands in HUB mode.
4. Check RTC time across offline boots. Test a normal Linux shutdown before qualifying power-cut
   or alarm features separately.
5. Record a sustained drive while watching CPU use, GPS age, USB resets and saved files. Repeat
   with the board set to **None** and with the default CardputerZero package.

To stop HG telemetry, choose **Expansion board > None** and relaunch. The USB radio and GPS can
still be discovered normally. The clock overlay remains an OS setting; remove only the HG RTC
line if you no longer want that driver, leaving I2C enabled if another peripheral needs it.

## Reference and credit

Hardware information and register definitions were reviewed from **HG's Pwnagotchi HAT package
supplied by Viller**, including `user-readme-en.md`, `pwnagotchihat.py` and `HG-pcf85063a.dts`.
The supplied plugin declares GPL3 and credits jayofelony. Quartermaster's integration is a small
reader of that documented interface, with its own existing GPS, Wi-Fi and UI components; it
does not redistribute the vendor installer or bundled binary packages.

- [Raspberry Pi RTC overlay reference](https://github.com/raspberrypi/firmware/blob/master/boot/overlays/README)
- [DIY installation and controls](diy.md)
