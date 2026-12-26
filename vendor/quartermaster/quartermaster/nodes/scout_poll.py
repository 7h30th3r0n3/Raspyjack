"""Experimental FLOW2: 24-byte requests and one bounded 31-byte binary reply.

No serial imports, device opening, discovery, retries, or application dispatch.
CRC detects corruption; it is not authentication. Receipt time is not a network
observation time. The guarded connector owns any physical transport.
"""

from __future__ import annotations

import base64
import binascii
from contextlib import contextmanager
from dataclasses import dataclass
from enum import IntEnum
import math
import re
import struct
import threading


REQUEST_BYTES = 24
WIRE_BYTES = 31
# Only after a complete reply arrived within the physical deadline. This is a
# bounded host-validation allowance, never extra time to receive serial bytes.
COMPLETION_SECONDS = .1
MAX_REPLY_SECONDS = 1.0
PAYLOAD_BYTES = 21
COMMAND_BYTES = 6
MAX_OPAQUE = 240
MAX_ENCODED = MAX_OPAQUE + 1
MAX_QUEUE = 16
ZERO = bytes(PAYLOAD_BYTES)
REQUEST_ZERO = bytes(COMMAND_BYTES)
ALLOWED_COMMANDS = frozenset((b"HELLO", b"PLAN", b"START", b"STOP", b"HUB", b"USB", b"PAIR", b"ADMIT", b"FORGET", b"TO", b"COORD"))


class Kind(IntEnum):
    OPEN = 1
    OPENED = 2
    POLL = 3
    DATA = 4
    ACK = 5  # Acknowledge this complete record and poll the next atomically.
    EMPTY = 7
    STATUS = 8
    STATS = 9
    CLOSE = 10
    CLOCK = 11
    TIME = 12
    COMMAND = 13
    COMMAND_ACK = 14
    COMMAND_ACCEPTED = 15


class ProtocolError(ValueError):
    pass


class SessionLimit(ProtocolError):
    """The bounded on-wire sequence space requires a new verified session."""


class TransportError(RuntimeError):
    pass


class ClockCheckTimeout(TransportError):
    """The read-only host clock query exhausted its bounded retry budget."""


class WriteTimeout(TransportError):
    """Serial write outcome is ambiguous; no request may be repeated."""


class TransactionTimeout(TransportError):
    """The physical-frame deadline or bounded completion check expired."""


class Busy(TransportError):
    pass


class Cancelled(TransportError):
    """Cancellation at a consumed physical-frame boundary permits silent CLOSE."""


def require(condition, message):
    if not condition:
        raise ProtocolError(message)


def crc16(data):
    return binascii.crc_hqx(data, 0xffff)


@dataclass(frozen=True)
class Frame:
    kind: Kind
    session: int
    sequence: int = 0
    fragment: int = 0
    payload: bytes = b""

    def encode(self):
        require(isinstance(self.kind, Kind), "Unknown frame kind")
        require(type(self.session) is int and 1 <= self.session <= 0xffffffff, "Invalid session")
        require(type(self.sequence) is int and 0 <= self.sequence <= 0xffff, "Invalid sequence")
        require(type(self.fragment) is int and 0 <= self.fragment <= 0xff, "Invalid fragment")
        request = self.kind in (Kind.OPEN, Kind.POLL, Kind.ACK, Kind.STATUS, Kind.CLOSE, Kind.CLOCK, Kind.COMMAND)
        capacity = COMMAND_BYTES if request else PAYLOAD_BYTES
        require(type(self.payload) is bytes and len(self.payload) <= capacity, "Invalid payload")
        body = struct.pack("<BIHB", 0x20 | self.kind, self.session, self.sequence, self.fragment)
        body += self.payload.ljust(capacity, b"\0")
        raw = body + struct.pack("<H", crc16(body))
        return b"~" + base64.urlsafe_b64encode(raw).rstrip(b"=") + b"\n" if request else raw

    @classmethod
    def decode(cls, wire):
        require(type(wire) is bytes and len(wire) in (REQUEST_BYTES, WIRE_BYTES), "Wrong wire length")
        request = len(wire) == REQUEST_BYTES
        if request:
            require(re.fullmatch(rb"~[A-Za-z0-9_-]{22}\n", wire) is not None, "Invalid request boundary/alphabet")
        try:
            raw = base64.b64decode(wire[1:-1] + b"==", altchars=b"-_", validate=True) if request else wire
            version_kind, session, sequence, fragment = struct.unpack_from("<BIHB", raw)
            payload, checksum = raw[8:-2], struct.unpack_from("<H", raw, len(raw) - 2)[0]
            require(version_kind >> 4 == 2, "Wrong protocol version")
            require(checksum == crc16(raw[:-2]), "Frame CRC mismatch")
            result = cls(Kind(version_kind & 15), session, sequence, fragment, payload)
            require(result.encode() == wire, "Noncanonical frame or direction")
            return result
        except (binascii.Error, struct.error, ValueError) as exc:
            raise ProtocolError("Invalid frame") from exc


