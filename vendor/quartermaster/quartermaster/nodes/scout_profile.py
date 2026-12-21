"""Read the explicit host setup marker; never prepare hardware during app startup.

Only the CardputerZero image uses this module. The setup tool writes the fixed,
root-owned marker after preserving and enabling the reviewed boot profile.
Every actual connection still verifies the running host and Scout firmware.
"""

import json
import os
from pathlib import Path
import stat

from quartermaster.nodes.scout_managed import FirmwareProfile


MARKER = "etc/quartermaster/scout-gpio.json"
PROFILE = {"schema": 1, "profile": "cm0-rpi-fw-uart-38400-v1",
           "firmware": "1.3.2-scout-gpio-exp.3", "baudrate": 38400}
COORD_FIRMWARE = "1.3.3-scout-gpio-exp.1"
COORD_CAPABILITIES = frozenset(("wifi24", "wifi5", "ble", "espnow", "gpio-flow2", "coord1"))


def _read(root, owner):
    root = Path(root).absolute()
    # The transports share physical pins but not framing or ownership. Even a
    # malformed competing opt-in must prevent an ambiguous startup choice.
    if os.path.lexists(root / "etc/quartermaster/scout-companion.json"):
        return None
    path = root / MARKER
    for parent in (root, root / "etc", path.parent):
        info = parent.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != owner or info.st_mode & 0o022:
            return None
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != owner or info.st_mode & 0o022 or info.st_nlink != 1:
        return None
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0))
    try:
        opened = os.fstat(descriptor)
        if (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino) or not 1 <= opened.st_size <= 2048:
            return None
        data = os.read(descriptor, 2049)
    finally:
        os.close(descriptor)
    if len(data) != opened.st_size:
        return None
    def unique(pairs):
        value = {}
        for key, item in pairs:
            if key in value:
                raise ValueError("Repeated Scout profile field")
            value[key] = item
        return value
    value = json.loads(data, object_pairs_hook=unique)
    if not isinstance(value, dict) or set(value) != set(PROFILE) or any(
            type(value[key]) is not type(expected) or value[key] != expected for key, expected in PROFILE.items()):
        return None
    return value


def approved(*, cardputer=False, root=Path("/"), owner=0):
    """Read the unchanged host opt-in and its explicit compatible firmware images."""
    if cardputer is not True or os.name != "posix" or type(owner) is not int or owner < 0:
        return None
    try:
        value = _read(root, owner)
    except (OSError, ValueError, TypeError):
        return None
    if value is None:
        return None
    return FirmwareProfile(value["firmware"], accepted=True, baudrate=value["baudrate"],
                           clock_rate_error_ppm=10000, allow_historical_placement=True,
                           compatible_firmware=((COORD_FIRMWARE, COORD_CAPABILITIES),))
