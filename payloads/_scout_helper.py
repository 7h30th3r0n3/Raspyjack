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
import signal
import stat
import subprocess
import sys
import time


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


SYNC2W_DIR = Path(__file__).resolve().parents[1] / "EXTENSIONS" / "scout_sync2w"
SYNC2W_PTY = Path("/run/ttySCOUT0")
SYNC2W_PID_FILE = Path("/run/scout_sync2w.pid")
SYNC2W_LOG_FILE = Path("/run/scout_sync2w.log")
C5_RECON_PAYLOAD = os.path.join("reconnaissance", "c5_dualband_recon.py")

# Track bridge Popen handles spawned by this process so they are always reaped
# without ResourceWarning or lingering zombie children.
_ACTIVE_PROCS = {}


@dataclass(frozen=True)
class Sync2wStatus:
    state: str
    script_present: bool = False
    c_binary_present: bool = False
    pty_present: bool = False
    bridge_pid: int | None = None
    rfu_conflict: bool = False
    spidev01_conflict: bool = False
    detail: str = ""
    pty_path: str = ""


def _reap_tracked_procs():
    for tracked_pid in list(_ACTIVE_PROCS):
        proc = _ACTIVE_PROCS.get(tracked_pid)
        if proc is None:
            continue
        try:
            if proc.poll() is not None:
                _ACTIVE_PROCS.pop(tracked_pid, None)
        except OSError:
            _ACTIVE_PROCS.pop(tracked_pid, None)


def _try_reap_pid(pid, timeout=0.0):
    proc = _ACTIVE_PROCS.get(pid)
    if proc is not None:
        try:
            if timeout > 0.0:
                proc.wait(timeout=timeout)
            else:
                if proc.poll() is None:
                    return False
            _ACTIVE_PROCS.pop(pid, None)
            return True
        except subprocess.TimeoutExpired:
            return False
        except OSError:
            _ACTIVE_PROCS.pop(pid, None)
            return True
    try:
        reaped_pid, _ = os.waitpid(pid, os.WNOHANG)
        return reaped_pid == pid
    except ChildProcessError:
        return False
    except OSError:
        return False


def _is_char_device(path):
    try:
        return stat.S_ISCHR(os.stat(path).st_mode)
    except OSError:
        return False


def _unlink_stale_pty_symlink(pty):
    """Remove a stale PTY symlink safely; never unlink a real non-symlink device."""
    try:
        if pty.is_symlink():
            pty.unlink()
            return True
    except OSError:
        return False
    return True


def _pid_is_zombie(pid, proc_root):
    try:
        raw = (proc_root / str(pid) / "stat").read_text(encoding="ascii", errors="replace")
    except OSError:
        return False
    rparen = raw.rfind(")")
    if rparen < 0:
        return False
    tail = raw[rparen + 1:].lstrip()
    return bool(tail) and tail[0] == "Z"


def _proc_cmdline_is_sync2w(pid, proc_root):
    if pid <= 1 or pid == os.getpid() or _pid_is_zombie(pid, proc_root):
        return False
    try:
        raw = (proc_root / str(pid) / "cmdline").read_bytes()
    except OSError:
        return False
    if not raw:
        return False
    argv = [part.decode("utf-8", errors="replace") for part in raw.split(b"\x00") if part]
    if not argv:
        return False
    exe_name = os.path.basename(argv[0])
    if exe_name == "sync2w_fast":
        return True
    if exe_name.startswith("python"):
        return any(os.path.basename(arg) == "scout_sync2w.py" for arg in argv[1:])
    return False


def _find_sync2w_pid(pid_file, proc_root):
    try:
        raw_pid = pid_file.read_text(encoding="ascii", errors="replace").strip()
        if raw_pid.isdigit():
            pid = int(raw_pid)
            if 1 < pid <= 4194304 and _proc_cmdline_is_sync2w(pid, proc_root):
                return pid
    except OSError:
        pass
    try:
        entries = os.listdir(proc_root)
    except OSError:
        return None
    for name in entries:
        if not name.isdigit():
            continue
        pid = int(name)
        if _proc_cmdline_is_sync2w(pid, proc_root):
            return pid
    return None


def _spidev01_target_matches(target):
    cleaned = target[:-10] if target.endswith(" (deleted)") else target
    return cleaned == "/dev/spidev0.1"


