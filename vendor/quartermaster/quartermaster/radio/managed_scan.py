"""One disconnected USB radio's managed-mode scan lease.

The ordinary user's child owns both NetworkManager's temporary Managed setting
and the radio-helper session. It drains the helper before restoring ownership,
including when the application socket closes. No saved connection is edited.
"""

import json
import os
from pathlib import Path
import re
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from quartermaster.radio import autoconnect as ac
from quartermaster.radio import helper_client
from quartermaster.system.scan_status import FAILURE_PHASES, checked_failure

FEATURE = "exclusive_scan_v1"
SELECTED_FEATURE = "selected_scan_v1"
TUNING_FEATURE = "exclusive_tuning_v1"
JOURNAL_KEY = re.compile(r"[0-9a-f]{32}\Z")
MAX_REPLY = 8 * 1024 * 1024
MAX_REQUEST = 8192
RPC_TIMEOUT = 50.0
PHY = re.compile(r"phy[0-9]+\Z")


def failure_record(exc, phase):
    """Keep a bounded diagnostic, never raw helper output or device identity."""
    message = str(exc)[:256].lower()
    if isinstance(exc, TimeoutError) or "timed out" in message or "timeout" in message:
        category = "timeout"
    elif getattr(exc, "errno", None) in (16,) or "(-16)" in message or "device or resource busy" in message:
        category = "busy"
    elif getattr(exc, "errno", None) in (105,) or "(-105)" in message or "no buffer space" in message:
        category = "buffers"
    elif isinstance(exc, PermissionError) or "permission denied" in message or "(-1)" in message:
        category = "permission"
    elif "identity" in message or "adapter changed" in message:
        category = "identity"
    elif "automatic connection protection" in message:
        category = "guard"
    elif "in use" in message or "ownership changed" in message:
        category = "connection"
    elif isinstance(exc, (ac.Unavailable, ac.BusGone)):
        category = "network-manager"
    elif isinstance(exc, helper_client.HelperError) or "helper" in message:
        category = "helper"
    elif isinstance(exc, ValueError):
        category = "invalid"
    elif isinstance(exc, OSError):
        category = "io"
    else:
        category = "unknown"
    return {"phase": phase if phase in FAILURE_PHASES else "request", "category": category}


class Pending(RuntimeError):
    """Ownership is uncertain. Do not fall back to another scan backend yet."""


class Declined(RuntimeError):
    """The optional split was declined and ordinary scanning is safe."""


