"""Explicit experimental Scout GPIO connection, separate from factory status.

Nothing is opened at import or construction. The application must supply an
accepted firmware profile and request a connection on a worker. Existing GPIO,
GPS, display, clock and power configuration is checked, never changed here.
"""

from dataclasses import dataclass
import math
import os
import platform
import re
import secrets
import select
import subprocess
import time
import weakref

from quartermaster.nodes import scout_gpio
from quartermaster.nodes.scout_poll import Client, ClockCheckTimeout, Exchange, TransportError, WriteTimeout
from quartermaster.nodes.scout_port import AgePolicy, NodePort, native_fields
from quartermaster.radio import planner
from quartermaster.system import faults, hardware


TRANSPORT = "scout-gpio-poll-v2"
KERNEL = "6.18.39+rpt-rpi-v8"
RECOVERY_MARK = "scout-recovery"
# The reviewed FLOW2 firmware expires its lease after 30 seconds without a
# request. Allow scheduling/release time before any new-session request.
RECOVERY_SECONDS = 32.0
RECOVERY_BYTES = 256
CLOCK_ATTEMPTS = 3
_last_sessions = weakref.WeakKeyDictionary()


@dataclass(frozen=True)
class FirmwareProfile:
    firmware: str
    # Acceptance is supplied only after the exact experimental image/transport
    # has passed review. A saved generic node entry cannot grant this approval.
    accepted: bool = False
    capabilities: frozenset = frozenset(("wifi24", "wifi5", "ble", "espnow", "gpio-flow2"))
    kernel: str = KERNEL
    clock_rate_error_ppm: float | None = None
    allow_historical_placement: bool = False
    expected_factory_id: str | None = None
    baudrate: int = 115200

    def identity_bound(self):
        value = self.expected_factory_id
        return value is None or type(value) is str and re.fullmatch(r"[0-9a-f]{12}", value) is not None and \
            value not in ("000000000000", "ffffffffffff")

    def matches(self, hello):
        return self.identity_bound() and hello is not None and hello.get("protocol") == "1" and \
            (self.expected_factory_id is None or hello.get("id") == self.expected_factory_id) and \
            hello.get("firmware") == self.firmware and \
            (hello.get("chip"), hello.get("flash_mb"), hello.get("psram_mb"), hello.get("board")) == \
            ("1.2", 4, 0, "scout-c5") and set(hello.get("capabilities", ())) == set(self.capabilities) and \
            hello.get("country") in planner.COUNTRIES and hello.get("state") in ("idle", "run")


def _command(name):
    value = 0
    for byte in name:
        value ^= byte
    return b"#" + name + b"*%02X\n" % value


def _read_ready(fd, size, timeout):
    """Read one available TTY burst with fixed raw settings, including surplus checks."""
    if not select.select([fd], [], [], timeout)[0]:
        return b""
    # pyserial opens this Linux descriptor nonblocking. A readiness race
    # cannot extend the exchange deadline. Never ignore a hangup as silence.
    data = os.read(fd, size)
    if not data:
        raise TransportError("Scout UART closed while reading")
    return data


def _write_request(serial, data, timeout, clock, pause=time.sleep):
    """Pace short bursts on the CardputerZero firmware UART.

    Keep the entire frame under its original deadline. A partial write
    ends this exchange immediately, without sending the remaining bytes.
    """
    deadline = clock() + timeout
    sent = 0
    while sent < len(data):
        remaining = deadline - clock()
        if remaining <= 0:
            raise WriteTimeout("Scout request timed out during write")
        if remaining != serial.write_timeout:
            serial.write_timeout = remaining
        part = data[sent:sent + 4]
        try:
            count = serial.write(part)
        except Exception as exc:
            from serial import SerialTimeoutException
            if isinstance(exc, SerialTimeoutException):
                raise WriteTimeout("Scout serial write timed out; no retry is safe") from exc
            raise
        if type(count) is not int or count != len(part):
            raise TransportError("Incomplete Scout request burst")
        sent += count
        remaining = deadline - clock()
        if remaining <= 0:
            raise WriteTimeout("Scout request timed out during write")
        if sent < len(data):
            pause(min(.001, remaining))
    return sent


