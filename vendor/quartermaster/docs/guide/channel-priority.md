# Channel priority and radio coordination

[Back to the guide](README.md)

From Quartermaster 1.5.12, every **Channel priority** choice uses the same channel-sharing coordinator.
**Auto** is still the default selection, but its automatic radio behavior changes: eligible USB radios
and verified supported native nodes receive channel shares instead of each repeating the whole enabled
frequency set. The three choices control how the assigned channels are visited.

| Choice | What each participating radio does |
| --- | --- |
| **Auto** | Repeatedly scans its entire assigned share. |
| **Popular + full sweeps** | Eligible USB radios revisit learned channels inside their own shares, with regular full sweeps of those shares. Native nodes scan their full assigned shares. |
| **Full + popular (2 USB)** | With at least two eligible USB radios, one stable USB participant uses learned-channel revisits. Other radios scan their full shares. With fewer than two eligible USB radios, all participants scan their full shares. |

A **full sweep** means all channels assigned to that radio, not every channel in the combined plan.
The mixed mode retains its separate purpose without requiring one adapter to duplicate another adapter's
channels. Popular revisits never authorize channels outside the current assignment.

A shorter requested channel list or a larger scan count
does not guarantee more unique networks, faster physical scans or better alerts while moving.

## Choose a mode

1. Stop Wardrive or Recon and wait for saving and radio cleanup to finish. The choice is also locked during
   the initial GPS wait.
2. Open **Settings > Scanning > Channel priority** and choose a visit mode.
3. Start Wardrive or Recon and open **Hardware** to inspect the actual assignment status.

Monitor mode and Direct scans remain separately selectable and use their existing owners instead of
the exact-sharing coordinator. The status identifies their independent scanning. Changing Channel
priority does not switch them off. Radio tuning can be used with sharing: the same managed scan owner
applies and restores its tuning, without opening a second lease. An older helper that lacks this
capability reports tuning as unavailable while retaining supported sharing. Monitor remains Off by default.

## Share channels

Sharing is now the common behavior underneath all three choices, rather than a fourth menu option.
The coordinator divides permitted Wi-Fi frequencies according to actual hardware support and saved band
constraints. Two radios can both show **5 + 6 GHz** while owning different individual channels. A dual-band
adapter cannot receive 6 GHz work. A radio selected for **5 GHz only** stays within that limit throughout
qualification, sharing, fallback and recovery. Disabled radios remain excluded.

The built-in Wi-Fi retains NetworkManager control, its internet role and ordinary application scans.
It continues scanning alongside controlled USB radios and nodes, including when they cover 2.4 GHz.
This independent overlap is allowed: internal scans never reserve channels or remove work from the
controlled shares. Hardware and diagnostics identify the internal radio as independent. Only settled
USB/native shares are disjoint among their controlled participants; this does not claim globally
exclusive radio activity. See [independent internal scans](../design/internal-scan-fallback.md).
The allocation depends on available radios, their constraints and current evidence. Bluetooth keeps
its selected controller.

On CardputerZero, a configured Scout Cap scanner can participate through its top connector while its own
USB socket remains empty. Its saved Wi-Fi bands constrain its share. Its separate GPS connection and
Bluetooth setting are unchanged. Stock hardware plus Scout can operate without USB Wi-Fi; stock hardware
alone continues ordinary scanning and cannot gain extra supported bands from the setting.

Verified local native nodes can participate through their existing plan/status checks. Native ESP-NOW
leaves can also participate when both their hub and leaf firmware advertise the new `coord1` capability
and the host receives fresh matching end-to-end plan receipts. A connected hub or a relayed observation
alone does not qualify a leaf. A hub relays traffic and is not counted as scanning coverage.

