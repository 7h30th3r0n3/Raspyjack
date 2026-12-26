# Long-drive memory and recording integrity

Wardrive keeps bounded live device and alert tables while recording observations to disk. A table limit
only bounds memory if other objects stop owning its evicted records. Reducing memory must not remove
observations from a recording or turn an unfinished save into a successful result.

## Live tracker records

The extrema journal tracks records that need resetting when a part ends. Previously that bookkeeping
kept strong references to records after upkeep removed them from the live table. It now replaces an
evicted entry with a weak reference in place. A caller still holding the record receives the same part
reset, but the reset list no longer keeps the entire record alive by itself. Compact extrema metadata
for the open journal remains available when an address reappears.

The active table limits and existing rediscovery behavior are unchanged. An address seen again after
eviction may count as a new live discovery, as before. This change does not redefine unique network
counts across an entire drive.

## Summary tail checks

Appending parked summary records checks that the previous line is complete. An intact file needs only
its final byte read. A torn final line is located backwards in blocks no larger than 64 KiB, then removed
using the existing last-complete-line rule. Work no longer allocates a copy of the entire accumulated
summary on every append.

## Compaction

Compaction still selects the strongest and usable weakest observation for each device, updates names
using the existing callback, and sorts the selected rows in the existing order. It releases each temporary
extrema entry while transferring that entry's selected offsets to the output plan. This avoids retaining
every extrema object alongside the complete selected-row plan. Callback order, journal preservation on
failure, atomic output replacement and the public CSV format remain unchanged.

## Alert classification cache

Wi-Fi, Bluetooth and monitor frames share an 8,000-entry least-recently-used classification cache. The
monitor frame path can no longer bypass its limit, and reaching the limit no longer flushes every hot
result. Evicting a cache entry only causes classification to run again if needed. It does not evict a
detection, remove a logged event or suppress processing of the current observation. Entry count is a
bound on this cache, not a bound on total process RSS.

## Bluetooth address handoffs

Bluetooth address-rotation deduplication also links a possible successor to its predecessor. Both
directions now use weak references. A usual one-child handoff stores a single weak reference; multiple
live children use a weak-value collection. This preserves replay when a live predecessor reappears
without letting a long chain retain every evicted device. Expired links do not remove the current
device's alert or invent another observation. The regression workload submits 30,000 rotating
addresses through the actual classifier and verifies logging admission, duplicate-alert counts,
replay and the 4,096-record live bound.

## Final summary counts

An address can return after its old live record was evicted. Final summary counts must describe each
visit rather than credit the newest record with every pending row for that address. Each extrema
journal row therefore has a buffered private sidecar entry containing its original byte offset and
visit ordinal. Length, offset ordering and a checksum detect damaged ownership metadata. The journal
and public CSV columns remain unchanged.

Compaction selects the same observation offsets as before. Only selected offsets contribute to a
transactional on-disk visit-count index, using a 1 MiB SQLite page cache and bounded update batches.
Success is committed after output replacement and directory synchronization. Repeated completion of
the same part is idempotent. The final summary streams its existing visit rows and reads exact counts
from the index. Its public columns do not expose the private ordinals.

Checkpoint summaries retain their provisional interpretation. Private parked rows use a versioned
filename so older code cannot mistake their extra identity field for public summary data. Accounting
errors during compaction do not prevent the ordinary CSV from finishing; they retain the journal and
explicitly refuse to label the final summary complete. A later summary-read error also refuses a
complete summary, but may happen after journals have already been committed and removed.
Successful final saving or an explicit discard removes owned
temporary accounting files. Crash recovery continues to recover the unchanged recording journals.
Stopping releases database handles and caches even when an error requires keeping those files.

## Reproduce and interpret measurements

`python3 tools/bench_long_drive.py` measures tracker retention and summary-tail repair with deterministic
synthetic input. Tests exercise collection, eviction, reset, repeated addresses, part rotation and final
saving. These workloads use no radios, GPS hardware or existing recordings.

Compare the same workload and dependency versions between exact commits. Record both retained and peak
allocation, since a change can reduce long-term retention while adding short-lived bookkeeping. Python
allocation measurements exclude some native allocations and must not be presented as device RSS.

Synthetic improvements do not identify the cause of a physical freeze. Hardware acceptance must still
check multi-hour recording, memory pressure, USB driver stability, GPS continuity, alerts and Stop + save.
Keep the application's Monitor selection and radio capabilities explicit in comparisons. RF yield also
depends on route, timing, antennas, receiver count, regulatory limits and driver behavior.
