"""Home Wi-Fi: joining a network with the built-in Wi-Fi, so logs can upload.

Everything goes through NetworkManager over D-Bus, as the system's own Wi-Fi settings do. The password is handed to
NetworkManager inside the settings of the new network and nowhere else: it is never on a command line, in
Quartermaster's files or in a log, and NetworkManager keeps it where it keeps every other Wi-Fi password.

Only the built-in Wi-Fi is ever used, and every network joined here is tied to it, so a USB adapter is never taken
from scanning or from Deep scan. Networks joined here are named "Quartermaster: <name>"; only those can be forgotten
here. A network set up elsewhere, in the CardputerZero's settings, Raspberry Pi Imager or nmtui, is shown and can be
joined, but is never changed or removed.

Nothing here scans: the networks shown are the ones NetworkManager already heard. Every call can block for a moment,
so the screen calls them from a worker thread (see Service).
"""

import threading
import time
import uuid as uuidlib

from quartermaster.system import hardware

PREFIX = "Quartermaster: "
NM = "org.freedesktop.NetworkManager"
NM_PATH = "/org/freedesktop/NetworkManager"
SETTINGS_PATH = "/org/freedesktop/NetworkManager/Settings"
PROPS = "org.freedesktop.DBus.Properties"
JOIN_SECONDS = 40.0
PERMISSIONS = ("org.freedesktop.NetworkManager.network-control",
               "org.freedesktop.NetworkManager.settings.modify.system")

# NetworkManager's device states and the reasons a join fails.
DEVICE_UNAVAILABLE, DEVICE_DISCONNECTED, DEVICE_ACTIVATED, DEVICE_FAILED = 20, 30, 100, 120
ACTIVE_ACTIVATED, ACTIVE_DEACTIVATED = 2, 4
WRONG_PASSWORD = {7, 8, 9, 10, 11}
NOT_FOUND = {53, 70}
# Security an access point offers: its RSN and WPA key management bits.
PSK, EAP, SAE, OWE = 0x100, 0x200, 0x400, 0x800

OPEN, PERSONAL, WPA3, ENTERPRISE, WEP, ENHANCED_OPEN = "open", "psk", "sae", "enterprise", "wep", "owe"
SECURITY_WORDS = {OPEN: "Open", PERSONAL: "WPA2", WPA3: "WPA3", ENTERPRISE: "Enterprise", WEP: "WEP",
                  ENHANCED_OPEN: "Open"}
SUPPORTED = {OPEN, PERSONAL, WPA3, ENHANCED_OPEN}
NEEDS_PASSWORD = {PERSONAL, WPA3}


class Refused(Exception):
    """A join or forget that cannot be done, with words for the screen."""


def security_of(flags, wpa, rsn):
    keys = wpa | rsn
    if keys & EAP:
        return ENTERPRISE
    if keys & PSK:
        return PERSONAL
    if keys & SAE:
        return WPA3
    if keys & OWE:
        return ENHANCED_OPEN
    if flags & 0x1:
        return WEP
    return OPEN


def password_problem(security, password):
    """Words for a password NetworkManager would refuse, or ""."""
    if security not in NEEDS_PASSWORD:
        return ""
    if security == WPA3:
        return "" if 1 <= len(password) <= 128 else "Type the password."
    if len(password) == 64 and all(ch in "0123456789abcdefABCDEF" for ch in password):
        return ""
    if not 8 <= len(password) <= 63:
        return "A Wi-Fi password is 8 to 63 characters."
    if not all(32 <= ord(ch) < 127 for ch in password):
        return "A Wi-Fi password uses plain letters, numbers and symbols only."
    return ""


def ssid_text(raw):
    return bytes(int(b) for b in raw).decode("utf-8", errors="replace")


def builtin_interface(adapters=None):
    """The built-in Wi-Fi's interface, or None: the one Wi-Fi interface that is not on USB."""
    adapters = hardware.wifi_adapters() if adapters is None else adapters
    builtin = [a["interface"] for a in adapters if not a.get("external")]
    return builtin[0] if len(builtin) == 1 else None