@dataclass(frozen=True)
class Reply:
    frame: Frame
    sent_at: float
    received_at: float

    @property
    def roundtrip_seconds(self):
        return self.received_at - self.sent_at


class Exchange:
    """One physical request outstanding, all I/O provided by the caller.

    write(bytes, remaining_seconds) -> count must finish within its deadline.
    read(max_bytes, remaining_seconds) -> bytes returns available bytes, waiting
    at most for the first byte. A zero timeout is a nonblocking surplus-byte
    check. Empty with a positive timeout means timeout. Both callbacks must honor
    the bound; Python cannot cancel an injected callable that blocks forever.
    After any partial write, malformed reply or timeout, this object is terminal.
    It never writes a retry, drain request, close command or reset after failure.
    An optional bounded host guard runs before the wire deadline starts, with
    no request outstanding. It must not perform serial I/O itself.
    The optional reply budget applies only to POLL, ACK and STATUS, measured
    from the original request start. Writes and all other kinds retain the
    original timeout. It tolerates a delayed host wakeup without retransmission;
    an empty read still terminates immediately. Observation-age acceptance is
    separate and must not be relaxed when this receive budget is increased.
    Once all reply bytes arrived on time, the nonblocking surplus check and
    validation have a separate 100 ms host budget. The recorded receipt time
    remains the verified full-read time; later delivery delay is not hidden.
    """

    def __init__(self, write, read, monotonic, timeout=0.5, *, before_transaction=None, reply_timeout=None):
        require(callable(write) and callable(read) and callable(monotonic), "I/O and clock must be injected")
        require(type(timeout) in (int, float) and math.isfinite(timeout) and 0 < timeout <= .5,
                "Invalid transaction timeout")
        if reply_timeout is None:
            reply_timeout = timeout
        require(type(reply_timeout) in (int, float) and timeout <= reply_timeout <= MAX_REPLY_SECONDS and
                math.isfinite(reply_timeout), "Invalid reply timeout")
        require(before_transaction is None or callable(before_transaction), "Invalid transaction guard")
        self.write, self.read, self.monotonic = write, read, monotonic
        self.before_transaction = before_transaction
        self.timeout = float(timeout)
        self.reply_timeout = float(reply_timeout)
        self.failed = False
        self.failure_reason = ""
        self._last_time = None
        self._lock = threading.Lock()
        self._phase, self._received = "idle", 0
        self._bursts = []

    def abort(self):
        self.failed = True

    def _now(self):
        value = self.monotonic()
        require(type(value) in (int, float) and math.isfinite(value), "Invalid monotonic time")
        require(self._last_time is None or value >= self._last_time, "Monotonic clock moved backwards")
        self._last_time = value
        return float(value)

    def _time_left(self, start, *, completed_at=None, budget=None):
        now = self._now()
        origin = start if completed_at is None else completed_at
        budget = (self.timeout if budget is None else budget) if completed_at is None else COMPLETION_SECONDS
        if now < origin or now - origin >= budget:
            elapsed = round(min(999.999, max(0.0, now - start)) * 1000)
            # Bound the diagnostic and never include payload bytes or session IDs.
            timings = ", ".join("%dB at %dms" % pair for pair in self._bursts[:4])
            raise TransactionTimeout("Transaction expired during %s (%d ms, %d/%d reply bytes) %s%s" %
                                 (self._phase, elapsed, self._received, WIRE_BYTES, self._kind,
                                  " [" + timings + "]" if timings else ""))
        return budget - (now - origin)

    def transact(self, request, kinds, sequence=0, fragment=0, *, no_reply=False):
        if not self._lock.acquire(blocking=False):
            raise Busy("A physical response is still outstanding")
        try:
            if self.failed:
                raise TransportError("Transport aborted; external recovery requires a new session")
            wire = request.encode()
            require(len(wire) == REQUEST_BYTES, "Physical transactions require a request frame")
            self._phase, self._received = "host guard", 0
            self._kind = request.kind.name
            self._bursts.clear()
            self._now()
            if self.before_transaction is not None:
                self.before_transaction()
            start = self._now()
            self._phase = "write"
            wrote = self.write(wire, self._time_left(start))
            if type(wrote) is not int or wrote != REQUEST_BYTES:
                raise TransportError("Partial or invalid write; no retry is safe")
            self._time_left(start)
            if no_reply:
                return None
            reply_budget = self.reply_timeout if request.kind in (Kind.POLL, Kind.ACK, Kind.STATUS) else self.timeout
            incoming = bytearray()
            # At least one byte must arrive per call, so even a frozen fake
            # clock cannot make this loop exceed 31 bounded reads.
            while len(incoming) < WIRE_BYTES:
                remaining = WIRE_BYTES - len(incoming)
                self._phase = "reply read"
                chunk = self.read(remaining + 1, self._time_left(start, budget=reply_budget))
                if type(chunk) is bytes:
                    self._received = min(WIRE_BYTES + 1, len(incoming) + len(chunk))
                    if chunk and len(self._bursts) < 4:
                        self._bursts.append((len(chunk), round((self._now() - start) * 1000)))
                self._time_left(start, budget=reply_budget)
                if type(chunk) is not bytes or not chunk:
                    raise TransportError("Empty or invalid read; no retry is safe")
                if len(chunk) > remaining:
                    raise TransportError("Extra bytes after the one permitted reply")
                incoming.extend(chunk)
            # The successful post-read deadline check above observed all 31
            # bytes within this request kind's budget. A scheduling pause must
            # not rewrite receipt time or grant a late/partial reply extra time.
            received_at = self._last_time
            self._phase = "surplus check"
            surplus = self.read(1, 0.0)
            self._time_left(start, completed_at=received_at)
            if type(surplus) is not bytes or surplus:
                raise TransportError("Unexpected bytes after the completed reply")
            self._phase = "reply validation"
            frame = Frame.decode(bytes(incoming))
            expected_sequence = sequence.get(frame.kind) if isinstance(sequence, dict) else sequence
            require(frame.session == request.session and frame.kind in kinds and
                    frame.sequence == expected_sequence and frame.fragment == fragment, "Unexpected reply identity")
            self._time_left(start, completed_at=received_at)
            return Reply(frame, start, received_at)
        except BaseException as exc:
            # Fixed codes only: UI status must never expose exception payloads.
            if not self.failure_reason:
                self.failure_reason = (
                    "clock-timeout" if isinstance(exc, ClockCheckTimeout) else
                    "host-check" if self._phase == "host guard" else
                    "write-timeout" if isinstance(exc, WriteTimeout) or
                    self._phase == "write" and isinstance(exc, TransactionTimeout) else
                    "write-interrupted" if self._phase == "write" else
                    "reply-timeout" if isinstance(exc, TransactionTimeout) else
                    "invalid-reply" if isinstance(exc, ProtocolError) else "reply-interrupted")
            self.failed = True
            raise
        finally:
            self._lock.release()


