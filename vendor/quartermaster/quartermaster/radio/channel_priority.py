"""Bounded local frequency history and coverage-first optional scheduling.

Only frequency scores leave the reader. Names, addresses and positions are
never cached or written. Ordinary scans remain the fallback without history.
"""
import csv
from dataclasses import dataclass
from datetime import datetime, timezone
import heapq
import hashlib
import math
import os
from pathlib import Path
import re
import stat
import threading
import time

from quartermaster.system.radio_choices import frequency_band

HISTORY_AGE = 7 * 86400.0
PROFILE_AGE = 86400.0
FULL_SECONDS = 15.0
PRIORITY_PASSES = 2
PER_BAND = 3
NAME = re.compile(r"quartermaster_([0-9]{8}-[0-9]{6})(?:-[0-9]+)?\.wigle\.csv\Z")
MAC = re.compile(r"(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}\Z")


def frequencies(values):
    return tuple(sorted({f for f in values if type(f) is int and (
        2412 <= f <= 2472 and (f - 2412) % 5 == 0 or f == 2484 or
        4900 <= f <= 7125 and f % 5 == 0)}))


@dataclass(frozen=True)
class Profile:
    scores: tuple
    created_at: float
    latest_at: float

    def fresh(self, now=None):
        now = time.time() if now is None else now
        return (math.isfinite(now) and 0 <= now - self.created_at <= PROFILE_AGE and
                -300 <= now - self.latest_at <= HISTORY_AGE)

    def preferred(self, permitted, now=None):
        if not self.fresh(now):
            return ()
        allowed = frequencies(permitted)
        scores = {f: score for f, score in self.scores if f in allowed and
                  type(score) in (int, float) and math.isfinite(score) and score > 0}
        if not scores:
            return ()
        selected = []
        for band in ("2.4", "5", "6"):
            pool = [f for f in allowed if frequency_band(f) == band]
            ranked = sorted((f for f in pool if f in scores), key=lambda f: (-scores[f], f))
            selected.extend(ranked[:PER_BAND] if ranked else pool[:1])
        chosen = tuple(sorted(selected))
        return chosen if chosen and len(chosen) < len(allowed) else ()

    def usable(self, permitted, now=None):
        return bool(self.preferred(permitted, now))


@dataclass(frozen=True)
class Limits:
    files: int = 8
    entries: int = 4096
    file_bytes: int = 8 * 1024 * 1024
    total_bytes: int = 16 * 1024 * 1024
    rows: int = 80000
    unique: int = 16000
    line_bytes: int = 8192

    def __post_init__(self):
        maxima = (8, 4096, 8 * 1024 * 1024, 16 * 1024 * 1024, 80000, 16000, 8192)
        for value, maximum in zip(self.__dict__.values(), maxima):
            if type(value) is not int or not 0 < value <= maximum:
                raise ValueError("Invalid history resource limit")


class Cancelled(Exception):
    pass


class Scheduler:
    """Advance only after a matching successful sweep. A failed full sweep stays due."""

    def __init__(self, permitted, profile=None, *, clock=time.monotonic, wall_clock=time.time):
        self.clock, self.wall_clock = clock, wall_clock
        self.permitted, self.profile = frequencies(permitted), profile
        self.last_full = self.pending = None
        self.priority_passes = self.full_sweeps = self.priority_sweeps = 0

    def update(self, permitted, profile=None):
        allowed = frequencies(permitted)
        if allowed != self.permitted:
            self.permitted, self.last_full, self.pending = allowed, None, None
            self.priority_passes = 0
        self.profile = profile

    def _preferred(self):
        return self.profile.preferred(self.permitted, self.wall_clock()) if self.profile is not None else ()

    def next(self, now=None):
        now = self.clock() if now is None else now
        preferred = self._preferred()
        full = (self.last_full is None or now < self.last_full or now - self.last_full >= FULL_SECONDS or
                self.priority_passes >= PRIORITY_PASSES or not preferred)
        if self.pending is not None and self.pending[1] == "full":
            full = True
        if not full and self.priority_passes == 1:
            # The first revisit keeps every represented band. Spend the second
            # existing revisit on learned 5 GHz work when there is any, without
            # adding a pass or extending the full-share deadline. This chooses
            # requested frequencies; the driver still controls actual dwell.
            learned_five = {f for f, score in getattr(self.profile, "scores", ())
                            if frequency_band(f) == "5" and type(score) in (int, float)
                            and math.isfinite(score) and score > 0}
            focused = tuple(f for f in preferred if f in learned_five)
            if focused:
                preferred = focused
        self.pending = (self.permitted, "full") if full else (preferred, "priority")
        return self.pending

    def succeeded(self, kind, frequencies, now=None):
        now = self.clock() if now is None else now
        completed = (tuple(frequencies), kind)
        if not completed[0] or self.pending != completed:
            return False
        if kind == "full" and completed[0] == self.permitted:
            self.last_full, self.priority_passes = now, 0
            self.full_sweeps += 1
        elif kind == "priority":
            self.priority_passes += 1
            self.priority_sweeps += 1
        else:
            return False
        self.pending = None
        return True

    def failed(self, *args, **kwargs):
        pass

    def status(self, now=None):
        now = self.clock() if now is None else now
        preferred = self._preferred()
        return {"full_sweeps": self.full_sweeps, "priority_sweeps": self.priority_sweeps,
                "priority_passes": self.priority_passes,
                "full_age_seconds": max(0.0, now - self.last_full) if self.last_full is not None else None,
                "history_ready": bool(preferred), "permitted_frequencies": list(self.permitted),
                "priority_frequencies": list(preferred)}