class HomeWifi:
    """NetworkManager, for the built-in Wi-Fi only. Every method blocks: call it from a worker thread."""

    def __init__(self, bus=None, interface=None, clock=time.monotonic, sleep=time.sleep):
        self._bus, self._interface = bus, interface
        self.clock, self.sleep = clock, sleep

    # D-Bus plumbing.

    def bus(self):
        if self._bus is None:
            import dbus
            self.dbus = dbus
            self._bus = dbus.SystemBus()
        return self._bus

    def _object(self, path):
        return self.bus().get_object(NM, path)

    def _call(self, path, interface, method, *args):
        return getattr(self._object(path), method)(*args, dbus_interface=interface)

    def _get(self, path, interface, name):
        return self._call(path, PROPS, "Get", interface, name)

    def _all(self, path, interface):
        return self._call(path, PROPS, "GetAll", interface)

    def interface(self):
        return self._interface or builtin_interface()

    def device(self):
        name = self.interface()
        if name is None:
            raise Refused("No built-in Wi-Fi found.")
        try:
            return self._call(NM_PATH, NM, "GetDeviceByIpIface", name)
        except Exception:
            raise Refused("NetworkManager does not have the built-in Wi-Fi.") from None

    # What can be done.

    def allowed(self):
        """Whether NetworkManager lets Quartermaster join and save networks without asking for a password."""
        try:
            permissions = self._call(NM_PATH, NM, "GetPermissions")
        except Exception:
            return False
        return all(str(permissions.get(action, "")) == "yes" for action in PERMISSIONS)

    # What is there.

    def status(self):
        """{"state": "connected"|"joining"|"off"|"disconnected"|"none", "ssid": ..., "address": ...}"""
        try:
            device = self.device()
        except Refused:
            return {"state": "none", "ssid": "", "address": ""}
        dev = self._all(device, NM + ".Device")
        state = int(dev.get("State", 0))
        ssid = address = ""
        if state == DEVICE_ACTIVATED or 40 <= state < DEVICE_ACTIVATED:
            ap = str(self._get(device, NM + ".Device.Wireless", "ActiveAccessPoint"))
            if ap and ap != "/":
                ssid = ssid_text(self._get(ap, NM + ".AccessPoint", "Ssid"))
            ip4 = str(dev.get("Ip4Config", "/"))
            if ip4 != "/":
                data = self._get(ip4, NM + ".IP4Config", "AddressData")
                address = str(data[0]["address"]) if data else ""
        if state == DEVICE_ACTIVATED:
            word = "connected"
        elif 40 <= state < DEVICE_ACTIVATED:
            word = "joining"
        elif state <= DEVICE_UNAVAILABLE:
            word = "off"
        else:
            word = "disconnected"
        return {"state": word, "ssid": ssid, "address": address}

    def saved(self):
        """Every saved Wi-Fi network the built-in Wi-Fi may use: {"path", "id", "ssid", "ours"}."""
        name = self.interface()
        found = []
        for path in self._call(SETTINGS_PATH, NM + ".Settings", "ListConnections"):
            try:
                settings = self._call(path, NM + ".Settings.Connection", "GetSettings")
            except Exception:
                continue
            connection = settings.get("connection", {})
            if str(connection.get("type", "")) != "802-11-wireless":
                continue
            wireless = settings.get("802-11-wireless", {})
            if str(wireless.get("mode", "infrastructure")) != "infrastructure":
                continue
            bound = str(connection.get("interface-name", ""))
            if bound and bound != name:
                continue
            ident = str(connection.get("id", ""))
            found.append({"path": str(path), "id": ident, "ssid": ssid_text(wireless.get("ssid", b"")),
                          "ours": ident.startswith(PREFIX)})
        return found

    def networks(self):
        """The networks the built-in Wi-Fi heard last, strongest first, one row per name."""
        device = self.device()
        best = {}
        for ap in self._call(device, NM + ".Device.Wireless", "GetAllAccessPoints"):
            try:
                props = self._all(ap, NM + ".AccessPoint")
            except Exception:
                continue
            ssid = ssid_text(props.get("Ssid", b""))
            if not ssid.strip():
                continue
            row = {"ssid": ssid, "signal": int(props.get("Strength", 0)),
                   "security": security_of(int(props.get("Flags", 0)), int(props.get("WpaFlags", 0)),
                                           int(props.get("RsnFlags", 0))),
                   "ghz": 2.4 if int(props.get("Frequency", 0)) < 3000 else
                   5 if int(props.get("Frequency", 0)) < 5925 else 6}
            if ssid not in best or row["signal"] > best[ssid]["signal"]:
                best[ssid] = row
        return sorted(best.values(), key=lambda row: (-row["signal"], row["ssid"].lower()))

    # Joining and forgetting.

    def join_saved(self, path):
        """Join a saved network as it is."""
        device = self.device()
        active = self._call(NM_PATH, NM, "ActivateConnection", path, device, "/")
        return self._wait(device, active)

    def join(self, ssid, security, password="", hidden=False):
        """Save a new network for the built-in Wi-Fi and join it. A network that does not answer is not kept; one
        that does takes the place of the one Quartermaster saved for that name before."""
        import dbus
        if security not in SUPPORTED:
            raise Refused("%s networks cannot be joined here." % SECURITY_WORDS.get(security, "These"))
        problem = password_problem(security, password)
        if problem:
            raise Refused(problem)
        raw = ssid.encode("utf-8")
        if not 1 <= len(raw) <= 32:
            raise Refused("A Wi-Fi name is 1 to 32 characters.")
        device = self.device()
        settings = {
            "connection": {"id": PREFIX + ssid, "uuid": str(uuidlib.uuid4()), "type": "802-11-wireless",
                           "interface-name": self.interface(), "autoconnect": dbus.Boolean(True)},
            "802-11-wireless": {"ssid": dbus.ByteArray(raw), "mode": "infrastructure",
                                "hidden": dbus.Boolean(bool(hidden))},
            "ipv4": {"method": "auto"},
            "ipv6": {"method": "auto"},
        }
        if security in (PERSONAL, WPA3):
            settings["802-11-wireless-security"] = {"key-mgmt": "wpa-psk" if security == PERSONAL else "sae",
                                                    "psk": password}
        elif security == ENHANCED_OPEN:
            settings["802-11-wireless-security"] = {"key-mgmt": "owe"}
        before = [row for row in self.saved() if row["ours"] and row["ssid"] == ssid]
        try:
            path, active = self._call(NM_PATH, NM, "AddAndActivateConnection",
                                      dbus.Dictionary(settings, signature="sa{sv}"), device, "/")
        except Exception as exc:
            raise Refused(self._refusal(exc)) from None
        finally:
            settings = password = None
        try:
            self._wait(device, active)
        except Refused:
            self._delete(path)
            raise
        for row in before:
            if row["path"] != str(path):
                self._delete(row["path"])
        return True

    def forget(self, path):
        row = next((row for row in self.saved() if row["path"] == path), None)
        if row is None:
            return
        if not row["ours"]:
            raise Refused("This network was set up outside Quartermaster.")
        self._delete(path)

    def _delete(self, path):
        try:
            self._call(path, NM + ".Settings.Connection", "Delete")
        except Exception:
            pass

    @staticmethod
    def _refusal(exc):
        name = getattr(exc, "get_dbus_name", lambda: "")() or ""
        if "PermissionDenied" in name or "NotAuthorized" in name or "AccessDenied" in name:
            return "Quartermaster may not change Wi-Fi here."
        return "NetworkManager could not join it."

    def _wait(self, device, active):
        """Wait until the join is through or has failed, and say which."""
        deadline = self.clock() + JOIN_SECONDS
        while self.clock() < deadline:
            try:
                state = int(self._get(active, NM + ".Connection.Active", "State"))
            except Exception:
                state = ACTIVE_DEACTIVATED
            if state == ACTIVE_ACTIVATED:
                return True
            if state == ACTIVE_DEACTIVATED:
                break
            self.sleep(0.25)
        else:
            raise Refused("No answer from the network.")
        try:
            reason = int(self._get(device, NM + ".Device", "StateReason")[1])
        except Exception:
            reason = 0
        if reason in WRONG_PASSWORD:
            raise Refused("Wrong password, or the network did not answer.")
        if reason in NOT_FOUND:
            raise Refused("The network is out of range.")
        raise Refused("Could not join the network.")