def _scan_spidev01_conflict(proc_root):
    """Read-only /proc/<pid>/fd scan for /dev/spidev0.1 holders (ignores spidev0.0 LCD)."""
    try:
        entries = os.listdir(proc_root)
    except OSError:
        return False
    self_pid = os.getpid()
    for name in entries:
        if not name.isdigit():
            continue
        pid = int(name)
        if pid == self_pid:
            continue
        fd_dir = proc_root / name / "fd"
        try:
            fd_names = os.listdir(fd_dir)
        except OSError:
            continue
        for fd_name in fd_names:
            try:
                target = os.readlink(fd_dir / fd_name)
            except OSError:
                continue
            if _spidev01_target_matches(target):
                return True
    return False


def _scan_rfu_conflict(dev_root):
    """Read-only check for active /dev/ttyRFU* device nodes."""
    try:
        entries = os.listdir(dev_root)
    except OSError:
        return False
    return any(name.startswith("ttyRFU") for name in entries)


def has_c5_recon_payload(payloads_root=None):
    root = Path(payloads_root) if payloads_root is not None else Path(__file__).resolve().parent
    return (root / C5_RECON_PAYLOAD).is_file()


def inspect_sync2w(display, *, sync2w_dir=None, pty_path=None, pid_file=None,
                   proc_root=None, dev_root=None):
    """Read-only SYNC-2W v4 readiness inspection. Never opens serial, GPIO, SPI, or sysfs writes."""
    if display != CARDPUTER:
        return Sync2wStatus("unsupported")
    if not sys.platform.startswith("linux"):
        return Sync2wStatus("unavailable")

    _reap_tracked_procs()

    base = Path(sync2w_dir) if sync2w_dir is not None else SYNC2W_DIR
    pty = Path(pty_path) if pty_path is not None else SYNC2W_PTY
    pidf = Path(pid_file) if pid_file is not None else SYNC2W_PID_FILE
    proc = Path(proc_root) if proc_root is not None else Path("/proc")
    dev = Path(dev_root) if dev_root is not None else Path("/dev")

    script = base / "scout_sync2w.py"
    c_bin = base / "sync2w_fast"
    try:
        script_present = script.is_file() and not script.is_symlink()
    except OSError:
        script_present = False
    try:
        c_binary_present = c_bin.is_file() and not c_bin.is_symlink() and os.access(c_bin, os.X_OK)
    except OSError:
        c_binary_present = False

    pty_present = _is_char_device(pty)
    bridge_pid = _find_sync2w_pid(pidf, proc)
    rfu_conflict = _scan_rfu_conflict(dev)
    spidev01_conflict = _scan_spidev01_conflict(proc)
    pty_str = str(pty)

    if pty_present and bridge_pid is not None:
        return Sync2wStatus(
            "active",
            script_present=script_present,
            c_binary_present=c_binary_present,
            pty_present=True,
            bridge_pid=bridge_pid,
            rfu_conflict=rfu_conflict,
            spidev01_conflict=spidev01_conflict,
            detail=f"PTY ready ({pty_str})",
            pty_path=pty_str,
        )
    if bridge_pid is not None:
        return Sync2wStatus(
            "unavailable",
            script_present=script_present,
            c_binary_present=c_binary_present,
            pty_present=False,
            bridge_pid=bridge_pid,
            rfu_conflict=rfu_conflict,
            spidev01_conflict=spidev01_conflict,
            detail="SYNC-2W starting or stale",
            pty_path=pty_str,
        )
    if not script_present:
        return Sync2wStatus(
            "missing",
            script_present=False,
            c_binary_present=c_binary_present,
            pty_present=pty_present,
            bridge_pid=None,
            rfu_conflict=rfu_conflict,
            spidev01_conflict=spidev01_conflict,
            detail="scout_sync2w.py missing",
            pty_path=pty_str,
        )
    if spidev01_conflict:
        return Sync2wStatus(
            "busy",
            script_present=True,
            c_binary_present=c_binary_present,
            pty_present=pty_present,
            bridge_pid=None,
            rfu_conflict=rfu_conflict,
            spidev01_conflict=True,
            detail="spidev0.1 busy (RF HAT)",
            pty_path=pty_str,
        )
    if rfu_conflict:
        return Sync2wStatus(
            "busy",
            script_present=True,
            c_binary_present=c_binary_present,
            pty_present=pty_present,
            bridge_pid=None,
            rfu_conflict=True,
            spidev01_conflict=False,
            detail="ttyRFU0 present (rpi-fw-uart)",
            pty_path=pty_str,
        )
    return Sync2wStatus(
        "ready",
        script_present=True,
        c_binary_present=c_binary_present,
        pty_present=pty_present,
        bridge_pid=None,
        rfu_conflict=False,
        spidev01_conflict=False,
        detail="C accel" if c_binary_present else "Python mmap",
        pty_path=pty_str,
    )


