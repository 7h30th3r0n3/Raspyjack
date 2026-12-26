"""Negotiated obsclock1 evidence, independent of channel ownership receipts.

Every O record carries its own source interval and session. T probes correlate
that source clock with a complete host request/response interval. No transport
arrival, native age, hub clock or BLE callback is promoted to RF observation
time. The explicit 10,000 ppm clock-rate assumption widens both interval edges.
This is a placement policy, not authentication or a physical timing guarantee.
"""

from dataclasses import dataclass
from functools import wraps
import math
import re
import secrets
import threading


CAPABILITY = "obsclock1"
MAX_LINE = 240
RATE = .01
MAX_ROUNDTRIP = .5
MAX_ANCHOR_AGE = 5.0
MAX_OBSERVATION_AGE = 15.0
MAX_UNCERTAINTY = 1.0
PROBE_INTERVAL = 2.0
PROBE_SPACING = .25
_HEX = re.compile(r"[0-9a-f]+\Z")


def hex_field(value, width, nonzero=False):
    return type(value) is str and len(value) == width and _HEX.fullmatch(value) is not None and (
        not nonzero or int(value, 16) != 0)


def new_token():
    value = secrets.token_hex(8)
    return value if int(value, 16) else "0000000000000001"


def timed_fields(fields):
    """Strict atomic Wi-Fi envelope. The unchanged W parser validates its body."""
    return isinstance(fields, (list, tuple)) and len(fields) == 18 and fields[:2] == ["O", "1"] and \
        hex_field(fields[2], 16, True) and hex_field(fields[3], 8, True) and \
        all(hex_field(value, 8) for value in fields[4:6]) and \
        fields[6] == "W" and sum(len(value) + 1 for value in fields) + 4 <= MAX_LINE


def clock_fields(fields):
    return isinstance(fields, (list, tuple)) and len(fields) == 6 and fields[:2] == ["T", "1"] and \
        all(hex_field(value, 16, True) for value in fields[2:4]) and \
        hex_field(fields[4], 8, True) and hex_field(fields[5], 8)


def _delta(value, reference):
    delta = (value - reference) & 0xffffffff
    return delta if delta < 0x80000000 else delta - 0x100000000


def _low(milliseconds):
    return milliseconds / 1000 / (1 - RATE if milliseconds < 0 else 1 + RATE)


def _high(milliseconds):
    return milliseconds / 1000 / (1 + RATE if milliseconds < 0 else 1 - RATE)


@dataclass(frozen=True)
class Anchor:
    boot: str
    uptime: int
    sent: float
    received: float


def _locked(method):
    @wraps(method)
    def call(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)
    return call


