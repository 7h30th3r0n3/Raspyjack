"""Stage/remove an audited, one-time CardputerZero tryboot candidate.

Default --check is read-only. --stage only creates a new overlay and tryboot.txt.
Source-only diagnostic utility for the documented CM0/kernel/overlay profile.
This program never modifies config.txt, reboots, opens a UART, or applies a live
overlay. Physical boot and communication acceptance are separate operations.
"""
from __future__ import annotations

import argparse
import ctypes
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import uuid


EXPECTED_KERNEL = "6.18.39+rpt-rpi-v8"
CONFIG_PROFILE = ('splash_screen=CardputerZero_splash_custom.bin',
 'gpu_mem=128',
 'dtparam=i2c_arm=on',
 'dtparam=i2s=on',
 'dtparam=spi=on',
 'dtparam=audio=off',
 'camera_auto_detect=0',
 'display_auto_detect=1',
 'auto_initramfs=1',
 'dtoverlay=vc4-kms-v3d,cma-64',
 'max_framebuffers=2',
 'disable_fw_kms_setup=1',
 'arm_64bit=1',
 'disable_overscan=1',
 'arm_boost=1',
 'dtoverlay=imx219',
 '[cm4]',
 'otg_mode=1',
 '[cm5]',
 'dtoverlay=dwc2,dr_mode=host',
 '[all]',
 'enable_uart=1',
 'dtoverlay=dwc2',
 'dtoverlay=cardputerzero-v5-overlay',
 'dtoverlay=bq27220_v5',
 'dtoverlay=bmi270_bmm150_overlay',
 'dtoverlay=gpio-ir,gpio_pin=13,gpio_pull=up',
 'dtoverlay=gpio-ir-tx,gpio_pin=12')
EXPECTED_CONFIG = hashlib.sha256(("\n".join(CONFIG_PROFILE) + "\n").encode()).hexdigest()
EXPECTED_M5 = "61dedd36f484f235d59a38cea1c308a2ddb43aecac5c73935ed7afd234620dfa"
EXPECTED_FW_UART = "af801b91788b554247dbd02545fcd502a897264b30fd58eaf8144ec5f8203979"
EXPECTED_MODEL = b"Raspberry Pi Compute Module 0 Rev 1.0"
OVERLAY_NAME = "scout-header-reserve.dtbo"
RECEIPT_NAME = "receipt.json"
TOOL_ID = "quartermaster-scout-gpio-trial-v1"
SUFFIX = (b"\n[all]\nisp_use_vpu0=1\ndtoverlay=scout-header-reserve\n"
          b"dtoverlay=rpi-fw-uart,txd0_pin=7,rxd0_pin=22\n")
MANIFEST_KEYS = {"schema", "baseline_config_profile_sha256", "m5_overlay_sha256",
                 "firmware_uart_overlay_sha256", "reservation_overlay_sha256"}
CAPTURE_EXECUTABLES = {"airodump-ng", "dumpcap", "tshark", "tcpdump", "kismet",
                       "dump1090", "dump1090-fa", "readsb", "rtl_adsb"}


class TrialError(RuntimeError):
    pass


@dataclass(frozen=True)
class HostPaths:
    """A different root is used only by imported offline tests, never by CLI."""
    root: Path = Path("/")

    def at(self, absolute: str) -> Path:
        return self.root / absolute.lstrip("/")

    @property
    def boot(self) -> Path:
        return self.at("/boot/firmware")

    @property
    def state_root(self) -> Path:
        return self.at("/var/lib/quartermaster")


def require(condition: bool, message: str) -> None:
    if not condition:
        raise TrialError(message)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def lexists(path: Path) -> bool:
    return os.path.lexists(path)


def reject_symlink_path(path: Path) -> None:
    for part in (path, *path.parents):
        require(not part.is_symlink(), f"Symbolic-link path refused: {part}")


