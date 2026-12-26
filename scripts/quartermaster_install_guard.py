#!/usr/bin/env python3
"""Read-only process checks around a bundled Quartermaster package installation.

Never signals processes, contacts the radio socket, or changes service/radio state.
The small snapshot is written only into the installer's private temporary folder.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

HELPER = Path("/usr/lib/quartermaster/radiod.py")
UNIT = "quartermaster-radio.service"
LIMIT = 65536
# The helper accepts with a 1-second timeout and normally drains a 20-second
# scan plus a 3-second cancellation wait. Allow those bounds and a small margin.
WAIT_SECONDS = 30.0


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


def ready(previous, *, clock=time.monotonic, sleep=time.sleep):
    if not valid_snapshot(previous):
        raise ValueError("Invalid installation inspection snapshot")
    ensure_app_closed()
    digest = helper_digest()
    if digest is None:
        raise ValueError("Installed helper file is missing")
    if digest == previous["sha256"]:
        return  # An unchanged helper is safe to keep running; timestamps do not matter.
    old = previous["helper"]
    if old is None:
        return
    deadline = clock() + WAIT_SECONDS
    while process_identity(old["pid"]) == old:
        ensure_app_closed()
        if clock() >= deadline:
            raise Deferred(75, "Update installed; the previous radio helper is still active. "
                           "Close its radio clients and wait for cleanup before opening Quartermaster. "
                           "If it does not exit, save all work and restart the device.")
        sleep(min(0.25, max(0.0, deadline - clock())))
    ensure_app_closed()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("before", "after"))
    parser.add_argument("snapshot", type=Path)
    args = parser.parse_args()
    try:
        if args.phase == "before":
            data = snapshot()
            fd = os.open(args.snapshot, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="ascii") as stream:
                json.dump(data, stream, separators=(",", ":"))
                stream.write("\n")
        else:
            ready(json.loads(limited(args.snapshot, 4096)))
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
