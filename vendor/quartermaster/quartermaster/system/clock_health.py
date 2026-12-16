"""Read Linux time status on demand and let a user request network time."""

from dataclasses import dataclass, replace
from datetime import datetime
import math
import subprocess
import threading
import time

from quartermaster.system import faults

CHECK_SECONDS = 30
FOLLOW_UP_SECONDS = 5
EXPIRE_SECONDS = 60
SKEW_SECONDS = 120
GPS_MAX_AGE = 5


def fresh_gps_epoch(fix):
    """UTC epoch advanced by the age of a fresh, dated GPS fix, or None if unknown."""
    if not isinstance(fix, dict) or fix.get("valid") is not True or fix.get("status", "fix") != "fix":
        return None
    age, utc = fix.get("age_seconds"), fix.get("utc")
    if type(age) not in (int, float) or not 0 <= age <= GPS_MAX_AGE:
        return None
    if not isinstance(utc, str) or len(utc) > 64:
        return None
    try:
        sample = datetime.fromisoformat(utc)
        if sample.tzinfo is None or not 2024 <= sample.year < 2100:
            return None
        stamp = sample.timestamp()
    except (ValueError, OverflowError, OSError):
        return None
    return stamp + age


def gps_discrepancy(fix, now):
    """Signed seconds the system is ahead of GPS, or None if close or unknown.

    A receiver can be wrong too, so this is advisory only.
    """
    stamp = fresh_gps_epoch(fix)
    if stamp is None or type(now) not in (int, float):
        return None
    difference = now - stamp
    if math.isfinite(difference) and abs(difference) > SKEW_SECONDS:
        return round(difference)
    return None


@dataclass(frozen=True)
class ClockStatus:
    ntp: bool | None = None
    synced: bool | None = None
    busy: bool = False
    repairing: bool = False
    result: str = ""  # Last user request, independent of whether the clock has synchronized.
    checked: float | None = None  # Monotonic time of the last completed read attempt.


class ClockHealth:
    """At most one short-lived worker. No polling while the clock view is closed."""

    def __init__(self, run=None, monotonic=time.monotonic):
        self.run = run or subprocess.run
        self.monotonic = monotonic
        self._lock = threading.Lock()
        self._state = ClockStatus()
        self._requested = None

    def status(self, *, refresh=False):
        """Return immediately. Only pass refresh=True when the user asks for a fresh reading."""
        with self._lock:
            now = self.monotonic()
            state = self._state
            if self._requested is not None and not 0 <= now - self._requested < EXPIRE_SECONDS:
                self._requested = None
                self._state = state = replace(state, result="")
            age = now - state.checked if state.checked is not None else None
            if age is not None and not 0 <= age < EXPIRE_SECONDS:
                self._state = state = replace(state, ntp=None, synced=None, checked=None)
            pending = state.result in ("requested", "timeout") and state.synced is not True
            interval = FOLLOW_UP_SECONDS if pending else CHECK_SECONDS
            if not state.busy and (refresh or state.checked is None or age >= interval):
                self._start(False)
            return self._state

    def cached_status(self):
        """Read for diagnostics without starting a worker or extending an old result's lifetime."""
        with self._lock:
            state = self._state
            age = self.monotonic() - state.checked if state.checked is not None else None
            if age is None or not 0 <= age < EXPIRE_SECONDS:
                return replace(state, ntp=None, synced=None, checked=None)
            return state

    def enable_network_time(self, *, confirmed=False):
        """Accept a single confirmed request. The OS decides if this user is allowed to enable NTP."""
        with self._lock:
            if confirmed is not True or self._state.busy:
                return False
            self._requested = None
            self._state = ClockStatus()
            return self._start(True)

    def _start(self, repair):
        self._state = replace(self._state, busy=True, repairing=repair)
        try:
            self._worker = threading.Thread(target=self._check, args=(repair,), daemon=True, name="clock-health")
            self._worker.start()
            return True
        except (RuntimeError, OSError):
            now = self.monotonic()
            self._requested = now if repair else None
            self._state = ClockStatus(checked=now, result="unavailable" if repair else "")
            return False

    def _command(self, *args, timeout):
        return self.run(["timedatectl", *args], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                        stderr=subprocess.DEVNULL, text=True, timeout=timeout, check=False)

    def _enable(self):
        try:
            reply = self._command("--no-ask-password", "set-ntp", "true", timeout=20)
            return "requested" if reply.returncode == 0 else "failed"
        except subprocess.TimeoutExpired:
            return "timeout"
        except OSError:
            return "unavailable"

    def _read(self):
        try:
            reply = self._command("show", "--property=NTP", "--property=NTPSynchronized", timeout=2)
        except (OSError, subprocess.TimeoutExpired):
            return None, None
        if reply.returncode:
            return None, None
        values = {}
        for line in reply.stdout.splitlines():
            key, _, value = line.partition("=")
            values[key] = {"yes": True, "no": False}.get(value.strip())
        return values.get("NTP"), values.get("NTPSynchronized")

    def _check(self, repair):
        result = "failed"
        ntp = synced = None
        try:
            if repair:
                result = self._enable()
            ntp, synced = self._read()
        except Exception:
            faults.note("Clock status")
        with self._lock:
            now = self.monotonic()
            if repair:
                self._requested = now
            self._state = ClockStatus(ntp, synced, checked=now, result=result if repair else self._state.result)
