"""Conservative observation age and whole-record adapter for experimental Scout links.

No physical opens. The native line carries an upper age
bound, while metadata retains the interval. A future consumer must account for
that uncertainty before geotagging; a rewritten line alone is not a precise fix.
"""

from collections import deque
from dataclasses import dataclass
import math
import re
import threading

from quartermaster.nodes.scout_poll import ClockSample, MAX_OPAQUE, ProtocolError, TransportError, validate_command


class Unplaceable(ValueError):
    """The record is intact but its observation time cannot be bounded safely."""


def insist(ok, message):
    if not ok:
        raise Unplaceable(message)


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


@dataclass(frozen=True)
class AgePolicy:
    # No implicit clock quality claim. The bench may explicitly assume 10000 ppm
    # (1%); this is an injected acceptance assumption, not a board measurement.
    rate_error_ppm: float | None = None
    max_clock_roundtrip: float = .5
    max_sample_age: float = 1.0
    max_observation_age_ms: int = 15000
    max_uncertainty_ms: int = 1000
    allow_historical_placement: bool = False

    def validate(self):
        insist(finite(self.rate_error_ppm) and 0 <= self.rate_error_ppm <= 10000,
               "An explicit device clock rate bound is required")
        insist(finite(self.max_clock_roundtrip) and 0 < self.max_clock_roundtrip <= .5,
               "Clock roundtrip bound must be at most 500 ms")
        insist(finite(self.max_sample_age) and 0 < self.max_sample_age <= 1,
               "A fresh clock sample is required")
        insist(type(self.max_observation_age_ms) is int and 0 < self.max_observation_age_ms <= 15000,
               "Observation age bound must be at most 15 seconds")
        insist(type(self.max_uncertainty_ms) is int and 0 < self.max_uncertainty_ms <= 1000,
               "An explicit uncertainty bound is required")
        insist(type(self.allow_historical_placement) is bool, "Invalid placement acceptance")


@dataclass(frozen=True)
class Translation:
    line: bytes
    source_node_id: str | None
    native_age_ms: int | None
    transport_age_lower_ms: int | None
    transport_age_upper_ms: int | None
    observation_age_lower_ms: int | None
    observation_age_upper_ms: int | None
    # The native protocol cannot carry this interval. Keep this flag until a
    # future application explicitly accounts for metadata uncertainty in GPS.
    position_unknown: bool = True
    age_at_monotonic: float | None = None
    native_uncertainty_ms: int | None = None
    serialized_uptime_ms: int | None = None

    @property
    def uncertainty_ms(self):
        if self.observation_age_upper_ms is None:
            return None
        return self.observation_age_upper_ms - self.observation_age_lower_ms


def native_fields(line):
    insist(type(line) is bytes and 6 <= len(line) <= MAX_OPAQUE, "Invalid native line size")
    match = re.fullmatch(rb"@([\x20-\x29\x2b-\x7e]+)\*([0-9A-F]{2})\n", line)
    insist(match is not None, "Not one canonical native QM line")
    body, checksum = match.groups()
    value = 0
    for byte in body:
        value ^= byte
    insist(value == int(checksum, 16), "Native XOR mismatch")
    fields = body.split(b",")
    insist(len(fields) >= 2, "Missing native fields")
    source, offset = None, 0
    if fields[0] == b"R":
        insist(len(fields) >= 4 and re.fullmatch(rb"[0-9a-f]{12}", fields[1]) is not None and
               fields[2].startswith(b"@"), "Invalid relay wrapper")
        source, offset = fields[1].decode("ascii"), 2
        kind = fields[2][1:]
    else:
        kind = fields[0]
    insist(kind in (b"I", b"H", b"W", b"B", b"S", b"A", b"L", b"C", b"N", b"J"),
           "Unknown native record kind")
    return fields, kind, offset, source


def elapsed_interval(milliseconds, rate):
    # Both millisecond stamps are quantized; their difference has <1 ms error.
    return max(0.0, milliseconds - 1) / 1000 / (1 + rate), (milliseconds + 1) / 1000 / (1 - rate)


