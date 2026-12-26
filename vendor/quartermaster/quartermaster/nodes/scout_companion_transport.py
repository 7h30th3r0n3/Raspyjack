"""Private, bounded SYNC-2W connection for the CardputerZero Scout Cap.

The GPIO engine runs in a separate process, never a persistent public PTY.
Transport interruption ends the session. Commands are not replayed across a
new handshake. GNSS, power rails, boot configuration and driver state are not
changed here. Observation placement is deliberately unknown until the native
firmware provides negotiated, source-correlated observation timing. The node
layer, rather than this transport, evaluates that evidence.
"""

from collections import deque
import base64
import hashlib
import json
import math
import os
from pathlib import Path
import queue
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time

from quartermaster.nodes.scout_poll import MAX_OPAQUE, ProtocolError
from quartermaster.nodes.observation_timing import companion_command as validate_command, companion_fields as native_fields


TRANSPORT = "scout-gpio-sync2w-v1"
PORT = "/run/quartermaster/scout-companion"
NATIVE_WORKER_DIR = "var/lib/quartermaster/scout-companion"
NATIVE_WORKER_BIN = NATIVE_WORKER_DIR + "/sync2w-worker"
NATIVE_WORKER_RECEIPT = NATIVE_WORKER_DIR + "/worker.json"
NATIVE_WORKER_CFLAGS = ("-O2", "-Wall", "-Wextra", "-Werror")
NATIVE_WORKER_SELF_TEST_BANNER = "SELF-TEST PASS"
MAX_RECORDS = 64
MAX_MESSAGE = 4096
WORKER_TIMEOUT = 8.0


class ClosedByHost(OSError):
    """An explicit close completed with a successful owned-worker shutdown."""


class _WorkerStopped(InterruptedError):
    """Only the worker's intentional termination signal takes this path."""


def _require(value, message):
    if not value:
        raise OSError(message)


def _gpio_led_on(root, name):
    """Read a verified binary GPIO switch; never normalize it by writing.

    Raspberry Pi's leds-gpio brightness_get reports LED_FULL (255) for a
    high output even though max_brightness is 1. Both 1 and 255 mean ON,
    but that interpretation is not safe for an unknown or PWM LED driver.
    """
    control = root / "sys/class/leds" / name
    driver = control / "device/driver"
    expected = root / "sys/bus/platform/drivers/leds-gpio"
    _require(driver.is_symlink() and expected.is_dir() and driver.resolve(strict=True) == expected.resolve(strict=True),
             "Top connector GPIO switch driver is not verified")
    _require((control / "max_brightness").read_text().strip() == "1",
             "Top connector GPIO switch is not binary")
    active = [item for item in (control / "trigger").read_text().split() if item.startswith("[") or item.endswith("]")]
    _require(active == ["[none]"], "Top connector GPIO switch has an active or unknown trigger")
    value = (control / "brightness").read_text().strip()
    _require(value in ("0", "1", "255"), "Top connector GPIO switch state is not verified")
    return value != "0"


def preflight(*, cardputer=False, root=Path("/"), require_power=True):
    """Read-only checks before mapping GPIO. Never resolve a conflict by force."""
    _require(cardputer is True and os.name == "posix", "CardputerZero only")
    root = Path(root)
    dt = root / "proc/device-tree"
    _require((dt / "model").read_bytes() == b"Raspberry Pi Compute Module 0 Rev 1.0\0",
             "CardputerZero model not verified")
    _require(not _gpio_led_on(root, "ext_usb_gpio_fun"),
             "Top connector USB mux must already be disabled")
    powered = _gpio_led_on(root, "ext_5v_out")
    if require_power:
        _require(powered, "Scout power is off")
    _require(not list((root / "dev").glob("ttyRFU*")), "FLOW2 UART still owns the Scout pins")
    modules = (root / "proc/modules").read_text()
    _require(not any("rpi" in line and "uart" in line and "fw" in line
                     for line in modules.splitlines()), "FLOW2 UART module is loaded")
    for compat in dt.rglob("compatible"):
        value = compat.read_bytes().replace(b"_", b"-")
        if b"firmware-uart" in value or b"fw-uart" in value:
            status = compat.parent / "status"
            _require(status.is_file() and status.read_bytes().rstrip(b"\0") == b"disabled",
                     "FLOW2 UART remains enabled in device tree")
    drivers = root / "sys/bus/platform/drivers"
    for name in ("rpi_fw-uart", "rpi-fw-uart", "rpi_fw_uart"):
        path = drivers / name
        if path.is_dir():
            _require(not any(item.is_symlink() and item.name not in ("module", "subsystem")
                             for item in path.iterdir()), "FLOW2 UART driver is bound")
    # BCM7 is the normal second SPI chip select. A display-safe profile must
    # explicitly release it while leaving the primary display on spi0.0.
    pins = (dt / "soc/gpio@7e200000/spi0_cs_pins/brcm,pins").read_bytes()
    _require(len(pins) % 4 == 0 and len(pins) > 0 and
             7 not in [int.from_bytes(pins[i:i + 4], "big") for i in range(0, len(pins), 4)],
             "Display SPI chip select still reserves BCM7")
    for relative in ("soc/spi@7e204000/spidev@1", "gpio-spi-cs"):
        item = dt / relative
        _require(item.is_dir() and (item / "status").read_bytes().rstrip(b"\0") == b"disabled",
                 "Secondary SPI chip select must already be disabled")
    _require(not (root / "sys/bus/spi/devices/spi0.1").exists(), "Second SPI device is active")
    return {"transport": TRANSPORT, "pins": (7, 22), "gps_untouched": True}