def sync2w_summary(s2w):
    """One-line native-screen summary without live-radio claim words."""
    if s2w.state == "active":
        pty_label = s2w.pty_path or str(SYNC2W_PTY)
        return f"SYNC-2W: active ({pty_label})"
    if s2w.state == "ready":
        mode = "C" if s2w.c_binary_present else "Py"
        return f"SYNC-2W: ready ({mode})"
    if s2w.state == "busy":
        reason = "spidev0.1" if s2w.spidev01_conflict else "ttyRFU0"
        return f"SYNC-2W: busy ({reason})"
    if s2w.state == "missing":
        return "SYNC-2W: not installed"
    if s2w.state == "unsupported":
        return "SYNC-2W: CardputerZero only"
    return "SYNC-2W: unavailable"


def build_sync2w_command(*, sync2w_dir=None, pty_path=None, python_bin=None, unload_rfu=False):
    """Build hardened SYNC-2W v4 bridge invocation with CM0 + ext_5v_out + BCM23 safety locks."""
    base = Path(sync2w_dir) if sync2w_dir is not None else SYNC2W_DIR
    script = base / "scout_sync2w.py"
    if not script.is_file() or script.is_symlink():
        raise RuntimeError("scout_sync2w.py not found")
    pty = Path(pty_path) if pty_path is not None else SYNC2W_PTY
    cmd = [
        str(python_bin or PYTHON),
        "-B",
        str(script),
        "--backend", "auto",
        "--pty", str(pty),
        "--require-cm0",
        "--enforce-ext-usb-zero",
        "--power-on-ext-5v",
    ]
    if unload_rfu:
        cmd.append("--unload-rfu")
    return cmd


def _write_pid_atomic(pid_file, pid):
    tmp_path = pid_file.with_name(pid_file.name + ".tmp")
    tmp_path.write_text(f"{pid}\n", encoding="ascii")
    os.chmod(tmp_path, 0o644)
    os.replace(tmp_path, pid_file)


def _remove_pid_if_matches(pid_file, expected_pid=None):
    try:
        if expected_pid is not None:
            raw = pid_file.read_text(encoding="ascii", errors="replace").strip()
            if raw != str(expected_pid):
                return
        pid_file.unlink()
    except OSError:
        pass


def _start_sync2w_bridge_owned(display, *, sync2w_dir=None, pty_path=None, pid_file=None,
                               log_file=None, timeout=5.0, poll_interval=0.1,
                               proc_root=None, dev_root=None, python_bin=None, unload_rfu=False):
    """Internal helper returning (ok, started_by_us, message) to avoid TOCTOU ownership bugs."""
    if display != CARDPUTER:
        return False, False, "Scout Cap needs\nCardputerZero."

    _reap_tracked_procs()

    base = Path(sync2w_dir) if sync2w_dir is not None else SYNC2W_DIR
    pty = Path(pty_path) if pty_path is not None else SYNC2W_PTY
    pidf = Path(pid_file) if pid_file is not None else SYNC2W_PID_FILE
    logf = Path(log_file) if log_file is not None else SYNC2W_LOG_FILE

    s2w = inspect_sync2w(
        display,
        sync2w_dir=base,
        pty_path=pty,
        pid_file=pidf,
        proc_root=proc_root,
        dev_root=dev_root,
    )
    if s2w.state == "active":
        return True, False, f"SYNC-2W active\n{pty}"
    if s2w.state != "ready":
        return False, False, s2w.detail or "SYNC-2W unavailable"

    # Clear any stale symlink left by a crashed bridge so a recycled /dev/pts/N
    # cannot falsely trigger immediate _is_char_device(pty) readiness before handshake.
    if pty.is_symlink():
        if not _unlink_stale_pty_symlink(pty):
            return False, False, "Cannot clear stale\nSYNC-2W PTY link"
    elif pty.exists():
        return False, False, "PTY path exists\n(not a symlink)"

    try:
        cmd = build_sync2w_command(
            sync2w_dir=base,
            pty_path=pty,
            python_bin=python_bin,
            unload_rfu=unload_rfu,
        )
    except RuntimeError as exc:
        return False, False, str(exc)

    log_handle = None
    try:
        try:
            logf.parent.mkdir(parents=True, exist_ok=True)
            log_handle = open(logf, "ab", buffering=0)
        except OSError:
            log_handle = None
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=log_handle if log_handle is not None else subprocess.DEVNULL,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            close_fds=True,
            cwd=str(base),
            env={
                "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
                "LANG": "C.UTF-8",
                "HOME": os.environ.get("HOME", "/root"),
            },
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, False, f"SYNC-2W launch error\n{type(exc).__name__}"
    finally:
        if log_handle is not None:
            log_handle.close()

    _ACTIVE_PROCS[proc.pid] = proc
    try:
        pidf.parent.mkdir(parents=True, exist_ok=True)
        _write_pid_atomic(pidf, proc.pid)
    except OSError:
        pass

    deadline = time.monotonic() + max(0.1, float(timeout))
    step = max(0.01, float(poll_interval))
    while time.monotonic() < deadline:
        rc = proc.poll()
        if rc is not None:
            _ACTIVE_PROCS.pop(proc.pid, None)
            _remove_pid_if_matches(pidf, proc.pid)
            _unlink_stale_pty_symlink(pty)
            return False, False, f"SYNC-2W exited ({rc})\nCheck scout_sync2w.log"
        if _is_char_device(pty):
            return True, True, f"SYNC-2W active\n{pty}"
        time.sleep(step)

    try:
        proc.terminate()
        proc.wait(timeout=1.5)
    except (OSError, subprocess.SubprocessError):
        try:
            proc.kill()
            proc.wait(timeout=1.0)
        except (OSError, subprocess.SubprocessError):
            pass
    _ACTIVE_PROCS.pop(proc.pid, None)
    _remove_pid_if_matches(pidf, proc.pid)
    _unlink_stale_pty_symlink(pty)
    return False, False, "SYNC-2W start timeout\nCheck Scout Cap power"


