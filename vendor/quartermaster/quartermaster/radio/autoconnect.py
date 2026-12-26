"""Temporary NetworkManager device leases for disconnected USB scan adapters.

The ordinary user's worker owns the lease. EOF triggers restoration even if the
app dies; failed restoration remains journaled for the next guard start.
No profiles, managed state, connections, channels or scanner settings are changed.
"""

import json
import os
from pathlib import Path
import re
import select
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time

NM = "org.freedesktop.NetworkManager"
NM_PATH = "/org/freedesktop/NetworkManager"
DEVICE = NM + ".Device"
PROPERTIES = "org.freedesktop.DBus.Properties"
MAX_ADAPTERS = 8
MAX_MESSAGE = 4096
RECHECK = 15.0
NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,14}\Z")
OWNER = re.compile(r":[0-9]+\.[0-9]+\Z")
BUS_ID = re.compile(r"[0-9a-f]{32}\Z")
OBJECT = re.compile(r"/org/freedesktop/NetworkManager/Devices/[0-9]+\Z")


class Unavailable(Exception):
    """A fixed, non-sensitive failure suitable for the app's status."""


class BusGone(Exception):
    """The worker must exit rather than reuse checked names on a new bus."""


class System:
    def __init__(self, bus=None, net=Path("/sys/class/net")):
        self.bus, self.net = bus, net

    def call(self, owner, path, interface, method, signature="", *args):
        try:
            import dbus
            from dbus.lowlevel import MethodCallMessage
            if self.bus is None:
                self.bus = dbus.SystemBus(private=True)
                self.bus.set_exit_on_disconnect(False)
            if not self.bus.get_is_connected():
                raise BusGone
            message = MethodCallMessage(owner, path, interface, method)
            message.set_auto_start(False)
            # New messages have no interactive-authorization flag. Keep it explicit
            # on bindings that expose that flag; never invoke a Polkit agent.
            if hasattr(message, "set_allow_interactive_authorization"):
                message.set_allow_interactive_authorization(False)
            message.append(*args, signature=signature)
            reply = self.bus.send_message_with_reply_and_block(message, 2.0)
            if reply.get_type() == dbus.lowlevel.MESSAGE_TYPE_ERROR:
                raise Unavailable("NetworkManager control unavailable")
            values = reply.get_args_list()
            return values[0] if len(values) == 1 else values
        except BusGone:
            raise
        except Exception:
            if self.bus is not None and not self.bus.get_is_connected():
                raise BusGone from None
            raise Unavailable("NetworkManager control unavailable") from None

    def owner(self):
        value = self.call("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                          "GetNameOwner", "s", NM)
        if isinstance(value, str) and OWNER.fullmatch(value):
            return str(value)
        raise Unavailable("NetworkManager not available")

    def bus_id(self):
        value = self.call("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "GetId")
        if isinstance(value, str) and BUS_ID.fullmatch(value):
            return str(value)
        raise Unavailable("System bus unavailable")

    def identity(self, iface):
        if not isinstance(iface, str) or not NAME.fullmatch(iface):
            return None
        try:
            node = self.net / iface
            if not (node / "phy80211").exists():
                return None
            device = (node / "device").resolve(strict=True)
            if not any((p / "idVendor").is_file() for p in (device, *device.parents)):
                return None
            return [str(device), node.stat().st_ino, int((node / "ifindex").read_text().strip())]
        except (OSError, ValueError):
            return None

    def present(self, iface):
        return (self.net / iface).exists()

    def phy(self, iface):
        """Current kernel wireless identity, independent of an interface's reusable name."""
        if not isinstance(iface, str) or not NAME.fullmatch(iface):
            return None
        try:
            value = (self.net / iface / "phy80211" / "name").read_text().strip()
            return value if re.fullmatch(r"phy[0-9]+", value) else None
        except OSError:
            return None

    def managed_scan_reserved(self, iface, identity):
        """Only our durable, same-boot USB lease permits holding an unmanaged radio."""
        try:
            # The worker is also a standalone isolated script.
            if __name__ == "__main__":
                package = str(Path(__file__).resolve().parents[2])
                if package not in sys.path:
                    sys.path.insert(0, package)
            from quartermaster.radio.managed_scan import recovery_rows
            return any(row["iface"] == iface and row["identity"] == identity for row in recovery_rows())
        except (OSError, ValueError, RuntimeError, ImportError):
            return False

    def routed(self, iface):
        """Protect externally configured default routes too, including IPv6."""
        try:
            for row in Path("/proc/net/route").read_text().splitlines()[1:]:
                parts = row.split()
                if len(parts) >= 8 and parts[0] == iface and parts[1] == parts[7] == "00000000":
                    return True
            for row in Path("/proc/net/ipv6_route").read_text().splitlines():
                parts = row.split()
                if len(parts) >= 10 and parts[-1] == iface and parts[0] == "0" * 32 and parts[1] == "00":
                    return True
        except OSError:
            return True  # Unknown routing is not permission to reserve an adapter.
        return False

    def path(self, owner, iface):
        value = self.call(owner, NM_PATH, NM, "GetDeviceByIpIface", "s", iface)
        if isinstance(value, str) and OBJECT.fullmatch(value):
            return str(value)
        raise Unavailable("Adapter unavailable")

    def properties(self, owner, path):
        items = self.call(owner, path, PROPERTIES, "GetAll", "s", DEVICE)
        try:
            fields = {name: items[name] for name in
                      ("Interface", "State", "Managed", "Autoconnect", "DeviceType", "ActiveConnection")}
            if (not isinstance(fields["Interface"], str) or not isinstance(fields["State"], int) or
                    not isinstance(fields["DeviceType"], int) or not isinstance(fields["Managed"], int) or
                    fields["Managed"] not in (0, 1) or not isinstance(fields["Autoconnect"], int) or
                    fields["Autoconnect"] not in (0, 1) or not isinstance(fields["ActiveConnection"], str)):
                raise ValueError
            for name in ("Managed", "Autoconnect"):
                fields[name] = bool(fields[name])
            return fields
        except (KeyError, IndexError, TypeError, ValueError):
            raise Unavailable("Adapter state unavailable") from None

    def set_autoconnect(self, owner, path, enabled, bus_id):
        if not BUS_ID.fullmatch(bus_id) or self.bus_id() != bus_id:
            raise Unavailable("System bus identity unavailable")
        # This private connection is never reconnected in-place: names cannot be
        # recycled on a restarted bus between this check and the actual write.
        self.call(owner, path, PROPERTIES, "Set", "ssv", DEVICE, "Autoconnect", bool(enabled))

    def set_managed(self, owner, path, enabled, bus_id):
        """Runtime ownership only; the separate managed-scan worker owns its recovery journal."""
        if not BUS_ID.fullmatch(bus_id) or self.bus_id() != bus_id:
            raise Unavailable("System bus identity unavailable")
        self.call(owner, path, PROPERTIES, "Set", "ssv", DEVICE, "Managed", bool(enabled))

    def close(self):
        if self.bus is not None:
            self.bus.close()


class Journal:
    """One private journal and lock per user; never a saved NetworkManager profile."""

    def __init__(self, directory=None):
        import fcntl
        self.directory = Path(directory or (Path(tempfile.gettempdir()) / ("quartermaster-autoconnect-%d" % os.getuid())))
        self.directory.mkdir(mode=0o700, exist_ok=True)
        info = self.directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise Unavailable("Recovery directory unavailable")
        self.fd = os.open(self.directory / "lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BaseException:
            os.close(self.fd)
            raise
        self.path = self.directory / "state.json"
        self.boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()

    def read(self):
        try:
            fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW)
        except FileNotFoundError:
            return []
        with os.fdopen(fd, "r") as handle:
            data = json.loads(handle.read(65537))
        if not isinstance(data, dict) or data.get("boot") != self.boot:
            return []
        rows = data.get("leases")
        if not isinstance(rows, list) or len(rows) > MAX_ADAPTERS:
            raise Unavailable("Recovery state invalid")
        return rows

    def write(self, rows):
        fd, name = tempfile.mkstemp(prefix="state-", dir=self.directory)
        try:
            with os.fdopen(fd, "w") as handle:
                json.dump({"boot": self.boot, "leases": rows}, handle, separators=(",", ":"))
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(name, self.path)
        finally:
            try:
                os.unlink(name)
            except FileNotFoundError:
                pass

    def close(self):
        os.close(self.fd)


class Backend:
    def __init__(self, system, journal):
        self.system, self.journal = system, journal
        self.leases = {}
        self.last = {}
        self.exempt = {}
        self.status = {}
        for row in journal.read():
            if not self._valid(row):
                raise Unavailable("Recovery state invalid")
            self.leases[row["iface"]] = row
        self.restore()
        self.recovering = bool(self.leases)

    @staticmethod
    def _valid(row):
        return (isinstance(row, dict) and isinstance(row.get("iface"), str) and NAME.fullmatch(row["iface"]) and
                isinstance(row.get("owner"), str) and OWNER.fullmatch(row["owner"]) and
                isinstance(row.get("bus_id"), str) and BUS_ID.fullmatch(row["bus_id"]) and
                isinstance(row.get("path"), str) and OBJECT.fullmatch(row["path"]) and row.get("original") is True and
                isinstance(row.get("identity"), list) and len(row["identity"]) == 3)

    def _save(self):
        self.journal.write(list(self.leases.values()))

    def _release(self, iface):
        row = self.leases[iface]
        identity = self.system.identity(iface)
        restored = False
        if identity is None and self.system.present(iface):
            raise Unavailable("Adapter identity unavailable")
        if (identity == row["identity"] and self.system.bus_id() == row["bus_id"] and
                self.system.owner() == row["owner"]):
            props = self.system.properties(row["owner"], row["path"])
            if props["Interface"] != iface:
                raise Unavailable("Adapter identity changed")
            if props["Autoconnect"] is False:
                if self.system.identity(iface) != row["identity"]:
                    raise Unavailable("Adapter identity changed")
                self.system.set_autoconnect(row["owner"], row["path"], row["original"], row["bus_id"])
                if self.system.properties(row["owner"], row["path"])["Autoconnect"] is not True:
                    raise Unavailable("Connection restore pending")
            restored = True
        del self.leases[iface]
        self._save()
        self.status[iface] = "restored" if restored else "unavailable"

    def restore(self):
        for iface in list(self.leases):
            try:
                self._release(iface)
            except (Unavailable, OSError, ValueError):
                self.status[iface] = "restore-pending"

    def sync(self, interfaces, now=None):
        now = time.monotonic() if now is None else now
        wanted = list(dict.fromkeys(n for n in interfaces if isinstance(n, str) and NAME.fullmatch(n)))[:MAX_ADAPTERS]
        if self.recovering:
            self.restore()
            self.recovering = bool(self.leases)
            if self.recovering:
                return {iface: "restore-pending" for iface in wanted}
        for iface in list(self.leases):
            if iface not in wanted:
                try:
                    self._release(iface)
                    self.status.pop(iface, None)
                except (Unavailable, OSError, ValueError):
                    self.status[iface] = "restore-pending"
        for iface in wanted:
            identity = self.system.identity(iface)
            previous = self.last.get(iface)
            if previous and previous[0] == identity and now - previous[1] < RECHECK:
                continue
            self.last[iface] = (identity, now)
            try:
                self.status[iface] = self._hold(iface, identity)
            except (Unavailable, OSError, ValueError):
                self.status[iface] = "error"
        for iface in list(self.status):
            if iface not in wanted and iface not in self.leases:
                self.status.pop(iface, None)
                self.last.pop(iface, None)
        return dict(self.status)

    def _hold(self, iface, identity):
        if identity is None:
            if iface in self.leases:
                if self.system.present(iface):
                    return "error"
                self._release(iface)
            return "unavailable"
        owner = self.system.owner()
        bus_id = self.system.bus_id()
        row = self.leases.get(iface)
        if row and (row["identity"] != identity or row["owner"] != owner or row["bus_id"] != bus_id):
            del self.leases[iface]
            self._save()
            row = None
        path = self.system.path(owner, iface)
        if row and row["path"] != path:
            del self.leases[iface]
            self._save()
            row = None
        props = self.system.properties(owner, path)
        if props["Interface"] != iface or props["DeviceType"] != 2 or self.system.identity(iface) != identity:
            return "unavailable"
        reserved = (not props["Managed"] and
                    getattr(self.system, "managed_scan_reserved", lambda *_: False)(iface, identity))
        if not props["Managed"] and not reserved:
            return "unmanaged"
        idle_state = 10 if reserved else 30
        if self.exempt.get(iface) == identity:
            return "user-override" if props["Autoconnect"] else "already-blocked"
        if props["State"] != idle_state or props["ActiveConnection"] != "/" or self.system.routed(iface):
            # A user is allowed to connect. Do not fight that choice or disconnect it.
            if row and props["Autoconnect"] is True:
                del self.leases[iface]
                self._save()
                self.exempt[iface] = identity
            return "connected" if (40 <= props["State"] <= 110 or props["ActiveConnection"] != "/" or
                                   self.system.routed(iface)) else "unavailable"
        if props["Autoconnect"] is False:
            if not row:
                self.exempt[iface] = identity
            elif not row.get("applied"):
                row["applied"] = True
                self._save()
            return "held" if row else "already-blocked"
        if row and row.get("applied"):
            # External/manual re-enabling wins for the rest of this drive.
            del self.leases[iface]
            self._save()
            self.exempt[iface] = identity
            return "user-override"
        previous_row = row
        row = {"iface": iface, "identity": identity, "owner": owner, "bus_id": bus_id,
               "path": path, "original": True, "applied": False}
        self.leases[iface] = row
        try:
            self._save()  # Write before mutation, including uncertain timeout outcomes.
        except (OSError, ValueError):
            if previous_row is None:
                del self.leases[iface]
            else:
                self.leases[iface] = previous_row
            raise
        if self.system.identity(iface) != identity or self.system.routed(iface):
            del self.leases[iface]
            self._save()
            return "connected"
        self.system.set_autoconnect(owner, path, False, bus_id)
        after = self.system.properties(owner, path)
        if after["State"] != idle_state or after["ActiveConnection"] != "/":
            self._release(iface)
            self.exempt[iface] = identity
            return "connected"
        if after["Autoconnect"] is False:
            row["applied"] = True
            self._save()
        return "held" if after["Autoconnect"] is False else "error"


def _serve(sock, backend):
    """One bounded request at a time; EOF is the authoritative lease lifetime."""
    pending = b""
    try:
        while True:
            data = sock.recv(MAX_MESSAGE + 1)
            if not data:
                return
            pending += data
            if len(pending) > MAX_MESSAGE:
                return
            if b"\n" not in pending:
                continue
            raw, pending = pending.split(b"\n", 1)
            value = json.loads(raw)
            if value == {"close": True}:
                backend.restore()
                reply = dict(backend.status)
                sock.sendall(json.dumps(reply, separators=(",", ":")).encode() + b"\n")
                return
            if not isinstance(value, list) or len(value) > MAX_ADAPTERS:
                return
            reply = backend.sync(value)
            sock.sendall(json.dumps(reply, separators=(",", ":")).encode() + b"\n")
    finally:
        backend.restore()


def _worker(fd):
    sock = socket.socket(fileno=fd)
    journal = system = None
    def stopping(*_):
        raise SystemExit
    signal.signal(signal.SIGTERM, stopping)
    signal.signal(signal.SIGINT, stopping)
    try:
        journal = Journal()
        system = System()
        backend = Backend(system, journal)
        _serve(sock, backend)
    except (OSError, Unavailable, BusGone, ValueError):
        pass
    finally:
        sock.close()
        if journal is not None:
            journal.close()
        if system is not None:
            system.close()


class Guard:
    """Nonblocking coordinator, separate from the scanner and radio helper."""

    def __init__(self):
        self._status = {}
        self._wanted = []
        self._excess = []
        self._lock = threading.Lock()
        self._changed = threading.Event()
        self._closed = threading.Event()
        self._thread = self._sock = self._process = None
        self._attempts, self._next_start = 0, 0.0

    @property
    def status(self):
        with self._lock:
            return dict(self._status)

    def sync(self, adapters):
        wanted = list(dict.fromkeys(a.get("interface") for a in adapters if a.get("external") is True and
                                   isinstance(a.get("interface"), str) and NAME.fullmatch(a["interface"])))
        with self._lock:
            if self._closed.is_set():
                return
            self._wanted, self._excess = wanted[:MAX_ADAPTERS], wanted[MAX_ADAPTERS:]
            for iface in self._wanted:
                self._status.setdefault(iface, "pending")
            self._status.update({iface: "unavailable" for iface in self._excess})
            if (wanted and (self._thread is None or not self._thread.is_alive()) and
                    self._attempts < 4 and time.monotonic() >= self._next_start):
                self._attempts += 1
                self._next_start = time.monotonic() + RECHECK * (2 ** (self._attempts - 1))
                self._thread = threading.Thread(target=self._run, daemon=True, name="usb-autoconnect")
                self._thread.start()
        self._changed.set()

    def _run(self):
        sock = child = None
        try:
            if sys.platform != "linux":
                raise Unavailable("NetworkManager unavailable")
            sock, child = socket.socketpair()
            with self._lock:
                self._sock = sock
            self._process = subprocess.Popen([sys.executable, "-I", "-B", str(Path(__file__).resolve()),
                                               "--worker", str(child.fileno())], pass_fds=(child.fileno(),),
                                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                              stderr=subprocess.DEVNULL, start_new_session=True)
            child.close()
            child = None
            sock.settimeout(1)
            while True:
                self._changed.wait(RECHECK)
                self._changed.clear()
                with self._lock:
                    wanted = list(self._wanted)
                closing = self._closed.is_set()
                sock.sendall(json.dumps({"close": True} if closing else wanted).encode() + b"\n")
                data = b""
                deadline = time.monotonic() + 150  # Bounded commands for up to eight adapters.
                while b"\n" not in data:
                    if time.monotonic() >= deadline:
                        raise Unavailable("Connection guard timed out")
                    ready, _, _ = select.select([sock], [], [], .25)
                    if not ready:
                        continue
                    chunk = sock.recv(MAX_MESSAGE + 1)
                    if not chunk:
                        raise Unavailable("Connection guard stopped")
                    data += chunk
                    if len(data) > MAX_MESSAGE:
                        raise Unavailable("Invalid connection guard status")
                status = json.loads(data)
                if not isinstance(status, dict):
                    raise Unavailable("Invalid connection guard status")
                with self._lock:
                    if self._closed.is_set() and not closing:
                        status = {iface: "restore-pending" for iface in status}
                    self._status = dict(status, **{iface: "unavailable" for iface in self._excess})
                if closing:
                    return
        except (OSError, Unavailable, ValueError):
            with self._lock:
                self._status = {iface: "restore-pending" if self._closed.is_set() else "error" for iface in self._wanted}
                self._status.update({iface: "unavailable" for iface in self._excess})
        finally:
            if child is not None:
                child.close()
            if sock is not None:
                sock.close()  # Worker restores independently; never kill it during restoration.
            if self._process is not None:
                try:
                    self._process.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    threading.Thread(target=self._process.wait, daemon=True, name="usb-autoconnect-exit").start()

    def close(self):
        self._closed.set()
        self._changed.set()
        with self._lock:
            self._status = {iface: "restore-pending" if self._process is not None and state in ("held", "pending", "error") else state
                            for iface, state in self._status.items()}
        if self._thread is not None and self._thread.ident is not None:
            self._thread.join(timeout=3)
        return self.status


if __name__ == "__main__" and len(sys.argv) == 3 and sys.argv[1] == "--worker":
    _worker(int(sys.argv[2]))