class RecordBuffer:
    """Whole native lines only, with no drop-oldest or partial-line salvage."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.pending = bytearray()
        self.started = None

    def feed(self, data):
        _require(type(data) is bytes and len(data) <= 64, "Invalid transport fragment")
        result = []
        for byte in data:
            if self.started is None:
                self.started = self.clock()
            self.pending.append(byte)
            _require(len(self.pending) <= MAX_OPAQUE, "Scout record exceeds its limit")
            if byte == 10:
                line, at = bytes(self.pending), self.started
                self.pending.clear()
                self.started = None
                # The native engine is selected by HELLO; startup notices from
                # another compatible firmware dialect are not native records.
                if line.startswith(b"@"):
                    native_fields(line)
                    result.append((line, at))
        if self.started is not None:
            _require(self.clock() - self.started <= 2.0, "Incomplete Scout record timed out")
        return result


class _PinOwner:
    """Never change pin functions when refusing another owner's connection."""

    def __init__(self, io):
        self.io, self.owned, self.closed = io, False, False

    def acquire(self):
        self.io.open()
        _require(all(self.io.read_pin_fsel(pin) == 0 for pin in (7, 22, 23)),
                 "Scout GPIO pins are not released")
        # Set before setup: a failure after its first write still needs cleanup.
        self.owned = True
        self.io.setup_pins()

    def close(self):
        if not self.closed:
            self.closed = True
            if self.owned:
                self.io.release_pins()
            else:
                self.io.close()


class _LinkProof:
    """Only a CRC-protected full frame proves a peer, never an all-zero idle byte.

    A disconnected/pulled-low MISO can look exactly like EMPTY_FAST. Empty
    frames therefore do not refresh liveness. An idempotent, zero-payload
    transport probe requires a full matching ACK once per second while idle.
    It carries no native command and never restarts the protocol session.
    """

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.verified_at = None

    def update(self, engine, frame=None, received=None):
        _require(engine._connected, "Scout link interrupted")
        now = self.clock()
        if frame is not None and frame.crc_ok and not frame.is_empty_fast:
            self.verified_at = now
        if self.verified_at is None or now - self.verified_at >= 1.0:
            _require(engine.send_downlink_chunk(b"", on_uplink=received, max_retries=2),
                     "Scout link response lost")
            _require(engine._connected, "Scout link interrupted")
            self.verified_at = self.clock()
        return self.verified_at


