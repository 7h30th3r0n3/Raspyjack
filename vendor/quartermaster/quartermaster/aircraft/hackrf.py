"""Experimental 2.4 MS/s HackRF receive transport, independent of the aircraft UI.

HackRF's recommended hardware rate is >=8 MS/s. This lower-rate compatibility
path deliberately matches dump1090-fa's 2.4 MS/s demodulator; it does not promise
equivalent sensitivity. Only AVR frames leave the transport. IQ stays in pipes.
"""

import atexit
from dataclasses import dataclass
import os
from pathlib import Path
import re
import selectors
import signal
import stat
import subprocess
import tempfile
import threading
import time


RATE = 2_400_000
CHUNK = 65_536
TAIL = 4096
HELP_LIMIT = 65_536
POLL = 0.05
STOP_WAIT = 1.5
XOR = bytes(value ^ 0x80 for value in range(256))
_live = set()


class Unavailable(RuntimeError):
    pass


class Busy(Unavailable):
    pass


def serial_number(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-fA-F]{32}", value):
        raise ValueError("Choose a HackRF with a complete USB serial number")
    return value.lower()


def devices(sys_usb=Path("/sys/bus/usb/devices")):
    """List compatible USB identities without opening any radio or helper."""
    try:
        entries = sorted(Path(sys_usb).iterdir())
    except OSError:
        return []
    found = []
    for entry in entries:
        try:
            def text(name):
                with (entry / name).open(encoding="ascii", errors="replace") as stream:
                    return stream.read(256).strip()
            if text("idVendor").lower() != "1d50" or text("idProduct").lower() != "6089":
                continue
            serial = serial_number(text("serial"))
            label = " ".join(text("product").split())[:40] or "HackRF"
        except (OSError, ValueError):
            continue
        found.append(dict(kind="hackrf", port=entry.name, serial=serial, label=label))
    return found


def select_device(found, serial=""):
    """Resolve a saved serial or the only receiver, never silently choose another."""
    if serial:
        serial = serial_number(serial)
        matches = [item for item in found if item.get("serial") == serial]
    else:
        matches = list(found)
    if not matches:
        raise Unavailable("The selected HackRF is not plugged in or is not in HackRF USB mode")
    if len(matches) != 1:
        raise Unavailable("Choose one HackRF with a unique USB serial number")
    serial_number(matches[0].get("serial"))
    return matches[0]


class SerialLock:
    """A per-serial flock; never unlink a lock file while other openers may wait."""

    def __init__(self, fd):
        self.fd = fd

    def close(self):
        if self.fd is not None:
            fd, self.fd = self.fd, None
            os.close(fd)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


def acquire(serial, folder=None):
    """Reserve this HackRF across processes of this user, including Spectrum.

    All openers must use this function and the same folder. A caller may supply a
    protected directory instead. USB drivers still arbitrate against programs
    that do not participate, including processes running as another user.
    """
    import fcntl

    serial = serial_number(serial)
    if folder is None:
        folder = Path(tempfile.gettempdir()) / ("quartermaster-hackrf-%d" % os.getuid())
    folder = Path(folder)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = folder.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise Unavailable("The HackRF lock directory is not owned and protected")
    fd = os.open(folder / (serial + ".lock"), os.O_RDWR | os.O_CREAT | os.O_CLOEXEC | os.O_NOFOLLOW, 0o600)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise Unavailable("The HackRF lock is not a regular file")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise Busy("This HackRF is already in use. Close its other session first") from exc
    except BaseException:
        os.close(fd)
        raise
    return SerialLock(fd)


@dataclass(frozen=True)
class Tools:
    transfer: str
    decoder: str
    version: str = ""


def _signal(children, sig):
    for child in children:
        try:
            # Each child has its own session, including any descendants it made.
            os.killpg(child.pid, sig)
        except ProcessLookupError:
            pass


def _finish(children):
    _signal(children, signal.SIGTERM)
    until = time.monotonic() + STOP_WAIT
    for child in children:
        try:
            child.wait(timeout=max(0.0, until - time.monotonic()))
        except subprocess.TimeoutExpired:
            pass
    # A leader may have exited while one of its descendants still holds a pipe.
    _signal(children, signal.SIGKILL)
    for child in children:
        try:
            child.wait(timeout=STOP_WAIT)
        except subprocess.TimeoutExpired:
            pass
    return all(child.poll() is not None for child in children)


def _close(stream):
    if stream is not None:
        try:
            stream.close()
        except OSError:
            pass


