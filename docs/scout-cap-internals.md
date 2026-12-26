# Scout Cap implementation and maintainer guide

This explains the CardputerZero Scout integration submitted with Quartermaster
1.5.13: the hardware route, transport choices, application ownership, fixes and
acceptance evidence. Start with the [user guide](scout-cap.md) for installation
and daily use. The [pinned source and notices](../vendor/quartermaster/PROVENANCE.md)
identify the application and firmware being described.

The implemented RaspyJack feature is a native setup page and a handoff to the
full Quartermaster application. Other RaspyJack payloads do not yet consume live
Scout observations or GPS fixes. That remaining boundary matters because two
independent readers must not compete for a serial port or the cap's power.

## Data and control paths

```mermaid
flowchart TD
    R["RaspyJack menu"] --> S["Scout setup status: read-only"]
    R -->|"Reconnaissance entry"| Q["Quartermaster: ordinary login user"]
    S -->|"OK: launch and wait"| Q
    C["Scout ESP32-C5"] <-->|"GPIO UART: FLOW2 at 38400 baud"| Q
    G["Scout GPS"] -->|"Existing independent GPS UART"| Q
    U["Optional USB Wi-Fi adapters"] --> Q
    Q -->|"Validated observations and GPS history"| L["Saved wardrive files"]
    Q -->|"Save, release serial ports, exit"| R
```

The C5 does not forward GPS bytes on this route. Quartermaster reads the GPS
separately and combines valid location history with observations whose capture
time is sufficiently bounded. USB Wi-Fi adapters remain independent receivers;
plugging one in must not be treated as permission to replace the Scout port,
reset the cap or change GPS settings.

## Electrical route and boot setup

| Signal | Reviewed path | Owner during a Quartermaster session |
| --- | --- | --- |
| Host request to C5 | Host **BCM7 TX → C5 GPIO6 RX** | Scout managed transport |
| C5 response to host | **C5 GPIO7 TX → host BCM22 RX** | Scout managed transport |
| GPS | Existing host UART on **BCM14/15**; the accepted unit used `/dev/ttyS0` | Existing GPS reader |
| Display | Existing SPI display on **CS0**, with BCM8 retained as chip select | Foreground application's display owner |
| C5 host device | Reviewed Raspberry Pi firmware UART at `/dev/ttyRFU0` | One explicit Scout connection |

These are GPIO signal numbers, not physical header contact numbers. They
describe the reviewed Scout route; they are not a generic Flipper-adapter map.
The [reservation overlay](../vendor/quartermaster/tools/scout_gpio_trial/scout-header-reserve.dts)
keeps the display's CS0 allocation and removes the unused CS1 claims before the
firmware UART takes the Scout pins. The overlay does not create a GPS reader or
replace the display driver. Another accessory cannot claim these C5 pins at the
same time.

The persistent [setup helper](../vendor/quartermaster/tools/scout_gpio_setup.py)
checks the exact host model, kernel, reviewed overlay assets, boot configuration,
ownership and idle state. An explicit `--enable` operation preserves the original
configuration and records the owned changes for the next normal boot. Package
installation does not run it. The app reads the fixed, root-owned approval
marker; its actual connection still checks the running hardware and firmware.
Do not treat the marker as an installation recipe or copy it to another host.