class CompanionPort:
    bounded_poll = True

    def __init__(self, process, cancelled=None, monotonic=time.monotonic):
        self.process, self.monotonic = process, monotonic
        self.cancelled = cancelled or (lambda: False)
        self.closed = False
        self.failure_reason = ""
        self.empty_polls = self.received = 0
        self.unplaced = 0
        self._records = deque()
        self._lock = threading.Lock()
        self._available = threading.Event()
        self._commands = threading.Lock()
        self._close_lock = threading.Lock()
        self._close_done = threading.Event()
        self._close_requested = self._closed_by_host = False
        self._replies = queue.Queue(maxsize=4)
        self._next = 0
        self._status = {}
        self._reader = threading.Thread(target=self._receive, daemon=True, name="Scout companion receive")
        self._reader.start()

    def _receive(self):
        try:
            while not self.closed:
                raw = self.process.stdout.readline(MAX_MESSAGE + 1)
                if self.closed:
                    return
                _require(raw and len(raw) <= MAX_MESSAGE and raw.endswith(b"\n"), "Scout worker stopped")
                value = json.loads(raw)
                _require(type(value) is dict, "Invalid worker message")
                kind = value.get("kind")
                if kind == "record":
                    line = base64.b64decode(value["line"], validate=True)
                    native_fields(line)
                    at = value["at"]
                    _require(type(at) in (int, float) and math.isfinite(at) and
                             0 <= at <= self.monotonic(), "Invalid worker record clock")
                    with self._lock:
                        _require(len(self._records) < MAX_RECORDS, "Scout consumer is not keeping up")
                        self._records.append((line, at))
                        self._available.set()
                elif kind == "status":
                    counters, at = value.get("counters"), value.get("at")
                    _require(type(counters) is dict and all(type(k) is str and type(v) is int and v >= 0
                                                          for k, v in counters.items()) and
                             type(at) in (int, float) and math.isfinite(at) and
                             0 <= at <= self.monotonic(), "Invalid worker status")
                    self._status = dict(counters, sampled_at=at)
                elif kind in ("ready", "written"):
                    self._replies.put_nowait(value)
                else:
                    raise OSError("Scout worker interrupted")
        except (OSError, ValueError, TypeError, KeyError, queue.Full):
            if not self.closed:
                self.failure_reason = "reply-interrupted"
                self.closed = True
                self._available.set()
                try:
                    self.process.terminate()
                except OSError:
                    pass

    def _check(self):
        if self.cancelled():
            self.close()
        if self.closed and self._close_requested:
            # A concurrent read can wake before terminate/wait and pin cleanup
            # finish. Only the completed close can classify its cancellation.
            self._close_done.wait(WORKER_TIMEOUT)
            if self.closed_by_host:
                raise ClosedByHost("Scout companion closed by host")
        _require(not self.closed and self.process.poll() is None, "Scout companion connection interrupted")

    def _wait(self, kind, sequence=None):
        deadline = self.monotonic() + WORKER_TIMEOUT
        while self.monotonic() < deadline:
            self._check()
            try:
                reply = self._replies.get(timeout=.05)
            except queue.Empty:
                continue
            _require(reply.get("kind") == kind and (sequence is None or reply.get("id") == sequence),
                     "Unexpected Scout worker acknowledgement")
            return
        raise OSError("Scout companion response timed out")

    @staticmethod
    def accepts(line):
        try:
            validate_command(line)
            return True
        except (ProtocolError, TypeError, ValueError):
            return False

    def write(self, line):
        validate_command(line)
        with self._commands:
            try:
                self._check()
                self._next += 1
                raw = json.dumps({"id": self._next, "line": base64.b64encode(line).decode("ascii")}).encode() + b"\n"
                # Only one bounded command can be outstanding. A partial write
                # is terminal, never a reason to replay the command.
                _require(self.process.stdin.write(raw) == len(raw), "Incomplete worker command")
                self.process.stdin.flush()
                self._wait("written", self._next)
                return len(line)
            except ClosedByHost:
                raise
            except (OSError, ValueError):
                self.failure_reason = "write-interrupted"
                self.close()
                raise

    def read_node_record(self):
        self._check()
        self._available.wait(.05)
        self._check()
        with self._lock:
            if not self._records:
                self.empty_polls += 1
                self._available.clear()
                return b"", None
            line, at = self._records.popleft()
            if not self._records:
                self._available.clear()
        if self.monotonic() - at > 2.0:
            self.failure_reason = "reply-interrupted"
            self.close()
            raise OSError("Scout consumer backlog expired")
        self.received += 1
        if native_fields(line)[1] in (b"W", b"B"):
            self.unplaced += 1
        return line, {"transport": TRANSPORT, "position_unknown": True,
                      "native_priority_order": True, "transport_record_started_at": at}

    @property
    def in_waiting(self):
        with self._lock:
            return len(self._records[0][0]) if self._records else 0

    def read(self, size=1):
        if type(size) is not int or not 0 <= size <= 4096:
            raise ValueError("Invalid Scout read size")
        self._check()
        if not size:
            return b""
        self._available.wait(.05)
        if size < self.in_waiting:
            return b""
        return self.read_node_record()[0]

    def status_snapshot(self):
        return dict(self._status, received=self.received, empty_polls=self.empty_polls,
                    host_counter_scope="connection", failure_reason=self.failure_reason,
                    queued=len(self._records), unplaced=self.unplaced, placement="unverified")

    def close(self):
        with self._close_lock:
            if self._close_done.is_set():
                return
            running = self.process.poll() is None
            self._close_requested = not self.closed and not self.failure_reason and running
            self.closed = True
            self._available.set()
            with self._lock:
                self._records.clear()
            forced = False
            try:
                if running:
                    self.process.terminate()
                    try:
                        self.process.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        forced = True
                        self.process.kill()
                        self.process.wait(timeout=2)
                for pipe in (self.process.stdin, self.process.stdout):
                    if pipe is not None:
                        pipe.close()
                self._closed_by_host = self._close_requested and not self.failure_reason and \
                    self.process.poll() == 0 and not forced and \
                    not getattr(self.process, "forced_kill", False) and \
                    not getattr(self.process, "restoration_failed", False) and \
                    getattr(self.process, "cleanup_confirmed", True) is True
                if self._close_requested and not self._closed_by_host:
                    self.failure_reason = self.failure_reason or "close-interrupted"
            finally:
                self._close_done.set()

    @property
    def closed_by_host(self):
        return self._close_done.is_set() and self._closed_by_host and not self.failure_reason


