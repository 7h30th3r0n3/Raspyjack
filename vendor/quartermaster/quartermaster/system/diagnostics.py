"""An explicit allowlist for shareable support reports. Never include raw configuration or error messages."""

import platform
import resource

from quartermaster import __version__
from quartermaster.system.scan_status import checked_failure
from quartermaster.system import config, faults, performance
from quartermaster.system.clock_health import ClockStatus

FILE = "quartermaster-diagnostics.json"
SETTINGS = frozenset(("deep_scan", "deep_scan_all", "deep_scan_plan", "direct_scan", "radio_tuning",
                      "wifi_adapters", "wifi_bands", "ble_adapter", "ble", "log_rows", "gps_max_hdop",
                      "power_guard", "usb_warn_ma", "wifi_channel_priority"))
AUDIO_COUNTS = ("pending", "coalesced", "expired", "played", "failures")
USB_CONNECTION_STATES = ("pending", "held", "already-blocked", "connected", "unmanaged", "unavailable",
                         "user-override", "error", "restore-pending", "restored")
WIFI_ROLE_STATES = ("pending", "all-bands", "5+6", "helper-unavailable", "waiting-for-reservation",
                   "fallback", "restore-pending", "restored")
WIFI_SELECTION_STATES = ("active", "pending", "failed", "stopped")


def channel_priority_status(source):
    """Only bounded policy state and counts; never learned frequencies or radio identities."""
    getter = getattr(source, "_channel_priority_status", None)
    if not callable(getter):
        return None
    return performance.channel_priority_snapshot(getter())


def collect(cfg, adapters, drive=None, clock=None, player=None, recon=None):
    """Use already cached hardware information; no shell commands or radio probes."""
    settings = {}
    for key, _, choices, _ in config.SETTINGS:
        if key in SETTINGS and choices and any(type(cfg.get(key)) is type(v) and cfg.get(key) == v for v, _ in choices):
            settings[key] = cfg[key]
    found = {"schema": 1, "version": __version__, "system": platform.system(), "kernel": platform.release(),
             "python": platform.python_version(), "settings": settings,
             "radios": [performance.radio_info(a) for a in list(adapters)[:performance.MAX_RADIOS]],
             "peak_process_mib": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 2),
             "error_counts": faults.counts()}
    audio_status = getattr(player, "audio_status", None)
    if callable(audio_status):
        audio = audio_status()
        found["audio"] = {key: audio[key] for key in AUDIO_COUNTS
                          if type(audio.get(key)) is int and audio[key] >= 0}
    if drive is not None:
        found["drive"] = getattr(drive, "performance_status", drive.performance.snapshot)()
        found["recording"] = drive.state == "running"
        connection_status = getattr(drive, "_usb_connection_status", None)
        if callable(connection_status):
            states = connection_status()
            if isinstance(states, dict) and states:
                # Export only known state totals, never interface names or recovery identities.
                counts = dict.fromkeys(USB_CONNECTION_STATES, 0)
                for state in list(states.values())[:64]:
                    if isinstance(state, str) and state in counts:
                        counts[state] += 1
                found["usb_autoconnect"] = counts
        scan_roles = getattr(drive, "_scan_ownership_status", None)
        if callable(scan_roles):
            state = scan_roles().get("state")
            if state in WIFI_ROLE_STATES:
                found["wifi_allocation"] = {"state": state}
    source = max((s for s in (drive, recon) if s is not None),
                 key=lambda s: getattr(s, "state", "") in ("running", "stopping"), default=None)
    priority = channel_priority_status(source)
    if priority is not None:
        found["channel_priority"] = priority
    selected_status = getattr(source, "_selected_scan_status", None)
    if callable(selected_status):
        selections = selected_status()
        if isinstance(selections, list) and selections:
            # Export bounded enum totals, not adapter IDs, names, or raw failures.
            counts = dict.fromkeys(WIFI_SELECTION_STATES, 0)
            failures = {}
            for row in selections[:32]:
                state = row.get("state") if isinstance(row, dict) else None
                if isinstance(state, str) and state in counts:
                    counts[state] += 1
                if isinstance(row, dict):
                    failure = checked_failure({"phase": row.get("failure_phase"),
                                               "category": row.get("failure_category")})
                    if failure:
                        key = failure["phase"], failure["category"]
                        failures[key] = failures.get(key, 0) + 1
            found["wifi_selections"] = counts
            if failures:
                found["wifi_selection_failures"] = [dict(phase=phase, category=category, count=count)
                                                     for (phase, category), count in sorted(failures.items())]
    candidates = [(getattr(source, "state", "") in ("running", "stopping"),
                   getattr(source.deep, "debug_report_at", 0.0), source.deep)
                  for source in (drive, recon) if getattr(getattr(source, "deep", None), "debug", False) is True]
    if cfg.get("deep_scan") == "debug" and candidates:
        deep = max(candidates, key=lambda item: item[:2])[2]
        snapshot = getattr(deep, "debug_report", None) or performance.monitor_snapshot(deep.status())
        if snapshot is not None:
            found["usb_monitor_debug"] = snapshot
    if clock is not None:
        state = clock.cached_status() if hasattr(clock, "cached_status") else ClockStatus()
        found["clock"] = {"ntp": state.ntp, "synced": state.synced}
    return found
