"""Bounded fresh-session recovery for an explicitly verified Scout connection.

This supervisor never touches a serial port itself. The accepted connector
still owns lease expiry, identity checks and cleanup. Every attempt uses a new
connector and session; a failed transaction is never replayed.
"""

from dataclasses import dataclass, replace
import math
import threading


MAX_ATTEMPTS = 2
BACKOFF_SECONDS = 5.0
FAILURES = frozenset(("clock-timeout", "host-check", "write-timeout", "write-interrupted",
                      "reply-timeout", "invalid-reply", "reply-interrupted", "session-limit"))


@dataclass(eq=False)
class RecoveryToken:
    node_id: str
    owner: object
    recording_generation: int
    connection_generation: int
    cancelled: threading.Event


def connector_factory(connector, node_id):
    """Capture accepted construction inputs, never the old UI cancellation event."""
    from quartermaster.nodes.scout_managed import ScoutConnector
    from quartermaster.nodes.scout_companion import CompanionConnector

    if type(connector) is CompanionConnector:
        return connector.recovery_factory(node_id)

    values = {key: getattr(connector, key) for key in (
        "cardputer", "enabled", "environment", "leases", "monotonic", "kernel", "client_factory",
        "nonce", "scan_band", "rails", "pause")}
    values["profile"] = replace(connector.profile, expected_factory_id=node_id)

    def create(cancelled):
        return ScoutConnector(**values, recovery=True, cancelled=cancelled)

    return create


