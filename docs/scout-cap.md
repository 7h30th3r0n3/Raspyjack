# Scout Cap on CardputerZero

RaspyJack can open the installed Quartermaster app for Scout Cap wardriving, then
resume its menu when Quartermaster exits. The Scout's ESP32-C5 uses the top
connector; GPS retains its separate existing connection. This integration is for
the CardputerZero image only. It does not enable Scout GPIO features on either
Waveshare DIY image or other hosts.

The GPIO FLOW transport remains an experimental Quartermaster adaptation. Use
the reviewed firmware and host profile described by its guide; package
installation alone does not configure the top-connector UART.

## Documentation map

| Read this for | Guide |
| --- | --- |
| Installation, daily use, status meanings and troubleshooting | This page |
| Why the integration works, the fixes, source files and validation | [Scout implementation and maintainer guide](scout-cap-internals.md) |
| Exact host setup, detached USB flashing, updates and rollback | [GPIO FLOW installation guide](../vendor/quartermaster/docs/Scout-GPIO-Flow.md) |
| Frame formats, acknowledgement, queue limits and observation time | [GPIO FLOW2 protocol reference](../vendor/quartermaster/docs/Scout-GPIO-Protocol.md) |
| Factory identity checks, the separate USB profile and hardware credits | [Upstream Scout Cap guide](../vendor/quartermaster/docs/Scout-Cap.md) |
| Pinned application source, package rebuilds and notices | [Quartermaster provenance](../vendor/quartermaster/PROVENANCE.md) |

## Hardware and firmware choices

The accepted seated setup uses CardputerZero with Compute Module 0 Rev 1.0,
kernel `6.18.39+rpt-rpi-v8`, the reviewed display and firmware-UART overlays,
Quartermaster 1.5.7, and Scout GPIO firmware `1.3.2-scout-gpio-exp.3`. The C5 link
runs at **38400 baud, 8N1**. A different kernel or image needs a compatibility
review; a newer version number alone does not satisfy the profile checks.

