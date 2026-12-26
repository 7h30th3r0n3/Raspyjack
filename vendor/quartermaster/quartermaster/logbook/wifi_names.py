"""Private bounded SSID hints. Radio callbacks use memory; one worker owns disk I/O.

A remembered name is never evidence that a hidden AP still has that SSID. Keep
these hints out of uploads and detection rules.
"""

from collections import OrderedDict
import json
import math
import os
from pathlib import Path
import re
import stat
import tempfile
import threading
import time

from quartermaster.system.names import one_line

MAX_ENTRIES = 20_000
MAX_AGE = 90 * 86400
MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_NAME_BYTES = 128
SAVE_SECONDS = 60.0
_BSSID = re.compile(r"(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}\Z")


def _address(value):
    if not isinstance(value, str) or not _BSSID.fullmatch(value):
        return ""
    value = value.lower()
    if value == "00:00:00:00:00:00" or int(value[:2], 16) & 1:
        return ""
    return value


def _name(value):
    if not isinstance(value, str) or not value or len(value) > MAX_NAME_BYTES or not value.strip("\x00"):
        return ""
    value = one_line(value)
    return value if len(value.encode("utf-8")) <= MAX_NAME_BYTES else ""


def _epoch(value):
    try:
        return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value > 0
    except OverflowError:
        return False


class NameHistory:
    """App-owned cache shared by Wardrive and Recon, with no synchronous file I/O.

    Observations during loading win over older disk contents. Close requests a
    final save and waits at most its timeout; a slow disk never blocks scanning.
    """

    def __init__(self, root, *, clock=time.time, limit=MAX_ENTRIES, max_age=MAX_AGE, save_seconds=SAVE_SECONDS):
        self.path = Path(root) / "wifi-names.json"
        self.clock = clock
        self.limit = max(1, min(MAX_ENTRIES, int(limit)))
        self.max_age = max(1, min(MAX_AGE, float(max_age)))
        self.save_seconds = max(0.01, float(save_seconds))
        self._entries = OrderedDict()
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self.loaded = threading.Event()
        self._thread = None
        self._dirty = False
        self.error = ""

    def start(self):
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                self._stop.clear()
                return True
            self._stop.clear()
            self._wake.clear()
            self.loaded.clear()
            try:
                self._thread = threading.Thread(target=self._run, name="wifi-name-history", daemon=True)
                self._thread.start()
            except RuntimeError:
                self._thread = None
                self.error = "Remembered Wi-Fi names are available in memory only"
                return False
        return True

    def observe(self, bssid, ssid, now=None):
        address, name = _address(bssid), _name(ssid)
        now = self.clock() if now is None else now
        if not address or not name or not _epoch(now):
            return
        with self._lock:
            previous = self._entries.get(address)
            if previous is not None and now < previous[1]:
                return  # Delayed node records must not replace a newer observation.
            if previous is not None and previous[0] == name and 0 <= now - previous[1] < SAVE_SECONDS:
                return
            self._entries.pop(address, None)
            self._entries[address] = (name, now)
            if len(self._entries) > self.limit:
                self._entries.popitem(last=False)
            self._dirty = True

    def lookup(self, bssid, now=None):
        address = _address(bssid)
        now = self.clock() if now is None else now
        if not address or not _epoch(now):
            return ""
        with self._lock:
            previous = self._entries.get(address)
            if previous is None:
                return ""
            if now < previous[1]:
                return ""  # A delayed observation cannot expire a newer remembered name.
            if 0 <= now - previous[1] <= self.max_age:
                return previous[0]
            self._entries.pop(address, None)
            self._dirty = True
        return ""

    def close(self, timeout=2.0):
        with self._lock:
            self._stop.set()
            self._wake.set()
            worker = self._thread
        if worker is not None and worker is not threading.current_thread():
            worker.join(max(0.0, timeout))
        return worker is None or not worker.is_alive()

    def _load(self):
        try:
            info = self.path.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_FILE_BYTES:
                return OrderedDict()
            flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)
            fd = os.open(self.path, flags)
            with os.fdopen(fd, "rb") as stream:
                opened = os.fstat(stream.fileno())
                if not stat.S_ISREG(opened.st_mode) or opened.st_size > MAX_FILE_BYTES:
                    return OrderedDict()
                payload = stream.read(MAX_FILE_BYTES + 1)
            if len(payload) > MAX_FILE_BYTES:
                return OrderedDict()
            data = json.loads(payload)
            rows = data.get("networks") if isinstance(data, dict) and data.get("version") == 1 else None
            if not isinstance(rows, list) or len(rows) > MAX_ENTRIES:
                return OrderedDict()
            now, found = self.clock(), {}
            if not _epoch(now):
                return OrderedDict()
            for row in rows:
                if not isinstance(row, list) or len(row) != 3:
                    continue
                address, name, seen = _address(row[0]), _name(row[1]), row[2]
                if address and name and _epoch(seen) and 0 <= now - seen <= self.max_age:
                    previous = found.get(address)
                    if previous is None or seen >= previous[1]:
                        found[address] = (name, seen)
            kept = OrderedDict(sorted(found.items(), key=lambda pair: pair[1][1])[-self.limit:])
            if len(kept) < len(rows):
                with self._lock:
                    self._dirty = True
            return kept
        except FileNotFoundError:
            return OrderedDict()
        except (OSError, ValueError, TypeError, UnicodeError, RecursionError):
            self.error = "Remembered Wi-Fi names could not be read"
            return OrderedDict()

    def _save(self, entries):
        temporary = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            fd, temporary = tempfile.mkstemp(prefix=".wifi-names-", suffix=".tmp", dir=self.path.parent)
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                os.chmod(temporary, 0o600)
                json.dump({"version": 1, "networks": [[key, value[0], value[1]] for key, value in entries]},
                          stream, ensure_ascii=False, separators=(",", ":"))
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(Path(temporary), self.path)
            self.error = ""
            return True
        except Exception:
            # An optional hint cache must not fail recording when a filesystem
            # wrapper fails unexpectedly. No air data is put in error messages.
            self.error = "Remembered Wi-Fi names could not be saved"
            return False
        finally:
            if temporary is not None:
                try:
                    Path(temporary).unlink(missing_ok=True)
                except OSError:
                    pass

    def _run(self):
        loaded = self._load()
        with self._lock:
            for address, value in self._entries.items():
                previous = loaded.get(address)
                if previous is not None and previous[1] > value[1]:
                    continue
                loaded.pop(address, None)
                loaded[address] = value
            while len(loaded) > self.limit:
                loaded.popitem(last=False)
            self._entries = loaded
        self.loaded.set()
        while True:
            self._wake.wait(self.save_seconds)
            self._wake.clear()
            with self._lock:
                entries = list(self._entries.items()) if self._dirty else None
                self._dirty = False
            failed = entries is not None and not self._save(entries)
            if failed:
                with self._lock:
                    self._dirty = True
            with self._lock:
                if self._stop.is_set():
                    if self._dirty and not failed:
                        self._wake.set()
                        continue  # A final observation arrived while the preceding snapshot was saved.
                    self._thread = None
                    return