def start_sync2w_bridge(display, *, sync2w_dir=None, pty_path=None, pid_file=None,
                        log_file=None, timeout=5.0, poll_interval=0.1,
                        proc_root=None, dev_root=None, python_bin=None, unload_rfu=False):
    """Start the cable-free SYNC-2W v4 /run/ttySCOUT0 bridge with fail-closed pre-flight guards."""
    ok, _started, msg = _start_sync2w_bridge_owned(
        display,
        sync2w_dir=sync2w_dir,
        pty_path=pty_path,
        pid_file=pid_file,
        log_file=log_file,
        timeout=timeout,
        poll_interval=poll_interval,
        proc_root=proc_root,
        dev_root=dev_root,
        python_bin=python_bin,
        unload_rfu=unload_rfu,
    )
    return ok, msg


def stop_sync2w_bridge(*, pty_path=None, pid_file=None, proc_root=None,
                       timeout=3.0, poll_interval=0.1):
    """Stop SYNC-2W v4 cleanly via SIGTERM (EXIT_TO_UART). Never writes 0 to ext_5v_out."""
    _reap_tracked_procs()
    pty = Path(pty_path) if pty_path is not None else SYNC2W_PTY
    pidf = Path(pid_file) if pid_file is not None else SYNC2W_PID_FILE
    proc = Path(proc_root) if proc_root is not None else Path("/proc")

    pid = _find_sync2w_pid(pidf, proc)
    if pid is None:
        _remove_pid_if_matches(pidf)
        if pty.is_symlink() and not _is_char_device(pty):
            _unlink_stale_pty_symlink(pty)
        return True, "SYNC-2W not running"

    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        _try_reap_pid(pid)
        _remove_pid_if_matches(pidf, pid)
        return True, "SYNC-2W stopped"
    except OSError:
        return False, "Cannot stop SYNC-2W"

    deadline = time.monotonic() + max(0.1, float(timeout))
    step = max(0.01, float(poll_interval))
    exited = False
    while time.monotonic() < deadline:
        if _try_reap_pid(pid):
            exited = True
            break
        if not _proc_cmdline_is_sync2w(pid, proc):
            _try_reap_pid(pid, timeout=min(0.2, step))
            exited = True
            break
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            _try_reap_pid(pid)
            exited = True
            break
        except OSError:
            pass
        time.sleep(step)

    if not exited and _proc_cmdline_is_sync2w(pid, proc):
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
        _try_reap_pid(pid, timeout=0.5)

    _ACTIVE_PROCS.pop(pid, None)
    _remove_pid_if_matches(pidf, pid)
    if pty.is_symlink() and not _is_char_device(pty):
        _unlink_stale_pty_symlink(pty)
    return True, "SYNC-2W stopped"


