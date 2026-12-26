# Wardrive reference models

These source snapshots were reviewed on 26 December 2026 UTC. Each release tag resolved to the listed
main-branch commit. Revision pins keep the comparison reproducible as upstream development continues.

| Project | Release | Inspected commit |
| --- | --- | --- |
| ESP32DualBandWardriver | v2.5.3 | [`db98fed`](https://github.com/justcallmekoko/ESP32DualBandWardriver/commit/db98fed549079bb5f1e899e131bdcd75c553d3d0) |
| Marauder-CardputerZero | v0.7.0 | [`b777374`](https://github.com/justcallmekoko/Marauder-CardputerZero/commit/b7773743103b89fa22b015af0dd2be6e69f67fa9) |
| Piglet | v3.12 | [`a1f0226`](https://github.com/Hamspiced/piglet/commit/a1f0226c452e9a4cbbbfdcf409f34dc0bbd3d1ed) |

## Quartermaster boundaries

The verified USB partition remains unchanged: two capable adapters divide eligible 2.4, 5 and 6 GHz
frequencies with other qualified controlled scanners. Settled controlled shares are disjoint; staged
handoffs can overlap while replacement work is confirmed. Internal NetworkManager scanning and internet
remain independent, and overlap with controlled scans is allowed. Saved monitor selection remains separate.
See [shared channel assignments](shared-channels.md).

Native ESP32-C5 nodes can receive supported 2.4/5 GHz assignments. C3, C6 and S3 remain supported for
2.4 GHz; no supported ESP32 node receives 6 GHz work. Advertised capabilities, country and saved band
restrictions further narrow assignments. External Linux receivers retain their separate 6 GHz capability.

Scout remains specific to CardputerZero. A verified Scout connection can act as a Scanner or an exclusive
Hub relay; the Hub forwards leaf observations and receives no local scan share. Only one Hub is selected.
The separate GPS receiver and its settings remain unchanged. A GPS fix does not establish radio operation.
Wireless controlled ownership requires matching `coord1` support and fresh correlated hub/leaf evidence.
An accepted command, heartbeat or queued forward is insufficient. See [node roles and Scout](../guide/nodes.md)
and [receipt requirements](shared-channels.md#node-receipts-and-ownership).

## Useful mechanisms and limits

**ESP32DualBandWardriver** smooths recent new-network yield divided by measured scan time, then permits
bounded bonus visits after a full SOLO sweep. Its recent observation history has fixed capacity and expiry.
These are useful scoring and memory principles. Its fixed 40-channel table cannot replace a host's legal
capability union. [Scoring](https://github.com/justcallmekoko/ESP32DualBandWardriver/blob/db98fed549079bb5f1e899e131bdcd75c553d3d0/src/ChannelDwell.cpp#L5-L60),
[bounded history](https://github.com/justcallmekoko/ESP32DualBandWardriver/blob/db98fed549079bb5f1e899e131bdcd75c553d3d0/src/ObservationHistory.h#L9-L92).
Its Applied acknowledgement confirms assignment application; it does not prove a completed sweep or an
atomic global handoff. [Lease and acknowledgement rules](https://github.com/justcallmekoko/ESP32DualBandWardriver/blob/db98fed549079bb5f1e899e131bdcd75c553d3d0/src/ClusterControl.h#L115-L176).

**Marauder-CardputerZero** implements actual monitor dwell, increasing it with bounded recent per-channel
address counts. Quartermaster retains its own cycle budget rather than adopting the three-times-base rule.
Marauder's cluster Core reserves a separate channel-6 radio and disables smart dwell; Quartermaster does
not automatically dedicate a scanning USB adapter to that topology.
[Dwell model](https://github.com/justcallmekoko/Marauder-CardputerZero/blob/b7773743103b89fa22b015af0dd2be6e69f67fa9/src/platform/wardrive_plan.h#L18-L58),
[cluster radio selection](https://github.com/justcallmekoko/Marauder-CardputerZero/blob/b7773743103b89fa22b015af0dd2be6e69f67fa9/src/viewmodel/base_viewmodel.cpp#L6131-L6240).

**Piglet** distinguishes asynchronous running, failed and completed scans, releases results after processing,
and batches storage work. Its yield ranking reorders only Biscuit's assigned 5 GHz list; it does not change
that assignment's membership or dynamically control JCMK/Piglet dwell. Its generic partition followed by
non-C5 channel skipping is unsuitable for Quartermaster's capability-aware ownership.
[Scan lifecycle](https://github.com/Hamspiced/piglet/blob/a1f0226c452e9a4cbbbfdcf409f34dc0bbd3d1ed/Arduino%20Files/Piglet/Scanner.cpp#L112-L174),
[ranking scope](https://github.com/Hamspiced/piglet/blob/a1f0226c452e9a4cbbbfdcf409f34dc0bbd3d1ed/Arduino%20Files/Piglet/MeshNode.cpp#L644-L719),
[channel skipping](https://github.com/Hamspiced/piglet/blob/a1f0226c452e9a4cbbbfdcf409f34dc0bbd3d1ed/Arduino%20Files/Piglet/MeshNode.cpp#L1670-L1684).

## Proposed experiment

Live yield scoring is a proposal and is **not implemented**. Current popularity uses completed-recording
history. A future experiment could score recent distinct observations per measured elapsed time within
already-owned frequencies, with expiry, fixed memory limits and visible pressure counters. It must retain
full sweeps, fair coverage, strict receipts, all recording rules and alert admission. Managed revisits and
monitor dwell need separate measurements. Nominal driver dwell is not elapsed completion time; reception
benefits require repeatable hardware tests. First-encounter-only logging and silently dropping saturated
queues are not adopted.

## Licensing

This document contains original analysis and no imported implementation. ESP32DualBandWardriver declares
[MIT](https://github.com/justcallmekoko/ESP32DualBandWardriver/blob/db98fed549079bb5f1e899e131bdcd75c553d3d0/LICENSE#L1-L21).
Marauder's reviewed platform code identifies
[AGPL-3.0-only](https://github.com/justcallmekoko/Marauder-CardputerZero/blob/b7773743103b89fa22b015af0dd2be6e69f67fa9/src/platform/wardrive_plan.h#L1),
while its [vendored C5 protocol subset](https://github.com/justcallmekoko/Marauder-CardputerZero/blob/b7773743103b89fa22b015af0dd2be6e69f67fa9/src/platform/c5_protocol/README.md#L1-L7)
retains MIT. Piglet's root license declares
[CC BY-NC-SA 4.0](https://github.com/Hamspiced/piglet/blob/a1f0226c452e9a4cbbbfdcf409f34dc0bbd3d1ed/LICENSE#L1).
Any future code reuse requires review of the specific files and their notices.
