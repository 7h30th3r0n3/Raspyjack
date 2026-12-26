# Scout Cap GPIO FLOW on CardputerZero

GPIO FLOW connects the Scout Cap's ESP32-C5 to Quartermaster through the CardputerZero's top connector,
while the cap's GPS uses its separate UART. It requires a Scout-specific Quartermaster image and a prepared
host. The factory PINGEQUA firmware check and the detached USB node image are separate paths; see the
[Scout Cap guide](Scout-Cap.md) for those choices, hardware links and attribution.

Quartermaster 1.5.7 includes the opt-in host setup and a separate GPIO image in the on-device USB flasher.
Physical checks began with host application `1.5.7~rc1` and continued with the official `1.5.7` package
and its persistent setup. Both used Scout firmware `1.3.2-scout-gpio-exp.3`, capability `gpio-flow2`,
and **38400 baud, 8N1** on the C5 link. The factory
identification path remains at 115200 baud. Do not change the GPS baud rate to match either C5 transport.

This is experimental CardputerZero support. It is excluded from Waveshare DIY and other host profiles.
The following results apply to the tested combination; they are not a guarantee for different firmware,
host kernels, hubs, power supplies or adapter loads.

## What has been checked on hardware

| Check | Observed result | Scope |
| --- | --- | --- |
| Development-profile cold start and idle GPIO connection | Five-minute identity/status check completed with 2,346 valid replies, no invalid frames or timeouts, and no C5 restart during the check | One cap and one prepared CardputerZero |
| Application connection | Scout remained connected, with GPS locked and usable display and controls | Prepared host, Scout USB unplugged |
| Short recording with USB adapter removal and reinsertion | A 6 minute 6 second wardrive saved successfully; the node count stayed at one, GPS remained locked, and no new application errors were logged | One MediaTek `0e8d:7961` USB Wi-Fi adapter was physically removed and reconnected |
| Saved output from that recording | 283 valid coordinate-bearing rows, no malformed rows and no recorded GPS loss | Combined receiver output; the WiGLE CSV does not prove which rows came from Scout |
| Host cleanup | Idle test released its serial owner and restored the supply it had acquired | This does not authorize cutting a rail owned by GPS or another device |
| Official application and persistent setup | The published 1.5.7 package installed successfully; saved data and configuration hashes were retained. The owning trial helper removed its one-boot configuration, a detached normal boot passed, and the installed setup helper's `--enable` and `--check` passed with a valid original-configuration backup | Migration from the reviewed trial on the same cap and host; no manual deletion of trial files |
| First normal cold boot with the cap seated | The GPIO UART appeared without tryboot, setup reported no further reboot required, and the regular application showed live C5, locked GPS and one Scout for two minutes | Scout USB unplugged; one completed normal cold boot |
| Application reconnects after that boot | Two complete close/reopen/reconnect cycles passed, with no new application errors | Explicit connection attempts in the ordinary 1.5.7 application |
| Short saved recording in the normal application | A 30.4-second recording saved 108 valid coordinate-bearing rows, with no malformed rows, recorded GPS loss or scan errors; saving completed in about 0.14 seconds | Scout on 5 GHz and internal radios; no external USB Wi-Fi adapter was present. Combined rows do not establish Scout-specific attribution |
| Normal-app recording with two USB Wi-Fi adapters | A 6 minute 48 second recording saved 256 valid coordinate-bearing rows: 156 Wi-Fi and 100 Bluetooth rows, representing 91 distinct Wi-Fi and 51 Bluetooth devices. Saving completed in about 0.216 seconds | Internal 2.4 GHz, Scout 5 GHz and two tri-band USB adapters; one USB adapter was removed and reconnected. The operator reported one Scout and a locked GPS indication through that action |
| Counters from the dual-USB recording | Two usable-fix loss transitions were counted. Total measured unusable-fix time was 7.13 seconds, including any initial acquisition wait; the longest gap was 6.04 seconds, and `skipped_no_fix` was 17. Each USB adapter recorded one managed-scan failure; internal Wi-Fi recorded none. Scout observation-processing errors were zero. The application error log did not grow | The report does not measure Scout sweep completion/failure counts or preserve a GPS event timeline. The counters do not establish causes or prove that USB reconnection caused the GPS gaps or scan failures. This was not an error-free or continuously usable-GPS recording |
| Scout contribution counters in that recording | The Scout source reported 185 observations and eight first sightings | Source counters are separate from the combined CSV; they do not identify individual saved rows as Scout-origin rows |