def transport_age(record, now, anchor, policy):
    policy.validate()
    sample = record.clock
    insist(isinstance(anchor, ClockSample) and isinstance(sample, ClockSample), "Missing session clock anchor")
    times = (now, anchor.sent_at, anchor.received_at, sample.sent_at, sample.received_at,
             record.first_request_at, record.last_fragment_at, record.acknowledged_at)
    insist(all(finite(value) for value in times), "Invalid host timestamp")
    insist(anchor.sent_at <= anchor.received_at <= record.first_request_at == sample.sent_at <=
           sample.received_at == record.first_reply_at <= record.last_fragment_at <=
           record.acknowledged_at <= now, "Inconsistent clock timeline")
    insist(sample.received_at - sample.sent_at <= policy.max_clock_roundtrip and
           anchor.received_at - anchor.sent_at <= policy.max_clock_roundtrip, "Clock roundtrip is too uncertain")
    insist(now - record.acknowledged_at <= policy.max_sample_age, "Completed record is stale")
    insist(all(type(value) is int and 0 <= value <= 0xffffffff for value in
               (anchor.device_uptime_ms, sample.device_uptime_ms, record.serialized_uptime_ms,
                record.first_served_uptime_ms)),
           "Invalid device uptime")
    insist(sample.device_uptime_ms == record.first_served_uptime_ms, "Wrong first-fragment clock sample")
    delta = (sample.device_uptime_ms - anchor.device_uptime_ms) & 0xffffffff
    serialized = (record.serialized_uptime_ms - anchor.device_uptime_ms) & 0xffffffff
    insist(delta < 0x80000000 and serialized <= delta, "Reset, ambiguous wrap or pre-session record")
    rate = policy.rate_error_ppm / 1_000_000
    epoch_low, epoch_high = elapsed_interval(delta, rate)
    host_low = max(0.0, sample.sent_at - anchor.received_at)
    host_high = sample.received_at - anchor.sent_at
    insist(epoch_high >= host_low and epoch_low <= host_high, "Device epoch/rate is inconsistent with this session")
    serialization_low, serialization_high = elapsed_interval(delta - serialized, rate)
    # First-service time was frozen during this original poll roundtrip. Queue
    # delay uses two stamps on that device; all fragment/ACK/delivery delay
    # after this sample uses the host monotonic clock, never arrival GPS.
    earliest = sample.sent_at - serialization_high
    latest = sample.received_at - serialization_low
    lower = math.floor(max(0.0, now - latest) * 1000)
    upper = math.ceil(max(0.0, now - earliest) * 1000)
    insist(upper - lower <= policy.max_uncertainty_ms, "Transport age interval is too wide")
    return lower, upper


def translate(record, now, anchor=None, policy=None):
    fields, kind, offset, source = native_fields(record.opaque)
    if kind not in (b"W", b"B"):
        return Translation(record.opaque, source, None, None, None, None, None,
                           serialized_uptime_ms=record.serialized_uptime_ms)
    insist(len(fields) == (12 if kind == b"W" else 9) + offset, "Invalid observation field count")
    age_index = offset + 2
    insist(re.fullmatch(rb"0|[1-9][0-9]{0,9}", fields[age_index]) is not None, "Invalid native observation age")
    age = int(fields[age_index])
    insist(age <= 0xffffffff, "Native observation age overflow")
    policy = policy or AgePolicy()
    low, high = transport_age(record, now, anchor, policy)
    radius = record.native_uncertainty_ms
    bounded = type(radius) is int and 0 <= radius < 0xffffffff
    if not bounded:
        radius = 0
    youngest, oldest = max(0, age + low - radius), age + high + radius
    insist(oldest <= policy.max_observation_age_ms, "Observation is stale")
    # Native firmware metadata is required for placement. Unknown upstream
    # radio timing may still be displayed, but never acquires arrival GPS.
    placeable = bounded and oldest - youngest <= policy.max_uncertainty_ms
    fields[age_index] = str(oldest).encode("ascii")
    body = b",".join(fields)
    checksum = 0
    for byte in body:
        checksum ^= byte
    line = b"@" + body + b"*%02X\n" % checksum
    insist(len(line) <= MAX_OPAQUE, "Adjusted native line exceeds its bound")
    return Translation(line, source, age, low, high, youngest, oldest,
                       position_unknown=not (policy.allow_historical_placement and placeable),
                       age_at_monotonic=now, native_uncertainty_ms=record.native_uncertainty_ms,
                       serialized_uptime_ms=record.serialized_uptime_ms)


class _Cancellation:
    def __init__(self, callback=None):
        self.event = threading.Event()
        self.callback = callback or (lambda: False)

    def set(self):
        self.event.set()

    def is_set(self):
        return self.event.is_set() or self.callback()


