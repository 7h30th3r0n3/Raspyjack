# Drive performance and diagnostics

[Back to the guide](README.md)

Quartermaster **1.5.6** includes these controls and diagnostics, along with
[recording recovery and responsive log details](recording-recovery.md). The CardputerZero application and
Waveshare DIY images have separate releases; the DIY images remain prereleases while physical acceptance continues.

## Turn USB monitor mode on or off

1. Stop and save the wardrive, or stop Recon.
2. Open **Settings**, then the **Deep scan** section.
3. Set **USB monitor mode** to **Off** for ordinary scanning, or **On** for passive listening on eligible external USB adapters.
4. Start the next wardrive. The setting is saved for later launches.

This is the existing `deep_scan` preference with a clearer screen label. Upgrades preserve its saved value. Off is
the default. It does not turn off Wi-Fi or disable USB adapters: they use the ordinary scanner. Direct scans and
Radio tuning remain separate options. Internal Wi-Fi and connected/default-route adapters are protected from
monitor conversion.

**All adapters listen > Off** means one eligible monitor, when USB monitor mode is On. It does **not** switch
monitoring off. **Auto** reserves ordinary coverage per band. **All USB**, with Monitor adapter set to Auto, uses
eligible USB radios for full-channel monitoring. Every enabled 2.4, 5 and 6 GHz channel reported by the kernel is
scheduled, including non-preferred 6 GHz channels. The supported frequencies, country and driver still determine
what can be heard. No mode can promise to hear every network.

One eligible USB adapter is enough for **All USB**. A tri-band adapter rotates through its enabled 2.4, 5 and 6 GHz
channels; when they exceed the helper's 64-step limit, later rounds prioritize channels omitted from the previous
round. A single dual-band or 2.4 GHz adapter covers its own enabled bands. Two tri-band adapters can share the work,
but are not required. Internal Wi-Fi remains available for internet access.

With one or more adapters, keep the mode that performs well on your actual route. This change does not shorten
dwell times, remove channel visits, weaken GPS checks, increase transmit power or add pauses between sweeps.

## Read a completed drive's measurements

1. Open **Logs**, select a saved Wi-Fi log and open its details.
2. Press **P** for **Performance**. On a Waveshare DIY screen, hold **K3** and select **Performance** from actions.
3. Scroll through the totals and each radio's measurements. **R > Report** still opens the existing drive report.
4. To download the JSON, open **Settings > Keys > Phone setup**, unlock the page with the displayed PIN and choose
   **performance** beside the log.

The `.performance.json` file beside each finished Wi-Fi log describes the **whole drive**, including rotated log
parts. Do not add the reports of those parts together. The normal CSV and aircraft/mesh files remain unchanged.
Older drives and a drive interrupted before a clean stop may have no performance report.

| Measurement | Meaning |
| --- | --- |
| Heard | Wi-Fi observations delivered by this source, including repeats and observations awaiting a fix. |
| New entries | Networks this source first added to the shared tracker. Another adapter hearing the same tracked network does not get another new entry. Very long drives can forget and rediscover entries, so this is not an exact lifetime unique-BSSID count. |
| With fix / No fix | Observations passing user filters, with or without a usable observation-time GPS fix. With fix is not a saved-row count: repeats may add no row, and write failures are reported separately. |
| Waiting / Before fix | Observations received before the first usable fix, or delayed reports originating before it. |
| Filtered | Observations excluded by the configured signal, band, hidden-network or ignore rules. |
| Scan returns / Mean scan wait | Calls that returned scan results, including empty results, and their mean elapsed time before handing results to the logger. These include driver wait time. A return does not prove that the radio finished scanning. The JSON retains the existing `sweeps` and `sweep_seconds` keys for compatibility. |
| Confirmed finishes | Returned calls with a matching interface's kernel finish notification, or a successful owned-helper scan completion. This is completion evidence, not proof that every permitted channel was visited or every network was heard. |
| Scan aborts / Wait limits | Returned calls that observed an abort, or reached the existing wait deadline without confirmation. Fresh observations are still passed to alerts and recording. These outcomes do not introduce retries or change scan timing. |
| Cache settled / Unverified returns | Returns based on stable polled results, or calls without matching completion evidence. Neither is counted as a confirmed finish. |
| Stopped waits | Calls that returned after scanning was cancelled for stop or adapter removal. Existing stop and save rules remain unchanged. |
| Scan errors / Read errors | Failed scan attempts, or observations that could not be processed. |
| Processing | Wall time spent processing delivered batches, including lock waits and logging. It is not CPU utilization. |
| GPS gaps | Sampled time without a usable fix, including the initial fix wait. Fix-loss count starts after the first usable fix. |
| Stop + save | Time from stopping until the existing logs, summaries and aircraft/mesh files have finished. The small performance file itself is written afterward. |
| Sync max | Slowest periodic sync operation, including the wait for the writer lock. |

[Channel priority](channel-priority.md) reports the final assignment state in Auto and both popular modes.
Current reports retain the visit mode and bounded shared/independent participant counts. The shared node
count can include qualified native `coord1` wireless leaves; a hub itself is not a scanner. Older or
unqualified wireless nodes remain independent. Counts do not export request tokens or board identities,
and do not prove reception on every channel. USB revisit and
full-share role counts describe active nonempty assignments, not RF reception. Full means the radio's
assigned share. Historical reports retain their original sweep counters and partner-age interpretation;
they are not rewritten as new shared plans. Exported metadata excludes identities and frequency lists.

