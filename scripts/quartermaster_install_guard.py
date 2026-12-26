#!/usr/bin/env python3
"""Process checks around a bundled Quartermaster package installation.

Never signals processes, contacts the radio socket, or changes service/radio state.
Only bounded installer receipts are written; normal launch checks are read-only
except that a root caller can remove a completed receipt.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import time

HELPER = Path("/usr/lib/quartermaster/radiod.py")
UNIT = "quartermaster-radio.service"
LIMIT = 65536
# The helper accepts with a 1-second timeout and normally drains a 20-second
# scan plus a 3-second cancellation wait. Allow those bounds and a small margin.
WAIT_SECONDS = 30.0
STATE = Path("/var/lib/raspyjack/quartermaster-install/pending.json")


class Deferred(Exception):
    def __init__(self, code, message):
        self.code = code
        super().__init__(message)


def limited(path, limit=LIMIT):
    with Path(path).open("rb") as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("Oversized inspection data")
    return raw


def app_running(proc=Path("/proc")):
    for entry in proc.iterdir():
        if not entry.name.isascii() or not entry.name.isdecimal():
            continue
        try:
            args = limited(entry / "cmdline").split(b"\0")
        except (FileNotFoundError, ProcessLookupError):
            continue
        if any(pair == (b"-m", b"quartermaster") for pair in zip(args, args[1:])):
            return True
    return False


def ensure_app_closed():
    if app_running():
        raise Deferred(73, "Quartermaster is running. Stop + save, quit the app, then retry setup.")


def helper_digest(path=HELPER):
    try:
        raw = limited(path, 2 * 1024 * 1024)
    except FileNotFoundError:
        return None
    return hashlib.sha256(raw).hexdigest()


def process_identity(pid, proc=Path("/proc")):
    try:
        raw = limited(proc / str(pid) / "stat").decode("ascii")
    except (FileNotFoundError, ProcessLookupError):
        return None
    left, right = raw.find("("), raw.rfind(")")
    fields = raw[right + 1:].split()
    if left < 1 or right <= left or raw[:left].strip() != str(pid) or len(fields) < 20:
        raise ValueError("Invalid process identity")
    if fields[0] in ("Z", "X", "x"):
        return None
    ticks = fields[19]
    if not ticks.isascii() or not ticks.isdecimal() or len(ticks) > 20:
        raise ValueError("Invalid process start time")
    return {"pid": pid, "start_ticks": int(ticks)}


def helper_identity():
    if not Path("/run/systemd/system").is_dir():
        return None
    result = subprocess.run(["/usr/bin/systemctl", "show", "--property=MainPID", "--value", UNIT],
                            capture_output=True, text=True, timeout=3, check=False)
    value = result.stdout.strip()
    if result.returncode or not re.fullmatch(r"[0-9]{1,10}", value):
        raise ValueError("Helper process could not be inspected")
    pid = int(value)
    return process_identity(pid) if pid else None


def boot_identity():
    value = limited("/proc/sys/kernel/random/boot_id", 64).decode("ascii").strip()
    if re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", value) is None:
        raise ValueError("Invalid boot identity")
    return value


def uptime_ticks():
    value = limited("/proc/uptime", 128).decode("ascii").split()[0]
    if re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value) is None:
        raise ValueError("Invalid boot uptime")
    whole, dot, fraction = value.partition(".")
    scale = 10 ** len(fraction) if dot else 1
    units = int(whole) * scale + (int(fraction) if dot else 0)
    ticks = os.sysconf("SC_CLK_TCK")
    if type(ticks) is not int or ticks <= 0:
        raise ValueError("Invalid process clock rate")
    # /proc prints a finite precision, so include the entire next print unit.
    # Integer ceiling avoids floating-point rounding declaring a same-tick
    # helper newer than the file observation.
    return ((units + 1) * ticks + scale - 1) // scale


def snapshot():
    ensure_app_closed()
    digest = helper_digest()
    identity = helper_identity() if digest is not None else None
    ensure_app_closed()
    return {"schema": 1, "sha256": digest, "helper": identity}


def valid_snapshot(value):
    if (not isinstance(value, dict) or set(value) != {"schema", "sha256", "helper"}
            or type(value["schema"]) is not int or value["schema"] != 1):
        return False
    digest, identity = value["sha256"], value["helper"]
    if digest is not None and (not isinstance(digest, str) or re.fullmatch(r"[0-9a-f]{64}", digest) is None):
        return False
    return identity is None or (isinstance(identity, dict) and set(identity) == {"pid", "start_ticks"}
                                and type(identity["pid"]) is int and 0 < identity["pid"] < 2 ** 31
                                and type(identity["start_ticks"]) is int and 0 <= identity["start_ticks"] < 2 ** 64)


def wait_owners(owners, *, budget=WAIT_SECONDS, clock=time.monotonic, sleep=time.sleep):
    deadline = clock() + budget
    while any(process_identity(old["pid"]) == old for old in owners):
        ensure_app_closed()
        if clock() >= deadline:
            raise Deferred(75, "Update installed; radio-helper cleanup is still pending. "
                           "Close other radio clients and wait before opening Quartermaster. "
                           "An idle helper can take up to 60 seconds to exit. Do not stop a recording.")
        sleep(min(0.25, max(0.0, deadline - clock())))
    ensure_app_closed()


def valid_record(value):
    if (not isinstance(value, dict) or set(value) != {"schema", "boot", "phase", "previous", "installed", "owners"}
            or type(value["schema"]) is not int or value["schema"] != 1
            or value["phase"] not in ("installing", "waiting") or not valid_snapshot(value["previous"])
            or not isinstance(value["boot"], str)
            or re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", value["boot"]) is None
            or not isinstance(value["owners"], list) or len(value["owners"]) > 2):
        return False
    if value["phase"] == "installing":
        if value["installed"] is not None or value["owners"]:
            return False
    elif not isinstance(value["installed"], str) or re.fullmatch(r"[0-9a-f]{64}", value["installed"]) is None:
        return False
    return all(owner is not None and valid_snapshot({"schema": 1, "sha256": None, "helper": owner})
               for owner in value["owners"])


def secure_parents(path, *, create=False):
    for parent in reversed(path.parent.parents):
        if create:
            parent.mkdir(mode=0o755, exist_ok=True)
        info = parent.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            raise ValueError("Unsafe installation-state parent")
    if create:
        path.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    info = path.parent.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
        raise ValueError("Unsafe installation-state directory")


def read_record(path=STATE):
    try:
        secure_parents(path)
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022 or info.st_nlink != 1:
            raise ValueError("Unsafe installation-state receipt")
        raw = stream.read(4097)
    if len(raw) > 4096:
        raise ValueError("Oversized installation-state receipt")
    record = json.loads(raw)
    if not valid_record(record):
        raise ValueError("Invalid installation-state receipt")
    return record


def save_record(record, path=STATE):
    if os.geteuid() != 0 or not valid_record(record):
        raise ValueError("Administrative installation receipt required")
    secure_parents(path, create=True)
    fd, name = tempfile.mkstemp(prefix=".pending-", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="ascii") as stream:
            os.fchmod(stream.fileno(), 0o644)
            json.dump(record, stream, separators=(",", ":"))
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        if temporary.exists():
            temporary.unlink()


def clear_record(record, path=STATE):
    if os.geteuid() == 0:
        if read_record(path) != record:
            raise ValueError("Installation state changed during inspection")
        path.unlink()


def check_pending(*, budget=0, clock=time.monotonic, sleep=time.sleep):
    record = read_record()
    if record is None:
        return
    ensure_app_closed()
    if record["phase"] != "waiting":
        raise Deferred(74, "Quartermaster setup was interrupted. Keep it closed and rerun the installer with --repair.")
    if helper_digest() != record["installed"]:
        raise Deferred(74, "The installed helper changed again. Keep Quartermaster closed and rerun setup with --repair.")
    if boot_identity() == record["boot"]:
        wait_owners(record["owners"], budget=budget, clock=clock, sleep=sleep)
    clear_record(record)


def begin(*, repair=False):
    ensure_app_closed()
    previous_record = read_record()
    if previous_record is not None:
        if repair:
            # A failed package transaction cannot be declared complete by PID exit.
            # Only an explicit reinstall may supersede it, after its possible owners leave.
            owners = []
            if boot_identity() == previous_record["boot"]:
                owners = previous_record["owners"] or [previous_record["previous"]["helper"]]
                owners = [owner for owner in owners if owner is not None]
                current = helper_identity()
                if current and current not in owners:
                    owners.append(current)
                wait_owners(owners)
            clear_record(previous_record)
        else:
            check_pending(budget=WAIT_SECONDS)
    previous = snapshot()
    record = {"schema": 1, "boot": boot_identity(), "phase": "installing", "previous": previous,
              "installed": None, "owners": []}
    save_record(record)
    return previous


def finish(previous):
    record = read_record()
    if (record is None or record["phase"] != "installing" or record["previous"] != previous
            or record["boot"] != boot_identity()):
        raise ValueError("Installation transaction does not match its receipt")
    ensure_app_closed()
    installed = helper_digest()
    if installed is None:
        raise ValueError("Installed helper file is missing")
    observed = uptime_ticks()
    owners = []
    if installed != previous["sha256"]:
        if previous["helper"]:
            owners.append(previous["helper"])
        current = helper_identity()
        # A start strictly after observing the installed file cannot be the old
        # process. Same-tick or earlier starts have uncertain loaded source.
        if current and current["start_ticks"] <= observed and current not in owners:
            owners.append(current)
        if helper_digest() != installed:
            raise ValueError("Helper changed during installation check")
    record.update(phase="waiting", installed=installed, owners=owners)
    save_record(record)
    check_pending(budget=WAIT_SECONDS)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("before", "after", "check"))
    parser.add_argument("snapshot", type=Path, nargs="?")
    parser.add_argument("--repair", action="store_true")
    args = parser.parse_args()
    if (args.phase == "check") != (args.snapshot is None) or args.repair and args.phase != "before":
        parser.error("before/after need a snapshot; --repair applies only before installation")
    try:
        if args.phase == "before":
            data = begin(repair=args.repair)
            fd = os.open(args.snapshot, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="ascii") as stream:
                json.dump(data, stream, separators=(",", ":"))
                stream.write("\n")
        elif args.phase == "after":
            finish(json.loads(limited(args.snapshot, 4096)))
        else:
            check_pending()
    except Deferred as exc:
        print(str(exc), file=sys.stderr)
        return exc.code
    except (OSError, ValueError, UnicodeError, subprocess.SubprocessError):
        print("Could not verify Quartermaster/helper state. Keep the app closed and inspect the setup log before retrying.",
              file=sys.stderr)
        return 74
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
