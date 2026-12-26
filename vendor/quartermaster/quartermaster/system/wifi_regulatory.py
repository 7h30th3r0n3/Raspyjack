"""Read-only explanations of kernel band availability, separate from scan policy.

The OS remains the authority for allowed channels. Neither these diagnostics
nor a country label can enable a frequency or change a radio's assignment.
"""

import re
import subprocess
import threading
import time


BANDS = ("2.4", "5", "6")
MAX_TEXT = 262144
MAX_FREQUENCIES = 512
MAX_PHYS = 64
CACHE_SECONDS = 60.0
QUERY_TIMEOUT = 2.0
PHY = re.compile(r"phy[0-9]{1,10}\Z")


def unknown_bands():
    return {"state": "unknown", "enabled_counts": dict.fromkeys(BANDS, 0),
            "disabled_counts": dict.fromkeys(BANDS, 0), "six_ghz": "unknown"}


def _band(freq):
    if 2412 <= freq <= 2484:
        return "2.4"
    if 4900 <= freq < 5925:
        return "5"
    if 5925 <= freq <= 7125:
        return "6"
    return ""


def parse_band_availability(text, *, probe_ok=True):
    """Distinguish disabled 6 GHz from an unreported band, without inventing support.

    NO-IR/passive frequencies remain enabled: the kernel decides how a scan
    may use them. Counts are diagnostic only and never feed the scan planner.
    """
    if not probe_ok or not isinstance(text, str) or len(text) > MAX_TEXT:
        return unknown_bands()
    frequencies, in_band = {}, False
    for line in text.splitlines():
        line = line.strip()
        if re.fullmatch(r"Band [0-9]+:", line):
            in_band = True
            continue
        if line.startswith("Supported interface modes:"):
            in_band = False
        match = re.match(r"\* ([0-9]{1,5})(?:\.[0-9]+)? MHz \[[0-9]+\](.*)", line) if in_band else None
        if not match:
            continue
        frequency = int(match[1])
        if not _band(frequency):
            continue
        disabled = "disabled" in match[2]
        if frequency in frequencies and frequencies[frequency] != disabled:
            return unknown_bands()
        frequencies[frequency] = disabled
        if len(frequencies) > MAX_FREQUENCIES:
            return unknown_bands()
    if not frequencies:
        return unknown_bands()
    result = unknown_bands()
    result["state"] = "known"
    for frequency, disabled in frequencies.items():
        result["disabled_counts" if disabled else "enabled_counts"][_band(frequency)] += 1
    result["six_ghz"] = ("enabled" if result["enabled_counts"]["6"] else
                         "disabled" if result["disabled_counts"]["6"] else "unreported")
    return result


def _unknown_domain(source="none", self_managed=False):
    return {"state": "unknown", "country": "", "source": source, "self_managed": self_managed}


def parse_regulatory(text):
    """Parse global and per-PHY domains; an explicit unknown PHY never inherits global.

    Numeric kernel country markers are retained as markers, not interpreted as
    a user's location or a promise that any band is enabled.
    """
    result = {"global": _unknown_domain(), "phys": {}}
    if not isinstance(text, str) or len(text) > MAX_TEXT:
        return result
    section, seen = "global", set()
    for line in text.splitlines():
        line = line.strip()
        if line == "global":
            section = "global"
            continue
        match = re.fullmatch(r"phy#([0-9]{1,10})(?: \((self-managed)\))?", line)
        if match:
            section = "phy" + match[1]
            if section not in result["phys"] and len(result["phys"]) >= MAX_PHYS:
                return {"global": _unknown_domain(), "phys": {}}
            result["phys"][section] = _unknown_domain("phy", bool(match[2]))
            continue
        if not line.startswith("country "):
            continue
        target = result["global"] if section == "global" else result["phys"][section]
        match = re.fullmatch(r"country ([A-Z]{2}|[0-9]{2}):(?:\s+[^\r\n]*)?", line)
        if section in seen or not match:
            target.update(state="unknown", country="")
        else:
            target.update(state="known", country=match[1], source="global" if section == "global" else "phy")
        seen.add(section)
    return result


def select_regulatory(report, phy):
    if not isinstance(phy, str) or not PHY.fullmatch(phy):
        return _unknown_domain()
    return dict(report["phys"].get(phy, report["global"]))


class RegulatoryCache:
    """One bounded query in a worker, at most once a minute even after failure.

    Inventory and drawing callers never wait for a subprocess. Expired data is
    unknown until refreshed, and a failed refresh cannot keep a stale country.
    """

    def __init__(self, *, runner=None, clock=time.monotonic, thread_factory=threading.Thread):
        self.runner, self.clock, self.thread_factory = runner, clock, thread_factory
        self.lock = threading.Lock()
        self.requested_at = self.completed_at = None
        self.running = False
        self.report = parse_regulatory("")

    def _read(self):
        report = parse_regulatory("")
        try:
            result = (self.runner or subprocess.run)(["iw", "reg", "get"], capture_output=True, text=True,
                errors="replace", timeout=QUERY_TIMEOUT, check=False)
            if result.returncode == 0:
                report = parse_regulatory(result.stdout)
        except Exception:
            # Optional diagnostic failures must not kill inventory or scan workers.
            pass
        with self.lock:
            self.report, self.completed_at, self.running = report, self.clock(), False

    def snapshot(self, phy):
        now = self.clock()
        with self.lock:
            if not self.running and (self.requested_at is None or now - self.requested_at >= CACHE_SECONDS):
                self.requested_at, self.running = now, True
                try:
                    self.thread_factory(target=self._read, daemon=True, name="wifi-regulatory").start()
                except (RuntimeError, OSError):
                    self.report, self.completed_at, self.running = parse_regulatory(""), None, False
            if self.completed_at is None or not 0 <= now - self.completed_at < CACHE_SECONDS:
                return _unknown_domain()
            return select_regulatory(self.report, phy)


_CACHE = RegulatoryCache()


def snapshot(phy):
    """Cached read-only domain explanation for hardware inventory, never scan authority."""
    return _CACHE.snapshot(phy)