Use the [numbered setup and rollback procedure](../vendor/quartermaster/docs/Scout-GPIO-Flow.md#first-installation-on-cardputerzero)
instead of adding raw boot directives from a code example. The factory one-boot
trial and persistent GPIO setup have separate ownership and cleanup rules.
Neither path is a live overlay change during recording.

The C5 firmware leaves its TX line high impedance at boot. It attaches TX only
to answer a validated host request, holds it for the bounded connection lease,
and releases it on close, expiry, failure or USB takeover. This avoids driving
the line before a host session exists. An earlier failed boot does not by itself
establish an electrical root cause, and these guards are not a guarantee against
every incorrect power or accessory combination.

## Why the GPIO link uses a separate transport

A USB serial identity check does not establish a reliable data stream over this
GPIO UART. The reviewed firmware UART has **31 usable receive bytes**. Even the
factory's longer identity replies cannot safely be treated as an unrestricted
line stream on that path. The factory checker therefore uses its limited
PING/QUIET exchange; it is not the managed scanner.

The Scout-specific **FLOW2** transport lets the host control how much data the C5
sends. It is distinct from the factory protocol and the ordinary USB node path:

1. The host opens one session and keeps one request outstanding at a time.
2. Each request is exactly **24 wire bytes**. The host sends four-byte bursts
   with a one-millisecond gap, under the original exchange deadline.
3. A reply is exactly **31 binary bytes**, including CRC. The host uses fixed
   raw reads, not newline parsing. Terminal settings disable echo, canonical
   processing and software flow control.
4. Larger native records are fragmented and reconstructed before admission.
   Complete records are acknowledged; an ACK can return the next record's first
   fragment to avoid an extra empty exchange.
5. Session, sequence, fragment, padding and CRC checks reject mismatched or
   incomplete data. CRC detects accidental corruption; it is not authentication
   or encryption.
6. Partial writes, malformed replies, surplus bytes and ambiguous timeouts end
   the physical exchange. The host does not blindly replay commands or drain
   unknown bytes to make an error disappear.

The accepted image uses **38400 baud, 8N1**, no hardware flow control, and a
maximum 500 ms exchange deadline. Host environment checks run between exchanges,
not while a response is being received. These are the reviewed implementation's
choices, not general timing promises for arbitrary kernels or hardware.

The firmware keeps TX attached during an active lease because detaching after
every response can introduce a trailing release byte on this physical path.
Device transmit/drain failure disables that UART adapter until restart. A
30-second idle lease expiry releases a session but does not prove that an
application with an ambiguous transfer can safely reconnect.

Quartermaster 1.5.8 adds an explicit **Recover C5** action after collection stops.
It waits for the old lease to expire without sending keepalives, with a 32-second
wait, checks for an empty host transmit queue, bounds discarded stale input,
then verifies a fresh connection. Cancellation and failed verification leave the
link blocked; they do not replay the original ambiguous request, reset the cap,
change pin routing or cut a GPS-owned supply. A firmware-side transmit failure
can still require the documented physical restart.

In 1.5.11, slow read-only host clock queries may be retried up to six times
within a three-second decision budget before serial transmission. Late results
are rejected; this does not extend the original 500 ms exchange deadline.
Paced UART requests use the already verified nonblocking descriptor. A complete
burst needs no serial reconfiguration or extra readiness wait; a partial or
uncertain write ends the exchange without replaying bytes. Recovery shows the
supervised lease-wait countdown separately from verification. Cancelling keeps
the recovery requirement and does not claim a transport failure unless cleanup
fails. A clean requested stop remains distinct from a failed exchange; failed
or partial closes retain fault information and release the owned host resources.
Accepted Scout batches are delivered before a failed source is removed, with
recording-generation checks still in force.

The current protocol has a **65,535-native-record session limit**, including
status/control records as well as observations, and a separate command sequence
limit. The host stops without wrapping or replaying and reports the limit.
Eligible recording-owned connections can use the same bounded automatic
recovery, with two attempts per activity. If the budget is exhausted or manual
action is required, save before using **Recover C5**. The host does not
proactively renew before the limit, so a recovery gap remains possible. These
changes do not update Scout firmware or qualify uninterrupted operation under
every load.

The portable core has 16 bounded queue slots, reserved control capacity and
bounded fairness. Full queues apply backpressure; a refusal is not automatically
a lost record. Abandoned records and invalid frames have separate counters.
This finite GPIO link does not establish an arbitrary wireless-cluster capacity.
Use the [complete protocol reference](../vendor/quartermaster/docs/Scout-GPIO-Protocol.md)
for wire layouts, replay rules, generation handling and source-level tests.

## GPS placement and recording lifetime

The managed connector retains an already-on top supply through the same
Quartermaster rail manager used by GPS. It does not switch an unpowered cap on
as a discovery side effect or change the GPS baud rate to match the C5. Inside
Quartermaster, node links close before outer GPS and owned-rail cleanup.

Observation arrival time is not capture time. Local C5 Wi-Fi scans carry bounds
around their scan midpoint. The host includes queueing, fragment delivery and
acknowledgement delay, then checks the interval against GPS history. The current
policy limits age to 15 seconds and interval width to one second and requires
valid covering fixes. Its supplied clock-rate bound is a policy assumption, not
a measured clock-accuracy claim. A scan SDK timeout makes subsequent local timing
unknown until restart instead of inventing precision.

BLE callbacks and legacy wireless relay records do not yet provide the complete
time bounds required on this GPIO path. They can remain visible as **unplaced**
observations without a geotagged upload row. Assigning the latest GPS position to
an old relayed record would create a false location. Mixed Wi-Fi/BLE output from
several receivers cannot establish which saved rows came from Scout.

Recording generations prevent callbacks from an earlier recording entering a
later recording. Accepted observations use the existing recording/save lifecycle.
The common ingestion path also exists for Recon, but the hardware acceptance
reported here covers Wardrive, not Recon.

## What RaspyJack adds

Both the reconnaissance entry and native Scout page use the same
`launch_quartermaster()` path. The lifecycle is:

1. Resolve the ordinary login account and installed launcher. Refuse a second
   Quartermaster instance. Offer installation or an update only when needed;
   current and newer packages open directly.
2. Pass the account's UID, GID, supplementary groups, home and valid runtime
   environment. This keeps settings, credentials and captures under the same
   account as standalone Quartermaster.
3. On CardputerZero, pause the parent menu/display path and close RaspyJack's
   framebuffer mapping and descriptor. On Waveshare, validate the installed Pi
   bridge before pausing the menu and keep the LCD/buttons owned by RaspyJack.
   Wait synchronously for the child app; see the [Waveshare handoff](quartermaster-waveshare.md).
4. Let Quartermaster own the live C5 and GPS connections. The native setup page
   does not start a second serial reader, GPS helper or power manager.
5. On child exit, restore RaspyJack's display/input setup, flush virtual input,
   reclaim the keyboard, clear cached menu keys and redraw the menu.

RaspyJack's evdev reader can remain open while the child runs; independent evdev
readers receive independent events. The return fix calls the existing
`reclaim_after_payload()` API so a held exit key is suppressed until release.
It also clears `_prev_key_state` and the last-button state. This addresses a real
gap in Quartermaster's special return path without changing other payloads'
keyboard implementation. Regression tests cover repeated success, nonzero child
exit and failure to start.

The native status helper checks the trusted installed application tree, then
runs only the setup validator in a normal-user Python subprocess with `-I -B`,
a fixed path/environment, closed inherited descriptors and a five-second
deadline. It reads version, marker approval, UART device presence and kernel
match. None of those facts is labelled as a live C5 connection or GPS fix. It
does not call Quartermaster's general hardware probe or RaspyJack's GPS helper,
which would perform operations outside a passive readiness check.

Scout entry discovery, search, favorites, autostart and direct dispatch retain
CardputerZero gates. Saved favorites remain stored but inactive on DIY. The
ordinary Quartermaster entry and generic ESP nodes remain available on their
supported platforms. Waveshare display/button forwarding is a separate path;
this work does not enable Scout GPIO or Scout flashing there.

## Problems addressed and limits of the fixes

| Problem | Implemented response | Evidence or remaining limit |
| --- | --- | --- |
| GPS visible, C5 absent | Preserve GPS's UART and use the explicit, validated C5 GPIO route | C5 and GPS were live together during accepted recordings |
| Identity check mistaken for scanner support | Separate factory checks, USB profile and managed GPIO image | Factory PING/PONG is not native FLOW2 scanning |
| Link faults under the earlier experimental setup | Bounded polling, paced requests, fixed replies, leased TX and the reviewed 38400-baud profile | Later cold-start and USB replug runs passed; no single cause is claimed for every earlier failure |
| Ambiguous interrupted session | Explicit lease-expiry recovery and a newly verified link, without replaying the interrupted request | Recovery can fail; firmware transmit faults and physical contact faults can still require a cold restart |
| Native record sequence exhausted | Report the hard limit without wrapping; allow bounded automatic recovery for an eligible recording-owned connection, otherwise save before manual recovery | No proactive renewal before the limit; a recovery gap remains possible |
| Display/pin or power ownership conflicts | Reserve the reviewed C5 pins at boot, retain display CS0, check the running environment and share rail ownership inside Quartermaster | A failing preflight stops connection instead of reconfiguring working hardware |
| Duplicate or misleading Scout rows | Retain the identified Scout entry and separate saved identity/preferences from live connection | A generic C5 is not renamed solely because its chip matches; distinct identities remain distinct |
| A held exit key affects the resumed menu | Reclaim evdev input and clear menu caches on return | Repeated success, error and start-failure regressions pass |
| A readiness page appears to prove reception | Show setup facts and direct users to Quartermaster's live state | Missing/invalid/timeout states stay unknown or unavailable |
| Delayed observations receive a wrong GPS location | Bound capture time and require covering GPS history | Timing-unknown GPIO relay/BLE observations remain unplaced |

## Source map

An [engineering note](https://github.com/valleytechsolutions/scout-cap-firmware/blob/c91a4d7aa462abc933ad3249c8c8cc0414f68de4/docs/cardputerzero-quartermaster.md) and [machine-readable acceptance record](https://github.com/valleytechsolutions/scout-cap-firmware/blob/c91a4d7aa462abc933ad3249c8c8cc0414f68de4/docs/cardputerzero-quartermaster.json) have also been submitted to PINGEQUA as [draft PR #1](https://github.com/pingequalab/scout-cap-firmware/pull/1). The documentation describes the reviewed CardputerZero route, transport, recovery and evidence; upstream review is pending. It changes no factory firmware and does not establish compatibility of a different firmware image.

| Responsibility | Owning source |
| --- | --- |
| Menu, Scout dispatch and return-key cleanup | [raspyjack.py](../raspyjack.py) |
| Ordinary-user launcher, update offer and display selection | [Quartermaster payload](../payloads/reconnaissance/Quartermaster.py) |
| Cardputer framebuffer handoff | [LCD_Config.py](../LCD_Config.py) |
| Held-key recovery API | [evdev_keys.py](../evdev_keys.py) |
| Native setup page inspection | [_scout_helper.py](../payloads/_scout_helper.py) |
| Persistent setup and approval marker | [scout_gpio_setup.py](../vendor/quartermaster/tools/scout_gpio_setup.py), [scout_profile.py](../vendor/quartermaster/quartermaster/nodes/scout_profile.py) |
| Host mapping/clock/display checks | [scout_gpio.py](../vendor/quartermaster/quartermaster/nodes/scout_gpio.py) |
| Managed serial connection and lifecycle | [scout_managed.py](../vendor/quartermaster/quartermaster/nodes/scout_managed.py) |
| Host framing and whole-record/time adapter | [scout_poll.py](../vendor/quartermaster/quartermaster/nodes/scout_poll.py), [scout_port.py](../vendor/quartermaster/quartermaster/nodes/scout_port.py) |
| C5 UART ownership and TX state | [scout_gpio_uart.c](../vendor/quartermaster/firmware/quartermaster-node/main/scout_gpio_uart.c) |
| Portable FLOW2 core | [scout_poll_v2.cpp](../vendor/quartermaster/firmware/quartermaster-node/main/scout_flow/scout_poll_v2.cpp) |
| Firmware build, manifest and image digest | [build recipe](../vendor/quartermaster/firmware/quartermaster-node/build-scout-gpio-flow.sh), [GPIO manifest](../vendor/quartermaster/quartermaster/assets/node/scout/gpio/quartermaster-node.json) |

## Verification and acceptance

The 1.5.13 bundle is pinned in the [source record](../vendor/quartermaster/PROVENANCE.md). Its **73 integration tests passed with no skips** on Debian 13 and Python 3.13.5: 55 launcher, Waveshare and installer handoff checks, 12 Scout readiness checks and six shared input-return checks. The real extracted Pi renderer was exercised on both HAT sizes and flip settings. Both package targets matched independent builds from the pinned upstream source in installed bytes and Unix metadata, including CardputerZero bytecode; compression and timestamps were excluded. All 649 imported source blobs and modes match the release commit. These software results are separate from the historical hardware checks below.

The installer handoff tests cover a helper appearing during APT, conservative boot/process start-time checks, persisted cleanup across equal-version retries, explicit repair after interrupted installation, and protected bounded receipt files. They do not stop helper clients or change radio settings. The launcher and passive FLOW2 status helper retain their existing hardware ownership paths. Companion 0.4.1 / SYNC-2W v4 is a separate explicitly approved application profile; its Python worker and optional native worker source do not turn the RaspyJack readiness page into a live C5 or GPS owner. [Companion guide](../vendor/quartermaster/docs/Scout-Companion.md).

The previous 1.5.12 integration passed 47 tests and matched its own official release packages. Those results remain historical and do not replace validation of the current source.

The Quartermaster 1.5.11 integration was exercised on Debian 13 / Python 3.13.5
(Pillow 11.1.0, NumPy 2.2.4): **47 tests passed, with no skips**. These are 29 launcher
and Waveshare checks, 12 readiness-helper checks and 6 shared input-return
checks. Both platform packages were built. The Waveshare tests used the extracted
Pi package with both display sizes, both flip settings and repeated launch/quit.
The CardputerZero and Pi package payloads and control files also matched
independent builds of the pinned upstream source and both official 1.5.11 release
packages, including bytecode, permissions and ownership; archive compression and
timestamps were excluded from that comparison.
Reproduce the suites from the RaspyJack checkout:

```sh
python3 -B -m unittest discover -s tests -p 'test_quartermaster*.py' -v
python3 -B -m unittest discover -s tests -p test_scout_helper.py -v
python3 -B -m unittest discover -s tests -p test_lora_input_return.py -v
```

Use a disposable Linux environment for the complete result. The actual child
UID/GID transition test needs a root test process and is skipped without one;
it must be included when claiming the no-skips result. The suites inject
peripherals and use temporary files/processes, not a physical radio. Include the
tracked keyboard and LoRa modules when using a partial source export. The
[Waveshare check instructions](quartermaster-waveshare.md#software-checks-and-physical-acceptance)
show how to use the extracted Pi package. Changed-Python lint and installer shell
syntax checks also passed. The full Quartermaster protocol/native suite requires
the [pinned upstream source](../vendor/quartermaster/PROVENANCE.md); that complete
suite is not vendored into RaspyJack.

The 17 December 2026 CardputerZero checks used Quartermaster 1.5.7,
`1.3.2-scout-gpio-exp.3`, Scanner / 5 GHz, the cap's USB socket empty, and one
external USB Wi-Fi adapter. Results are aggregate receiver output:

| Launch route | Recording | Saved rows | Malformed rows | Reported GPS losses / scanner errors | Return |
| --- | --- | --- | --- | --- | --- |
| Payload → reconnaissance → Quartermaster | About 212 seconds | 183 | 0 | 0 / 0 | Responsive RaspyJack menu; another Scout/GPS connection succeeded |
| Payload → hardware → Scout-Cap | About 190 seconds | 175 | 0 | 0 / 0 | Responsive RaspyJack menu |

Read-only checks confirmed the ordinary user's Quartermaster process owned the
C5, GPS and framebuffer during recording; RaspyJack held neither serial port.
After quit, there was no active recording journal or Quartermaster process, both
serial ports were released, and the parent regained the framebuffer. Protected
Quartermaster and boot files did not change. These record counts validate saved
output; they are not network-discovery benchmarks or Scout-only row counts.

Earlier standalone checks covered the persistent normal boot, repeated
connections and USB adapter removal/reinsertion. The upstream guides preserve
their earlier release-time acceptance notes; these integration results add to
them. They do not qualify Recon, wireless-hub traffic, every adapter/power load,
the Scout USB profile or physical Waveshare handoffs.

For a new hardware combination, verify normal boot and controls, live GPS and C5,
a timed recording, Stop + save, serial release, responsive RaspyJack navigation
and a second launch. Test adapter replug separately and record the actual
combination. A successful build, cached node or zero sweep counter cannot replace
those checks.

## Extending Scout support to other RaspyJack features

Quartermaster's existing serial and rail leases are process-local. They are not
a cross-process service or lock. A future passive-observation provider needs
one explicit owner, session/generation identifiers, fresh status, bounded queues,
consumer cancellation and original observation/GPS timing. Consumers should
receive copied observations, not port descriptors. An uncertain release must
prevent a second owner rather than trigger an automatic reset.

Keep the factory, FLOW2 and ESP-NOW protocols distinct unless compatibility is
explicitly negotiated and verified. A **Hub** dedicates its radio to forwarding
and does not scan locally. Neither selecting Hub nor displaying a saved wireless
node proves that a peer is paired, that its observations are arriving, or that
they can be geotagged on this GPIO route. The user guide records the
[shared-interface requirements](scout-cap.md#native-access-for-other-raspyjack-features).

Retain the applicable source and firmware license notices when reusing this
implementation. Scout Cap hardware and original firmware are Pingequa's work;
the Quartermaster GPIO adaptation does not imply manufacturer endorsement or
factory-firmware interoperability. See the retained
[credits and notices](../vendor/quartermaster/PROVENANCE.md#licenses-and-credits)
and [product references](scout-cap.md#hardware-and-protocol-references).
