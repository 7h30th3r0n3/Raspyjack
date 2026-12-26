"""Explicit CardputerZero approval for the separately prepared SYNC-2W host.

An application update never writes this marker or migrates the FLOW2 setup.
Approval selects an implementation to try; each connection still checks the
running host, factory identity and advertised firmware capabilities.
"""

import json
import os
from pathlib import Path
import stat


MARKER = "etc/quartermaster/scout-companion.json"
FLOW_MARKER = "etc/quartermaster/scout-gpio.json"
PROFILE = {"schema": 1, "profile": "cm0-scout-sync2w-v1", "firmware": "0.4.1",
           "source_commit": "b529da7fcae00802cc6e989720292a28fb4833b4"}


def companion_reserved(profile, *, cardputer=False):
    """An approved Companion owns the header even before its C5 is connected.

    Approval selects effective ownership, not a replacement saved preference.
    Ordinary Cardputer, FLOW2 and other display profiles keep their existing
    routing. Import the Cardputer-only profile only for that actual platform.
    """
    if cardputer is not True:
        return False
    from quartermaster.nodes.scout_companion import CompanionProfile
    return type(profile) is CompanionProfile and profile.valid()


def _unique(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("Repeated companion profile field")
        value[key] = item
    return value


def read(root=Path("/"), owner=0):
    """Return the exact protected marker, or None. Never prepare hardware."""
    root = Path(root).absolute()
    if os.path.lexists(root / FLOW_MARKER):
        return None
    path = root / MARKER
    try:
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
            after = os.fstat(descriptor)
        finally:
            os.close(descriptor)
        current = path.lstat()
        identity = lambda item: (item.st_dev, item.st_ino, item.st_size, item.st_mtime_ns, item.st_ctime_ns)
        if len(data) != opened.st_size or identity(info) != identity(after) or identity(info) != identity(current):
            return None
        value = json.loads(data, object_pairs_hook=_unique)
        if not isinstance(value, dict) or set(value) != set(PROFILE) or any(
                type(value[key]) is not type(expected) or value[key] != expected for key, expected in PROFILE.items()):
            return None
        return value
    except (OSError, ValueError, TypeError):
        return None


def host_ready(*, cardputer=False, root=Path("/")):
    """Read-only check that the CardputerZero host has released BCM7 for SYNC-2W.

    Never writes boot config, loads or unloads kernel modules, or touches GPIO.
    Returns (True, "") when ready, else (False, reason).
    """
    if cardputer is not True or os.name != "posix":
        return False, "CardputerZero only"
    root = Path(root).absolute()
    if os.path.lexists(root / FLOW_MARKER):
        return False, "FLOW2 profile is configured"
    if not (root / "proc/device-tree/model").is_file():
        return False, "CardputerZero model not verified"
    from quartermaster.nodes.scout_companion_transport import preflight
    try:
        preflight(cardputer=True, root=root, require_power=False)
    except (OSError, ValueError) as exc:
        return False, str(exc) or "Top connector host pin setup needed"
    return True, ""


def candidate(*, cardputer=False, root=Path("/")):
    """Return an unpersisted Companion profile when the host pins are already ready."""
    ready, _ = host_ready(cardputer=cardputer, root=root)
    if not ready:
        return None
    from quartermaster.nodes.scout_companion import CompanionProfile
    return CompanionProfile(firmware=PROFILE["firmware"], accepted=True, require_obsclock=True)


def approved(*, cardputer=False, root=Path("/"), owner=0, cfg=None):
    if cardputer is not True or os.name != "posix" or type(owner) is not int or owner < 0:
        return None
    value = read(root, owner)
    if value is not None:
        from quartermaster.nodes.scout_companion import CompanionProfile
        return CompanionProfile(firmware=value["firmware"], accepted=True)
    if isinstance(cfg, dict) and cfg.get("scout_companion_enabled") is True and \
            cfg.get("top_board", "standard") == "standard":
        return candidate(cardputer=True, root=root)
    return None
