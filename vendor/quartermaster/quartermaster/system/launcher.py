"""Keep Gh0st's foreground app awake while it is busy.

Direct launches use only the awake message and keep the normal stock pause/resume behavior. A nested
launch uses the child-scoped ScreenSaver inhibitor documented in CardPuterZeroOS/docs/apps.md.
"""

from contextlib import contextmanager
import os
import socket
import threading
import time

ENV = "GH0ST_SHELL_FD"
FLAGS = getattr(socket, "MSG_NOSIGNAL", 0) | getattr(socket, "MSG_DONTWAIT", 0)
SCREENSAVER = "org.freedesktop.ScreenSaver"
SESSION_RETRY = 5
# Gh0st drops nested holds when its session daemon restarts. Check the owner well
# inside the shortest screen timeout (15 s), only on the active session worker.
SESSION_OWNER_CHECK = 2


def _session_bus(address):
    from dbus.bus import BusConnection
    bus = BusConnection(address)
    bus.set_exit_on_disconnect(False)
    return bus


def _owner(bus, name):
    return bus.call_blocking("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                             "GetNameOwner", "s", (name,), timeout=1)


class _SessionHold:
    """Gh0st attributes a child's session-bus hold to the foreground app that launched it."""

    def __init__(self, address):
        self.address = address
        self.changed = threading.Condition()
        self.active = False
        self.closed = False
        self.worker = None
        self.retry_at = 0

    def update(self, active):
        with self.changed:
            if self.closed or active == self.active:
                return True
            if self.worker is None:
                if time.monotonic() < self.retry_at:
                    return False
                self.worker = threading.Thread(target=self._run, daemon=True, name="gh0st-idle")
                try:
                    self.worker.start()
                except RuntimeError:
                    self.worker = None
                    self.retry_at = time.monotonic() + SESSION_RETRY
                    return False
            self.active = active
            self.changed.notify()
            return True

    def close(self):
        with self.changed:
            self.closed = True
            self.changed.notify()

    def _idle(self):
        return self.closed or not self.active

    def _run(self):
        while True:
            with self.changed:
                self.changed.wait_for(lambda: self.active or self.closed)
                if self.closed:
                    return
            bus = None
            try:
                bus = _session_bus(self.address)
                owner = _owner(bus, SCREENSAVER)
                # A desktop ScreenSaver can inhibit idle globally. Gh0st's session daemon
                # owns both names and assigns its inhibitor to the caller's launcher task.
                if owner == _owner(bus, "org.gh0st.Clipboard"):
                    with self.changed:
                        if self._idle():
                            continue
                    bus.call_blocking(owner, "/org/freedesktop/ScreenSaver", SCREENSAVER, "Inhibit",
                                      "ss", ("Quartermaster", "Active hardware session"), timeout=1)
                    while True:
                        with self.changed:
                            if self.changed.wait_for(self._idle, timeout=SESSION_OWNER_CHECK):
                                break
                        if _owner(bus, SCREENSAVER) != owner:
                            break
                    continue
            except Exception:
                # An absent or restarting session daemon must not hold up input or shutdown.
                pass
            finally:
                if bus is not None:
                    # Gh0st releases this connection's cookies on disconnect, including a late reply.
                    bus.close()
            with self.changed:
                self.changed.wait_for(self._idle, timeout=SESSION_RETRY)


def inherited(environ):
    """The connected local packet socket the launcher handed us, or None. Invalid descriptors stay untouched."""
    value = environ.get(ENV, "")
    if not isinstance(value, str) or not value.isascii() or not value.isdecimal() or len(value) > 10:
        return None
    fd = int(value)
    if fd < 3 or fd > 2 ** 31 - 1:
        return None
    sock = None
    try:
        sock = socket.socket(fileno=fd)
        if sock.family != socket.AF_UNIX or sock.type not in (socket.SOCK_SEQPACKET, socket.SOCK_DGRAM):
            sock.detach()
            return None
        sock.getpeername()
        return sock
    except OSError:
        if sock is not None:
            sock.detach()
        return None


class Awake:
    """Use the direct shell link when present and Gh0st's scoped session inhibitor for nested launches."""

    def __init__(self, environ=None):
        self.environ = os.environ if environ is None else environ
        self.sock = inherited(self.environ)
        self.sent = None
        address = self.environ.get("DBUS_SESSION_BUS_ADDRESS", "")
        self.session = (_SessionHold(address) if self.sock is None and address.startswith("unix:") and
                        os.path.isfile("/usr/bin/gh0st") else None)
        if self.sock is not None:
            try:
                self.sock.set_inheritable(False)
                self.sock.setblocking(False)
            except OSError:
                self.close()
            else:
                # Children neither inherit the fd nor mistake its number for a descriptor of their own.
                self.environ.pop(ENV, None)

    def update(self, active):
        active = bool(active)
        if self.session is not None:
            if self.sent != active and self.session.update(active):
                self.sent = active
            return
        if self.sock is None or self.sent == active:
            return
        try:
            # The shell's greeting and notices need no reply. Bound the drain even if the sender misbehaves.
            for _ in range(16):
                try:
                    message = self.sock.recv(8193)
                except BlockingIOError:
                    break
                if not message:
                    self.close()
                    return
            self.sock.send(b"awake\t1" if active else b"awake\t0", FLAGS)
        except (BlockingIOError, InterruptedError):
            return
        except OSError:
            self.close()
            return
        self.sent = active

    def close(self, preserve=False):
        """Release the hold. Only an in-place update keeps the fd for the next copy of Quartermaster."""
        if self.session is not None:
            self.session.close()
            self.session = None
        sock, self.sock = self.sock, None
        if sock is None:
            return
        try:
            sock.send(b"awake\t0", FLAGS)
        except OSError:
            pass
        if preserve:
            fd = sock.detach()
            self.environ[ENV] = str(fd)
        else:
            fd = sock.fileno()
            sock.close()
            if self.environ.get(ENV) == str(fd):
                self.environ.pop(ENV, None)
        self.sent = None


@contextmanager
def across_exec(environ=None):
    """Let only the explicit self-update exec inherit the socket; a failed exec restores close-on-exec."""
    sock = inherited(os.environ if environ is None else environ)
    before = None
    if sock is not None:
        try:
            before = sock.get_inheritable()
            sock.set_inheritable(True)
        except OSError:
            sock.detach()
            sock = None
    try:
        yield
    finally:
        if sock is not None:
            try:
                sock.set_inheritable(before)
            finally:
                sock.detach()
