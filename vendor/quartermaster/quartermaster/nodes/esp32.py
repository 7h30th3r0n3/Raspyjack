"""Quartermaster Nodes: ESP32-C5 boards on USB that scan Wi-Fi and Bluetooth LE for Quartermaster.

The serial line is described in firmware/PROTOCOL.md. A NodeManager finds the nodes plugged in, keeps one NodeLink
open per node, and shares the Wi-Fi channels between the nodes in use while a wardrive or Recon runs. What a node
hears reaches the wardrive in the same shape as a sweep of an adapter, a batch at a time.

One node on USB may be the hub of up to 17 wireless nodes. It scans nothing: it passes their lines on in @R lines,
which an AirLink per wireless node reads as a NodeLink reads its port, and their commands go out through it as #TO.
"""

from collections import deque
from dataclasses import replace
import math
import os
from pathlib import Path
import secrets
import threading
import time

from quartermaster.alerts import dragon_link
from quartermaster.nodes import companion_channels, observation_timing
from quartermaster.radio import planner
from quartermaster.radio.wifi import band_of, security_label
from quartermaster.system import faults, hardware
from quartermaster.system.config import MAX_NODES, MAX_TOTAL, MAX_WIRELESS, NODE_NAME_MAX, cluster_key, node_entries

BAUD = 921600
TOP_BAUD = 115200
SCOUT_PLATFORM = "Scout Cap is supported only on CardputerZero"
READ_SECONDS = 0.2
PROBE_SECONDS = 1.5
HELLO_SECONDS = 10.0
SILENT_SECONDS = 35.0
SCAN_SECONDS = 3.0
BATCH_SECONDS = 0.5
BATCH_LINES = 64
NUDGE_SECONDS = 3.0
AIR_NUDGE_SECONDS = 8.0
RETRIES = (0.0, 5.0, 30.0)
NODE_RETRY_SECONDS = 10.0
BRIDGE_SECONDS = 15.0
PROTOCOL = "1"
SEQUENCED = ("W", "B", "S", "A", "L", "C", "N", "J")
REMOTE = ("HELLO", "PLAN", "IDENT", "LED", "REBOOT", "COORD", "CLOCK")
PLAN_FIELDS = ("args", "version", "country", "bitmap", "time", "ble")
_EVIDENCE_CURRENT = object()
HUB_CHANNEL = "6"
HUB_QUIET_SECONDS = 16.0
AIR_SILENT_SECONDS = 30.0
AIR_LATE_MS = 15000
JOIN_SECONDS = 30.0
PAIR_SECONDS = 60
FORGET_SECONDS = 60.0

NO_SERIAL = "Nodes need python3-serial. Reinstall Quartermaster."
UNPLUGGED = "Unplugged"
SCOUT_INTERRUPTED = "Connection interrupted"
SILENT = "Stopped answering. Plug it in again."
NOT_PLUGGED = "Not plugged in"
UPDATING = "Being updated"
IDENTITY_REVIEW = "Identity changed. Settings kept; review in My nodes."
IDENTITY_SAVING = "Saving this node's corrected identity"
IDENTITY_SAVE_FAILED = "Identity not saved. Settings kept; reconnect to retry."
NEWER = "Update Quartermaster to use this node"
OLDER = "Needs a firmware update"
REFUSED = "Did not take its channels"
NO_BLE = "No Bluetooth: the node is short of memory"
FULL = "Quartermaster takes up to %d nodes" % MAX_TOTAL
FULL_USB = "Quartermaster takes up to %d plugged-in nodes" % MAX_NODES
NOT_A_NODE = "That is not a node"
FULL_WIRELESS = "The hub takes up to %d wireless nodes" % MAX_WIRELESS
NO_HUB = "Waiting for the hub. Plug it in."
NO_HUB_SET = "No hub. Make a plugged-in node the hub."
AWAY = "Not heard for 30 s. Out of range or off?"
NOT_ON_HUB = "Not on this hub. Add it again."
NO_ESPNOW = "Needs a firmware update to be a hub"
HUB_FAILED = "Could not start as a hub. Plug it in again."
ADMIT_ERRORS = {"node": "It stopped asking. Hold BOOT on it for 2 seconds again.", "full": FULL_WIRELESS,
                "radio": "The hub's radio failed. Try again.", "role": "The hub is restarting. Try again."}

AUTH = {0: "OPEN", 1: "WEP", 2: "WPA_PSK", 3: "WPA2_PSK", 4: "WPA_WPA2_PSK", 5: "WPA2_ENTERPRISE", 6: "WPA3_PSK",
        7: "WPA2_WPA3_PSK", 8: "WAPI_PSK", 9: "OWE", 10: "WPA3_ENT_192", 11: "WPA3_EXT_PSK",
        12: "WPA3_EXT_PSK_MIXED_MODE", 13: "DPP", 14: "WPA3_ENTERPRISE", 15: "WPA2_WPA3_ENTERPRISE",
        16: "WPA_ENTERPRISE", 17: "UNKNOWN"}
# What the scan of an adapter makes of the same network. A WAPI network shows only its privacy bit there.
_AUTH_PARTS = {
    "OPEN": (), "WEP": ("[WEP]",), "WPA_PSK": ("[WPA-PSK-%s]",), "WPA2_PSK": ("[WPA2-PSK-%s]",),
    "WPA_WPA2_PSK": ("[WPA-PSK-%s]", "[WPA2-PSK-%s]"), "WPA2_ENTERPRISE": ("[WPA2-EAP-%s]",),
    "WPA3_PSK": ("[RSN-SAE-%s]",), "WPA2_WPA3_PSK": ("[WPA2-PSK-%s]", "[RSN-SAE-%s]"), "WAPI_PSK": ("[WEP]",),
    "OWE": ("[RSN-OWE-%s]",), "WPA3_ENT_192": ("[WPA2-EAP-%s]",), "WPA3_EXT_PSK": ("[RSN-SAE-%s]",),
    "WPA3_EXT_PSK_MIXED_MODE": ("[RSN-SAE-%s]",), "DPP": ("[RSN-DPP-%s]",), "WPA3_ENTERPRISE": ("[WPA2-EAP-%s]",),
    "WPA2_WPA3_ENTERPRISE": ("[WPA2-EAP-%s]",), "WPA_ENTERPRISE": ("[WPA-EAP-%s]",), "UNKNOWN": ("[RSN-%s]",),
}
CIPHERS = {3: "TKIP", 4: "CCMP", 5: "CCMP+TKIP", 8: "GCMP", 9: "GCMP-256"}
_security = {}


def xor(data):
    """The XOR of every byte, folded in halves: far quicker in Python than a byte at a time."""
    size, value = len(data), int.from_bytes(data, "little")
    while size > 1:
        size = (size + 1) // 2
        value = (value & ((1 << 8 * size) - 1)) ^ (value >> 8 * size)
    return value


LED_PINS = {
    "c5": frozenset(range(0, 11)) | frozenset(range(23, 29)),
    "c3": frozenset(range(0, 11)),
    "c6": frozenset(range(0, 12)) | {14, 15} | frozenset(range(18, 24)),
    "s3": frozenset(range(0, 19)) | {21} | frozenset(range(38, 43)) | frozenset(range(45, 49)),
}
CHIP_NAMES = {"c5": "ESP32-C5", "c3": "ESP32-C3", "c6": "ESP32-C6", "s3": "ESP32-S3"}
C5_BOARDS = frozenset(("c5", "c5-8mb", "stamp-c5", "scout-c5"))


def native_capabilities(hello):
    """Constrain advertised radio bands without changing transport/identity evidence."""
    if not isinstance(hello, dict):
        return ()
    capabilities = hello.get("capabilities", ())
    if not isinstance(capabilities, (tuple, list, set, frozenset)) or any(
            not isinstance(capability, str) for capability in capabilities):
        return ()
    caps = set(capabilities)
    caps.discard("wifi6")  # No supported ESP32 node has a 6 GHz radio.
    board = hello.get("board")
    if not isinstance(board, str) or board not in C5_BOARDS:
        caps.discard("wifi5")
    return tuple(sorted(caps))


def chip_of(board):
    """The chip of a node's board name: c5, c3, c6 or s3."""
    board = (board or "").lower()
    return next((chip for chip in ("c3", "c6", "s3") if chip in board.split("-")), "c5")


def led_ok(led, board):
    """Whether the #LED arguments use a GPIO the node's chip can drive."""
    parts = led.split(",")
    return parts[0] == "none" or board != "scout-c5" and len(parts) > 1 and parts[1].isdigit() and \
        int(parts[1]) in LED_PINS[chip_of(board)]


def command(name, *args):
    body = ",".join((name,) + args).encode("ascii")
    return b"#%s*%02X\n" % (body, xor(body))


def parse(line):
    """The fields of a node line, None for a line that is not one (boot text, logs), False for a damaged one."""
    if not line.startswith(b"@"):
        return None
    if line.endswith(b"\r"):
        line = line[:-1]
    if len(line) < 6 or line[-3:-2] != b"*":
        return False
    body = line[1:-3]
    try:
        if xor(body) != int(line[-2:], 16):
            return False
        return body.decode("ascii").split(",")
    except (ValueError, UnicodeDecodeError):
        return False


def security(auth, pairwise, wps):
    """(capabilities, short label) of a network as WiGLE and the live screen show it."""
    key = (auth, pairwise, wps)
    found = _security.get(key)
    if found is None:
        cipher = CIPHERS.get(pairwise, "CCMP")
        parts = [part % cipher if "%" in part else part for part in _AUTH_PARTS.get(AUTH.get(auth, "UNKNOWN"), ())]
        caps = "".join(dict.fromkeys(parts + (["[WPS]"] if wps else []) + ["[ESS]"]))
        found = _security[key] = (caps, security_label({"capabilities": caps}))
    return found


def wifi_record(fields):
    """An @W line as a network of an adapter's sweep."""
    if len(fields) != 12:
        return None
    try:
        age, rssi, channel, frequency = int(fields[2]), int(fields[4]), int(fields[5]), int(fields[6])
        auth, pairwise, flags = int(fields[7]), int(fields[8]), int(fields[10], 16)
        raw = bytes.fromhex(fields[11])
    except ValueError:
        return None
    bssid = fields[3].upper()
    if len(bssid) != 17:
        return None
    ssid = raw.decode("utf-8", "replace")[:32] if raw.strip(b"\x00") else ""
    caps, label = security(auth, pairwise, bool(flags & 2))
    return {"bssid": bssid, "ssid": ssid, "rssi": rssi, "channel": channel, "frequency": frequency,
            "band": band_of(frequency), "security": label, "capabilities": caps, "hidden": not ssid,
            "wps": bool(flags & 2), "age_ms": age}


def ble_record(fields):
    """A @B line as a device of a Bluetooth scan."""
    if len(fields) != 9:
        return None
    try:
        age, kind, rssi, flags = int(fields[2]), int(fields[4]), int(fields[5]), int(fields[6], 16)
        maker = int(fields[7], 16) if fields[7] else None
        name = bytes.fromhex(fields[8]).decode("utf-8", "replace")
    except ValueError:
        return None
    address = fields[3].upper()
    if len(address) != 17:
        return None
    return {"address": address, "address_type": 0 if kind == 0 else 1, "rssi": rssi, "name": name, "uuids": [],
            "manufacturer": {} if maker is None else {maker: b""}, "service_data": {}, "tx_power": None,
            "appearance": None, "classic": False, "connectable": bool(flags & 1), "age_ms": age}


def hello_record(fields):
    if len(fields) != 12 or len(fields[2]) != 12:
        return None
    try:
        int(fields[2], 16)
        return {"protocol": fields[1], "id": fields[2].lower(), "firmware": fields[3], "chip": fields[4],
                "flash_mb": int(fields[5]), "psram_mb": int(fields[6]), "board": fields[7],
                "capabilities": tuple(cap for cap in fields[8].split("+") if cap), "country": fields[9],
                "plan": int(fields[10]), "state": fields[11]}
    except ValueError:
        return None


def identity_record(fields):
    """Optional, unsequenced metadata. It never identifies a physical device on its own."""
    if len(fields) != 5 or fields[:2] != ["I", "1"] or fields[4] != "efuse6":
        return None
    if any(len(value) != 12 or any(c not in "0123456789abcdef" for c in value) for value in fields[2:4]):
        return None
    return {"factory": fields[2], "legacy": fields[3]}


def status_record(fields):
    if len(fields) != 11:
        return None
    try:
        values = [int(value) for value in fields[2:10]]
    except ValueError:
        return None
    names = ("uptime_ms", "sweeps", "sweep_ms", "networks", "devices", "dropped", "plan", "heap")
    record = dict(zip(names, values))
    record["state"] = fields[10]
    return record


