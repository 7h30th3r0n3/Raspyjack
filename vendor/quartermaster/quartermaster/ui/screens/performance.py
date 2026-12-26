"""Drive measurements and a private-by-default support report."""

import threading

from quartermaster.system.language import count_message, message as ui_message
from quartermaster.system import diagnostics, faults, performance
from quartermaster.ui.gfx import AMBER, GOLD, MUTED
from quartermaster.ui.screens.base import Details
from quartermaster.ui.status_text import status_message


def seconds(value):
    return "%.2f s" % value if isinstance(value, (int, float)) else ui_message("Unknown")


def priority_rows(found):
    priority = performance.channel_priority_snapshot(found)
    if priority is None:
        return []
    from quartermaster.ui.channel_priority import full_age, mode_words, phase_words, recovery_reason
    rows = [("", ui_message("Channel priority"), GOLD),
            (ui_message("Status"), phase_words(priority)),
            (ui_message("Learned channels"), str(priority.get("history_channels", 0))),
            (ui_message("Last full sweep"), full_age(priority)),
            (ui_message("Priority passes"), str(priority.get("priority_passes", 0))),
            (ui_message("Full sweeps"), str(priority.get("full_sweeps", 0))),
            (ui_message("Priority sweeps"), str(priority.get("priority_sweeps", 0)))]
    if priority.get("policy") == "shared":
        rows = [("", ui_message("Channel priority"), GOLD),
                (ui_message("Mode"), mode_words(priority["visit_mode"]) if "visit_mode" in priority else ui_message("Share channels")),
                (ui_message("Status"), phase_words(priority))]
        reason = recovery_reason(priority)
        if reason:
            rows.append((ui_message("Last cause"), reason))
        if "recovery_attempts" in priority:
            rows.append((ui_message("Retries"), "%d / %d" %
                         (priority["recovery_attempts"], priority["recovery_max_attempts"])))
        for key, label in (("priority_usb_participant_count", ui_message("USB revisits")),
                           ("full_usb_participant_count", ui_message("USB full shares"))):
            if key in priority:
                rows.append((label, str(priority[key])))
        internal_key = "internal_scan_independent_count" if "internal_scan_independent_count" in priority else \
                       "fixed_participant_count"  # Older saved reports used internal radios as fixed coverage.
        for key, label in (("participant_count", ui_message("Shared radios")),
                           (internal_key, ui_message("Internal radios")),
                           ("independent_participant_count", ui_message("Independent radios")),
                           ("uncovered_channels", ui_message("Unassigned channels")),
                           ("generation", ui_message("Plan generation"))):
            rows.append((label, str(priority[key]) if key in priority else ui_message("Not reported")))
        for key, label in (("recovering_participant_count", ui_message("Radios retrying")),
                           ("quarantined_participant_count", ui_message("Radios paused")),
                           ("popular_channel_count", ui_message("Learned channels"))):
            if key in priority:
                rows.append((label, str(priority[key])))
    if priority.get("policy") == "coordinated":
        rows.insert(1, (ui_message("Mode"), ui_message("Full + popular (2 USB)")))
        rows.append((ui_message("Full USB scan age"), full_age({"full_age_seconds": priority.get("anchor_age_seconds")})))
    if "failure_phase" in priority:
        template = ("Independent scans restored: %s / %s" if priority.get("policy") == "shared" else
                    "Auto restored: %s / %s") if priority.get("ordinary_restored") else "Failure: %s / %s"
        rows.append(("", ui_message(template) % (priority["failure_phase"], priority["failure_category"]), AMBER))
    return rows


