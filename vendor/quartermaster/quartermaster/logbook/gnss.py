"""Receiver position from any GPS: a USB dongle, the Cap LoRa-1262, a Grove GPS unit, or gpsd.

Ports are probed automatically: a port counts as GPS once it sends a
checksum-valid NMEA sentence.
"""

from datetime import datetime, timedelta, timezone
from functools import reduce
import json
import math
import os
from operator import xor
import re
import socket
import threading
import time

from quartermaster.system import faults, hardware

UART_BAUDS = (115200, 9600, 38400, 460800)
STALE_SECONDS = 10
WAKE_SECONDS = 1.5
SPLIT_SECONDS = 1.5
LINE_MAX = 129
CHUNK_MAX = 4096
SETTLE_SECONDS = 0.02
_USB_PORT = re.compile(r"tty(USB|ACM)\d+$")
_FIXES = (b"GGA", b"RMC")


def gps_epoch(fix, fallback):
    """UTC from the GPS when it has it: the CardputerZero has no battery clock."""
    utc = fix.get("utc") if fix else None
    if utc:
        try:
            return datetime.fromisoformat(utc.replace("Z", "+00:00")).timestamp()
        except ValueError:
            pass
    return fallback


class LineReader:
    """NMEA lines from a serial port, at most LINE_MAX bytes each.

    pyserial's read_until() asks the port for one byte per system call. The receiver talks all the time, so
    this reads what is waiting in one go and splits it into lines instead, and gives a line still coming in a
    moment to come in further. An empty line means half a second passed without a whole line; a part line stays
    here until the rest of it arrives, but one the port went silent after is let go when the next sentence
    starts."""

    def __init__(self, port, timeout=0.5):
        self.port, self.buffer, self.timeout, self.silent = port, b"", timeout, False

    def line(self):
        deadline, settle = None, True
        while True:
            end = self.buffer.find(b"\n", 0, LINE_MAX)
            if end >= 0:
                line, self.buffer = self.buffer[:end + 1], self.buffer[end + 1:]
                return line
            if len(self.buffer) >= LINE_MAX:
                line, self.buffer = self.buffer[:LINE_MAX], self.buffer[LINE_MAX:]
                return line
            now = time.monotonic()
            if deadline is None:
                deadline = now + self.timeout
            elif now >= deadline:
                return b""
            waiting = getattr(self.port, "in_waiting", 0) or 0
            if not waiting and self.buffer and settle:
                time.sleep(SETTLE_SECONDS)
                waiting = getattr(self.port, "in_waiting", 0) or 0
                settle = waiting > 0
            chunk = self.port.read(min(max(1, waiting), CHUNK_MAX))
            if not chunk:
                self.silent = bool(self.buffer)
                return b""
            if self.silent and chunk.startswith(b"$"):
                self.buffer = b""
            self.buffer, self.silent = self.buffer + chunk, False


def _coordinate(value, hemisphere, degrees):
    if hemisphere not in (("N", "S") if degrees == 2 else ("E", "W")):
        raise ValueError("Invalid coordinate hemisphere")
    if not re.fullmatch(rf"[0-9]{{{degrees + 2}}}(?:\.[0-9]+)?", value):
        raise ValueError("Invalid coordinate")
    minutes = float(value[degrees:])
    coordinate = int(value[:degrees]) + minutes / 60
    if minutes >= 60 or coordinate > (90 if degrees == 2 else 180):
        raise ValueError("Coordinate outside bounds")
    return -coordinate if hemisphere in ("S", "W") else coordinate