def open_port(path, factory, top=False, top_baud=TOP_BAUD):
    """Open a node's port without resetting the board: DTR stays up until RTS is down, so RTS is never up alone.

    The top port is a bare UART with no such lines, at the slower speed of a Stamp C5 wired to it."""
    port = factory()
    port.port, port.baudrate, port.timeout, port.write_timeout = path, top_baud if top else BAUD, READ_SECONDS, 0.5
    port.exclusive = True
    if top:
        port.open()
        return port
    port.dtr = True
    port.rts = False
    port.open()
    port.dtr = False
    return port


class _ScoutSequences:
    """Bounded native reorder accounting for the verified priority GPIO route.

    The fixed window bounds memory, not a promise about scheduler delay.
    Missing records become loss only when they leave this window. A backwards
    value outside it is ambiguous and requires a fresh experimental session.
    Ordinary USB sequence handling deliberately does not use this tracker.
    """

    WIDTH = 2048
    MASK = (1 << WIDTH) - 1

    def __init__(self):
        self.high = None
        self.seen = self.span = 0

    def take(self, seq):
        if self.high is None:
            self.high, self.seen, self.span = seq, 1, 1
            return True, 0, False
        ahead = (seq - self.high) & 0xffffffff
        if not ahead:
            return False, 0, False
        if ahead < 0x80000000:
            if ahead >= self.WIDTH:
                lost = self.span - self.seen.bit_count() + ahead - self.WIDTH
            else:
                evicted = max(0, self.span + ahead - self.WIDTH)
                lost = evicted - (self.seen >> (self.WIDTH - ahead)).bit_count()
            self.seen = ((self.seen << min(ahead, self.WIDTH)) | 1) & self.MASK
            self.span, self.high = min(self.WIDTH, self.span + ahead), seq
            return True, lost, False
        behind = (self.high - seq) & 0xffffffff
        if behind < self.WIDTH:
            bit = 1 << behind
            if self.seen & bit:
                return False, 0, False
            self.seen |= bit
            self.span = max(self.span, behind + 1)
            return True, 0, False
        return False, 0, True


class NodeLink:
    """One node on one serial port. pump() reads what has come, sends what is waiting and keeps the node awake."""

    LATE_MS = None
    AIR = False

    def __init__(self, path, port, listener=None, clock=time.monotonic):
        self.path, self.port, self.listener, self.clock = path, port, listener, clock
        self.real = os.path.realpath(path)
        self.hello = self.status = None
        self.identity = self._identity_next = None
        self.ready = False
        self.seq = None
        self.lost = self.bad = self.late = 0
        self.notes = deque(maxlen=4)
        self.text = deque(maxlen=8)
        self.acks = {}
        self._control_evidence, self._shared_requests = {}, {}
        self._status_evidence = None
        self._input_generation = _EVIDENCE_CURRENT
        self._buffer_generation = None
        self.error = ""
        self.closed = False
        self.heard = self.said = clock()
        self._ending = None
        self._buffer = b""
        self._outbox = deque()
        self._idle_wake = None
        self._wifi, self._ble, self._batch_at = [], [], None
        self._thread = None
        self.riders = ()
        self.additive = False
        self.transport = ""
        self._scout_sequences = _ScoutSequences()
        self._batch_generation = None
        self._priority_control_seq = self._priority_control_uptime = None
        self._priority_states = {}
        self._observation_clock = observation_timing.SourceClock()
        self._clock_next = 0.0
        self._clock_cursor = 0

    @property
    def node_id(self):
        return self.hello["id"] if self.hello else None

    def send(self, name, *args):
        """Queue a command. The reading thread writes it, so a slow port never holds up the caller."""
        if not self.closed:
            coordination = name == "COORD" or name == "TO" and len(args) >= 2 and args[1] == "COORD"
            if coordination and sum(item.startswith(b"#COORD,") or b",COORD," in item
                                    for item in tuple(self._outbox)) >= 8:
                # A stalled writer must not accumulate lease requests. A
                # skipped revocation is still bounded by the leaf deadline.
                return False
            line = command(name, *args)
            accepts = getattr(self.port, "accepts", None)
            if accepts is not None and not accepts(line):
                self.notes.append((self.clock(), "Command unavailable on experimental link"))
                return False
            if name in ("PLAN", "START", "STOP", "HUB", "USB", "AIR", "REBOOT"):
                self._timing_reset()
            self._outbox.append(line)
            if self._idle_wake is not None:
                self._idle_wake.set()
            return True
        return False

    def _timing_context(self):
        """A fresh host recording and source identity are separate from COORD."""
        hello = self.hello or {}
        capabilities = hello.get("capabilities", ())
        enabled = observation_timing.CAPABILITY in capabilities and self.transport != "scout-gpio-poll-v2"
        identity = (hello.get("id"), hello.get("firmware"), hello.get("board"), tuple(capabilities))
        owner = getattr(self.listener, "owner", None)
        generation = getattr(self.listener, "recording_generation", None)
        epoch = (generation, id(owner)) if enabled and owner is not None else None
        clock = self._observation_clock
        if clock.epoch != epoch or clock.identity != identity:
            clock.reset(epoch, getattr(self.listener, "_recording_started", None), identity)
        return enabled

    def _timing_reset(self):
        clock = self._observation_clock
        clock.reset(clock.epoch, clock.started, clock.identity)

    def _timing_tick(self, now):
        """Fair, bounded clock evidence traffic; it never waits for a response."""
        sources = (self, *self.riders)
        for source in sources:
            source._timing_context()
            source._observation_clock.expire(now)
        if self._outbox or now < self._clock_next or \
                any(source._observation_clock.pending is not None for source in sources):
            return
        for step in range(len(sources)):
            index = (self._clock_cursor + step) % len(sources)
            source = sources[index]
            if source.closed or not source.ready:
                continue
            request = source._observation_clock.request(now)
            if request is None:
                continue
            self._clock_cursor = (index + 1) % len(sources)
            self._clock_next = now + observation_timing.PROBE_SPACING
            if not source.send("CLOCK", *request):
                source._observation_clock.pending = None
            return

    def _timing_sent(self, line, now):
        # Called before the physical write, including all later worker/relay
        # queues in the measured roundtrip. Do not use the hub's device clock.
        if not (line.startswith(b"#CLOCK,") or b",CLOCK," in line):
            return
        fields = line[1:line.rfind(b"*")].decode("ascii").split(",")
        source = self
        if fields[0] == "TO" and len(fields) == 5:
            source = next((rider for rider in self.riders if rider.node_id == fields[1]), None)
            fields = fields[2:]
        if source is not None and len(fields) == 3 and fields[0] == "CLOCK":
            source._observation_clock.sent(fields[1], fields[2], now)

    def start(self):
        self._thread = threading.Thread(target=self._run, daemon=True, name="node-" + os.path.basename(self.path))
        self._thread.start()

    def _run(self):
        try:
            if self.transport in ("scout-gpio-poll-v2", "scout-gpio-sync2w-v1"):
                self._idle_wake = threading.Event()
                self._run_scout(self._idle_wake)
            else:
                while self.pump():
                    pass
        except Exception:
            faults.note("Node link")
            self._close(SILENT)

    def _run_scout(self, wake):
        """Leave a gap between empty polls of an idle, verified GPIO board."""
        while not self.closed:
            wake.clear()
            before = self.port.empty_polls
            if not self.pump():
                return
            if self.port.empty_polls == before or self._outbox or self.closed:
                continue
            if (self.status or self.hello or {}).get("state") == "idle":
                wake.wait(.09)

    def wait_hello(self, seconds):
        deadline = self.clock() + seconds
        while self.hello is None and self.pump() and self.clock() < deadline:
            pass
        return self.hello is not None

    def stop(self, error=""):
        """Send what is waiting and close the port. With a reading thread, waits up to a second for it to let go."""
        self._ending = error
        if self._idle_wake is not None:
            self._idle_wake.set()
        if getattr(self.port, "bounded_poll", False):
            # Cancel between bounded frames; never flush a command queue from
            # the UI thread while the worker owns a physical transaction.
            self.port.close()
            self._close(error)
            return
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=1.0)
        if not self.closed:
            try:
                self._drain()
            except (OSError, ValueError, TypeError):
                pass
            self._close(error)

    def _drain(self):
        while self._outbox:
            self._timing_sent(self._outbox[0], self.clock())
            self.port.write(self._outbox[0])
            self._outbox.popleft()
            self.said = self.clock()

    def pump(self):
        if self.closed:
            return False
        generation = getattr(self.listener, "recording_generation", None)
        try:
            self._drain()
            if self._ending is not None:
                self._close(self._ending)
                return False
            read_record = getattr(self.port, "read_node_record", None)
            if read_record is not None:
                data, metadata = read_record()
            else:
                data, metadata = self.port.read(max(1, self.port.in_waiting)), None
        except (OSError, ValueError, TypeError) as exc:
            cancelled = False
            if self.transport == "scout-gpio-poll-v2":
                from quartermaster.nodes.scout_poll import Cancelled
                client = getattr(self.port, "client", None)
                cancelled = isinstance(exc.__cause__, Cancelled) and (self._ending is not None or self.closed) and \
                    getattr(client, "cancelled", False) is True and getattr(client, "active", True) is False and \
                    getattr(getattr(client, "io", None), "failed", True) is False
                # A typed boundary cancellation followed by a clean CLOSE is
                # normal shutdown. An ambiguous reply or failed CLOSE still
                # reports the transport error and retains its recovery mark.
                if not cancelled:
                    faults.note("Scout GPIO transport")
                # The failed exchange contributes no record. Earlier complete,
                # acknowledged records still belong to their original drive.
                # Deliver them before closed() removes this link and its plan;
                # the callback gate and generation check fence a concurrent stop.
                for source in (self, *self.riders):
                    try:
                        source._flush()
                    except Exception:
                        faults.note("Scout accepted records")
            if self.transport == "scout-gpio-sync2w-v1":
                from quartermaster.nodes.scout_companion_transport import ClosedByHost
                cancelled = isinstance(exc, ClosedByHost) and (self._ending is not None or self.closed) and \
                    getattr(self.port, "closed_by_host", False) is True
                if not cancelled:
                    faults.note("Scout Companion transport")
                for source in (self, *self.riders):
                    try:
                        source._flush()
                    except Exception:
                        faults.note("Scout accepted records")
            error = SCOUT_INTERRUPTED if self.transport in ("scout-gpio-poll-v2", "scout-gpio-sync2w-v1") else UNPLUGGED
            self._close((self._ending or "") if cancelled else error)
            return False
        now = self.clock()
        if self.closed:
            return False
        if generation != getattr(self.listener, "recording_generation", None):
            # A whole read may span Stop + save and a subsequent recording.
            # Never deliver that old operation to the new recording's sink.
            return True
        if self.transport == "scout-gpio-sync2w-v1" and data and \
                getattr(self.listener, "owner", None) is not None:
            started = metadata.get("transport_record_started_at") if isinstance(metadata, dict) else None
            activity = getattr(self.listener, "_recording_started", None)
            if type(started) in (int, float) and type(activity) in (int, float) and started < activity:
                # This receive timestamp fences old records and acknowledgements
                # from a prior drive. It is not the RF observation timestamp.
                return True
        if data:
            self._input_generation = generation
            try:
                self._take(data, now, metadata)
            finally:
                self._input_generation = _EVIDENCE_CURRENT
        if self._batch_at is not None and now - self._batch_at >= BATCH_SECONDS:
            self._flush()
        for rider in self.riders:
            if rider._batch_at is not None and now - rider._batch_at >= BATCH_SECONDS:
                rider._flush()
        if now - self.heard >= SILENT_SECONDS:
            self._close(SILENT)
            return False
        self._timing_tick(now)
        if now - self.said >= HELLO_SECONDS and not self._outbox:
            self.send("HELLO")
        return True

    def _take(self, data, now, metadata=None):
        if metadata is not None and (self._buffer or not data.endswith(b"\n") or data.count(b"\n") != 1):
            self._close(SILENT)
            return
        generation = getattr(self.listener, "recording_generation", None) \
            if self._input_generation is _EVIDENCE_CURRENT else self._input_generation
        previous_generation = self._buffer_generation if self._buffer else generation
        buffer = self._buffer + data
        if b"\n" not in data:
            self._buffer = buffer if len(buffer) <= 4096 else b""
            self._buffer_generation = previous_generation
            return
        lines = buffer.split(b"\n")
        self._buffer = lines.pop()
        self._buffer_generation = generation
        for index, line in enumerate(lines):
            old_generation = self._input_generation
            self._input_generation = previous_generation if index == 0 else generation
            try:
                self._line(line, now, metadata)
            except Exception:
                faults.note("A node line")
            finally:
                self._input_generation = old_generation

    def _line(self, line, now, metadata=None):
        fields = parse(line)
        if fields is None:
            self._identity_next = None
            if self.hello is None:
                self.text.append(line[:dragon_link.MAX_LINE])
            return
        self.heard = now
        if fields is False:
            self._identity_next = None
            if not (line.startswith(b"@R,") and self.listener is not None and self.listener.garbled(self, line[3:15])):
                self.bad += 1
            return
        if len(line) + 1 > observation_timing.MAX_LINE and (fields[0] in ("T", "O") or
                fields[0] == "R" and len(fields) > 2 and fields[2] in ("@T", "@O")):
            self.bad += 1
            return
        if fields[0] == "R":
            self._identity_next = None
            if self.ready and self.listener is not None and len(fields) > 3 and fields[2][:1] == "@":
                if metadata is None:
                    self.listener.relayed(self, fields, now)
                else:
                    self.listener.relayed(self, fields, now, metadata=metadata)
            return
        self._fields(fields, now, metadata)

    def _fields(self, fields, now, metadata=None):
        kind = fields[0]
        timing_metadata = None
        evidence_generation = getattr(self.listener, "recording_generation", None) \
            if self._input_generation is _EVIDENCE_CURRENT else self._input_generation
        if kind in ("T", "O"):
            self._identity_next = None
            if evidence_generation != getattr(self.listener, "recording_generation", None) or \
                    not self._timing_context():
                return
            if kind == "T":
                self._observation_clock.receive(fields, now)
                return
            timing_metadata = self._observation_clock.observation(fields, now)
            if timing_metadata is None:
                return
            fields = fields[6:]
            kind = fields[0]
        if kind == "Q":
            # Correlated control receipts must not disturb observation order:
            # a delayed Wi-Fi record is not a restarted leaf.
            self._identity_next = None
            if self.listener is not None:
                with self.listener.lock:
                    self.listener._wireless_coord.received(self, fields, now, evidence_generation)
                    self.listener._wireless_coord.tick()
            return
        if kind in ("W", "B") and evidence_generation != getattr(self.listener, "recording_generation", None):
            # A native line may begin in one read and finish after Stop/start.
            # Its age field cannot repair that recording boundary: admission
            # belongs to the generation that supplied the beginning of the line.
            return
        priority = (metadata is not None and metadata.get("native_priority_order") is True and
                    self.transport.startswith("scout-gpio-") and metadata.get("transport") == self.transport)
        stamp = metadata.get("native_serialized_uptime_ms") if priority else None
        stamp = stamp if type(stamp) is int and 0 <= stamp <= 0xffffffff else None
        if kind == "I":
            self._identity_next = identity_record(fields)
            if self._identity_next is None:
                self.bad += 1
            elif not companion_channels.accepts_identity(self, self._identity_next):
                self._identity_next = None
                self._close(IDENTITY_REVIEW)
            return
        if kind == "H":
            hello = hello_record(fields)
            verify = getattr(self.port, "verify_hello", None)
            if verify is not None and not verify(hello):
                self._close(IDENTITY_REVIEW)
                return
            identity, self._identity_next = self._identity_next, None
            if priority and not self.AIR and stamp is not None and self._priority_control_uptime is not None and \
                    (stamp - self._priority_control_uptime) & 0xffffffff >= 0x80000000:
                return
            if hello is None:
                self.bad += 1
            else:
                if hello.get("state") != "run" or hello.get("plan") != (self.status or {}).get("plan"):
                    self._status_evidence = None
                identity = identity if identity and identity["factory"] == hello["id"] else None
                if self.listener is not None and hasattr(self.listener, "greeting"):
                    self.listener.greeting(self, hello, identity)
                else:
                    self.identity, self.hello = identity, hello
                    if self.listener is not None:
                        self.listener.heard(self, hello["plan"], hello["state"])
            return
        self._identity_next = None
        if kind not in SEQUENCED:
            return
        if len(fields) < 2 or not fields[1].isdigit():
            self.bad += 1
            return
        seq = int(fields[1])
        if not 0 <= seq <= 0xffffffff:
            self.bad += 1
            return
        if priority:
            accept, lost, ambiguous = self._scout_sequences.take(seq)
            if ambiguous:
                (self.hub if self.AIR else self)._close("Scout sequence is ambiguous; reconnect the C5")
                return
            if not accept:
                return
            self.lost += lost
            state_key = (kind, fields[2]) if kind == "A" and len(fields) == 5 else (kind, "")
            if kind in ("A", "S", "C", "N", "J"):
                previous = self._priority_states.get(state_key)
                barrier = self._priority_control_seq if kind != "A" else None
                if any(value is not None and (seq - value) & 0xffffffff >= 0x80000000
                       for value in (previous, barrier)):
                    return
                if state_key not in self._priority_states and len(self._priority_states) >= 32:
                    self._priority_states.pop(next(iter(self._priority_states)))
                self._priority_states[state_key] = seq
                if kind == "A" and (self._priority_control_seq is None or
                                    (seq - self._priority_control_seq) & 0xffffffff < 0x80000000):
                    self._priority_control_seq = seq
                    self._priority_control_uptime = stamp
        elif self.seq is not None:
            gap = (seq - self.seq - 1) & 0xFFFFFFFF
            if gap < 0x80000000:
                self.lost += gap
            elif self.listener is not None:
                self.listener.restarted(self)
        if kind == "A" and len(fields) == 5:
            self.acks[fields[2]] = (fields[3] == "ok", fields[4], now)
            if fields[2] in ("PLAN", "START", "STOP"):
                self._control_evidence[fields[2]] = (fields[3] == "ok", fields[4], now, seq,
                                                    evidence_generation)
            self.ready = True
            if self.listener is not None:
                self.listener.answered(self, fields[2], fields[3] == "ok", fields[4])
        if not self.ready:
            return
        self.seq = self._scout_sequences.high if priority else seq
        if kind == "W" or kind == "B":
            record = wifi_record(fields) if kind == "W" else ble_record(fields)
            if record is None:
                self.bad += 1
                return
            if self.LATE_MS is not None and record["age_ms"] > self.LATE_MS:
                self.late += 1
                return
            companion = self.transport == "scout-gpio-sync2w-v1" or \
                "compat" in (self.hello or {}).get("capabilities", ()) or \
                self.AIR and "compat" in (self.hub.hello or {}).get("capabilities", ())
            if timing_metadata is not None:
                record.update(metadata or {})
                record.update(timing_metadata)
                record["transport_source"] = self.node_id
                record["transport_hub"] = self.hub.node_id if self.AIR else self.node_id
            elif companion or kind == "W" and self._timing_context():
                # Negotiation gaps, unknown BLE and legacy leaves never borrow
                # arrival GPS on Companion. Native USB/AIR B keeps its existing
                # legacy age policy; obsclock1 does not certify BLE timing.
                # An O proof is atomic with this one W body only.
                record.update(metadata or {})
                record["position_unknown"] = True
                record["transport_source"] = self.node_id
                record["transport_hub"] = self.hub.node_id if self.AIR else self.node_id
            elif metadata is not None:
                record.update(metadata)
                record["transport_source"] = self.node_id
                record["transport_hub"] = self.hub.node_id if self.AIR else self.node_id
                uncertainty = metadata.get("observation_uncertainty_ms")
                age_at = metadata.get("observation_age_at_monotonic", now)
                if not metadata.get("position_unknown") and type(uncertainty) is int and 0 <= uncertainty <= 1000 and \
                        type(age_at) in (int, float) and 0 <= now - age_at <= 1:
                    oldest = age_at - record["age_ms"] / 1000.0
                    record["observation_oldest_monotonic"] = oldest
                    record["observation_latest_monotonic"] = oldest + uncertainty / 1000.0
                else:
                    record["position_unknown"] = True
            record["heard"], record["air"] = now - record["age_ms"] / 1000.0, self.AIR
            if timing_metadata is not None:
                if timing_metadata["position_unknown"]:
                    record["heard"] = record["age_ms"] = None
                    record["observation_age_unknown"] = True
                else:
                    record["heard"] = timing_metadata["observation_oldest_monotonic"]
                    record["age_ms"] = math.ceil(max(0.0, now - record["heard"]) * 1000)
            generation = evidence_generation
            if generation != self._batch_generation:
                self._wifi, self._ble, self._batch_at = [], [], None
                self._batch_generation = generation
            (self._wifi if kind == "W" else self._ble).append(record)
            if self._batch_at is None:
                self._batch_at = now
            if len(self._wifi) + len(self._ble) >= BATCH_LINES:
                self._flush()
        elif kind == "S":
            status = status_record(fields)
            if status is None:
                self.bad += 1
                return
            self.status = status
            self._status_evidence = (now, seq, evidence_generation)
            if self.listener is not None:
                self.listener.heard(self, status["plan"], status["state"])
        elif kind == "L" and len(fields) >= 3:
            self.notes.append((now, ",".join(fields[2:])))
        elif kind in ("C", "N", "J") and self.listener is not None:
            self.listener.hub_line(self, kind, fields, now)

    def _flush(self):
        """Hand the waiting lines on. Each says how long ago it was heard, in seconds, as "lag"."""
        wifi, ble = self._wifi, self._ble
        self._wifi, self._ble, self._batch_at = [], [], None
        now = self.clock()
        for record in wifi + ble:
            heard = record.pop("heard")
            record["lag"] = None if heard is None else max(0.0, now - heard)
        if self.listener is not None and (wifi or ble):
            if self._batch_generation is None:
                self.listener.sightings(self, wifi, ble)
            else:
                self.listener.sightings(self, wifi, ble, generation=self._batch_generation)

    def _close(self, error):
        if self.closed:
            return
        self.closed = True
        self.error = error
        self._observation_clock.reset()
        for source in self.riders:
            source._observation_clock.reset()
        self._outbox.clear()
        try:
            self.port.close()
        except (OSError, ValueError, TypeError):
            pass
        if self.listener is not None:
            self.listener.closed(self)