class Service:
    """Home Wi-Fi for the screen: what is there, read on a worker thread at most every few seconds, and one join
    or forget at a time, each on its own thread. The screen reads `view` and never waits."""

    EVERY = 3.0

    def __init__(self, wifi=None, clock=time.monotonic, on_change=None, on_joined=None):
        self.wifi = wifi or HomeWifi()
        self.clock = clock
        self.on_change = on_change or (lambda: None)
        self.on_joined = on_joined or (lambda: None)
        self.view = {"status": None, "networks": [], "saved": [], "allowed": None}
        self.busy = ""              # what is being done now, in words, or ""
        self.result = None          # (ok, words) of the last join or forget, until read
        self._read_at = None
        self._reading = False
        self._lock = threading.Lock()

    def refresh(self, force=False):
        """Read again in the background, if the last read is old."""
        with self._lock:
            if self._reading or (not force and self._read_at is not None and
                                 self.clock() - self._read_at < self.EVERY):
                return
            self._reading, self._read_at = True, self.clock()
        threading.Thread(target=self._read, daemon=True, name="home-wifi").start()

    def _read(self):
        view = dict(self.view)
        try:
            view["status"] = self.wifi.status()
            view["saved"] = self.wifi.saved()
            view["networks"] = self.wifi.networks() if view["status"]["state"] != "none" else []
            if view["allowed"] is None:
                view["allowed"] = self.wifi.allowed()
        except Exception:
            view["status"] = view["status"] or {"state": "none", "ssid": "", "address": ""}
        finally:
            self.view = view
            self._reading = False
            self.on_change()

    def _run(self, words, work, done):
        with self._lock:
            if self.busy:
                return False
            self.busy = words

        def run():
            try:
                work()
                self.result = (True, done)
                ok = True
            except Refused as exc:
                self.result, ok = (False, str(exc)), False
            except Exception:
                self.result, ok = (False, "NetworkManager could not do it."), False
            finally:
                self.busy = ""
            if ok and done.startswith("Joined"):
                self.on_joined()
            self.refresh(force=True)
            self.on_change()
        threading.Thread(target=run, daemon=True, name="home-wifi-join").start()
        return True

    def join(self, ssid, security, password="", hidden=False):
        return self._run("Joining %s…" % ssid, lambda: self.wifi.join(ssid, security, password, hidden),
                         "Joined %s" % ssid)

    def join_saved(self, row):
        return self._run("Joining %s…" % row["ssid"], lambda: self.wifi.join_saved(row["path"]),
                         "Joined %s" % row["ssid"])

    def forget(self, row):
        return self._run("Forgetting %s…" % row["ssid"], lambda: self.wifi.forget(row["path"]),
                         "Forgot %s" % row["ssid"])

    def take_result(self):
        result, self.result = self.result, None
        return result
