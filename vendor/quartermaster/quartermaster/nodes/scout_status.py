"""Bounded identity/health checks for the Scout Cap's detached native USB port.

The caller owns port selection, exclusive access, USB validation and timeouts.
This module never opens a port or changes its control lines. Reply formats are
documented by https://github.com/pingequalab/scout-cap-firmware (v1.1.0).
"""

from dataclasses import dataclass
import re
import time


class IdentificationError(ValueError):
    """A safe, user-facing failure with no device output or port identifiers."""


@dataclass(frozen=True)
class Status:
    version: str
    hardware: str
    revision: str = ""
    uart: str = ""
    uptime_ms: int | None = None
    free_heap: int | None = None


_ERROR = "Could not verify the Scout Cap firmware. Check its USB connection and try again."
# Full v1.1.0 identifier and the shorter spelling on the product page.
_HARDWARE = ("ESP32-C5HF4-4MB", "ESP32-C5-4MB")
_VERSION = re.compile(r"[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}(?:[-+][A-Za-z0-9][A-Za-z0-9.-]{0,23})?")
_REVISION = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,23}")
_IDENT_KEYS = frozenset(("brand", "device", "product", "hw", "hwRev", "fw"))
_INFO_KEYS = frozenset(("brand", "product", "deviceId", "hardware", "scoutCapFw",
                        "uartTxMode", "uptimeMs", "freeHeap"))
_MAX_BYTES = 16384
_MAX_LINE = 1024
_MAX_READS = 2048
_READ_SIZE = 256


class _Replies:
    def __init__(self):
        self.values = {}
        self.info = False

    def remember(self, key, value):
        if key in self.values and self.values[key] != value:
            raise IdentificationError(_ERROR)
        self.values[key] = value

    def version(self, value):
        if not _VERSION.fullmatch(value):
            raise IdentificationError(_ERROR)
        self.remember("version", value)

    def revision(self, value):
        if value and not _REVISION.fullmatch(value):
            raise IdentificationError(_ERROR)
        if value:
            self.remember("revision", value)

    def parse(self, raw, stage):
        # Decode only a bounded line. Unknown output is discarded, never kept in
        # Status or errors; identity fields must be plain printable ASCII.
        line = raw.rstrip(b"\r").decode("ascii", errors="replace")
        if line.startswith("PONG"):
            prefix = "PONG scoutCapFw="
            if not line.startswith(prefix):
                raise IdentificationError(_ERROR)
            self.version(line[len(prefix):])
            return "PING"
        if line.startswith("PINGEQUA|"):
            fields = {}
            for part in line.split("|")[1:]:
                key, sep, value = part.partition("=")
                if key in _IDENT_KEYS:
                    if not sep or key in fields:
                        raise IdentificationError(_ERROR)
                    fields[key] = value
            if (fields.get("brand") != "PINGEQUA" or fields.get("device") != "scout-cap" or
                    fields.get("product", "Scout Cap") != "Scout Cap" or fields.get("hw") not in _HARDWARE or
                    "fw" not in fields):
                raise IdentificationError(_ERROR)
            self.version(fields["fw"])
            self.revision(fields.get("hwRev", ""))
            self.remember("hardware", fields["hw"])
            return "IDENT"
        if stage != "INFO":
            return None
        if line == "=== Info ===":
            self.info = True
            return None
        if not self.info:
            return None
        key, sep, value = line.partition(": ")
        if not sep or key not in _INFO_KEYS:
            return None
        if key in ("brand", "product", "deviceId"):
            expected = {"brand": "PINGEQUA", "product": "Scout Cap", "deviceId": "scout-cap"}
            if value != expected[key]:
                raise IdentificationError(_ERROR)
        elif key == "hardware":
            match = re.fullmatch(r"([A-Za-z0-9-]+) \(([A-Za-z0-9._-]{0,24})\)", value)
            if not match or match[1] not in _HARDWARE:
                raise IdentificationError(_ERROR)
            self.revision(match[2])
        elif key == "scoutCapFw":
            self.version(value)
        elif key == "uartTxMode":
            if value not in ("QUIET_HIZ", "ACTIVE"):
                raise IdentificationError(_ERROR)
            self.remember("uart", value)
        else:
            if not re.fullmatch(r"[0-9]{1,10}", value) or int(value) > 0xffffffff:
                raise IdentificationError(_ERROR)
            self.remember("uptime_ms" if key == "uptimeMs" else "free_heap", int(value))
        return None


class _Reader:
    def __init__(self, port, clock, cancelled):
        self.port, self.clock, self.cancelled = port, clock, cancelled
        self.deadline = clock() + 3.0
        self.pending = bytearray()
        self.total = 0
        self.reads = 0
        self.replies = _Replies()

    def check(self):
        if self.cancelled():
            raise IdentificationError(_ERROR)

    def exchange(self, command, duration, required):
        self.check()
        if self.clock() >= self.deadline:
            raise IdentificationError(_ERROR)
        # Deliberately no caller-supplied commands and no write retry: a partial
        # write must not turn into an unintended second command.
        wire = {"PING": b"PING\n", "IDENT": b"IDENT\n", "INFO": b"INFO\n"}[command]
        if self.port.write(wire) != len(wire):
            raise IdentificationError(_ERROR)
        end = min(self.deadline, self.clock() + duration)
        found = False
        while self.clock() < end and self.reads < _MAX_READS:
            self.check()
            chunk = self.port.read(_READ_SIZE)
            self.reads += 1
            self.check()
            if not isinstance(chunk, bytes) or len(chunk) > _READ_SIZE:
                raise IdentificationError(_ERROR)
            self.total += len(chunk)
            if self.total > _MAX_BYTES:
                raise IdentificationError(_ERROR)
            self.pending.extend(chunk)
            while b"\n" in self.pending:
                raw, _, rest = self.pending.partition(b"\n")
                self.pending = rest
                if len(raw) > _MAX_LINE:
                    raise IdentificationError(_ERROR)
                found |= self.replies.parse(raw, command) == command
            if len(self.pending) > _MAX_LINE:
                raise IdentificationError(_ERROR)
            # Check every complete line from this read before accepting a reply,
            # including a contradictory second identity in the same USB packet.
            if found and required:
                return
        if self.reads >= _MAX_READS or required or self.pending:
            raise IdentificationError(_ERROR)


def identify(port, *, clock=time.monotonic, cancelled=lambda: False) -> Status:
    """Check an already validated USB port; return only non-sensitive status.

    ``port`` must have read timeout 50 ms and write timeout 250 ms. PING and
    IDENT are mandatory; INFO is optional when it produces no reply. There are
    no resets, baud changes, GPIO access, configuration writes or RF commands.
    All failures have the same message and never include device output.
    """
    try:
        reader = _Reader(port, clock, cancelled)
        reader.exchange("PING", 1.0, True)
        reader.exchange("IDENT", 1.0, True)
        reader.exchange("INFO", 0.6, False)
        reader.check()
        return Status(**reader.replies.values)
    except Exception:
        # Serial exceptions can include port paths or response details.
        raise IdentificationError(_ERROR) from None