class _Sample:
    """Deterministic bottom-k unique pairs. Later input can replace earlier samples."""

    def __init__(self, limit):
        self.limit, self.items, self.heap, self.truncated = limit, {}, [], False

    def add(self, pair, epoch):
        if pair in self.items:
            self.items[pair] = max(self.items[pair], epoch)
            return
        identity = pair[1] + pair[0].to_bytes(2, "big")
        digest = int.from_bytes(hashlib.blake2b(identity, digest_size=8).digest(), "big")
        rank = (digest << 64) | int.from_bytes(identity, "big")
        if len(self.items) >= self.limit:
            self.truncated = True
            worst = -self.heap[0][0]
            if rank >= worst:
                return
            _, previous = heapq.heappop(self.heap)
            del self.items[previous]
        self.items[pair] = epoch
        heapq.heappush(self.heap, (-rank, pair))


def _check(cancelled):
    if cancelled():
        raise Cancelled


def _identity(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _candidates(folder, now, limits, cancelled, active, report):
    kept = []
    try:
        entries = os.scandir(folder)
    except FileNotFoundError:
        return []
    with entries:
        for index, entry in enumerate(entries):
            _check(cancelled)
            if index >= limits.entries:
                report["truncated"] = True
                break
            match = NAME.fullmatch(entry.name)
            if match is None:
                continue
            try:
                epoch = datetime.strptime(match[1], "%Y%m%d-%H%M%S").replace(tzinfo=timezone.utc).timestamp()
                if not -300 <= now - epoch <= HISTORY_AGE:
                    report["stale_files"] += 1
                    continue
                path = Path(folder) / entry.name
                if active(path) or entry.is_symlink():
                    continue
                # Windows DirEntry.stat omits device/inode; use a real no-follow stat
                # so the descriptor identity check has the same meaning on every host.
                info = path.stat(follow_symlinks=False)
                if not stat.S_ISREG(info.st_mode) or info.st_size <= 0:
                    continue
                if info.st_size > limits.file_bytes:
                    report["truncated"] = True
                    continue
                item = (epoch, entry.name, path, info)
                if len(kept) < limits.files:
                    heapq.heappush(kept, item)
                elif item[:2] > kept[0][:2]:
                    heapq.heapreplace(kept, item)
                    report["truncated"] = True
                else:
                    report["truncated"] = True
            except (OSError, ValueError):
                continue
    return sorted(kept, reverse=True)


def _file_sample(path, expected, epoch, byte_quota, row_quota, limits, cancelled, active, report):
    """Read bounded complete physical CSV records. Reject malformed quoted/multiline files."""
    if active(path):
        return None
    sample, used, rows = _Sample(limits.unique), 0, 0
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    descriptor = os.open(path, flags)
    with os.fdopen(descriptor, "rb") as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or _identity(info) != _identity(expected) or path.is_symlink():
            return None

        def line():
            nonlocal used
            _check(cancelled)
            remaining = byte_quota - used
            if remaining <= 0:
                report["truncated"] |= used < expected.st_size
                return b""
            raw = source.readline(min(limits.line_bytes + 1, remaining))
            used += len(raw)
            report["bytes"] += len(raw)
            if len(raw) > limits.line_bytes or raw and not raw.endswith(b"\n"):
                report["truncated"] = True
                return b""  # Retain only the completed records preceding this bounded fragment.
            return raw

        if not line().startswith(b"WigleWifi-1.6,"):
            return None
        header = next(csv.reader([line().decode("utf-8")], strict=True), [])
        if len(header) > 32 or any(header.count(key) != 1 for key in ("MAC", "Frequency", "Type", "RSSI")):
            return None
        mac_i, freq_i, type_i, rssi_i = (header.index(key) for key in ("MAC", "Frequency", "Type", "RSSI"))
        while rows < row_quota:
            raw = line()
            if not raw:
                break
            rows += 1
            report["rows"] += 1
            row = next(csv.reader([raw.decode("utf-8")], strict=True), [])
            if len(row) != len(header) or row[type_i] != "WIFI" or not MAC.fullmatch(row[mac_i]):
                continue
            try:
                freq, rssi = int(row[freq_i]), float(row[rssi_i])
                if not math.isfinite(rssi) or not -127 <= rssi <= 0 or not frequencies((freq,)):
                    continue
                pair = freq, bytes.fromhex(row[mac_i].replace(":", ""))
                sample.add(pair, epoch)
            except ValueError:
                continue
        if source.tell() < expected.st_size:
            report["truncated"] = True
        if _identity(os.fstat(source.fileno())) != _identity(expected) or active(path):
            return None
    return sample


def build(folder, now, *, cancelled=lambda: False, active=lambda path: False, limits=Limits(), progress=None):
    """One bounded read-only build. Result contains only scores and aggregate counters."""
    report = {"state": "building", "files": 0, "rows": 0, "bytes": 0, "frequencies": 0,
              "sampled_pairs": 0, "truncated": False, "stale_files": 0}
    if not math.isfinite(now) or now < 1704067200:
        report["state"] = "stale"
        return None, report
    candidates = _candidates(folder, now, limits, cancelled, active, report)
    sample = _Sample(limits.unique)
    for index, (epoch, _, path, info) in enumerate(candidates):
        _check(cancelled)
        remaining_size = sum(item[3].st_size for item in candidates[index:])
        bytes_left, rows_left = limits.total_bytes - report["bytes"], limits.rows - report["rows"]
        # Files are not equally sized. Allocate their share by bytes and give unused
        # budget to later files, so a large drive is not needlessly cut to one eighth.
        byte_quota = min(info.st_size, max(1, bytes_left * info.st_size // remaining_size)) if bytes_left > 0 else 0
        row_quota = max(1, rows_left * info.st_size // remaining_size) if rows_left > 0 else 0
        if byte_quota <= 0 or row_quota <= 0:
            report["truncated"] = True
            break
        try:
            found = _file_sample(path, info, epoch, byte_quota, row_quota, limits, cancelled, active, report)
        except (OSError, ValueError, UnicodeError, csv.Error):
            found = None
        report["files"] += 1
        if found is not None:
            report["truncated"] |= found.truncated
            for pair, seen in found.items.items():
                _check(cancelled)
                sample.add(pair, seen)
        if progress is not None:
            progress(dict(report))
    _check(cancelled)
    report["truncated"] |= sample.truncated
    scores = {}
    for (frequency, _), seen in sample.items.items():
        # Three-day half-life; newest appearance counts once across the whole sample.
        scores[frequency] = scores.get(frequency, 0.0) + 2 ** (-max(0.0, now - seen) / (3 * 86400))
    report.update(state="ready" if scores else "stale" if report["stale_files"] else "empty",
                  frequencies=len(scores), sampled_pairs=len(sample.items))
    profile = Profile(tuple(sorted(scores.items())), now, max(sample.items.values())) if scores else None
    return profile, report


class History:
    """Cancellable daemon reader. Constructor/start never parse files on the calling thread."""

    def __init__(self, logs, *, clock=time.time, active=lambda path: False, limits=Limits()):
        self.logs, self.clock, self.active, self.limits = Path(logs), clock, active, limits
        self._stop, self._lock = threading.Event(), threading.Lock()
        self._thread = self._profile = None
        self._status = {"state": "new", "files": 0, "rows": 0, "bytes": 0, "frequencies": 0,
                        "sampled_pairs": 0, "truncated": False, "stale_files": 0}

    def start(self):
        with self._lock:
            if self._thread is not None or self._stop.is_set():
                return
            self._status["state"] = "building"
            self._thread = threading.Thread(target=self._run, daemon=True, name="channel-history")
            try:
                self._thread.start()
            except RuntimeError:
                self._status["state"] = "failed"

    def _progress(self, report):
        with self._lock:
            if not self._stop.is_set():
                self._status = report

    def _run(self):
        try:
            try:
                os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), 10)
            except (AttributeError, OSError):
                pass
            profile, report = build(self.logs, self.clock(), cancelled=self._stop.is_set,
                                    active=self.active, limits=self.limits, progress=self._progress)
            with self._lock:
                if not self._stop.is_set():
                    self._profile, self._status = profile, report
        except Cancelled:
            pass
        except Exception:
            with self._lock:
                if not self._stop.is_set():
                    self._status["state"] = "failed"

    def snapshot(self):
        with self._lock:
            profile = self._profile
            return profile if not self._stop.is_set() and profile is not None and profile.fresh(self.clock()) else None

    def status(self):
        with self._lock:
            report = dict(self._status)
            if self._profile is not None and not self._profile.fresh(self.clock()) and not self._stop.is_set():
                report["state"] = "stale"
            return report

    def close(self):
        self._stop.set()
        with self._lock:
            self._profile = None
            self._status["state"] = "cancelled"
        # No join on a scan/UI shutdown path. The reader checks cancellation between bounded lines.