def read_regular(path: Path) -> bytes:
    reject_symlink_path(path)
    require(stat.S_ISREG(path.stat().st_mode), f"Expected regular file: {path}")
    return path.read_bytes()


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def validate_manifest(manifest: dict) -> dict:
    require(isinstance(manifest, dict) and set(manifest) == MANIFEST_KEYS,
            "Manifest keys do not match schema 1")
    require(type(manifest["schema"]) is int and manifest["schema"] == 1, "Unsupported manifest schema")
    for name in MANIFEST_KEYS - {"schema"}:
        require(isinstance(manifest[name], str) and re.fullmatch(r"[0-9a-f]{64}", manifest[name]) is not None,
                f"Invalid SHA-256 in manifest: {name}")
    for name, expected in (("baseline_config_profile_sha256", EXPECTED_CONFIG),
                           ("m5_overlay_sha256", EXPECTED_M5),
                           ("firmware_uart_overlay_sha256", EXPECTED_FW_UART)):
        require(manifest[name] == expected, f"Manifest differs from pinned baseline: {name}")
    return manifest


def read_manifest(path: Path) -> tuple[dict, bytes]:
    data = read_regular(path)
    try:
        value = json.loads(data, object_pairs_hook=unique_object)
    except (ValueError, UnicodeDecodeError) as error:
        raise TrialError("Invalid manifest JSON") from error
    return validate_manifest(value), data


def check_idle(paths: HostPaths) -> None:
    blocked = []
    for process in paths.at("/proc").iterdir():
        if not process.name.isdigit() or int(process.name) == os.getpid():
            continue
        try:
            args = (process / "cmdline").read_bytes().split(b"\0")
        except (FileNotFoundError, ProcessLookupError):
            continue
        except PermissionError as error:
            raise TrialError("Cannot inspect every process; run the check with sudo") from error
        argv = [arg.decode("utf-8", errors="replace") for arg in args if arg]
        if not argv:
            continue
        command = argv[0].replace("\\", "/").rsplit("/", 1)[-1]
        app = any(arg == "quartermaster" or arg.startswith("quartermaster.") or
                  arg.replace("\\", "/").rsplit("/", 1)[-1] in {"quartermaster", "quartermaster.py"} or
                  arg.endswith(("/quartermaster/__main__.py", "/quartermaster/ui/app.py")) for arg in argv)
        if app or command in CAPTURE_EXECUTABLES:
            blocked.append(process.name)
    require(not blocked, "Application/capture processes are active (PIDs " + ", ".join(blocked) + "); close them first")


def check_host(paths: HostPaths) -> None:
    require(paths.at("/proc/device-tree/model").read_bytes().rstrip(b"\0") == EXPECTED_MODEL,
            "Host is not the reviewed Raspberry Pi Compute Module 0")
    require(paths.at("/sys/class/leds/ext_usb_gpio_fun/brightness").is_file(),
            "CardputerZero top-port control is absent")
    require(not lexists(paths.at("/dev/ttyRFU0")), "Firmware UART is already present")
    require(paths.at("/proc/sys/kernel/osrelease").read_text().strip() == EXPECTED_KERNEL,
            "Kernel is outside the tested Scout GPIO profile")
    check_idle(paths)


def validate_config(data: bytes) -> None:
    try:
        active = tuple(line.split("#", 1)[0].strip() for line in data.decode("utf-8").splitlines()
                       if line.split("#", 1)[0].strip())
    except UnicodeDecodeError as error:
        raise TrialError("Boot configuration is not UTF-8") from error
    require(active == CONFIG_PROFILE, "Boot configuration differs from the tested CardputerZero profile")


def check_receipt_location(paths: HostPaths, receipt_dir: Path, *, new: bool) -> None:
    require(receipt_dir.is_absolute(), "Receipt directory must be absolute")
    reject_symlink_path(receipt_dir)
    location = receipt_dir.resolve()
    state_root = paths.state_root.resolve()
    require(location != state_root and location.is_relative_to(state_root),
            "Receipt directory must be a dedicated directory under /var/lib/quartermaster")
    require(receipt_dir.parent.is_dir(), "Create /var/lib/quartermaster as a root-owned directory first")
    if os.name != "nt":
        info = receipt_dir.parent.stat()
        require(info.st_uid == os.geteuid() and info.st_mode & 0o022 == 0,
                "Receipt parent must be owned by the invoking user and not writable by others")
    if new:
        require(not lexists(receipt_dir), "Receipt directory already exists; use a new private directory")
    else:
        require(receipt_dir.is_dir(), "Receipt directory is missing")
        if os.name != "nt":
            info = receipt_dir.stat()
            require(info.st_uid == os.geteuid() and info.st_mode & 0o077 == 0,
                    "Receipt directory must be owned by the invoking user and private (mode 0700)")


