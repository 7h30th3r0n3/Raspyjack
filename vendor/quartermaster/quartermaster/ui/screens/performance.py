"""Drive measurements and a private-by-default support report."""

import threading

from quartermaster.system import diagnostics, faults, performance
from quartermaster.ui.gfx import AMBER, GOLD, MUTED
from quartermaster.ui.screens.base import Details


def seconds(value):
    return "%.2f s" % value if isinstance(value, (int, float)) else "Unknown"


def drive_rows(found, *, include_monitor=True):
    if not found:
        return [("", "No performance report for this drive.", MUTED)]
    rows = [("Measured", seconds(found.get("seconds"))),
            ("GPS gaps", seconds(found.get("gps_missing_seconds"))),
            ("Longest gap", seconds(found.get("gps_longest_gap_seconds"))),
            ("Fix losses", str(found.get("gps_losses", 0))),
            ("Stop + save", seconds(found.get("save_seconds"))),
            ("Sync max", seconds(found.get("sync_max_seconds")))]
    for radio in found.get("radios", ()):
        sweeps = radio.get("sweeps", 0)
        rows += [("", radio.get("name", "Radio"), GOLD),
                 ("Driver", radio.get("driver") or "Not reported"),
                 ("USB ID", radio.get("usb_id") or "None"),
                 ("Heard", str(radio.get("observations", 0))),
                 ("New entries", str(radio.get("new", 0))),
                 ("With fix", str(radio.get("with_fix", 0))),
                 ("No fix", str(radio.get("without_fix", 0))),
                 ("Waiting", str(radio.get("waiting", 0))),
                 ("Filtered", str(radio.get("filtered", 0))),
                 ("Before fix", str(radio.get("late", 0))),
                 ("Read errors", str(radio.get("errors", 0))),
                 ("Sweeps", str(sweeps)),
                 ("Sweep mean", seconds(radio.get("sweep_seconds", 0) / sweeps) if sweeps else "No sweep yet"),
                 ("Scan errors", str(radio.get("scan_errors", 0))),
                 ("Processing", seconds(radio.get("processing_seconds", 0)))]
    if include_monitor:
        rows += monitor_rows(found.get("monitor") or {})
    rows += [("", "Whole drive totals, including every rotated log part. GPS gaps include the first fix wait.", MUTED),
             ("", "New entries count the first adapter to add a tracked network. A very long drive can forget "
              "and rediscover entries. With fix counts observations, not saved rows.", MUTED)]
    return rows


def monitor_rows(monitor):
    rows = [("USB monitor", "Debug all USB", GOLD)] if monitor.get("debug") else []
    for index, item in enumerate(monitor.get("coverage") or ()):
        rows += [("", "Monitor %d" % (index + 1), GOLD),
                 ("Tune errors", str(item.get("tune_failures", 0))),
                 ("RX drops", str(item.get("dropped", 0)))]
        if monitor.get("debug"):
            enabled = set(item.get("enabled_frequencies", ()))
            planned = set(item.get("planned_frequencies", ()))
            visited = {freq for band in item.get("bands", {}).values() for freq in band.get("frequencies", ())}
            rows += [("Enabled", "%d channels" % len(enabled)),
                     ("Planned now", "%d channels" % len(planned)),
                     ("Visited", "%d / %d channels" % (len(visited & enabled), len(enabled))
                      if "bands" in item else "Waiting for measurement")]
        for band, stats in item.get("bands", {}).items():
            rows.append((band + " GHz", "%d channels; %d tunes" %
                         (len(stats.get("frequencies", ())), stats.get("visits", 0))))
            rows.append(("Oldest visit", seconds(stats.get("oldest_seconds"))))
    if monitor:
        rows += [("Sample age", seconds(monitor.get("coverage_age"))),
                 ("Queue drops", str(monitor.get("queue_dropped", 0)))]
    return rows


class DrivePerformance(Details):
    def __init__(self, path):
        super().__init__("PERFORMANCE")
        self.found = performance.read(path)

    def rows(self, app):
        return drive_rows(self.found)


class Diagnostics(Details):
    refresh = 2.0

    def __init__(self):
        super().__init__("DIAGNOSTICS")
        self.busy = False
        self.result = ""

    def hints(self, app):
        return [("E", "Export"), ("F/X", "Scroll"), ("Esc", "Back")]

    def rows(self, app):
        found = diagnostics.collect(app.cfg, app.hw.adapters, app.drive, app.clock_health,
                                    player=getattr(app, "player", None), recon=app.recon)
        rows = [("Version", found["version"]), ("Peak RAM", "%.1f MiB" % found["peak_process_mib"]),
                ("Errors", str(sum(found["error_counts"].values()))),
                ("", self.result or "Export a report after stopping the scan. Download it through Phone setup.", MUTED),
                ("", "No keys, SSIDs, MAC addresses, USB serial numbers, coordinates or raw error text.", MUTED)]
        if "audio" in found:
            audio = found["audio"]
            rows += [("", "Alert audio", GOLD),
                     ("Tones waiting", str(audio.get("pending", 0))),
                     ("Tones started", str(audio.get("played", 0))),
                     ("Queue full", str(audio.get("coalesced", 0))),
                     ("Expired", str(audio.get("expired", 0))),
                     ("Recent failures", str(audio.get("failures", 0))),
                     ("", "Queue full counts extra tone requests. Their detections remain logged.", MUTED)]
        if "drive" in found:
            rows += drive_rows(found["drive"], include_monitor="usb_monitor_debug" not in found)
        if "usb_monitor_debug" in found:
            rows += monitor_rows(found["usb_monitor_debug"])
        return rows

    def handle(self, key, app):
        if key != "E":
            return super().handle(key, app)
        if self.busy:
            return True
        if app.wardriving or app.recon_running or app.fox_running or app._drive_waits:
            app.toast("Stop the scan before exporting diagnostics", AMBER)
            return True
        found = diagnostics.collect(app.cfg, app.hw.adapters, app.drive, app.clock_health,
                                    player=getattr(app, "player", None), recon=app.recon)
        self.busy, self.result = True, "Saving report…"

        def save():
            message = "Saved. Settings > Keys > Phone setup: Diagnostics."
            try:
                folder = app.root / "logs"
                folder.mkdir(parents=True, exist_ok=True)
                performance.write(folder / diagnostics.FILE, found)
            except (OSError, ValueError):
                faults.note("Exporting diagnostics")
                message = "Could not save diagnostics. Check free storage."
            app.call_soon(lambda: self.done(message))
        threading.Thread(target=save, daemon=True, name="diagnostics-export").start()
        return True

    def done(self, message):
        self.busy, self.result = False, message