class Lease:
    def __init__(self, system, journal, connect=helper_client.connect, sleep=time.sleep, feature=FEATURE):
        self.feature = feature
        self.system, self.journal, self.connect, self.sleep = system, journal, connect, sleep
        self.client = None
        self.row = None
        self.phase = "preflight"
        rows = journal.read()
        if len(rows) > 1 or any(not self.valid(row) for row in rows):
            raise Pending("USB scan recovery state is invalid")
        if rows:
            self.row = rows[0]

    @staticmethod
    def valid(row):
        identity = row.get("identity") if isinstance(row, dict) else None
        return (isinstance(row, dict) and "session_live" not in row and isinstance(row.get("iface"), str) and
                ac.NAME.fullmatch(row["iface"]) and row.get("managed") is True and
                isinstance(identity, list) and len(identity) == 3 and
                isinstance(identity[0], str) and identity[0].startswith("/sys/") and
                type(identity[1]) is int and identity[1] >= 0 and type(identity[2]) is int and identity[2] > 0 and
                ("phy" not in row or (isinstance(row["phy"], str) and PHY.fullmatch(row["phy"]))) and
                type(row.get("scan_sent")) is bool and type(row.get("start_sent", False)) is bool)

    def _helper(self):
        if self.client is None:
            client, _, _ = self.connect()
            if client is None:
                raise Declined("Radio helper unavailable; scanning all bands")
            if self.feature not in (getattr(client, "features", None) or ()):
                client.close()
                raise Declined("Radio helper update needed; scanning all bands")
            self.client = client
        return self.client

    def _live(self, iface, identity):
        if self.system.identity(iface) != identity:
            raise Pending("USB scan adapter identity changed")
        owner, bus_id = self.system.owner(), self.system.bus_id()
        path = self.system.path(owner, iface)
        props = self.system.properties(owner, path)
        if props["Interface"] != iface or props["DeviceType"] != 2 or self.system.identity(iface) != identity:
            raise Pending("USB scan adapter identity changed")
        return owner, bus_id, path, props

    def _clear(self):
        self.journal.write([])
        self.row = None

    def recover(self, recording=False):
        """Restore a previous lease before another one is allowed to start."""
        self.phase = "restore"
        if self.row is None:
            return True
        row, iface = self.row, self.row["iface"]
        identity = self.system.identity(iface)
        if identity is None and self.system.present(iface):
            raise Pending("USB scan adapter identity unavailable")
        if identity != row["identity"]:
            self._clear()  # Never mutate a replacement adapter, even with the same name.
            return True
        owner, bus_id, path, props = self._live(iface, identity)
        phy = self.system.phy(iface)
        if not isinstance(phy, str) or not PHY.fullmatch(phy) or (row.get("phy") is not None and row["phy"] != phy):
            raise Pending("USB scan adapter identity changed")
        touched = row["scan_sent"] or row.get("start_sent", False)
        if props["Managed"] and not touched:
            # A user or the service has reclaimed it. Do not make it unmanaged again.
            if self.client is not None:
                try:
                    self.client.request("exclusive_release", timeout=RPC_TIMEOUT, iface=iface)
                except (helper_client.HelperError, OSError):
                    pass
            self._clear()
            return True
        if touched:
            new_session = self.client is None
            client = self._helper()
            # With a new helper connection, start first recovers an old closed owner
            # and proves the kernel idle. It refuses another live owner's reservation.
            if new_session:
                result = client.request("exclusive_start", timeout=RPC_TIMEOUT, iface=iface,
                                        expected_phy=phy, expected_ifindex=identity[2])
                if result.get("settled") is not True:
                    raise Pending("Waiting for USB scan cleanup")
            result = client.request("exclusive_release", timeout=RPC_TIMEOUT, iface=iface)
            if result.get("settled") is not True:
                raise Pending("Waiting for USB scan cleanup")
        elif self.client is not None:
            # Start might have changed the link before declining, but no direct
            # scan was sent. Returning the existing NM scan to NM is safe.
            try:
                self.client.request("exclusive_release", timeout=RPC_TIMEOUT, iface=iface)
            except (helper_client.HelperError, OSError):
                pass
        owner, bus_id, path, props = self._live(iface, identity)
        if self.system.phy(iface) != phy:
            raise Pending("USB scan adapter identity changed")
        if not props["Managed"]:
            if recording and props.get("Autoconnect") is not False:
                raise Pending("Waiting for USB automatic connection protection")
            # Re-resolve on daemon restart. Some NM versions retain Managed=False
            # in /run, so an old bus owner is not evidence that it was restored.
            self.system.set_managed(owner, path, True, bus_id)
            if not self.system.properties(owner, path)["Managed"]:
                raise Pending("USB automatic scanning restoration pending")
        self._clear()
        return True

    def open(self, iface, *, expected_phy=None, expected_ifindex=None):
        self.recover(recording=True)
        self.phase = "preflight"
        if not isinstance(iface, str) or not ac.NAME.fullmatch(iface):
            raise Declined("Invalid USB scan adapter")
        if (not isinstance(expected_phy, str) or not PHY.fullmatch(expected_phy) or
                type(expected_ifindex) is not int or expected_ifindex <= 0):
            raise Declined("USB scan adapter identity not confirmed")
        identity = self.system.identity(iface)
        if identity is None:
            raise Declined("USB scan adapter unavailable")
        if identity[2] != expected_ifindex or self.system.phy(iface) != expected_phy:
            raise Declined("USB scan adapter changed; scanning all bands")
        owner, bus_id, path, props = self._live(iface, identity)
        if (not props["Managed"] or props["State"] != 30 or props["ActiveConnection"] != "/" or
                self.system.routed(iface)):
            raise Declined("Adapter is in use; scanning all bands")
        self._helper()  # Refuse an old/missing helper before changing ownership.
        if self.system.identity(iface) != identity or self.system.phy(iface) != expected_phy:
            raise Declined("USB scan adapter changed; scanning all bands")
        row = {"iface": iface, "identity": identity, "phy": expected_phy,
               "managed": True, "scan_sent": False, "start_sent": False}
        self.journal.write([row])
        self.row = row
        owner, bus_id, path, props = self._live(iface, identity)
        if self.system.phy(iface) != expected_phy:
            self._clear()
            raise Declined("USB scan adapter changed; scanning all bands")
        if (not props["Managed"] or props["State"] != 30 or props["ActiveConnection"] != "/" or
                self.system.routed(iface)):
            self._clear()
            raise Declined("Adapter is in use; scanning all bands")
        self.phase = "ownership"
        self.system.set_managed(owner, path, False, bus_id)
        # NM deactivation is asynchronous. Do not start iw during that transition.
        for _ in range(20):
            owner, bus_id, path, props = self._live(iface, identity)
            if not props["Managed"] and props["State"] == 10 and props["ActiveConnection"] == "/":
                break
            self.sleep(.1)
        else:
            raise Declined("USB scan ownership unavailable")
        if self.system.routed(iface):
            raise Declined("Adapter is in use; scanning all bands")
        if self.system.identity(iface) != identity or self.system.phy(iface) != expected_phy:
            raise Pending("USB scan adapter identity changed")
        # Reservation may abort/reset a pre-existing kernel scan. Its completion
        # must be drained even if no exclusive_scan was ever requested.
        self.journal.write([dict(row, start_sent=True)])
        row["start_sent"] = True
        self.phase = "reserve"
        result = self.client.request("exclusive_start", timeout=RPC_TIMEOUT, iface=iface,
                                     expected_phy=expected_phy, expected_ifindex=expected_ifindex)
        if result.get("settled") is not True:
            raise Declined("USB scan ownership unavailable")
        row["session_live"] = True  # In memory only: never trusted after worker death.
        return {"state": "ready"}

    def scan(self, freqs):
        self.phase = "scan"
        if self.row is None:
            raise Declined("USB scan lease ended")
        row, iface = self.row, self.row["iface"]
        _, _, _, props = self._live(iface, row["identity"])
        if props["Managed"] or props["ActiveConnection"] != "/" or self.system.routed(iface):
            raise Declined("Adapter ownership changed; scanning all bands")
        # Persist before sending: a lost reply must be treated as a possible scan.
        saved = dict(row, scan_sent=True)
        saved.pop("session_live", None)
        self.journal.write([saved])
        row["scan_sent"] = True
        return self.client.request("exclusive_scan", timeout=RPC_TIMEOUT, iface=iface, freqs=freqs)

    def tune(self, enabled):
        """Use the already reserved radio; tuning never acquires a second owner."""
        self.phase = "ownership"
        if type(enabled) is not bool or self.row is None or self.row.get("session_live") is not True:
            raise Pending("USB scan tuning ownership unavailable")
        row = self.row
        _, _, _, props = self._live(row["iface"], row["identity"])
        if props["Managed"] or props["ActiveConnection"] != "/" or self.system.routed(row["iface"]):
            raise Pending("USB scan tuning ownership changed")
        if TUNING_FEATURE not in (getattr(self.client, "features", None) or ()):
            # An older helper can still share channels. Do not send it an
            # unknown mutation or imply the saved tuning preference applied.
            return {"state": "unsupported"}
        return self.client.request("exclusive_tune", timeout=RPC_TIMEOUT, iface=row["iface"], enabled=enabled)

    def close(self, recording=False):
        try:
            return self.recover(recording=recording)
        finally:
            if self.client is not None:
                self.client.close()
                self.client = None
                if self.row is not None:
                    self.row.pop("session_live", None)