The successful run followed a verified cold start. An earlier attempt before that cold start was confirmed
received no OPEN reply; its cause was not established. Earlier 115200-baud experimental images also showed
intermittent link faults. Those failures are not evidence that arbitrary baud rates or older images work.

The first recording evidence used a one-time host configuration and an explicitly enabled development
application. The later migration verified the published package and persistent setup through one normal
cold boot, two application reconnects, a short saved Scout/internal-radio recording and the dual-USB recording
described above. The dual-USB run retained the Scout connection and saved successfully, but its usable-GPS
gaps and USB scan errors remain part of the result. Further cold starts, wireless hub traffic, Recon, long
repeated workloads, switching GPS sources while connected and loading every USB port still need physical acceptance. An ordinary application update leaves
the host setup disabled unless the user explicitly enables it.

The 1.5.8 release candidate also completed a short ordinary recording with live Scout and GPS,
and saved 114 coordinate-bearing rows without malformed data. A separate diagnostic check observed
both USB monitors visiting 2.4, 5 and 6 GHz while internal Wi-Fi retained internet access.
These checks do not establish improved network counts or validate recovery after every physical
contact fault. The explicit recovery action still needs broader field acceptance.

The 1.5.11 host update changes how request bytes are written, without changing the Scout firmware,
the C5 baud rate or GPS configuration. A short RC2 recording of about four and a half minutes completed
with Scout, GPS and two USB Wi-Fi adapters; no new application faults, GPS loss or adapter scan errors
were recorded in that check. This does not establish that every multi-hour disconnect is resolved.
Long-duration mixed-adapter testing, explicit recovery and the session limits below remain relevant.

## First installation on CardputerZero