def checked_inputs(paths: HostPaths, source_folder: Path, manifest_path: Path, receipt_dir: Path) -> dict:
    check_host(paths)
    check_receipt_location(paths, receipt_dir, new=True)
    reject_symlink_path(paths.boot)
    require(paths.boot.is_dir() and (paths.boot / "overlays").is_dir(), "Boot/overlay directory is missing")
    for target in (paths.boot / "autoboot.txt", paths.boot / "tryboot.txt",
                   paths.boot / "overlays" / OVERLAY_NAME):
        require(not lexists(target), f"Refusing an existing boot trial file: {target}")
    manifest, manifest_bytes = read_manifest(manifest_path)
    config = read_regular(paths.boot / "config.txt")
    validate_config(config)
    active_lines = [line.split(b"#", 1)[0].strip() for line in config.splitlines()]
    require(b"dtparam=audio=off" in active_lines and b"dtparam=audio=on" not in active_lines,
            "Reviewed baseline must already have dtparam=audio=off")
    for name, expected in (("cardputerzero-v5-overlay.dtbo", EXPECTED_M5),
                           ("rpi-fw-uart.dtbo", EXPECTED_FW_UART)):
        require(sha(read_regular(paths.boot / "overlays" / name)) == expected,
                f"Installed overlay differs from the reviewed baseline: {name}")
    overlay = read_regular(source_folder / OVERLAY_NAME)
    require(sha(overlay) == manifest["reservation_overlay_sha256"], "Custom overlay does not match the audited manifest")
    require(len(overlay) >= 40 and overlay[:4] == b"\xd0\x0d\xfe\xed", "Custom overlay is not an FDT image")
    return {"manifest": manifest, "manifest_sha256": sha(manifest_bytes),
            "config": config, "overlay": overlay, "tryboot": config + SUFFIX}


def plan(paths: HostPaths, inputs: dict, receipt_dir: Path) -> dict:
    return {"action": "check", "checks_passed": True,
            "normal_config_sha256": sha(inputs["config"]),
            "normal_config_will_be_modified": False,
            "new_files": {str(paths.boot / "overlays" / OVERLAY_NAME): sha(inputs["overlay"]),
                          str(paths.boot / "tryboot.txt"): sha(inputs["tryboot"])},
            "receipt_directory": str(receipt_dir), "reboot_performed": False,
            "uart_opened": False, "live_overlay_applied": False}


def sync_directory(directory: Path) -> None:
    if os.name == "nt":
        return  # Windows is used only for offline fixtures.
    descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def rename_without_replace(source: Path, target: Path) -> None:
    if os.name == "nt":
        os.rename(source, target)  # Windows rename fails if target already exists.
        return
    libc = ctypes.CDLL(None, use_errno=True)
    operation = getattr(libc, "renameat2", None)
    require(operation is not None, "Atomic no-replace rename is unavailable; refusing to stage")
    operation.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
    operation.restype = ctypes.c_int
    if operation(-100, os.fsencode(source), -100, os.fsencode(target), 1) != 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), str(target))


def publish_new(path: Path, data: bytes, on_created) -> None:
    """Atomic no-overwrite publication; temporary file is on the same filesystem."""
    reject_symlink_path(path.parent)
    temporary = path.with_name("." + path.name + "." + uuid.uuid4().hex + ".pending")
    created_temporary = False
    try:
        with temporary.open("xb") as stream:
            created_temporary = True
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        rename_without_replace(temporary, path)
        created_temporary = False
        on_created(path, data)  # Record ownership before any fallible post-rename operation.
        sync_directory(path.parent)
    finally:
        if created_temporary and lexists(temporary):
            temporary.unlink()