def _send(sock, value):
    data = json.dumps(value, separators=(",", ":")).encode("utf-8") + b"\n"
    if len(data) > MAX_REPLY:
        raise ValueError("USB scan result too large")
    sock.sendall(data)


def _receive(sock, limit):
    data = bytearray()
    while not data.endswith(b"\n"):
        chunk = sock.recv(min(65536, limit + 1 - len(data)))
        if not chunk:
            raise EOFError
        data.extend(chunk)
        if len(data) > limit:
            raise ValueError("USB scan message too large")
    return json.loads(data)


def serve(sock, lease):
    cleanup_recording = False
    try:
        while True:
            request = _receive(sock, MAX_REQUEST)
            command = None
            try:
                lease.phase = "request"
                if not isinstance(request, dict):
                    raise ValueError("Invalid USB scan request")
                command = request.get("cmd")
                if (command == "close" and set(request) in ({"cmd"}, {"cmd", "recording"}) and
                        type(request.get("recording", False)) is bool):
                    cleanup_recording = request.get("recording", False)
                    lease.close(recording=cleanup_recording)
                    _send(sock, {"state": "restored"})
                    return
                if command == "open" and set(request) == {"cmd", "iface", "phy", "ifindex"}:
                    result = lease.open(request["iface"], expected_phy=request["phy"], expected_ifindex=request["ifindex"])
                elif command == "scan" and set(request) == {"cmd", "freqs"}:
                    freqs = request["freqs"]
                    if (not isinstance(freqs, list) or not 0 < len(freqs) <= 256 or
                            any(type(f) is not int or not (2412 <= f <= 2484 or 4900 <= f <= 7125) for f in freqs)):
                        raise ValueError("Invalid USB scan frequencies")
                    result = lease.scan(freqs)
                elif command == "tune" and set(request) == {"cmd", "enabled"} and type(request["enabled"]) is bool:
                    result = {"tuning": lease.tune(request["enabled"])}
                else:
                    raise ValueError("Invalid USB scan request")
                _send(sock, result)
            except (Declined, Pending, ac.Unavailable, ac.BusGone, helper_client.HelperError, OSError, ValueError) as exc:
                failure = failure_record(exc, getattr(lease, "phase", "request"))
                if command != "close":
                    cleanup_recording = True
                try:
                    lease.close(recording=cleanup_recording)
                except Exception:
                    _send(sock, {"state": "pending", "failure": failure})
                else:
                    _send(sock, {"state": "fallback", "failure": failure})
                return
    except (EOFError, OSError, ValueError):
        pass
    finally:
        try:
            lease.close(recording=cleanup_recording)
        except Exception:
            pass  # The durable journal is recovered before a future lease.


