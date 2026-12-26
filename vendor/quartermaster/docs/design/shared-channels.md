# Shared channel assignments

Shared allocation underlies all three Channel priority choices: **Auto**, **Popular + full sweeps** and
**Full + popular (2 USB)**. It assigns exact enabled Wi-Fi frequencies to eligible USB adapters and verified
Quartermaster nodes. Supported native wireless leaves also require matching `coord1` hub/leaf firmware
and fresh end-to-end receipts. Auto remains the default choice, with full sweeps of each assigned share.
The other choices change visits inside the shares. Saved monitor settings, band filters, GPS source,
Bluetooth controller, credentials and recording format are preserved.

This is a scheduling feature, not a guarantee of more networks. Receiver sensitivity, antennas, movement,
channel dwell, driver behavior and scan failures still affect reception. A successful scan operation is
evidence that a request completed. It does not prove that every access point on every requested channel
was heard. Compare saved unique Wi-Fi totals and scan outcomes over repeatable routes before preferring
one visit schedule to another.

## Select the mode

1. Stop Wardrive or Recon and wait for saving and radio cleanup to finish.
2. Keep **USB monitor mode** and **Direct scans** Off. **Radio tuning** may keep its existing setting.
3. Open **Settings > Scanning > Channel priority** and choose a visit mode.
4. Connect any supported node normally. For Scout, use **Node > My nodes > Scout Cap** with its own USB
   socket empty while seated. Wait for GPS using the existing hardware screen.
5. Start the activity and check **Hardware** for the assignment phase. Auto uses full assigned sweeps;
   selecting it does not disable coordination. Stop and save before changing the visit mode.

| Display | Meaning |
| --- | --- |
| Preparing shared scans | Checking eligible receivers and their owned request paths. |
| Reassigning channels | The available receivers changed; replacement work is being prepared. |
| Expanding coverage | Existing work is retained while replacement receivers accept additional work. |
| Applying channel shares | Final reductions have been proposed; their receipts are still being checked. |
| Channels shared | Eligible participants have confirmed the final plan, with no unassigned target channels. |
| Some channels unavailable | The settled plan assigns reachable work, but no eligible participant can cover every target frequency. The detail shows the unassigned count. |
| Scanning, with an internal-radio count | Only fresh ordinary internal coverage is participating; no extra USB or node channel share is claimed. |
| Some radios scan independently | Eligible participants share their work, but other receivers remain independent and can overlap. |
| Independent radio status unknown | The current independent-radio inventory could not be confirmed. This is not a claim that every radio has a separate channel set. |
| Restoring radio ownership | Cleanup is pending; ordinary USB requests are not yet permitted on an uncertain lease. |
| Independent scans restored | The affected temporary USB ownership has been restored. The saved mode choice is unchanged. |

Two adapters can both display **5 + 6 GHz** while scanning different channels within those bands. Band
badges describe the bands in the current request, not its exact frequency list. They do not establish
that two adapters are repeating the same channel share. A radio with **No channels assigned** is idle.

## Participants and limits

| Participant | Role in shared scanning |
| --- | --- |
| Eligible USB Wi-Fi adapter | Owned managed-mode requests for its exact frequency share. Current driver capabilities, legal frequencies and the saved per-adapter band choice are hard limits. |
| Built-in Wi-Fi included in the scan inventory | Ordinary NetworkManager scanning and internet access continue independently. Overlap is allowed; its capabilities and scan completions never remove work from controlled USB/native shares. |
| Verified supported local Quartermaster node | Receives an exact channel plan within its country, capabilities and saved band preference. A fresh status report and matching command acknowledgements establish its current assignment. |
| Scout Cap scanner | Participates as a local native node through its existing verified GPIO connection on CardputerZero only. Its separate GPS connection is unchanged. |
| Supported native wireless leaf | Participates only when its hub and leaf advertise `coord1`, its exact current plan has a correlated receipt, and its bounded Wi-Fi lease remains valid. Country, saved bands and Bluetooth choices remain constraints. |
| Hub | Relays nodes and is not itself a scanning participant. |
| Older, third-party, unsupported or unverified wireless node | Keeps its existing independent behavior. Its presence is not evidence that USB work can be removed. No board is automatically flashed. |
| USB adapter with an explicit per-adapter band choice | Participates within the selected bands, using one shared scan owner. A 5 GHz choice never becomes a 2.4 or 6 GHz request during preparation or recovery. |
| Disabled adapter | Does not receive shared scan work. |

