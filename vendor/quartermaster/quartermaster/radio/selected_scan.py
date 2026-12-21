"""Owned selected-band sessions and retained independent fallback controllers.

The current Shared coordinator reuses Selection within its common allocation.
The legacy Popular controller remains separate from that active visit scheduler.
"""

import re
import threading
import time

from quartermaster.radio import autoconnect, helper_client, managed_scan, scan_roles, channel_priority
from quartermaster.radio.wifi import ScanUnavailable
from quartermaster.system.radio_choices import BANDS, frequency_band

IDENTITY = re.compile(r"wifi:([0-9a-f]{32})\Z")


def split(adapters):
    """Explicit managed adapters stay out of monitor/direct/tuning ownership."""
    return ([a for a in adapters if "scan_selection" not in a],
            [a for a in adapters if "scan_selection" in a])


def shared_owned(adapter):
    """Only the coordinator's plan carries this marker; saved intent stays intact."""
    return adapter.get("shared_scan") is True and getattr(adapter.get("scan_plan"), "shared_scan_owner", False) is True


class Selection(scan_roles.Roles):
    """One scanner owns acquisition/retry at sweep boundaries; cleanup is asynchronous."""

    purpose = "selected"

    def __init__(self, adapter, *, connect=helper_client.connect, proxy=managed_scan.Proxy,
                 clock=time.monotonic, held=lambda _: False):
        super().__init__([adapter], connect=connect, proxy=proxy, clock=clock, held=held)
        self.adapter = adapter
        self.requested = tuple(adapter.get("scan_selection") or ())
        self.attempts, self.next_attempt = 0, 0.0
        self.error = ""
        self.invalid = False
        self.failure = {}

    def _remember_failure(self, exc, phase):
        self.failure = (managed_scan.checked_failure(getattr(self.proxy, "last_failure", None)) or
                        managed_scan.failure_record(exc, phase))

    def _ordinary_full(self, requested, capabilities):
        return requested == capabilities

    def _proposal(self, adapter):
        client = None
        try:
            client, _, _ = self.connect()
            if client is None or managed_scan.SELECTED_FEATURE not in (getattr(client, "features", None) or ()):
                raise ScanUnavailable("Selected bands need the updated radio helper")
            reports = client.request("adapters", timeout=5).get("adapters", [])
            report = next((a for a in reports if a.get("interface") == adapter["interface"]), {})
            if (report.get("phy") != adapter.get("phy") or report.get("usb") is not True or
                    type(report.get("ifindex")) is not int or report["ifindex"] <= 0):
                raise ScanUnavailable("Selected-band adapter identity is not confirmed")
            if report.get("connected") is not False or report.get("default_route") is not False:
                raise ScanUnavailable("Adapter is connected or routed; selected bands are paused")
            enabled = {f for f in report.get("freqs") or () if type(f) is int}
            frequencies = sorted({f for f in adapter.get("freqs") or () if type(f) is int and
                                  f in enabled and frequency_band(f) in self.requested})
            if {frequency_band(f) for f in frequencies} != set(self.requested):
                raise ScanUnavailable("Selected bands have no enabled channels on this adapter")
            return dict(interface=adapter["interface"], radio_id=adapter["radio_id"], phy=adapter["phy"],
                        ifindex=report["ifindex"], freqs=frequencies)
        finally:
            if client is not None:
                client.close()

    def _invalid(self, message):
        self.error, self.invalid = message, True
        raise ScanUnavailable(message)

    def prepare(self, adapter, halt):
        if self.closed or halt.is_set():
            raise managed_scan.Pending("Wi-Fi scans are stopping")
        if (any(adapter.get(k) != self.adapter.get(k) for k in ("interface", "radio_id", "phy")) or
                tuple(adapter.get("scan_selection") or ()) != self.requested):
            self._invalid("Adapter changed; restart scanning to apply selected bands")
        if adapter.get("scan_error"):
            self._invalid(adapter["scan_error"])
        requested, capabilities = set(self.requested), set(adapter.get("bands") or ())
        if not requested or not requested.issubset(BANDS) or not requested.issubset(capabilities):
            self._invalid("Selected bands are unavailable on this adapter")
        if adapter.get("identity_ambiguous") or not IDENTITY.fullmatch(adapter.get("radio_id", "")):
            self._invalid("Selected-band adapter identity is not unique")
        if adapter.get("type") == "803":
            self._invalid("Selected bands require a managed-mode adapter")
        self.invalid = False
        if self._ordinary_full(requested, capabilities):
            # Capabilities can shrink until a previously restricted choice is
            # now the whole radio. Its old lease still owns the device until
            # restoration is confirmed; ordinary scans must not bypass it.
            if self.proxy is not None:
                if not self._restore(self.proxy):
                    raise managed_scan.Pending("USB scan ownership restoration pending")
                self.proxy, self.assignment = None, None
            if self.closed or halt.is_set():
                raise managed_scan.Pending("Wi-Fi scans are stopping")
            # No frequency restriction is needed. In particular do not take
            # built-in internet connectivity away from NetworkManager.
            self.reason, self.error = "selected-all", ""
            return dict(adapter, scan_policy="selected-all", scan_bands=list(self.requested))
        if adapter.get("external") is not True:
            self._invalid("Selected band subsets require a disconnected USB adapter")
        if self.proxy is not None and self.proxy.state != "ready":
            if not self._restore(self.proxy):
                raise managed_scan.Pending("USB scan ownership restoration pending")
            self.proxy = None
        if self.proxy is None:
            if self.attempts >= 3:
                raise ScanUnavailable(self.error or "Selected bands unavailable; stop and retry")
            if self.clock() < self.next_attempt:
                raise ScanUnavailable(self.error or "Waiting to retry selected bands")
            if not self.held(adapter["interface"]):
                raise ScanUnavailable("Waiting for USB automatic connection protection")
            self.attempts += 1
            self.next_attempt = self.clock() + 5.0
            try:
                proposal = self._proposal(adapter)
                with self.lock:
                    if self.closed or halt.is_set():
                        raise managed_scan.Pending("Wi-Fi scans are stopping")
                    self.assignment = proposal
                    self.proxy = self.proxy_class(adapter["interface"], expected_phy=proposal["phy"],
                                                  expected_ifindex=proposal["ifindex"],
                                                  journal_key=adapter["radio_id"].removeprefix("wifi:"))
                    self.proxy.purpose = self.purpose
                self.proxy.open(cancelled=lambda: self.closed or halt.is_set())
            except (OSError, ValueError, ScanUnavailable, helper_client.HelperError,
                    managed_scan.Pending, managed_scan.Declined) as exc:
                self._remember_failure(exc, "preflight")
                self.error = str(exc) if isinstance(exc, ScanUnavailable) else "Selected bands unavailable; stop and retry"
                if self.proxy is not None:
                    self._restore(self.proxy)
                raise ScanUnavailable(self.error) from None
        if self.closed or halt.is_set():
            raise managed_scan.Pending("Wi-Fi scans are stopping")
        self.reason, self.error = "selected", ""
        return dict(adapter, helper=self.proxy, scan_policy="selected-bands", scan_bands=list(self.requested),
                    scan_freqs=list(self.assignment["freqs"]))

    def succeeded(self, adapter):
        # A completed sweep resets consecutive-failure budget, not acquisition.
        # Scattered transient failures on long drives do not exhaust it forever.
        if adapter.get("scan_policy") == "selected-bands":
            self.attempts = 0
            self.error = ""
            self.failure = {}

    def failed(self, adapter, exc):
        if adapter.get("scan_policy") == "selected-all":
            self.reason, self.error = "pending", "Selected-band scan failed"
        if self.proxy is not None and adapter.get("scan_policy") == "selected-bands":
            self._remember_failure(exc, "scan")
            self.error = "Selected-band scan failed; waiting to retry"
            self.next_attempt = self.clock() + 5.0
            self._restore(self.proxy)

    @property
    def status(self):
        ready = self.reason == "selected" and self.proxy is not None and self.proxy.state == "ready"
        full = self.reason == "selected-all"
        return {"interface": self.adapter["interface"], "requested": list(self.requested),
                "failure_phase": self.failure.get("phase", ""), "failure_category": self.failure.get("category", ""),
                "bands": list(self.requested) if not self.closed and (ready or full) and not self.error else [],
                "state": ("stopped" if self.proxy is None or self.reason == "restored" else "pending") if self.closed
                         else "failed" if self.invalid or (self.error and self.attempts >= 3) else
                         "active" if ready or full else "pending"}

    def release(self, interface):
        self.close()

    def close(self):
        with self.lock:
            # A scanner's late release or a shutdown decision made just before
            # cleanup finished must not start another restore worker. Check
            # the receipt again under the same lock used by cleanup completion.
            if self.proxy is None or self.proxy.state in ("fallback", "restored"):
                self.closed, self.reason = True, "restored"
                return
            super().close()


