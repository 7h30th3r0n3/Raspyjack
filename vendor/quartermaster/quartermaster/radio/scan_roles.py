"""Cardputer scan allocation, activated only at a scanner's sweep boundary."""

import threading
import time

from quartermaster.radio import allocation, helper_client, managed_scan


class Roles:
    DISCOVERY_ATTEMPTS = 3
    DISCOVERY_RETRY = 3.0

    def __init__(self, adapters, *, connect=helper_client.connect, proxy=managed_scan.Proxy, clock=time.monotonic,
                 held=lambda iface: False):
        self.adapters = [a for a in adapters if "scan_selection" not in a]
        self.connect, self.proxy_class, self.clock = connect, proxy, clock
        self.held = held
        self.lock = threading.RLock()
        self.assignment = None
        self.proxy = None
        self.blocked = set()
        self.closed = False
        self.checked = False
        self.discovering = False
        self.discovery_attempts = 0
        self.next_discovery = 0.0
        self.reason = "pending"
        self.next_recovery = 0.0
        self.cleanup = None

    @staticmethod
    def eligible(adapters):
        return (any(a.get("external") is False and "2.4" in (a.get("bands") or ()) for a in adapters) and
                any(a.get("external") is True and not a.get("identity_ambiguous") and
                    a.get("radio_id") and a.get("phy") and {"2.4", "5", "6"}.issubset(a.get("bands") or ())
                    for a in adapters))

    def attach(self, adapters, available=None):
        with self.lock:
            self.adapters = [a for a in (adapters if available is None else available) if "scan_selection" not in a]
            # Discovery can be attempted once for a newly connected eligible device.
            # A failed identity stays blocked for this recording.
            if self.assignment is None and not self.eligible(self.adapters):
                self.checked = False
                self.discovery_attempts = 0
                self.next_discovery = 0.0
                return list(adapters)
            return [dict(a, scan_plan=self) if a.get("external") is True and "scan_selection" not in a else a
                    for a in adapters]

    def _discover(self):
        with self.lock:
            if (self.closed or self.discovering or self.assignment is not None or self.proxy is not None or
                    not self.eligible(self.adapters)):
                return
            if self.checked and (self.discovery_attempts >= self.DISCOVERY_ATTEMPTS or
                                 self.clock() < self.next_discovery):
                return
            self.checked = True
            self.discovering = True
            self.discovery_attempts += 1
            adapters, blocked = list(self.adapters), set(self.blocked)
        client = None
        assignment, reason = None, "helper-unavailable"
        try:
            client, _, _ = self.connect()
            if client is None or managed_scan.FEATURE not in (getattr(client, "features", None) or ()):
                return
            reports = client.request("adapters", timeout=5).get("adapters", [])
            assignment = allocation.candidate(adapters, reports, enabled=True, blocked=blocked)
            reason = "pending" if assignment else "all-bands"
        except (OSError, helper_client.HelperError, ValueError, TypeError):
            pass
        finally:
            try:
                if client is not None:
                    client.close()
            finally:
                with self.lock:
                    self.discovering = False
                    if not self.closed:
                        self.assignment, self.reason = assignment, reason
                        # A helper or its inventory can be briefly unavailable
                        # at startup. Retry only read-only discovery, with a
                        # bounded budget, while ordinary scanning continues.
                        # An acquired/declined proposal is never retried here.
                        self.next_discovery = self.clock() + self.DISCOVERY_RETRY

    def _matches(self, adapter):
        return self.assignment is not None and all(adapter.get(k) == self.assignment.get(k)
                                                   for k in ("interface", "radio_id", "phy"))

    def prepare(self, adapter, halt):
        # The scanner calls this between complete sweeps. No other scanner's
        # backend or adapter dictionary is mutated while it is in flight.
        self._discover()
        with self.lock:
            if self.closed or halt.is_set():
                raise managed_scan.Pending("Wi-Fi scans are stopping")
            if not self._matches(adapter):
                return adapter
            if self.proxy is None:
                self.proxy = self.proxy_class(adapter["interface"], expected_phy=self.assignment["phy"],
                                              expected_ifindex=self.assignment["ifindex"])
            proxy = self.proxy
            if proxy.state == "new" and not self.held(adapter["interface"]):
                self.reason = "waiting-for-reservation"
                return adapter
            allowed = (self.eligible(self.adapters) and
                       self.assignment["radio_id"] not in self.blocked and
                       any(self._matches(a) for a in self.adapters))
            if not self.eligible(self.adapters):
                self.blocked.add(self.assignment["radio_id"])
        # Ownership work never holds the role lock: other adapters continue and
        # housekeeping can refresh discovery without waiting on NetworkManager.
        if not allowed:
            if not self._restore(proxy):
                raise managed_scan.Pending("USB scan ownership restoration pending")
            return adapter
        try:
            proxy.open()
        except managed_scan.Declined:
            with self.lock:
                self.blocked.add(self.assignment["radio_id"])
                self.reason = "fallback"
            return adapter
        except (OSError, managed_scan.Pending):
            with self.lock:
                self.blocked.add(self.assignment["radio_id"])
                self.reason = "restore-pending"
            raise managed_scan.Pending("USB scan ownership restoration pending") from None
        with self.lock:
            if self.closed or halt.is_set():
                raise managed_scan.Pending("Wi-Fi scans are stopping")
            self.reason = "5+6"
            return allocation.restricted(adapter, self.assignment, lease_ready=True, helper=proxy)

    def failed(self, adapter, exc):
        with self.lock:
            if not self._matches(adapter) or self.proxy is None or self.proxy.state == "new":
                return
            self.blocked.add(self.assignment["radio_id"])
            proxy = self.proxy
        if proxy is not None:
            self._restore(proxy)

    def _restore(self, proxy):
        with self.lock:
            if not self.closed and self.clock() < self.next_recovery:
                return False
            self.next_recovery = self.clock() + 5
        try:
            restored = proxy.close(recording=not self.closed)
            if not restored:
                restored = proxy.restore(recording=not self.closed)
        except (OSError, managed_scan.Pending, managed_scan.Declined):
            restored = False
        with self.lock:
            self.reason = ("restored" if self.closed else "fallback") if restored else "restore-pending"
            if restored:
                self.next_recovery = 0.0
        return restored

    def release(self, interface):
        with self.lock:
            proxy = self.proxy if self.assignment and self.assignment["interface"] == interface else None
        if proxy is not None:
            restored = self._restore(proxy)
            with self.lock:
                if (restored and self.proxy is proxy and not self.closed and
                        not any(self._matches(a) for a in self.adapters)):
                    self.assignment, self.proxy, self.checked = None, None, False
                    self.discovery_attempts = 0
                    self.next_discovery = 0.0

    def close(self):
        with self.lock:
            self.closed = True
            proxy = self.proxy
            if proxy is not None and (self.cleanup is None or not self.cleanup.is_alive()):
                # Saving and GPS teardown must not wait behind a slow helper RPC.
                # The child's EOF/recovery journal still owns restoration.
                self.reason = "restore-pending"
                self.cleanup = threading.Thread(target=self._finish, args=(proxy,), daemon=True,
                                                name="usb-scan-restore")
                self.cleanup.start()

    def _finish(self, proxy):
        deadline = time.monotonic() + 120
        while True:
            if self._restore(proxy) or time.monotonic() >= deadline:
                return
            time.sleep(.25)

    @property
    def status(self):
        with self.lock:
            return {"state": self.reason, "interface": (self.assignment or {}).get("interface", ""),
                    "bands": ["5", "6"] if self.reason == "5+6" else []}