Radio numbers follow first use in this drive. Drivers and USB model IDs help identify adapters. Network interface
names are not exported because some contain a MAC address. Identical USB radios are not distinguished by serial
number. The current frame protocol combines monitor listeners before delivering networks, so their network
contribution is honestly labeled **Monitor pool**, not attributed to the first adapter.

Reports produced before scan-outcome measurements were added display **Not measured** for those counters. Their
old sweep count cannot be reconstructed into confirmed finishes. Node and Scout firmware sweep counts remain
separate from these host-radio scan outcomes. Hardware shows the latest returned host scan outcome, including
an abort or expired wait, while the next request is in progress. A valid empty scan is still valid; zero scan
errors alone does not establish that an adapter received any networks or completed a radio scan.

Hardware and Performance show the bounded failure phase and category when available.
**Independent scans restored** appears only after ownership cleanup confirms that fallback can resume. The
report does not retain raw driver errors or private radio identifiers. These indicators describe the known
failure stage; they do not establish the underlying driver or hardware cause.

The common coordinator also retains a controlled failure reason, automatic recovery state, attempt count and
remaining retry delay. These fields distinguish a confirmed plan, a temporary fallback awaiting another
attempt, and a failure that needs attention. They exclude raw error text and hardware identities. The
saved report is collected after Stop, so its final stopped state must not be read as proof that sharing
was never active; check live Hardware or Diagnostics for the current plan while recording.

Monitor measurements come from a read-only helper query, at most once every ten seconds. They count successful
driver tuning operations even on quiet channels, with frequencies visited per band, time since the oldest visit,
tuning failures, receive drops and relay/queue losses. A successful tune is not proof of hearing a beacon. The saved
report includes the sample age. These are the last sampled active-monitor counters, not a complete historical trace
of monitors removed during a drive. An older helper can omit these measurements without disabling scanning.

Counters keep at most sixteen radio entries plus an overflow total. They store no second network database and
perform no extra file writes during scanning. Reports are saved atomically after stopping. Discarding a drive does
not create a report; deleting a saved Wi-Fi log also deletes its report.

## Export a support report

The Diagnostics screen also shows tones waiting, playback starts, requests refused because their queue was full,
requests that expired while waiting, and recent playback failures. Playback starts, queue-full and expiry counts
accumulate since this app launch; recent failures resets when playback succeeds. A playback start means the
application submitted the sound; it does not measure the speaker's output. Refused or expired sound requests do
not remove the corresponding detections from the alert list or log.

1. Stop the wardrive, Recon or Foxhunt.
2. Open **Settings > Diagnostics** and press **E > Export**. On a Waveshare DIY display, choose **Export** in the
   K3 actions menu.
3. Open **Settings > Keys > Phone setup**, enter the displayed PIN in your browser and select **Download diagnostics**.
4. Review the file before sharing it. It is saved locally as `~/quartermaster/logs/quartermaster-diagnostics.json`
   and replaces the previous support export.

The export includes version, kernel/Python versions, selected scanning settings, drivers, USB vendor/product IDs,
supported bands, peak process memory, exception-type counts and audio queue counters since launch, and the current or most recent drive's
measurements. It contains no credentials, SSIDs, MAC addresses, USB serial numbers, coordinates, hostnames, raw
configuration, traceback text or network captures. It is never automatically uploaded to WiGLE, Wardrift or WDGWars.

## ADS-B recording and upload receipts

An HTTP 200 response alone no longer marks a Wardrift upload as delivered. Each CSV upload and each aircraft batch
must return a positive integer `item_count` or an explicit `duplicate: true`. An empty/malformed receipt stays
unconfirmed and retries. A reported error or zero accepted records is displayed as refused, with the file retained
for inspection and manual retry. If a later aircraft batch fails, the message explains that earlier batches may
already be accepted. Confirmed batches are saved to the local upload list before another batch is sent; a later
retry resumes after them. Duplicate receipts also allow a subsequent attempt to finish safely.

WDGWars aircraft uploads require an explicit `ok: true` receipt. WiGLE uploads require `success: true`. An empty
response, HTML page or malformed JSON is not proof of delivery. If the local upload list cannot be saved, further
requests pause until storage recovers, preserving the original files and any confirmed progress still in memory.
Loss of power before a failed local save recovers can require a duplicate retry; service deduplication still matters.

An aircraft or mesh checkpoint failure now reports a storage warning even when the Wi-Fi log was saved. A successful
aircraft-only checkpoint also counts as saved data. These changes do not alter aircraft decoding, reception settings
or the existing Wi-Fi/Bluetooth recording rules.

Acceptance confirms the service's receipt, not that it has processed the data or granted credit. Aircraft need their
own decoded positions; Quartermaster does not substitute the wardriver's GPS position for a plane's position. Check
the aircraft log and the site's response when investigating missing credit.

Quartermaster 1.5.6 also keeps unconfirmed mesh responses retryable and validates returned batch counts. Wardrift
mesh details distinguish confirmed submitted nodes from the reported accepted count, which can be zero or
unavailable. Batch progress and acceptance information survive retries. In Logs, **Tab > Aircraft** or **Tab > Mesh**
finds the corresponding saved recordings; the aircraft and LoRa screens also link directly to these lists.

## Reproduce the CPU measurement

Run `python3 tools/bench_positions.py` in a Linux source checkout. It compares the old linear nearest-fix lookup with
the new batch index on deterministic synthetic data, includes index construction, and verifies identical selected
fixes. It measures one processing step, not over-the-air scan speed or additional unique networks. Route comparisons
still need the same hardware, settings, route and similar conditions.
