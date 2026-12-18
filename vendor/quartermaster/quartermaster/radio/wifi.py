"""Wi-Fi scanning on every adapter at once.

Each adapter gets its own thread and scans all the bands it supports, so a
tri-band adapter covers 2.4, 5 and 6 GHz in one sweep while the built-in radio
keeps sweeping 2.4 GHz beside it. Results come from `iw` (true dBm, full
security details), and NetworkManager starts the sweep when the app is not
allowed to. The kernel says when a sweep is over, so the next one is asked for
as soon as NetworkManager takes it. Nothing here connects to a network or
probes one by name.
"""

import re
import shutil
import subprocess
import threading
import time

from quartermaster.system import faults


_SEEN = re.compile(r"\n\tlast seen: ([0-9]{1,12}) ms ago")
_SEEN_RAW = re.compile(rb"\n\tlast seen: ([0-9]{1,12}) ms ago")
# The lines of scan output that parse_iw_scan reads. A modern access point prints over a hundred lines, and all
# but a dozen of them are about data rates and antennas.
_READ = re.compile(r"BSS |[\t ]\s*(?:freq:|signal:|last seen:|SSID:|DS Parameter set: channel|\* primary channel:"
                   r"|RSN:|WPA:|WPS:|capability:)").match


_EVENT = re.compile(r"(?:\d+\.\d+: )?(\S+) \(phy #\d+\): scan (started|finished|aborted)").match
EVENT_POLL = 0.1
ASK_AGAIN = 4.0
HOLD_OFF = 1.6
HANDOVER = 2.0
LONGEST_SWEEP = 30.0
KEPT = 25.0
EVENTS_RETRY = 30.0


class ScanUnavailable(RuntimeError):
    pass


