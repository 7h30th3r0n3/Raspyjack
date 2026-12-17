# Scout Cap on CardputerZero

RaspyJack can open the installed Quartermaster app for Scout Cap wardriving, then
resume its menu when Quartermaster exits. The Scout's ESP32-C5 uses the top
connector; GPS retains its separate existing connection. This integration is for
the CardputerZero image only. It does not enable Scout GPIO features on either
Waveshare DIY image or other hosts.

The GPIO FLOW transport remains an experimental Quartermaster adaptation. Use
the reviewed firmware and host profile described by its guide; package
installation alone does not configure the top-connector UART.

## Open Scout from RaspyJack

1. Install Quartermaster 1.5.7 or newer using RaspyJack's Quartermaster entry or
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

## Native access for other RaspyJack features

The current native integration provides setup status and the Quartermaster
handoff. Other RaspyJack payloads do not yet receive live Scout observations or
GPS fixes. Quartermaster 1.5.7 exposes these objects inside its own process; it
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
