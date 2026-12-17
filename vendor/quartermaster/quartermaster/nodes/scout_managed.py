"""Explicit experimental Scout GPIO connection, separate from factory status.

Nothing is opened at import or construction. The application must supply an
accepted firmware profile and request a connection on a worker. Existing GPIO,
GPS, display, clock and power configuration is checked, never changed here.
"""

from dataclasses import dataclass
import os
import platform
import re
import secrets
import select
import time

from quartermaster.nodes import scout_gpio
from quartermaster.nodes.scout_poll import Client, Exchange, TransportError
from quartermaster.nodes.scout_port import AgePolicy, NodePort, native_fields
from quartermaster.radio import planner
from quartermaster.system import faults, hardware


TRANSPORT = "scout-gpio-poll-v2"
KERNEL = "6.18.39+rpt-rpi-v8"
RECOVERY_MARK = "scout-recovery"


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
    limit = min(timeout, .2)
    if serial.write_timeout != limit:
        serial.write_timeout = limit
    sent = 0
    while sent < len(data):
        remaining = deadline - clock()
        if remaining <= 0:
            raise TransportError("Scout request timed out during write")
        if remaining < serial.write_timeout:
            serial.write_timeout = remaining
        part = data[sent:sent + 4]
        count = serial.write(part)
        if type(count) is not int or count != len(part):
            raise TransportError("Incomplete Scout request burst")
        sent += count
        if sent < len(data):
            pause(.001)
    return sent


class ScoutConnector:
    """Guarded connection factory for NodeManager.connect_scout().

    There is deliberately no accepted default profile. `enabled` is explicit
    session opt-in, independent of the saved role or ordinary node discovery.
    A terminal/ambiguous transfer marks the port for recovery; no blind retry
    or automatic unquarantine is performed.
    """

    def __init__(self, *, cardputer=False, enabled=False, profile=None, environment=None,
                 leases=hardware, monotonic=time.monotonic, kernel=platform.release,
                 client_factory=Client, nonce=lambda: secrets.randbelow(0xffffffff) + 1, cancelled=None,
                 scan_band="5", rails=None):
        self.cardputer, self.enabled = cardputer is True, enabled is True
        self.profile, self.environment = profile, environment
        self.leases, self.monotonic, self.kernel = leases, monotonic, kernel
        self.client_factory, self.nonce = client_factory, nonce
        self.cancelled = cancelled or (lambda: False)
        self.scan_band = scan_band if scan_band in ("2.4", "5", "all") else "5"
        self.error = ""
        self.rails = rails

    def available(self):
        return self.cardputer and self.enabled and isinstance(self.profile, FirmwareProfile) and \
            self.profile.accepted is True and re.fullmatch(r"[0-9A-Za-z.-]{1,64}", self.profile.firmware) is not None and \
            "gpio-flow2" in self.profile.capabilities and self.profile.identity_bound() and \
            type(self.profile.baudrate) is int and self.profile.baudrate in (38400, 115200)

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
        deadline = began + 25
        last_guard = began
        closed = power_held = False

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
                if client is not None and client.io.failed:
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

        def guard():
            nonlocal last_guard
            now = self.monotonic()
            if now - last_guard >= 2:
                try:
                    environment.verify_open(serial, before)
                    current = environment.snapshot()
                    scout_gpio._validate(current)
                    if current != before:
                        raise OSError("Scout GPIO environment changed")
                    environment.clock(.4)
                except Exception as exc:
                    raise OSError("Scout GPIO environment changed") from exc
                last_guard = self.monotonic()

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
            if self.leases.port_mark(scout_gpio.PORT) not in (None, "checked") or \
                    not self.leases.hold_port(scout_gpio.PORT, owner):
                raise ValueError("Scout GPIO link is busy or requires recovery")
            held = True
            if self.rails is not None:
                if not self.rails.retain_on(owner, [hardware.TOP_PORT_POWER]):
                    raise ValueError("Scout power is unavailable; no serial connection opened")
                power_held = True
            environment.clock(remaining())
            serial = environment.open()
            environment.verify_open(serial, before)
            after = environment.snapshot()
            scout_gpio._validate(after)
            if after != before:
                raise ValueError("Scout GPIO environment changed")
            environment.clock(remaining())
            # Only the physical UART exposes a POSIX descriptor. The injected
            # in-memory port keeps the same timed read contract.
            fd = serial.fileno() if hasattr(serial, "fileno") else None
            if fd is not None and os.get_blocking(fd):
                raise ValueError("Scout UART is not nonblocking")
            if read(1, 0):
                raise ValueError("Scout GPIO has stale data; no command sent")
            client = self.client_factory(Exchange(write, read, self.monotonic, timeout=.5,
                                                  before_transaction=guard), self.nonce())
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
                    self.error = ""
                    return port
            raise ValueError("Scout identity did not complete")
        except Exception:
            faults.note("Scout GPIO transport")
            self.error = "Scout experimental connection failed; existing radios are unchanged"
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