Sharing applies to participating receivers. Independent receivers can still overlap their work. The UI must
not turn an incomplete assignment, pending cleanup or independent coverage into an unconditional claim
that every radio has a different channel set.

The mode requires Monitor and Direct scans to be Off. It does not switch them off itself.
An adapter that is connected to a network or carrying the default route is not taken over. The existing
automatic-connection guard prevents eligible USB scanners from joining saved networks during an activity
and restores only the state it actually changed when ownership ends.

### Radio tuning with shared scans

With Radio tuning enabled, each eligible USB adapter's existing managed scan owner also applies its
tuning. There is no second tuning session competing with that owner. Tuning is requested after the
physical adapter and exclusive scan reservation are verified, before the next sweep. Its saved setting
does not change the channel allocation, enabled bands, Scout settings, GPS source or Bluetooth settings.

The helper records the adapter identity and previous power-save state before changing it. Cleanup drains
the scan, restores that same adapter's power-save state and returns transmit-power policy to automatic,
then releases the reservation and returns control to NetworkManager. This does not reproduce an unknown
prior manual transmit-power policy. A replacement adapter that inherits the interface name never receives
the old adapter's restoration writes. Uncertain cleanup keeps ownership pending rather than permitting
another scanner to race it.

Power guard can request tuning to be undone on one physical adapter. The scan owner applies that request
between sweeps; the UI shows it as pending until confirmed. It remains eased while that adapter stays
present. Other adapters continue their assigned work. Built-in internet Wi-Fi and Scout do not receive
these USB tuning commands.

If a USB adapter becomes idle because another receiver covers its whole share, its existing owner can
still apply a pending tuning undo. This does not start a scan, create a new lease or enable tuning on an
idle radio. Power guard's existing recovery for a known stalled USB adapter also remains available through
a short-lived control connection. The helper still refuses working adapters, unrelated devices and
requests outside its existing reset limits.

This path requires the helper capability `exclusive_tuning_v1`. An older helper can continue its existing
shared scans without an unknown tuning command. Hardware then reports Radio tuning as unavailable rather
than claiming that power saving was disabled. No tuning commands are sent for a radio outside the
eligible shared set. A known owner shows tuning as pending while its ownership is being restored.
The saved preference is retained for a later eligible reservation.

## Hardware combinations

The policy does not require two USB adapters, and it does not assume that all radios are tri-band. The
examples below describe eligible frequencies after current user selections and regulatory limits have
been applied. A configured band is an allowed set, not a promise that every radio will scan that whole
band after work is divided.

| Configuration | Expected division of work |
| --- | --- |
| Stock CardputerZero only | Its built-in Wi-Fi keeps ordinary scans. There is no extra receiver to accelerate or divide that work. |
| Stock CardputerZero and Scout, no USB Wi-Fi | Scout scans its permitted 2.4 and 5 GHz work. Internal Wi-Fi continues ordinary scans independently, with overlap allowed. |
| Stock and one dual-band USB adapter | The USB adapter takes its permitted 2.4 and 5 GHz work while internal scanning continues. Neither radio acquires 6 GHz capability through software. |
| Stock and one tri-band USB adapter | The USB adapter scans its permitted 2.4, 5 and 6 GHz frequencies. Internal application scans continue independently. |
| Stock, one USB adapter and Scout | The USB adapter and Scout split only frequencies each can perform. Only a capable USB adapter can take 6 GHz. |
| Stock, mixed dual-band and tri-band USB adapters | Both USB adapters participate. Frequencies available only to the tri-band adapter stay with it; overlapping capabilities can be divided. |
| Stock, two tri-band USB adapters and Scout | Both USB adapters and Scout share the permitted target. Two radios can have the same band labels while receiving different channels. |
| Multiple verified native nodes, with or without USB adapters | Each qualified local node or `coord1` wireless leaf receives an exact share within its own capabilities and saved Wi-Fi bands. Other receivers remain independent. |

The built-in radio keeps ordinary NetworkManager scans and its internet connection. Internal scanning
continues alongside every configuration above, with overlap allowed. It is reported as independent and
never reserves channels or qualifies a controlled handoff. Settled USB/native shares remain disjoint
among controlled participants, subject to capabilities and saved constraints. Additional internal radios
also remain independent. See [independent internal scans](internal-scan-fallback.md).

If Scout is set to 2.4 + 5 GHz with Bluetooth enabled, the Wi-Fi allocator can assign either permitted
Wi-Fi band. It preserves the separate Bluetooth setting, including when Scout receives no Wi-Fi channels.
This does not divide Bluetooth channels among receivers or promise simultaneous Wi-Fi and Bluetooth
reception from a chip with a shared radio. GPS keeps its existing connection and lifecycle.