class SourceClock:
    """One identified source, one recording epoch, one outstanding clock token.

    The enclosing link fairly schedules at most four probes per second across
    itself and all leaves, with one outstanding request globally. Each source
    ordinarily refreshes every two seconds. Five-second anchor expiry allows
    that bounded schedule; all elapsed drift still counts toward the unchanged
    one-second placement uncertainty ceiling. A delayed source stays unplaced.
    """

    def __init__(self, token_factory=new_token):
        self._lock = threading.RLock()
        self.token_factory = token_factory
        self.epoch = None
        self.identity = None
        self.session = None
        self.started = None
        self.pending = None
        self.anchor = None
        self.first = None
        self.confirmed = False
        self.next_probe = 0.0

    @_locked
    def reset(self, epoch=None, started=None, identity=None):
        self.epoch, self.started, self.identity = epoch, started, identity
        self.session = self.token_factory() if epoch is not None else None
        self.pending = self.anchor = self.first = None
        self.confirmed = False
        self.next_probe = 0.0

    @_locked
    def expire(self, now):
        if self.pending is not None and now - self.pending[2] > MAX_ROUNDTRIP:
            self.pending = None

    @_locked
    def request(self, now):
        self.expire(now)
        if self.session is None or self.pending is not None or now < self.next_probe:
            return None
        token = self.token_factory()
        # Queue time is a conservative lower bound, replaced just before write.
        self.pending = (self.session, token, now, False)
        self.next_probe = now + PROBE_INTERVAL
        return self.session, token

    @_locked
    def sent(self, session, token, now):
        if self.pending is not None and self.pending[:2] == (session, token):
            self.pending = (session, token, now, True)

    @_locked
    def receive(self, fields, now):
        if not clock_fields(fields) or self.pending is None or fields[2:4] != list(self.pending[:2]):
            return False
        _, _, sent, written = self.pending
        self.pending = None
        if not written or not all(math.isfinite(value) for value in (sent, now)) or \
                not 0 <= now - sent <= MAX_ROUNDTRIP:
            return False
        current = Anchor(fields[4], int(fields[5], 16), sent, now)
        previous = self.anchor
        if previous is not None:
            elapsed = (current.uptime - previous.uptime) & 0xffffffff
            low, high = _low(max(0, elapsed - 1)), _high(elapsed + 1)
            if current.boot != previous.boot or elapsed >= 0x80000000 or \
                    current.sent < previous.received or high < current.sent - previous.received or \
                    low > current.received - previous.sent:
                # A reset or inconsistent clock retires the session as well as
                # its anchors. Queued old O/T can never revive this incarnation.
                self.reset(self.epoch, self.started, self.identity)
                return False
            self.confirmed = True
        self.anchor = current
        if self.first is None:
            self.first = current
        return True

    @_locked
    def observation(self, fields, now):
        """None rejects stale association; unknown preserves an unplaced record."""
        if not timed_fields(fields) or self.session is None or fields[2] != self.session:
            return None
        unknown = {"position_unknown": True, "observation_timing": CAPABILITY}
        anchor = self.anchor
        if anchor is None or not self.confirmed or fields[3] != anchor.boot or \
                not math.isfinite(now) or not 0 <= now - anchor.received <= MAX_ANCHOR_AGE:
            return unknown
        earliest, latest = (int(value, 16) for value in fields[4:6])
        width = (latest - earliest) & 0xffffffff
        since_session = (earliest - self.first.uptime) & 0xffffffff
        if width >= 0x80000000 or since_session >= 0x80000000:
            return None
        first, last = _delta(earliest, anchor.uptime), _delta(latest, anchor.uptime)
        if last - first != width:
            return None
        # Both independently quantized millisecond stamps have up to one ms
        # difference error. Source phase padding, if any, is preserved too.
        oldest = anchor.sent + _low(first - 1)
        newest = anchor.received + _high(last + 1)
        if newest > now + .001 or now - oldest > MAX_OBSERVATION_AGE or oldest < 0 or \
                self.started is None or oldest < self.started:
            return None
        if not 0 <= newest - oldest <= MAX_UNCERTAINTY:
            return unknown
        return {"position_unknown": False, "observation_timing": CAPABILITY,
                "observation_oldest_monotonic": oldest, "observation_latest_monotonic": newest,
                "observation_uncertainty_ms": math.ceil((newest - oldest) * 1000)}


def companion_fields(line):
    """Add only the two negotiated records to Companion; leave FLOW2 unchanged."""
    from quartermaster.nodes.scout_poll import ProtocolError
    from quartermaster.nodes.scout_port import Unplaceable, native_fields
    try:
        return native_fields(line)
    except Unplaceable:
        pass
    if type(line) is not bytes or not 6 <= len(line) <= MAX_LINE:
        raise ProtocolError("Invalid timing record size")
    match = re.fullmatch(rb"@([\x20-\x29\x2b-\x7e]+)\*([0-9A-F]{2})\n", line)
    if match is None:
        raise ProtocolError("Invalid timing record framing")
    body, checksum = match.groups()
    check = 0
    for byte in body:
        check ^= byte
    if check != int(checksum, 16):
        raise ProtocolError("Invalid timing record checksum")
    parts = body.decode("ascii").split(",")
    offset, source = 0, None
    if parts[0] == "R":
        if len(parts) < 4 or not hex_field(parts[1], 12) or not parts[2].startswith("@"):
            raise ProtocolError("Invalid timing relay wrapper")
        source, offset = parts[1], 2
    scoped = parts[offset:]
    scoped[0] = scoped[0].removeprefix("@")
    if not (clock_fields(scoped) or timed_fields(scoped)):
        raise ProtocolError("Invalid timing record")
    return [part.encode("ascii") for part in parts], scoped[0].encode("ascii"), offset, source


def companion_command(line):
    """CLOCK is opt-in on Companion, never added to FLOW2's allowlist."""
    from quartermaster.nodes.scout_poll import ProtocolError, validate_command
    try:
        return validate_command(line)
    except ProtocolError:
        pass
    if type(line) is not bytes or not 6 <= len(line) <= MAX_LINE:
        raise ProtocolError("Invalid timing command size")
    match = re.fullmatch(rb"#((?:TO,[0-9a-f]{12},)?CLOCK,[0-9a-f]{16},[0-9a-f]{16})\*([0-9A-F]{2})\n", line)
    if match is None:
        raise ProtocolError("Invalid timing command")
    body, checksum = match.groups()
    check = 0
    for byte in body:
        check ^= byte
    if check != int(checksum, 16) or any(int(value, 16) == 0 for value in body.split(b",")[-2:]):
        raise ProtocolError("Invalid timing command checksum or token")
    return line