def _capture(argv, launcher, timeout, cancelled=None):
    """Help/version only, bounded in both bytes and time, including descendants."""
    child = launcher(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                     close_fds=True, start_new_session=True, bufsize=0)
    data = bytearray()
    try:
        with selectors.DefaultSelector() as ready:
            os.set_blocking(child.stdout.fileno(), False)
            ready.register(child.stdout, selectors.EVENT_READ)
            until = time.monotonic() + timeout
            while time.monotonic() < until:
                if cancelled is not None and cancelled():
                    raise Unavailable("Check cancelled")
                for key, _ in ready.select(min(POLL, max(0.0, until - time.monotonic()))):
                    block = os.read(key.fd, min(CHUNK, HELP_LIMIT + 1 - len(data)))
                    if not block:
                        child.wait(timeout=max(0.01, until - time.monotonic()))
                        if child.returncode:
                            raise Unavailable("The SDR tool could not show its capabilities")
                        return data.decode("utf-8", "replace")
                    data.extend(block)
                    if len(data) > HELP_LIMIT:
                        raise Unavailable("The SDR tool's help exceeded its output limit")
            raise Unavailable("The SDR tool did not answer its capability check in time")
    finally:
        _finish([child])
        _close(child.stdout)


def probe(transfer, decoder, *, launcher=subprocess.Popen, timeout=3.0, cancelled=None):
    """Validate the known FlightAware 2.4 MS/s input/stdout contract without RF.

No arbitrary dump1090 fork is assumed compatible merely because it accepts raw
input. Both help and version requests occur before acquiring or opening USB.
"""
    try:
        help_transfer = _capture([str(transfer), "-h"], launcher, timeout, cancelled)
        help_decoder = _capture([str(decoder), "--help"], launcher, timeout, cancelled)
    except (OSError, subprocess.SubprocessError) as exc:
        raise Unavailable("Install compatible hackrf and dump1090-fa tools: %s" % type(exc).__name__) from exc
    for option in ("-d", "-r", "-f", "-s", "-b", "-a", "-p", "-l", "-g"):
        if not re.search(r"(?<!\S)" + re.escape(option) + r"(?=\s)", help_transfer.replace("[", " ")):
            raise Unavailable("hackrf_transfer lacks the required receive options")
    if "stdout" not in help_transfer.lower():
        raise Unavailable("hackrf_transfer does not advertise receive output on stdout")
    if any(not re.search(re.escape(option) + r"(?=\s|$)", help_decoder) for option in
           ("--ifile", "--iformat", "--raw", "--no-fix", "--version")) or "UC8" not in help_decoder:
        raise Unavailable("Use dump1090-fa with UC8 file input and raw stdout support")
    if not re.search(r"--raw[^\n]*(?:hex|messages)", help_decoder, re.I) or "stdin" not in help_decoder.lower():
        raise Unavailable("The decoder does not advertise the required stdin and raw stdout contract")
    try:
        version = _capture([str(decoder), "--version"], launcher, timeout, cancelled)
    except (OSError, subprocess.SubprocessError) as exc:
        raise Unavailable("The decoder could not confirm its version") from exc
    if "dump1090-fa" not in version.lower():
        raise Unavailable("Use the FlightAware dump1090-fa 2.4 MS/s decoder")
    return Tools(str(transfer), str(decoder), " ".join(version.split())[:256])


def commands(tools, serial, lna=32, vga=32, prefix=()):
    serial = serial_number(serial)
    if type(lna) is not int or not 0 <= lna <= 40 or lna % 8 or \
            type(vga) is not int or not 0 <= vga <= 62 or vga % 2:
        raise ValueError("HackRF gain must use the documented LNA and VGA steps")
    transfer = [tools.transfer, "-d", serial, "-r", "-", "-f", "1090000000", "-s", str(RATE),
                "-b", "1750000", "-a", "0", "-p", "0", "-l", str(lna), "-g", str(vga)]
    decoder = [tools.decoder, "--ifile", "-", "--iformat", "UC8", "--raw", "--no-fix"]
    return list(prefix) + transfer, list(prefix) + decoder