def _unique_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("Repeated worker receipt field")
        value[key] = item
    return value


def _read_protected(path, *, owner, max_bytes, executable=False):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != owner or info.st_mode & 0o022 or info.st_mode & 0o6000 or \
            info.st_nlink != 1 or bool(info.st_mode & 0o111) is not executable:
        return None
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0))
    try:
        opened = os.fstat(descriptor)
        if (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino) or not 1 <= opened.st_size <= max_bytes:
            return None
        chunks, remaining = [], opened.st_size + 1
        while remaining > 0:
            block = os.read(descriptor, min(65536, remaining))
            if not block:
                break
            chunks.append(block)
            remaining -= len(block)
        data = b"".join(chunks)
        after = os.fstat(descriptor)
    finally:
        os.close(descriptor)
    current = path.lstat()
    identity = lambda item: (item.st_dev, item.st_ino, item.st_size, item.st_mtime_ns, item.st_ctime_ns)
    if len(data) != opened.st_size or identity(info) != identity(after) or identity(info) != identity(current):
        return None
    return data


def native_worker_sources(vendor_dir=None):
    base = Path(vendor_dir) if vendor_dir is not None else Path(__file__).resolve().parents[1] / "vendor/pingequa_sync2w"
    engine_source = base / "sync2w_fast.c"
    worker_source = base / "qm_sync2w_worker.c"
    engine_bytes = engine_source.read_bytes()
    worker_bytes = worker_source.read_bytes()
    return {
        "vendor_dir": base,
        "engine_source": engine_source,
        "worker_source": worker_source,
        "engine_source_sha256": hashlib.sha256(engine_bytes).hexdigest(),
        "worker_source_sha256": hashlib.sha256(worker_bytes).hexdigest(),
    }