def _check_clock(environment, remaining, cancelled, pause):
    """Retry only a timed-out host query, before any UART request is sent."""
    for attempt in range(CLOCK_ATTEMPTS):
        if cancelled():
            raise TransportError("Scout connection was cancelled")
        try:
            environment.clock(min(.4, remaining()))
            if cancelled():
                raise TransportError("Scout connection was cancelled")
            return attempt > 0
        except subprocess.TimeoutExpired as exc:
            if attempt == CLOCK_ATTEMPTS - 1:
                raise ClockCheckTimeout("Scout core clock check timed out before serial request") from exc
            pause(.05)
        except Exception as exc:
            raise OSError("Scout core clock verification failed before serial request") from exc


def _recover_idle(read, guard, clock, pause, cancelled):
    """Let an abandoned lease expire without acknowledging or retrying its traffic."""
    start = previous = clock()
    if type(start) not in (int, float) or not math.isfinite(start):
        raise TransportError("Invalid Scout recovery clock")
    deadline, last_data, drained = start + RECOVERY_SECONDS, None, 0
    # The iteration bound also protects against a broken injected/frozen clock.
    for _ in range(800):
        if cancelled():
            raise ValueError("Scout recovery was cancelled")
        now = clock()
        if type(now) not in (int, float) or not math.isfinite(now) or now < previous:
            raise TransportError("Invalid Scout recovery clock")
        guard()
        data = read(32, 0)
        if type(data) is not bytes or len(data) > 32:
            raise TransportError("Invalid Scout recovery input")
        now = clock()
        if type(now) not in (int, float) or not math.isfinite(now) or now < previous:
            raise TransportError("Invalid Scout recovery clock")
        previous = now
        if data:
            drained += len(data)
            last_data = now
            if drained > RECOVERY_BYTES:
                raise TransportError("Scout recovery input did not become quiet")
        if now >= deadline:
            if data or last_data is not None and now - last_data < 1:
                raise TransportError("Scout recovery input is still active")
            return
        pause(min(.05, deadline - now))
    raise TransportError("Scout recovery clock did not advance")


