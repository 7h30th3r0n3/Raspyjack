"""An explicit allowlist for shareable support reports. Never include raw configuration or error messages."""

import platform
import resource

from quartermaster import __version__
from quartermaster.system import config, faults, performance
from quartermaster.system.clock_health import ClockStatus

FILE = "quartermaster-diagnostics.json"
SETTINGS = frozenset(("deep_scan", "deep_scan_all", "deep_scan_plan", "direct_scan", "radio_tuning",
                      "wifi_adapters", "wifi_bands", "ble_adapter", "ble", "log_rows", "gps_max_hdop",
                      "power_guard", "usb_warn_ma"))
AUDIO_COUNTS = ("pending", "coalesced", "expired", "played", "failures")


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