def write_receipt(receipt_dir: Path, receipt: dict) -> None:
    data = (json.dumps(receipt, indent=2, sort_keys=True) + "\n").encode()
    temporary = receipt_dir / (".receipt-" + uuid.uuid4().hex)
    try:
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, receipt_dir / RECEIPT_NAME)
        sync_directory(receipt_dir)
    finally:
        if lexists(temporary):
            temporary.unlink()


def owned_payloads(paths: HostPaths, inputs: dict):
    return [(paths.boot / "overlays" / OVERLAY_NAME, inputs["overlay"]),
            (paths.boot / "tryboot.txt", inputs["tryboot"])]


def remove_matching(path: Path, expected_hash: str, expected_size: int) -> bool:
    if not lexists(path):
        return False
    data = read_regular(path)
    require(len(data) == expected_size and sha(data) == expected_hash,
            f"Owned file changed; refusing to remove it: {path}")
    path.unlink()
    sync_directory(path.parent)
    return True


def stage(paths: HostPaths, source_folder: Path, manifest_path: Path, receipt_dir: Path) -> dict:
    inputs = checked_inputs(paths, source_folder, manifest_path, receipt_dir)
    receipt_dir.mkdir(mode=0o700)
    if os.name != "nt":
        os.chmod(receipt_dir, 0o700)
    receipt = {"schema": 1, "tool": TOOL_ID, "transaction": uuid.uuid4().hex,
               "created_utc": datetime.now(timezone.utc).isoformat(), "state": "staging",
               "boot_directory": str(paths.boot.resolve()),
               "manifest": inputs["manifest"], "manifest_sha256": inputs["manifest_sha256"],
               "original_config_sha256": sha(inputs["config"]), "created_files": []}
    created = []

    def remember(path, data):
        entry = {"relative_path": path.relative_to(paths.boot).as_posix(), "sha256": sha(data), "size": len(data)}
        created.append((path, entry))
        receipt["created_files"].append(entry)

    try:
        write_receipt(receipt_dir, receipt)
        for target, data in owned_payloads(paths, inputs):
            check_host(paths)
            require(not lexists(paths.boot / "autoboot.txt"), "autoboot.txt appeared during staging")
            require(read_regular(paths.boot / "config.txt") == inputs["config"], "Normal config.txt changed during staging")
            publish_new(target, data, remember)
            write_receipt(receipt_dir, receipt)
        require(read_regular(paths.boot / "config.txt") == inputs["config"], "Normal config.txt changed during staging")
        for target, data in owned_payloads(paths, inputs):
            require(read_regular(target) == data, f"Staged file verification failed: {target}")
        receipt["state"] = "staged-awaiting-separate-tryboot"
        write_receipt(receipt_dir, receipt)
    except BaseException as error:
        cleanup_errors = []
        for target, entry in reversed(created):
            try:
                remove_matching(target, entry["sha256"], entry["size"])
            except (TrialError, OSError) as cleanup_error:
                cleanup_errors.append(str(cleanup_error))
        receipt["state"] = "failed-cleanup-incomplete" if cleanup_errors else "failed-rolled-back"
        receipt["cleanup_errors"] = cleanup_errors
        try:
            write_receipt(receipt_dir, receipt)
        except OSError:
            pass
        if cleanup_errors:
            raise TrialError("Staging failed; some changed files require review: " + "; ".join(cleanup_errors)) from error
        raise
    result = plan(paths, inputs, receipt_dir)
    result["action"] = "staged-awaiting-separate-tryboot"
    return result