class _NoPriorityHistory(Exception):
    pass


class PopularSelection(Selection):
    """Use the same owned transport, with full coverage between priority requests."""

    purpose = "popular"
    GUARD_WAIT = 15.0

    def __init__(self, adapter, **options):
        super().__init__(adapter, **options)
        self.original = adapter["priority_original"]
        self.profile = adapter["priority_profile"]
        self.priority_enabled = True
        self.fallback_reason = "no-history"
        self.schedule = None
        self.phase = ""
        self.guard_started = None
        self.priority_failed = False

    def _original_auto(self, adapter, halt):
        if self.closed or halt.is_set():
            raise managed_scan.Pending("Wi-Fi scans are stopping")
        if adapter.get("scan_error"):
            self._invalid(adapter["scan_error"])
        if any(adapter.get(k) != self.original.get(k) for k in ("radio_id", "interface", "phy")):
            self._invalid("Adapter changed; restart scanning to apply selected bands")
        return self.original

    def _ordinary_full(self, requested, capabilities):
        return not self.priority_enabled and super()._ordinary_full(requested, capabilities)

    def _proposal(self, adapter):
        proposal = super()._proposal(adapter)
        if self.priority_enabled and not self.profile.usable(proposal["freqs"]):
            raise _NoPriorityHistory()
        return proposal

    def _ordinary(self, adapter, halt):
        # A disappearing history profile never permits a scan while ownership
        # is uncertain. Explicit bands retain their original managed plan.
        if self.priority_enabled and self.proxy is not None:
            if not self._restore(self.proxy):
                raise managed_scan.Pending("USB scan ownership restoration pending")
            self.proxy = None
        self.priority_enabled = False
        self.phase = ""
        self.error = ""
        if "scan_selection" not in self.original:
            self.reason = "ordinary"
            return self._original_auto(adapter, halt)
        return super().prepare(adapter, halt)

    def prepare(self, adapter, halt):
        if self.closed or halt.is_set():
            raise managed_scan.Pending("Wi-Fi scans are stopping")
        permitted = (self.assignment or {}).get("freqs", adapter.get("freqs") or ())
        if self.priority_enabled and self.priority_failed and "scan_selection" not in self.original:
            self.fallback_reason = "failed"
            return self._ordinary(adapter, halt)
        if not self.priority_enabled or not self.profile.usable(permitted):
            return self._ordinary(adapter, halt)
        if self.proxy is None and "scan_selection" not in self.original and (self.guard_started is not None or
                                                                             not self.held(adapter["interface"])):
            # The optional policy has not acquired anything. Keep the normal
            # backend working while the asynchronous connection guard settles.
            # Do not wait indefinitely or later surprise the same drive with a
            # fresh ownership change after a long guard failure.
            if self.guard_started is None:
                self.guard_started = self.clock()
            if self.clock() - self.guard_started >= self.GUARD_WAIT:
                self.priority_failed, self.fallback_reason = True, "failed"
                self.failure = {"phase": "preflight", "category": "guard"}
                return self._ordinary(adapter, halt)
            if not self.held(adapter["interface"]):
                self.reason, self.phase = "waiting-for-reservation", ""
                return self._original_auto(adapter, halt)
        try:
            prepared = super().prepare(adapter, halt)
        except _NoPriorityHistory:
            return self._ordinary(adapter, halt)
        except (ScanUnavailable, managed_scan.Pending) as exc:
            if self.closed or halt.is_set():
                raise
            if "scan_selection" in self.original:
                raise
            if not self.failure:
                self._remember_failure(exc, "preflight")
            self.priority_failed, self.fallback_reason = True, "failed"
            # An acquisition may have sent an ownership write even if no ready
            # reply arrived. _ordinary confirms restoration before fallback.
            return self._ordinary(adapter, halt)
        if self.schedule is None:
            self.schedule = channel_priority.Scheduler(prepared["scan_freqs"], self.profile, clock=self.clock)
        else:
            self.schedule.update(prepared["scan_freqs"], self.profile)
        frequencies, kind = self.schedule.next()
        self.phase = kind
        return dict(prepared, scan_freqs=list(frequencies), scan_policy="popular-" + kind)

    def succeeded(self, adapter):
        if adapter.get("scan_policy") in ("popular-full", "popular-priority"):
            self.schedule.succeeded(adapter["scan_policy"].removeprefix("popular-"), adapter["scan_freqs"])
            super().succeeded(dict(adapter, scan_policy="selected-bands"))
        else:
            super().succeeded(adapter)

    def failed(self, adapter, exc):
        if adapter.get("scan_policy") in ("popular-full", "popular-priority"):
            super().failed(dict(adapter, scan_policy="selected-bands"), exc)
            self.error = "Popular-channel scan failed (%s; %s)" % (
                self.failure.get("phase", "scan"), self.failure.get("category", "unknown"))
            if "scan_selection" not in self.original:
                # One failed owned sweep is enough to retire this optional
                # policy for the drive. Never flap ownership or move it to a
                # different USB radio to hide the failure.
                self.priority_failed, self.fallback_reason = True, "failed"
        else:
            super().failed(adapter, exc)

    @property
    def status(self):
        status = super().status
        status.update(policy="popular", phase=self.phase,
                      history_channels=len(self.profile.scores),
                      **(self.schedule.status() if self.schedule is not None else
                         {"full_age_seconds": None, "priority_passes": 0}))
        if not self.priority_enabled and not self.closed:
            status.update(state=self.fallback_reason, phase="",
                          reason="Popular channels unavailable; ordinary scans restored" if self.fallback_reason == "failed"
                          else "No usable history; original scanning restored")
        elif self.reason == "waiting-for-reservation" and not self.closed:
            status.update(state="pending", phase="", reason="Preparing popular channels; ordinary scans continue")
        elif self.priority_failed and not self.closed:
            status.update(state="pending" if self.proxy is not None and self.proxy.state not in ("fallback", "restored")
                          else "failed", reason=self.error)
        return status