def drive_rows(found, *, include_monitor=True, include_priority=True):
    if not found:
        return [("", ui_message("No performance report for this drive."), MUTED)]
    rows = [(ui_message("Measured"), seconds(found.get("seconds"))),
            (ui_message("GPS gaps"), seconds(found.get("gps_missing_seconds"))),
            (ui_message("Longest gap"), seconds(found.get("gps_longest_gap_seconds"))),
            (ui_message("Fix losses"), str(found.get("gps_losses", 0))),
            (ui_message("Stop + save"), seconds(found.get("save_seconds"))),
            (ui_message("Sync max"), seconds(found.get("sync_max_seconds")))]
    for radio in found.get("radios", ()):
        sweeps = radio.get("sweeps", 0)
        name = status_message(radio.get("name", ui_message("Radio")),
                              (ui_message("Radio %d"), ui_message("Monitor pool")))
        rows += [("", name, GOLD),
                 (ui_message("Driver"), radio.get("driver") or ui_message("Not reported")),
                 (ui_message("USB ID"), radio.get("usb_id") or ui_message("None")),
                 (ui_message("Heard"), str(radio.get("observations", 0))),
                 (ui_message("New entries"), str(radio.get("new", 0))),
                 (ui_message("With fix"), str(radio.get("with_fix", 0))),
                 (ui_message("No fix"), str(radio.get("without_fix", 0))),
                 (ui_message("Waiting"), str(radio.get("waiting", 0))),
                 (ui_message("Filtered"), str(radio.get("filtered", 0))),
                 (ui_message("Before fix"), str(radio.get("late", 0))),
                 (ui_message("Read errors"), str(radio.get("errors", 0))),
                 (ui_message("Scan returns"), str(sweeps)),
                 (ui_message("Mean scan wait"), seconds(radio.get("sweep_seconds", 0) / sweeps) if sweeps else ui_message("No sweep yet")),
                 (ui_message("Scan errors"), str(radio.get("scan_errors", 0))),
                 (ui_message("Processing"), seconds(radio.get("processing_seconds", 0)))]
        outcomes = radio.get("scan_outcomes")
        if isinstance(outcomes, dict):
            rows += [(label, str(outcomes.get(key, 0))) for key, label in (
                ("completed", ui_message("Confirmed finishes")), ("aborted", ui_message("Scan aborts")),
                ("deadline", ui_message("Wait limits")), ("polled", ui_message("Cache settled")),
                ("unverified", ui_message("Unverified returns")), ("cancelled", ui_message("Stopped waits")))]
        else:
            rows.append((ui_message("Scan outcomes"), ui_message("Not measured")))
    if include_monitor:
        rows += monitor_rows(found.get("monitor") or {})
    if include_priority:
        rows += priority_rows(found.get("channel_priority"))
    rows += [("", ui_message("Whole drive totals, including every rotated log part. GPS gaps include the first fix wait."), MUTED),
             ("", ui_message("New entries count the first adapter to add a tracked network. A very long drive can forget "
              "and rediscover entries. With fix counts observations, not saved rows."), MUTED)]
    return rows


def monitor_rows(monitor):
    rows = [(ui_message("USB monitor"), ui_message("Debug all USB"), GOLD)] if monitor.get("debug") else []
    for index, item in enumerate(monitor.get("coverage") or ()):
        rows += [("", ui_message("Monitor %d") % (index + 1), GOLD),
                 (ui_message("Tune errors"), str(item.get("tune_failures", 0))),
                 (ui_message("RX drops"), str(item.get("dropped", 0)))]
        if monitor.get("debug"):
            enabled = set(item.get("enabled_frequencies", ()))
            planned = set(item.get("planned_frequencies", ()))
            visited = {freq for band in item.get("bands", {}).values() for freq in band.get("frequencies", ())}
            rows += [(ui_message("Enabled"), count_message(len(enabled), "%d channel", "%d channels")),
                     (ui_message("Planned now"), count_message(len(planned), "%d channel", "%d channels")),
                     (ui_message("Visited"), ui_message("%d / %d channels") % (len(visited & enabled), len(enabled))
                      if "bands" in item else ui_message("Waiting for measurement"))]
        for band, stats in item.get("bands", {}).items():
            rows.append((band + " GHz", ui_message("%d channels; %d tunes") %
                         (len(stats.get("frequencies", ())), stats.get("visits", 0))))
            rows.append((ui_message("Oldest visit"), seconds(stats.get("oldest_seconds"))))
    if monitor:
        rows += [(ui_message("Sample age"), seconds(monitor.get("coverage_age"))),
                 (ui_message("Queue drops"), str(monitor.get("queue_dropped", 0)))]
    return rows


class DrivePerformance(Details):
    def __init__(self, path):
        super().__init__(ui_message("PERFORMANCE"))
        self.found = performance.read(path)

    def rows(self, app):
        return drive_rows(self.found)