## Allocation

`quartermaster/radio/work_plan.py` calculates a bounded deterministic proposal. Each radio supplies enabled
frequencies, an estimated channel cost and an overhead. Frequencies with fewer capable receivers are
assigned first, so work such as 6 GHz is not accidentally left to a receiver that cannot perform it. The
remaining work goes to a capable receiver with the lowest projected load. Stable identities break ties;
interface names such as `wlan1` are not permanent hardware identities.

The USB input is the intersection of hardware-supported frequencies, currently enabled legal frequencies
and the saved adapter band choice. Node inputs also respect their chip capabilities, country and saved
Wi-Fi selection. One scan owner applies each USB share; explicit band choices do not create a second
helper lease alongside sharing. Bluetooth choices are not inputs to Wi-Fi channel ownership.

USB cost estimates come from completed owned requests. The initial node estimate is conservative and is
not a measured hardware benchmark. The allocator minimizes estimated workload with a greedy method; it
does not claim a mathematically optimal schedule. Its prior-assignment tolerance reduces unnecessary
movement of work between radios. An empty assignment means idle, never an unrestricted scan.

The required frequency set is explicit. Losing a radio cannot silently shrink that target and make an
incomplete plan appear complete. Frequencies with no remaining eligible receiver are reported as
unassigned. Disabled channels are never re-enabled by the planner.

An incomplete plan still assigns every reachable frequency. For example, if the only 6 GHz adapter is
removed, the remaining eligible radios can continue sharing their permitted 2.4 and 5 GHz work while the
unavailable 6 GHz channels remain visible. Returning a capable adapter can restore that coverage. A newly
observed legal or selected-band scope for a known present source replaces that source's former scope;
physical absence retains its missing coverage. Starting a new activity builds a new target from the
current settings. Frequencies no longer permitted on a radio must not be requested as recovery.
Live radio-assignment edits are blocked during the activity. A source filtered out before discovery is not
treated as permission to erase its previously required frequencies from a running plan; restart the
activity after changing enabled sources so the new target reflects that choice.

## Learned popular channels

Sharing reuses the existing bounded local channel-history profile. When a fresh usable profile identifies
popular frequencies, a capable eligible USB adapter receives those frequencies instead of Scout or
another local node. This ownership rule takes precedence over keeping a previous node assignment or
estimating that the node is faster. Other frequencies are still allocated; this is not a popular-only scan.

The rule applies separately to each frequency. A USB adapter restricted to 6 GHz cannot take a learned
5 GHz frequency away from Scout. If no eligible USB adapter supports a popular frequency, Scout or another
capable local node can receive it. Stock-plus-Scout users therefore do not lose those channels. Internal
scans remain independent and can overlap these controlled shares. They do not reserve frequencies or
replace the fresh USB/native receipts required to confirm an assignment.