Use the CardputerZero package from the [1.5.12 release](https://github.com/valleytechsolutions/Quartermaster/releases/tag/v1.5.12).
The supported host is Compute Module 0 Rev 1.0 with kernel `6.18.39+rpt-rpi-v8`, the reviewed CardputerZero v5
display overlay, Raspberry Pi firmware UART overlay and baseline boot configuration. Different kernels,
modified boot directives or replacement overlays need a separate compatibility review. Keep the checks enabled.

The CardputerZero can flash the cap itself. A PC is not required for the USB flash; the shell commands below
can run in a terminal on the CardputerZero or through an SSH connection to it. They are Linux commands,
not Windows PowerShell commands.

1. Install the current Quartermaster CardputerZero package. Stop and save any recording, leave Recon and
   close Quartermaster. Power the host fully off before detaching Scout. Leave the cap detached for setup
   and USB flashing, then boot the CardputerZero normally with Quartermaster closed.
2. If a previous one-boot trial is staged, use its owning helper's
   [cleanup procedure](Scout-GPIO-Trial.md#end-the-trial-and-remove-its-files) and boot normally first.
   Persistent setup refuses an existing `tryboot.txt`, `autoboot.txt`, active trial UART or unowned Scout files.
   Do not delete these files by hand to bypass that refusal.
3. Run the read-only preflight on the CardputerZero:

   ```sh
   sudo python3 /usr/share/APPLaunch/apps/quartermaster/tools/scout_gpio_setup.py --check
   ```

   A successful fresh check reports `configured_for_next_boot: false` and no `FAIL` message. It checks the
   host, setup assets and exclusive access; it does not identify the cap or prove that GPS works. If it refuses
   the system, keep the message and stop. Running the helper without an option also performs only this check.
4. Enable the reviewed GPIO route explicitly:

   ```sh
   sudo python3 /usr/share/APPLaunch/apps/quartermaster/tools/scout_gpio_setup.py --enable
   ```

   Success reports `configured_for_next_boot: true` and `reboot_required: true`. This preserves the original
   boot configuration, adds the reservation and UART directives for future boots, and creates the marker used
   by the ordinary Quartermaster app. It does not reboot, open a UART, switch power, or apply an overlay live.
5. Keep Scout detached. Connect its own USB-C socket by a **USB data cable** to a CardputerZero USB host port.
   Open Quartermaster and select **Node > Flash a node**, the Scout's native USB port, then
   **Scout Cap GPIO (experimental)**. Confirm that the cap is detached. A board without Quartermaster offers
   **Install**; for a known node switching firmware families, choose **First install**, then the GPIO image.
   Read the erase warning: either first-install path erases the cap's firmware and settings. It does not erase
   the host's saved wardrives.
   Preserve a verified full-flash backup beforehand if the cap's existing settings must be recoverable;
   the app's first-install flow is not a full-flash backup tool.
6. Wait for writing and verification to complete. The flasher checks the ESP32-C5 chip, native USB route and
   selected image profile. ROM chip detection alone cannot distinguish a blank Scout from a generic C5:
   the explicit board choice is still required. The existing **Scout Cap USB** option is the separate USB
   image, not the seated GPIO image. A verified USB restart does not yet prove the GPIO connection.
7. Close Quartermaster, unplug Scout USB, shut the host down, and move its physical power switch fully OFF.
   Seat the cap, then switch the CardputerZero ON. This manual normal boot applies the saved host setup.
   Keep the Scout USB socket unplugged. Do not seat or remove the top connector while powered.
8. Confirm the launcher, display and controls work. Open Quartermaster and wait for a fresh GPS fix in
   **Hardware**. The C5 connector retains an already-on top supply through the shared rail manager; it does
   not turn on an unpowered cap or reconfigure the GPS port. Keep the working GPS source and baud rate.
9. Open **Node > My nodes > Scout Cap > Connect C5**. Complete the normal add-node flow, then choose
   **Role > Scanner** and the desired supported **Wi-Fi bands**. Connection is explicit; opening My nodes
   does not start it. Check the live connection, make a short recording, use **Stop + save**, and inspect the
   saved output/GPS state before relying on a new hardware arrangement.

If writing verifies but the detached board does not restart, unplug its USB for five seconds and reconnect.
Keep it detached throughout. A blank/recovery cap may require its pinhole BOOT button while plugging in USB;
follow [PINGEQUA's recovery instructions](https://flash.pingequa.com/devices/scout-cap), using the selected
Quartermaster image for Quartermaster operation. Restoring PINGEQUA firmware restores the factory protocol,
not FLOW. There is no supported GPIO-only flashing or recovery route.

The prepared route reserves host BCM7 and BCM22 for the C5 UART. Do not use an accessory, SPI CE1 client or
another overlay that claims those pins at the same time. This is a host pin reservation, not a setting for
an external USB adapter. Keep GPS on its independent, already-working connection.

## Updates and disabling the host setup

For a Scout GPIO firmware update, stop/save, close the app, power the host fully off and detach the cap before
connecting its own USB socket to the CardputerZero USB host. **Update** preserves the identified firmware
family and its settings: a GPIO node stays GPIO, and a USB-profile node stays USB. Switching families is an
explicit **First install**, with erasure. Check the selected profile/version before confirming. The host setup
does not need to be re-enabled for an ordinary matching firmware update, but the running host and image must
still match the reviewed profile. An arbitrary newer image is not automatically accepted.

To disable Scout GPIO setup, stop/save and close Quartermaster and any other serial or recording program:

```sh
sudo python3 /usr/share/APPLaunch/apps/quartermaster/tools/scout_gpio_setup.py --disable
```

This restores the byte-exact original `config.txt` and removes only the matching owned reservation and marker.
The backup and receipt remain under `/var/lib/quartermaster/scout-gpio-setup`. It does not erase the Scout
firmware, saved node settings or wardrive files. If `reboot_required` is true, reboot manually after checking
the result:

```sh
sudo reboot
```

Removal does not unload an active UART live; the ordinary reboot finishes the change. `--check` can verify the
disabled configuration afterward. If an owned file, permissions, kernel or vendor overlay changed, the helper
refuses automatic restoration rather than overwriting unrelated edits. Keep its backup/receipt and the exact
failure message for review. Do not remove the receipt or replace a changed boot file blindly.

Unlike the one-boot trial, persistent setup does not undo itself on the next boot. If the launcher fails,
switch the host fully off, remove the Scout and try the host alone. If SSH is available, use the same guarded
disable command. If neither launcher nor SSH returns, stop and recover the saved configuration through a
reviewed offline boot-volume procedure; do not repeatedly flash the cap to repair a host boot problem.

## One Scout entry, separate live state

Once identified and saved, the Scout keeps its existing entry in **My nodes**. A disconnected Scout offers
**Connect C5** from that row, with its role and preferences retained. Distinct board identities are not merged,
and a generic ESP32-C5 is not renamed or treated as a Scout merely because it uses the same chip.

These screens are rendered examples with sample identities and counters, not photographs from a wardrive:

<p>
  <img src="screens/scout-connect.png" width="320" alt="Scout top-connector page with an explicit Connect C5 action and separate GPS state">
  <img src="screens/scout-managed-nodes.png" width="320" alt="My nodes includes the identified Scout without a duplicate connector entry">
  <img src="screens/scout-scanner.png" width="320" alt="Scout node details show Scanner role and saved band preference">
  <img src="screens/scout-link.png" width="320" alt="Scout GPIO link shows cached queue counters and observation timing status">
</p>

- **Disconnected** means the saved node has no live connection. It does not prove that the cap is absent.
- **Last verified** on the factory page is a cached identity check, not an active data connection.
- **Live** on **GPIO link** means a recent status sample from the managed connection is available.
- **Waiting for lease** and **Reconnecting…** mean Quartermaster is handling a failed, previously connected
  Scout session. Neither means that the C5 is receiving networks. **Resumed** requires a connected session
  and a fresh verified status sample. The existing GPS indication remains independent.
- **Recover manually** means the automatic recovery budget is exhausted or the fault needs user action.
  Save the activity before using **Recover C5**. **Interrupted / Recovery required** remains the guidance for
  a connection that is not eligible for automatic recovery. Saved settings remain intact; cached counters
  and a fixed **Last fault** label describe the previous connection. **Session limit reached** identifies a
  local sequence-space limit.
- A saved **5 GHz** preference controls a scanner's assignment. It does not mean that the C5 is connected,
  scanning now, or contributing a geotagged record.

Use **My nodes > Scout Cap > GPIO link** for cached diagnostics. Opening that page does not issue extra serial
requests. Queue retries count capacity refusals that a producer may retry; they are not a lost-record count.
Pending replies and the invalid/abandoned counters describe device state. Device counters last until the cap
restarts; unplaced/rejected counts cover the current host connection. **Last boot** reports the MCU's reset
reason when supplied by the firmware. It does not establish the cause of every later disconnect.

## Scanner and Hub roles

**Scanner** uses the C5 to collect observations in its supported bands. **Hub** dedicates its radio to relaying
paired wireless nodes and does not also scan locally. This role separation is intentional. A hub's detail
page offers **Add a wireless node**; selecting Hub is not proof that a remote node is paired or forwarding.

Existing USB adapters retain their coverage when Scout or its peers connect. The C5 supports 2.4 and 5 GHz,
not 6 GHz. A **5 GHz only** assignment leaves 2.4 GHz coverage to other radios. The country setting and global
band choice still constrain assignments. A relay-only hub is excluded from **Nodes N** in live wardrive totals;
that count represents participating scanners, including confirmed remote scanners.

The general node limit is not a GPIO throughput guarantee. This link has finite queues and a small host receive
buffer. Dense observations, Bluetooth and control traffic share that capacity. Wireless hub operation and a
sustainable number of remote scanners have not been accepted on this physical route.

## GPS placement and retained observations

FLOW retains the original source and a bounded observation interval when one can be established. Local Wi-Fi
scans carry measured start/end bounds around their scan midpoint. The host accounts for queueing, fragment
delivery and acknowledgement time, then consults its GPS history. Records need a sufficiently narrow interval
covered by valid fixes before they can produce a geotagged row. They never use the arrival position as a
substitute for an unknown capture time.

BLE callbacks and legacy wireless relay records lack a complete observation-time bound on this route. Their
counts and detections can remain visible while the record is **unplaced**, without a geotagged upload row.
GPS-tagged relay recording therefore remains a blocker for full GPIO hub wardriving. This rule does not alter
ordinary USB-node placement. The successful mixed-adapter test's BLE rows cannot be attributed to Scout.

Recording generations fence late callbacks so data from an earlier recording cannot enter a later one.
The same managed ingestion interface exists for Wardrive and Recon; only the short Wardrive check described
above has physical evidence here. A scan SDK timeout makes subsequent local Wi-Fi timing unknown until a
node restart, rather than claiming an uncertain observation time is precise.

## If the link is interrupted

The Scout connection can fail while GPS remains locked. GPS uses its separate UART. An interrupted C5
exchange does not establish that the cap was physically removed, and a valid GPS fix does not establish
that the C5 is connected.

Stop and save the active recording before physically changing connections. Record the application/Scout versions, role,
GPS state, last verified link counters and the bounded transport error. Do not post API keys, wireless names,
device addresses or location-bearing captures when reporting a transport fault.

A partial, corrupt or late transfer closes the host link and blocks ordinary reconnection in that application
session. Complete records already accepted before the failure retain their original source and observation
timing; an incomplete or unacknowledged record is never replayed. Other adapters and GPS can continue recording.

### Automatic recovery of a previously connected Scout

After an explicit Scout connection has succeeded and verified its identity in this app session, the node
manager can recover an unexpected terminal GPIO transport failure in Wardrive or Recon. The Scout must
still be configured and the same recording must still own it. A failed first connection or an absent cap
does not start automatic recovery. The manager owns one recovery worker. Opening My nodes, Connection
status or GPIO link only reads its cached progress and never starts another worker.
Recovery remains active until any abandoned replacement link has released its port lease. If a newly
connected link fails as its recovery worker exits, the failure retains the same activity token and uses
only the remaining retry allowance. It does not reset the two-attempt budget.

The sequence is deliberately conservative:

1. The failed transport is closed and quarantined. The failed request and uncertain acknowledgement are
   not replayed. USB scanners and the separate GPS receiver retain their existing owners and settings.
2. **Waiting for lease** shows the supervised quiet period. Recovery keeps the existing approximately
   32-second wait so the firmware's 30-second idle lease can expire, with an empty host transmit queue.
   A countdown reaching zero does not establish that the session is usable.
3. **Reconnecting…** covers opening a new session and checking its identity and accepted firmware. The
   replacement must still belong to the same activity. A recording that has stopped cannot receive the
   recovered link or late callbacks from that attempt.
4. **Resumed** appears only after the manager reports a connected Scout and a fresh verified status sample
   is available. Saved node identity, role and band choices remain in place. While disconnected, the C5
   cannot contribute new sightings; recovery cannot reconstruct observations missed during that gap.
5. The manager allows at most two attempts per recording, with five seconds before the second attempt
   and a new full quiet wait for each attempt. Exhausted attempts, or a refused identity, host or firmware
   profile, show **Recover manually**. Save the recording before using explicit recovery or a power cycle.

**Stop + save** remains available during the wait and reconnect. Leaving the connection page with Esc
only returns to the previous screen; it does not cancel the recording's background recovery. Stopping the
recording cancels its recovery ownership. No recovery action resets the cap, changes power rails, changes
GPIO routing, restarts GPS, or reconfigures USB Wi-Fi adapters.

The automated tests cover cancellation, stale callbacks, identity checks and progress display. They do
not establish recovery from every physical contact fault or prove uninterrupted reception on a long drive.

### Explicit recovery after saving

After saving, open **Node > My nodes > Scout Cap > Connection status** and choose **Recover C5**. Recovery waits
about 32 seconds without sending requests, allowing the reviewed firmware's 30-second lease to expire. It
requires an empty host transmit queue throughout and discards only a bounded amount of stale input. It then
uses a fresh session identifier and verifies the firmware and board identity before clearing the interrupted
state. It does not reset the board, change GPIO routing, alter GPS or send any part of the failed request again.
This manual operation remains blocked during Wardrive, Recon and flashing and can be cancelled. The internal
recording-owned recovery path does not remove that restriction from the UI or public manual API.

The recovery page counts down the supervised lease wait, then shows connection verification. Reaching zero
does not mean the C5 is connected: the new session and identity must still pass. Esc returns to the node list;
after cleanup, a brief message confirms cancellation and any remaining recovery requirement. It does not by
itself mean the cap needs a power cycle. After the cancelled worker
finishes cleanup, open the page again to retry. A cancelled or failed attempt receives a fresh full wait on the
next recovery; time spent outside that supervised wait is not credited. GPS status is shown independently.
An unanswered Connect request cannot distinguish an absent cap from other communication failures, so it also
requires recovery before another attempt in the same app session.

These rendered examples show the interrupted link and the explicit recovery action:

<p>
  <img src="screens/scout-interrupted.png" width="320" alt="Scout GPIO link retains its last verified counters and shows a serial write timeout">
  <img src="screens/scout-recover.png" width="320" alt="Recover C5 is available after saving, with GPS shown independently">
</p>

**Last fault** distinguishes serial write/reply failures, rejected replies, host checks and the session limit.
**UART clock check timed out** means a query of the host clock used for UART timing took too long. It is separate
from the system date and NTP synchronization used by HTTPS uploads. From 1.5.11, only this read-only query
receives up to six attempts within a three-second decision budget before a serial request. Each query is
limited to at most 0.4 seconds, with bounded waits between attempts. A result returned after its deadline
cannot authorize transmission; the host needs a fresh successful check. Cancellation, a wrong clock value,
changed pin configuration or exhausted retries still stop the connection. Operating-system scheduling can
delay the return beyond the decision budget, but cannot make a late result valid.

These retries do not send or replay a UART frame. FLOW2 retains pending data and command fragments within
its existing 30-second idle lease; an expired session still requires recovery. Write bursts use the remaining
original 0.5-second transaction budget, and a partial or ambiguous write is not retried. This host-side
correction requires no Scout reflash and makes no GPS, UART routing or power changes.

The current host also distinguishes write timing from reply scheduling. After a GPIO session is established,
POLL, ACK and STATUS replies have a bounded 1.0-second host scheduling allowance. Request writes, OPEN,
CLOCK and COMMAND retain the original 0.5-second limit. This is additional time to collect and validate the
same expected reply, not permission to resend a request. Replies beyond the applicable deadline, partial
writes and corrupt frames still stop the session. GPS observation age and placement uncertainty limits are
unchanged. This host correction needs no firmware flash and does not make recovery instantaneous.

From 1.5.11, the host verifies that the serial descriptor is nonblocking and writes requests in paced
four-byte bursts. It avoids changing serial configuration before each burst and avoids a second wait
after bytes have already been accepted. A temporary full transmit queue can wait within the same
deadline only when no bytes from that burst were accepted. Partial, uncertain and late writes stop the
link; acknowledgements are not replayed. This change does not reset the C5, modify the GPS UART or remove
the protocol's session limits, and it requires no Scout reflash.

Recovery can fail safely. The firmware disables its UART adapter until restart after a local transmit failure.
A partially received first OPEN can also leave a parser prefix without an active lease to expire. Neither
condition is fixed by waiting or by closing and reopening the app. If recovery fails, close Quartermaster,
switch the CardputerZero fully off and disconnect charging and powered USB accessories before powering it on
again. Keep the Scout's own USB socket empty while seated. Do not reseat the cap while powered.

The current protocol also has a hard limit of **65,535 native records per session**, including native control
and status records; this is not a unique-network count. The command sequence has its own 65,535-command limit.
At either limit, the host stops without wrapping or replaying and reports **Session limit reached**. Eligible
recording-owned connections can use the same bounded recovery above. If manual action is required, save the
recording before using **Recover C5**. The host does not proactively renew before the limit, so a recovery
gap remains possible on a long or busy drive.

Use the prepared host's recovery/rollback procedure. A full host power-off must use the physical power switch;
a software shutdown alone is not a cap power-cycle. Keep Scout USB disconnected while seated. Use
[the persistent setup's disable procedure](#updates-and-disabling-the-host-setup) to restore its saved boot
configuration. The original factory trial has its own
[one-boot rollback](Scout-GPIO-Trial.md#end-the-trial-and-remove-its-files). Do not remove kernel drivers or
change the display/GPS pin routing live.

## Developer implementation and builds

The [GPIO transport reference](Scout-GPIO-Protocol.md) documents frame sizes, sequence and lease behavior,
native-record timing, source ownership and offline tests for other firmware developers. It is an experimental
protocol contract, not a promise of compatibility with the factory firmware or another project's ESP-NOW frames.

Use **ESP-IDF 5.5.5** and **CMake 4.0.3**, matching the reviewed GPIO image. The script checks both versions
before building and does not install tools. If the activated IDF environment provides another CMake version,
put CMake 4.0.3 in a separate tool environment and select only its binary directory:

```sh
python -m venv build/scout-cmake
build/scout-cmake/bin/python -m pip install --no-deps --only-binary=:all: cmake==4.0.3
export PATH="$(build/scout-cmake/bin/python -c 'import cmake; print(cmake.CMAKE_BIN_DIR)'):$PATH"
```

From that activated IDF environment, build without flashing or changing release assets:

```sh
cd firmware/quartermaster-node
sh build-scout-gpio-flow.sh
```

The script uses `build-scout-gpio-flow-c5`, creates a merged binary and runs the compiled-profile checks.
For the reviewed image's archive order, the GPIO recipe disables the component manager and supplies the
original SDK's empty compatibility component. It temporarily adds missing build inputs and removes its own
unchanged additions on exit. Existing SDK files must match the reviewed inputs; unexpected or changed files
are preserved and make the build fail. These inputs affect this GPIO build only.

The GPIO CI check retains the exact hardware-tested binary and verifies rebuilt executable/data content
against its [build-only ELF reference](../firmware/quartermaster-node/reference/README.md). It validates image
integrity, effective SDK settings and program-load bytes. Host-dependent diagnostic ELF identity can differ
only through the four reviewed, non-loaded debug sections; the result reports `exact_match: false` explicitly.
That identity is visible in diagnostic output. An accepted runtime-equivalent rebuild does not replace the
bundled binary or change its download checksum.
It does not flash hardware, add an image to a public manifest, or enable the host profile. The disarmed GPIO
build, identity bench, Scout USB build and standard C3/C5/C6/S3 builds remain separate. Preserve the repository
licenses and PINGEQUA/upstream credits when adapting code or documentation.
