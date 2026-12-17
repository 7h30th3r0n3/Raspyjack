"""Bounded factory Scout discovery parsing and an explicitly injected collector.

This module opens no devices. Factory 1.1.0 cannot pace its GPIO scan replies or
select a temporary scan band. Production collection therefore remains blocked:
only a separately reviewed session supplied by the host can start this worker.
Neither this collector nor a factory identity check provides a cluster hub.
"""

from dataclasses import dataclass
import re
import threading
import time
import unicodedata


MAX_APS = 60
MAX_LINE = 256
MAX_BYTES = 16384
MAX_SCAN_SECONDS = 30.0
FIRMWARE = "1.1.0"
CHANNELS_5 = frozenset((36, 40, 44, 48, 52, 56, 60, 64, 100, 104, 108, 112,
                        116, 120, 124, 128, 132, 136, 140, 144, 149, 153, 157, 161, 165))
CHANNELS = frozenset(range(1, 14)) | CHANNELS_5
TIMING = "Scan batch; individual observation times are unavailable"
BLOCKED = "Factory scan transport has not been validated"
_SECURITY = {
    "OPEN": ("OPEN", "[ESS]"),
    "WEP": ("WEP", "[WEP][ESS]"),
    "WPA_PSK": ("WPA", "[WPA-PSK][ESS]"),
    "WPA2_PSK": ("WPA2", "[WPA2-PSK][ESS]"),
    "WPA/WPA2_PSK": ("WPA/WPA2", "[WPA-PSK][WPA2-PSK][ESS]"),
    "WPA2_ENTERPRISE": ("EAP", "[WPA2-EAP][ESS]"),
    "WPA3_PSK": ("WPA3", "[RSN-SAE][ESS]"),
    "UNKNOWN": ("UNKNOWN", "[UNKNOWN][ESS]"),
}
_RECORD = re.compile(
    rb"idx=(0|[1-9][0-9]?)\|ch=([1-9][0-9]{0,2})\|rssi=(-?[0-9]{1,3})"
    rb"\|auth=([A-Z0-9_/]+)\|bssid=([0-9A-F]{2}(?::[0-9A-F]{2}){5})\|ssid=(.*)")
_HEADER = re.compile(rb"count=(0|[1-9][0-9]?)\|ms=(0|[1-9][0-9]{0,9})")


class ProtocolError(ValueError):
    """A complete, bounded scan could not be established; discard the whole batch."""


def _require(condition, message="Incomplete or invalid Scout scan batch"):
    if not condition:
        raise ProtocolError(message)


@dataclass(frozen=True)
class Observation:
    bssid: str
    ssid: str
    channel: int
    rssi: int
    auth: str

    def network(self):
        """The existing Wi-Fi sink shape, without invented cipher, WPS or GPS data."""
        label, caps = _SECURITY[self.auth]
        return {"bssid": self.bssid, "ssid": self.ssid, "channel": self.channel,
                "frequency": 5000 + self.channel * 5 if self.channel in CHANNELS_5 else 2407 + self.channel * 5,
                "band": "5" if self.channel in CHANNELS_5 else "2.4", "rssi": self.rssi,
                "security": label, "capabilities": caps, "hidden": not self.ssid,
                "observation_timing": "batch"}


@dataclass(frozen=True)
class ScanBatch:
    sequence: int
    scan_started_ms: int
    observations: tuple[Observation, ...]