class Popular:
    """One opt-in USB choice per session; history and discovery never block scans."""

    def __init__(self, cfg, logs, *, active=lambda _: False, history_factory=channel_priority.History,
                 connect=helper_client.connect, clock=time.monotonic):
        self.cfg, self.connect, self.clock = cfg, connect, clock
        self.lock = threading.Lock()
        self.closed = False
        self.chosen = None
        self.chosen_profile = None
        self.retired = False
        self.plan = None
        self.closed_status = None
        self.worker = None
        self.attempts, self.retry_at = 0, 0.0
        self.state, self.reason = "off", ""
        self.history = None
        if cfg.get("wifi_channel_priority", "auto") == "popular":
            if any(cfg.get(key) for key in ("deep_scan", "direct_scan", "radio_tuning")):
                self.state, self.reason = "incompatible", "Turn off monitor mode, direct scans and radio tuning"
            else:
                self.state = "pending"
                self.history = history_factory(logs, active=active)
                self.history.start()

    @staticmethod
    def _bands(adapter):
        return tuple(adapter.get("scan_selection", adapter.get("bands") or ()))

    @classmethod
    def _frequencies(cls, adapter):
        return tuple(f for f in adapter.get("freqs") or () if type(f) is int and
                     frequency_band(f) in cls._bands(adapter))

    def _discover(self, adapters, profile):
        client, chosen = None, None
        reason = "No eligible disconnected USB adapter"
        try:
            client, _, _ = self.connect()
            if client is None or managed_scan.SELECTED_FEATURE not in (getattr(client, "features", None) or ()):
                reason = "Popular channels need the updated radio helper"
                return
            reports = client.request("adapters", timeout=5).get("adapters", [])
            choices = []
            for adapter in adapters:
                identity, phy = adapter.get("radio_id", ""), adapter.get("phy")
                if (adapter.get("external") is not True or adapter.get("identity_ambiguous") or
                        not IDENTITY.fullmatch(identity) or not phy or adapter.get("type") == "803" or
                        sum(a.get("radio_id") == identity for a in adapters) != 1 or
                        sum(a.get("phy") == phy for a in adapters) != 1 or adapter.get("scan_error")):
                    continue
                report = next((r for r in reports if r.get("interface") == adapter.get("interface")), {})
                if (report.get("phy") != phy or report.get("usb") is not True or
                        report.get("connected") is not False or report.get("default_route") is not False or
                        type(report.get("ifindex")) is not int or report["ifindex"] <= 0):
                    continue
                enabled = set(report.get("freqs") or ())
                permitted = [f for f in self._frequencies(adapter) if f in enabled]
                if profile.usable(permitted):
                    choices.append(adapter)
            if choices:
                chosen = min(choices, key=lambda a: (not set(BANDS).issubset(a.get("bands") or ()),
                                                    a["radio_id"], a["interface"]))
                reason = ""
        except (OSError, ValueError, TypeError, helper_client.HelperError):
            reason = "Popular-channel discovery unavailable"
        finally:
            if client is not None:
                try:
                    client.close()
                except (OSError, helper_client.HelperError):
                    pass
            with self.lock:
                if not self.closed:
                    self.chosen = chosen
                    self.chosen_profile = profile if chosen else None
                    self.reason = reason
                    self.state = "pending" if chosen else "no-adapter"
                    self.retry_at = self.clock() + 5.0

    def _retire(self, adapters, state, reason):
        self.state, self.reason, self.retired = state, reason, True
        if self.plan is None:
            return adapters
        if not self.plan.closed:
            self.plan.close()
        if self.plan.proxy is None or self.plan.proxy.state in ("fallback", "restored"):
            return adapters
        # A reused name/PHY must not fall into an ordinary scan before the old
        # owner confirms restoration. Other physical radios keep scanning.
        return [dict(a, scan_plan=self.plan, scan_selection=list(self._bands(a)), channel_priority="popular", priority_retiring=True,
                     scan_error="USB scan ownership restoration pending")
                if any(a.get(k) and a.get(k) == self.chosen.get(k) for k in ("interface", "phy", "radio_id"))
                else a for a in adapters]

    def _failed_auto(self):
        return (self.plan is not None and self.plan.priority_failed and
                "scan_selection" not in self.plan.original)

    def attach(self, adapters):
        with self.lock:
            if self.closed or self.history is None:
                return adapters
            if self.retired:
                return self._retire(adapters, self.state, self.reason)
            if self._failed_auto():
                return self._retire(adapters, "failed", "Popular channels unavailable; ordinary scans restored")
            if self.plan is not None and self.plan.closed:
                return self._retire(adapters, "no-adapter", "Selected priority adapter is unavailable")
            profile = self.chosen_profile if self.chosen is not None else self.history.snapshot()
            if profile is None:
                self.state = "pending" if self.history.status()["state"] in ("new", "building") else "no-history"
                return adapters
            if self.chosen is None and not any(profile.usable(self._frequencies(a)) for a in adapters
                                              if a.get("external") is True):
                self.state = "no-history"
                return adapters
            if self.chosen is None:
                if ((self.worker is None or not self.worker.is_alive()) and self.attempts < 3 and
                        self.clock() >= self.retry_at):
                    self.attempts += 1
                    self.worker = threading.Thread(target=self._discover, args=(list(adapters), profile),
                                                   daemon=True, name="channel-priority-discovery")
                    self.worker.start()
                return adapters
            matches = [a for a in adapters if all(a.get(k) == self.chosen.get(k)
                       for k in ("radio_id", "interface", "phy"))]
            if len(matches) != 1:
                return self._retire(adapters, "no-adapter", "Selected priority adapter is unavailable")
            chosen = matches[0]
            # Never silently follow an identity reused by another physical radio.
            if (sum(a.get("radio_id") == chosen.get("radio_id") for a in adapters) != 1 or
                    sum(a.get("phy") == chosen.get("phy") for a in adapters) != 1):
                return self._retire(adapters, "failed", "Priority adapter identity is not unique")
            if self._bands(chosen) != self._bands(self.chosen) or self._frequencies(chosen) != self._frequencies(self.chosen):
                return self._retire(adapters, "failed", "Priority adapter capabilities changed; original scanning restored")
            return [dict(a, scan_selection=list(self._bands(a)), channel_priority="popular",
                         priority_profile=profile, priority_original=a) if a is chosen else a for a in adapters]

    def observe(self, adapters):
        with self.lock:
            if self._failed_auto():
                self.retired, self.state = True, "failed"
                self.reason = "Popular channels unavailable; ordinary scans restored"
            elif self.plan is not None and self.plan.closed:
                self.retired, self.state = True, "no-adapter"
                self.reason = "Selected priority adapter is unavailable"
            for adapter in adapters:
                if adapter.get("channel_priority") == "popular" and isinstance(adapter.get("scan_plan"), PopularSelection):
                    if self.retired:
                        # Failure can arrive between attach and this callback.
                        # Never replace its session latch with a newly created
                        # same-key plan after rapid USB re-enumeration.
                        if adapter["scan_plan"] is not self.plan:
                            adapter["scan_plan"].close()
                        continue
                    self.plan = adapter["scan_plan"]

    @property
    def status(self):
        with self.lock:
            out = {"state": self.state, "reason": self.reason, "interface": (self.chosen or {}).get("interface", ""),
                   "phase": "", "full_age_seconds": None, "priority_passes": 0, "history_channels": 0}
            if self.plan is not None:
                out.update(self.closed_status if self.closed_status is not None else self.plan.status)
            if self.history is not None:
                out["history_truncated"] = bool(self.history.status().get("truncated"))
            if self.retired and not self.closed:
                out.update(state=self.state, reason=self.reason)
                if self.plan is not None and self.plan.proxy is not None and self.plan.proxy.state not in ("fallback", "restored"):
                    out["state"] = "pending"
                    if self._failed_auto():
                        out["reason"] = "Popular channels unavailable; cleanup pending"
            if self.closed:
                out["state"] = "pending" if self.plan is not None and self.plan.status["state"] == "pending" else "stopped"
            return out

    def close(self):
        with self.lock:
            if not self.closed and self.plan is not None:
                self.closed_status = self.plan.status
            self.closed = True
            if self.history is not None:
                self.history.close()