def compile_native_worker(output_path=None, *, compiler="cc", vendor_dir=None,
                          extra_cflags=(), compile_timeout=60, self_test_timeout=15):
    """Compile and self-test the constrained SYNC-2W v4 C worker without root side effects."""
    cc_path = shutil.which(compiler) if type(compiler) is str and compiler else None
    if cc_path is None:
        raise ValueError(f"C compiler is unavailable: {compiler}")
    if isinstance(extra_cflags, (str, bytes)):
        raise ValueError("Extra compiler flags must be a sequence of non-empty strings")
    extra = tuple(extra_cflags)
    if any(type(flag) is not str or not flag for flag in extra):
        raise ValueError("Extra compiler flags must be non-empty strings")
    cflags = NATIVE_WORKER_CFLAGS + extra
    sources = native_worker_sources(vendor_dir)

    def _compile_to(target):
        compile_cmd = [cc_path, *cflags, "-I", str(sources["vendor_dir"]),
                       str(sources["worker_source"]), "-o", str(target)]
        compiled = subprocess.run(compile_cmd, capture_output=True, text=True, timeout=compile_timeout)
        if compiled.returncode != 0:
            detail = compiled.stderr.strip() or compiled.stdout.strip() or "compiler error"
            raise ValueError("Native worker build failed: " + detail)
        tested = subprocess.run([str(target), "--self-test"], capture_output=True, text=True,
                                timeout=self_test_timeout)
        if tested.returncode != 0 or NATIVE_WORKER_SELF_TEST_BANNER not in tested.stdout:
            detail = tested.stderr.strip() or tested.stdout.strip() or f"exit {tested.returncode}"
            raise ValueError("Native worker self-test failed: " + detail)
        return target.read_bytes(), tested.stdout.strip()

    persistent_target = None
    if output_path is None:
        with tempfile.TemporaryDirectory(prefix="qm-sync2w-build-") as temp_dir:
            binary_bytes, self_test_stdout = _compile_to((Path(temp_dir) / "sync2w-worker").resolve())
    else:
        persistent_target = Path(output_path).resolve()
        persistent_target.parent.mkdir(parents=True, exist_ok=True)
        try:
            binary_bytes, self_test_stdout = _compile_to(persistent_target)
        except Exception:
            persistent_target.unlink(missing_ok=True)
            raise

    rechecked = native_worker_sources(vendor_dir)
    if (rechecked["engine_source_sha256"] != sources["engine_source_sha256"] or
            rechecked["worker_source_sha256"] != sources["worker_source_sha256"]):
        if persistent_target is not None:
            persistent_target.unlink(missing_ok=True)
        raise ValueError("Worker sources changed during compilation")
    return {
        "compiler": cc_path,
        "cflags": cflags,
        "sources": sources,
        "binary_bytes": binary_bytes,
        "binary_sha256": hashlib.sha256(binary_bytes).hexdigest(),
        "self_test_stdout": self_test_stdout,
    }


def verified_native_worker(*, root=Path("/"), owner=0, vendor_dir=None):
    """Return a fixed constrained C worker command when root-owned and source-matched, else None."""
    if os.name != "posix" or type(owner) is not int or owner < 0:
        return None
    root = Path(root).absolute()
    worker_dir = root / NATIVE_WORKER_DIR
    try:
        for parent in (root, root / "var", root / "var/lib", root / "var/lib/quartermaster", worker_dir):
            info = parent.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != owner or info.st_mode & 0o022:
                return None
        receipt_raw = _read_protected(root / NATIVE_WORKER_RECEIPT, owner=owner, max_bytes=2048, executable=False)
        if receipt_raw is None:
            return None
        receipt = json.loads(receipt_raw, object_pairs_hook=_unique_object)
        expected_keys = {"schema", "engine_source_sha256", "worker_source_sha256", "binary_sha256"}
        if type(receipt) is not dict or set(receipt) != expected_keys or \
                type(receipt["schema"]) is not int or receipt["schema"] != 1:
            return None
        sources = native_worker_sources(vendor_dir)
        if receipt["engine_source_sha256"] != sources["engine_source_sha256"] or \
                receipt["worker_source_sha256"] != sources["worker_source_sha256"] or \
                type(receipt["binary_sha256"]) is not str or len(receipt["binary_sha256"]) != 64:
            return None
        binary_path = root / NATIVE_WORKER_BIN
        binary_raw = _read_protected(binary_path, owner=owner, max_bytes=4 * 1024 * 1024, executable=True)
        if binary_raw is None or hashlib.sha256(binary_raw).hexdigest() != receipt["binary_sha256"]:
            return None
        return [str(binary_path), "--worker"]
    except (OSError, ValueError, TypeError):
        return None


def worker_command(*, root=Path("/"), owner=0, vendor_dir=None):
    return verified_native_worker(root=root, owner=owner, vendor_dir=vendor_dir) or \
        [sys.executable, "-B", "-m", __name__, "--worker"]


def open_port(*, cardputer=False, approved_profile=None, cancelled=None, monotonic=time.monotonic):
    _require(cardputer is True and getattr(approved_profile, "accepted", False) is True,
             "Companion host profile is not approved")
    preflight(cardputer=cardputer)
    if cancelled and cancelled():
        raise OSError("Scout companion connection cancelled")
    process = subprocess.Popen(worker_command(),
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, bufsize=0, close_fds=True)
    port = CompanionPort(process, cancelled, monotonic)
    try:
        port._wait("ready")
        return port
    except Exception:
        port.close()
        raise


