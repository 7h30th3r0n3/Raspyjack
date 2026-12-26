"""Explicit experimental Scout GPIO connection, separate from factory status.

Nothing is opened at import or construction. The application must supply an
accepted firmware profile and request a connection on a worker. Existing GPIO,
GPS, display, clock and power configuration is checked, never changed here.
"""

from dataclasses import dataclass, replace
import errno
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
from quartermaster.nodes.scout_poll import Cancelled, Client, ClockCheckTimeout, Exchange, TransportError, WriteTimeout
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
# Clock queries run before a physical frame, including between retained DATA
# and command fragments. FLOW2 keeps those fragments for its 30-second idle
# lease. A short, separately bounded host-only retry must never replay a frame
# or extend the request's serial deadline. Each query still needs a fresh result.
CLOCK_ATTEMPTS = 6
CLOCK_CHECK_SECONDS = 3.0
WRITE_READY_WAITS = 8
_last_sessions = weakref.WeakKeyDictionary()


class ConnectionCancelled(TransportError):
    """An explicit host-side cancellation, without claiming a transport fault."""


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
    # Explicit application-owned image variants, never loaded from preferences.
    # An established connection is pinned to the one image it actually verified.
    compatible_firmware: tuple = ()

    def image_capabilities(self, firmware):
        if type(self.compatible_firmware) is not tuple or len(self.compatible_firmware) > 2:
            return None
        images = ((self.firmware, self.capabilities),) + self.compatible_firmware
        found = {}
        for item in images:
            if type(item) is not tuple or len(item) != 2:
                return None
            version, caps = item
            if not isinstance(version, str) or re.fullmatch(r"[0-9A-Za-z.-]{1,64}", version) is None or \
                    version in found or not isinstance(caps, (tuple, frozenset)) or not 1 <= len(caps) <= 16 or \
                    any(not isinstance(cap, str) or re.fullmatch(r"[a-z0-9-]{1,32}", cap) is None for cap in caps) or \
                    "gpio-flow2" not in caps:
                return None
            found[version] = frozenset(caps)
        return found.get(firmware) if isinstance(firmware, str) else None

    def identity_bound(self):
        value = self.expected_factory_id
        return value is None or type(value) is str and re.fullmatch(r"[0-9a-f]{12}", value) is not None and \
            value not in ("000000000000", "ffffffffffff")

    def matches(self, hello):
        return self.identity_bound() and isinstance(hello, dict) and hello.get("protocol") == "1" and \
            (self.expected_factory_id is None or hello.get("id") == self.expected_factory_id) and \
            self.image_capabilities(hello.get("firmware")) is not None and \
            (hello.get("chip"), hello.get("flash_mb"), hello.get("psram_mb"), hello.get("board")) == \
            ("1.2", 4, 0, "scout-c5") and \
            set(hello.get("capabilities", ())) == self.image_capabilities(hello.get("firmware")) and \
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