def nmea_fix(line):
    """Return a gpsd-style report for checksum-valid GGA/RMC sentences, else None.

    An RMC report also says rmc, and a GGA report gives its time of day as clock: GPS joins the two halves of a fix."""
    # Only GGA and RMC carry a fix: the satellite lists a receiver sends between them are dropped unread.
    if not line or len(line) > 128 or not line.startswith(b"$") or line[3:6] not in _FIXES:
        return None
    body, sep, expected = line[1:].rstrip(b"\r\n").partition(b"*")
    if not sep or not re.fullmatch(b"[0-9a-fA-F]{2}", expected):
        return None
    if reduce(xor, body, 0) != int(expected, 16):
        return None
    try:
        fields = body.decode("ascii").split(",")
        if not re.fullmatch(r"(?:G[A-Z]|BD)(GGA|RMC)", fields[0]):
            return None
        result = {"class": "TPV", "mode": 1}
        if fields[0].endswith("RMC"):
            result["rmc"] = True
            if fields[2] != "A":
                return result
            lat, ns, lon, ew = fields[3:7]
            clock = fields[1].split(".")[0]
            if re.fullmatch(r"[0-9]{6}", fields[9]) and re.fullmatch(r"[0-9]{6}", clock):
                utc = datetime.strptime(fields[9] + clock, "%d%m%y%H%M%S")
                result["time"] = utc.replace(tzinfo=timezone.utc).isoformat()
            if fields[7]:
                knots = float(fields[7])
                if math.isfinite(knots):
                    result["speed"] = knots * 0.514444
        else:
            clock = fields[1].split(".")[0]
            if re.fullmatch(r"[0-9]{6}", clock):
                result["clock"] = clock
            if fields[7].isdigit():
                result["satellites"] = int(fields[7])
            if fields[8]:
                hdop = float(fields[8])
                if math.isfinite(hdop):
                    result["hdop"] = hdop
            if fields[6] not in {"1", "2", "3", "4", "5"}:
                return result
            lat, ns, lon, ew = fields[2:6]
            if fields[9] and fields[10] == "M":
                altitude = float(fields[9])
                if math.isfinite(altitude):
                    result["altMSL"] = altitude
        result.update(mode=2, lat=_coordinate(lat, ns, 2), lon=_coordinate(lon, ew, 3))
        return result
    except (ValueError, IndexError, UnicodeError):
        return None


def _mark_gpsd(message):
    """The ports where gpsd found a GPS are GPS ports: nothing else may write to them.

    gpsd says DEVICE as soon as it opens a port, which its hotplug rules do for any CP210x, before it knows what is
    there. Only a port with a driver, or one that gave a fix, is a GPS, and a port known to be a node stays one."""
    devices = message.get("devices") if message.get("class") == "DEVICES" else [message]
    for device in devices if isinstance(devices, list) else ():
        if not isinstance(device, dict):
            continue
        path = device.get("path") or device.get("device")
        found = bool(device.get("driver")) and device.get("activated") != 0 or \
            message.get("class") == "TPV" and device.get("mode") in (2, 3)
        if found and isinstance(path, str) and path.startswith("/") and hardware.port_mark(path) not in ("gps",
                                                                                                         "node"):
            hardware.mark_port(path, "gps")


