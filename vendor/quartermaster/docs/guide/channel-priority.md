# Channel priority experiment

[Back to the guide](README.md)

**Channel priority** is an optional development feature under **Settings > Scanning**. Its default is
**Auto**, which keeps the existing scan path. **Popular + full sweeps** lets one eligible USB adapter revisit
channels learned from recent local recordings between full sweeps. It is an experiment, not a promise of
faster scans, more unique networks or a particular result against another wardriver.

## Enable it or return to Auto

1. Stop Wardrive or Recon and wait for saving to finish. The setting is locked during recording, the initial
   GPS wait and scan shutdown.
2. Leave **USB monitor mode**, **Direct scans** and **Radio tuning** Off. Popular priority is unavailable
   while any of those modes is enabled. Changing Channel priority does not change those settings for you.
3. Open **Settings > Scanning > Channel priority** and choose **Popular + full sweeps**.
4. Start Wardrive or Recon. Open **Hardware** to see the selected interface and its actual policy status.
5. To restore the usual behavior, stop and save, then change **Channel priority** back to **Auto**.

An eligible adapter must be on USB, disconnected from a network, selected for scanning, and supported by the
radio helper. The selection is stable for that session and prefers a tri-band adapter when one is available.
The built-in Wi-Fi is not selected for this role. Other USB adapters keep their ordinary path or their explicit
band selections. Bluetooth, Scout Cap, its GPS connection, other nodes, ADS-B and LoRa keep their existing
scan and recording paths.