def _write_request(serial, data, timeout, clock, pause=time.sleep, *, fd=None):
    """Pace short bursts on the CardputerZero firmware UART.

    The physical descriptor was verified nonblocking when opened. A complete
    write needs no readiness wait or serial reconfiguration. Only EAGAIN means
    that no bytes were accepted and permits a bounded wait before another try.
    Partial writes, other errors and late completions remain terminal.
    """
    began = clock()
    deadline = began + timeout
    sent = 0
    accepted, waits, write_elapsed, before_write = 0, 0, 0.0, 0.0

    def failure(reason, error=TransportError):
        # Fixed text and bounded numbers only: never log request bytes,
        # session IDs, descriptor numbers or arbitrary returned values.
        def ms(value):
            return round(min(999.999, max(0.0, value)) * 1000)

        count_text = "unknown" if accepted is None else str(accepted)
        return error("%s (burst=%d, confirmed_prior_bytes=%d, current_accepted_bytes=%s, "
                     "elapsed_ms=%d, write_ms=%d, remaining_before_write_ms=%d, ready_waits=%d)" %
                     (reason, min(999, sent // 4 + 1), min(999999, sent), count_text,
                      ms(clock() - began), ms(write_elapsed), ms(before_write), waits))

    while sent < len(data):
        part = data[sent:sent + 4]
        accepted, waits, write_elapsed, before_write = 0, 0, 0.0, 0.0
        while True:
            remaining = deadline - clock()
            if remaining <= 0:
                raise failure("Scout request timed out before write", WriteTimeout)
            if fd is None and remaining != serial.write_timeout:
                # Injected serial-like ports retain their timed-write contract.
                # The setter may itself take time; do not write after it expires.
                serial.write_timeout = remaining
            started = clock()
            before_write = deadline - started
            if before_write <= 0:
                raise failure("Scout request timed out before write", WriteTimeout)
            accepted = None
            try:
                count = os.write(fd, part) if fd is not None else serial.write(part)
            except Exception as exc:
                write_elapsed += max(0.0, clock() - started)
                if fd is not None and isinstance(exc, OSError) and exc.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
                    accepted = 0  # POSIX EAGAIN did not accept any of this burst.
                    if waits >= WRITE_READY_WAITS:
                        raise failure("Scout write readiness retry limit reached") from exc
                    remaining = deadline - clock()
                    if remaining <= 0:
                        raise failure("Scout request timed out waiting to write", WriteTimeout) from exc
                    waits += 1
                    try:
                        ready = select.select([], [fd], [], remaining)[1]
                    except Exception as wait_error:
                        raise failure("Scout write readiness wait interrupted") from wait_error
                    if not ready:
                        raise failure("Scout request timed out waiting to write", WriteTimeout) from exc
                    continue
                if fd is None:
                    from serial import SerialTimeoutException
                    if isinstance(exc, SerialTimeoutException):
                        raise failure("Scout serial write timed out; no retry is safe", WriteTimeout) from exc
                raise failure("Scout request write interrupted; no retry is safe") from exc
            write_elapsed += max(0.0, clock() - started)
            if type(count) is int and 0 <= count <= len(part):
                accepted = count  # Kernel acceptance, not proof of MCU receipt.
            if type(count) is not int or count != len(part):
                raise failure("Incomplete Scout request burst")
            if deadline - clock() <= 0:
                raise failure("Scout request timed out during write", WriteTimeout)
            break
        sent += count
        if sent < len(data):
            pause(min(.001, max(0.0, deadline - clock())))
    return sent


def _check_clock(environment, remaining, cancelled, pause, monotonic=time.monotonic):
    """Retry only a timed-out host query, before any UART request is sent."""
    previous = None

    def now():
        nonlocal previous
        value = monotonic()
        if type(value) not in (int, float) or not math.isfinite(value) or \
                previous is not None and value < previous:
            raise TransportError("Invalid Scout clock-check timer")
        previous = value
        return value

    deadline = now() + CLOCK_CHECK_SECONDS

    def budget():
        if cancelled():
            raise ConnectionCancelled("Scout connection was cancelled")
        available = remaining()
        started = now()
        left = min(available, deadline - started)
        if left <= 0:
            raise ClockCheckTimeout("Scout core clock check timed out before serial request")
        return started, left

    for attempt in range(CLOCK_ATTEMPTS):
        started, left = budget()
        query_timeout = min(.4, left)
        try:
            environment.clock(query_timeout)
            if cancelled():
                raise ConnectionCancelled("Scout connection was cancelled")
            # A successful subprocess may return late after host scheduling
            # stalls. Its older sample is not permission to transmit now.
            if now() > started + query_timeout:
                raise subprocess.TimeoutExpired("Scout core clock check", query_timeout)
            budget()
            return attempt > 0
        except (ClockCheckTimeout, ConnectionCancelled):
            raise
        except subprocess.TimeoutExpired as exc:
            if attempt == CLOCK_ATTEMPTS - 1:
                raise ClockCheckTimeout("Scout core clock check timed out before serial request") from exc
            _, left = budget()
            pause(min(.05 * 2 ** attempt, .25, left))
        except Exception as exc:
            raise OSError("Scout core clock verification failed before serial request") from exc


def _recover_idle(read, guard, clock, pause, cancelled, *, on_wait=None):
    """Let an abandoned lease expire without acknowledging or retrying its traffic."""
    start = previous = clock()
    if type(start) not in (int, float) or not math.isfinite(start):
        raise TransportError("Invalid Scout recovery clock")
    deadline, last_data, drained = start + RECOVERY_SECONDS, None, 0
    if on_wait is not None:
        on_wait(deadline)
    # The iteration bound also protects against a broken injected/frozen clock.
    for _ in range(800):
        if cancelled():
            raise ConnectionCancelled("Scout connection was cancelled")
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
        self._progress = ("preparing", None)

    def progress_snapshot(self):
        """Read worker progress without opening a port or querying the host."""
        phase, deadline = self._progress
        remaining = None
        if phase == "waiting":
            now = self.monotonic()
            if type(now) in (int, float) and math.isfinite(now) and now >= deadline - RECOVERY_SECONDS:
                remaining = max(0, math.ceil(deadline - now))
        return {"phase": phase, "remaining_seconds": remaining}

    def _waiting(self, deadline):
        self._progress = ("waiting", deadline)

    def available(self):
        return self.cardputer and self.enabled and isinstance(self.profile, FirmwareProfile) and \
            self.profile.accepted is True and self.profile.image_capabilities(self.profile.firmware) is not None and \
            self.profile.identity_bound() and \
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
        self._progress = ("preparing", None)
        self.error = ""
        if not self.available():
            raise ValueError("Scout experimental transport is not enabled and accepted")
        if self.cancelled():
            self._progress = ("cancelled", None)
            self.error = "Scout connection was cancelled"
            raise ConnectionCancelled(self.error)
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
                raise ConnectionCancelled("Scout connection was cancelled")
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
                raise ConnectionCancelled("Scout connection was cancelled")
            if self.monotonic() - last_guard >= 2:
                unchanged()
                # A slow vcgencmd process is not evidence of changed routing.
                # Retrying this read-only host query cannot repeat node work.
                retried = _check_clock(environment, lambda: .4, cancelled, self.pause, self.monotonic)
                if retried:
                    unchanged()
                last_guard = self.monotonic()
            if cancelled():
                raise ConnectionCancelled("Scout connection was cancelled")

        def write(data, timeout):
            return _write_request(serial, data, timeout, self.monotonic, fd=fd)

        def read(size, timeout):
            # Keep a silent read's wait capped at 500 ms. The separate one-second
            # POLL/ACK/STATUS budget tolerates host wakeup stalls or split bursts;
            # it never retries an empty read or starts another physical request.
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
            _check_clock(environment, remaining, self.cancelled, self.pause, self.monotonic)
            serial = environment.open()
            environment.verify_open(serial, before)
            after = environment.snapshot()
            scout_gpio._validate(after)
            if after != before:
                raise ValueError("Scout GPIO environment changed")
            _check_clock(environment, remaining, self.cancelled, self.pause, self.monotonic)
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
                _recover_idle(read, recovery_guard, self.monotonic, self.pause, self.cancelled, on_wait=self._waiting)
            self._progress = ("verifying", None)
            if read(1, 0):
                needs_recovery = True
                raise ValueError("Scout GPIO has stale data; no command sent")
            client = self.client_factory(Exchange(write, read, self.monotonic, timeout=.5, reply_timeout=1.0,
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
                    expected = self.profile.image_capabilities(fields[3].decode("ascii")) if len(fields) == 12 else None
                    if len(fields) != 12 or fields[1] != b"1" or expected is None or \
                            fields[4:8] != [b"1.2", b"4", b"0", b"scout-c5"] or \
                            set(fields[8].decode("ascii").split("+")) != expected or \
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
                    port.profile = replace(self.profile, firmware=hello[3].decode("ascii"),
                        capabilities=self.profile.image_capabilities(hello[3].decode("ascii")), compatible_firmware=())
                    port.verify_hello = port.profile.matches
                    if self.recovery:
                        if self.leases.port_mark(scout_gpio.PORT) != RECOVERY_MARK:
                            raise ValueError("Scout recovery ownership changed")
                        self.leases.mark_port(scout_gpio.PORT, None)
                        needs_recovery = False
                    self.error = ""
                    self._progress = ("connected", None)
                    return port
            raise ValueError("Scout identity did not complete")
        except Exception as exc:
            self.error = ("C5 recovery failed. Save and quit, then switch the Cardputer fully off before reseating."
                          if self.recovery else "Scout experimental connection failed; existing radios are unchanged")
            self._progress = ("failed", None)
            try:
                if port is not None:
                    port.close()
                else:
                    if client is not None and client.active and not client.io.failed:
                        try:
                            client.close()
                        except Exception:
                            pass
                    release()
            except Exception:
                faults.note("Scout GPIO transport")
                raise
            # Whole-record reads retain the typed cancellation as their direct
            # cause; unrelated failures must not become cancellation merely
            # because the user's stop flag was set at the same time.
            cancellation = exc if isinstance(exc, (ConnectionCancelled, Cancelled)) else None
            if cancellation is None and isinstance(exc, OSError) and \
                    isinstance(exc.__cause__, (ConnectionCancelled, Cancelled)):
                cancellation = exc.__cause__
            # Boundary cancellation can still expose a failed CLOSE. Preserve
            # that real fault; only a host guard cancellation itself may have
            # terminally marked the exchange without a physical failure.
            if client is not None and client.io.failed:
                if not isinstance(cancellation, ConnectionCancelled) or client.io.failure_reason != "host-check":
                    cancellation = None
            if cancellation is not None:
                self.error = "Scout connection was cancelled"
                self._progress = ("cancelled", None)
            else:
                faults.note("Scout GPIO transport")
            raise