def journal_directory(key=None):
    if key is not None and (not isinstance(key, str) or not JOURNAL_KEY.fullmatch(key)):
        raise ValueError("Invalid USB scan journal identity")
    suffix = "-" + key if key is not None else ""
    return Path(tempfile.gettempdir()) / ("quartermaster-managed-scan-%d%s" % (os.getuid(), suffix))


def worker(fd, key=None):
    sock, journal, system = socket.socket(fileno=fd), None, None
    def stopped(*_):
        raise SystemExit
    signal.signal(signal.SIGTERM, stopped)
    signal.signal(signal.SIGINT, stopped)
    try:
        directory = journal_directory(key)
        journal, system = ac.Journal(directory), ac.System()
        lease = Lease(system, journal, feature=SELECTED_FEATURE) if key is not None else Lease(system, journal)
        serve(sock, lease)
    except (OSError, ValueError, Pending, ac.Unavailable, ac.BusGone) as exc:
        try:
            _send(sock, {"state": "pending", "failure": failure_record(exc, "preflight")})
        except OSError:
            pass
    finally:
        sock.close()
        if journal is not None:
            journal.close()
        if system is not None:
            system.close()


class Proxy:
    """Scanner-thread proxy. An uncertain failure never silently resumes NM scans."""

    features = frozenset({"scan_freqs"})

    def __init__(self, iface, *, expected_phy=None, expected_ifindex=None, journal_key=None):
        journal_directory(journal_key)  # Validate before starting a child.
        self.journal_key = journal_key
        self.iface, self.sock, self.process = iface, None, None
        self.expected_phy, self.expected_ifindex = expected_phy, expected_ifindex
        self.state = "new"
        self.last_failure = {}
        self.purpose = "selected"
        self.lock = threading.Lock()
        self._waiting_process = None
        self.tuning_desired = None
        self.tuning_applied = None
        self.tuning_status = {}

    def set_tuning(self, enabled):
        # This only queues intent. The scanner sends it under the same RPC
        # lock as its next sweep, never from the UI or Power guard thread.
        if type(enabled) is not bool:
            raise ValueError("Invalid USB scan tuning intent")
        self.tuning_desired = enabled

    def _tune(self, *, disable_only=False):
        desired = self.tuning_desired
        if desired is None or desired is self.tuning_applied or disable_only and desired is not False:
            return
        result = self._call({"cmd": "tune", "enabled": desired}).get("tuning")
        if not isinstance(result, dict) or result.get("state") not in ("applied", "eased", "unsupported", "declined"):
            self.last_failure = {"phase": "ownership", "category": "invalid"}
            raise Pending("USB scan tuning confirmation unavailable")
        self.tuning_status = dict(result)
        self.tuning_applied = desired

    def apply_tuning_undo(self):
        """An idle scanner may undo its existing lease's tuning, never acquire or enable it."""
        if self.tuning_desired is not False:
            return
        with self.lock:
            if self.state != "ready" or self.tuning_desired is not False:
                return
            try:
                self._tune(disable_only=True)
            except (Pending, Declined) as exc:
                raise helper_client.HelperError(self.failure_message() if self.last_failure else str(exc)) from None

    def _call(self, value):
        if self.sock is None:
            raise Pending("USB scan ownership restoration pending")
        try:
            _send(self.sock, value)
            result = _receive(self.sock, MAX_REPLY)
        except (OSError, EOFError, ValueError) as exc:
            self.last_failure = failure_record(exc, "transport")
            self.state = "pending"
            self._disconnect()
            raise Pending("USB scan ownership restoration pending") from None
        if not isinstance(result, dict):
            self.last_failure = {"phase": "transport", "category": "invalid"}
            self.state = "pending"
            raise Pending("Invalid USB scan ownership reply")
        state = result.get("state")
        failure = checked_failure(result.get("failure"))
        if failure:
            self.last_failure = failure
        if state in ("pending", "fallback", "restored", "ready"):
            self.state = state
        if state == "pending":
            raise Pending("USB scan ownership restoration pending")
        if state == "fallback":
            if self.journal_key is not None and self.last_failure:
                raise Declined(self.failure_message())
            raise Declined("Selected-band scan unavailable; waiting for recovery" if self.journal_key is not None else
                           "Automatic band split unavailable; scanning all bands")
        return result

    def failure_message(self):
        failure = checked_failure(self.last_failure) or {"phase": "request", "category": "unknown"}
        label = "Popular-channel scan failed (%s; %s)" if self.purpose == "popular" else "Selected-band scan failed (%s; %s)"
        return label % (failure["phase"], failure["category"])

    def open(self, *, cancelled=lambda: False):
        with self.lock:
            if cancelled():
                raise Pending("Wi-Fi scans are stopping")
            if self.state == "ready":
                return
            if (not isinstance(self.expected_phy, str) or not PHY.fullmatch(self.expected_phy) or
                    type(self.expected_ifindex) is not int or self.expected_ifindex <= 0):
                raise Declined("USB scan adapter identity not confirmed")
            self._start()
            self.tuning_applied = None
            self.tuning_status = {}
            self._call({"cmd": "open", "iface": self.iface,
                        "phy": self.expected_phy, "ifindex": self.expected_ifindex})
            if self.state != "ready":
                raise Pending("USB scan ownership not confirmed")

    def _start(self):
        """Start under self.lock, after the previous owner has exited."""
        if self.process is not None and self.process.poll() is None:
            raise Pending("USB scan ownership restoration pending")
        self._disconnect()
        parent, child = socket.socketpair()
        try:
            self.process = subprocess.Popen(
                [sys.executable, "-I", "-B", str(Path(__file__).resolve()), "--worker", str(child.fileno())] +
                ([self.journal_key] if self.journal_key is not None else []),
                pass_fds=(child.fileno(),), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, start_new_session=True)
            self.sock = parent
        except BaseException:
            parent.close()
            raise
        finally:
            child.close()
        parent.settimeout(RPC_TIMEOUT + 15)

    def restore(self, recording=False):
        """Recover only. A failed split must not reacquire Managed=False on retry.

        The coordinator invokes this off the UI thread. A living uncertain
        worker gets EOF so it can drain; a later call recovers its durable state.
        """
        with self.lock:
            if self.state in ("fallback", "restored"):
                self._disconnect()
                self._reap()
                return True
            if self.state == "pending" and self.process is not None and self.process.poll() is None:
                self._disconnect()
                self._reap()
                return False
            try:
                if self.sock is None or self.process is None or self.process.poll() is not None:
                    self._start()
                self._call({"cmd": "close", "recording": bool(recording)})
            except Declined:
                pass  # The worker explicitly confirmed safe fallback.
            except (Pending, OSError, ValueError):
                self.state = "pending"
            finally:
                self._disconnect()
                self._reap()
            return self.state in ("fallback", "restored")

    def request(self, command, timeout=None, **args):
        if command != "scan" or args.get("iface") != self.iface or set(args) != {"iface", "freqs"}:
            raise helper_client.HelperError("Invalid managed scan request")
        with self.lock:
            try:
                self._tune()
                return self._call({"cmd": "scan", "freqs": args["freqs"]})
            except (Pending, Declined) as exc:
                raise helper_client.HelperError(self.failure_message() if self.last_failure else str(exc)) from None

    def _disconnect(self):
        if self.sock is not None:
            self.sock.close()
            self.sock = None

    def _reap(self):
        if self.process is not None and self.process is not self._waiting_process:
            wait = getattr(self.process, "wait", None)
            if wait is not None:
                self._waiting_process = self.process
                threading.Thread(target=wait, daemon=True, name="managed-scan-exit").start()

    def close(self, recording=False):
        with self.lock:
            try:
                if self.sock is not None and self.state not in ("fallback", "restored", "pending"):
                    self._call({"cmd": "close", "recording": bool(recording)})
            finally:
                self._disconnect()
                self._reap()
            return self.state in ("fallback", "restored")