class BatchParser:
    """Accept exactly ACK, header, ordered records and DONE for one SCAN.

    ``ms`` is the device's wrapping uptime at scan start, not UTC or a per-AP
    timestamp. The vendor protocol has no checksum; framing checks detect many
    losses but cannot establish byte integrity. Raw SSIDs are the last field and
    may contain pipes. Control characters cannot be represented safely here.
    """

    def __init__(self, sequence):
        _require(type(sequence) is int and 0 <= sequence <= 255)
        self.sequence = sequence
        self._sequence = str(sequence).encode("ascii")
        self._buffer = bytearray()
        self._bytes = 0
        self._state = "ack"
        self._count = self._ms = None
        self._records = []
        self._failed = False

    def feed(self, chunk):
        try:
            _require(not self._failed and type(chunk) is bytes)
            _require(self._bytes + len(chunk) <= MAX_BYTES)
            self._bytes += len(chunk)
            for value in chunk:
                _require(self._state != "done")
                if value == 10:
                    line = bytes(self._buffer)
                    self._buffer.clear()
                    if line.endswith(b"\r"):
                        line = line[:-1]
                    _require(line and all(v >= 32 and v != 127 for v in line))
                    self._line(line)
                else:
                    _require(len(self._buffer) < MAX_LINE)
                    self._buffer.append(value)
        except ProtocolError:
            self._failed = True
            raise

    def _line(self, line):
        if self._state == "ack":
            _require(line == b"ACK|SCAN|" + self._sequence + b"|ok")
            self._state = "header"
            return
        parts = line.split(b"|", 3)
        _require(len(parts) == 4 and parts[0] == b"EVT" and parts[2] == self._sequence)
        event, payload = parts[1], parts[3]
        if self._state == "header":
            match = _HEADER.fullmatch(payload) if event == b"LIST_HEADER" else None
            _require(match is not None)
            self._count, self._ms = int(match[1]), int(match[2])
            _require(self._count <= MAX_APS and self._ms <= 0xFFFFFFFF)
            self._state = "records"
            return
        if event == b"DONE":
            _require(not payload and len(self._records) == self._count)
            self._state = "done"
            return
        match = _RECORD.fullmatch(payload) if event == b"LIST_LINE" else None
        _require(match is not None and len(self._records) < self._count)
        index, channel, rssi = (int(match[i]) for i in (1, 2, 3))
        auth, bssid = match[4].decode("ascii"), match[5].decode("ascii")
        raw = match[6]
        _require(index == len(self._records) and channel in CHANNELS and -127 <= rssi <= 0)
        _require(auth in _SECURITY and len(raw) <= 32)
        mac = bytes.fromhex(bssid.replace(":", ""))
        _require(not mac[0] & 1 and any(mac))
        ssid = raw.decode("utf-8", "replace")
        _require(not any(unicodedata.category(c).startswith("C") for c in ssid))
        self._records.append(Observation(bssid, ssid, channel, rssi, auth))

    def finish(self):
        if self._failed or self._state != "done" or self._buffer:
            self._failed = True
            raise ProtocolError("Incomplete or invalid Scout scan batch")
        return ScanBatch(self.sequence, self._ms, tuple(self._records))


def parse_scan(chunks, sequence):
    """Parse bounded chunks from one fresh SCAN; LIST/cache replies are refused."""
    parser = BatchParser(sequence)
    for chunk in chunks:
        parser.feed(chunk)
    return parser.finish()