class Diagnostics(Details):
    refresh = 2.0

    def __init__(self):
        super().__init__(ui_message("DIAGNOSTICS"))
        self.busy = False
        self.result = ""

    def hints(self, app):
        return [("E", ui_message("Export")), ("F/X", ui_message("Scroll")), ("Esc", ui_message("Back"))]

    def rows(self, app):
        found = diagnostics.collect(app.cfg, app.hw.adapters, app.drive, app.clock_health,
                                    player=getattr(app, "player", None), recon=app.recon)
        rows = [(ui_message("Version"), found["version"]), (ui_message("Peak RAM"), "%.1f MiB" % found["peak_process_mib"]),
                (ui_message("Errors"), str(sum(found["error_counts"].values()))),
                ("", self.result or ui_message("Export a report after stopping the scan. Download it through Phone setup."), MUTED),
                ("", ui_message("No keys, SSIDs, MAC addresses, USB serial numbers, coordinates or raw error text."), MUTED)]
        if "audio" in found:
            audio = found["audio"]
            rows += [("", ui_message("Alert audio"), GOLD),
                     (ui_message("Tones waiting"), str(audio.get("pending", 0))),
                     (ui_message("Tones started"), str(audio.get("played", 0))),
                     (ui_message("Queue full"), str(audio.get("coalesced", 0))),
                     (ui_message("Expired"), str(audio.get("expired", 0))),
                     (ui_message("Recent failures"), str(audio.get("failures", 0))),
                     ("", ui_message("Queue full counts extra tone requests. Their detections remain logged."), MUTED)]
        if "drive" in found:
            rows += drive_rows(found["drive"], include_monitor="usb_monitor_debug" not in found,
                               include_priority="channel_priority" not in found)
        if "usb_autoconnect" in found:
            counts = found["usb_autoconnect"]
            rows += [("", ui_message("USB auto-connect"), GOLD),
                     (ui_message("Paused"), str(counts["held"] + counts["already-blocked"])),
                     (ui_message("Connected"), str(counts["connected"])),
                     (ui_message("Waiting"), str(counts["pending"])),
                     (ui_message("Unavailable"), str(counts["unmanaged"] + counts["unavailable"] + counts["error"])),
                     (ui_message("Recovery"), str(counts["restore-pending"])),
                     (ui_message("Restored"), str(counts["restored"])),
                     (ui_message("Automatic"), str(counts["user-override"]))]
        if "usb_monitor_debug" in found:
            rows += monitor_rows(found["usb_monitor_debug"])
        if "wifi_allocation" in found:
            state = found["wifi_allocation"]["state"]
            text = {"5+6": "5 + 6 GHz", "pending": ui_message("Waiting"),
                    "waiting-for-reservation": ui_message("Waiting"), "restore-pending": ui_message("Recovery"),
                    "restored": ui_message("Restored"), "helper-unavailable": ui_message("Unavailable")}.get(
                        state, ui_message("All"))
            title = ui_message("Automatic allocation") if "wifi_selections" in found else ui_message("Radio assignments")
            rows += [(title, text)]
        if "wifi_selections" in found:
            counts = found["wifi_selections"]
            rows += [("", ui_message("Selected Wi-Fi adapters"), GOLD),
                     (ui_message("Ready"), str(counts["active"])),
                     (ui_message("Waiting"), str(counts["pending"])),
                     (ui_message("Unavailable"), str(counts["failed"])),
                     (ui_message("Stopped"), str(counts["stopped"]))]
        from quartermaster.ui.wifi_availability import rows as availability_rows
        rows += availability_rows(found.get("radios", []))
        rows += priority_rows(found.get("channel_priority"))
        return rows

    def handle(self, key, app):
        if key != "E":
            return super().handle(key, app)
        if self.busy:
            return True
        if app.wardriving or app.recon_running or app.fox_running or app._drive_waits:
            app.toast(ui_message("Stop the scan before exporting diagnostics"), AMBER)
            return True
        found = diagnostics.collect(app.cfg, app.hw.adapters, app.drive, app.clock_health,
                                    player=getattr(app, "player", None), recon=app.recon)
        self.busy, self.result = True, ui_message("Saving report…")

        def save():
            message = ui_message("Saved. Settings > Keys > Phone setup: Diagnostics.")
            try:
                folder = app.root / "logs"
                folder.mkdir(parents=True, exist_ok=True)
                performance.write(folder / diagnostics.FILE, found)
            except (OSError, ValueError):
                faults.note("Exporting diagnostics")
                message = ui_message("Could not save diagnostics. Check free storage.")
            app.call_soon(lambda: self.done(message))
        threading.Thread(target=save, daemon=True, name="diagnostics-export").start()
        return True

    def done(self, message):
        self.busy, self.result = False, message