Older firmware, third-party compatibility nodes and unverified receivers keep their independent scan
paths and may overlap shared work. They remain visible and are not silently disabled. The host does not
flash or upgrade a board automatically. Wireless coordination requires matching candidate
node firmware; installing the host package alone does not add the capability to existing boards. The
bundled flasher assets remain the existing stable images. New candidate build outputs are separate and
have not been installed automatically. Generic node firmware must not be substituted for a Scout board
image. See the [wireless receipt contract](../../firmware/PROTOCOL.md#native-wireless-coordination-coord1).

Wireless leases control Wi-Fi work only. Saved leaf band constraints and Bluetooth choices remain in
effect. Loss of a valid lease stops the coordinated leaf's Wi-Fi work while preserving its contact path;
the host reallocates only with fresh evidence. Rejoining leaves must qualify again. These software
checks do not establish physical cluster range, radio yield or long-duration reliability.

Eligible USB radios are preferred over nodes for learned popular-channel ownership where possible.
This preference does not omit other channels or force a radio beyond its capability or chosen bands.
If a participant receives an empty share, it waits rather than interpreting that empty list as an
unrestricted scan. Unsupported and independently scanning radios remain distinguished from shared radios.

## Full + popular with two USB adapters

The mixed choice selects one stable eligible USB participant for revisits when at least two USB radios
can participate. The remaining USB radios and native nodes repeatedly scan their full assigned shares.
The receivers need not be identical or have overlapping full-band capability. Explicit band selections
remain hard limits rather than excluding the radio from coordination.

Without two eligible USB radios or usable learned channels inside the chosen share, the mode uses full
assigned sweeps. It does not narrow another radio to an empty or unsupported band to manufacture a pair.
A receiver must qualify through the normal ownership and completion checks; remembering its interface
name or detecting a USB device is not enough.

## What full and priority sweeps mean

The first requested sweep covers the full assigned share. A USB participant using popular revisits can
then request a smaller learned subset of that same share. Regular full assigned sweeps preserve visits
to the remaining channels. A failed, aborted or expired scan is not counted as a completed sweep.

At most two successful priority sweeps follow a successful full sweep before another full sweep is due.
A first priority sweep revisits learned channels across the assigned bands. When the share includes
learned 5 GHz channels, the second priority sweep focuses on those channels; otherwise it repeats the
ordinary learned subset. This does not add a scan pass or widen the assignment. The following full sweep
still covers every assigned channel, including 2.4 GHz and 6 GHz where enabled.
A full sweep is also due after 15 seconds since the last completed full sweep. This is a scheduling
threshold, not a promise that a driver finishes every 15 seconds; in-flight scans, recovery and configured
pauses can delay the next request. A changed assignment starts with a fresh full sweep.

The preferred subset contains up to three learned frequencies per assigned band. For an assigned band
without a learned entry it can include one permitted frequency. It never imports a frequency from
another participant's share. The ownership preference for USB radios does not prove greater RF yield.

History that is missing, stale, unusable within the assignment or no smaller than the full share leaves
that participant on full assigned sweeps. Channel priority does not shorten firmware dwell times, extend
regulatory permissions or change Wi-Fi bands kept, signal filters, hidden-network preferences or GPS
qualification. Scan scheduling thresholds are not promises about driver completion times.

## Optional monitor dwell

When Monitor is enabled with **All USB**, Popular can also give learned channels a bounded amount of
extra listening time. The existing full-band monitor plan keeps its channel membership and fair overflow.
Its normal 150 ms visits can grow to 250 ms, with no more than 600 ms of added time per radio in a plan
and only within the 12-second estimated plan budget. Full + popular applies this to one listener when
at least two are available. Without usable completed-recording history, baseline timing remains.

This is separate from managed scan requests and native node plans. Monitor and Direct scans still use
independent owners; this option does not make them globally exclusive with nodes or NetworkManager.
Driver switching and fallback can take longer than the requested timings. Longer dwell may help hear
intermittent frames on a popular channel, but it can delay visits elsewhere. See the
[monitor dwell design](../design/monitor-popular-dwell.md) for the limits and hardware checks.

## Where the popular list comes from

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

## Changes, recovery and status

Adding, removing or reconnecting a receiver triggers reallocation. Surviving receivers first expand
within their permitted frequencies. Old work is reduced only after fresh replacement receipts exist.
Temporary overlap is expected during handoff. Returning hardware must qualify again; old callbacks and
stale node status cannot qualify a new plan. If no surviving receiver can cover required work, the UI
shows **Some channels unavailable** and the unassigned count while reachable work continues.

**Hardware** shows the Channel priority card for Auto as well as both popular modes. **Channels shared**
means a settled operational assignment, not simultaneous listening or proof that all networks were heard.
**Some radios scan independently** discloses supported independent paths. Band badges describe assigned
work, not constant reception on every channel.

**Independent scans restored** means ownership cleanup has confirmed the fallback path can resume. It
does not claim that sharing has resumed. Temporary failures can retry after confirmed restoration,
fresh ordinary native status and a stable receiver inventory. Whole-plan retries are bounded to three
attempts with 10-, 20- and 40-second backoff; individual radio failure budgets are retained. Invalid plans,
uncertain cleanup and exhausted budgets remain visible. Stop blocks new recovery work immediately.

Diagnostics and saved Performance retain the visit mode, bounded sharing counts, USB revisit/full-share
role counts, controlled failure cause and recovery progress. Role counts describe confirmed current
assignments, not RF reception. Reports omit raw hardware identities, frequency lists and failure text.
Saved final status is not a trace of every earlier plan. Historical reports retain their original policy
meaning and may show the old full-scan partner age or **Share channels** label.

## Existing settings

Existing `auto`, `popular` and `coordinated` selections retain those saved values. The former `shared`
choice becomes `auto`, which now uses coordinated full assigned sweeps. Loading does not rewrite the
configuration; a later normal save records the canonical value through the existing backup mechanism.
No adapter band choice, Disabled state, Monitor preference, Scout setting, GPS option or alert choice is
reset by this migration. Older retired, unversioned band limits remain ignored.

## Coverage, alerts and physical comparison

All accepted observations enter the existing recording and alert checks. Popular revisits do not disable
alert categories, but can delay or miss rare-channel networks while moving. Full assigned sweeps reduce
that tradeoff without eliminating it. Monitor-only detections still require the appropriate monitor
evidence. GPS, Bluetooth, ADS-B and LoRa keep their existing roles.

Compare modes using the same receivers, antenna placement, power arrangement, route, duration, GPS
criteria and recording filters. Alternate runs rather than treating one pair on different routes as
proof. Compare unique networks, scan errors, completed work and GPS gaps separately. Software tests do
not establish RF yield or long-duration USB/Scout stability.

See the [shared-channel design](../design/shared-channels.md) for handoff and recovery checks and the
[visit scheduling design](../design/coordinated-scanning.md) for the three modes.