class AirLink(NodeLink):
    """A wireless node, heard through the hub. Its lines come in the hub's @R lines; its commands go through the hub
    as #TO. It has no port and no thread of its own: the hub's link reads for it and sends its batches on."""

    LATE_MS = AIR_LATE_MS
    AIR = True

    def __init__(self, node_id, hub, listener=None, clock=time.monotonic):
        super().__init__(hub.path, None, listener, clock)
        self.id, self.hub = node_id, hub
        self.ready = True
        self.heard = self.asked = self.rssi = None
        self.link = "new"
        self.frames = self.resent = 0
        self.via, self.hops = None, 1
        self.additive, self.transport = hub.additive, hub.transport

    @property
    def node_id(self):
        return self.id

    def up(self, now):
        """Heard in the last 30 s."""
        return self.heard is not None and now - self.heard < AIR_SILENT_SECONDS

    def send(self, name, *args):
        if name in REMOTE and not self.hub.closed:
            if name in ("PLAN", "REBOOT"):
                self._timing_reset()
            return self.hub.send("TO", self.id, name, *args)
        return False

    def pump(self):
        return False

    def start(self):
        pass

    def stop(self, error=""):
        pass

    def _fields(self, fields, now, metadata=None):
        if fields[0] == "H" and (len(fields) < 3 or fields[2].lower() != self.id):
            self._identity_next = None
            self.bad += 1
            return
        super()._fields(fields, now, metadata)