def _worker():
    """One GPIO owner, no automatic re-handshake, and bounded pipe backpressure."""
    import dataclasses
    import fcntl
    import select
    import signal
    import stat
    from quartermaster.vendor.pingequa_sync2w.scout_sync2w import GpioMemTransport, Sync2wHostEngine

    preflight(cardputer=True)
    fd = os.open("/run/lock/quartermaster-scout-sync2w.lock", os.O_CREAT | os.O_RDWR |
                 os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    info = os.fstat(fd)
    _require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and
             not info.st_mode & 0o077 and info.st_nlink == 1, "Invalid Scout owner lock")
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    io, engine = GpioMemTransport(), None
    pins = _PinOwner(io)
    active = True

    def stop(*_):
        nonlocal active
        if not active:
            return
        active = False
        # A process signal must also interrupt a long downlink/handshake, so
        # cleanup does not depend on returning to the outer polling loop.
        raise _WorkerStopped("Scout worker closed")

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGPIPE, signal.SIG_IGN)
    output, incoming = bytearray(), bytearray()
    records = RecordBuffer()
    os.set_blocking(sys.stdin.fileno(), False)
    os.set_blocking(sys.stdout.fileno(), False)

    def send(value):
        raw = json.dumps(value, separators=(",", ":")).encode() + b"\n"
        _require(len(output) + len(raw) <= 65536, "Scout worker output is full")
        output.extend(raw)

    def received(data):
        for line, at in records.feed(data):
            send({"kind": "record", "line": base64.b64encode(line).decode("ascii"), "at": at})

    try:
        # Repeat after acquiring exclusivity, before changing any pin function.
        preflight(cardputer=True)
        pins.acquire()
        engine = Sync2wHostEngine(io, max_handshake_attempts=2)
        _require(engine.handshake(), "Scout SYNC-2W handshake failed")
        # Transport reset retires the UART1 protocol session in the firmware.
        # Drain retained output before exposing a port to the fresh HELLO. A
        # sender that will not become quiet is rejected rather than credited.
        deadline, quiet_at = time.monotonic() + 2.0, None
        while active and time.monotonic() < deadline:
            payload, more, frame = engine.poll_uplink()
            _require(engine._connected, "Scout session reset was interrupted")
            if frame is not None and frame.crc_ok and not payload and not more:
                quiet_at = time.monotonic() if quiet_at is None else quiet_at
                if time.monotonic() - quiet_at >= .1:
                    break
            else:
                quiet_at = None
            time.sleep(.002)
        else:
            raise OSError("Previous Scout session did not become idle")
        proof = _LinkProof()
        # The quiet byte alone is not evidence that a Scout is attached.
        # Confirm a full transport ACK before announcing readiness.
        proof.update(engine)
        send({"kind": "ready"})
        status_at = time.monotonic()
        while active:
            if output:
                try:
                    written = os.write(sys.stdout.fileno(), output)
                    del output[:written]
                except BlockingIOError:
                    pass
            ready, _, _ = select.select([sys.stdin.fileno()], [], [], 0)
            if ready:
                data = os.read(sys.stdin.fileno(), MAX_MESSAGE)
                if not data:
                    break
                incoming.extend(data)
                _require(len(incoming) <= MAX_MESSAGE, "Worker command is too large")
                if b"\n" in incoming:
                    raw, _, remainder = incoming.partition(b"\n")
                    _require(not remainder, "Only one worker command is allowed")
                    incoming.clear()
                    value = json.loads(raw)
                    line = base64.b64decode(value["line"], validate=True)
                    validate_command(line)
                    _require(engine.send_downlink_bytes(line, on_uplink=received), "Scout command interrupted")
                    send({"kind": "written", "id": value["id"]})
            payload, more, frame = engine.poll_uplink()
            received(payload)
            valid_at = proof.update(engine, frame, received)
            if time.monotonic() - status_at >= 1:
                send({"kind": "status", "counters": dataclasses.asdict(engine.stats), "at": valid_at})
                status_at = time.monotonic()
            if not more:
                time.sleep(.002)
    except _WorkerStopped:
        pass
    finally:
        active = False
        if engine is not None:
            try:
                engine.send_exit_to_uart()
            except Exception:
                pass
        pins.close()
        os.close(fd)


if __name__ == "__main__":
    if sys.argv[1:] != ["--worker"]:
        raise SystemExit("This is a private Quartermaster worker")
    try:
        _worker()
    except Exception:
        raise SystemExit(1)
