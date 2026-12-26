"""Explicit, reversible Scout Cap GPIO setup for the reviewed CardputerZero image.

Run with sudo. The default --check is read-only. --enable configures subsequent
boots; --disable restores the exact saved configuration if owned files have not
changed. Neither action reboots, opens a UART, changes power or applies a live
overlay. Close Quartermaster and recording applications before either action.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import ctypes
from dataclasses import dataclass
import json
import os
from pathlib import Path
import stat
import uuid

if __package__:
    from . import scout_gpio_trial as trial
else:
    import scout_gpio_trial as trial


TOOL = "quartermaster-scout-gpio-setup-v1"
RESERVATION_SHA = "4619cca6932fd896d1beef567b1bd893b323227c8e7982e7c48498d8b86598f8"
MARKER = {"schema": 1, "profile": "cm0-rpi-fw-uart-38400-v1",
          "firmware": "1.3.2-scout-gpio-exp.3", "baudrate": 38400}
TERMINAL = {"disabled", "rolled-back"}
STATES = TERMINAL | {"enabling", "enabled", "disabling", "recovery-required"}
RECEIPT_KEYS = {"schema", "tool", "transaction", "state", "original_config_sha256",
                "enabled_config_sha256", "config_mode", "overlay_sha256", "marker_sha256"}
require, sha, lexists = trial.require, trial.sha, trial.lexists
SetupError = trial.TrialError


@dataclass(frozen=True)
class Paths(trial.HostPaths):
    @property
    def config(self):
        return self.boot / "config.txt"

    @property
    def overlay(self):
        return self.boot / "overlays" / trial.OVERLAY_NAME

    @property
    def marker(self):
        return self.at("/etc/quartermaster/scout-gpio.json")

    @property
    def state(self):
        return self.at("/var/lib/quartermaster/scout-gpio-setup")


def encoded(value):
    return (json.dumps(value, indent=2, sort_keys=True) + "\n").encode()


def _permissions(info, *, uid, mode=None):
    require(info.st_uid == uid and not info.st_mode & 0o022,
            "Path must be root-owned and not writable by group or others")
    if mode is not None:
        require(stat.S_IMODE(info.st_mode) == mode, f"Expected permissions {mode:04o}")


def secure(paths, path, *, directory=False, mode=None, missing=False):
    """Check each existing ancestor without following links; tests use a fake root."""
    root = paths.root.absolute()
    require(path.is_absolute() and ".." not in path.parts and path.is_relative_to(root),
            "Path is outside the managed filesystem")
    chain = [root]
    for component in path.relative_to(root).parts:
        chain.append(chain[-1] / component)
    for current in chain:
        try:
            info = current.lstat()
        except FileNotFoundError:
            require(missing, f"Required path is absent: {current}")
            return
        require(not stat.S_ISLNK(info.st_mode), f"Symbolic-link path refused: {current}")
        is_directory = current != path or directory
        require(stat.S_ISDIR(info.st_mode) if is_directory else stat.S_ISREG(info.st_mode),
                f"Unexpected path type: {current}")
        if not is_directory:
            require(info.st_nlink == 1, f"Hard-linked file refused: {current}")
        if os.name != "nt":
            _permissions(info, uid=os.geteuid(), mode=mode if current == path else None)


def read(paths, path, *, mode=None):
    secure(paths, path, mode=mode)
    before = path.stat()
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    with os.fdopen(os.open(path, flags), "rb") as stream:
        data = stream.read()
        after = os.fstat(stream.fileno())
    identity = lambda info: (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
    require(identity(before) == identity(after) == identity(path.stat()),
            f"File changed while reading: {path}")
    return data


def _mkdir(paths, directory, mode):
    secure(paths, directory, directory=True, missing=True)
    if not lexists(directory):
        directory.mkdir(mode=mode)
        if os.name != "nt":
            os.chmod(directory, mode)
        trial.sync_directory(directory.parent)
    secure(paths, directory, directory=True, mode=mode)


def check_idle(paths):
    trial.check_idle(paths)
    for process in paths.at("/proc").iterdir():
        if not process.name.isdecimal() or int(process.name) == os.getpid():
            continue
        try:
            args = (process / "cmdline").read_bytes().split(b"\0")
        except (FileNotFoundError, ProcessLookupError):
            continue
        except PermissionError as exc:
            raise SetupError("Cannot inspect every process; use sudo") from exc
        require(not any(arg.replace(b"\\", b"/").rsplit(b"/", 1)[-1] == b"launch_flow_preview.py"
                        for arg in args), "Quartermaster Scout test is active; close it first")
    port = paths.at("/dev/ttyRFU0")
    if not lexists(port):
        return
    device = port.stat()
    require(stat.S_ISCHR(device.st_mode), "Unexpected firmware UART device")
    for process in paths.at("/proc").iterdir():
        if not process.name.isdecimal():
            continue
        try:
            descriptors = list((process / "fd").iterdir())
        except (FileNotFoundError, ProcessLookupError):
            continue
        except PermissionError as exc:
            raise SetupError("Cannot inspect serial ownership; use sudo") from exc
        for descriptor in descriptors:
            try:
                info = descriptor.stat()
            except (FileNotFoundError, ProcessLookupError):
                continue
            except PermissionError as exc:
                raise SetupError("Cannot inspect every serial descriptor") from exc
            require(not (stat.S_ISCHR(info.st_mode) and info.st_rdev == device.st_rdev),
                    "Scout serial port is in use; close its application first")


def host(paths, *, normal=False):
    require(paths.at("/proc/device-tree/model").read_bytes().rstrip(b"\0") == trial.EXPECTED_MODEL,
            "This setup supports only the reviewed CardputerZero CM0 image")
    require(paths.at("/sys/class/leds/ext_usb_gpio_fun/brightness").is_file(),
            "CardputerZero top-port control is absent")
    require(paths.at("/proc/sys/kernel/osrelease").read_text().strip() == trial.EXPECTED_KERNEL,
            "Kernel is outside the reviewed Scout GPIO profile")
    if normal:
        require(not lexists(paths.at("/dev/ttyRFU0")),
                "Boot the normal image before enabling persistent Scout GPIO setup")
    check_idle(paths)
    for target in (paths.boot / "autoboot.txt", paths.boot / "tryboot.txt"):
        require(not lexists(target), "Existing boot trial must be removed by its owner first: " + target.name)
    for directory in (paths.boot, paths.boot / "overlays"):
        secure(paths, directory, directory=True)
    for name, expected in (("cardputerzero-v5-overlay.dtbo", trial.EXPECTED_M5),
                           ("rpi-fw-uart.dtbo", trial.EXPECTED_FW_UART)):
        require(sha(read(paths, paths.boot / "overlays" / name)) == expected,
                "Installed overlay differs from the reviewed image: " + name)
    secure(paths, paths.marker.parent, directory=True, mode=0o755, missing=True)
    secure(paths, paths.state, directory=True, mode=0o700, missing=True)


def _source(paths, folder):
    raw = read(paths, folder / "manifest.json")
    try:
        manifest = trial.validate_manifest(json.loads(raw, object_pairs_hook=trial.unique_object))
    except (ValueError, UnicodeDecodeError) as exc:
        raise SetupError("Invalid Scout setup manifest") from exc
    require(manifest["reservation_overlay_sha256"] == RESERVATION_SHA,
            "Reservation overlay is outside the reviewed profile")
    overlay = read(paths, folder / trial.OVERLAY_NAME)
    require(sha(overlay) == RESERVATION_SHA and len(overlay) >= 40 and overlay[:4] == b"\xd0\x0d\xfe\xed",
            "Reservation overlay does not match the reviewed manifest")
    return overlay


def fresh_inputs(paths, folder):
    host(paths, normal=True)
    require(not lexists(paths.overlay) and not lexists(paths.marker),
            "Existing Scout files have no inactive setup ownership; no files changed")
    original = read(paths, paths.config)
    trial.validate_config(original)
    return original, _source(paths, folder), stat.S_IMODE(paths.config.stat().st_mode)


def _temporary(paths, path, data, mode):
    secure(paths, path.parent, directory=True)
    temporary = path.with_name("." + path.name + "." + uuid.uuid4().hex + ".pending")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    identity = None
    try:
        with os.fdopen(os.open(temporary, flags, mode), "wb") as stream:
            info = os.fstat(stream.fileno())
            identity = (info.st_dev, info.st_ino)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if os.name != "nt":
            os.chmod(temporary, mode)
        require(read(paths, temporary) == data, "Temporary file verification failed")
        return temporary
    except BaseException:
        if identity is not None and lexists(temporary):
            info = temporary.lstat()
            if stat.S_ISREG(info.st_mode) and (info.st_dev, info.st_ino) == identity:
                temporary.unlink()
        raise


def publish(paths, path, data, mode, created=lambda: None):
    secure(paths, path, missing=True)
    require(not lexists(path), f"Refusing to overwrite an existing file: {path}")
    temporary = _temporary(paths, path, data, mode)
    try:
        secure(paths, path, missing=True)
        trial.rename_without_replace(temporary, path)
        created()
        trial.sync_directory(path.parent)
    finally:
        if lexists(temporary):
            require(read(paths, temporary) == data, "Temporary file changed; retained for review")
            temporary.unlink()


def exchange_names(first, second):
    """Linux atomic exchange; no non-atomic or overwriting fallback."""
    require(os.name == "posix", "Atomic exchange requires the reviewed Linux host")
    libc = ctypes.CDLL(None, use_errno=True)
    operation = getattr(libc, "renameat2", None)
    require(operation is not None, "Atomic exchange is unavailable")
    operation.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
    operation.restype = ctypes.c_int
    if operation(-100, os.fsencode(first), -100, os.fsencode(second), 2) != 0:
        code = ctypes.get_errno()
        raise OSError(code, "Atomic exchange refused by filesystem", str(second))


def replace_exact(paths, path, expected, desired, mode, committed=lambda: None):
    """Exchange, then verify the displaced file before discarding any bytes.

    A non-cooperating privileged writer can still race these checks. If either
    side changes, preserve it and refuse further automatic cleanup.
    """
    require(read(paths, path) == expected, f"Owned file changed: {path}")
    temporary = _temporary(paths, path, desired, mode)
    discard = desired
    try:
        require(read(paths, path) == expected, f"Owned file changed before replacement: {path}")
        exchange_names(temporary, path)
        discard = None
        displaced = read(paths, temporary)
        if displaced != expected:
            if read(paths, path) == desired:
                exchange_names(temporary, path)
                discard = desired
            raise SetupError("Concurrent configuration change preserved; review " + str(path))
        committed()
        require(read(paths, path) == desired, "Configuration changed after exchange; old file retained at " + str(temporary))
        trial.sync_directory(path.parent)
        discard = expected
    finally:
        if discard is not None and lexists(temporary):
            require(read(paths, temporary) == discard, "Temporary file changed; retained for review")
            temporary.unlink()
            trial.sync_directory(path.parent)


def remove_exact(paths, path, expected, *, mode=None):
    if not lexists(path):
        return
    require(read(paths, path, mode=mode) == expected, f"Owned file changed; retained: {path}")
    temporary = path.with_name("." + path.name + "." + uuid.uuid4().hex + ".pending")
    trial.rename_without_replace(path, temporary)
    if read(paths, temporary) != expected:
        if not lexists(path):
            trial.rename_without_replace(temporary, path)
        raise SetupError("Concurrent file change preserved; review " + str(path))
    temporary.unlink()
    trial.sync_directory(path.parent)


@contextmanager
def locked(paths):
    for directory, mode in ((paths.state_root, 0o755), (paths.state, 0o700)):
        if lexists(directory):
            secure(paths, directory, directory=True, mode=0o700 if directory == paths.state else None)
        else:
            _mkdir(paths, directory, mode)
    path = paths.state / "lock"
    if not lexists(path):
        try:
            publish(paths, path, (TOOL + "\n").encode(), 0o600)
        except FileExistsError:
            pass
    require(read(paths, path, mode=0o600) == (TOOL + "\n").encode(), "Foreign setup lock")
    descriptor = os.open(path, os.O_RDWR | getattr(os, "O_NOFOLLOW", 0))
    try:
        if os.name != "nt":
            import fcntl
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise SetupError("Another Scout setup operation is running") from exc
        yield
    finally:
        os.close(descriptor)


def load_receipt(paths):
    secure(paths, paths.state, directory=True, mode=0o700)
    raw = read(paths, paths.state / "receipt.json", mode=0o600)
    try:
        receipt = json.loads(raw, object_pairs_hook=trial.unique_object)
    except (ValueError, UnicodeDecodeError) as exc:
        raise SetupError("Invalid Scout setup receipt") from exc
    require(isinstance(receipt, dict) and set(receipt) == RECEIPT_KEYS,
            "Unrecognized setup receipt fields")
    require(type(receipt["schema"]) is int and receipt["schema"] == 1 and receipt["tool"] == TOOL,
            "Unrecognized setup receipt")
    transaction = receipt["transaction"]
    require(isinstance(transaction, str) and len(transaction) == 32 and all(c in "0123456789abcdef" for c in transaction),
            "Invalid setup transaction")
    require(isinstance(receipt["state"], str) and receipt["state"] in STATES and
            type(receipt["config_mode"]) is int and
            0 <= receipt["config_mode"] <= 0o777 and not receipt["config_mode"] & 0o022,
            "Invalid setup state or configuration permissions")
    original = read(paths, paths.state / ("config.original." + transaction), mode=0o600)
    trial.validate_config(original)
    require(receipt["original_config_sha256"] == sha(original) and
            receipt["enabled_config_sha256"] == sha(original + trial.SUFFIX) and
            receipt["overlay_sha256"] == RESERVATION_SHA and receipt["marker_sha256"] == sha(encoded(MARKER)),
            "Setup backup or receipt does not match the reviewed profile")
    return receipt, original


def write_receipt(paths, receipt):
    target, data = paths.state / "receipt.json", encoded(receipt)
    if lexists(target):
        replace_exact(paths, target, read(paths, target, mode=0o600), data, 0o600)
    else:
        publish(paths, target, data, 0o600)


def owned_files(paths, receipt, original):
    config = read(paths, paths.config)
    require(config in (original, original + trial.SUFFIX), "Boot configuration was edited; no automatic restoration")
    if lexists(paths.marker):
        require(read(paths, paths.marker, mode=0o644) == encoded(MARKER), "Scout marker was edited or is foreign")
    if lexists(paths.overlay):
        require(sha(read(paths, paths.overlay)) == receipt["overlay_sha256"], "Scout overlay was edited or is foreign")
    return config


def _restore(paths, receipt, original):
    host(paths)
    owned_files(paths, receipt, original)
    remove_exact(paths, paths.marker, encoded(MARKER), mode=0o644)
    if read(paths, paths.config) == original + trial.SUFFIX:
        replace_exact(paths, paths.config, original + trial.SUFFIX, original, receipt["config_mode"])
    require(read(paths, paths.config) == original, "Configuration changed during restoration; overlay retained")
    if lexists(paths.overlay):
        overlay = read(paths, paths.overlay)
        require(sha(overlay) == receipt["overlay_sha256"], "Changed overlay retained for review")
        remove_exact(paths, paths.overlay, overlay)
    require(read(paths, paths.config) == original, "Configuration changed during cleanup")


def result(action, *, configured=False, pending=False):
    return {"action": action, "configured_for_next_boot": configured,
            "reboot_required": pending, "reboot_performed": False,
            "serial_opened": False, "power_changed": False, "live_overlay_applied": False}


def unrecorded_state(paths):
    if lexists(paths.state):
        require(set(item.name for item in paths.state.iterdir()) <= {"lock"}, "Foreign or incomplete setup state")
        lock = paths.state / "lock"
        if lexists(lock):
            require(read(paths, lock, mode=0o600) == (TOOL + "\n").encode(), "Foreign setup lock")


def check(paths, folder):
    host(paths)
    _source(paths, folder)
    receipt_file = paths.state / "receipt.json"
    if lexists(receipt_file):
        receipt, original = load_receipt(paths)
        config = owned_files(paths, receipt, original)
        if receipt["state"] == "enabled":
            require(config == original + trial.SUFFIX and lexists(paths.marker) and lexists(paths.overlay),
                    "Enabled setup is incomplete; use --disable to restore its backup")
            return result("check", configured=True, pending=not lexists(paths.at("/dev/ttyRFU0")))
        require(receipt["state"] in TERMINAL, "Interrupted setup; use --disable to restore owned files")
    else:
        unrecorded_state(paths)
    fresh_inputs(paths, folder)
    return result("check")


def enable(paths, folder):
    require(not lexists(paths.at("/etc/quartermaster/scout-companion.json")),
            "Companion approval is present; revoke it before enabling the separate FLOW2 setup")
    check(paths, folder)
    with locked(paths):
        require(not lexists(paths.at("/etc/quartermaster/scout-companion.json")),
                "Companion approval is present; no FLOW2 setup changes made")
        current = check(paths, folder)
        if current["configured_for_next_boot"]:
            return result("already-enabled", configured=True, pending=current["reboot_required"])
        original, overlay, mode = fresh_inputs(paths, folder)
        if lexists(paths.state / "receipt.json"):
            prior, _ = load_receipt(paths)
            archive = paths.state / ("receipt." + prior["transaction"] + ".json")
            if not lexists(archive):
                publish(paths, archive, encoded(prior), 0o600)
            else:
                require(read(paths, archive, mode=0o600) == encoded(prior), "Archived receipt differs")
        transaction = uuid.uuid4().hex
        receipt = {"schema": 1, "tool": TOOL, "transaction": transaction, "state": "enabling",
                   "original_config_sha256": sha(original), "enabled_config_sha256": sha(original + trial.SUFFIX),
                   "config_mode": mode, "overlay_sha256": sha(overlay), "marker_sha256": sha(encoded(MARKER))}
        backup = paths.state / ("config.original." + transaction)
        backup_created = False

        def record_backup():
            nonlocal backup_created
            backup_created = True

        try:
            publish(paths, backup, original, 0o600, record_backup)
            write_receipt(paths, receipt)  # Durable ownership intent precedes any boot change.
        except BaseException:
            receipt_path = paths.state / "receipt.json"
            # A failed directory sync can happen after a successful rename. Keep
            # that valid receipt and its backup so --disable can finish recovery.
            if lexists(receipt_path) and read(paths, receipt_path, mode=0o600) == encoded(receipt):
                pass
            elif backup_created:
                remove_exact(paths, backup, original, mode=0o600)
            raise
        try:
            host(paths, normal=True)
            require(read(paths, paths.config) == original, "Boot configuration changed before setup")
            publish(paths, paths.overlay, overlay, 0o644)
            host(paths, normal=True)
            replace_exact(paths, paths.config, original, original + trial.SUFFIX, mode)
            _mkdir(paths, paths.marker.parent, 0o755)
            host(paths, normal=True)
            require(read(paths, paths.config) == original + trial.SUFFIX and read(paths, paths.overlay) == overlay,
                    "Scout boot files changed during setup")
            publish(paths, paths.marker, encoded(MARKER), 0o644)
            owned_files(paths, receipt, original)
            receipt["state"] = "enabled"
            write_receipt(paths, receipt)
        except BaseException as error:
            try:
                _restore(paths, receipt, original)
                receipt["state"] = "rolled-back"
            except (SetupError, OSError) as cleanup:
                receipt["state"] = "recovery-required"
                try:
                    write_receipt(paths, receipt)
                except (SetupError, OSError):
                    pass
                raise SetupError("Setup stopped; changed files and backup retained for review: " + str(cleanup)) from error
            try:
                write_receipt(paths, receipt)
            except (SetupError, OSError):
                pass
            raise
        return result("enabled", configured=True, pending=True)


def disable(paths):
    host(paths)
    if not lexists(paths.state / "receipt.json"):
        unrecorded_state(paths)
        require(not lexists(paths.marker) and not lexists(paths.overlay), "Scout files have no owned recovery receipt")
        trial.validate_config(read(paths, paths.config))
        return result("already-disabled")
    with locked(paths):
        receipt, original = load_receipt(paths)
        owned_files(paths, receipt, original)  # Check all targets before changing any.
        receipt["state"] = "disabling"
        write_receipt(paths, receipt)
        _restore(paths, receipt, original)
        receipt["state"] = "disabled"
        write_receipt(paths, receipt)
        return result("disabled", pending=lexists(paths.at("/dev/ttyRFU0")))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--check", action="store_true", help="Read-only validation (default)")
    group.add_argument("--enable", action="store_true", help="Enable for subsequent boots; requires a normal boot")
    group.add_argument("--disable", action="store_true", help="Restore exact saved boot configuration")
    args = parser.parse_args(argv)
    try:
        trial.require_root()
        paths = Paths()
        folder = Path(__file__).resolve().parent / "scout_gpio_trial"
        value = disable(paths) if args.disable else enable(paths, folder) if args.enable else check(paths, folder)
    except (SetupError, OSError) as exc:
        parser.exit(1, f"FAIL: {exc}\n")
    print(json.dumps(value, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
