"""Retained legacy full-scan USB anchor and popular-channel companion.

Current engines use shared_scan for all visit modes. This older controller never
subtracts internal Wi-Fi or node coverage. Completed ordinary
scans establish that the anchor is working, not that every advertised channel
received airtime. The companion retains Popular's own periodic full sweeps.
"""

import math
import threading
import time

from quartermaster.radio import channel_priority, helper_client, selected_scan
from quartermaster.system.radio_choices import frequency_band


class _GuardedProfile:
    """Recheck the anchor at each sweep, including while discovery is pending."""

    def __init__(self, profile, valid):
        self.profile, self.valid = profile, valid

    @property
    def scores(self):
        return self.profile.scores

    def usable(self, permitted, now=None):
        return self.valid() and self.profile.usable(permitted, now)

    def preferred(self, permitted, now=None):
        return self.profile.preferred(permitted, now) if self.valid() else ()


class Coordinated:
    """Keep the legacy ordinary path until two USB radios complete ordinary scans.

    A topology change before activation requires new observations. Once assigned,
    a lost anchor, changed identity/capability, or ownership failure retires this
    optional policy for the recording. Restoration uses Popular's existing lease
    receipt, so uncertain ownership cannot fall through to an ordinary scan.
    """

    FRESH_SECONDS = 45.0
    MAX_RADIOS = 32
    WAIT_RADIOS = "Waiting for two eligible USB adapters"
    WAIT_SCANS = "Waiting for completed full USB scans"
    LOST_COVERAGE = "Full-band USB coverage is unavailable; ordinary scans restored"

    def __init__(self, cfg, logs, *, active=lambda _: False,
                 history_factory=channel_priority.History, connect=helper_client.connect,
                 clock=time.monotonic):
        self.clock = clock
        self.lock = threading.Lock()
        # Never hold the state lock while entering an ownership plan. A plan may
        # call the guarded profile while holding its own lock.
        self.operations = threading.Lock()
        self.enabled = cfg.get("wifi_channel_priority", "auto") == "coordinated"
        options = dict(cfg, wifi_channel_priority="popular" if self.enabled else "auto")
        self.popular = selected_scan.Popular(options, logs, active=active,
            history_factory=history_factory, connect=connect, clock=clock)
        self.closed = False
        self.generation = 0
        self.topology = ()
        self.proofs = {}
        self.anchor = self.booster = None
        self.assigned = self.retired = False
        self.reason = self.WAIT_RADIOS if self.enabled else ""
        self.profile = None

    @staticmethod
    def _fingerprint(adapter):
        frequencies = tuple(sorted(set(f for f in adapter.get("freqs") or ()
                                      if type(f) is int and frequency_band(f) in (adapter.get("bands") or ()))))
        return (adapter.get("radio_id"), adapter.get("interface"), adapter.get("phy"),
                adapter.get("ifindex"), tuple(sorted(adapter.get("bands") or ())), frequencies,
                adapter.get("usb_id"), adapter.get("driver"), adapter.get("mac"))

    @classmethod
    def _eligible(cls, adapters):
        if len(adapters) > cls.MAX_RADIOS:
            return []
        result = []
        for adapter in adapters:
            identity, phy, interface = adapter.get("radio_id"), adapter.get("phy"), adapter.get("interface")
            if (adapter.get("external") is not True or not isinstance(identity, str) or
                    not selected_scan.IDENTITY.fullmatch(identity) or not phy or not interface or
                    adapter.get("identity_ambiguous") or adapter.get("scan_error") or
                    str(adapter.get("type", "")) == "803" or "scan_selection" in adapter or
                    "scan_plan" in adapter or "scan_freqs" in adapter or
                    adapter.get("scan_policy") not in (None, "", "auto") or
                    adapter.get("connected") is True or adapter.get("default_route") is True or
                    sum(a.get("radio_id") == identity for a in adapters) != 1 or
                    sum(a.get("phy") == phy for a in adapters) != 1 or
                    sum(a.get("interface") == interface for a in adapters) != 1):
                continue
            if cls._fingerprint(adapter)[5]:
                result.append(adapter)
        return result

    def _fresh_locked(self, fingerprint, now):
        completed = self.proofs.get(fingerprint)
        return completed is not None and 0 <= now - completed <= self.FRESH_SECONDS

    def _valid(self, generation):
        with self.lock:
            valid = (not self.closed and not self.retired and generation == self.generation and
                     self.anchor is not None and self._fresh_locked(self.anchor, self.clock()))
            if not valid and self.assigned and generation == self.generation and not self.closed:
                self.retired, self.reason = True, self.LOST_COVERAGE
            return valid

    def _observer(self, fingerprint, generation):
        def completed(adapter, outcome, duration):
            # This closure belongs to the scan's original source, not a mutable
            # Fleet entry which may already describe another physical adapter.
            with self.lock:
                if self.closed or self.retired or generation != self.generation or fingerprint not in self.topology:
                    return
                if self._fingerprint(adapter) != fingerprint:
                    return
                ordinary = ("scan_selection" not in adapter and "scan_freqs" not in adapter and
                            adapter.get("scan_policy") in (None, "", "auto"))
                healthy = (outcome == "completed" and ordinary and
                           isinstance(duration, (int, float)) and not isinstance(duration, bool) and
                           math.isfinite(duration) and duration >= 0)
                if healthy:
                    self.proofs[fingerprint] = self.clock()
                elif ordinary:
                    self.proofs.pop(fingerprint, None)
                    if self.assigned and fingerprint == self.anchor:
                        self.retired, self.reason = True, self.LOST_COVERAGE
        return completed

    def _decorate(self, adapters, eligible):
        fingerprints = {self._fingerprint(a) for a in eligible}
        generation = self.generation
        return [dict(a, scan_observer=self._observer(self._fingerprint(a), generation))
                if self._fingerprint(a) in fingerprints else a for a in adapters]

    def _retire(self, adapters):
        # Called without our state lock: close() may enter a plan's lock while
        # that plan is checking the guarded profile from another worker.
        with self.popular.lock:
            return self.popular._retire(adapters, "failed", self.reason)

    def attach(self, adapters):
        with self.operations:
            if self.closed or not self.enabled or self.popular.history is None:
                return adapters
            eligible = self._eligible(adapters)
            topology = tuple(sorted((self._fingerprint(a) for a in eligible), key=lambda f: f[:3]))
            with self.lock:
                if self.assigned:
                    if self.anchor not in topology or self.booster not in topology or not self._fresh_locked(self.anchor, self.clock()):
                        self.retired, self.reason = True, self.LOST_COVERAGE
                    # Additional radios continue ordinary scans; they do not
                    # invalidate a healthy, already established pair.
                elif topology != self.topology:
                    self.generation += 1
                    self.proofs.clear()
                    self.anchor = self.booster = None
                self.topology = topology
                decorated = self._decorate(adapters, eligible)
                retired = self.retired
            if retired:
                return self._retire(decorated)
            profile = self.popular.history.snapshot()
            if profile is None:
                return decorated
            with self.lock:
                if not self.assigned:
                    candidates = []
                    for anchor in eligible:
                        af = self._fingerprint(anchor)
                        for booster in eligible:
                            bf = self._fingerprint(booster)
                            if af != bf and set(bf[5]).issubset(af[5]) and profile.usable(bf[5]):
                                candidates.append((af, bf))
                    if not candidates:
                        self.reason = self.WAIT_RADIOS
                        return decorated
                    ready = [pair for pair in candidates if all(self._fresh_locked(f, self.clock()) for f in pair)]
                    if not ready:
                        self.reason = self.WAIT_SCANS
                        return decorated
                    self.anchor, self.booster = min(ready, key=lambda p: (-len(p[0][5]), p[0][:3], p[1][:3]))
                    self.assigned, self.reason = True, ""
                booster, generation = self.booster, self.generation
            target = next(a for a in decorated if self._fingerprint(a) == booster)
            # Only the companion is offered to Popular's discovery. The anchor
            # is never leased or removed from the ordinary backend.
            chosen = self.popular.attach([target])[0]
            if chosen.get("channel_priority") == "popular":
                if self.profile is None:
                    self.profile = _GuardedProfile(chosen["priority_profile"], lambda: self._valid(generation))
                chosen = dict(chosen, priority_profile=self.profile)
            if self.popular.retired:
                with self.lock:
                    self.retired = True
                    self.reason = self.popular.reason
                return self._retire(decorated)
            return [chosen if a is target else a for a in decorated]

    def observe(self, adapters):
        with self.operations:
            if self.closed:
                for adapter in adapters:
                    plan = adapter.get("scan_plan")
                    if (isinstance(plan, selected_scan.PopularSelection) and
                            plan is not self.popular.plan and plan.profile is self.profile):
                        plan.close()
                return
            self.popular.observe(adapters)
            if self.popular.retired:
                with self.lock:
                    self.retired, self.reason = True, self.popular.reason

    @property
    def status(self):
        out = self.popular.status
        plan = self.popular.plan
        proxy = plan.proxy if plan is not None else None
        receipt_safe = proxy is None or proxy.state in ("fallback", "restored")
        # A plan may be between proposal and proxy creation. Mere absence of a
        # proxy does not prove that its acquisition has stopped.
        plan_settled = plan is None or plan.closed or not plan.priority_enabled
        with self.lock:
            completed = self.proofs.get(self.anchor)
            restored = self.retired and receipt_safe and plan_settled
            out.update(policy="coordinated", anchor_interface=self.anchor[1] if self.anchor else "",
                       anchor_age_seconds=max(0.0, self.clock() - completed) if completed is not None else None,
                       ordinary_restored=restored)
            if self.enabled and not self.closed and self.popular.history is not None:
                if self.retired:
                    out.update(state="failed" if restored else "pending",
                               reason=self.reason if restored else "USB scan ownership restoration pending")
                elif not self.assigned:
                    state = self.popular.history.status().get("state")
                    no_history = self.popular.history.snapshot() is None and state not in ("new", "building")
                    out.update(state="no-history" if no_history else "pending",
                               reason="No usable history; original scanning restored" if no_history else self.reason)
            return out

    def close(self):
        with self.operations:
            with self.lock:
                self.closed = True
                self.generation += 1
                self.proofs.clear()
            self.popular.close()
