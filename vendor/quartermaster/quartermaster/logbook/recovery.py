"""Recover companion journals without discarding damaged or uncommitted evidence."""

import json
import math
import os
from pathlib import Path
import stat
import tempfile

from quartermaster.logbook import wigle
from quartermaster.system import faults


def preserve(path, reason):
    """Keep evidence under a unique private name, including when its durability cannot be confirmed."""
    folder = path.parent / ".recovery"
    folder.mkdir(mode=0o700, exist_ok=True)
    info = folder.lstat()
    if not stat.S_ISDIR(info.st_mode) or stat.S_IMODE(info.st_mode) & 0o077:
        raise OSError("Recovery directory is not private")
    # Reserve a unique name atomically; no existing recovery attempt can be overwritten.
    fd, name = tempfile.mkstemp(prefix=path.name + "." + reason + ".", dir=folder)
    os.close(fd)
    target = Path(name)
    try:
        os.replace(path, target)
    except OSError:
        target.unlink(missing_ok=True)
        raise
    wigle.sync_folder(folder)
    wigle.sync_folder(path.parent)
    return target


def companions(logs, kind, pattern, restore, write):
    """Prefer the committed journal; use a complete temporary journal if it is absent or damaged.

    Never overwrite a finished log. Other temporary files and ambiguous journals remain available
    in .recovery for inspection; they are not upload candidates. I/O failures leave journals for retry.
    """
    logs, done = Path(logs), []
    glob = ".quartermaster_*.%s.json.part" % kind
    journals = set(logs.glob(glob))
    journals.update(path.with_name(path.name[:-4]) for path in logs.glob(glob + ".tmp"))
    key = "aircraft" if kind == "aircraft" else "nodes"
    context = "Finishing an earlier %s log" % kind

    def keep(path, reason):
        preserve(path, reason)

    for journal in sorted(journals):
        for source in (journal, journal.with_name(journal.name + ".tmp")):
            if not source.exists():
                continue
            try:
                try:
                    data = json.loads(source.read_text(encoding="utf-8"))
                    if not isinstance(data, dict) or not isinstance(data.get(key), list):
                        raise ValueError("Invalid journal shape")
                    now = data.get("now")
                    if type(now) not in (int, float) or not math.isfinite(now) or not 0 <= now < 2 ** 32:
                        raise ValueError("Invalid journal time")
                    name = data.get("name")
                    if not isinstance(name, str) or not pattern.fullmatch(name):
                        name = journal.name[1:].replace(".json.part", ".json.gz")
                    if not pattern.fullmatch(name):
                        raise ValueError("Invalid journal filename")
                    store = restore(data)
                except (ValueError, TypeError, AttributeError, KeyError, IndexError, RecursionError, OverflowError):
                    faults.note(context)
                    keep(source, "damaged")
                    continue
                target = logs / name
                if target.exists():
                    keep(source, "existing")
                elif len(store) < len(data[key]):
                    # A valid subset is useful, but retain the original for the skipped records.
                    if write(target, store, now):
                        done.append(target)
                    keep(source, "partial")
                else:
                    if write(target, store, now):
                        done.append(target)
                    source.unlink(missing_ok=True)
                    wigle.sync_folder(logs)
            except OSError:
                faults.note(context)
                break
    for path in sorted(logs.glob(".quartermaster_*.%s.*.tmp" % kind)):
        if path.name.endswith(".json.part.tmp"):
            continue  # A journal with an I/O failure remains in place for the next recovery.
        try:
            keep(path, "unfinished")
        except OSError:
            faults.note(context)
    return done
