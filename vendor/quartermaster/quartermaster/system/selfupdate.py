"""Notices when the installed Quartermaster was replaced while this copy kept running, so it can start again.

Gh0st OS freezes an app in the background instead of closing it, so its Store can update Quartermaster while the
old copy waits. Picked up again, the old code would load the new files beside the ones it already holds.
"""

import os
import re
import sys
import time

from quartermaster import __version__
from quartermaster.system import launcher

CHECK_EVERY = 2.0
SETTLE = 5.0
NOTICE = "QUARTERMASTER_UPDATED_FROM"
_VERSION = re.compile(r'^__version__\s*=\s*"([^"\n]{1,40})"', re.M)
_INIT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "__init__.py")


def _stamp(path):
    try:
        st = os.stat(path)
    except OSError:
        return None
    return st.st_ino, st.st_mtime_ns, st.st_size


def installed(path=_INIT):
    """True for a copy that a package put under /usr, the only kind a package manager replaces."""
    return os.path.abspath(path).startswith("/usr/")


def on_disk(path=_INIT):
    try:
        with open(path, encoding="utf-8") as f:
            match = _VERSION.search(f.read(4096))
    except (OSError, UnicodeDecodeError):
        return None
    return match.group(1) if match else None


class Watch:
    """ready() gives the version now on disk once it differs from the running one and has stayed put for SETTLE s."""

    def __init__(self, path=_INIT, running=__version__, clock=time.monotonic, enabled=None):
        self.path, self.running, self.clock = path, running, clock
        self.enabled = installed(path) if enabled is None else enabled
        self.start = _stamp(path)
        self.seen, self.since, self.next = self.start, None, 0.0
        self.found = None

    def ready(self):
        if not self.enabled or self.found is not None:
            return self.found
        now = self.clock()
        if now < self.next:
            return None
        self.next = now + CHECK_EVERY
        stamp = _stamp(self.path)
        if stamp is None or stamp == self.start:
            self.seen, self.since = stamp, None
            return None
        if stamp != self.seen or self.since is None:
            self.seen, self.since = stamp, now
            return None
        if now - self.since < SETTLE:
            return None
        version = on_disk(self.path)
        if version is None or version == self.running:
            self.start, self.since = stamp, None
            return None
        self.found = version
        return version


def restart(argv=None):
    """Start the installed copy in place of this process. Only returns when exec fails."""
    os.environ[NOTICE] = __version__
    args = [sys.executable, "-m", "quartermaster"] + list(sys.argv[1:] if argv is None else argv)
    try:
        os.chdir(os.path.dirname(os.path.dirname(_INIT)))
        with launcher.across_exec():
            os.execv(sys.executable, args)
    except OSError:
        os.environ.pop(NOTICE, None)


def updated_from():
    """The version this process replaced, once, or None."""
    return os.environ.pop(NOTICE, None)