class Selections:
    def __init__(self, *, held=None, guard_factory=autoconnect.Guard, **options):
        self.guard = guard_factory() if held is None else None
        self.held = held if held is not None else lambda iface: self.guard.status.get(iface) in ("held", "already-blocked")
        self.options, self.plans = options, {}
        self.closed = False
        self.lock = threading.Lock()

    def reserve(self, adapters):
        if self.guard is not None:
            self.guard.sync([a for a in adapters if "scan_selection" in a and a.get("external") is True
                             and not shared_owned(a)])

    @staticmethod
    def _released(plan):
        return plan.proxy is None or plan.proxy.state in ("fallback", "restored")

    def _retiring(self, adapters):
        """A new interface on an owned PHY cannot race its existing lease."""
        retiring = []
        for plan in self.plans.values():
            if self._released(plan):
                continue
            phy = plan.adapter.get("phy")
            if phy and sum(a.get("phy") == phy for a in adapters) > 1 and not plan.closed:
                plan.close()
            if plan.closed and not self._released(plan):
                retiring.append(plan)
        return retiring

    def attach(self, adapters):
        with self.lock:
            if self.closed:
                return [dict(a, scan_error="Wi-Fi scans are stopping") for a in adapters]
            adapters = [a["selection_original"] if a.get("selection_retiring") else a for a in adapters]
            out = []
            retiring = self._retiring(adapters)
            for adapter in adapters:
                if shared_owned(adapter):
                    previous = [plan for plan in self.plans.values() if any(
                        adapter.get(key) and adapter.get(key) == plan.adapter.get(key)
                        for key in ("interface", "phy", "radio_id"))]
                    for plan in previous:
                        if not plan.closed:
                            plan.close()
                    barriers = tuple(plan for plan in previous if not self._released(plan))
                    out.append(dict(adapter, shared_selection_barriers=barriers) if barriers else adapter)
                    continue
                if adapter.get("priority_retiring"):
                    out.append(adapter)
                    continue
                previous = next((plan for plan in retiring if any(
                    adapter.get(k) and adapter.get(k) == plan.adapter.get(k)
                    for k in ("phy", "interface", "radio_id"))), None)
                if previous is not None:
                    # This temporary decoration is not a saved band preference.
                    # It also excludes the sibling from monitor/direct ownership.
                    out.append(dict(adapter, scan_plan=previous, scan_selection=list(previous.requested),
                                    selection_retiring=True, selection_original=adapter,
                                    scan_error="USB scan ownership restoration pending"))
                    continue
                if "scan_selection" not in adapter:
                    out.append(adapter)
                    continue
                if (sum(a.get("radio_id") == adapter.get("radio_id") for a in adapters) != 1 or
                        (adapter.get("phy") and sum(a.get("phy") == adapter["phy"] for a in adapters) != 1)):
                    adapter = dict(adapter, scan_error="Selected-band adapter identity is not unique")
                key = (adapter.get("radio_id"), adapter.get("interface"), adapter.get("phy"))
                factory = PopularSelection if adapter.get("channel_priority") == "popular" else Selection
                prior = self.plans.get(key)
                if prior is not None and type(prior) is not factory:
                    if not prior.closed:
                        prior.close()
                    if prior.proxy is not None and prior.proxy.state not in ("fallback", "restored"):
                        out.append(dict(adapter, scan_plan=prior,
                                        scan_error="USB scan ownership restoration pending"))
                        continue
                if key not in self.plans or self.plans[key].closed:
                    self.plans = {k: p for k, p in self.plans.items() if not p.closed or not self._released(p)}
                    if len(self.plans) >= 32:
                        out.append(dict(adapter, scan_error="Too many selected-band adapters"))
                        continue
                    self.plans[key] = factory(adapter, held=self.held, **self.options)
                out.append(dict(adapter, scan_plan=self.plans[key]))
            return out

    @property
    def status(self):
        with self.lock:
            return [plan.status for plan in list(self.plans.values())[:32]]

    def close(self):
        with self.lock:
            self.closed = True
            for plan in self.plans.values():
                if not plan.closed or not self._released(plan):
                    plan.close()
            if self.guard is not None:
                self.guard.close()


