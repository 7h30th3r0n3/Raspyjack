# Missing 6 GHz on a USB adapter

[Back to the guide](README.md) · [Wi-Fi adapters](wifi-adapters.md)

Quartermaster uses the same Wi-Fi capability checks and radio helper on CardputerZero and DIY Raspberry Pi installations, including the RaspyJack payload. One eligible tri-band USB adapter can scan 2.4, 5 and 6 GHz. A second USB adapter is not required to enable 6 GHz.

The adapter, its driver and firmware, and the operating system's regulatory settings must all permit those frequencies. Installing a newer Quartermaster package does not replace the running kernel or enable channels that Linux marks disabled. A Wi-Fi 6 label also does not necessarily mean 6 GHz support; check the exact adapter model and chip.

## Check the app first

1. Open **Settings > About** and note the Quartermaster version. RaspyJack installs its bundled Quartermaster source, so updating the standalone app and updating RaspyJack's payload are different operations.
2. Open **Hardware** and select the USB adapter. Check that it is present, has a driver, and is receiving completed scans. A band badge describes its current scanning role; it is not the complete physical capability report.
3. Open **Settings > Diagnostics** and find **Wi-Fi availability**. Starting with 1.5.13, this lists each radio's driver, USB product ID, OS Wi-Fi country, and counts of enabled and disabled channels for 2.4, 5 and 6 GHz.
4. Check **Radio assignments**. Auto permits all enabled supported bands. A deliberate band limit or Disabled selection can exclude 6 GHz. Preserve your preferred Monitor setting; enabling Monitor is not a required repair for missing 6 GHz.

| Diagnostic result | Meaning and next step |
| --- | --- |
| **6 GHz: Enabled** | Linux reports at least one enabled 6 GHz channel. This is permission to use it, not proof that a nearby access point was received. Check the live scan status and a known nearby 6 GHz network. |
| **6 GHz disabled by Linux** | Linux reports 6 GHz frequencies but marks all of them disabled. Check the OS country, driver and firmware. Quartermaster does not bypass that restriction. |
| **6 GHz not reported** | The current driver report contains no 6 GHz frequencies. Confirm the exact model, chipset, USB ID and driver support before assuming it is a tri-band device. |
| **Unknown** | A current capability or regulatory report could not be obtained. It is not evidence that the adapter lacks 6 GHz. Check again after the adapter finishes starting, then inspect the OS diagnostics below. |

Regulatory information is read in the background and cached for up to a minute. A radio-specific domain takes precedence over the global domain. A failed refresh is shown as unknown rather than retaining an old country as a current fact. Opening Diagnostics does not start a scan or change the country.

## Set the operating system's actual Wi-Fi country

**Quartermaster's Settings > Country controls node and LoRa rules and some monitor planning. It does not set the Linux Wi-Fi regulatory domain.** On a DIY Raspberry Pi, use the operating system's Wi-Fi country configuration and select the country where the device is actually operating. Raspberry Pi OS provides this through its configuration tools, including `raspi-config` where installed. Other images may provide their own network settings.

The global `00` domain is the world domain. It may leave some frequencies unavailable. Setting the correct country is a diagnostic step, not a guarantee: a self-managed driver or device firmware can impose its own restrictions. Do not select another country or disable the driver's regulatory controls to expose channels. See the [Raspberry Pi configuration documentation](https://www.raspberrypi.com/documentation/computers/configuration.html).

Linux distinguishes **disabled** channels from enabled channels marked **no IR** (no initiating radiation). Quartermaster excludes disabled frequencies and retains enabled passive-scan frequencies. The driver enforces whether a particular scan may transmit probes or must listen. A passive channel can take longer to discover a network; it should not be treated as unsupported merely because it has `no IR` in the driver report.

## Read-only OS checks

These commands inspect the current state. They do not set a country, change an interface mode, stop NetworkManager or restart a radio:

```sh
uname -r
iw dev
iw reg get
lsusb
lsusb -t
```

Use the `phy` number associated with the USB adapter in `iw dev` for the next command. For example, if it belongs to `phy1`:

```sh
iw phy phy1 info
```

Look for 6 GHz frequencies, their disabled or passive flags, and the driver bound to the USB device. Interface numbers such as `wlan1` can change after a replug; match the physical radio rather than assuming that a number always identifies the same dongle. If a command needs permission on your image, run that read-only command with `sudo`.

If Linux enables 6 GHz but scans fail, preserve the exact Quartermaster status, driver name, running kernel version and firmware package version. A driver can advertise channels and still reject a scan. A connected adapter carrying the internet route stays under NetworkManager rather than being taken away for exact channel sharing. Its independent scans do not promise a particular frequency schedule. See [channel priority and sharing](channel-priority.md).

## RaspyJack and standalone installations

For standalone DIY, install the matching **Quartermaster Pi** package or current DIY image. For RaspyJack, update the payload source as well as its launcher integration. The payload builds its bundled Quartermaster snapshot; it does not automatically replace that snapshot with the newest GitHub release.

Both packages include the same radio helper and Wi-Fi capability handling. Neither requires Scout-specific files for USB Wi-Fi. Updating the app preserves the separate operating system, kernel, firmware and regulatory configuration. An older image can therefore need an OS-supported driver or firmware update even after Quartermaster itself is current. Use the image maintainer's supported packages rather than copying a kernel module built for a different kernel.

## What to include in a report

Stop and save the recording, then export **Settings > Diagnostics** using the on-screen Export action. This report includes bounded channel counts and regulatory status without network names, coordinates, raw regulatory output or adapter serial numbers. Include the Quartermaster version, whether it was opened from RaspyJack, the DIY image/version, the adapter model and USB ID, and whether a known 6 GHz access point is nearby.

Review terminal output before posting it publicly. `iw dev` and other general system commands can contain interface identities. Do not attach API keys, full recordings or location data to diagnose an unavailable band.

The automated coverage checks validate single-adapter eligibility, passive 6 GHz frequencies, disjoint USB assignments and matching package contents. They do not establish reception on every DIY image or driver. Reports where the underlying OS state has not been supplied remain unconfirmed.