@dataclass(frozen=True)
class ClockSample:
    device_uptime_ms: int
    sent_at: float
    received_at: float
    queued_records: int
    exhaustion_flags: int


@dataclass(frozen=True)
class Record:
    opaque: bytes
    sequence: int
    serialized_uptime_ms: int
    first_request_at: float
    last_fragment_at: float
    acknowledged_at: float
    transactions: tuple[Reply, ...]
    clock: ClockSample
    serialized_host_interval: tuple[float, float] | None
    serialization_age_at_receipt: tuple[float, float] | None
    position_unknown: bool = True
    first_served_uptime_ms: int | None = None
    first_reply_at: float | None = None
    native_uncertainty_ms: int = 0xffffffff


def _native_line(body):
    checksum = 0
    for byte in body:
        checksum ^= byte
    return b"@" + body + b"*%02X\n" % checksum


def _check_native(line):
    require(type(line) is bytes and 6 <= len(line) <= MAX_OPAQUE, "Invalid native record size")
    match = re.fullmatch(rb"@([\x20-\x29\x2b-\x7e]+)\*([0-9a-fA-F]{2})\n", line)
    require(match is not None, "Invalid native record structure")
    body, checksum = match.groups()
    require(int(checksum, 16) == int(_native_line(body)[-3:-1], 16), "Native record checksum mismatch")
    return line