class FactoryScanner:
    """CardputerZero-only collector with no default hardware transport.

    An injected session factory is called on the worker, never by status(). Its
    session factory receives band='2.4', '5' or 'all'. Its session must attest
    firmware='1.1.0', scan_band matching that request, and implement
    scan(sequence, cancel_event) -> ScanBatch, plus close() for quiet cleanup.
    Session calls must be bounded and cancellation-aware; no new session starts
    until the previous worker and cleanup finish. There is deliberately no
    automatic driver replacement, band command, port discovery or GPIO write.
    """

    def __init__(self, cardputer=False, enabled=False, session_factory=None, band="5"):
        if band not in ("2.4", "5", "all"):
            raise ValueError("Choose 2.4 GHz, 5 GHz or both bands")
        self._cardputer = cardputer is True
        self._enabled = enabled is True
        self._band = band
        self._active_bands = ()
        self._factory = session_factory if callable(session_factory) else None
        self._lock = threading.RLock()
        self._callback_gate = threading.RLock()
        self._owner = self._sink = self._thread = self._cancel = None
        self._state = "idle" if self.available() else "blocked" if self._enabled else "off"
        self._error = "" if self.available() or not self._enabled else BLOCKED
        self._sweeps = self._networks = self._rejected = 0
        self._seconds = None

    def available(self):
        return self._cardputer and self._enabled and self._factory is not None

    def status(self):
        with self._lock:
            return {"available": self.available(), "enabled": self._enabled, "state": self._state,
                    "error": self._error, "sweeps": self._sweeps, "networks": self._networks,
                    "rejected_batches": self._rejected, "sweep_seconds": self._seconds,
                    "scan_band": self._band, "active_bands": list(self._active_bands),
                    "bands": list(self._active_bands), "scanning": self._state == "scanning",
                    "received": self._networks, "interface": "scout-factory", "label": "Scout Cap",
                    "method": "scout", "driver": "scout-factory", "external": True,
                    "node": "scout-factory-gpio",
                    "hub": False, "bridge_supported": False, "timing": TIMING}

    def set_band(self, value):
        """Change the requested bands only while idle; never mutate a running session."""
        if value not in ("2.4", "5", "all"):
            raise ValueError("Choose 2.4 GHz, 5 GHz or both bands")
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return False
            self._band = value
            return True

    def attach(self, owner, wifi_sink, *, bands=None):
        if owner is None or not callable(wifi_sink):
            return False
        with self._lock:
            if not self.available():
                return False
            if self._thread is not None and self._thread.is_alive():
                return self._owner is owner and self._sink is wifi_sink and not self._cancel.is_set()
            selected = {"2.4", "5"} if self._band == "all" else {self._band}
            allowed = selected if bands is None else selected.intersection(bands)
            if not allowed:
                self._state, self._error = "filtered", "Scout bands are disabled for this scan"
                return False
            requested = "all" if len(allowed) == 2 else next(iter(allowed))
            self._owner, self._sink = owner, wifi_sink
            self._cancel = threading.Event()
            self._state, self._error = "starting", ""
            self._sweeps = self._networks = self._rejected = 0
            self._seconds = None
            self._thread = threading.Thread(target=self._run, args=(self._cancel, requested),
                                            name="scout-factory-scan", daemon=True)
            self._thread.start()
            return True

    def detach(self, owner):
        """Fence callbacks before returning; do not wait for scan/quiet cleanup.

        An already executing sink finishes under a separate callback gate. No subsequent sink
        can begin once detach returns, even if a session ignores cancellation.
        Callers must not hold their own sink lock while detaching.
        """
        with self._callback_gate:
            with self._lock:
                if self._owner is not owner or owner is None:
                    return
                self._owner = self._sink = None
                if self._cancel is not None:
                    self._cancel.set()
                self._active_bands = ()
                self._state = "closing" if self._thread and self._thread.is_alive() else "idle"

    def stop(self):
        with self._lock:
            owner = self._owner
        self.detach(owner)

    def wait_closed(self, timeout=1.0):
        """Optional bounded caller wait, never used by detach or status."""
        with self._lock:
            worker = self._thread
        if worker is not None and worker is not threading.current_thread():
            worker.join(max(0.0, min(float(timeout), 30.0)))
        return worker is None or not worker.is_alive()

    def _run(self, cancelled, band):
        session = None
        error = ""
        try:
            if cancelled.is_set():
                return
            session = self._factory(band=band)
            _require(getattr(session, "firmware", None) == FIRMWARE and
                     getattr(session, "scan_band", None) == band,
                     "Scout session has not established the requested scan bands")
            selected = ("2.4", "5") if band == "all" else (band,)
            channels = CHANNELS if band == "all" else CHANNELS_5 if band == "5" else CHANNELS - CHANNELS_5
            sequence = 0
            while not cancelled.is_set():
                with self._lock:
                    self._state = "scanning"
                    self._active_bands = selected
                began = time.monotonic()
                batch = session.scan(sequence, cancelled)
                ended = time.monotonic()
                if cancelled.is_set():
                    break
                _require(0 <= ended - began <= MAX_SCAN_SECONDS, "Scout scan exceeded the bounded collection interval")
                _require(type(batch) is ScanBatch and batch.sequence == sequence)
                _require(len(batch.observations) <= MAX_APS and
                         all(type(item) is Observation and item.channel in channels
                             for item in batch.observations), "Scout scan did not stay within the requested bands")
                networks = [item.network() for item in batch.observations]
                for net in networks:
                    # Factory 1.1.0 cannot date individual observations. The
                    # logger must not place them at the completion-time fix.
                    net.update(position_unknown=True, observation_start_monotonic=began,
                               observation_end_monotonic=ended, scan_duration_seconds=ended - began,
                               factory_scan_uptime_ms=batch.scan_started_ms)
                with self._callback_gate:
                    with self._lock:
                        if cancelled.is_set() or self._owner is None:
                            break
                        self._sweeps += 1
                        self._networks += len(networks)
                        self._seconds = ended - began
                        sink = self._sink
                        adapter = {"interface": "scout-factory", "label": "Scout Cap", "method": "scout",
                                   "driver": "scout-factory", "external": True,
                                   "node": "scout-factory-gpio", "bands": list(selected), "sweeps": self._sweeps,
                                   "sweep_seconds": self._seconds, "error": "", "timing": TIMING}
                    if networks:
                        sink(networks, adapter)
                sequence = (sequence + 1) & 255
                cancelled.wait(1.0)
        except ProtocolError as exc:
            error = str(exc)
            with self._lock:
                self._rejected += 1
        except Exception:
            error = "Scout scan could not be completed"
        finally:
            if session is not None:
                try:
                    session.close()
                except Exception:
                    error = "Scout quiet cleanup was not confirmed"
            with self._lock:
                self._owner = self._sink = None
                self._active_bands = ()
                self._error = error
                self._state = "error" if error else "idle"