class ScoutConnector:
    """Guarded connection factory for NodeManager.connect_scout().

    There is deliberately no accepted default profile. `enabled` is explicit
    session opt-in, independent of the saved role or ordinary node discovery.
    A terminal/ambiguous transfer marks the port for recovery. Explicit recovery
    waits out the firmware lease, then verifies a fresh session and identity.
    It never retries the ambiguous transaction or automatically clears the mark.
    """

    def __init__(self, *, cardputer=False, enabled=False, profile=None, environment=None,
                 leases=hardware, monotonic=time.monotonic, kernel=platform.release,
                 client_factory=Client, nonce=lambda: secrets.randbelow(0xffffffff) + 1, cancelled=None,
                 scan_band="5", rails=None, recovery=False, pause=time.sleep):
        self.cardputer, self.enabled = cardputer is True, enabled is True
        self.profile, self.environment = profile, environment
        self.leases, self.monotonic, self.kernel = leases, monotonic, kernel
        self.client_factory, self.nonce = client_factory, nonce
        self.cancelled = cancelled or (lambda: False)
        self.scan_band = scan_band if scan_band in ("2.4", "5", "all") else "5"
        self.error = ""
        self.rails = rails
        self.recovery, self.pause = recovery is True, pause

    def available(self):
        return self.cardputer and self.enabled and isinstance(self.profile, FirmwareProfile) and \
            self.profile.accepted is True and re.fullmatch(r"[0-9A-Za-z.-]{1,64}", self.profile.firmware) is not None and \
            "gpio-flow2" in self.profile.capabilities and self.profile.identity_bound() and \
            type(self.profile.baudrate) is int and self.profile.baudrate in (38400, 115200)

    def _fresh_session(self):
        # The lease registry identifies this process's single Scout port. Keep
        # no device identifiers, and never reuse its last attempted session.
        previous = _last_sessions.get(self.leases)
        for _ in range(3):
            session = self.nonce()
            if type(session) is int and 0 < session <= 0xffffffff and session != previous:
                _last_sessions[self.leases] = session
                return session
        raise ValueError("Scout connection requires a fresh session")

    def open(self):
        """Open and verify a native managed node. Returns an owned whole-record port."""
        if not self.available():
            raise ValueError("Scout experimental transport is not enabled and accepted")
        if self.cancelled():
            raise ValueError("Scout connection was cancelled")
        if self.kernel() != self.profile.kernel:
            raise ValueError("Scout experimental host kernel is not verified")
        policy = AgePolicy(rate_error_ppm=self.profile.clock_rate_error_ppm,
                           allow_historical_placement=self.profile.allow_historical_placement)
        policy.validate()
        environment = self.environment or scout_gpio._Environment(baudrate=self.profile.baudrate)
        if getattr(environment, "baudrate", self.profile.baudrate) != self.profile.baudrate:
            raise ValueError("Scout UART speed does not match the selected firmware profile")
        owner, held, serial, client, port = object(), False, None, None, None
        began = self.monotonic()
        deadline = began + 25 + (RECOVERY_SECONDS if self.recovery else 0)
        last_guard = began
        closed = power_held = False
        needs_recovery = self.recovery

        def remaining():
            if self.cancelled():
                raise ValueError("Scout connection was cancelled")
            left = deadline - self.monotonic()
            if left <= 0:
                raise TransportError("Scout identity timed out")
            return min(left, .5)

        def release():
            nonlocal closed
            if closed:
                return
            closed = True
            try:
                if held and (needs_recovery or client is not None and client.io.failed):
                    self.leases.mark_port(scout_gpio.PORT, RECOVERY_MARK)
                if serial is not None:
                    serial.close()
            finally:
                try:
                    if power_held:
                        self.rails.restore(owner)
                finally:
                    if held:
                        self.leases.let_go_port(scout_gpio.PORT, owner)

        def unchanged():
            try:
                environment.verify_open(serial, before)
                current = environment.snapshot()
                scout_gpio._validate(current)
                if current != before:
                    raise OSError("Scout GPIO environment changed")
            except Exception as exc:
                raise OSError("Scout GPIO environment changed") from exc

        def guard():
            nonlocal last_guard
            # A clean cancellation may still send the protocol's silent CLOSE
            # at a consumed frame boundary. It may not begin any other work.
            closing = client is not None and client.io._kind == "CLOSE"
            cancelled = lambda: not closing and self.cancelled()
            if cancelled():
                raise TransportError("Scout connection was cancelled")
            if self.monotonic() - last_guard >= 2:
                unchanged()
                # A slow vcgencmd process is not evidence of changed routing.
                # Retrying this read-only host query cannot repeat node work.
                retried = _check_clock(environment, lambda: .4, cancelled, self.pause)
                if retried:
                    unchanged()
                last_guard = self.monotonic()
            if cancelled():
                raise TransportError("Scout connection was cancelled")

        def write(data, timeout):
            return _write_request(serial, data, timeout, self.monotonic)

        def read(size, timeout):
            if fd is not None:
                return _read_ready(fd, size, min(timeout, .5))
            serial.timeout = min(timeout, .5)
            first = serial.read(1)
            if not first or size == 1:
                return first
            serial.timeout = 0
            return first + serial.read(size - 1)

        try:
            before = environment.snapshot()
            scout_gpio._validate(before)
            allowed = (RECOVERY_MARK,) if self.recovery else (None, "checked")
            if self.leases.port_mark(scout_gpio.PORT) not in allowed or \
                    not self.leases.hold_port(scout_gpio.PORT, owner):
                raise ValueError("Scout GPIO link is busy or requires recovery")
            held = True
            if self.rails is not None:
                if not self.rails.retain_on(owner, [hardware.TOP_PORT_POWER]):
                    raise ValueError("Scout power is unavailable; no serial connection opened")
                power_held = True
            _check_clock(environment, remaining, self.cancelled, self.pause)
            serial = environment.open()
            environment.verify_open(serial, before)
            after = environment.snapshot()
            scout_gpio._validate(after)
            if after != before:
                raise ValueError("Scout GPIO environment changed")
            _check_clock(environment, remaining, self.cancelled, self.pause)
            # Only the physical UART exposes a POSIX descriptor. The injected
            # in-memory port keeps the same timed read contract.
            fd = serial.fileno() if hasattr(serial, "fileno") else None
            if fd is not None and os.get_blocking(fd):
                raise ValueError("Scout UART is not nonblocking")
            if self.recovery:
                def recovery_guard():
                    guard()
                    # A timed-out write may have left bytes in the kernel's
                    # transmit queue. Never replay its suffix or assume the
                    # lease expired while those bytes could still be sent.
                    pending = serial.out_waiting
                    if type(pending) is not int or pending != 0:
                        raise TransportError("Scout UART has pending output; recovery stopped")
                _recover_idle(read, recovery_guard, self.monotonic, self.pause, self.cancelled)
            if read(1, 0):
                needs_recovery = True
                raise ValueError("Scout GPIO has stale data; no command sent")
            client = self.client_factory(Exchange(write, read, self.monotonic, timeout=.5,
                                                  before_transaction=guard), self._fresh_session())
            client.open()
            port = NodePort(client, policy, self.monotonic, on_closed=release, cancelled=self.cancelled)
            client.send_command(_command(b"HELLO"), cancel=port._stop)
            identity = hello = None
            acknowledged = False
            for _ in range(64):
                remaining()
                line, _ = port.read_node_record()
                if not line:
                    continue
                fields, kind, offset, source = native_fields(line)
                if offset or source or kind in (b"W", b"B", b"C", b"N", b"J"):
                    raise ValueError("Scout must be idle before connecting")
                if kind == b"I":
                    if len(fields) != 5 or fields[1] != b"1" or fields[4] != b"efuse6" or \
                            any(re.fullmatch(rb"[0-9a-f]{12}", item) is None or item in
                                (b"000000000000", b"ffffffffffff") for item in fields[2:4]):
                        raise ValueError("Scout identity is invalid")
                    identity = fields
                elif kind == b"H":
                    if len(fields) != 12 or fields[1] != b"1" or fields[3].decode("ascii") != self.profile.firmware or \
                            fields[4:8] != [b"1.2", b"4", b"0", b"scout-c5"] or \
                            set(fields[8].decode("ascii").split("+")) != set(self.profile.capabilities) or \
                            fields[9].decode("ascii") not in planner.COUNTRIES or not fields[10].isdigit() or \
                            fields[11] != b"idle":
                        raise ValueError("Scout experimental firmware is not verified")
                    hello = fields
                elif kind == b"A" and len(fields) == 5 and fields[2] == b"HELLO":
                    if fields[3] != b"ok":
                        raise ValueError("Scout HELLO was refused")
                    acknowledged = True
                if identity and hello and acknowledged:
                    if identity[2] != hello[2]:
                        raise ValueError("Scout identity and HELLO disagree")
                    if self.profile.expected_factory_id is not None and \
                            identity[2].decode("ascii") != self.profile.expected_factory_id:
                        raise ValueError("Scout identity does not match the backed-up board")
                    port.verified_hello = [item.decode("ascii") for item in hello]
                    port.verified_identity = [item.decode("ascii") for item in identity]
                    port.profile = self.profile
                    port.verify_hello = self.profile.matches
                    if self.recovery:
                        if self.leases.port_mark(scout_gpio.PORT) != RECOVERY_MARK:
                            raise ValueError("Scout recovery ownership changed")
                        self.leases.mark_port(scout_gpio.PORT, None)
                        needs_recovery = False
                    self.error = ""
                    return port
            raise ValueError("Scout identity did not complete")
        except Exception:
            faults.note("Scout GPIO transport")
            self.error = ("C5 recovery failed. Save and quit, then switch the Cardputer fully off before reseating."
                          if self.recovery else "Scout experimental connection failed; existing radios are unchanged")
            if port is not None:
                port.close()
            else:
                if client is not None and client.active and not client.io.failed:
                    try:
                        client.close()
                    except Exception:
                        pass
                release()
            raise