def decode_record(data):
    """Restore every original native field; no name truncation or age rewriting.

    Firmware compresses only if canonical reconstruction is byte-for-byte equal
    to its original line. Other kinds and spellings use the checked opaque form.
    The native parser remains responsible for observation semantics.
    """
    require(type(data) is bytes and 1 <= len(data) <= MAX_ENCODED, "Invalid compact record size")
    if data[0] == 0:
        return _check_native(data[1:])
    require(data[0] in (1, 2, 0x81, 0x82), "Unknown compact record kind")
    at, source = 1, None
    if data[0] & 0x80:
        source, at = data[at:at + 6].hex().encode(), at + 6
    try:
        sequence, age, address = struct.unpack_from("<II6s", data, at)
        at += 14
        wifi = data[0] & 0x7f == 1
        fields = [b"W" if wifi else b"B", str(sequence).encode(), str(age).encode(),
                  b":".join(b"%02X" % byte for byte in address)]
        if wifi:
            rssi, channel, frequency, auth, pairwise, group, flags, size = struct.unpack_from("<bBHBBBIB", data, at)
            at += struct.calcsize("<bBHBBBIB")
            require(size <= 32, "Invalid compact SSID length")
            fields += [str(value).encode() for value in (rssi, channel, frequency, auth, pairwise, group)]
            fields += [b"%x" % flags]
        else:
            addr_type, rssi, flags, present, manufacturer, size = struct.unpack_from("<BbIBHB", data, at)
            at += struct.calcsize("<BbIBHB")
            require(present in (0, 1) and (present or not manufacturer) and size <= 120,
                    "Invalid compact Bluetooth fields")
            fields += [str(addr_type).encode(), str(rssi).encode(), b"%x" % flags,
                       b"%04x" % manufacturer if present else b""]
        require(at + size == len(data), "Invalid compact text length")
        fields += [data[at:].hex().encode()]
        body = b",".join(fields)
        return _check_native(_native_line(b"R," + source + b",@" + body if source is not None else body))
    except struct.error as exc:
        raise ProtocolError("Truncated compact record") from exc


def serialization_interval(uptime, sample):
    """Nominal serialization interval; not observation age or a UTC mapping.

    One wrap is handled. An ambiguous/backwards delta is left unknown. The
    interval includes wire roundtrip uncertainty and millisecond quantization,
    assuming an unchanged device clock rate during this short transaction.
    """
    delta = (sample.device_uptime_ms - uptime) & 0xffffffff
    if delta >= 0x80000000:
        return None
    return sample.sent_at - delta / 1000 - .001, sample.received_at - delta / 1000 + .001


def validate_command(line):
    """Only one checksum-correct, explicitly allowed normal scan command."""
    require(type(line) is bytes and 1 <= len(line) <= MAX_OPAQUE, "Invalid command size")
    match = re.fullmatch(rb"#([A-Z]+(?:,[\x20-\x29\x2b-\x7e]*)?)\*([0-9A-F]{2})\n", line)
    require(match is not None, "Command must be one canonical native QM line")
    body, checksum = match.groups()
    parts = body.split(b",")
    require(parts[0] in ALLOWED_COMMANDS, "Command is outside the offline scan-control scope")
    if parts[0] == b"TO":
        require(len(parts) >= 3 and re.fullmatch(rb"[0-9a-fA-F]{12}", parts[1]) is not None and
                parts[2] in (b"HELLO", b"PLAN", b"COORD"), "Remote command is outside the offline scan-control scope")
    scoped = parts[2:] if parts[0] == b"TO" else parts
    if scoped[0] == b"COORD":
        require(len(scoped) == 6 and re.fullmatch(rb"[0-9a-fA-F]{16}", scoped[1]) is not None and
                all(re.fullmatch(rb"[0-9a-fA-F]{8}", value) is not None for value in scoped[2:4]) and
                all(re.fullmatch(rb"[0-9]{1,10}", value) is not None and int(value) <= 0xffffffff
                    for value in scoped[4:]), "Invalid wireless coordination command")
    check = 0
    for value in body:
        check ^= value
    require(check == int(checksum, 16), "Native command checksum mismatch")
    return line


