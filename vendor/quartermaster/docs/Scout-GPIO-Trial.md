# Scout Cap GPIO identification trial

This optional developer procedure enables a **single-boot factory identification check** for PINGEQUA Scout Cap
on the tested CardputerZero profile. It does not enable GPIO scanning, ESP-NOW hub traffic or GPIO flashing.
Start with the [Scout Cap guide](Scout-Cap.md) for the available connections, firmware choices and vendor links.

This page preserves the reproducible factory-firmware trial introduced with Quartermaster 1.5.6. It is not
the setup procedure for the separate [GPIO FLOW node image](Scout-GPIO-Flow.md). Factory identification uses
115200 baud; the tested FLOW exp.3 C5 link uses 38400 baud. The GPS connection is independent of both.
Do not use this trial to infer that a node-data profile or persistent normal-boot setup has been enabled.
For the opt-in setup included with Quartermaster 1.5.7, use the
[FLOW installation and rollback guide](Scout-GPIO-Flow.md#first-installation-on-cardputerzero) instead.
Remove a staged trial through its owning helper and boot normally before enabling persistent setup.

## Supported trial profile

The tested combination is CardputerZero with Raspberry Pi Compute Module 0 Rev 1.0, kernel
`6.18.39+rpt-rpi-v8`, the matching CardputerZero v5 display overlay and Raspberry Pi firmware UART overlay,
and Pingequa factory firmware `1.1.0`. The application also checks the UART mapping, display binding and GPS
clock before sending a request. The factory image remains on the cap throughout the trial.

The [trial helper](../tools/scout_gpio_trial.py) checks the kernel, board and overlay identities plus the
ordered boot directives of the tested profile. Comments and whitespace in `config.txt` are allowed. Different
boot directives, vendor overlays or kernels are refused. The helper also refuses an existing firmware UART,
`autoboot.txt`, `tryboot.txt`, its reservation overlay or an existing receipt directory. A failed preflight means
the host needs a separate compatibility review. Keep the checks enabled.

The steps below use the helper from the tagged 1.5.6 source. Quartermaster 1.5.7 also bundles it as a dependency
of the explicit persistent setup tool. Package installation never runs its trial actions. The helper creates
two new boot files only after an explicit `--stage` command. The normal `config.txt` stays byte-for-byte intact.
The helper neither reboots nor opens a UART, controls power or applies a live overlay. An ordinary subsequent
boot uses the original
configuration, as documented by [Raspberry Pi's tryboot mechanism](https://www.raspberrypi.com/documentation/computers/raspberry-pi.html#tryboot).

## Prepare the trial

1. Install Quartermaster 1.5.6. Stop and save any recording, leave Recon, and close Quartermaster to the launcher.
   Use the manufacturer's original Scout firmware `1.1.0`. If a different image is installed, follow the
   [detached USB factory-firmware check and recovery links](Scout-Cap.md#detached-usb-check) first.
2. Power the CardputerZero fully off before seating the Scout. Keep the Scout USB socket unplugged, then
   power the CardputerZero on and reconnect Wi-Fi. Leave Quartermaster closed.
3. In a Linux SSH session on the CardputerZero, obtain the tagged source and the Device Tree compiler.

   ```sh
   sudo apt install git device-tree-compiler
   git clone --depth 1 --branch v1.5.6 https://github.com/valleytechsolutions/Quartermaster.git "$HOME/quartermaster-scout-1.5.6"
   cd "$HOME/quartermaster-scout-1.5.6"
   dtc -@ -I dts -O dtb -o tools/scout_gpio_trial/scout-header-reserve.dtbo tools/scout_gpio_trial/scout-header-reserve.dts
   sudo mkdir -p -m 0700 /var/lib/quartermaster
   sudo python3 -I -B tools/scout_gpio_trial.py --check
   ```

4. Read the result. Proceed only when it reports `checks_passed: true`. The manifest verifies the compiled
   overlay and the installed vendor overlays. A mismatch leaves the boot files untouched. The compiler and
   profile checks are part of this narrow trial and should not be bypassed to make another system match.
5. Stage the two trial files. This command rechecks the host before writing and records ownership under
   `/var/lib/quartermaster/scout-gpio-trial`, accessible only to root.

   ```sh
   sudo python3 -I -B tools/scout_gpio_trial.py --stage
   ```

6. Confirm the result reports `staged-awaiting-separate-tryboot`, then request the one-time reboot explicitly.

   ```sh
   sudo reboot '0 tryboot'
   ```

7. After the normal launcher appears, open Quartermaster and verify the GPS in **Hardware**. Wait for a fresh
   outdoor fix, then open **Node > My nodes > Scout Cap** and press **OK** to check the C5. The expected result is
   **Pingequa 1.1.0** and **Verified at last check**, with the host GPS still working. The
   [Scout guide screenshots](Scout-Cap.md#seated-top-connector-check) show the fields.

## What changes for that boot

The small [reservation overlay](../tools/scout_gpio_trial/scout-header-reserve.dts) keeps the display on SPI CS0,
reserves the unused CS1 connection for the Scout UART and disables the CS forwarder that otherwise owns it.
The trial configuration then loads the operating system's existing `rpi-fw-uart` overlay with host TX on BCM7
and RX on BCM22. GPS remains on its separate BCM14/15 UART. The trial also assigns the ISP to VPU0 for the
firmware UART arrangement. Camera use and sustained radio-data traffic have not been accepted with this profile.

The reservation gives BCM7 and BCM22 to Scout for that boot. Do not stack a GPIO accessory, load another
overlay or enable SPI CE1 equipment that claims those pins. It does not reserve or reconfigure the GPS's
BCM14/15 connection, and it does not change external USB adapters. The application rejects a changed
display/pin mapping rather than attempting to repair it live.

The short identity reply fits the stock driver's receive buffer. Full factory replies and streaming records
need further transport work. The app check verifies identity and returns the cap's UART transmitter to idle.

## End the trial and remove its files

An ordinary reboot ends the active trial and returns to the original boot configuration. If a trial boot
fails to reach the launcher, turn the physical power switch fully off, then on. The one-time flag is cleared
before the trial firmware starts, so that subsequent boot uses `config.txt`.

To remove the staged files, stop and save any recording, close Quartermaster, and run the cleanup from the
same source checkout. It checks both file hashes against its root-owned receipt before removing anything.

```sh
cd "$HOME/quartermaster-scout-1.5.6"
sudo python3 -I -B tools/scout_gpio_trial.py --remove
sudo reboot
```

Cleanup preserves `config.txt` and independently modified files. If a trial file was changed or its receipt
is incomplete, cleanup refuses that removal and reports the mismatch for review. Keep the receipt when
investigating a failed setup. Removing files does not unload an active UART, which is why the normal reboot
finishes cleanup.

The helper intentionally retains its receipt directory. For another trial, use a new root-owned child under
`/var/lib/quartermaster` with `--receipt-dir` on every check, stage and remove command. The normal boot must
have completed before staging again, and existing trial files must already have been removed.