class RecoveryGroup:
    """Recover legacy and separate explicit leases before allowing any scans."""

    def __init__(self, *, selected=(), directory=None, factory=None):
        factory = factory or managed_scan.Recovery
        self.unknown = False
        self.items = [factory(selected=selected)]
        base = directory or managed_scan.journal_directory()
        try:
            paths = list(base.parent.glob(base.name + "-" + "[0-9a-f]" * 32))
            pending = 0
            for path in paths:
                try:
                    rows = managed_scan.recovery_rows(path)
                except (OSError, ValueError, managed_scan.Pending):
                    self.unknown = True
                    continue
                if not rows:
                    continue
                pending += 1
                if pending > 32:
                    self.unknown = True
                    return
                key = path.name[-32:]
                self.items.append(factory(selected=selected,
                                          read_rows=lambda path=path: managed_scan.recovery_rows(path),
                                          proxy_factory=lambda iface, key=key: managed_scan.Proxy(iface, journal_key=key)))
        except OSError:
            self.unknown = True

    @property
    def status(self):
        if self.unknown or any(item.status == "recovery-unavailable" for item in self.items):
            return "recovery-unavailable"
        return "pending" if any(item.status == "pending" for item in self.items) else "clear"

    def blocked(self, adapter):
        return ((self.unknown and adapter.get("external") is True) or
                any(item.blocked(adapter) for item in self.items))

    def close(self):
        for item in self.items:
            item.close()