With only one eligible USB adapter, that adapter can run the experiment. With two, only one uses priority
sweeps. This feature does not automatically restrict either adapter to 5 and 6 GHz. If you deliberately
choose an [explicit band subset](wifi-adapters.md#automatic-wi-fi-and-radio-choices), that selection remains
a hard limit for both its priority and full sweeps. The current driver capabilities and regulatory channel
permissions are also respected.

## What full and priority sweeps mean

The first requested sweep is a full sweep of the selected adapter's permitted channels. After a successful
full sweep, the scheduler allows at most two successful priority sweeps before requesting another full sweep.
A full sweep is also due when at least 15 seconds have passed since the last successful full sweep. A failed
full sweep does not reset that timer or count as completed coverage.

The 15-second value is a scheduling threshold, not a guarantee that a full sweep finishes every 15 seconds.
Quartermaster cannot interrupt a scan already running in the driver. A long sweep, a busy device, recovery or
a configured pause can delay the next request. A completed sweep also cannot prove that every network on
those channels was heard.

A priority sweep requests a smaller permitted frequency set, with up to three learned frequencies per band.
For a permitted band with no learned channels, it includes one permitted frequency as a fallback. Full sweeps
continue covering the remaining permitted channels. Neither the priority list nor an adapter's band choice
changes **Wi-Fi bands kept**, signal filters, hidden-network preferences or GPS qualification for upload logs.

If history is missing, stale, unusable for the permitted bands, or would select the whole frequency set anyway,
Quartermaster keeps the existing ordinary scan path. It does not take ownership of an adapter just to repeat
an equivalent sweep. A helper or ownership failure is shown as unavailable; a failed attempt is not displayed
as a successful priority sweep.

Before acquiring an adapter originally on Auto, Quartermaster lets ordinary scans continue while USB
automatic connection protection prepares. Preparation has a 15-second window from the first check; it does
not block an ordinary sweep already running. Once that window expires, popular mode is disabled for the
rest of that Wardrive or Recon session, even if protection becomes ready later. This is a setup
limit, separate from the full-sweep scheduling threshold and the unchanged driver scan timeout.

The first ownership-acquisition or owned-scan failure on an adapter originally on Auto disables popular
mode for the rest of that session. Ordinary scans resume only after the owned state has been restored
successfully. Quartermaster does not repeatedly take the radio away from NetworkManager to retry the
experiment. The status remains unavailable and records why the experiment stopped; saved settings do not
change. A new session can try the requested popular mode again, or select Auto before starting to leave
the experiment off.

An explicit band subset is never widened as recovery. Its existing bounded acquisition/recovery policy
continues to apply, and an unavailable subset reports the failure. If the priority adapter is removed or
its identity or capabilities change, priority is retired for the session. Replugging it, including rapid
re-enumeration, does not restart popular mode or move it to another USB radio. Uncertain cleanup holds
only the affected scanner until restoration is confirmed.

## Where the channel history comes from

The reader uses recent completed local WiGLE CSV recordings, within a seven-day age window. It reads a
bounded sample outside scan callbacks. Repeated rows for the same access-point address and frequency do
not count as new networks for the channel score. Each sampled pair contributes once, using the newest
containing recording's filename date and a three-day half-life. This is recording-level age, not a packet's
timestamp. A larger score means more distinct sampled pairs weighted toward recent recordings; it does not
establish which channels will be busiest on the next route.

History processing is limited to eight files, 4,096 directory entries, 8 MiB per file, 16 MiB in total,
80,000 input rows and a sample of 16,000 distinct address/frequency pairs. The result is an in-memory
frequency-score profile that expires after 24 hours, or when its source becomes too old. It is not written
as another network database and does not upload history. Raw names, addresses and positions are not included
in the profile or the diagnostic export. Existing recordings retain their usual privacy and file-management
behavior. A truncated sample is recorded as such in the performance metadata.

## Read the actual status

**Hardware** adds a Channel priority card only while the experiment is selected. Its title includes the
selected interface when available. **Full sweep** and **Priority sweep** describe an active prepared scanner;
**Waiting**, **No usable history**, **No eligible USB adapter** and **Unavailable** do not claim an active
priority scan. The ordinary adapter card retains all assigned band badges during a priority sweep. Those
badges describe the allowed coverage, not simultaneous reception across every channel.

**No usable history** means the history read finished without a usable recent profile for the permitted
channels. Ordinary scanning continues; the message does not imply that a background reader is still running.

The policy card shows the learned-channel count and age of the last successful full sweep. Before one
succeeds, the age is **Waiting**. **Settings > Diagnostics** and a saved log's **Performance** page also show
the policy state, learned count, full-sweep age, completed full/priority sweep totals and priority passes since
the most recent full sweep. A saved report describes the final sampled state, not a complete channel trace.
Exported reports omit the selected interface and the learned frequency list.

When a failure is available, the card shows its stage and category instead of the learned-channel count.
**Auto restored** means ownership cleanup has been confirmed and ordinary scanning resumed. **Failure**
with **Waiting** does not claim restoration: the affected scanner is still waiting for cleanup. A startup
message saying **Preparing; ordinary scans continue** means no popular-mode ownership has been acquired.

Saved performance metadata and diagnostic exports retain only controlled stage/category codes, such as
`reserve / busy`, `scan / buffers` or `preflight / guard`. Stages distinguish preflight checks,
NetworkManager ownership transfer, helper reservation, scanning, restoration and worker communication.
Categories distinguish reported timeouts, busy or buffer errors, identity or connection changes, protection
or helper failures, NetworkManager errors, permission or I/O errors, invalid messages and unknown failures.
These fields contain no raw driver output, network names, addresses or positions. They describe where the
software reported a failure; they do not establish why a USB device physically disconnected or re-enumerated.

## Coverage and alerts

All returned Wi-Fi observations still enter the existing recording and alert checks. Popular priority does
not disable alert categories or change their thresholds. It can nevertheless delay or miss a rare-channel
network while moving, because a radio cannot hear channels it is not visiting at that moment. Regular full
sweeps reduce that tradeoff but do not remove it.

With Monitor mode Off, ordinary managed scans do not supply the monitor-only management or probe-frame
evidence required by some Wi-Fi detections. Popular priority is not a substitute for Monitor mode, and full
sweep scheduling cannot guarantee every Wi-Fi alert. Bluetooth detections and the separate ADS-B and LoRa
paths are unchanged.

## Compare it on hardware

Start with a saved Auto baseline. Use the same adapters, antennas, power arrangement, GPS criteria and
recording filters for the comparison. Match the route, direction, duration and time of day as closely as
possible. Alternate Auto and Popular runs instead of comparing a single pair on different routes. Record
unique Wi-Fi counts separately from Bluetooth counts and repeated CSV rows.

During each test, check Scout connection, GPS fix, adapter errors and whether the priority card reaches both
full and priority phases. After Stop + save, compare completed sweeps, sweep time, errors, new entries and
GPS gaps in Performance. A higher sweep count alone does not prove better channel coverage or more unique
networks. Return to Auto if reception, stability or relevant alerts get worse. Software tests cover scheduling
and isolation, but physical driver behavior and long mixed-adapter drives still require acceptance.
