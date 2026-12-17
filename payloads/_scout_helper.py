"""Read Scout host setup without opening C5, GPS, GPIO, or power controls.

The installed Quartermaster package owns the profile validator and the live
connection. This helper asks that package about setup in an isolated, normal-user
process. A successful check says nothing about a cap being connected or GPS fix.
"""

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys


CARDPUTER = "CARDPUTER_320"
INSTALL = Path("/usr/share/APPLaunch/apps/quartermaster")
PYTHON = Path("/usr/bin/python3")
TIMEOUT = 5

# Fixed code and path: preferences, payload arguments, and environment variables
# cannot select a module to execute. Reuse Quartermaster's own profile validator.
_INSPECT = """
import json, os, platform, stat, sys
sys.path.insert(0, '/usr/share/APPLaunch/apps/quartermaster')
from quartermaster import __version__
from quartermaster.nodes.scout_profile import approved
profile = approved(cardputer=True)
try:
    uart = stat.S_ISCHR(os.stat('/dev/ttyRFU0').st_mode)
except OSError:
    uart = False
print(json.dumps({'version': __version__, 'profile': profile is not None,
                  'uart': uart,
                  'kernel': None if profile is None else platform.release() == profile.kernel}))
"""


@dataclass(frozen=True)
class Status:
    state: str
    version: str = ""
    profile: bool = False
    uart: bool = False
    kernel: bool | None = None


def _owned(path, *, directory):
    """Refuse writable or symlinked installed source before importing it."""
    info = path.lstat()
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    return expected(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022


def _trusted_install():
    # Check the installed import root and its parents, not the user's checkout.
    for path in (INSTALL, *INSTALL.parents):
        if not _owned(path, directory=True):
            return False
    package = INSTALL / "quartermaster"
    if not _owned(package, directory=True):
        return False
    count = 0
    for folder, directories, files in os.walk(package, followlinks=False):
        for name, directory in [(name, True) for name in directories] + [(name, False) for name in files]:
            count += 1
            if count > 4096 or not _owned(Path(folder) / name, directory=directory):
                return False
    for path in (package / "__init__.py", package / "nodes" / "scout_profile.py"):
        if not _owned(path, directory=False):
            return False
    interpreter = PYTHON.resolve(strict=True)
    return _owned(interpreter, directory=False) and all(
        _owned(parent, directory=True) for parent in interpreter.parents)


def _decode(raw):
    if not isinstance(raw, str) or not 1 <= len(raw) <= 2048:
        raise ValueError("Invalid setup result")
    value = json.loads(raw)
    if not isinstance(value, dict) or set(value) != {"version", "profile", "uart", "kernel"}:
        raise ValueError("Invalid setup fields")
    if not isinstance(value["version"], str) or re.fullmatch(r"[0-9A-Za-z.+~:-]{1,48}", value["version"]) is None:
        raise ValueError("Invalid package version")
    if type(value["profile"]) is not bool or type(value["uart"]) is not bool:
        raise ValueError("Invalid setup flags")
    if value["kernel"] is not None and type(value["kernel"]) is not bool:
        raise ValueError("Invalid kernel flag")
    if (value["kernel"] is None) != (not value["profile"]):
        raise ValueError("Inconsistent setup result")
    return Status("checked", **value)


def inspect(display):
    """Return setup facts only; unsupported profiles perform no host inspection."""
    if display != CARDPUTER:
        return Status("unsupported")
    if not sys.platform.startswith("linux"):
        return Status("unavailable")
    try:
        if not INSTALL.is_dir():
            return Status("missing")
        if not _trusted_install():
            return Status("untrusted")
        # Import only after the platform gate. This resolves the same normal
        # account as the full-app handoff; it neither starts nor installs the app.
        from payloads.reconnaissance.Quartermaster import LaunchError, login_user
        try:
            user = login_user()
        except LaunchError:
            return Status("user")
        if not 1000 <= user.pw_uid < 60000 or os.geteuid() not in (0, user.pw_uid):
            return Status("user")
        identity = {}
        if os.geteuid() == 0:
            identity = {"user": user.pw_uid, "group": user.pw_gid,
                        "extra_groups": os.getgrouplist(user.pw_name, user.pw_gid)}
        result = subprocess.run(
            [str(PYTHON), "-I", "-B", "-c", _INSPECT],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, encoding="utf-8", timeout=TIMEOUT, check=False, close_fds=True,
            cwd="/", env={"HOME": user.pw_dir, "USER": user.pw_name,
                          "LOGNAME": user.pw_name, "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"},
            **identity,
        )
        return _decode(result.stdout) if result.returncode == 0 else Status("unavailable")
    except (OSError, ValueError, TypeError, ImportError, subprocess.SubprocessError):
        return Status("unavailable")


def summary(status):
    """Short native-screen text, deliberately distinct from live device status."""
    if status.state == "checked":
        return "\n".join((
            "Scout Cap", "Quartermaster " + status.version,
            "Setup: " + ("approved" if status.profile else "not approved"),
            "UART: " + ("present" if status.uart else "not present"),
            "Kernel: " + ({True: "matches profile", False: "not supported", None: "not checked"}[status.kernel]),
            "C5/GPS live: check in app",
        ))
    detail = {
        "unsupported": "CardputerZero only",
        "missing": "Quartermaster needs setup",
        "untrusted": "Check installed package",
        "user": "Check the login-user setting",
    }.get(status.state, "Setup check unavailable")
    return "Scout Cap\n" + detail + "\nC5/GPS live: not checked"