class GPS:
    """Thread-safe latest fix with explicit freshness."""

    def __init__(self, source="auto", candidates=None, rails=None, power=True, allow_uart=True, uart_guard=None):
        """source: "auto", "gpsd", "off" or a serial port path. candidates() lists ports to probe.

        rails switches on the cap and Grove supplies before a port that is not USB is tried."""
        self.mode = source
        self.candidates = candidates
        self.rails = rails
        self.power = power
        self.allow_uart = allow_uart
        self.uart_guard = uart_guard
        self.source = "none"
        self.port = None
        self._fix = {}
        self._extra = {}
        self._updated = 0.0
        self._told = None
        self._height = None
        self._rmc_at = None
        self._pace = None
        self._undated = None
        self._lock = threading.Lock()

    def update(self, value, now=None):
        if value.get("class") != "TPV":
            return
        now = time.monotonic() if now is None else now
        with self._lock:
            for key in ("satellites", "hdop"):
                if key in value:
                    self._extra[key] = value[key]
        mode = value.get("mode", 0)
        # gpsd and NMEA can split an epoch. A partial report must not erase a
        # real fix or refresh its age.
        if type(mode) is int and mode in (2, 3) and not {"lat", "lon"} <= value.keys():
            return
        fix = {"mode": mode if type(mode) is int and mode in (0, 1, 2, 3) else 0, "valid": False}
        lat, lon = value.get("lat"), value.get("lon")
        if (fix["mode"] in (2, 3) and type(lat) in (float, int) and type(lon) in (float, int)
                and math.isfinite(lat) and math.isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180):
            fix.update(valid=True, latitude=lat, longitude=lon)
            for key in ("altHAE", "altMSL", "epx", "epy", "epv", "speed"):
                item = value.get(key)
                if isinstance(item, (int, float)) and math.isfinite(item):
                    fix[key] = item
            if isinstance(value.get("time"), str):
                fix["utc"] = value["time"][:64]
        with self._lock:
            if value.get("rmc") is True:
                self._rmc_at = now
            if fix["valid"] and self._join(fix, value, now):
                return
            self._fix, self._updated = fix, now
            if "utc" in fix:
                self._told = (fix["utc"], now)

    def _join(self, fix, value, now):
        """A receiver that speaks NMEA splits a fix over two sentences: the GGA has the height and the RMC the date and
        speed. True while the first fix waits for the RMC that dates it. Call this with the lock held."""
        if value.get("rmc") is True:
            height = self._height
            if height is not None and height[0] is not None and now - height[1] <= SPLIT_SECONDS:
                fix["altMSL"] = height[0]
            self._pace = (fix.get("utc"), fix.get("speed"), now)
            return False
        clock = value.get("clock")
        if not isinstance(clock, str) or not re.fullmatch(r"[0-9]{6}", clock):
            return False
        self._height = (fix.get("altMSL"), now)
        told = self._told
        if told is None:
            if self._rmc_at is None or now - self._rmc_at > STALE_SECONDS:
                return False
            if self._undated is None:
                self._undated = now
            return now - self._undated <= SPLIT_SECONDS
        try:
            heard = datetime.fromisoformat(told[0].replace("Z", "+00:00")) + timedelta(seconds=now - told[1])
            at = heard.replace(hour=int(clock[:2]), minute=int(clock[2:4]), second=int(clock[4:]), microsecond=0)
            if at < heard - timedelta(hours=12):
                at += timedelta(days=1)
            elif at > heard + timedelta(hours=12):
                at -= timedelta(days=1)
        except (ValueError, OverflowError):
            return False
        fix["utc"] = at.isoformat()
        pace = self._pace
        if pace is not None and pace[1] is not None and pace[0] == fix["utc"] and now - pace[2] <= SPLIT_SECONDS:
            fix["speed"] = pace[1]
        return False

    def told(self):
        """The UTC time of the last fix that carried one and the monotonic time it came at, or None. It stays after
        the fix is lost: the CardputerZero has no battery clock, so this is the best time it has."""
        with self._lock:
            return self._told

    def snapshot(self, now=None):
        now = time.monotonic() if now is None else now
        with self._lock:
            fix = dict(self._fix)
            fix.update(self._extra)
            age = max(0.0, now - self._updated) if self._updated else None
        fix["age_seconds"] = age
        fix["valid"] = bool(fix.get("valid") and age is not None and age <= STALE_SECONDS)
        fix["status"] = "fix" if fix["valid"] else ("stale" if age is not None and age > STALE_SECONDS else "no_fix")
        fix["source"] = self.source
        if not fix["valid"]:
            for key in ("latitude", "longitude", "utc", "altHAE", "altMSL", "speed"):
                fix.pop(key, None)
        return fix

    def run(self, stopped):
        try:
            while not stopped.is_set():
                try:
                    if self._search(stopped):
                        continue
                except Exception:
                    faults.note("GPS")
                stopped.wait(2)
        finally:
            self.unpower()

    def _search(self, stopped):
        """One round of looking for a receiver. True when a gpsd session just ended and is worth trying again."""
        if not self.power or self.mode in ("off", "gpsd") or _USB_PORT.search(self.mode):
            self.unpower()
        if self.mode == "off":
            return False
        if self.mode in ("auto", "gpsd") and self._gpsd(stopped):
            return True
        if self.mode != "gpsd" and not stopped.is_set():
            self._serial(stopped)
        return False

    def unpower(self):
        if self.rails is not None:
            self.rails.restore("gps")

    def _ports(self):
        if self.uart_guard is not None and self.mode == "/dev/ttyS0":
            # The UI's Cap/Grove choice denotes the top connector. Its Linux UART name can vary.
            path = self.uart_guard()
            ports = [{"path": path, "kind": "uart", "label": "GPIO GPS"}] if path else []
        elif self.mode not in ("auto", "gpsd", "off"):
            ports = [{"path": self.mode, "label": "Custom port"}]
        elif self.candidates is None:
            from quartermaster.system.hardware import gps_candidates
            ports = gps_candidates()
        else:
            ports = self.candidates()
        if not self.allow_uart:
            ports = [port for port in ports if _USB_PORT.search(os.path.realpath(port["path"]))]
        return [port for port in ports if self._uart_allowed(port["path"])] if self.uart_guard is not None else ports

    def _uart_allowed(self, path):
        if self.uart_guard is None or _USB_PORT.search(os.path.realpath(path)):
            return True
        allowed = self.uart_guard()
        return bool(allowed and os.path.realpath(path) == os.path.realpath(allowed))

    def _gpsd(self, stopped):
        """Return True after a working gpsd session ends, False when unavailable."""
        try:
            with socket.create_connection(("127.0.0.1", 2947), 1) as sock:
                sock.settimeout(1)
                sock.sendall(b'?WATCH={"enable":true,"json":true};\n')
                buffer, deadline, working, mode = b"", time.monotonic() + 5, False, self.mode
                while not stopped.is_set() and self.mode == mode:
                    try:
                        part = sock.recv(8192)
                    except socket.timeout:
                        if not working and time.monotonic() >= deadline:
                            return False
                        continue
                    if not part:
                        return working
                    buffer += part
                    if len(buffer) > 65536:
                        return working
                    while b"\n" in buffer:
                        line, buffer = buffer.split(b"\n", 1)
                        try:
                            message = json.loads(line)
                        except ValueError:
                            continue
                        if not isinstance(message, dict):
                            continue
                        if message.get("class") == "DEVICES" and message.get("devices") == []:
                            return False
                        if message.get("class") in ("DEVICES", "DEVICE", "TPV"):
                            _mark_gpsd(message)
                        if message.get("class") == "SKY":
                            used = [s for s in message.get("satellites", []) if isinstance(s, dict) and s.get("used")]
                            with self._lock:
                                self._extra["satellites"] = len(used)
                        if message.get("class") == "TPV":
                            working = True
                            self.source = "gpsd"
                            self.update(message)
        except OSError:
            return False
        finally:
            if self.source == "gpsd":
                self.source = "none"
        return False

    def _serial(self, stopped):
        try:
            import serial
        except ImportError:
            return
        mode = self.mode
        for candidate in self._ports():
            path = candidate["path"]
            if hardware.port_mark(path) == "node" or not hardware.hold_port(path, "gps"):
                continue
            try:
                if self._try(serial, candidate, mode, stopped):
                    return
            finally:
                hardware.let_go_port(path, "gps")
            if stopped.is_set() or self.mode != mode:
                return

    def _gone(self):
        """The serial receiver went quiet or away, and what it said of its satellites goes with it."""
        with self._lock:
            self._extra = {}
        self.port, self.source = None, "none"

    def _try(self, serial, candidate, mode, stopped):
        """Read one port at each speed in turn. True once a receiver that answered there has gone quiet."""
        path = candidate["path"]
        if not self._uart_allowed(path):
            return False
        usb = candidate.get("kind") == "usb" or bool(_USB_PORT.search(path))
        open_serial = candidate.get("open_serial", serial.Serial)
        if not usb and self.power and self.rails is not None and self.rails.on():
            stopped.wait(WAKE_SECONDS)
        for baud in UART_BAUDS:
            if stopped.is_set() or self.mode != mode or not self._uart_allowed(path):
                return False
            try:
                with open_serial(path, baud, timeout=0.5, exclusive=True) as port:
                    valid_until = time.monotonic() + 3
                    seen = False
                    lines = LineReader(port)
                    while not stopped.is_set() and self.mode == mode:
                        report = nmea_fix(lines.line())
                        if not self._uart_allowed(path):
                            # A manual power-off or route loss invalidates this GPIO receiver immediately.
                            with self._lock:
                                self._fix["valid"] = False
                            hardware.mark_port(path, None)
                            self._gone()
                            return seen
                        if report is not None:
                            if not seen:
                                hardware.mark_port(path, "gps")
                                if usb:
                                    self.unpower()
                            seen = True
                            self.source = "%s (%s)" % (candidate.get("label", "GPS"), path)
                            self.port = path
                            self.update(report)
                        elif not seen and time.monotonic() > valid_until:
                            break  # wrong baud or not a GPS: try the next
                        elif seen and time.monotonic() - self._updated > 15:
                            hardware.mark_port(path, None)
                            break  # receiver unplugged or silent: probe again
                    if seen:
                        self._gone()
                        return True
            except (OSError, ValueError):
                if self.port == path:
                    hardware.mark_port(path, None)
                    self._gone()
                return False  # port busy or gone: next candidate
        if hardware.port_mark(path) is None:
            hardware.mark_port(path, "checked")
        return False