You need the Scout Cap, a USB data cable for detached flashing, and an available
CardputerZero USB host port or a computer for that flash. USB Wi-Fi adapters are
optional receivers; they are not the C5's seated connection. See
[Pingequa's Scout Cap product page](https://www.pingequa.com/products/cardputer-adv-scout-cap)
for the accessory itself. This integration qualifies the CardputerZero route,
not every host listed by the manufacturer.

| Scout firmware | What this integration supports | Connection during use |
| --- | --- | --- |
| Pingequa factory firmware | Separate factory identity/status checks; not the managed Quartermaster GPIO scanner | The specifically prepared factory-check route |
| Quartermaster **Scout Cap USB** | Separate experimental USB node profile | Detached cap's USB connection |
| Quartermaster **Scout Cap GPIO (experimental)** | The seated C5 scanner used in the RaspyJack tests | Top connector, cap's USB socket empty |

All supported firmware installation and recovery paths use the detached cap's
own USB socket. The CardputerZero can perform that USB flash itself; a PC is
optional. There is no supported seated GPIO-only flashing path. First install
or a change of firmware family erases the cap's firmware and settings, so keep
a verified full-flash backup if those settings must be recoverable. This does
not erase the CardputerZero's saved wardrives.

## Open Scout from RaspyJack

1. Install Quartermaster 1.5.13 or newer using RaspyJack's Quartermaster entry or
   the CardputerZero store. If Quartermaster already works with your Scout, keep
   its existing Scout setup and firmware.
2. For a new Scout, follow Quartermaster's
   [GPIO FLOW installation guide](../vendor/quartermaster/docs/Scout-GPIO-Flow.md#first-installation-on-cardputerzero).
   Flash the dedicated **GPIO FLOW** image with the cap detached, using its own USB-C
   socket. Disconnect that USB cable before fitting the cap to a fully powered-off
   CardputerZero. The ordinary Scout USB image and the Pingequa factory image are
   separate from the managed GPIO scanner used here.
3. Complete the guide's explicit CardputerZero host setup once. RaspyJack does
   not change boot configuration, select UART pins, flash the cap, or power-cycle
   GPS when opening the Scout status page.
4. In RaspyJack, open **Payload → hardware → Scout-Cap**. The page shows host setup facts.
   Press **OK** to open Quartermaster, or **Esc** to return. You can also use
   **Payload → reconnaissance → Quartermaster** directly.
5. In Quartermaster, wait for GPS in **Hardware**, then open
   **Node → My nodes → Scout Cap → Connect C5**. Check that **GPIO link** stays
   **Live** and GPS has a fix. A saved Scout entry by itself is not a connection.
6. Select the Scout's scanner role and supported Wi-Fi bands in Quartermaster.
   Start the wardrive, verify the active node count and Scout's own counters,
   then use **Stop + save** and wait for the saved result before quitting.
7. Exit Quartermaster normally to return to RaspyJack. RaspyJack restores its
   display and input handling after the app exits.

The cap's own USB socket stays empty during seated GPIO use. USB Wi-Fi adapters
can continue using the CardputerZero's host ports; they do not replace the
Scout's GPIO transport.

In **Scanner** role, the C5 can use 2.4 GHz, 5 GHz, or both, subject to the saved
band assignment and country restrictions. It cannot scan 6 GHz; supported USB
radios provide that coverage. **Hub** is a dedicated relay role with no local
scan. GPIO hub traffic and geotagged relay recording retain the limitations in
the [GPIO role and timing guide](../vendor/quartermaster/docs/Scout-GPIO-Flow.md#scanner-and-hub-roles).

These are rendered examples with sample state, not photographs or captured
wardrive data. A saved node and a live transport are shown separately:

<p>
  <img src="../vendor/quartermaster/docs/screens/scout-managed-nodes.png" width="320" alt="One Scout Cap entry in My nodes with a scanning status">
  <img src="../vendor/quartermaster/docs/screens/scout-link.png" width="320" alt="Live Scout GPIO link with pending, invalid, abandoned and timing counters">
</p>

## Hardware acceptance

CardputerZero checks on 17 December 2026 used Quartermaster 1.5.7 and the
reviewed GPIO FLOW firmware, with Scout set to Scanner / 5 GHz and its own USB
socket empty. The existing reconnaissance entry opened the app as the regular
user, retained GPS and Scout reception during a recording with a USB Wi-Fi
adapter attached, saved the recording, and returned to a responsive RaspyJack
menu. A second launch connected Scout and GPS again. Process checks confirmed
the app released both serial ports when it exited and RaspyJack regained the
display. The native status page also displayed the actual installed setup and
completed the same recording, save and return sequence. Its three-minute test
saved valid records with no reported GPS loss or scanner errors.

Earlier standalone Quartermaster checks covered the persistent normal-boot
profile, repeated connections and USB adapter removal/reinsertion while
recording. These results apply to the tested scanner setup. They do not qualify
every accessory or power combination, the two Waveshare handoffs, Scout Recon,
or remote wireless-hub traffic. The pinned upstream guides preserve their
release-time acceptance notes; this section records the later integration
checks without changing the released application or firmware.

The 1.5.13 bundle retains the FLOW2 firmware, baud rate and GPS transport. A previously verified Scout connection can recover after supported interruptions during recording, with a two-attempt activity budget. Uncertain sessions retain the quiet wait, and stop or intentional disconnect prevents reopening. The earlier measurements above are not new 1.5.13 RaspyJack hardware acceptance.

The separate [Companion integration](../vendor/quartermaster/docs/Scout-Companion.md) supports PINGEQUA Companion 0.4.1 / SYNC-2W v4. The CardputerZero package includes its Python worker and the constrained native C worker source, with an explicit administrator build/self-test option. Runtime checks decide whether that native worker is eligible; the Python worker remains the fallback. Profile approval, host migration and detached firmware flashing remain explicit. Existing FLOW2 installations are not migrated by installing the package. The passive RaspyJack status page continues to report the existing FLOW2 setup; it does not approve Companion or prove a live connection. Use Quartermaster's live Scout page after following the separate migration guide. This integration has not received a new RaspyJack Companion/hub hardware acceptance run.

## What the native status page means

| Row | Meaning | What it does not establish |
| --- | --- | --- |
| Quartermaster | Version reported by the installed application | Whether newer source has been installed on this device |
| Setup: approved | Quartermaster accepted its fixed, root-owned Scout setup marker | A Scout is seated, communicating, or using that firmware |
| UART: present | The expected host serial device exists as a character device | A live C5 handshake or an available serial connection |
| Kernel: matches profile | The running kernel matches the accepted setup profile | All transport preflight checks have passed |
| C5/GPS live: check in app | Open Quartermaster for actual C5 and GPS status | A cached identity or past GPS fix is current |

An unavailable check is displayed as **not checked**, never as connected. The
page does not issue `PING`, open a serial port, start a scanner, run `gpsd`, change
power rails, or call Quartermaster's general hardware probe. It runs only the
installed app's setup validator in an isolated process under the same normal
login account used for the app handoff. Group-writable, user-owned, or symlinked
installed application code is refused for this check.

If setup is not approved or the UART is missing, use the Quartermaster guide to
review the existing setup. Do not change the working GPS configuration to make
the C5 appear. A matching kernel and marker are prerequisites; Quartermaster's
explicit connection still verifies the host, GPIO route, power, firmware and
transport before reporting a live link.

## Troubleshooting without disturbing GPS

| What you see | Meaning and next step |
| --- | --- |
| GPS locked, but C5 disconnected | GPS and C5 use separate serial connections. Open **My nodes → Scout Cap → Connect C5** and check **GPIO link**. Keep the working GPS source and baud rate. |
| Setup approved and UART present, but no live C5 | These are host-readiness facts. Quartermaster still needs an explicit connection and a matching firmware identity. A marker or serial device alone cannot prove that a cap is seated. |
| Setup not approved, unsupported kernel, or UART absent | Stop/save and close both applications. Follow the guarded host setup guide. Do not edit the marker or bypass model, kernel, overlay or pin checks. |
| Factory firmware identified, but no Scout scanning | The factory check is an identity path. For the managed seated scanner, install the dedicated GPIO image while detached, then follow its host setup and normal-boot procedure. |
| Pending replies is zero | An empty queue can be normal. Check **Live**, fresh status and Scout's received observations. Zero pending replies is not itself a disconnect. |
| A sweep counter stays at zero | Scout's sweep instrumentation is not populated like a USB adapter's. Use live link state and received observations, then inspect a saved recording. |
| Wardrive shows Nodes 0 | A saved row is not an active scanner. Check the connection and **Scanner** role. A relay-only **Hub** is excluded from the scanner count; selecting Hub does not establish remote-node reception. |
| The LOGS screen is visible | This browses saved captures. Start a new Wardrive and verify that its elapsed timer advances before treating it as an active recording test. |
| Scout interrupts when a USB adapter is attached | Stop/save, retain the exact error and link counters, and use the documented recovery procedure. GPS lock alone does not establish the C5 link or rule out all power problems. The accepted USB replug test is not a guarantee for every adapter/hub load. |
| Interrupted / Recovery required | The exchange ended in an uncertain state. In Quartermaster 1.5.8 or newer, Stop + save, then open **Connection status → Recover C5** to wait for the previous session to expire and verify a fresh connection. Recovery can fail safely; it does not reset the cap or change the GPS connection. Do not repeatedly press Connect, drain the UART, reset counters or change serial speeds. Follow the [GPIO recovery instructions](../vendor/quartermaster/docs/Scout-GPIO-Flow.md#if-the-link-is-interrupted). Closing and reopening alone is not a guaranteed firmware recovery. |
| Session limit reached | The GPIO protocol has a 65,535-native-record session limit, including status/control records as well as observations, and a separate command limit. The host stops without wrapping or replaying. Eligible recording-owned connections can use bounded automatic recovery; save before manual **Recover C5** if the budget is exhausted or user action is required. There is no proactive renewal before the limit, so a recovery gap remains possible. |
| UART clock warning | This concerns the host timing used by the GPIO UART, not the system date or network-time setting used for uploads. Follow the connection error and recovery guidance; changing GPS baud or NTP cannot repair this serial transfer. |
| The launcher does not appear after fitting the cap | Move the host's physical switch fully OFF, disconnect external power, and remove Scout with its USB unplugged. Check the host alone, then use the owning setup helper's [rollback procedure](../vendor/quartermaster/docs/Scout-GPIO-Flow.md#updates-and-disabling-the-host-setup). Do not repeatedly reflash the cap to repair an unknown host boot problem. |

Always stop and save before changing hardware. A software shutdown alone is not
a confirmed cap power-cycle; use the physical switch and remove external power
as the setup guide directs. Do not cut a shared supply while another receiver
owns it or change the display/GPS pin routing live.

For a report, include the installed Quartermaster and Scout firmware versions,
host kernel, connection type, role/bands, GPS state, exact error text and whether
the problem occurred at boot, connection, adapter replug, save or return. On the
CardputerZero, these two read-only commands show package and kernel versions:

```sh
dpkg-query -W quartermaster
uname -r
```

Keep API keys, wireless names, device addresses and location-bearing logs out of
public reports. Link counters can be described without publishing a capture.
The [maintainer guide](scout-cap-internals.md#verification-and-acceptance) lists
the checks that distinguish a UI state from a verified connection and save.

## Native access for other RaspyJack features

The current native integration provides setup status and the Quartermaster
handoff. Other RaspyJack payloads do not yet receive live Scout observations or
GPS fixes. Quartermaster 1.5.8 and newer expose these objects inside its own process; it
does not publish an external observation service. Reading saved node settings
cannot substitute for that service.

A future shared passive-observation interface must keep these ownership rules:

1. One explicit owner controls the Scout connection, its power lease, and the GPS
   reader. Consumers receive copies of status and observations, never a serial
   descriptor or a second GPIO reader. Quartermaster's existing port and rail
   leases are process-local, so they cannot arbitrate two applications by
   themselves.
2. Handoffs close and release the previous session before the next owner starts.
   A failed or uncertain release prevents the new session; it does not trigger
   an automatic reset or a background retry loop.
3. Status identifies its session and sample time. Live C5 status requires a
   connected, uninterrupted session with a fresh transport sample; the existing
   Quartermaster screen uses a five-second freshness limit. Identity retained
   after disconnect is labelled as previous information.
4. Observation delivery uses bounded queues and a recording generation. Closing
   a consumer discards later callbacks from that generation. Slow consumers must
   not block the serial worker or silently overwrite new observations.
5. GPS fixes retain their original validity and age. Observations without a
   bounded capture time stay unplaced; attaching the latest GPS coordinates to
   an old or untimed relayed record would create a false location.
6. Reuse Quartermaster's checked transport and parsing rules. Do not add a
   second discovery daemon, use RaspyJack's general GPS auto-detection helper
   alongside Quartermaster, or reopen a failed UART behind the owner's back.

The interface must first be tested with simulated disconnects, stale status,
consumer backpressure, cancellation during connection, and repeated handoffs.
Physical acceptance then needs the seated Scout, GPS lock, USB adapter replug,
recording save, and return to RaspyJack. Passing software tests alone does not
prove these hardware transitions.

## Hardware and protocol references

- [Pingequa Scout Cap product information](https://www.pingequa.com/products/cardputer-adv-scout-cap)
- [Pingequa factory flasher](https://flash.pingequa.com/devices/scout-cap)
- [Quartermaster Scout Cap setup and firmware](../vendor/quartermaster/docs/Scout-Cap.md)
- [Quartermaster GPIO protocol](../vendor/quartermaster/docs/Scout-GPIO-Protocol.md)
- [Quartermaster GPIO flow control](../vendor/quartermaster/docs/Scout-GPIO-Flow.md)

Scout Cap hardware and the original firmware are by Pingequa. The dedicated
Quartermaster firmware and host transport retain their upstream attribution and
licensing in the vendored Quartermaster tree. This page does not extend support
to Cardputer ADV or other products listed on the manufacturer's site.