class Sync2wBridgeLease:
    """RAII ownership lease for the cable-free SYNC-2W v4 /run/ttySCOUT0 bridge.

    Single source of truth shared by UI menus (show_scout_cap) and payloads
    (c5_dualband_recon):
      - Borrows an already active bridge (owned=False) without stopping it on exit.
      - Starts a ready bridge (owned=True) and stops it idempotently on exit.
      - Fails closed on busy/missing/unsupported/unavailable with structured detail.
    """

    def __init__(self, display, *, sync2w_dir=None, pty_path=None, pid_file=None,
                 log_file=None, timeout=5.0, poll_interval=0.1,
                 proc_root=None, dev_root=None, python_bin=None, unload_rfu=False,
                 stop_timeout=3.0, inspect_fn=None, start_fn=None, stop_fn=None):
        self.display = display
        self.sync2w_dir = sync2w_dir
        self.pty_path_arg = pty_path
        self.pid_file = pid_file
        self.log_file = log_file
        self.timeout = timeout
        self.poll_interval = poll_interval
        self.proc_root = proc_root
        self.dev_root = dev_root
        self.python_bin = python_bin
        self.unload_rfu = unload_rfu
        self.stop_timeout = stop_timeout
        self._inspect_fn = inspect_fn
        self._start_fn = start_fn
        self._stop_fn = stop_fn
        self.active = False
        self.owned = False
        self.state = "unavailable"
        self.detail = ""
        self.pty_path = str(Path(pty_path) if pty_path is not None else SYNC2W_PTY)
        self.status = None
        self._entered = False

    def __enter__(self):
        if self._entered:
            raise RuntimeError("Sync2wBridgeLease cannot be entered twice")
        self._entered = True
        inspector = self._inspect_fn if callable(self._inspect_fn) else inspect_sync2w
        s2w = inspector(
            self.display,
            sync2w_dir=self.sync2w_dir,
            pty_path=self.pty_path_arg,
            pid_file=self.pid_file,
            proc_root=self.proc_root,
            dev_root=self.dev_root,
        )
        self.status = s2w
        self.state = s2w.state
        self.detail = s2w.detail
        if s2w.pty_path:
            self.pty_path = s2w.pty_path
        if s2w.state == "active":
            self.active = True
            self.owned = False
            return self
        if s2w.state != "ready":
            self.active = False
            self.owned = False
            if not self.detail:
                self.detail = sync2w_summary(s2w)
            return self

        if callable(self._start_fn):
            res = self._start_fn(
                self.display,
                sync2w_dir=self.sync2w_dir,
                pty_path=self.pty_path_arg,
                pid_file=self.pid_file,
                log_file=self.log_file,
                timeout=self.timeout,
                poll_interval=self.poll_interval,
                proc_root=self.proc_root,
                dev_root=self.dev_root,
                python_bin=self.python_bin,
                unload_rfu=self.unload_rfu,
            )
            if isinstance(res, tuple) and len(res) == 3:
                ok, started_new, msg = res
            else:
                ok, msg = res
                started_new = bool(ok)
        else:
            ok, started_new, msg = _start_sync2w_bridge_owned(
                self.display,
                sync2w_dir=self.sync2w_dir,
                pty_path=self.pty_path_arg,
                pid_file=self.pid_file,
                log_file=self.log_file,
                timeout=self.timeout,
                poll_interval=self.poll_interval,
                proc_root=self.proc_root,
                dev_root=self.dev_root,
                python_bin=self.python_bin,
                unload_rfu=self.unload_rfu,
            )
        self.active = bool(ok)
        self.owned = bool(ok and started_new)
        self.state = "active" if ok else "unavailable"
        self.detail = msg
        return self

    def release(self):
        """Idempotently stop the bridge if and only if this lease started it."""
        if not self.owned:
            return True, "SYNC-2W borrowed or inactive"
        self.owned = False
        self.active = False
        stopper = self._stop_fn if callable(self._stop_fn) else stop_sync2w_bridge
        return stopper(
            pty_path=self.pty_path_arg,
            pid_file=self.pid_file,
            proc_root=self.proc_root,
            timeout=self.stop_timeout,
            poll_interval=self.poll_interval,
        )

    def __exit__(self, exc_type, exc, tb):
        self.release()
        return False


def sync2w_bridge_lease(display, **kwargs):
    """Return a RAII Sync2wBridgeLease context manager for SYNC-2W v4 ownership."""
    return Sync2wBridgeLease(display, **kwargs)
