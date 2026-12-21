# Pingequa Companion on CardputerZero

This document covers the optional host integration for Pingequa's ESP32-C5
Companion firmware on Scout Cap. It is a separate transport from the existing
Quartermaster Scout FLOW2 firmware. Installing Quartermaster does not select
it, change the boot configuration, change a saved node, or flash Scout.

This integration is an **experimental host candidate, disabled by default**.
The distributed package uses the Python SYNC-2W transport. It does not include
the timing-qualified native runtime and constrained worker launcher used in
separate hardware tests. The distributed Python transport has not passed
equivalent sustained-traffic acceptance.

**Keep a working FLOW2 installation on FLOW2 for this release.** Do not migrate
it using the application package and Companion firmware alone. Software tests,
firmware builds and a successful connection on a separately prepared host do
not establish that a fresh package installation has passed GPIO timing, hub
traffic, GPS coexistence or recovery testing. The migration procedure remains
available for controlled engineering evaluation.

## Firmware and attribution

Pingequa Labs provides the Scout Cap hardware, the Companion firmware and the
MIT-licensed SYNC-2W host transport. Quartermaster retains the transport's
license and origin record with the vendored source.

* [Pingequa Scout Cap product information](https://www.pingequa.com/products/cardputer-adv-scout-cap)
* [Pingequa Companion repository](https://github.com/pingequalab/esp32-c5-companion)
* [Upstream v0.4.0-rc3 release](https://github.com/pingequalab/esp32-c5-companion/releases/tag/v0.4.0-rc3)
* [Native Quartermaster hub contribution, draft PR 1](https://github.com/pingequalab/esp32-c5-companion/pull/1)
* [Reviewed hub protocol and limitations](https://github.com/valleytechsolutions/esp32-c5-companion/blob/6ba6936807d00be159541f8cd64d9cb1192e6c97/docs/QM_HUB.md)

The companion hub candidate is pinned to source commit
`6ba6936807d00be159541f8cd64d9cb1192e6c97`. The upstream release alone does
not contain that draft hub extension. The source reports firmware version
`0.4.0-rc` in its Quartermaster HELLO, even though the upstream release tag is
`v0.4.0-rc3`. The host checks the advertised board, factory identity and
required capabilities as well as this version. A version string or a saved
approval marker is not proof that a board contains a particular binary.

## Separate C5 and GPS connections

| Function | CardputerZero pin or resource | Scout connection | Host policy |
| --- | --- | --- | --- |
| C5 synchronous clock and host data | BCM7 | C5 GPIO6 | Only the approved companion worker may drive it |
| C5 return data | BCM22 | C5 GPIO7 | Input on the Pi |
| GPS receive path | BCM14 and BCM15, `/dev/serial0` | Scout GNSS UART | Existing GPS implementation keeps ownership |
| Protected header pin | BCM23 | Legacy reset or top-header mux | Must remain input |
| Header 5 V | `ext_5v_out` | Scout supply | Existing Hardware power controls remain responsible |

SYNC-2W does not turn the C5 data pins into a hardware UART. It negotiates a
synchronous transport over the two C5 header wires. GPS continues to use its
existing UART. The host integration does not open the GPS port, reroute its
pins, supply coordinates through a fake GPS stream or power-cycle the whole
cap during link recovery.

The host creates a private worker for the active Scout connection. This is
not an always-running public `/run/ttySCOUT0` service. A newly opened transport
must establish a fresh Quartermaster session. Receiving data from an old
session does not establish that a new channel assignment is active.

The approval marker selects this experimental connection and reserves its
header contacts. It does not install or qualify a different timing runtime.
Preserve the matching software and recovery records for a separately prepared
host before changing its application package.

**Timed Wi-Fi observations require matching firmware and fresh evidence.**
The optional `obsclock1` extension puts the source scan interval, source boot
identity and negotiated session in one checksummed record. Correlated clock
samples let the host map that interval to its own monotonic history even when
the record has waited in the C5 or hub queue. The source interval is not
rewritten during relaying. See the [wire contract](../firmware/PROTOCOL.md#observation-clock-evidence-obsclock1).

Each source needs two consistent fresh samples. The host includes request
roundtrip, millisecond quantization and an explicit 10,000 ppm clock-rate
assumption in the interval bounds. It retains the one-second placement
uncertainty ceiling and 15-second maximum observation age. It does not attach
the current GPS position to a delayed sighting. Historical GPS must also
satisfy the existing position checks. A broad firmware scan can produce an
interval too wide to place; the host does not conceal that by substituting a
midpoint. No scan dwell or channel policy is changed to make timing pass.

Probes share a maximum four-per-second budget per physical connection, with
one outstanding request, fair rotation across sources and roughly two-second
refreshes. Busy or slow links can lose timing eligibility without receiving
invented positions. Stale session, future and provably old records are rejected.
Otherwise unresolved observations remain unplaced with unknown age. BLE and
legacy leaves behind Companion remain unplaced because this extension does
not establish their RF observation time. Existing upload eligibility rules
still apply. The transport's `placement=unverified` field describes transport
evidence, not the result of this per-record application/GPS evaluation.

These checks are implemented and tested in software. Their rate assumption,
real queue behavior and GPS coexistence still require physical acceptance.

## Why a working FLOW2 setup cannot be switched automatically

The existing Quartermaster Scout profile uses `rpi-fw-uart`, normally exposed
as `/dev/ttyRFU0`, and a separate framing protocol. The firmware UART and
SYNC-2W must not own BCM7 and BCM22 at the same time. A disabled-looking UART
device or a failed connection is not enough evidence that the pins are free.

The new host preflight checks the CardputerZero hardware, top-header mux,
power state, firmware-UART device and driver state, device tree and existing
SPI pin ownership. SPI chip select on BCM7 is also a conflict. The companion
profile refuses to start when any required evidence is missing or conflicts
remain. It never resolves these conflicts by unloading drivers, changing a
pin mux, detaching a display or editing boot files on its own.

The existing FLOW2 approval is `/etc/quartermaster/scout-gpio.json`. The new
companion approval is `/etc/quartermaster/scout-companion.json`. A host with
both markers is not a supported setup. The old marker must be retired by its
existing setup workflow, and the host must boot into a separately reviewed
configuration that frees the C5 pins while retaining display, keyboard, GPS,
audio and ordinary USB behavior. Removing a marker alone does not release
hardware ownership.

The [Companion migration guide](Scout-Companion-Migration.md) provides an
explicit transaction for the pinned CardputerZero image, with protected
firmware/host backups, a reservation-only one-time boot trial, separate
detached and seated boot acceptance, later normal-boot verification and
rollback. It is not a generic recipe for arbitrary images. Its commands do
not reboot, drive pins, open GPS or flash Scout. Preserve the working setup
and recovery receipt throughout the separate firmware and host procedure.

For developers preparing that migration, the existing
`tools/scout_gpio_trial/scout-header-reserve.dts` describes the reservation
part: keep the display on SPI CS0/BCM8, remove BCM7 from `spi0_cs_pins`, and
disable `spidev1` and the auxiliary `gpio-spi-cs` owner. A Companion boot
profile needs that reservation without the FLOW2 `rpi-fw-uart` directive.
This identifies the required configuration difference; it is not an
instruction to edit a working host or reuse an existing setup receipt after
changing the files it owns. Verify the new device tree and register pin
functions after a controlled boot before approving the transport.

## Read-only readiness check

With Quartermaster and recording applications closed, the packaged command
is:

```sh
cd /usr/share/APPLaunch/apps/quartermaster && sudo python3 tools/scout_companion_setup.py --check
```

This reads prerequisites. It does not open GPIO, flash Scout, change system
settings, create a marker or start the companion worker. Failure messages
identify a prerequisite to review. Do not bypass a reported ownership
conflict. A successful check establishes only that the inspected host
prerequisites passed at that time. They are checked again when connecting.

## Explicit approval after host preparation

Only after a separately reviewed host migration and installation of the
reviewed Scout firmware, the administrator can approve this profile:

```sh
cd /usr/share/APPLaunch/apps/quartermaster && sudo python3 tools/scout_companion_setup.py --approve --firmware-source 6ba6936807d00be159541f8cd64d9cb1192e6c97
```

Approval checks that applications are closed, no boot trial is pending, the
old FLOW2 marker is absent and the transport prerequisites pass. When an
owned migration exists, its normal-boot verification and unchanged artifacts
must also pass. Approval writes
one exact root-owned marker with mode 0644 under a protected
`/etc/quartermaster` directory. It uses the same administrative transaction
lock as the existing Scout setup. It does not overwrite another profile or
infer approval from ordinary saved preferences. Repeating approval on an
unchanged valid setup leaves the marker unchanged.

While this approved Companion profile is active, Quartermaster reserves the
top connector for Scout before starting its ordinary accessory controllers.
Top port USB, competing top-board controls and Cap LoRa probing are paused.
Their saved preferences are retained; a saved USB preference of On does not
enable USB routing while Scout owns these contacts. The app does not force
an already active USB mux back to GPIO. If a previous application changed
that routing, close it and restore the verified GPIO setup before connecting
C5. The normal Companion preflight still requires the mux to be OFF.

To withdraw only this approval with Quartermaster closed:

```sh
cd /usr/share/APPLaunch/apps/quartermaster && sudo python3 tools/scout_companion_setup.py --revoke
```

Revocation removes only an unchanged marker owned by this integration. It
does not restore a previous boot configuration or reflash the cap. Those
operations belong to the recorded migration and rollback procedure. The
tool refuses to replace or remove an unknown or edited approval marker.

## Scanner and hub roles

Quartermaster's existing node controls remain the place to choose a role.
In Scanner role, the companion receives a local scan plan within the C5's
supported and enabled Wi-Fi bands and Bluetooth capabilities. A C5 does not
support 6 GHz. A hub has a different job: it stays on the configured 2.4 GHz
ESP-NOW home channel and forwards compatible native Quartermaster leaf
records. It does not simultaneously run its own local Wi-Fi or Bluetooth
scan. GPS can continue independently in either role.

The hub extension supports existing native Quartermaster direct leaves.
Positioned Wi-Fi records through the Companion hub require the separate
native `obsclock1` leaf candidate and current clock evidence. Older leaves
can deliver records but remain unplaced through Companion. Channel sharing
separately requires `coord1` and fresh ownership receipts.
ESP-NOW support in unrelated firmware does not make that firmware a
compatible leaf. Companion AIR leaf mode, multi-hop routing and third-party
protocol translation are not implemented by this contribution.

The reviewed Arduino ESP32 3.3.12 configuration permits seven encrypted
ESP-NOW peers. The larger portable registry is not a promise of more
simultaneously connected peers. A different SDK configuration and physical
acceptance would be needed to establish a larger usable cluster.

A transport reconnect must renegotiate the session and obtain fresh
identity, role and assignment evidence. A prior Live label, GPS fix or hub
queue entry cannot prove the C5 is still connected. GPS can remain locked
when the C5 link fails because they have separate transports. The host must
release stale C5 coverage so remaining radios can take over appropriate
work, then establish fresh evidence before crediting a returning C5 or leaf.

## Firmware installation and acceptance

Flash the Scout only while detached from the CardputerZero and connected by
its own USB data cable. Do not dual-power it. Preserve a verified backup of
the current firmware and settings first. A hub test requires the separately
built Scout board image containing the hub contribution, not an arbitrary
C5 image or the unchanged upstream release. The host setup tool neither
downloads nor flashes firmware.

After the separate host migration and firmware installation are ready for
testing, disconnect Scout USB, fit the cap with the CardputerZero fully off,
then boot with Scout USB empty. Check these stages independently:

1. Normal launcher, display, keyboard, sound and internal internet connection.
2. GPS acquisition and a stable fix through the existing GPS path.
3. One Scout identity in My nodes and a verified C5 link through the top connector.
4. Scanner role with known Wi-Fi observations, normal saved recordings and GPS retained.
5. Hub role with one compatible powered wireless leaf, explicit pairing,
   fresh leaf identity, counts and records, and no local companion scan.
6. Stop, save, close and reopen. Confirm serial and GPIO ownership is released,
   GPS remains usable and stale records do not receive a later position.
7. USB Wi-Fi addition/removal and C5 connection recovery while other radios
   continue, followed by a multi-hour run and review of saved records.

Host tests, package checks and firmware builds should pass before these
steps. Physical pass/fail evidence must be recorded separately. Until it is
available, describe this integration as a candidate rather than established
replacement support for existing Scout installations.

## Other C5 boards and future node firmware

Companion can provide a shared source base for supported C5 boards, but each
board still needs its own image. Scout wiring, safe pin states, LEDs and
partition layout cannot be inferred from the C5 chip identity alone. A
Companion image is not an in-place update for the existing Quartermaster Node
partition layout. Detected Companion C5 boards are therefore excluded from
the bundled native node updater.

The reviewed firmware implements wired scanning and a direct native
Quartermaster hub. It does not implement the native Quartermaster wireless
AIR leaf role, multihop relay or the native hub's third-party wireless
protocols. Its separate background ESP-NOW broadcast is not native leaf
pairing. Existing Quartermaster leaf firmware remains necessary for this
hub candidate. Migrating every C5 node before those wireless roles are
implemented would remove existing functionality. Matching native leaf timing
is a separate candidate; the bundled node updater is not replaced by this
host update.

Other ESP32 families need their own hardware abstraction and builds. The
currently supported C3, C6 and S3 node images remain 2.4 GHz devices; only C5
nodes can receive 5 GHz work, and none of these node chips supports 6 GHz.
Generic USB integration does not expand Scout GPIO support beyond the
CardputerZero image.

## Other host platforms

The Scout GPIO connector, companion approval tool and vendored SYNC-2W
transport are included only in the CardputerZero package. Waveshare DIY and
other Quartermaster variants retain their existing generic ESP32 USB node
support. They do not receive this Scout GPIO setup or its platform-specific
connection controls.
