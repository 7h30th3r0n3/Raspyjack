"""Local-only observations without a usable position. Never a WiGLE upload format."""

import os
from pathlib import Path
import re
import time

from quartermaster.logbook import wigle
from quartermaster.system import faults

COLUMNS = ("MAC", "SSID", "AuthMode", "FirstSeen", "Channel", "Frequency", "RSSI", "Type")
NAME = re.compile(r"(quartermaster_[0-9]{8}-[0-9]{6}(?:-[0-9]+)?)\.(?:summary|nofix(?:-[1-9][0-9]*)?)\.csv\Z")
CHECKPOINT_SECONDS = 60.0


def is_local(path):
    return bool(NAME.fullmatch(Path(path).name))


def base(path):
    path = Path(path)
    match = NAME.fullmatch(path.name)
    return path.with_name(match[1] + ".wigle.csv") if match else path


def summary_path(path):
    path = base(path)
    return path.with_name(path.name.replace(".wigle.csv", ".summary.csv"))


def row_path(path, part=0):
    path = base(path)
    return path.with_name(path.name.replace(".wigle.csv", ".nofix%s.csv" % ("-%d" % part if part else "")))


def companions(path):
    path = base(path)
    prefix = path.name.removesuffix(".wigle.csv")
    return sorted(p for p in path.parent.glob(prefix + ".*.csv") if is_local(p) and base(p) == path)


def local_logs(folder):
    """One visible entry for a local-only recording; mixed recordings keep their WiGLE entry."""
    found = {}
    try:
        entries = os.scandir(folder)
    except FileNotFoundError:
        return []  # A new installation can open phone setup before recording its first drive.
    with entries:
        for entry in entries:
            if NAME.fullmatch(entry.name) and entry.is_file(follow_symlinks=False):
                path = Path(folder) / entry.name
                original = base(path)
                if not original.exists() and not wigle.journal_path(original).exists():
                    if original not in found or path.name.endswith(".summary.csv"):
                        found[original] = path
    return sorted(found.values())


def reserved_names(folder):
    with os.scandir(folder) as entries:
        return {base(Path(entry.name)).name for entry in entries if NAME.fullmatch(entry.name)}


def repair(folder):
    """Drop only an interrupted final CSV line, preserving all completed local observations."""
    for path in Path(folder).glob("quartermaster_*.nofix*.csv"):
        try:
            if is_local(path) and (path.is_symlink() or not wigle.trim(path)):
                faults.note("Cannot repair an interrupted local recording")
        except OSError:
            faults.note("Cannot repair an interrupted local recording")


class Writer(wigle.WigleWriter):
    @staticmethod
    def headers(os_version, display_profile):
        return [COLUMNS]

    @staticmethod
    def row(device, rssi, epoch):
        # An unset clock cannot invent a FirstSeen timestamp. Position columns do not exist here.
        stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(epoch)) if epoch >= wigle.MIN_EPOCH else ""
        return [device.mac.lower(), wigle._text(device.name), device.capabilities, stamp,
                device.channel or 0, device.frequency or "", max(-127, min(0, int(round(rssi)))), device.kind]

    def abandon(self, exc):
        # Local files have one header; use the same last-confirmed durable offset as WiGLE.
        self._let_go()
        size, kept = self._safe
        wigle.cut(self.path, size)
        return self.rows - kept