def remove(paths: HostPaths, receipt_dir: Path) -> dict:
    check_receipt_location(paths, receipt_dir, new=False)
    try:
        receipt = json.loads(read_regular(receipt_dir / RECEIPT_NAME), object_pairs_hook=unique_object)
    except (ValueError, UnicodeDecodeError) as error:
        raise TrialError("Invalid receipt JSON") from error
    require(isinstance(receipt, dict) and receipt.get("schema") == 1 and receipt.get("tool") == TOOL_ID,
            "Unrecognized receipt")
    require(receipt.get("boot_directory") == str(paths.boot.resolve()), "Receipt belongs to another boot directory")
    original_hash = receipt.get("original_config_sha256")
    require(isinstance(original_hash, str) and re.fullmatch(r"[0-9a-f]{64}", original_hash) is not None,
            "Receipt has no valid original configuration hash")
    manifest = validate_manifest(receipt.get("manifest"))
    entries = receipt.get("created_files")
    require(isinstance(entries, list) and len(entries) <= 2, "Invalid receipt file list")
    allowed = {"overlays/" + OVERLAY_NAME, "tryboot.txt"}
    seen = set()
    targets = []
    for entry in entries:
        require(isinstance(entry, dict) and set(entry) == {"relative_path", "sha256", "size"}, "Invalid receipt file entry")
        relative = entry["relative_path"]
        require(isinstance(relative, str) and relative in allowed and relative not in seen,
                "Receipt contains an unexpected or duplicate target")
        seen.add(relative)
        require(type(entry["size"]) is int and entry["size"] > 0 and
                isinstance(entry["sha256"], str) and re.fullmatch(r"[0-9a-f]{64}", entry["sha256"]) is not None,
                "Invalid receipt file identity")
        target = paths.boot / relative
        if relative == "overlays/" + OVERLAY_NAME:
            require(entry["sha256"] == manifest["reservation_overlay_sha256"], "Receipt overlay hash differs from manifest")
        if lexists(target):
            data = read_regular(target)
            require(len(data) == entry["size"] and sha(data) == entry["sha256"], f"Owned file changed; no files removed: {target}")
            if relative == "tryboot.txt":
                require(data.endswith(SUFFIX) and sha(data[:-len(SUFFIX)]) == original_hash,
                        "Receipt trial does not contain the original config and expected suffix")
                validate_config(data[:-len(SUFFIX)])
        targets.append((target, entry))
    for relative in allowed - seen:
        require(not lexists(paths.boot / relative),
                f"Unrecorded trial file exists; ownership needs review: {relative}")
    removed = []
    # Remove the trial configuration before the overlay it references.
    for target, entry in sorted(targets, key=lambda item: item[0].name != "tryboot.txt"):
        if remove_matching(target, entry["sha256"], entry["size"]):
            removed.append(entry["relative_path"])
    receipt["state"] = "removed"
    receipt["removed_utc"] = datetime.now(timezone.utc).isoformat()
    write_receipt(receipt_dir, receipt)
    return {"action": "removed", "removed_files": removed, "receipt_directory": str(receipt_dir),
            "normal_config_modified": False, "reboot_performed": False}


def require_root() -> None:
    require(os.name == "posix" and os.geteuid() == 0,
            "Run the check, staging or removal with sudo on the tested host")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--check", action="store_true", help="Read-only validation and plan (default)")
    action.add_argument("--stage", action="store_true", help="Create only the new trial files; do not reboot")
    action.add_argument("--remove", action="store_true", help="Remove only exact files recorded in the receipt")
    parser.add_argument("--source-folder", type=Path, default=Path(__file__).resolve().parent / "scout_gpio_trial")
    parser.add_argument("--manifest", type=Path, help="Defaults to SOURCE_FOLDER/manifest.json")
    parser.add_argument("--receipt-dir", type=Path, default=Path("/var/lib/quartermaster/scout-gpio-trial"))
    args = parser.parse_args(argv)
    paths = HostPaths()
    try:
        require_root()
        if args.remove:
            result = remove(paths, args.receipt_dir)
        else:
            manifest_path = args.manifest or args.source_folder / "manifest.json"
            if args.stage:
                result = stage(paths, args.source_folder, manifest_path, args.receipt_dir)
            else:
                inputs = checked_inputs(paths, args.source_folder, manifest_path, args.receipt_dir)
                result = plan(paths, inputs, args.receipt_dir)
    except (TrialError, OSError) as error:
        parser.exit(1, f"FAIL: {error}\n")
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