class NodePort:
    """Injected, whole-line serial-like surface for a future gated probe.

    NodeLink reads max(1, in_waiting). An empty adapter performs at most one
    record poll when read(1) is called, then returns empty if that read lacks
    room for the whole native line. The next in_waiting/read pair consumes the
    whole line, with age recomputed at delivery. Partial lines are never emitted:
    otherwise delay between reads could stale an already emitted age field.
    """

    bounded_poll = True

    def __init__(self, client, policy=None, monotonic=None, on_closed=None, cancelled=None):
        self.client, self.policy = client, policy
        self.monotonic = monotonic or client.io.monotonic
        self.closed = False
        self._stop = _Cancellation(cancelled)
        self._lock = threading.Lock()
        self._pending = None
        self.metadata = deque(maxlen=64)
        self.received = self.rejected = self.empty_polls = 0
        self.last_rejection = ""
        self._on_closed = on_closed
        self._status_at = self.monotonic()
        self._status = None
        self.unplaced = 0

    def status_snapshot(self):
        """Cached worker data only: safe for UI calls while holding manager locks."""
        return dict(self._status or {}, unplaced=self.unplaced, rejected=self.rejected,
                    received=self.received, host_counter_scope="connection",
                    failure_reason=self.client.io.failure_reason,
                    sampled_at=self._status_at if self._status is not None else None)

    def read_node_record(self):
        """Return exactly one intact record and its timing metadata together."""
        line = self.read(MAX_OPAQUE)
        if not line:
            return b"", None
        timing = self.metadata.pop()
        return line, {"position_unknown": timing.position_unknown,
                      "transport": "scout-gpio-poll-v2",
                      "native_priority_order": True,
                      "observation_age_at_monotonic": timing.age_at_monotonic,
                      "native_uncertainty_ms": timing.native_uncertainty_ms,
                      "native_serialized_uptime_ms": timing.serialized_uptime_ms,
                      "transport_age_lower_ms": timing.transport_age_lower_ms,
                      "transport_age_upper_ms": timing.transport_age_upper_ms,
                      "observation_age_lower_ms": timing.observation_age_lower_ms,
                      "observation_age_upper_ms": timing.observation_age_upper_ms,
                      "observation_uncertainty_ms": timing.uncertainty_ms}

    @staticmethod
    def accepts(line):
        try:
            validate_command(line)
            return True
        except ProtocolError:
            return False

    def _anchor(self):
        reply = self.client.opened_reply
        return None if reply is None else ClockSample(self.client.opened_uptime_ms, reply.sent_at, reply.received_at, 0, 0)

    def _preview(self):
        if self._pending is None:
            return None
        try:
            return translate(self._pending, self.monotonic(), self._anchor(), self.policy)
        except Unplaceable as exc:
            self.rejected += 1
            self.last_rejection = str(exc)
            self._pending = None
            return None

    @property
    def in_waiting(self):
        if self.closed or self._stop.is_set():
            return 0
        with self._lock:
            preview = self._preview()
            return len(preview.line) if preview is not None else 0

    def read(self, size=1):
        if type(size) is not int or not 0 <= size <= 4096:
            raise ValueError("Invalid read size")
        if not size or self.closed or self._stop.is_set():
            return b""
        with self._lock:
            try:
                if self._pending is None:
                    now = self.monotonic()
                    if now - self._status_at >= 2 and not self._stop.is_set():
                        self._status = self.client.status_details()
                        self._status_at = self.monotonic()
                    self._pending = self.client.read_record(cancel=self._stop)
                    if self._pending is None:
                        self.empty_polls += 1
                        return b""
                if self._stop.is_set():
                    return b""
                preview = self._preview()
                if preview is None or size < len(preview.line):
                    return b""
                self._pending = None
                self.received += 1
                if preview.native_age_ms is not None and preview.position_unknown:
                    self.unplaced += 1
                self.metadata.append(preview)
                return preview.line
            except (ProtocolError, TransportError, OSError) as exc:
                self.closed = True
                self._pending = None
                self._finish_close()
                raise OSError("Injected Scout transport aborted") from exc
            finally:
                if self._stop.is_set():
                    self._finish_close()

    def write(self, line):
        if self.closed or self._stop.is_set():
            raise OSError("Injected Scout port is closed")
        with self._lock:
            try:
                self.client.send_command(line, cancel=self._stop)
                return len(line)
            except (ProtocolError, TransportError, OSError) as exc:
                self.closed = self.closed or self.client.io.failed
                if self.closed:
                    self._finish_close()
                raise OSError("Injected Scout command refused or transport aborted") from exc
            finally:
                if self._stop.is_set():
                    self._finish_close()

    def _finish_close(self):
        self.closed = True
        self._pending = None
        try:
            if self.client.active and not self.client.io.failed:
                self.client.close()
        except (ProtocolError, TransportError, OSError):
            pass
        finally:
            callback, self._on_closed = self._on_closed, None
            if callback is not None:
                callback()

    def close(self):
        self._stop.set()
        self.closed = True
        if self._lock.acquire(blocking=False):
            try:
                self._finish_close()
            finally:
                self._lock.release()
