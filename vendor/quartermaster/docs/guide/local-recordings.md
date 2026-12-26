# Record without a GPS fix

[Back to Settings](settings.md#logging)

**Settings > Logging > Record without GPS** controls local observations before
the first usable GPS fix and during GPS gaps. **Off** is the default. This applies
to Wi-Fi and Bluetooth wardriving, including scanner nodes. It does not change
Recon, LoRa-only recording, GPS hardware, Scout transport or radio scanning.

| Choice | Behavior |
| --- | --- |
| Off | Existing behavior. Wait for the first usable fix before the timer and counts begin. Only positioned sightings earn WiGLE rows. |
| Summary only | Start the timer and counts immediately. Save a device summary even if GPS never becomes usable. |
| Summary + local rows | Also save selected unlocated sightings in a separate `.nofix.csv` file. |

![Record without GPS choices on CardputerZero](../screens/settings-no-gps-options.png)

The example screen uses rendered sample data. The same setting is available on
both Waveshare DIY displays.

Use **Stop + save** normally. A recording without usable coordinates appears in
**Logs** with a **LOCAL** label. Download its summary and local row files through
**Settings > Keys > Phone setup**, using the displayed PIN. Delete removes the
recording and its local companions. Active files cannot be deleted, including
after GPS arrives and the recording gains a WiGLE file.

## File contents

The existing `.summary.csv` format includes name, type, band, channel, first and
last observed time, sighting count and signal strength. Devices never positioned
have empty strongest/weakest latitude and longitude fields. If a device also has
positioned observations, its summary position and signal extremes use those
positioned observations. `LogRows` still counts WiGLE rows only.

The separate `.nofix.csv` has exactly these columns:

```text
MAC,SSID,AuthMode,FirstSeen,Channel,Frequency,RSSI,Type
```

There are no position columns. Each row records that sighting's time; an unset
clock leaves the timestamp empty. RSSI is in dBm and Frequency is in MHz. The
first unlocated sighting is recorded. Later ones earn another row after
**Shortest time between rows** or when a new stronger/weaker signal reaches
**Log when signal changes**. Movement cannot be evaluated without coordinates.
This state is separate from WiGLE relogging: local rows cannot suppress a valid
GPS row. Minimum signal, hidden-network and ignore-list filters still apply.
Time-based local relogging follows elapsed observation time, so setting or
correcting the device clock cannot add an immediate duplicate or postpone the
next row. Delayed reports retain the earliest and latest observed times in the
summary even when they arrive out of order.

When GPS becomes usable, new positioned observations go into the ordinary
`.wigle.csv` under the same recording name. Earlier unlocated observations are
never assigned the later position. If GPS subsequently fails freshness, location
or configured accuracy requirements, local recording continues while WiGLE rows
wait. Closest/furthest and full-track WiGLE behavior is unchanged.

Nodes can report a sighting after they heard it. With either local recording option,
Quartermaster checks that the reported observation time belongs to a period with
usable GPS. A delayed sighting from before the first fix or a known GPS gap stays
local, even if GPS is locked when the report arrives. A sighting outside the bounded
position history also stays local. Valid delayed sightings from covered periods keep
their normal position handling. This does not change node scanning or the GPS connection.
A verified Scout time interval can also date a local observation when there is
no GPS history. Invalid, unknown or expired intervals do not receive a converted
observation time; they retain the report time, and an unset clock still leaves
the timestamp empty.
While a recent GPS clock remains available, local timestamps include the age of
that clock reading. A position becoming too old for WiGLE does not move local
observation times backward. Once GPS time is no longer trustworthy, local rows
use the device clock and leave the timestamp empty if it is unset.

## Uploads and persistence

**Summary and unlocated files stay local.** Automatic discovery excludes them,
and the upload API rejects them for WiGLE, WDGWars and Wardrift even when requested
explicitly. Only eligible positioned data from a mixed recording can be uploaded.
Local-only Logs details have no Upload action. Files contain device names and
addresses, so share downloaded copies only with intended recipients.

Local row files use the existing buffered CSV writer and synchronization interval.
They rotate at approximately 8 MiB into `.nofix-1.csv`, `.nofix-2.csv`, and so on.
Summary snapshots are replaced atomically at the first retained observation,
about once per minute, and at Stop + save. Existing memory limits and summary
spill behavior remain in place. Explicit checkpoints, including emergency
battery protection, also flush these records.

After power loss, synchronized complete rows and the last summary snapshot remain.
The next start trims an incomplete final row. Unsynchronized rows and observations
since the latest summary checkpoint can be lost; use Stop + save before powering
off. Interrupted summary spill or temporary files are retained in private
`logs/.recovery` for inspection. Failure to repair an older local file is reported
in the error log and does not prevent a new ordinary recording.
