"""Private row ownership for exact final summaries without retaining device records.

Journal bytes and public CSV columns are unchanged. A buffered binary sidecar
maps each original journal offset to its visit ordinal. Only offsets selected
by successful compaction reach the disk-backed count index.
"""

from array import array
from bisect import bisect_left
from collections import Counter
import errno
import os
from pathlib import Path
import sqlite3
import struct
import threading
import zlib

PAIR = struct.Struct("<QQ")
BLOCK_ROWS = 4096
BATCH_ROWS = 512


def owners_path(journal):
    return Path(journal).with_name(Path(journal).name + ".owners")


class RowOwners:
    """One drive's private ownership spool and bounded-cache final row counts."""

    def __init__(self):
        self.path = None
        self.error = None
        self._stream = None
        self._journal = None
        self._files = set()
        self._records = {}
        self._checksums = {}
        self._record_count = self._checksum = 0
        self._db = None
        self._owns_db = False
        self._lock = threading.RLock()

    def _failed(self, exc):
        if self.error is None:
            self.error = OSError(getattr(exc, "errno", None) or errno.EIO,
                                 "Final summary row accounting is incomplete")

    def append(self, journal, offset, visit):
        """Record ownership before the corresponding CSV write; unused tail offsets are harmless."""
        if self.error is not None:
            return
        try:
            if not isinstance(visit, int) or visit < 0:
                raise ValueError("missing visit ordinal")
            # The writer supplies this same Path object for every row in a
            # part. Normalize aliases only when that identity changes.
            if journal is not self._journal and not isinstance(journal, Path):
                journal = Path(journal)
            if journal is not self._journal and journal != self._journal:
                self.close()
                if self.error is not None:
                    return
                path = owners_path(journal)
                fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                self._files.add(path)
                self._stream = os.fdopen(fd, "wb", buffering=64 * 1024)
                self._journal = journal
                self._record_count = self._checksum = 0
                if self.path is None:
                    self.path = journal.with_name(journal.name + ".summary-rows.sqlite")
            record = PAIR.pack(offset, visit)
            if self._stream.write(record) != PAIR.size:
                raise OSError(errno.EIO, "incomplete ownership write")
            self._record_count += 1
            self._checksum = zlib.crc32(record, self._checksum)
        except (OSError, ValueError, OverflowError, struct.error) as exc:
            self._failed(exc)

    def close(self, journal=None):
        if journal is not None and self._journal != Path(journal):
            return
        stream, previous = self._stream, self._journal
        self._stream = self._journal = None
        if stream is not None:
            self._records[previous] = self._record_count
            self._checksums[previous] = self._checksum
            self._record_count = self._checksum = 0
            try:
                stream.close()
            except OSError as exc:
                self._failed(exc)

    def _connect(self):
        if self._db is None:
            if self.path is None:
                raise OSError(errno.EINVAL, "missing ownership index")
            fd = os.open(str(self.path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            os.close(fd)
            self._owns_db = True
            self._db = sqlite3.connect(str(self.path), check_same_thread=False)
            self._db.execute("PRAGMA cache_size = -1024")
            self._db.execute("PRAGMA temp_store = FILE")
            self._db.execute("CREATE TABLE counts (visit INTEGER PRIMARY KEY, rows INTEGER NOT NULL)")
            self._db.execute("CREATE TABLE parts (name TEXT PRIMARY KEY)")
            self._db.commit()
        return self._db

    @staticmethod
    def _read(journal, records, checksum):
        offsets, visits = array("Q"), array("Q")
        path = owners_path(journal)
        # A truncated journal can legitimately leave unused ownership records.
        # Bound allocation by the number this drive actually appended, rather
        # than trusting a damaged file's size or the journal's salvaged length.
        if path.stat().st_size != records * PAIR.size:
            raise OSError(errno.EINVAL, "ownership sidecar length is invalid")
        actual = 0
        with path.open("rb") as stream:
            while data := stream.read(PAIR.size * BLOCK_ROWS):
                actual = zlib.crc32(data, actual)
                if len(data) % PAIR.size:
                    raise OSError(errno.EINVAL, "ownership sidecar is truncated")
                for offset, visit in PAIR.iter_unpack(data):
                    if offsets and offset <= offsets[-1]:
                        raise OSError(errno.EINVAL, "ownership offsets are out of order")
                    offsets.append(offset)
                    visits.append(visit)
        if actual != checksum:
            raise OSError(errno.EINVAL, "ownership sidecar was changed")
        return offsets, visits

    def compact(self, journal, compact):
        """Call compact(selected_offset, commit) with transactional visit counting.

        A metadata failure never prevents the CSV from being finished. It
        makes the final summary explicitly incomplete and retains the journal.
        The commit callback must run after CSV replacement and directory sync,
        before the original journal is removed.
        """
        self.close(journal)
        with self._lock:
            if self.error is not None:
                return compact(None, lambda: False)
            try:
                offsets, visits = self._read(journal, self._records[Path(journal)], self._checksums[Path(journal)])
                db = self._connect()
                done = db.execute("SELECT 1 FROM parts WHERE name = ?", (Path(journal).name,)).fetchone()
                db.execute("BEGIN")
            except (OSError, sqlite3.Error, ValueError, OverflowError, KeyError) as exc:
                self._failed(exc)
                return compact(None, lambda: False)
            waiting = Counter()

            def flush():
                if waiting:
                    db.executemany("INSERT INTO counts VALUES (?, ?) ON CONFLICT(visit) DO UPDATE "
                                   "SET rows = rows + excluded.rows", waiting.items())
                    waiting.clear()

            def selected(offset):
                if done or self.error is not None:
                    return
                try:
                    at = bisect_left(offsets, offset)
                    if at == len(offsets) or offsets[at] != offset:
                        raise OSError(errno.EINVAL, "selected row has no visit owner")
                    waiting[visits[at]] += 1
                    if len(waiting) >= BATCH_ROWS:
                        flush()
                except (OSError, sqlite3.Error, ValueError, OverflowError) as exc:
                    self._failed(exc)

            def commit():
                if self.error is not None:
                    rollback()
                    return False
                try:
                    flush()
                    db.execute("INSERT OR IGNORE INTO parts VALUES (?)", (Path(journal).name,))
                    db.commit()
                    return True
                except (sqlite3.Error, OSError, ValueError, OverflowError) as exc:
                    self._failed(exc)
                    rollback()
                    return False

            def rollback():
                try:
                    db.rollback()
                except sqlite3.Error as exc:
                    self._failed(exc)

            try:
                return compact(selected, commit)
            except BaseException as exc:
                rollback()
                output = Path(journal).with_name(Path(journal).name[1:-len(".part")])
                try:
                    published = output.exists()
                except OSError:
                    published = True  # An unavailable status check cannot establish a safe zero count.
                if published:
                    # Replacement happened but the durability/commit boundary
                    # failed. Zero counts would falsely describe a visible CSV.
                    self._failed(exc)
                raise

    def count(self, visit):
        with self._lock:
            if self.error is not None:
                raise self.error
            if self.path is None:
                return 0
            try:
                found = self._connect().execute("SELECT rows FROM counts WHERE visit = ?", (visit,)).fetchone()
                return found[0] if found else 0
            except (OSError, sqlite3.Error) as exc:
                self._failed(exc)
                raise self.error from exc

    def counts(self, visits):
        """A bounded lookup; callers keep their own output order and duplicate visits."""
        keys = list(dict.fromkeys(visits))
        if len(keys) > BATCH_ROWS:
            raise ValueError("summary count lookup exceeds its batch limit")
        with self._lock:
            if self.error is not None:
                raise self.error
            found = dict.fromkeys(keys, 0)
            if not keys or self.path is None:
                return found
            try:
                query = "SELECT visit, rows FROM counts WHERE visit IN (" + ",".join("?" for _ in keys) + ")"
                found.update(self._connect().execute(query, keys))
                return found
            except (OSError, sqlite3.Error) as exc:
                self._failed(exc)
                raise self.error from exc

    def cleanup(self):
        """Remove only files created by this drive, after a final summary or explicit discard."""
        self.close()
        with self._lock:
            self.close_db()
            paths = set(self._files)
            if self.path is not None and self._owns_db:
                paths.update((self.path, Path(str(self.path) + "-journal")))
            for path in paths:
                path.unlink(missing_ok=True)
            self._files.clear()
            self._records.clear()
            self._checksums.clear()

    def close_db(self):
        """Release the cache after all finishers stop, retaining evidence of an incomplete final save."""
        with self._lock:
            db, self._db = self._db, None
            if db is not None:
                try:
                    db.close()
                except sqlite3.Error as exc:
                    self._failed(exc)
                    raise self.error from exc


def recover(folder):
    """Drop crash-only accounting spools after their ordinary journals have been recovered.

    Visit ordinals alone cannot reconstruct a crashed session's missing live
    summary records. Keep pending/corrupt journals and their spools together;
    recovery of the public recording continues to use its unchanged CSV.
    """
    folder = Path(folder)
    for path in folder.glob(".quartermaster_*.wigle.csv.part.owners"):
        if not path.with_name(path.name.removesuffix(".owners")).exists():
            path.unlink()
    if not any(folder.glob(".quartermaster_*.wigle.csv.part")):
        for suffix in ("", "-journal"):
            for path in folder.glob(".quartermaster_*.wigle.csv.part.summary-rows.sqlite" + suffix):
                path.unlink()