class Transport:
    """Two supervised child groups and one bounded IQ pump. stdout contains AVR.

Call probe() before constructing. The consumer must drain stdout; backpressure
stays bounded if it stops. stop() cancels even when either pipe is full. There is
no synthetic pid: use stop(), not a legacy single-process killpg operation.
"""

    def __init__(self, tools, serial, *, lock_dir=None, prefix=(), lna=32, vga=32, launcher=subprocess.Popen):
        receive, decode = commands(tools, serial, lna, vga, prefix)
        self._stop = threading.Event()
        self._done = threading.Event()
        self._guard = threading.Lock()
        self._cleanup_guard = threading.Lock()
        self._tails = {"HackRF": b"", "Decoder": b""}
        self._error = ""
        self.returncode = None
        self.stdout = None
        self._children = []
        self._thread = None
        self._lock = acquire(serial, lock_dir)
        _live.add(self)
        try:
            options = dict(close_fds=True, start_new_session=True, bufsize=0, stderr=subprocess.PIPE)
            self._decoder = launcher(decode, stdin=subprocess.PIPE, stdout=subprocess.PIPE, **options)
            self._children.append(self._decoder)
            self.stdout = self._decoder.stdout
            self._receiver = launcher(receive, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, **options)
            self._children.append(self._receiver)
            self._thread = threading.Thread(target=self._run, daemon=True, name="hackrf-iq")
            self._thread.start()
        except BaseException:
            if self._cleanup():
                _live.discard(self)
                _close(self.stdout)
            raise

    @property
    def error(self):
        with self._guard:
            return self._error

    def stderr_tail(self):
        with self._guard:
            return {name: value.decode("utf-8", "replace") for name, value in self._tails.items()}

    def poll(self):
        return self.returncode if self._done.is_set() else None

    def wait(self, timeout=None):
        if not self._done.wait(timeout):
            raise subprocess.TimeoutExpired("HackRF aircraft receiver", timeout)
        return self.returncode

    def stop(self):
        finished = self._thread is None or not self._thread.is_alive()
        self._stop.set()
        if self._thread is not None and self._thread.ident is not None:
            self._thread.join(4 * STOP_WAIT + 2 * POLL)
            if self._thread.is_alive():
                _signal(self._children, signal.SIGKILL)
                self._thread.join(2 * STOP_WAIT + 2 * POLL)
        if finished and not self._done.is_set():
            # A previous kill could not reap a child. Keep ownership and retry
            # on a later explicit stop, instead of abandoning its reservation.
            if self._cleanup():
                self.returncode = 0
                self._done.set()
        # stdout belongs to the caller until close(), so its reader can drain EOF.

    def close(self):
        self.stop()
        if self._done.is_set():
            _close(self.stdout)
            _live.discard(self)

    def _remember(self, name, data):
        with self._guard:
            self._tails[name] = (self._tails[name] + data)[-TAIL:]

    def _failed(self, reason):
        with self._guard:
            self._error = reason

    def _cleanup(self):
        with self._cleanup_guard:
            return self._cleanup_locked()

    def _cleanup_locked(self):
        ended = _finish(self._children)
        for child, name in ((getattr(self, "_receiver", None), "HackRF"),
                            (getattr(self, "_decoder", None), "Decoder")):
            if child is not None and child.stderr is not None and not child.stderr.closed:
                try:
                    os.set_blocking(child.stderr.fileno(), False)
                    self._remember(name, os.read(child.stderr.fileno(), CHUNK))
                except (OSError, ValueError):
                    pass
        for child in self._children:
            _close(child.stdin)
            if child.stdout is not self.stdout:
                _close(child.stdout)
            _close(child.stderr)
        if ended:
            self._lock.close()
        else:
            self._failed("The receiver has not exited; its HackRF reservation is retained")
        return ended

    def _run(self):
        pending = b""
        source, sink = self._receiver.stdout, self._decoder.stdin
        eof = False
        ended_at = None
        try:
            with selectors.DefaultSelector() as ready:
                for stream, name in ((source, "iq"), (self._receiver.stderr, "HackRF"),
                                     (self._decoder.stderr, "Decoder")):
                    os.set_blocking(stream.fileno(), False)
                    ready.register(stream, selectors.EVENT_READ, name)
                os.set_blocking(sink.fileno(), False)
                while not self._stop.is_set():
                    for key, _ in ready.select(POLL):
                        if key.data == "write":
                            try:
                                used = os.write(key.fd, pending)
                            except BlockingIOError:
                                continue
                            pending = pending[used:]
                            if not pending:
                                ready.unregister(sink)
                                if eof:
                                    _close(sink)
                                else:
                                    ready.register(source, selectors.EVENT_READ, "iq")
                        else:
                            try:
                                block = os.read(key.fd, CHUNK)
                            except BlockingIOError:
                                continue
                            if not block:
                                ready.unregister(key.fileobj)
                                if key.data == "iq":
                                    eof = True
                                    ended_at = time.monotonic()
                                    _close(sink)
                                continue
                            if key.data == "iq":
                                pending = block.translate(XOR)
                                ready.unregister(source)
                                ready.register(sink, selectors.EVENT_WRITE, "write")
                            else:
                                self._remember(key.data, block)
                    received, decoded = self._receiver.poll(), self._decoder.poll()
                    if received is not None and received != 0:
                        detail = "HackRF reception ended (exit %d)" % received
                        if decoded is not None and decoded != 0:
                            detail += "; decoder exit %d" % decoded
                        self._failed(detail)
                        break
                    if decoded is not None:
                        self._failed("The aircraft decoder ended (exit %d)" % decoded)
                        break
                    if eof and not pending and time.monotonic() - ended_at > 1.0:
                        # Live capture is not expected to finish without a stop.
                        self._failed("HackRF reception ended")
                        break
        except (OSError, ValueError) as exc:
            if not self._stop.is_set():
                self._failed("The aircraft receiver pipe failed (%s)" % type(exc).__name__)
        finally:
            if self._cleanup():
                self.returncode = 0 if self._stop.is_set() else 1
                self._done.set()


def close_all():
    """Normal interpreter-exit cleanup; callers also stop on screen/mode changes.

Use the application's setpriv --pdeathsig TERM prefix for abrupt parent death.
No Python preexec_fn is used in this multithreaded application.
"""
    for transport in list(_live):
        transport.close()


atexit.register(close_all)