class ScoutRecovery:
    """One manager-owned worker, with a two-attempt budget per activity.

All state uses the manager's reentrant lock. Serial operations and waits run
outside that lock. Cancellation never joins a serial worker.
    """

    def __init__(self, manager):
        self.manager = manager
        self.node_id = self.factory = None
        self.token = self.connector = self.thread = None
        self.state, self.failure = "idle", ""
        self.attempts = 0
        self.deadline = None

    def arm(self, node_id, factory):
        self.cancel(disarm=True)
        self.node_id, self.factory = node_id, factory
        self.state, self.failure, self.attempts = "idle", "", 0

    def cancel(self, *, disarm=False):
        if self.token is not None:
            self.token.cancelled.set()
        if self.state in ("waiting", "recovering"):
            self.state = "cancelled"
        self.deadline = None
        if disarm:
            self.node_id = self.factory = None

    def new_activity(self):
        self.cancel()
        self.attempts = 0
        self.failure = ""
        self.state = "idle"

    def active(self):
        return self.thread is not None and self.thread.is_alive()

    def valid(self, token):
        manager = self.manager
        return token is self.token and not token.cancelled.is_set() and \
            self.factory is not None and self.node_id == token.node_id and manager.allow_scout and \
            not manager._stop.is_set() and manager.owner is token.owner and manager.sinks is not None and \
            manager.recording_generation == token.recording_generation and \
            manager._scout_generation == token.connection_generation and \
            token.node_id not in manager.lent.values() and token.node_id not in manager.away.values() and \
            manager._entry(token.node_id) is not None

    def failed_link(self, link, reason):
        manager = self.manager
        if reason not in FAILURES or self.factory is None or link.node_id != self.node_id or \
                manager.owner is None or manager.sinks is None or manager._stop.is_set() or \
                not manager.allow_scout or manager._entry(link.node_id) is None:
            return
        self.failure = reason
        if self.attempts >= MAX_ATTEMPTS:
            self.state = "failed"
            return
        if self.active():
            # The newly installed link can fail before its recovery worker has
            # returned. Keep that failure queued on the same fenced token.
            if self.valid(self.token):
                self.state = "waiting"
            return
        self.token = RecoveryToken(link.node_id, manager.owner, manager.recording_generation,
                                   manager._scout_generation, threading.Event())
        if not self.valid(self.token):
            return
        self.state = "waiting"
        self.thread = threading.Thread(target=self._run, daemon=True, name="scout-recovery")
        self.thread.start()

    def snapshot(self, node_id=None):
        with self.manager.lock:
            if node_id is not None and node_id != self.node_id:
                return {"state": "idle", "attempts": 0, "max_attempts": MAX_ATTEMPTS,
                        "phase": "", "remaining_seconds": None, "failure_category": ""}
            state, remaining, phase = self.state, None, ""
            if state in ("waiting", "recovering") and self.connector is not None:
                progress = self.connector.progress_snapshot()
                if progress.get("phase") == "waiting":
                    state, remaining, phase = "waiting", progress.get("remaining_seconds"), "lease"
            if remaining is None and self.deadline is not None:
                remaining = math.ceil(max(0.0, self.deadline - self.manager.clock()))
                phase = "backoff"
            if type(remaining) not in (int, float) or not math.isfinite(remaining):
                remaining = None
            elif remaining is not None:
                remaining = min(60, max(0, math.ceil(remaining)))
            return {"state": state, "attempts": self.attempts, "max_attempts": MAX_ATTEMPTS,
                    "phase": phase, "remaining_seconds": remaining, "failure_category": self.failure}

    def _run(self):
        from quartermaster.nodes.scout_managed import ConnectionCancelled
        from quartermaster.nodes.scout_poll import TransportError

        manager = self.manager
        with manager.lock:
            token = self.token
        try:
            while True:
                with manager.lock:
                    if not self.valid(token):
                        return
                    if self.attempts >= MAX_ATTEMPTS:
                        self.state = "failed"
                        return
                    delay = BACKOFF_SECONDS if self.attempts else 0.0
                    self.connector = None
                    self.deadline = manager.clock() + delay if delay else None
                    self.state = "waiting"
                if token.cancelled.wait(delay):
                    return
                with manager.lock:
                    if not self.valid(token):
                        return
                    self.deadline = None
                    self.attempts += 1
                    self.connector = self.factory(token.cancelled.is_set)
                    connector = self.connector
                    self.state = "recovering"
                try:
                    manager._connect_scout(connector, token)
                except ConnectionCancelled:
                    with manager.lock:
                        if self.token is token:
                            self.state = "cancelled"
                    return
                except (OSError, TransportError):
                    with manager.lock:
                        if self.valid(token):
                            self.failure = "transport"
                    continue
                except Exception:
                    # Identity, firmware, host and policy refusals require a
                    # deliberate check; repeating them cannot make them safe.
                    with manager.lock:
                        if self.valid(token):
                            self.failure, self.state = "verification", "failed"
                    return
                with manager.lock:
                    if not self.valid(token):
                        return
                    link = manager.links.get(token.node_id)
                    if link is None or link.closed:
                        continue
                    self.state, self.failure = "connected", ""
                    # Start after publishing the state. closed() may set it
                    # back to waiting immediately; the loop must retain it.
                    if manager.threads:
                        link.start()
                    self.connector = None
                    if self.state == "connected":
                        return
        finally:
            abandoned = None
            with manager.lock:
                if not self.valid(token):
                    candidate = manager.links.get(token.node_id)
                    if candidate is not None and getattr(candidate, "_scout_recovery_token", None) is token:
                        abandoned = candidate
                if self.token is token:
                    self.connector, self.deadline = None, None
            try:
                if abandoned is not None:
                    abandoned.stop("")
            finally:
                # Keep ownership of recovery until abandoned-link cleanup has
                # released its port. Stop remains nonblocking, but a new manual
                # connection must not race a worker still finishing cleanup.
                with manager.lock:
                    if self.thread is threading.current_thread():
                        self.thread = None
                        if self.valid(token) and self.state == "waiting" and self.attempts < MAX_ATTEMPTS:
                            # A freshly started link may fail during this worker's
                            # exit. Carry that queued failure into the remaining
                            # attempt without resetting its token or retry budget.
                            self.thread = threading.Thread(target=self._run, daemon=True, name="scout-recovery")
                            self.thread.start()
                        elif self.token is token and self.state in ("waiting", "recovering"):
                            self.state = "cancelled" if not self.valid(token) else "failed"