class Client:
    """Opaque transport only; never dispatches or rewrites a native QM line."""

    def __init__(self, exchange, session):
        Frame(Kind.OPEN, session).encode()
        self.io, self.session = exchange, session
        self.active = False
        self.opened_uptime_ms = None
        self.opened_reply = None
        self.reset_reason = None
        self.record_sequence = self.command_sequence = 1
        self.cancelled = False
        self._prefetched = None
        self._lock = threading.Lock()

    @contextmanager
    def _operation(self, *, closing=False):
        if not self._lock.acquire(blocking=False):
            raise Busy("Another logical operation is active")
        try:
            if self.io.failed:
                raise TransportError("Session aborted")
            if self.cancelled and not closing:
                raise Cancelled("Session cancelled; only closing is permitted")
            yield
        except Cancelled:
            self.cancelled = True
            raise
        except BaseException as exc:
            if isinstance(exc, SessionLimit):
                self.io.failure_reason = "session-limit"
            self.active = False
            self.io.abort()
            raise
        finally:
            self._lock.release()

    def _request(self, kind, reply, sequence=0, fragment=0, payload=REQUEST_ZERO):
        require(self.active, "Session is not open")
        return self.io.transact(Frame(kind, self.session, sequence, fragment, payload), {reply}, sequence, fragment)

    def open(self):
        with self._operation():
            require(not self.active and self.opened_uptime_ms is None, "Session cannot be reopened")
            reply = self.io.transact(Frame(Kind.OPEN, self.session), {Kind.OPENED})
            uptime, maximum = struct.unpack_from("<IH", reply.frame.payload)
            payload = reply.frame.payload
            require(maximum == MAX_OPAQUE and payload[6:9] == bytes((2, MAX_QUEUE, 4)) and
                    not any(payload[11:]), "Unexpected FLOW2 capabilities")
            # Earlier images leave both fields zero. Only the tagged format
            # reports a reset reason, including an explicit ESP_RST_UNKNOWN.
            reason, version = payload[9:11]
            require(version == 1 or (version == 0 and reason == 0), "Unknown Scout boot metadata")
            self.reset_reason = reason if version else None
            self.opened_uptime_ms, self.active = uptime, True
            self.opened_reply = reply
            return reply

    def _clock(self):
        reply = self._request(Kind.CLOCK, Kind.TIME)
        uptime, queued, flags = self._status_fields(reply, counters=True)
        return ClockSample(uptime, reply.sent_at, reply.received_at, queued, flags)

    def _status_fields(self, reply, *, counters=False):
        uptime, queued, flags = struct.unpack_from("<IBB", reply.frame.payload)
        require(queued <= MAX_QUEUE and flags & ~3 == 0 and
                not any(reply.frame.payload[18 if counters else 6:]), "Invalid clock or queue status")
        require(self.opened_uptime_ms is not None and
                ((uptime - self.opened_uptime_ms) & 0xffffffff) < 0x80000000,
                "Clock status belongs to an ambiguous device epoch")
        return uptime, queued, flags

    def clock(self):
        with self._operation():
            return self._clock()

    def status(self):
        status = self.status_details()
        return status["capacity_refusals"], status["queued"], status["flags"]

    def status_details(self):
        """Explicit worker query; counters span this MCU runtime, not only a lease."""
        with self._operation():
            reply = self._request(Kind.STATUS, Kind.STATS)
            uptime, queued, flags = self._status_fields(reply, counters=True)
            refused, abandoned, invalid = struct.unpack_from("<III", reply.frame.payload, 6)
            # This is a capacity refusal, not evidence that the producer dropped
            # the record: the firmware adapter must retain or count it upstream.
            return {"uptime_ms": uptime, "reset_reason": self.reset_reason,
                    "queued": queued, "flags": flags, "capacity_refusals": refused,
                    "abandoned": abandoned, "invalid": invalid, "counter_scope": "device_runtime"}

    @staticmethod
    def _cancelled(cancel):
        if cancel is not None and cancel.is_set():
            raise Cancelled("Operation cancelled at a completed response boundary")

    def read_record(self, cancel=None):
        with self._operation():
            self._cancelled(cancel)
            require(self.active, "Session is not open")
            if self.record_sequence > 65535:
                raise SessionLimit("Record sequence exhausted; renew externally")
            first, self._prefetched = self._prefetched, None
            if first is None:
                first = self.io.transact(Frame(Kind.POLL, self.session), {Kind.DATA, Kind.EMPTY},
                                         sequence={Kind.DATA: self.record_sequence, Kind.EMPTY: 0}, fragment=0)
            if first.frame.kind == Kind.EMPTY:
                self._status_fields(first)
                return None
            require(first.frame.sequence == self.record_sequence and first.frame.fragment == 0,
                    "Invalid prefetched record sequence")
            size, uptime, served, native_uncertainty = struct.unpack_from("<HIII", first.frame.payload)
            require(1 <= size <= MAX_ENCODED, "Invalid record envelope length")
            require(((uptime - self.opened_uptime_ms) & 0xffffffff) < 0x80000000 and
                    ((served - uptime) & 0xffffffff) < 0x80000000 and
                    ((served - self.opened_uptime_ms) & 0xffffffff) < 0x80000000,
                    "Ambiguous or pre-session record time")
            envelope = bytearray(first.frame.payload)
            replies = [first]
            fragments = (size + 14 + PAYLOAD_BYTES - 1) // PAYLOAD_BYTES
            for fragment in range(1, fragments):
                self._cancelled(cancel)
                reply = self._request(Kind.POLL, Kind.DATA, self.record_sequence, fragment)
                replies.append(reply)
                envelope.extend(reply.frame.payload)
            length = size + 14
            require(not any(envelope[length:]), "Nonzero record tail padding")
            envelope = bytes(envelope[:length])
            opaque = decode_record(envelope[14:])
            self._cancelled(cancel)
            ack = self.io.transact(Frame(Kind.ACK, self.session, self.record_sequence, fragments - 1,
                                        struct.pack("<H", crc16(envelope)) + bytes(4)), {Kind.DATA, Kind.EMPTY},
                                   sequence={Kind.DATA: self.record_sequence + 1, Kind.EMPTY: 0}, fragment=0)
            if ack.frame.kind == Kind.EMPTY:
                self._status_fields(ack)
            else:
                # Its first-served timestamp belongs to THIS transaction. Never
                # replace this interval with a later read_record() call's time.
                self._prefetched = ack
            self._cancelled(cancel)
            sample = ClockSample(served, first.sent_at, first.received_at, 0, 0)
            interval = serialization_interval(uptime, sample)
            received = replies[-1].received_at
            ages = None if interval is None else (max(0.0, received - interval[1]), max(0.0, received - interval[0]))
            record = Record(opaque, self.record_sequence, uptime, first.sent_at, received,
                            ack.received_at, tuple(replies + [ack]), sample, interval, ages,
                            first_served_uptime_ms=served, first_reply_at=first.received_at,
                            native_uncertainty_ms=native_uncertainty)
            self.record_sequence += 1
            return record

    def send_command(self, line, cancel=None):
        # Validate before any physical write; a rejected local command need not
        # poison an otherwise synchronized transport session.
        validate_command(line)
        with self._operation():
            require(self.active, "Command session unavailable")
            if self.command_sequence > 65535:
                raise SessionLimit("Command sequence exhausted; renew externally")
            envelope = struct.pack("<HHH", len(line), crc16(line), 0) + line
            replies = []
            for offset in range(0, len(envelope), COMMAND_BYTES):
                self._cancelled(cancel)
                last = offset + COMMAND_BYTES >= len(envelope)
                reply = self._request(Kind.COMMAND, Kind.COMMAND_ACCEPTED if last else Kind.COMMAND_ACK,
                                      self.command_sequence, offset // COMMAND_BYTES,
                                      envelope[offset:offset + COMMAND_BYTES].ljust(COMMAND_BYTES, b"\0"))
                require(reply.frame.payload == ZERO, "Invalid command ACK payload")
                replies.append(reply)
            self.command_sequence += 1
            return tuple(replies)

    def close(self):
        with self._operation(closing=True):
            require(self.active, "Session is not open")
            self.io.transact(Frame(Kind.CLOSE, self.session), set(), no_reply=True)
            self.active = False
            self._prefetched = None