class NodeManager:
    """The nodes Quartermaster knows (in the settings) and the ones plugged in. The app owns one.

    A wardrive or Recon attaches to it while it runs: the nodes in use (in the settings and plugged in) then scan
    their share of the channels, and what they hear goes to the sinks given to attach()."""

    def __init__(self, cfg=None, serial_factory=None, sys_tty=hardware.SYS_TTY, dev=Path("/dev"),
                 by_id=hardware.BY_ID, clock=time.monotonic, threads=True, on_change=None, bridge_wait=BRIDGE_SECONDS,
                 rails=None, top_port=hardware.top_port, top_reserved=False, allow_scout=False):
        cfg = cfg or {}
        self.allow_scout = allow_scout is True
        self.rails, self.top_port = rails, top_port
        self.top_reserved = top_reserved
        self.top_baud, self.top_power, self.top_protocol = TOP_BAUD, True, False
        self.top_error = ""
        self.top_on = cfg.get("top_port") == "node" and not top_reserved
        self.top_real = None
        self.factory = serial_factory
        self.no_serial = False
        self.bridge_wait = bridge_wait
        self.gps_source = cfg.get("gps_source", "auto")
        self.sys_tty, self.dev, self.by_id = sys_tty, Path(dev), by_id
        self.clock = clock
        self.threads = threads
        self.on_change = on_change
        self.on_identity = None
        self.identity_updates, self.identity_errors = {}, {}
        self.country = cfg.get("country", "US")
        self.configured = node_entries(cfg.get("nodes", []))
        self.error = ""
        self.lock = threading.RLock()
        self._callback_gate = threading.RLock()
        self.recording_generation = 0
        self._recording_started = None
        self.links = {}
        self.twins = {}
        self.ports = {}
        self.tries = {}
        self.away = {}
        self.lent = {}
        self.last = {}
        self.plans = {}
        self.version = 0
        self.owner = None
        self.sinks = None
        self.ble = True
        self.bands = None
        self.given, self.started, self.refused, self.nudged, self.left = {}, set(), {}, {}, {}
        self.key = cluster_key(cfg.get("cluster_key"))
        self.on_key = None
        self.hub_link = None
        self.hub_ok = self.hub_run = False
        self.hub_error = self.pair_error = ""
        self.hub_said = self.hub_sent = None
        self.pair_until = 0.0
        self.air, self.joins, self.admitting, self.forgotten, self.tried = {}, {}, {}, {}, {}
        self.cycle, self.listed = None, []
        self.dragons, self.dragon_sink = {}, None
        self._key = None
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread = None
        self._scout_generation = 0
        self._scout_connecting = False
        from quartermaster.nodes.scout_recovery import ScoutRecovery
        self._scout_recovery = ScoutRecovery(self)
        from quartermaster.nodes.shared_channels import SharedChannels
        self._shared_channels = SharedChannels(self)
        from quartermaster.nodes.coordination import WirelessCoordination
        self._wireless_coord = WirelessCoordination(self)

    def channel_participants(self, owner):
        """Cached accepted native-node plan receipts, never RF-completion claims."""
        with self.lock:
            self._wireless_coord.tick()
            return self._shared_channels.snapshot(owner)

    def channel_independent_count(self, owner):
        """Fresh running Wi-Fi nodes outside exact host sharing; no remembered devices."""
        with self.lock:
            return self._shared_channels.independent_count(owner)

    def begin_channel_shares(self, owner):
        with self.lock:
            return self._shared_channels.begin(owner)

    def renew_channel_shares(self, ticket):
        with self.lock:
            return self._shared_channels.renew(ticket)

    def stage_channel_shares(self, ticket, shares, generation):
        with self.lock:
            if not self._shared_channels.stage(ticket, shares, generation):
                return False
            self._replan()
            return True

    def commit_channel_shares(self, ticket, generation, replacement_frequencies=()):
        """Reduce node shares only after the caller supplies replacement receipts."""
        with self.lock:
            if not self._shared_channels.commit(ticket, generation, replacement_frequencies):
                return False
            self._replan()
            return True

    def release_channel_shares(self, ticket):
        with self.lock:
            if ticket is not self._shared_channels.ticket:
                return False
            self._shared_channels.clear()
            self._replan()
            return True

    @staticmethod
    def _link_macs(link):
        macs = set()
        if link is None:
            return macs
        for value in (getattr(link, "node_id", None),
                      (getattr(link, "identity", None) or {}).get("factory"),
                      (getattr(link, "identity", None) or {}).get("legacy")):
            if isinstance(value, str) and value:
                macs.add(value.lower())
        return macs

    @staticmethod
    def _allows_led(link):
        return link is not None and "noled" not in ((getattr(link, "hello", None) or {}).get("capabilities") or ())

    def _same_mac_link(self, candidate):
        macs = self._link_macs(candidate)
        if not macs:
            return None
        for other in self.links.values():
            if other is candidate or other.closed:
                continue
            if macs & self._link_macs(other):
                return other
        return None

    def scout_top_connected(self):
        """True when a top-connector Scout link is currently open."""
        with self.lock:
            return any(not link.closed and link.transport.startswith("scout-gpio-")
                       for link in self.links.values())

    def scout_usb_connected(self, expected_id=None):
        """True when the exact Scout MAC is already connected over USB."""
        expected = expected_id.lower() if isinstance(expected_id, str) and expected_id else None
        if expected is None:
            return False
        with self.lock:
            for link in self.links.values():
                if link.closed or link.transport.startswith("scout-gpio-"):
                    continue
                if expected in self._link_macs(link):
                    return True
        return False

    def connect_scout(self, connector):
        """Explicit worker-only connection through an accepted experimental profile.

        Ordinary USB discovery never calls this or opens the Scout GPIO port.
        The connector owns the existing hardware lease and verified serial open.
        """
        return self._connect_scout(connector)

    def scout_recovery_status(self, node_id=None):
        """Cached recovery state only; never opens, reads or writes a port."""
        return self._scout_recovery.snapshot(node_id)

    def _connect_scout(self, connector, recovery_token=None):
        if not self.allow_scout:
            raise ValueError(SCOUT_PLATFORM)
        from quartermaster.nodes.scout_managed import ScoutConnector, TRANSPORT
        from quartermaster.nodes.scout_gpio import PORT
        from quartermaster.nodes.scout_companion import CompanionConnector, PORT as COMPANION_PORT, TRANSPORT as COMPANION_TRANSPORT

        companion = type(connector) is CompanionConnector
        transport, path = (COMPANION_TRANSPORT, COMPANION_PORT) if companion else (TRANSPORT, PORT)

        with self.lock:
            if not self.allow_scout or not (isinstance(connector, ScoutConnector) or companion) or not connector.available():
                raise ValueError("Scout experimental transport is not enabled and accepted")
            recovering = recovery_token is not None
            if recovering and not self._scout_recovery.valid(recovery_token):
                raise ValueError("Scout connection was cancelled")
            if not recovering and self._scout_recovery.active():
                raise ValueError("Scout automatic recovery is still finishing")
            if self._scout_connecting or any(link.transport in (TRANSPORT, COMPANION_TRANSPORT) for link in self.links.values()):
                raise ValueError("Scout experimental connection is already open")
            if connector.recovery and self.owner is not None and not recovering:
                raise ValueError("Stop and save the current activity before recovering Scout")
            self._scout_generation += 1
            generation = self._scout_generation
            if recovering:
                recovery_token.connection_generation = generation
            self._scout_connecting = True
        link = None
        try:
            port = connector.open()
            link = NodeLink(path, port, None, self.clock)
            link.hello = hello_record(port.verified_hello)
            link.identity = identity_record(port.verified_identity)
            if link.hello is None or link.identity is None or link.identity["factory"] != link.node_id:
                raise ValueError("Scout experimental identity is incomplete")
            if companion:
                link.companion_profile = replace(connector.profile, expected_factory_id=link.node_id)
                if not link.companion_profile.matches(link.hello):
                    raise ValueError("Scout experimental identity is incomplete")
                companion_channels.bind_identity(link)
            link.ready, link.additive, link.transport = True, True, transport
            link._scout_recovery_token = recovery_token
            with self.lock:
                if generation != self._scout_generation or not self.allow_scout or self._stop.is_set():
                    raise ValueError("Scout connection was cancelled")
                if recovering and (not self._scout_recovery.valid(recovery_token) or
                                   link.node_id != recovery_token.node_id):
                    raise ValueError("Scout recovery identity or activity changed")
                if self._same_mac_link(link) is not None:
                    raise ValueError("This node is already connected on USB")
                if link.node_id in self.links or len(self.links) >= MAX_NODES:
                    raise ValueError("This node is already connected or the node limit is reached")
                link.listener = self
                self.links[link.node_id] = link
                link.scout_scan_band = "auto" if connector.scan_band == "all" else connector.scan_band
                self.last.pop(link.node_id, None)
                self.given.pop(link.node_id, None)
                self.started.discard(link.node_id)
                request = self._identity_request(link)
                entry = self._entry(link.node_id)
                saved = None
                if request is None and entry is not None and not entry.get("wireless") and \
                        entry.get("board") != "scout-c5":
                    entry["board"] = "scout-c5"
                    saved = [dict(item) for item in self.configured]
                self._key = None
                self._replan()
            self._save(saved)
            if request is not None and self.on_identity is not None:
                self.on_identity(request)
            if not recovering:
                from quartermaster.nodes.scout_recovery import connector_factory
                with self.lock:
                    if generation != self._scout_generation or self.links.get(link.node_id) is not link:
                        raise ValueError("Scout connection was cancelled")
                    self._scout_recovery.arm(link.node_id, connector_factory(connector, link.node_id))
            if self.threads and not recovering:
                link.start()
            return link.node_id
        except Exception:
            if link is not None:
                link.stop("")
            raise
        finally:
            with self.lock:
                if generation == self._scout_generation:
                    self._scout_connecting = False

    def disconnect_scout(self):
        """Fence pending opens and close only the experimental GPIO connection."""
        with self.lock:
            self._scout_recovery.cancel(disarm=True)
            self._scout_generation += 1
            self._scout_connecting = False
            links = [link for link in self.links.values() if link.transport.startswith("scout-gpio-")]
        for link in links:
            link.stop("")

    def scout_platform(self, enabled):
        """The host supplies this once before discovery; configuration files cannot enable another platform."""
        with self.lock:
            self.allow_scout = enabled is True
            self._key = None
            self._replan()
        if not self.allow_scout:
            self.disconnect_scout()

    def supported(self, node_id):
        link = self._link(node_id)
        hello = link.hello if link is not None and link.hello else (self.last.get(node_id) or {}).get("hello")
        if companion_channels.scope(link, self.country) == frozenset():
            return False
        return self.allow_scout or not hello or hello.get("board") != "scout-c5"

    def use_adapter(self, board):
        """Set once, before starting discovery. The adapter owns power; the legacy Stamp setting is retained."""
        self.top_reserved = not board.node_enabled
        self.top_on = board.node_enabled
        self.top_port = board.node_port
        self.top_baud, self.top_power, self.top_protocol = BAUD, False, True

    def start(self):
        if self._thread is None:
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, daemon=True, name="nodes")
            self._thread.start()

    def stop(self):
        """Stop looking for nodes and close every port."""
        self._stop.set()
        self.disconnect_scout()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None
        with self.lock:
            links = list(self.links.values())
            dragons = list(self.dragons.values())
        for link in links:
            link.send("STOP")
            link.stop("")
        for dragon in dragons:
            dragon.stop()

    def _loop(self):
        while not self._stop.is_set():
            try:
                self.scan()
            except Exception:
                faults.note("Looking for nodes")
            self._wake.wait(SCAN_SECONDS)
            self._wake.clear()

    @property
    def available(self):
        return self._factory() is not None

    def _factory(self):
        if self.factory is None:
            if self.no_serial:
                return None
            try:
                import serial
            except ImportError:
                self.no_serial, self.error = True, NO_SERIAL
                return None
            self.factory = serial.Serial
        return self.factory

    def _present(self):
        """{device path: path to open} of every USB serial port, from two directory listings."""
        links = hardware.by_id_links(self.by_id)
        present = {}
        for name in hardware.usb_serial_names(self.sys_tty):
            real = os.path.realpath(str(self.dev / name))
            present[real] = (name, links.get(real, str(self.dev / name)))
        return present

    def set_top_port(self, on):
        """A Stamp C5 on the top port's TX, RX, 5 V and GND is looked for, or no longer: the GPS may have the UART."""
        with self.lock:
            self.top_on = bool(on) and not self.top_reserved
        self._wake.set()

    def _top(self):
        """The top port's UART while it is set for a node, held for the nodes and with its 5 V on. None otherwise."""
        real = self.top_port() if self.top_on and not self.top_reserved and self.top_port is not None else None
        if real is not None:
            real = os.path.realpath(real)
        if real != self.top_real:
            self._top_off()
            if real is not None:
                hardware.mark_port(real, "node")
                if self.rails is not None and self.top_power:
                    self.rails.on("node", [hardware.TOP_PORT_POWER])
            self.top_real = real
        return real

    def _top_off(self):
        real = self.top_real
        if real is None:
            return
        self.top_real = None
        with self.lock:
            links = [link for link in self.links.values() if link.real == real]
        for link in links:
            link.send("STOP")
            link.stop("")
        self.ports.pop(real, None)
        self.tries.pop(real, None)
        self.twins.pop(real, None)
        hardware.let_go_port(real, "node")
        hardware.mark_port(real, None)
        if self.rails is not None and self.top_power:
            self.rails.restore("node")

    def scan(self):
        """One look at the USB serial ports: ask each new one that may be a node whether it is."""
        with self.lock:
            self._wireless_coord.tick()
        present = self._present()
        top = self._top()
        if top is not None:
            present[top] = ("top", top)
        now = self.clock()
        gone = [real for real in self.ports if real not in present]
        for real in gone:
            dragon = self.dragons.get(real)
            if dragon is not None:
                dragon.stop()
        hardware.forget_ports(gone)
        for real in gone:
            self.ports.pop(real, None)
            self.tries.pop(real, None)
            self.twins.pop(real, None)
        for real, (name, path) in present.items():
            if real not in self.ports or self.ports[real]["path"] != path:
                usb_id = hardware.NODE_GPIO if real == top else hardware.usb_id_of(name, self.sys_tty)
                self.ports[real] = {"path": path, "usb_id": usb_id, "seen": now}
        gps = os.path.realpath(self.gps_source) if self.gps_source.startswith("/") else None
        with self.lock:
            for real, port in self.ports.items():
                if port["path"] in self.lent and real not in self.away:
                    self.away[real] = self.lent[port["path"]]
                    hardware.hold_port(real, "node")
            for link in self.links.values():
                port = self.ports.get(link.real)
                if port is not None:
                    link.path = port["path"]
            busy = {link.real for link in self.links.values()} | set(self.away) | set(self.twins) | set(self.dragons)
        for real, port in sorted(self.ports.items(), key=lambda item: item[1]["usb_id"] != hardware.NODE_NATIVE):
            native = port["usb_id"] == hardware.NODE_NATIVE
            wired = port["usb_id"] == hardware.NODE_GPIO
            if self._stop.is_set():
                return
            if real in busy or not (native or wired or port["usb_id"] in hardware.NODE_BRIDGES):
                continue
            if hardware.port_holder(real) is not None or not (native or wired) and self._gps_port(real, port, gps):
                continue
            count, after = self.tries.get(real, (0, now))
            if now < after or count >= len(RETRIES) and hardware.port_mark(real) != "node":
                continue
            if self._factory() is None:
                return
            self.error = ""
            if not self._probe(real, port["path"], wired):
                retry = RETRIES[min(count + 1, len(RETRIES) - 1)]
                if hardware.port_mark(real) == "node":
                    retry = NODE_RETRY_SECONDS
                self.tries[real] = (count + 1, self.clock() + retry)

    def _gps_port(self, real, port, gps):
        """A bridge may be the GPS: it is left alone while the GPS layer has not had its look at it."""
        mark = hardware.port_mark(real)
        if mark == "gps" or real == gps:
            return True
        return mark not in ("node", "checked") and self.clock() - port["seen"] < self.bridge_wait

    def _probe(self, real, path, top=False):
        if not hardware.hold_port(real, "node"):
            return False
        try:
            port = open_port(path, self.factory, top, self.top_baud)
        except (OSError, ValueError):
            if top and self.top_protocol:
                self.top_error = "Cannot open adapter UART"
            hardware.let_go_port(real, "node")
            return False
        link = NodeLink(path, port, None, self.clock)
        link.send("HELLO")
        if not link.wait_hello(PROBE_SECONDS):
            if top and self.top_protocol:
                self.top_error = "No Quartermaster Node reply"
            elif dragon_link.recognized(link.text):
                return self._dragon(real, path, link)
            link.stop("")
            hardware.let_go_port(real, "node")
            return False
        if top and self.top_protocol:
            if link.hello["protocol"] != PROTOCOL:
                self.top_error = "Unsupported Node protocol"
                link.stop("")
                hardware.let_go_port(real, "node")
                return False
            self.top_error = ""
        hardware.mark_port(real, "node")
        self.tries.pop(real, None)
        with self.lock:
            other = self.links.get(link.node_id)
            if other is None or other.closed:
                other = self._same_mac_link(link)
            if other is not None and not other.closed:
                self.twins[real] = other.node_id
                link.stop("")
                hardware.let_go_port(real, "node")
                return True
            link.listener = self
            self.links[link.node_id] = link
            self.last.pop(link.node_id, None)
            self.given.pop(link.node_id, None)
            self.started.discard(link.node_id)
            request = self._identity_request(link)
            entry = self._entry(link.node_id)
            if entry is not None and entry.get("led") and self.supported(link.node_id) and self._allows_led(link):
                link.send("LED", *entry["led"].split(","))
            self._replan()
        if request is not None and self.on_identity is not None:
            self.on_identity(request)
        if self.threads:
            link.start()
        return True

    def _dragon(self, real, path, link):
        """A Dragon Detector answered instead of a node: keep its port open and read its alerts."""
        def gone():
            with self.lock:
                self.dragons.pop(real, None)
            hardware.let_go_port(real, "node")
        dragon = dragon_link.DragonLink(path, link.port, self._dragon_alert, gone, link.text)
        hardware.mark_port(real, "dragon")
        self.tries.pop(real, None)
        with self.lock:
            self.dragons[real] = dragon
        if self.threads:
            dragon.start()
        return True

    def _dragon_alert(self, alert):
        sink = self.dragon_sink
        if sink is not None:
            sink(alert)

    def pump(self):
        """Read every port once. For tests and for a caller without threads."""
        with self.lock:
            links = list(self.links.values())
            dragons = list(self.dragons.values())
        for link in links:
            link.pump()
        for dragon in dragons:
            if not dragon.pump():
                dragon.stop()
        with self.lock:
            self._wireless_coord.tick()

    def _entry(self, node_id):
        return next((entry for entry in self.configured if entry["id"] == node_id), None)

    def _link(self, node_id):
        """The node's link on USB, else the one through the hub."""
        return self.links.get(node_id) or self.air.get(node_id)

    def _members(self):
        """The nodes in use: in the settings, plugged in or heard through the hub, and speaking this protocol. The
        hub is not one: it scans nothing."""
        usb = [node_id for node_id, link in self.links.items() if self._entry(node_id) is not None
               and not self._entry(node_id).get("hub") and link.hello and link.hello["protocol"] == PROTOCOL
               and self.supported(node_id)]
        return sorted(usb + self._air_members(self.clock()))

    def _air_members(self, now):
        if self.hub_link is None or not self.hub_ok:
            return []
        return [node_id for node_id, air in self.air.items() if node_id not in self.links and air.up(now)
                and air.hello and air.hello["protocol"] == PROTOCOL and (self._entry(node_id) or {}).get("wireless")
                and self.supported(node_id)]

    def _hub_id(self):
        return next((entry["id"] for entry in self.configured if entry.get("hub")), None)

    def _follow_hub(self):
        """Start with the hub when its link comes, and let go of its wireless nodes when it goes. Call with the
        lock."""
        node_id = self._hub_id()
        hub = self.links.get(node_id) if node_id is not None else None
        if hub is not None and not (hub.hello and hub.hello["protocol"] == PROTOCOL and self.supported(node_id)):
            hub = None
        if hub is self.hub_link:
            return
        self._drop_air(NO_HUB)
        self.hub_link = hub
        if hub is not None:
            self.started.discard(node_id)
            self.given.pop(node_id, None)
            self._begin_hub(hub)

    def _drop_air(self, error):
        for node_id, air in self.air.items():
            self.last[node_id] = self._last_of(air)
            if self.owner is not None and node_id in self.plans:
                self.left[node_id] = error
        if self.hub_link is not None:
            self.hub_link.riders = ()
        self.air, self.joins, self.admitting, self.forgotten = {}, {}, {}, {}
        self.cycle, self.listed = None, []
        self.hub_ok = self.hub_run = False
        self.hub_said = self.hub_sent = None
        self.pair_until = 0.0
        self.hub_error = self.pair_error = ""

    def _begin_hub(self, link):
        """Make the node a hub. Harmless when it already is one with this key. A hub in settings that lost the key
        gets a new one, so its wireless nodes have to be added again."""
        self.hub_error = ""
        if "espnow" not in link.hello["capabilities"]:
            self.hub_error = NO_ESPNOW
            return
        if self.key is None:
            self.key = secrets.token_hex(16)
            if self.on_key is not None:
                self.on_key(self.key)
        self.cycle, self.listed = None, []
        link.send("HUB", HUB_CHANNEL, self.key)
        self.hub_sent = self.clock()

    def _hub_up(self):
        """The node answered as a hub. #HUB stops what it ran, so it is started again for a running scan."""
        if not self.hub_ok:
            self.hub_ok, self.hub_run, self.hub_error = True, False, ""
            if self.hub_link is not None and self.hub_link.transport == "scout-gpio-sync2w-v1":
                # Companion advertises coordination only after HUB succeeds.
                # Discover that live capability before assigning wireless work.
                self.hub_link.send("HELLO")
            self._replan()
        if self.owner is not None:
            self._run_hub(True)

    def _run_hub(self, on):
        hub = self.hub_link
        if hub is None or not self.hub_ok or self.hub_run == on:
            return
        hub.send("START" if on else "STOP")
        self.hub_run = on
        self.nudged[hub.node_id] = self.clock()

    def _air_link(self, node_id):
        """The link of a wireless node through the hub, made when it is first heard of. Call with the lock."""
        air = self.air.get(node_id)
        if air is None:
            air = self.air[node_id] = AirLink(node_id, self.hub_link, self, self.clock)
            self.hub_link.riders = tuple(self.air.values())
            self.last.pop(node_id, None)
        return air

    def _replan(self):
        """Share the channels again if who is in use, their Bluetooth or the country changed. Call with the lock."""
        self._shared_channels.expire()
        self._follow_hub()
        members = self._members()
        air = frozenset(node_id for node_id in members if node_id not in self.links)
        relayed = frozenset(node_id for node_id in air if self.air[node_id].hops > 1)
        nodes = tuple((node_id, self.scan_capabilities(node_id),
                       self._entry(node_id)["ble"] and self.ble) for node_id in members)
        additive = frozenset(node_id for node_id in members if self._link(node_id).additive)
        scopes = {node_id: companion_channels.scope(self._link(node_id), self.country) for node_id in members}
        key = (self.country, nodes, self.bands, air, relayed, additive, tuple(sorted(scopes.items())),
               self._shared_channels.revision)
        if key == self._key:
            return
        self._key = key
        if self.owner is not None:
            for node_id in set(self.plans) - set(members):
                if node_id in self.air and node_id not in self.links:
                    self.left[node_id] = AWAY
        # Experimental top-connector nodes add coverage. They never take a
        # channel share away from ordinary USB nodes or advertise replacement
        # coverage to the external USB Wi-Fi planner.
        plans = {}
        groups = (nodes,) if not additive else tuple(
            tuple(node for node in nodes if (node[0] in additive) is extra) for extra in (False, True))
        for group in groups:
            plans.update(planner.make(self.country, group, self.plans, self.version + 1,
                                      bands=self.bands, slow=air, relayed=relayed))
        # The exclusive local Companion belongs to the additive fallback group.
        # Constrain that initial plan before sending it or applying a shared
        # override. Other nodes keep their ordinary country/channel allocation.
        for node_id, scope in scopes.items():
            if scope is None:
                continue
            plan = plans[node_id]
            ghz2, ghz5 = planner.bitmaps(item for item in planner.share_of(plan) if item in scope)
            changed = plan._replace(version=self.version + 1, ghz2=ghz2, ghz5=ghz5)
            old = self.plans.get(node_id)
            plans[node_id] = old if old is not None and old._replace(version=changed.version) == changed else changed
        plans = self._shared_channels.apply(plans, self.version + 1)
        if any(plan.version == self.version + 1 for plan in plans.values()):
            self.version += 1
        self.plans = plans
        self._push()

    def _push(self, only=None):
        """Give each node in use its plan and start it. Call with the lock."""
        if self.owner is None:
            return
        now = self.clock()
        for node_id, plan in self.plans.items():
            link = self._link(node_id)
            if link is None or only not in (None, node_id):
                continue
            if self.given.get(node_id) != plan.version and self.refused.get(node_id) != plan.version:
                if link.send("PLAN", *planner.arguments(plan)):
                    link._shared_requests["PLAN"] = (plan.version, self.recording_generation, now)
                    link._control_evidence.pop("PLAN", None)
                self.given[node_id] = plan.version
            if node_id not in self.started:
                if node_id in self.links:
                    if link.send("START"):
                        link._shared_requests["START"] = (plan.version, self.recording_generation, now)
                        link._control_evidence.pop("START", None)
                self.started.add(node_id)
            self.nudged[node_id] = now
        self._run_hub(True)
        self._wireless_coord.tick()

    def greeting(self, link, hello, identity):
        """Serialize identity changes with settings saves. A replaced USB board needs a fresh probe."""
        request = None
        with self.lock:
            if link.closed:
                return
            previous = link.hello
            changed = previous and (previous["id"] != hello["id"] or previous["board"] != hello["board"])
            if changed and not link.AIR:
                # Close using the original ID so dictionary keys, plans and port ownership stay consistent.
                link._close(IDENTITY_REVIEW)
                return
            link.hello, link.identity = hello, identity
            if not link.AIR:
                request = self._identity_request(link)
            if changed:
                self._key = None
                self._replan()
            self.heard(link, hello["plan"], hello["state"])
        if request is not None and self.on_identity is not None:
            self.on_identity(request)

    def heard(self, link, plan_version, state):
        """A node said which plan it scans with and whether it runs: bring it back in line when it is not."""
        with self.lock:
            self._wireless_coord.tick()
            node_id, now = link.node_id, self.clock()
            if link is self.hub_link:
                self._hub_heard(link, state, now)
                return
            wait = NUDGE_SECONDS if node_id in self.links else AIR_NUDGE_SECONDS
            if self._link(node_id) is not link or now - self.nudged.get(node_id, now - wait) < wait:
                return
            plan = self.plans.get(node_id) if self.owner is not None else None
            if plan is None:
                if state == "run" and node_id in self.links:
                    link.send("STOP")
                    self.nudged[node_id] = now
                return
            if plan_version != plan.version:
                self.given.pop(node_id, None)
            if state != "run" and node_id in self.links:
                self.started.discard(node_id)
            if node_id not in self.given or node_id not in self.started:
                self._push(node_id)

    def _hub_heard(self, hub, state, now):
        """A hub that is idle and has said no @C for a while restarted as a USB node: it is made a hub again. A hub
        runs while a wardrive or Recon does, so that its wireless nodes scan."""
        said = [moment for moment in (self.hub_said, self.hub_sent) if moment is not None]
        if said and state != "run" and now - max(said) >= HUB_QUIET_SECONDS:
            self.hub_ok = self.hub_run = False
            self._begin_hub(hub)
            return
        if not self.hub_ok or now - self.nudged.get(hub.node_id, now - NUDGE_SECONDS) < NUDGE_SECONDS:
            return
        if self.owner is not None and state != "run":
            self.hub_run = False
            self._run_hub(True)
        elif self.owner is None and state == "run":
            self.hub_run = True
            self._run_hub(False)

    def restarted(self, link):
        """The node counts its lines from 0 again. A hub has then lost its role and is made a hub again."""
        with self.lock:
            self._wireless_coord.invalidate(link)
            link._control_evidence.clear()
            link._status_evidence = None
            if link is self.hub_link:
                self.hub_ok = self.hub_run = False
                self.hub_said = None
                self._begin_hub(link)

    def hub_line(self, link, kind, fields, now):
        """@C, @N and @J of the hub."""
        entries = None
        with self.lock:
            if link is not self.hub_link:
                return
            if kind == "C" and len(fields) == 8 and fields[3].isdigit():
                if self.cycle is not None:
                    self.listed = (self.listed + [self.cycle])[-2:]
                self.cycle = set()
                self.hub_said = now
                self.pair_until = now + int(fields[3])
                self._hub_up()
            elif kind == "N" and len(fields) in (8, 10):
                entries = self._air_heard(link, fields, now)
            elif kind == "J" and len(fields) == 6 and len(fields[2]) == 12 and fields[2].lower() not in self.links:
                node_id = fields[2].lower()
                rssi = int(fields[3]) if fields[3].lstrip("-").isdigit() else None
                self.joins[node_id] = {"id": node_id, "rssi": rssi, "firmware": fields[4], "board": fields[5],
                                       "at": now}
        self._save(entries)

    def _air_heard(self, hub, fields, now):
        """An @N line: how the hub hears one wireless node. A node the settings do not have is forgotten, and a node
        also on USB is left as it is. Returns the entries to save when it shows that a node was added."""
        node_id = fields[2].lower()
        if len(node_id) != 12 or node_id in self.links:
            return None
        if self.cycle is not None:
            self.cycle.add(node_id)
        entries = self._admitted(True, node_id)
        entry = self._entry(node_id)
        if entry is None or not entry.get("wireless"):
            if now - self.forgotten.get(node_id, now - FORGET_SECONDS) >= FORGET_SECONDS:
                hub.send("FORGET", node_id)
                self.forgotten[node_id] = now
            return entries
        air = self._air_link(node_id)
        air.link = fields[3]
        try:
            if fields[4]:
                heard = now - int(fields[4]) / 1000
                if air.heard is None or heard > air.heard:
                    air.heard = heard
            if fields[5]:
                air.rssi = int(fields[5])
            air.frames, air.resent = int(fields[6]), int(fields[7])
            if len(fields) == 10:
                air.via = fields[8].lower() or None
                air.hops = max(1, int(fields[9] or 1))
        except ValueError:
            hub.bad += 1
        if air.hello is None and air.up(now) and (air.asked is None or now - air.asked >= HELLO_SECONDS):
            air.asked = now
            air.send("HELLO")
        self._replan()
        return entries

    def relayed(self, hub, fields, now, metadata=None):
        """An @R line: one line of a wireless node, read as its own link reads it."""
        if hub is not self.hub_link:
            return
        node_id = fields[1]
        air = self.air.get(node_id)
        if air is None:
            with self.lock:
                if node_id in self.links or hub is not self.hub_link or \
                        not (self._entry(node_id) or {}).get("wireless"):
                    return
                air = self._air_link(node_id)
        elif node_id in self.links:
            return
        inner = fields[2:]
        inner[0] = inner[0][1:]
        fresh = air.hello is None or not air.up(now)
        air.heard = now
        previous_generation = air._input_generation
        air._input_generation = hub._input_generation
        try:
            air._fields(inner, now, metadata)
        finally:
            air._input_generation = previous_generation
        if fresh:
            with self.lock:
                self._replan()

    def garbled(self, hub, raw_id):
        """An @R line with a wrong checksum is counted on its node, when the id in it is one."""
        air = self.air.get(raw_id.decode("ascii", "replace")) if hub is self.hub_link else None
        if air is None:
            return False
        air.bad += 1
        return True

    def answered(self, link, name, ok, detail):
        """A plan the node refused is not sent again; one garbled on the way is, at the next nudge."""
        if link is self.hub_link and name in ("HUB", "ADMIT", "PAIR"):
            entries = None
            with self.lock:
                if name == "HUB":
                    if ok:
                        self._hub_up()
                    else:
                        self.hub_error = NO_ESPNOW if detail == "unknown" else HUB_FAILED
                elif name == "ADMIT":
                    entries = self._admitted(ok, detail)
                elif ok and detail.isdigit():
                    self.pair_until = self.clock() + int(detail)
            self._save(entries)
            return
        if name == "PLAN" and not ok and detail in PLAN_FIELDS:
            with self.lock:
                if self._link(link.node_id) is not link:
                    return
                plan = self.plans.get(link.node_id)
                if plan is not None:
                    self.refused[link.node_id] = plan.version

    def _admitted(self, ok, detail):
        """The hub took a new wireless node, or did not. A refusal does not say which node: the oldest one waiting
        stops showing as being added, but any node tried in the last minute is still added when the hub lists it.
        Returns the entries to save. Call with the lock."""
        if not ok:
            self.pair_error = ADMIT_ERRORS.get(detail, ADMIT_ERRORS["radio"])
            if self.hub_link is not None and self.hub_link.transport == "scout-gpio-sync2w-v1":
                self.pair_error = {
                    "full": "Companion hub peer capacity reached",
                    "storage": "Companion could not save the paired node",
                    "busy": "Companion hub is busy; wait for cleanup",
                }.get(detail, self.pair_error)
            if self.admitting:
                del self.admitting[min(self.admitting, key=lambda node_id: self.admitting[node_id][1])]
            return None
        node_id = detail.lower()
        tried = self.tried.get(node_id)
        if node_id not in self.admitting and (tried is None or self.clock() - tried[1] >= FORGET_SECONDS):
            return None
        name, _ = self.admitting.pop(node_id, None) or tried
        self.tried.pop(node_id, None)
        if self.cycle is not None:
            self.cycle.add(node_id)
        self.joins.pop(node_id, None)
        self.forgotten.pop(node_id, None)
        entry = self._entry(node_id)
        if entry is None:
            if sum(1 for other in self.configured if other.get("wireless")) >= MAX_WIRELESS or \
                    len(self.configured) >= MAX_TOTAL:
                self.pair_error = FULL_WIRELESS if len(self.configured) < MAX_TOTAL else FULL
                return None
            self.configured.append(node_entries([{"id": node_id, "name": name, "wireless": True}])[0])
        elif entry.get("hub"):
            return None
        else:
            entry["wireless"] = True
        return self._changed()

    def sightings(self, link, wifi, ble, generation=None):
        # Lock order is callback gate -> manager lock. The sink runs without
        # the manager lock, and detach waits outside any engine sink lock.
        with self._callback_gate:
            with self.lock:
                sinks = self.sinks
                if sinks is None or link.node_id not in self.plans or self._link(link.node_id) is not link or \
                        generation is not None and generation != self.recording_generation:
                    return
                if link.additive and self._recording_started is not None:
                    def current(record):
                        latest = record.get("observation_latest_monotonic")
                        return latest is None or latest >= self._recording_started
                    wifi, ble = list(filter(current, wifi)), list(filter(current, ble))
                adapter = self._adapter(link.node_id) if wifi else None
            if wifi:
                sinks[0](wifi, adapter)
            # A callback may itself detach. Recheck before the second sink.
            with self.lock:
                same = self.sinks is sinks
            if same and ble and sinks[1] is not None:
                sinks[1](ble)

    def closed(self, link):
        with self.lock:
            node_id = link.node_id
            if node_id is not None and self.links.get(node_id) is link:
                del self.links[node_id]
                self.last[node_id] = self._last_of(link)
                self.given.pop(node_id, None)
                self.started.discard(node_id)
                if self.owner is not None and node_id in self.plans:
                    self.left[node_id] = link.error
                macs = self._link_macs(link)
                for real in [real for real, other in self.twins.items()
                             if other == node_id or (isinstance(other, str) and other.lower() in macs)]:
                    del self.twins[real]
                    self.tries[real] = (0, self.clock())
                self._prune_identity_errors()
                self._replan()
                if link.transport in ("scout-gpio-poll-v2", "scout-gpio-sync2w-v1") and link.error == SCOUT_INTERRUPTED:
                    status = self.last[node_id].get("transport_status") or {}
                    self._scout_recovery.failed_link(link, status.get("failure_reason"))
            if link.real not in self.away:
                hardware.let_go_port(link.real, "node")
                self.tries[link.real] = (0, self.clock() + 1.0)
        self._wake.set()

    @staticmethod
    def _last_of(link):
        last = {"hello": link.hello, "status": link.status, "error": link.error, "heard": link.heard,
                "lost": link.lost, "bad": link.bad, "late": link.late, "rssi": getattr(link, "rssi", None)}
        if link.transport in ("scout-gpio-poll-v2", "scout-gpio-sync2w-v1"):
            snapshot = getattr(link.port, "status_snapshot", None)
            last.update(transport=link.transport, transport_status=snapshot() if snapshot is not None else None)
        return last

    def attach(self, owner, wifi_sink, ble_sink=None, ble=True, bands=None):
        """A wardrive or Recon starts: the nodes in use get their plans and start. Bluetooth only with ble, Wi-Fi
        only on the bands kept (None: all)."""
        with self._callback_gate, self.lock:
            self._scout_recovery.new_activity()
            self._wireless_coord.reset(revoke=True)
            self.recording_generation += 1
            self._recording_started = self.clock()
            self.owner, self.sinks, self.ble = owner, (wifi_sink, ble_sink), bool(ble)
            self.bands = None if bands is None else frozenset(bands)
            self.given, self.started, self.refused, self.nudged, self.left = {}, set(), {}, {}, {}
            self._key = None
            self._replan()

    def detach(self, owner):
        with self._callback_gate, self.lock:
            if self.owner is not owner:
                return
            self._wireless_coord.reset(revoke=True)
            self._scout_recovery.cancel()
            self.recording_generation += 1
            self._recording_started = None
            for node_id in self.started:
                link = self.links.get(node_id)
                if link is not None:
                    link.send("STOP")
            self._run_hub(False)
            self.owner = self.sinks = self.bands = None
            self.ble = True
            self.started, self.given, self.left = set(), {}, {}
            self._key = None
            self._replan()

    def in_use(self):
        with self.lock:
            return self._members()

    def wifi_bands(self):
        """The Wi-Fi capabilities ("wifi24", "wifi5") the nodes in use have between them."""
        with self.lock:
            found = set()
            for node_id in self._members():
                link = self._link(node_id)
                if link is not None and link.hello and not link.additive:
                    found |= {cap for cap in self.scan_capabilities(node_id) if cap in ("wifi24", "wifi5")}
            return tuple(sorted(found))

    def scan_capabilities(self, node_id):
        """Intersect a node's reported capabilities with its saved band choice and physical chip limits."""
        link = self._link(node_id)
        hello = link.hello if link is not None and link.hello else (self.last.get(node_id) or {}).get("hello")
        if not hello:
            return ()
        caps = set(native_capabilities(hello))
        band = (self._entry(node_id) or {}).get("wifi_band", "auto")
        if band == "2.4":
            caps.discard("wifi5")
        if band == "5":
            caps.discard("wifi24")
        return tuple(sorted(caps))

    def adapters(self):
        """Each node of the running wardrive or Recon as an adapter, for the screens that list them."""
        with self.lock:
            if self.owner is None:
                return []
            ids = sorted(set(self.plans) | set(self.left))
            return [self._adapter(node_id) for node_id in ids if self._entry(node_id) is not None]

    def active_count(self, owner):
        """Scanners confirmed running this owner's current plan, counted once.

        A configured node, a sent START, or a connected bridge alone is not a
        running scanner. This is a cached status read and sends no commands.
        """
        with self.lock:
            if owner is None or self.owner is not owner:
                return 0
            count = 0
            for node_id in set(self._members()):
                plan, link = self.plans.get(node_id), self._link(node_id)
                if plan is None or link is None or getattr(link, "closed", False) or \
                        node_id in self.identity_errors or node_id in self.lent.values() or \
                        self.refused.get(node_id) == plan.version or (self._entry(node_id) or {}).get("hub"):
                    continue
                reported = link.status or link.hello or {}
                if reported.get("state") != "run" or reported.get("plan") != plan.version:
                    continue
                if planner.share_of(plan) or plan.ble and "ble" in self.scan_capabilities(node_id):
                    count += 1
            return count

    def _adapter(self, node_id):
        link = self._link(node_id)
        status = link.status if link is not None else None
        plan = self.plans.get(node_id)
        bands = sorted({band for band, _ in planner.share_of(plan)}, key=("2.4", "5").index) if plan else []
        label = "Node %s" % self._name(node_id)
        return {"interface": label, "label": label, "method": "node", "node": node_id,
                "transport": link.transport if link is not None else "",
                "additive": link.additive if link is not None else False,
                "sweeps": status["sweeps"] if status else 0,
                "sweep_seconds": status["sweep_ms"] / 1000 if status and status["sweeps"] else None,
                "error": self._error(node_id), "bands": bands}

    def _name(self, node_id):
        entry = self._entry(node_id)
        return entry["name"] if entry is not None and entry["name"] else node_id[-4:].upper()

    def _error(self, node_id):
        if self.allow_scout and companion_channels.scope(self._link(node_id), self.country) == frozenset():
            return IDENTITY_REVIEW
        if not self.supported(node_id):
            return SCOUT_PLATFORM
        if node_id in self.identity_errors:
            return self.identity_errors[node_id]
        link, entry = self.links.get(node_id), self._entry(node_id)
        if link is None and node_id in self.lent.values():
            return UPDATING
        if link is None and entry is not None and entry.get("wireless"):
            if self.hub_link is None or not self.hub_ok:
                return NO_HUB if self._hub_id() is not None else NO_HUB_SET
            link = self.air.get(node_id)
            if link is None or not link.up(self.clock()):
                unlisted = len(self.listed) == 2 and node_id not in self.cycle and \
                    not any(node_id in cycle for cycle in self.listed)
                return NOT_ON_HUB if unlisted else AWAY
        if link is None:
            return self.left.get(node_id) or (self.last.get(node_id) or {}).get("error") or NOT_PLUGGED
        if link.hello and link.hello["protocol"] != PROTOCOL:
            protocol = link.hello["protocol"]
            return OLDER if protocol.isdigit() and int(protocol) < int(PROTOCOL) else NEWER
        if entry is not None and entry.get("hub"):
            return self.hub_error
        plan = self.plans.get(node_id)
        if plan is not None and self.refused.get(node_id) == plan.version:
            return REFUSED
        if entry is not None and entry["ble"] and self.ble and link.hello and \
                "ble" not in link.hello["capabilities"] and "block" not in link.hello["capabilities"]:
            return NO_BLE
        return ""

    def node(self, node_id):
        """Everything the screens show about one node, plugged in, heard through the hub, or neither."""
        with self.lock:
            now = self.clock()
            link, entry = self.links.get(node_id), self._entry(node_id)
            air = self.air.get(node_id) if link is None else None
            live = link or air
            last = self.last.get(node_id) or {}
            connected = link is not None or air is not None and self.hub_ok and air.up(now)
            hello = live.hello if live is not None and live.hello else last.get("hello")
            capabilities = list(native_capabilities(hello))
            if "block" in capabilities:
                # Legacy bridged receivers include external 6 GHz radios.
                # They remain independent of native ESP32 channel ownership.
                capabilities = list(hello["capabilities"])
            status = live.status if live is not None and live.status else last.get("status")
            heard = live.heard if live is not None and live.heard is not None else last.get("heard")
            plan = self.plans.get(node_id)
            share = planner.share_of(plan) if plan else []
            state = (status or hello)["state"] if connected and (status or hello) else ""
            info = dict.fromkeys(("board", "firmware", "chip", "flash_mb", "psram_mb"))
            if self.allow_scout and not hello and entry and entry.get("board") == "scout-c5":
                info["board"] = "scout-c5"
            info.update((key, hello[key]) for key in info if hello)
            hub = bool(entry and entry.get("hub"))
            transport_port = (air.hub.port if air is not None else link.port if link is not None else None)
            snapshot = getattr(transport_port, "status_snapshot", None)
            info.update({
                "id": node_id, "name": self._name(node_id), "configured": entry is not None,
                "connected": connected, "port": link.path if link is not None else "", "state": state,
                "top_port": link is not None and (link.real == self.top_real or link.transport.startswith("scout-gpio-")),
                "transport": live.transport if live is not None else last.get("transport", "") if self.allow_scout else "",
                "additive": live.additive if live is not None else False,
                "transport_status": snapshot() if snapshot is not None else last.get("transport_status") if self.allow_scout else None,
                "capabilities": capabilities,
                "ble": bool(entry and entry["ble"]), "led": entry.get("led", "") if entry else "",
                "wifi_band": entry.get("wifi_band", "auto") if entry else "auto",
                "wireless": bool(entry and entry.get("wireless")), "hub": hub,
                "hub_ready": hub and link is not None and link is self.hub_link and self.hub_ok,
                "wireless_nodes": sum(1 for other in self.air.values() if other.up(now)) if hub else 0,
                "link_rssi": air.rssi if air is not None else last.get("rssi") if link is None else None,
                "via": air.via if air is not None else None, "hops": air.hops if air is not None else 1,
                "in_use": self.owner is not None and connected and node_id in self.plans,
                "plan_version": plan.version if plan else 0, "plan_channels": [ch for _, ch in share],
                "plan_bands": sorted({band for band, _ in share}, key=("2.4", "5").index),
                "networks": status["networks"] if status else 0, "devices": status["devices"] if status else 0,
                "sweeps": status["sweeps"] if status else 0,
                "sweep_seconds": status["sweep_ms"] / 1000 if status and status["sweeps"] else None,
                "last_heard": now - heard if heard is not None else None,
                "dropped": status["dropped"] if status else 0,
                "lost": live.lost if live is not None else last.get("lost", 0),
                "bad": live.bad if live is not None else last.get("bad", 0),
                "late": live.late if live is not None else last.get("late", 0),
                "error": self._error(node_id), "note": live.notes[-1][1] if live is not None and live.notes else "",
                "updating": node_id in self.lent.values()})
            return info

    def known(self):
        """The nodes in the settings, in their order."""
        with self.lock:
            ids = [entry["id"] for entry in self.configured]
        return [self.node(node_id) for node_id in ids]

    def found(self):
        """Nodes plugged in that are not in the settings yet."""
        return [node for node in self.detected() if self.supported(node["id"])]

    def detected(self):
        """Include unsupported identities so flashing cannot mistake them for blank generic boards."""
        with self.lock:
            ids = sorted(node_id for node_id in self.links if self._entry(node_id) is None)
        return [self.node(node_id) for node_id in ids]

    def entries(self):
        """The nodes as the settings keep them."""
        with self.lock:
            return [dict(entry) for entry in self.configured]

    def names(self):
        """The names of the wireless nodes in the settings, by id. Cheap enough for every frame."""
        with self.lock:
            return {entry["id"]: self._name(entry["id"]) for entry in self.configured if entry.get("wireless")}

    def stranded(self, node_id):
        """How many wireless nodes would have to be added again if this node became the hub: the ones of another
        hub, which this one does not know. The node that was the hub last still knows them, even while it is not."""
        with self.lock:
            entry = self._entry(node_id) or {}
            if entry.get("hub") or entry.get("last_hub"):
                return 0
            return self.wireless()

    def wireless(self):
        """How many wireless nodes are in the settings."""
        with self.lock:
            return sum(1 for entry in self.configured if entry.get("wireless"))

    def _changed(self):
        """Call with the lock, then give what it returns to _save() without it."""
        self._key = None
        self._prune_identity_errors()
        self._replan()
        return [dict(entry) for entry in self.configured]

    def _save(self, entries):
        if entries is not None and self.on_change is not None:
            self.on_change(entries)

    def configure(self, cfg):
        """Take the nodes and the country from the settings again."""
        with self.lock:
            self.configured = node_entries(cfg.get("nodes", []))
            self.country = cfg.get("country", self.country)
            self.gps_source = cfg.get("gps_source", self.gps_source)
            self.key = cluster_key(cfg.get("cluster_key")) or self.key
            self._key = None
            self._prune_identity_errors()
            self._replan()

    def add(self, node_id, name=""):
        """Put a node in the settings. Raises ValueError with words for the screen when there is no room."""
        if not self.supported(node_id):
            raise ValueError(SCOUT_PLATFORM)
        entry = node_entries([{"id": str(node_id), "name": name}])
        if not entry:
            raise ValueError(NOT_A_NODE)
        with self.lock:
            if self._entry(entry[0]["id"]) is not None:
                return
            if len(self.configured) >= MAX_TOTAL:
                raise ValueError(FULL)
            if sum(1 for other in self.configured if not other.get("wireless")) >= MAX_NODES:
                raise ValueError(FULL_USB)
            link = self.links.get(node_id)
            if self.allow_scout and link is not None and link.hello and link.hello.get("board") == "scout-c5":
                entry[0]["board"] = "scout-c5"
            if link is not None and link.transport in ("scout-gpio-poll-v2", "scout-gpio-sync2w-v1"):
                entry[0]["wifi_band"] = link.scout_scan_band
            self.configured.append(entry[0])
            entries = self._changed()
        self._save(entries)

    def remove(self, node_id):
        """Take a node out of the settings. The hub forgets a wireless node now, or when it is next plugged in; a hub
        stops being one."""
        with self.lock:
            if node_id == self._scout_recovery.node_id:
                self._scout_recovery.cancel(disarm=True)
            entry = self._entry(node_id) or {}
            link = self.links.get(node_id)
            if entry.get("wireless") and self.hub_link is not None and self.hub_ok:
                self.hub_link.send("FORGET", node_id)
                self.forgotten[node_id] = self.clock()
            if entry.get("hub") and link is not None:
                link.send("USB")
            air = self.air.pop(node_id, None)
            if air is not None:
                self.hub_link.riders = tuple(self.air.values())
            self.configured = [entry for entry in self.configured if entry["id"] != node_id]
            entries = self._changed()
        self._save(entries)

    def set_hub(self, node_id, on):
        """Make a node on USB the hub of the wireless nodes, or stop it being one. There is one hub: turning it on
        for one node turns it off for the others. The key the hub and its nodes share is made the first time and
        kept in the settings. Raises ValueError with words for the screen when the node cannot be a hub."""
        key = entries = None
        with self.lock:
            if on and not self.supported(node_id):
                raise ValueError(SCOUT_PLATFORM)
            entry = self._entry(node_id)
            if entry is None or bool(entry.get("hub")) == bool(on):
                return
            link = self.links.get(node_id)
            if on:
                if link is not None and "espnow" not in link.hello["capabilities"]:
                    raise ValueError(NO_ESPNOW)
                if self.key is None:
                    self.key = key = secrets.token_hex(16)
                if self.hub_link is not None and self.hub_link is not link:
                    self.hub_link.send("USB")
                for other in self.configured:
                    other.pop("hub", None)
                    other.pop("last_hub", None)
                entry.pop("wireless", None)
                entry["hub"] = entry["last_hub"] = True
            else:
                del entry["hub"]
                if link is not None:
                    link.send("USB")
            entries = self._changed()
        if key is not None and self.on_key is not None:
            self.on_key(key)
        self._save(entries)

    def hub(self):
        """The hub in the settings, or None: whether it answers as one, how long pairing stays open, and how many
        wireless nodes it hears."""
        with self.lock:
            node_id = self._hub_id()
            if node_id is None:
                return None
            now = self.clock()
            ready = self.hub_link is not None and self.hub_ok
            return {"id": node_id, "name": self._name(node_id), "connected": node_id in self.links, "ready": ready,
                    "error": self._error(node_id), "pairing": max(0, int(self.pair_until - now + 0.999)) if ready
                    else 0, "nodes": sum(1 for air in self.air.values() if air.up(now)) if ready else 0,
                    "note": self.pair_error}

    def pair(self, seconds=PAIR_SECONDS):
        """Open the hub's pairing window for that long; 0 closes it. False when there is no hub that answers."""
        with self.lock:
            hub = self.hub_link
            if hub is None or not self.hub_ok:
                return False
            hub.send("PAIR", str(int(seconds)))
            self.pair_until = self.clock() + seconds
            self.pair_error = ""
            if not seconds:
                self.joins.clear()
            return True

    def joining(self):
        """The wireless nodes that asked the hub to join in the last 30 s, with "adding" while #ADMIT waits."""
        with self.lock:
            now = self.clock()
            return [dict(join, adding=node_id in self.admitting) for node_id, join in sorted(self.joins.items())
                    if now - join["at"] < JOIN_SECONDS and node_id not in self.links]

    def admit(self, node_id, name=""):
        """Add a wireless node that asked to join. It is put in the settings when the hub has taken it. False when
        there is no hub that answers; ValueError with words for the screen when there is no room."""
        with self.lock:
            hub = self.hub_link
            if hub is None or not self.hub_ok:
                return False
            entry = self._entry(node_id)
            if entry is None and len(self.configured) >= MAX_TOTAL:
                raise ValueError(FULL)
            if entry is None and sum(1 for other in self.configured if other.get("wireless")) >= MAX_WIRELESS:
                raise ValueError(FULL_WIRELESS)
            hub.send("ADMIT", node_id)
            self.admitting[node_id] = self.tried[node_id] = (" ".join(str(name).split())[:NODE_NAME_MAX],
                                                             self.clock())
            self.pair_error = ""
            return True

    def rename(self, node_id, name):
        self._set(node_id, "name", " ".join(str(name).split())[:NODE_NAME_MAX])

    def set_ble(self, node_id, on):
        self._set(node_id, "ble", bool(on))

    def set_wifi_band(self, node_id, band):
        if band not in ("auto", "2.4", "5"):
            raise ValueError("Choose a supported Wi-Fi band")
        with self.lock:
            node = self.node(node_id)
            if band == "5" and (chip_of(node["board"]) != "c5" or "wifi5" not in node["capabilities"]):
                raise ValueError("5 GHz only needs an ESP32-C5 with 5 GHz support")
            if band == "2.4" and "wifi24" not in node["capabilities"]:
                raise ValueError("This node does not report 2.4 GHz support")
            if node["hub"]:
                raise ValueError("A hub relays wireless nodes; it does not scan")
        self._set(node_id, "wifi_band", band)

    def set_led(self, node_id, led):
        """led: the #LED arguments, such as "gpio,27,1", "ws2812,27" or "none". The node keeps it."""
        if not node_entries([{"id": node_id, "led": led}])[0].get("led"):
            raise ValueError("That is not an LED this node can use")
        with self.lock:
            live = self._link(node_id)
            if live is not None and live.additive:
                raise ValueError("Experimental Scout link supports scan and hub controls only")
            hello = live.hello if live is not None and live.hello else (self.last.get(node_id) or {}).get("hello")
        if (hello and "noled" in (hello.get("capabilities") or ())) or not led_ok(led, hello["board"] if hello else ""):
            raise ValueError("That is not an LED this node can use")
        self._set(node_id, "led", led)
        with self.lock:
            link = self._link(node_id)
            if link is not None and self._allows_led(link):
                link.send("LED", *led.split(","))

    def _set(self, node_id, key, value):
        entries = None
        with self.lock:
            entry = self._entry(node_id)
            if entry is not None and entry.get(key) != value:
                entry[key] = value
                entries = self._changed()
        self._save(entries)

    def set_country(self, country):
        with self.lock:
            if country != self.country:
                self.country = country
                self._replan()

    def identify(self, node_id, seconds=5):
        """Blink the node's LED. False when it is neither plugged in nor heard through the hub."""
        with self.lock:
            link = self.links.get(node_id)
            if link is None:
                air = self.air.get(node_id)
                if air is None or not self.hub_ok or not air.up(self.clock()):
                    return False
                link = air
            if not self._allows_led(link):
                return False
            return link.send("IDENT", str(int(seconds)))

    def identity_update(self, node_id):
        """Capture a live native-USB identity before an app-only update, never from an alias alone.

        Bridge serial numbers identify the bridge, not its attached module. A bare tty path can be reused.
        Neither is sufficient evidence to rename saved settings automatically."""
        with self.lock:
            link, entry = self.links.get(node_id), self._entry(node_id)
            if link is None or entry is None or entry.get("wireless") or self.owner is not None:
                return None
            if self.key is None and (entry.get("hub") or entry.get("last_hub")):
                return None
            hello = link.hello or {}
            if (hello.get("board") not in ("c5-8mb", "stamp-c5", "c5", "c6", "scout-c5") or
                    hello.get("protocol") != PROTOCOL or link.closed):
                return None
            route = self._native_route(link)
            if route is None or node_id in self.twins.values() or not self.supported(node_id):
                return None
            return {"old": node_id, "route": route, "entry": dict(entry), "hello": dict(hello),
                    "key": self.key, "at": self.clock()}

    def _native_route(self, link):
        path = Path(link.path)
        port = self.ports.get(link.real, {})
        if (path.parent != Path(self.by_id) or not path.name.startswith("usb-") or
                port.get("usb_id") != hardware.NODE_NATIVE or port.get("path") != link.path or
                os.path.realpath(link.path) != link.real):
            return None
        return str(path)

    def verified_identity_update(self, ticket, firmware):
        """Called only after the flasher verified the image; reset failure is allowed, write failure is not.

        This deliberately remains a live transaction. After an application crash or an external flash, saved
        entries are retained for explicit review instead of guessing which truncated identity they belonged to."""
        if ticket is None or not isinstance(firmware, str) or not firmware:
            return
        with self.lock:
            if self._entry(ticket["old"]) != ticket["entry"] or self.key != ticket["key"]:
                return
            self.identity_updates[ticket["route"]] = dict(ticket, firmware=firmware)

    def _identity_matches(self, link, ticket):
        identity, hello = link.identity, link.hello or {}
        old = ticket["old"]
        return (identity is not None and identity["factory"] == link.node_id and identity["legacy"] == old and
                link.node_id != old and self._native_route(link) == ticket["route"] and
                0 <= self.clock() - ticket["at"] <= 900 and self.owner is None and
                self._entry(old) == ticket["entry"] and self._entry(link.node_id) is None and
                not ticket["entry"].get("wireless") and self.key == ticket["key"] and
                old not in self.links and old not in self.twins.values() and
                link.node_id not in self.twins.values() and
                not any(other is not link and other.identity and other.identity.get("legacy") == old
                        for other in self.links.values()) and
                hello.get("board") == ticket["hello"].get("board") and
                hello.get("chip") == ticket["hello"].get("chip") and
                hello.get("flash_mb") == ticket["hello"].get("flash_mb") and
                hello.get("firmware") == ticket["firmware"] and hello.get("protocol") == PROTOCOL and
                self.supported(link.node_id))

    def _prune_identity_errors(self):
        """Review belongs to a current USB/saved-entry mismatch, not permanently to either ID."""
        self.identity_updates = {route: ticket for route, ticket in self.identity_updates.items()
                                 if self._entry(ticket["old"]) is not None}
        needed = set()
        for link in self.links.values():
            ticket, identity = self.identity_updates.get(link.path), link.identity
            old = ticket["old"] if ticket else identity["legacy"] if identity else None
            entry = self._entry(old) if old is not None else None
            if entry is not None and not entry.get("wireless") and old != link.node_id:
                needed.update((old, link.node_id))
        self.identity_errors = {node_id: error for node_id, error in self.identity_errors.items() if node_id in needed}

    def _identity_request(self, link):
        """Called before planning a discovered USB link. Wireless entries and RF addresses never migrate."""
        self._prune_identity_errors()
        ticket = self.identity_updates.get(link.path)
        identity = link.identity
        if ticket is not None and link.node_id == ticket["old"]:
            self.identity_updates.pop(link.path, None)
            return None
        old = ticket["old"] if ticket else identity["legacy"] if identity else None
        entry = self._entry(old) if old is not None else None
        if old is None or old == link.node_id or entry is None or entry.get("wireless"):
            return None
        if ticket is None or not self._identity_matches(link, ticket):
            self.identity_errors[old] = self.identity_errors[link.node_id] = IDENTITY_REVIEW
            return None
        if ticket.get("requested") is link:
            return None
        ticket["requested"] = link
        self.identity_errors[old] = self.identity_errors[link.node_id] = IDENTITY_SAVING
        return {"ticket": ticket, "link": link}

    def identity_repair(self, node_id):
        """A proposed repair for explicit user confirmation, never an automatic alias-based rename."""
        with self.lock:
            link = self.links.get(node_id)
            identity = link.identity if link is not None else None
            port = self.ports.get(link.real, {}) if link is not None else {}
            if (identity is None or identity["factory"] != node_id or identity["legacy"] == node_id or
                    not self.supported(node_id) or link.real == self.top_real or self.owner is not None or
                    port.get("usb_id") not in (hardware.NODE_NATIVE, *hardware.NODE_BRIDGES) or
                    port.get("path") != link.path or os.path.realpath(link.path) != link.real or
                    self._entry(node_id) is not None or link.closed or
                    link.hello.get("board") not in ("c5", "c5-8mb", "stamp-c5", "c6", "scout-c5") or
                    link.hello.get("protocol") != PROTOCOL):
                return None
            old = identity["legacy"]
            entry = self._entry(old)
            if (entry is None or entry.get("wireless") or old in self.links or old in self.twins.values() or
                    node_id in self.twins.values() or any(other is not link and other.identity and
                    other.identity.get("legacy") == old for other in self.links.values())):
                return None
            if self.key is None and (entry.get("hub") or entry.get("last_hub")):
                return None
            return {"manual": True, "link": link,
                    "ticket": {"old": old, "route": link.path, "real": link.real, "entry": dict(entry),
                               "hello": dict(link.hello), "key": self.key, "at": self.clock()}}

    def _repair_matches(self, request):
        current = self.identity_repair(request["link"].node_id)
        if current is None or current["link"] is not request["link"]:
            return False
        ticket = request["ticket"]
        return (0 <= self.clock() - ticket["at"] <= 900 and
                all(current["ticket"][key] == ticket[key] for key in
                    ("old", "route", "real", "entry", "hello", "key")))

    def commit_identity(self, request, save):
        """On the UI thread, save the proposed settings before changing any live entry or issuing plans.

        save(entries) must synchronously persist the complete config and return True. Failure leaves both the
        old entry and the transaction available for a reconnect/retry."""
        ticket, link = request["ticket"], request["link"]
        with self.lock:
            node_id = link.node_id
            valid = self._repair_matches(request) if request.get("manual") else (
                self.identity_updates.get(ticket["route"]) is ticket and
                self.links.get(link.node_id) is link and self._identity_matches(link, ticket))
            if not valid:
                self.identity_errors[ticket["old"]] = self.identity_errors[link.node_id] = IDENTITY_REVIEW
                self._prune_identity_errors()
                return False
            entries = [dict(entry, id=node_id) if entry["id"] == ticket["old"] else dict(entry)
                       for entry in self.configured]
            if self.allow_scout and link.hello and link.hello.get("board") == "scout-c5":
                for item in entries:
                    if item["id"] == node_id and not item.get("wireless"):
                        item["board"] = "scout-c5"
            if save(entries) is not True:
                self.identity_errors[ticket["old"]] = self.identity_errors[link.node_id] = IDENTITY_SAVE_FAILED
                return False
            self.configured = entries
            self.identity_updates.pop(ticket["route"], None)
            self.identity_errors.pop(ticket["old"], None)
            self.identity_errors.pop(node_id, None)
            self.last.pop(ticket["old"], None)
            self.left.pop(ticket["old"], None)
            entry = self._entry(node_id)
            if entry.get("led") and self.links.get(node_id) is link and not link.closed and \
                    self.supported(node_id) and self._allows_led(link):
                link.send("LED", *entry["led"].split(","))
            self._key = None
            self._replan()
            return True

    def release(self, node_id):
        """Let go of a node's port so that it can be flashed. Returns the path to flash, or None.

        Its channels go to the other nodes at once. Waits up to a second for the port to close: call it off the
        screen thread. Nothing opens its ports, nor the port it comes back on, until take_back()."""
        with self.lock:
            if node_id == self._scout_recovery.node_id:
                self._scout_recovery.cancel(disarm=True)
            link = self.links.get(node_id)
            if link is None:
                return None
            self.lent[link.path] = node_id
            self.away[link.real] = node_id
            for real, other in self.twins.items():
                if other == node_id:
                    self.away[real] = node_id
                    hardware.hold_port(real, "node")
        link.stop(UPDATING)
        return link.path

    def take_back(self, path):
        """The flashing is over: look at the node's ports again at once, whatever is on them now and wherever the
        board came back."""
        real = os.path.realpath(path)
        with self.lock:
            node_id = self.lent.pop(path, None) or self.away.get(real)
            self.lent = {lent: owner for lent, owner in self.lent.items() if owner != node_id}
            for other in [other for other, owner in self.away.items() if owner == node_id or other == real]:
                del self.away[other]
                hardware.let_go_port(other, "node")
                self.tries.pop(other, None)
            self.tries.pop(real, None)
            for other, port in self.ports.items():
                if port["path"] == path:
                    self.tries.pop(other, None)
        self._wake.set()