There is no hard-coded list claiming that particular 5 GHz channels are always popular. The existing
profile chooses up to three frequencies per band from recent completed recordings, with its existing
fallback for a band without a learned score. The history reader works in the background with bounded
resources; allocation callbacks do not read recording files. Without usable recent history, sharing
continues with the deterministic capability-based split. It does not claim to have learned busy channels.
See [where channel history comes from](../guide/channel-priority.md#where-the-channel-history-comes-from).

If the background profile becomes available after sharing starts, or its usable preference changes, the
new preference enters through another staged handoff. Existing healthy USB leases remain open; the
history result does not justify an immediate unconfirmed reduction of a node's work.

## Handoff order

An immediate switch to non-overlapping requests can leave a gap if one receiver has not accepted its new
work. The runtime therefore uses a staged transition:

1. Acquire eligible USB ownership through the existing helper. Confirm preparatory owned full requests.
   The coordinator does not repeatedly take and release NetworkManager ownership for each frequency set.
2. Propose a new generation of exact assignments. During expansion, each existing receiver keeps its
   current share and adds its proposed new work. A newly attached receiver proves its request path first.
3. Wait for receipts matching that generation, hardware identity and exact requested frequencies. Node
   receipts must match the expanded plan, current activity and fresh running status.
4. Reduce old shares only after replacement coverage has been accepted. Wait for final matching receipts
   before displaying confirmed sharing.

Temporary overlap during preparation and handoff is intentional. It prevents the software from deliberately
removing old work before replacement work is established. Physical unplugging or receiver failure can
still interrupt reception; no scheduling algorithm can recover a transmission that no receiver heard.

The scanner pins its effective request and callback before a scan begins. Discovery cannot relabel an old
completion as evidence for a replacement adapter or a newer assignment. Stop, another recording, a changed
node identity, a different country or a changed capability set invalidates the relevant generation.
The accepted result bands are pinned separately from the current request. A narrower visit can retain
fresh cached observations from the radio's supported, user-enabled bands without requesting those channels
again. Existing age and recording checks still apply. Cached observations never qualify unrequested
coverage or turn a preferred subset into a completed full share.
Remembering a native node's target scope uses a separate stable source identifier. A reconnect can revise
that known source's legal or selected frequencies, but receipts continue to use the new connection
identity. The stable source identifier cannot make an old connection's status qualify a replacement.

## Node receipts and ownership

`quartermaster/nodes/shared_channels.py` manages temporary owner-scoped node plan tickets. The ordinary
node planner is retained as the fallback. A ticket is tied to the activity, recording generation, verified
link identities, firmware, capabilities and settings context. It expires unless renewed.
The local running-status receipt is valid for at most 10 seconds, and the temporary host-side node override
ticket lasts 20 seconds without renewal. Neither value changes the independent Scout GPIO transport lease.

A usable local node receipt includes the exact plan version, an accepted PLAN acknowledgement, an accepted
START acknowledgement, and a fresh validated `@S` running-status record for the same recording. General
serial traffic, a rising sweep counter or the word Live is not sufficient. A delayed status record that
crosses a recording boundary cannot qualify the next recording.

Wireless leaves use a different receipt path. `nodes.coordination` requires `coord1` on both the hub and
leaf and a fresh correlated hub response before requesting a leaf lease. Each leaf response must match
the request token, current recording, hub incarnation, leaf boot, activity epoch and exact plan version,
channel masks, country and BLE flag. Its running and allowed flags must qualify current work. The host
subtracts the complete request round trip from reported remaining lease time and uses an evidence age
limit of eight seconds. Queueing a remote command, receiving a PLAN acknowledgement or observing a
network does not replace that receipt.

The firmware lease lasts at most ten seconds and gates only Wi-Fi scanning. A plan and its generations
are captured together; a batch from an older generation prevents a new plan from qualifying until that
batch ends. An active batch of the exact current generation can qualify, so a routine refresh does not
force the radio to be idle. Expiry prevents new batches and the air-node wait checks expiry at 50 ms
intervals before requesting a driver stop. This bounds the software check interval, not driver stop
completion. Bluetooth and the ESP-NOW contact path retain their existing controls.

The host limits routine coordination traffic to four requests per second with a burst of four, at most eight
pending correlations and at most eight queued coordination commands per hub link. Saturation defers
new requests rather than evicting observations or ordinary commands. Stale or mismatched evidence does
not qualify sharing. Stop and a new recording clear the old correlation context; delayed responses
cannot restart the old assignment. See [the protocol contract](../../firmware/PROTOCOL.md#native-wireless-coordination-coord1)
for field definitions, expiry and compatibility boundaries. Software tests cover the supported 17-leaf
capacity with synthetic traffic; physical cluster acceptance is still required.

The node ticket's stage operation expands existing and proposed work. Its commit operation checks current
expanded receipts and requires replacement frequencies for work removed from the final node shares.
Conflicting final node shares are refused. These are internal ownership contracts; external data cannot
grant itself a trusted assignment by supplying an arbitrary status string.

Scout transport recovery uses a fresh verified session. A recovered link must establish new plan receipts
before its presence can reduce USB work again. Recovery does not reset GPS or move its UART. See
[Scout GPIO connection and recovery](../Scout-GPIO-Flow.md).

## Failure and cleanup

Aborted, timed-out, cancelled or unverified requests are not successful ownership receipts. A stale
receipt cannot continue justifying a reduced share after the latest request failed. The coordinator
distinguishes a changed set of receivers from a terminal ownership or handoff failure.

When a USB adapter disappears, or a native node loses its usable running receipt, a new assignment
generation invalidates the old callbacks. Surviving ready USB workers expand within their permitted
bands. Native overrides are released when their participants change, and survivors return through the
ordinary node planner before a fresh ticket stages replacement work. A restored Scout connection has a
new link identity and must qualify again. Its old acknowledgements cannot establish the new connection's
share, even when the visible node name stays the same.

Newly attached and returning receivers enter through qualification and the same expansion-before-reduction
handoff. Sharing can resume during the current activity; a normal hardware removal does not permanently
retire the policy for that recording. Surviving work can settle into a degraded plan if a required band
has no remaining eligible hardware. Reconnection can fill that gap once fresh requests succeed.

The runtime limits repeated failures instead of repeatedly acquiring the same broken USB connection:

- A failed USB connection instance is temporarily quarantined while other eligible radios take over its
  work. A retry is eligible after a five-second delay for the first failure and a ten-second delay for the
  second failure, only after the previous lease has been restored. It must complete qualification again.
- A genuinely new USB connection instance also enters through restoration and qualification. Reusing an
  interface name does not reuse its receipts or reset the physical radio's failure history. Three failures
  for the same physical radio identity stop further shared attempts for that radio until a new activity.
- A native node with stale sharing evidence is excluded until fresh accepted ordinary-plan status permits
  it to qualify again. Repeated ticket-renewal failures are bounded to three for the same native identity
  and settings context; exhausting that bound retires the sharing policy for the activity.
- Qualification and expansion have a 120-second software deadline. Receivers that fail to qualify can be
  excluded and retried within the same bounds. This deadline is not a promised recovery time or a scan
  dwell setting, and it does not extend a native node's 10-second evidence lifetime.

Temporary handoff timeouts, expired node evidence and observed capability changes can also retire a whole
assignment. After restoring the previous ownership, the coordinator can qualify another plan in the same
activity. It first requires fresh ordinary-plan receipts from present native participants and five seconds
with an unchanged receiver inventory. Whole-plan retries use 10-, 20- and 40-second backoff, with at most
three attempts per activity. These attempts do not reset an individual radio's failure history, native
ticket budget or remembered required-channel coverage. New plans use fresh generations and completion
receipts; callbacks from the previous assignment cannot qualify them.

Changing the receiver inventory while waiting restarts the stability interval. A missing node between
qualification and plan submission is treated as a topology change only when a fresh inventory confirms
that change. An unchanged rejected or invalid plan remains a failure. This distinction prevents a normal
unplug event from being mistaken for a permanently unsupported assignment.

Ownership cleanup is a barrier, not a success assumption. USB ordinary requests cannot resume while a
helper lease has uncertain ownership, and a replacement interface on that PHY cannot acquire a second
lease. Confirmed restoration is shown only after cleanup provides the required evidence. A terminal
fallback can restore ordinary scans for Auto participants. Explicitly restricted participants return to
the separate selected-band owner only after complete restoration; pending or late shared workers pause
rather than silently request channels outside their selected bands. A new sharing attempt must also wait
for any selected-band owner acquired during fallback to release its lease.

Uncertain restoration, invalid confirmations, rejected plans, a changed activity owner and exhausted
failure budgets remain terminal. Restoring ordinary native operation has a bounded wait; a missing
confirmation does not grant permission to continue. Stop and start a new activity to try a terminally
failed sharing policy again. Stop blocks retries immediately, before scanner shutdown completes, and a
cancelled final scan cannot spend a radio's recovery budget or reopen ownership.

None of these transitions rewrites the saved Channel priority, adapter bands or monitor preference.
Stop and a different recording owner prevent further acquisition or late plan commits. The runtime also
bounds participant and failure-history storage so repeated re-enumeration cannot accumulate unlimited
state. Other radios and recording sources keep their own lifecycle.

Idle shared participants do not generate fake completed sweeps, empty recording batches or radio errors.
They wait briefly and cancelably so an empty share cannot become a busy loop. GPS and Bluetooth placement,
accepted-record preservation and Stop + save remain independent of the allocation callback.

## Evidence and privacy

The live Hardware screen can show current assignment bands. Exported diagnostics retain bounded phase,
generation and participant counts, plus an allowlisted sharing failure code, retry state, attempt count
and countdown. They do not retain interface names, node identities, frequency lists, SSIDs, addresses,
coordinates, credentials or free-form failure text. No scan callback reads historical recordings for
this policy. Saved reports are collected after stopping; the final stopped state is not a historical
record of every live assignment.

If the independent-radio inventory is unknown, exported diagnostics retain that uncertainty and omit its
count. They do not present an internal conservative limit as an observed number of radios.

Automated tests exercise allocation, staged handoffs, missing participants, stale and malformed receipts,
activity boundaries, exact request pinning, idle behavior, cleanup and display wording. They cannot prove
radio performance, electrical stability or long-duration Scout reliability on every hardware combination.
Physical acceptance requires repeated start/stop cycles, a long recording, hotplug recovery, GPS continuity
and comparison with Auto using the same receivers and route conditions.