class ScanEvents:
    """The kernel's own word on when each radio starts and ends a sweep, as "iw event" prints it. Listening needs
    no privilege. While it cannot be read, start() says no and the scanners find the end of a sweep by polling."""

    spawn = staticmethod(subprocess.Popen)

    def __init__(self, popen=None, clock=time.monotonic):
        self.popen, self.clock = popen or self.spawn, clock
        self.lock = threading.Lock()
        self.child, self.tried, self.closed = None, None, False
        self.seen = {}

    def alive(self):
        child = self.child
        return child is not None and child.poll() is None

    def start(self):
        """Listen, unless that failed in the last half minute. Returns whether it listens now."""
        with self.lock:
            if self.alive():
                return True
            now = self.clock()
            if self.closed or (self.tried is not None and now - self.tried < EVENTS_RETRY):
                return False
            self.tried, self.seen = now, {}
            try:
                self.child = child = self.popen(["iw", "event"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                                stderr=subprocess.DEVNULL, text=True, errors="replace", bufsize=1)
            except (OSError, ValueError):
                self.child = None
                return False
        threading.Thread(target=self._read, args=(child,), daemon=True, name="wifi-events").start()
        return True

    def _read(self, child):
        try:
            for line in child.stdout:
                found = _EVENT(line)
                if found:
                    self.note(found.group(1), found.group(2))
        except Exception:
            faults.note("Reading the scan events of the kernel")
        with self.lock:
            if self.child is child:
                self.seen = {}

    def note(self, interface, kind):
        now = self.clock()
        with self.lock:
            entry = self.seen.setdefault(interface, [0, 0, None, None])
            if kind == "started":
                entry[0], entry[2], entry[3] = entry[0] + 1, now, now
            else:
                entry[1], entry[2] = entry[1] + 1, None

    def look(self, interface):
        """How many sweeps of the interface started and ended so far, and whether one is under way now. A sweep
        that has not ended after half a minute is taken as over: its end was missed."""
        with self.lock:
            starts, ends, since = self.seen.get(interface, (0, 0, None, None))[:3]
        return starts, ends, since is not None and self.clock() - since < LONGEST_SWEEP

    def ready_in(self, interface):
        """Seconds until NetworkManager takes a request for a sweep of the interface. It puts off a request that comes
        within a second and a half of the start of its last sweep, and with no connection it may keep it until it
        sweeps by itself, up to two minutes later."""
        with self.lock:
            began = self.seen.get(interface, (0, 0, None, None))[3]
        return 0.0 if began is None else max(0.0, began + HOLD_OFF - self.clock())

    def forget(self, interface):
        """Take the sweep under way as over: a scanner waited for its end as long as it waits for any sweep."""
        with self.lock:
            entry = self.seen.get(interface)
            if entry is not None:
                entry[2] = None

    def stop(self):
        with self.lock:
            child, self.child, self.closed = self.child, None, True
        if child is None:
            return
        try:
            child.terminate()
            child.wait(timeout=2)
        except (OSError, subprocess.SubprocessError):
            try:
                child.kill()
            except OSError:
                pass


def channel_of(freq):
    if not freq:
        return None
    if 2412 <= freq <= 2472:
        return (freq - 2407) // 5
    if freq == 2484:
        return 14
    if 5000 <= freq <= 5900:
        return (freq - 5000) // 5
    if freq == 5935:
        return 2
    if 5955 <= freq <= 7115:
        return (freq - 5950) // 5
    return None


def band_of(freq):
    if not freq:
        return ""
    return "2.4" if freq < 3000 else ("5" if freq < 5925 else "6")


def _word(text, index):
    words = text.split()
    return words[index] if -len(words) <= index < len(words) else ""


def _number(text, low, high):
    """A number within bounds, else None. Scan output carries text straight off the air: "inf" is a number too."""
    try:
        value = float(text)
    except ValueError:
        return None
    return value if low <= value <= high else None


def _unescape(text):
    """iw prints non-printable SSID bytes as \\xNN and a backslash as \\\\."""
    raw = bytearray()
    i = 0
    while i < len(text):
        if text[i] == "\\" and i + 1 < len(text):
            if text[i + 1] == "x" and i + 3 < len(text):
                try:
                    raw.append(int(text[i + 2:i + 4], 16))
                    i += 4
                    continue
                except ValueError:
                    pass
            elif text[i + 1] == "\\":
                raw.append(0x5C)
                i += 2
                continue
        raw.extend(text[i].encode("utf-8", "replace"))
        i += 1
    return raw.decode("utf-8", "replace")


AKM_NUMBERS = {13: "IEEE 802.1X", 19: "PSK", 20: "PSK", 24: "SAE", 25: "SAE"}


def capabilities(net):
    """The capability string WiGLE expects (Android style), e.g. [WPA2-PSK-CCMP][RSN-SAE-CCMP][ESS]."""
    parts = []

    def cipher(names):
        names = [n for n in names if n]
        if "CCMP" in names and "TKIP" in names:
            return "CCMP+TKIP"
        for want in ("GCMP-256", "CCMP-256", "GCMP", "CCMP", "TKIP"):
            if want in names:
                return want
        named = [n for n in names if re.fullmatch(r"[A-Za-z0-9-]{2,16}", n)]
        return named[0] if named else "CCMP"

    wpa, rsn = net.get("wpa"), net.get("rsn")
    if wpa:
        for suite in wpa.get("auth") or ["PSK"]:
            kind = "EAP" if suite.startswith(("IEEE 802.1X", "802.1X", "EAP")) else "PSK"
            parts.append("[WPA-%s-%s]" % (kind, cipher(wpa.get("pairwise", []))))
    if rsn:
        ciph = cipher(rsn.get("pairwise", []))
        for suite in rsn.get("auth") or ["PSK"]:
            upper = suite.upper()
            number = re.fullmatch(r"00-0F-AC:(\d+)", upper)
            if number:
                upper = AKM_NUMBERS.get(int(number.group(1)), upper)
            if "SAE" in upper:
                parts.append("[RSN-SAE-%s]" % ciph)
            elif "OWE" in upper:
                parts.append("[RSN-OWE-%s]" % ciph)
            elif "802.1X" in upper or "EAP" in upper or "SUITE-B" in upper or "SUITE B" in upper or "FILS" in upper:
                parts.append("[WPA2-EAP-%s]" % ciph)
            elif "PSK" in upper:
                parts.append("[WPA2-PSK-%s]" % ciph)
            else:
                parts.append("[RSN-%s-%s]" % (re.sub(r"[^A-Z0-9.]+", "_", upper)[:16], ciph))
    if not wpa and not rsn and net.get("privacy"):
        parts.append("[WEP]")
    if net.get("wps"):
        parts.append("[WPS]")
    parts.append("[IBSS]" if net.get("ibss") else "[ESS]")
    return "".join(dict.fromkeys(parts))


def security_label(net):
    """Short label for the live screen."""
    caps = net.get("capabilities") or capabilities(net)
    if "SAE" in caps:
        return "WPA3" if "PSK" not in caps else "WPA2/3"
    if "OWE" in caps:
        return "OWE"
    if "EAP" in caps:
        return "EAP"
    if "WPA2" in caps:
        return "WPA2"
    if "WPA-" in caps:
        return "WPA"
    if "WEP" in caps:
        return "WEP"
    if "[RSN-" in caps:
        return "WPA2"
    return "OPEN"


def recent(text, limit):
    """The blocks of a dump heard within limit ms, and those whose time parse_iw_scan might read another way. A
    crowded place lists hundreds of networks heard up to half a minute before, and reading them all costs the most."""
    blocks = text.split("\nBSS ")
    kept = [block for block in blocks[:1] if _heard_within(block, limit)]
    kept += ["\nBSS " + block for block in blocks[1:] if _heard_within(block, limit)]
    return "".join(kept)


def _heard_within(block, limit):
    seen = _SEEN.findall(block)
    return not seen or block.count("ms ago") != len(seen) or int(seen[-1]) <= limit


def parse_iw_scan(text):
    """Networks from `iw dev <if> scan` or `scan dump`, with everything WiGLE wants."""
    networks, current, block = [], None, None
    for line in text.split("\n"):
        if block is None and not _READ(line):
            continue
        if line.startswith("BSS "):
            match = re.match(r"BSS ((?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2})", line)
            if match:
                current = {"bssid": match.group(1).upper(), "ssid": "", "rssi": None, "channel": None,
                           "frequency": None, "privacy": False, "ibss": False, "wps": False, "wpa": None,
                           "rsn": None, "last_seen_ms": None, "hidden": False, "stamp": None}
                networks.append(current)
                block = None
                continue
            current = None
        if current is None or not line.startswith(("\t", " ")):
            continue
        stripped = line.strip()
        indent = len(line) - len(line.lstrip("\t "))
        if stripped.startswith("* ") and block is not None and indent >= 2:
            key, _, value = stripped[2:].partition(":")
            key, values = key.strip().lower(), value.split()
            if key == "pairwise ciphers":
                block["pairwise"] = values
            elif key == "group cipher":
                block["group"] = values
            elif key == "authentication suites":
                # "IEEE 802.1X" is one suite printed as two words.
                suites = re.findall(r"(?:FT/)?IEEE 802\.1X(?:/\S+)?|\S+", value.strip())
                block["auth"] = suites
            continue
        if not stripped.startswith("* "):
            block = None
        if stripped.startswith("freq:"):
            value = _number(_word(stripped, 1), 1, 99999)
            if value is not None:
                current["frequency"] = int(value)
        elif stripped.startswith("signal:"):
            value = _number(_word(stripped, 1), -200, 100)
            if value is not None:
                current["rssi"] = value
        elif stripped.startswith("last seen:"):
            match = re.search(r"\b([0-9]{1,12}) ms ago", stripped)
            if match:
                current["last_seen_ms"] = int(match.group(1))
            elif stripped.endswith("s [boottime]"):
                current["stamp"] = stripped[10:-12].strip()
        elif stripped.startswith("SSID:"):
            ssid = _unescape(line.split("SSID:", 1)[1].strip())
            if ssid.strip("\x00") == "":
                ssid = ""
            current["ssid"] = ssid[:32]
            current["hidden"] = ssid == ""
        elif stripped.startswith(("DS Parameter set: channel", "* primary channel:")):
            value = _number(_word(stripped, -1), 1, 233)
            if value is not None and (current["channel"] is None or stripped.startswith("DS")):
                current["channel"] = int(value)
        elif stripped.startswith("RSN:"):
            block = current["rsn"] = {"pairwise": [], "auth": []}
        elif stripped.startswith("WPA:"):
            block = current["wpa"] = {"pairwise": [], "auth": []}
        elif stripped.startswith("WPS:"):
            current["wps"] = True
        elif stripped.startswith("capability:"):
            current["privacy"] = "Privacy" in stripped
            current["ibss"] = "IBSS" in stripped
    for net in networks:
        # The frequency is authoritative; the DS channel can be wrong on 5/6 GHz.
        net["channel"] = channel_of(net["frequency"]) or net["channel"]
        net["band"] = band_of(net["frequency"])
        net["capabilities"] = capabilities(net)
        net["security"] = security_label(net)
    return networks


class AdapterScanner:
    """Scans one interface. `scan()` returns what was heard in this sweep and since the sweep before it. The kernel
    stamps each network with the moment its last frame was heard, so a network whose stamp has not changed since it
    was handed on is not handed on again."""

    def __init__(self, adapter, runner=subprocess.run, clock=time.monotonic):
        self.adapter = adapter
        self.interface = adapter["interface"]
        self.runner = runner
        self.clock = clock
        self.method = None
        self.last_error = ""
        self.sweeps = 0
        self.last_sweep_seconds = None
        self.direct = None          # None: untested, True: iw may trigger scans, False: use NetworkManager
        self.halt = threading.Event()
        self.sleep = self.halt.wait
        self.poll_seconds = 1.0
        self.sweep_timeout = 12.0
        self.events = None          # the kernel's scan events, when the fleet listens to them
        self.handover = None        # takes what a long sweep has heard so far, when the fleet gives one
        self.event_poll = EVENT_POLL
        self.blind = 0              # sweeps in a row that the events did not tell of: from two on, poll instead
        self._read_at = None
        self._handed = {}
        self._helper_error = ""
        self._direct_error = ""

    def _run(self, args, timeout=20, text=True):
        if not text:
            return self.runner(args, capture_output=True, timeout=timeout, check=False)
        return self.runner(args, capture_output=True, text=True, errors="replace", timeout=timeout, check=False)

    def scan(self):
        started = self.clock()
        if self.adapter.get("scan_error"):
            raise ScanUnavailable(self.adapter["scan_error"])
        freqs = self.adapter.get("scan_freqs")
        if freqs is not None and not freqs:
            raise ScanUnavailable("No enabled channels for the selected bands")
        text = None
        self._helper_error = ""
        helper = self.adapter.get("helper")
        if helper is not None:
            text = self._helper_sweep(helper)
        if text is None and not shutil.which("iw"):
            raise ScanUnavailable("The iw tool is missing")
        if text is None and self.direct is not False:
            # A direct trigger returns when the sweep ends, with fresh results. It needs
            # CAP_NET_ADMIN; without it NetworkManager triggers the sweep instead.
            command = ["iw", "dev", self.interface, "scan"]
            if freqs is not None:
                command += ["freq"] + [str(freq) for freq in freqs]
            result = self._run(command)
            if result.returncode == 0:
                self.direct, self.method, text = True, "iw", result.stdout
            else:
                self._direct_error = ((result.stderr or "").strip() or "direct scan failed").splitlines()[-1][:80]
                if "not permitted" in self._direct_error.lower() or "(-1)" in self._direct_error:
                    self.direct = False
                elif "busy" not in self._direct_error.lower() and self.direct is None:
                    self.direct = False
        if text is None:
            if freqs is not None:
                detail = self._helper_error or self.adapter.get("scan_helper_error") or self._direct_error
                raise ScanUnavailable(detail or "Selected-band scans need the radio helper. Update Quartermaster.")
            text = self._managed_sweep(started)
            self.method = "nm+iw"
        read = self.clock()
        self.sweeps += 1
        self.last_sweep_seconds = read - started
        return self._networks(text, read, started)

    def _networks(self, text, read, started):
        """What a read holds that was heard since the read before, up to 25 seconds back, or since this scan began
        when that is longer, and a second and a half more."""
        before, self._read_at = self._read_at, read
        if before is None:
            kept = read - started
        else:
            kept = max(read - max(started, before), min(read - before, KEPT))
        limit = int(kept * 1000) + 1500
        handed, self._handed = self._handed, {}
        networks = []
        for net in parse_iw_scan(recent(text, limit)):
            stamp = net.pop("stamp")
            if "scan_bands" in self.adapter and net["band"] not in self.adapter["scan_bands"]:
                continue
            if net["rssi"] is None or (net["last_seen_ms"] is not None and net["last_seen_ms"] > limit):
                continue
            if stamp is not None:
                key = (net["bssid"], net["ssid"], net["frequency"])
                self._handed[key] = stamp
                if handed.get(key) == stamp:
                    continue
            net["interface"] = self.interface
            if net["last_seen_ms"] is not None:
                net["lag"] = net["last_seen_ms"] / 1000.0
            networks.append(net)
        return networks

    def _helper_sweep(self, helper):
        """A sweep the radio helper starts, when Direct scans is on. None sends the adapter back to the usual way."""
        from quartermaster.radio.helper_client import HelperError, TIMEOUT
        freqs = self.adapter.get("scan_freqs")
        features = getattr(helper, "features", None)
        if freqs is not None and features is not None and "scan_freqs" not in features:
            self._helper_error = "Radio helper needs updating. Close Quartermaster, update and restart."
            return None
        args = {"iface": self.interface}
        if freqs is not None:
            args["freqs"] = list(freqs)
        events = self.events if freqs is not None and self.events is not None and self.events.start() else None
        deadline = self.clock() + TIMEOUT
        # NetworkManager may already have a scan in flight. Let it finish without disconnecting a network,
        # changing its ownership, or widening the selected bands. Auto retains its existing fallback.
        for attempt in range(8 if freqs is not None else 1):
            if events is not None:
                self._selected_scan_idle(events, deadline)
                if self.halt.is_set():
                    return ""
                if self.clock() >= deadline:
                    raise ScanUnavailable("Radio busy; retrying the selected bands")
            try:
                options = {"timeout": max(0.01, deadline - self.clock())} if events is not None else {}
                text = helper.request("scan", **args, **options)["text"]
            except HelperError as exc:
                self._helper_error = str(exc)[:80]
                busy = "busy" in str(exc).lower() or "(-16)" in str(exc)
                if freqs is not None and busy:
                    self.last_error = "Radio busy; waiting for the selected bands"
                    if attempt < 7 and not self.halt.is_set():
                        self.sleep(0.25)
                        if not self.halt.is_set():
                            continue
                    raise ScanUnavailable("Radio busy; retrying the selected bands")
                self.last_error = self._helper_error
                if freqs is None and not busy:
                    self.adapter = dict(self.adapter, helper=None)
                return None
            # iw's combined scan command can finish on a different interface's scan event. The selected
            # radio may still be sweeping its later channels. Wait for this radio, then read its fresh cache.
            waited = events is not None and self._selected_scan_idle(events, deadline)
            if self.halt.is_set():
                return ""
            if waited:
                text = self._text(self._dump())
            self._helper_error = self.last_error = ""
            self.method = "helper"
            return text

    def _selected_scan_idle(self, events, deadline):
        """Wait only for this interface's active sweep, with the helper's original time budget and stop signal."""
        waited = False
        while not self.halt.is_set() and events.alive() and events.look(self.interface)[2]:
            remaining = deadline - self.clock()
            if remaining <= 0:
                raise ScanUnavailable("Radio busy; waiting for this adapter's scan to finish")
            waited = True
            self.sleep(min(self.event_poll, remaining))
        return waited

    def _managed_sweep(self, started):
        """Ask NetworkManager for a sweep and read the kernel's results when it is over. The kernel says when that
        is. Where it cannot be heard, the results are polled until they stop arriving."""
        events = self.events
        if events is not None and self.blind < 2 and events.start():
            raw = self._event_sweep(started, events)
            if raw is not None:
                return self._text(raw)
        return self._polled_sweep(started)

    def _ask(self):
        """Ask NetworkManager for a sweep. The request returns at once."""
        if shutil.which("nmcli"):
            self._run(["nmcli", "device", "wifi", "rescan", "ifname", self.interface], timeout=10)

    def _dump(self):
        result = self._run(["iw", "dev", self.interface, "scan", "dump"], text=False)
        if result.returncode != 0:
            said = (result.stderr or b"").decode("utf-8", "replace").strip().splitlines() or ["scan failed"]
            self.last_error = said[-1][:80]
            raise ScanUnavailable("%s: %s" % (self.interface, self.last_error))
        return result.stdout or b""

    @staticmethod
    def _text(raw):
        return raw.decode("utf-8", "replace").replace("\r\n", "\n").replace("\r", "\n")

    def _event_sweep(self, started, events):
        """One sweep whose end the kernel tells of. A sweep that is under way already is waited for and not asked
        for again, because a request made during a sweep is thrown away. A request is not made before
        NetworkManager takes it. When the end of a sweep does not come in time, it is waited for no longer. A request
        that starts nothing is made again. None when the events stop coming, which sends this sweep back to
        polling."""
        starts, ends, sweeping = events.look(self.interface)
        deadline = started + self.sweep_timeout
        rest = 0.0 if sweeping else events.ready_in(self.interface)
        while rest and self.clock() + rest < deadline:
            self.sleep(min(rest, self.event_poll))
            if self.halt.is_set():
                return b""
            if not events.alive():
                return None
            starts, ends, sweeping = events.look(self.interface)
            rest = 0.0 if sweeping else events.ready_in(self.interface)
        asked = None if sweeping else self.clock()
        if not sweeping:
            self._ask()
        again = asked
        while True:
            self.sleep(self.event_poll)
            if self.halt.is_set():
                return b""
            if not events.alive():
                return None
            now = self.clock()
            began, over, _ = events.look(self.interface)
            if over != ends or now >= deadline:
                break
            if asked is not None and began == starts and now - again >= ASK_AGAIN:
                self._ask()
                again = now
            elif self.handover is not None and (asked is None or began != starts) and \
                    now - max(started, self._read_at or started) >= HANDOVER:
                self._hand_over(started)
        raw = self._dump()
        if asked is None and over == ends:
            events.forget(self.interface)
        unseen = asked is not None and (began, over) == (starts, ends) and self._heard_since(raw, asked)
        self.blind = self.blind + 1 if unseen else 0
        return raw

    def _hand_over(self, started):
        """Hand on what a sweep that goes on has heard so far, so that a long sweep over three bands reaches the
        screen and the alerts every two seconds, as it did when the results were polled."""
        networks = self._networks(self._text(self._dump()), self.clock(), started)
        if networks and not self.halt.is_set():
            self.handover(networks)

    def _heard_since(self, raw, asked):
        """Whether the results hold a network heard well after a moment. The network the adapter is connected to
        is left out, because it is heard all the time."""
        window = (self.clock() - asked - 1.0) * 1000
        return any(int(ago) <= window for block in raw.split(b"\nBSS ")
                   if b"-- associated" not in block.split(b"\n", 1)[0] for ago in _SEEN_RAW.findall(block))

    def _polled_sweep(self, started):
        """Ask NetworkManager for a sweep, then read the kernel's results once they stop arriving.

        The request returns at once and the radio needs a few seconds to cover every band, so
        the results are polled until the number heard since the request holds steady."""
        self._ask()
        previous, deadline = -1, started + self.sweep_timeout
        while True:
            self.sleep(self.poll_seconds)
            if self.halt.is_set():
                return ""
            raw = self._dump()
            window = (self.clock() - started) * 1000 + 300
            fresh = sum(1 for ago in _SEEN_RAW.findall(raw) if int(ago) <= window)
            if (fresh and fresh == previous) or self.clock() >= deadline:
                return self._text(raw)
            previous = fresh


class WifiFleet:
    """One scan thread per adapter; results are pushed to `sink(networks, adapter)`.

    `refresh()` may be called at any time with the adapters now present: new ones start
    scanning at once and unplugged ones drop out without disturbing the rest. With `stagger` set, the first sweeps of
    USB adapters start that many seconds apart, and one plugged in later waits that long, so that their power spikes
    do not land together."""

    def __init__(self, adapters, sink, interval=0.0, scanner=AdapterScanner, clock=time.monotonic):
        self.adapters = list(adapters)
        self.sink = sink
        self.interval = interval
        self.scanner_class = scanner
        self.clock = clock
        self.stagger = 0.0
        self.spacing = {}
        self.events = ScanEvents()
        self._next_start = None
        self._began = False
        self.stopped = threading.Event()
        self.lock = threading.Lock()
        self.running = {}      # interface -> (scanner, stop event, initial delay)
        self._workers = {}     # includes unplugged interfaces until their in-flight scan finishes
        self.performance = None

    @property
    def scanners(self):
        with self.lock:
            return [entry[0] for entry in self.running.values()]

    def start(self):
        try:
            self.refresh(self.adapters)
        except BaseException:
            # Earlier adapters may already be scanning when a later worker cannot start.
            try:
                self.stop()
            except Exception:
                faults.note("Cleaning up a failed Wi-Fi start")
            raise

    def refresh(self, adapters):
        present = {a["interface"]: a for a in adapters}
        with self.lock:
            for name, (scanner, gone, _) in list(self.running.items()):
                adapter = present.get(name)
                if adapter is None or self._radio_id(adapter) != self._radio_id(scanner.adapter):
                    gone.set()
                    del self.running[name]
                else:
                    scanner.adapter = adapter
            for name, adapter in present.items():
                if name in self.running or self.stopped.is_set():
                    continue
                scanner = self.scanner_class(adapter)
                if hasattr(scanner, "events"):
                    scanner.events = self.events
                    # Once a radio is gone, iw may end its sweep on a line that no longer names the interface.
                    self.events.forget(name)
                gone = getattr(scanner, "halt", None) or threading.Event()
                if hasattr(scanner, "handover"):
                    scanner.handover = self._handing(scanner, gone)
                self.running[name] = (scanner, gone, self._delay(adapter))
                if name not in self._workers:
                    thread = None
                    try:
                        thread = threading.Thread(target=self._worker, args=(name,), daemon=True, name="wifi-" + name)
                        self._workers[name] = thread
                        thread.start()
                    except BaseException:
                        gone.set()
                        del self.running[name]
                        if thread is None or thread.ident is None:
                            self._workers.pop(name, None)
                        raise
            self._began = True

    def _handing(self, scanner, gone):
        """Where a scanner hands on what a long sweep has heard so far: the sink, while the adapter is still here."""
        def hand_over(networks):
            if gone.is_set():
                return
            try:
                self.sink(networks, scanner.adapter)
            except Exception:
                faults.note("Wi-Fi scan on %s" % scanner.interface)
        return hand_over

    @staticmethod
    def _radio_id(adapter):
        return (adapter.get("phy") or adapter.get("mac"), adapter.get("usb_id"), adapter.get("driver"))

    def _worker(self, name):
        # Linux can give a new radio the old one's interface name while a scan is still returning.
        while True:
            with self.lock:
                entry = self.running.get(name)
                if entry is None or self.stopped.is_set():
                    del self._workers[name]
                    return
            self._loop(*entry)

    def _delay(self, adapter):
        """How long a new adapter waits before its first sweep. Call this with the lock held."""
        if not self.stagger or not adapter.get("external"):
            return 0.0
        now = self.clock()
        delay = max(0.0, (self._next_start or now) - now)
        if self._began:
            delay = max(delay, self.stagger)
        self._next_start = now + delay + self.stagger
        return delay

    def space(self, interface, seconds):
        """A longer pause between the sweeps of one adapter, to spread out the power it draws."""
        self.spacing[interface] = seconds

    def _loop(self, scanner, gone, delay=0.0):
        failures = 0
        if delay and gone.wait(delay):
            return
        while not self.stopped.is_set() and not gone.is_set():
            began, scanned = self.clock(), False
            try:
                networks = scanner.scan()
                scanned = True
                if self.performance is not None:
                    self.performance.sweep(scanner.adapter, self.clock() - began, True)
                failures = 0
                scanner.last_error = ""
                if not gone.is_set():
                    self.sink(networks, scanner.adapter)
                gone.wait(self.interval + self.spacing.get(scanner.interface, 0.0))
            except Exception as exc:
                if not scanned and self.performance is not None:
                    self.performance.sweep(scanner.adapter, self.clock() - began, False)
                known = isinstance(exc, (ScanUnavailable, OSError, subprocess.SubprocessError))
                if not known:
                    faults.note("Wi-Fi scan on %s" % scanner.interface)
                scanner.last_error = str(exc)[:80] if known else "Scan failed (%s). Trying again." % type(exc).__name__
                failures += 1
                # Busy radios recover quickly; an unplugged adapter backs off until it is dropped.
                gone.wait(min(10.0, 0.5 * failures))

    def stop(self):
        with self.lock:
            self.stopped.set()
            for _, gone, _ in self.running.values():
                gone.set()
            self.running.clear()
            threads = list(self._workers.values())
        deadline = time.monotonic() + 25
        for thread in threads:
            if thread.ident is not None:
                thread.join(timeout=max(0.0, deadline - time.monotonic()))
        self.events.stop()

    def status(self):
        return [{"interface": s.interface, "method": s.method, "sweeps": s.sweeps,
                 "sweep_seconds": s.last_sweep_seconds, "error": s.last_error,
                 "label": s.adapter.get("label", ""), "bands": s.adapter.get("bands", []),
                 "scan_choice": s.adapter.get("scan_choice", "auto")}
                for s in self.scanners]