def recovery_rows(directory=None, boot=None):
    """Read only an existing private journal; never create or lock one on startup."""
    directory = Path(directory) if directory is not None else Path(tempfile.gettempdir()) / (
        "quartermaster-managed-scan-%d" % os.getuid())
    try:
        info = directory.lstat()
    except FileNotFoundError:
        return []
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise Pending("USB scan recovery state unavailable")
    try:
        fd = os.open(directory / "state.json", os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return []
    with os.fdopen(fd, "r") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise Pending("USB scan recovery state unavailable")
        data = json.loads(handle.read(65537))
    current = boot if boot is not None else Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    if not isinstance(data, dict) or not isinstance(data.get("boot"), str) or not data["boot"]:
        raise Pending("USB scan recovery state invalid")
    if data["boot"] != current:
        return []
    rows = data.get("leases") if isinstance(data, dict) else None
    if not isinstance(rows, list) or len(rows) > 1 or any(not Lease.valid(row) for row in rows):
        raise Pending("USB scan recovery state invalid")
    return rows


class Recovery:
    """Startup recovery independent of the new drive's optional scan assignment.

    Only the old physical adapter is blocked by a valid journal. An unreadable
    journal blocks external USB scanning conservatively, leaving built-in
    connectivity, Bluetooth, Scout and GPS untouched.
    """

    RETRY = 2.0

    def __init__(self, *, read_rows=None, identity=None, proxy_factory=None, clock=time.monotonic,
                 recording=True, selected=()):
        self.clock, self.identity = clock, identity or ac.System().identity
        self.recording = False
        self.lock, self.thread = threading.Lock(), None
        self.last, self.closed, self.unknown = None, False, False
        self.rows, self.proxy = [], None
        self.status = "clear"
        try:
            self.rows = (read_rows or recovery_rows)()
        except (OSError, ValueError, Pending):
            self.unknown, self.status = True, "recovery-unavailable"
            return
        if self.rows:
            self.recording = bool(recording and any(row["iface"] in selected for row in self.rows))
            self.proxy = (proxy_factory or Proxy)("")
            self.status = "pending"
            self._schedule()

    def _restore(self):
        restored = False
        try:
            restored = self.proxy.restore(recording=self.recording)
        except Exception:
            pass  # A durable journal, not an exception, determines future recovery.
        finally:
            with self.lock:
                self.status = "restored" if restored else "pending"
                self.last = self.clock()

    def _schedule(self):
        with self.lock:
            if (self.closed or self.proxy is None or self.status == "restored" or
                    (self.thread is not None and self.thread.is_alive()) or
                    (self.last is not None and self.clock() - self.last < self.RETRY)):
                return
            self.thread = threading.Thread(target=self._restore, daemon=True, name="managed-scan-recovery")
            self.thread.start()

    def blocked(self, adapter):
        if self.unknown:
            return adapter.get("external") is True
        self._schedule()
        if self.status == "restored":
            return False
        name = adapter.get("interface")
        for row in self.rows:
            if row["iface"] == name:
                try:
                    identity = self.identity(name)
                except (OSError, ValueError):
                    identity = None
                return identity is None or identity == row["identity"]
        return False

    def close(self):
        with self.lock:
            if self.closed:
                return
            self.closed = True
            self.recording = False
            if self.proxy is None or self.status == "restored":
                return
            previous = self.thread

            def finish():
                if previous is not None:
                    previous.join()
                # The previous cleanup may have been waiting for the drive's
                # Autoconnect guard. Let its child release the journal lock,
                # then recover with the drive stopped instead of reacquiring.
                process = getattr(self.proxy, "process", None)
                if process is not None and process.poll() is None:
                    try:
                        process.wait(timeout=RPC_TIMEOUT * 3 + 30)
                    except (OSError, subprocess.TimeoutExpired):
                        return  # Keep the durable journal for the next startup.
                if self.status != "restored":
                    self._restore()
            self.thread = threading.Thread(target=finish, daemon=True, name="managed-scan-stop")
            self.thread.start()


if __name__ == "__main__" and len(sys.argv) in (3, 4) and sys.argv[1] == "--worker":
    worker(int(sys.argv[2]), sys.argv[3] if len(sys.argv) == 4 else None)
