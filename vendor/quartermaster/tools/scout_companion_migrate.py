"""Reversible CardputerZero reservation-only boot trial for Scout Companion.

The default check is read-only. Explicit actions manage only owned boot files
and a protected receipt. They never reboot, flash firmware, drive GPIO, change
power, unload a driver or approve the Companion connection. Retire FLOW2 with
its existing setup owner and boot the normal image before staging a trial.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import mmap
import os
from pathlib import Path
import re
import stat
import sys
import uuid

if __package__:
    from . import scout_gpio_setup as setup
else:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import scout_gpio_setup as setup

from quartermaster.nodes import scout_companion_profile as profile

trial = setup.trial
TOOL = "quartermaster-scout-companion-migration-v1"
SUFFIX = b"\n[all]\ndtoverlay=scout-header-reserve\n"
FLASH_SIZE = 4 * 1024 * 1024
STATES = {"staging", "staged", "detached-verified", "seated-verified",
          "promoting", "promoted", "verified", "rolling-back", "rolled-back"}
KEYS = {"schema", "tool", "transaction", "state", "config_mode", "overlay_mode",
        "original_sha256", "candidate_sha256", "overlay_sha256",
        "firmware_source", "firmware_image_sha256", "firmware_backup_sha256",
        "firmware_image_size", "stage_boot", "detached_boot", "seated_boot",
        "promotion_boot", "verified_boot", "operator_verified_firmware_and_recovery"}
BOOT_KEYS = ("stage_boot", "detached_boot", "seated_boot", "promotion_boot", "verified_boot")
require, sha, lexists = setup.require, setup.sha, setup.lexists


@dataclass(frozen=True)
class Paths(setup.Paths):
    @property
    def state(self):
        return self.at("/var/lib/quartermaster/scout-companion-migration")

    @property
    def tryboot(self):
        return self.boot / "tryboot.txt"


def _uuid(value):
    return type(value) is str and re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", value) is not None


def boot_id(paths):
    value = paths.at("/proc/sys/kernel/random/boot_id").read_text().strip()
    require(_uuid(value), "Kernel boot identity is unavailable")
    return value


def tryboot_active(paths):
    path = paths.at("/proc/device-tree/chosen/bootloader/tryboot")
    require(path.is_file(), "This firmware does not expose a verifiable tryboot state")
    raw = path.read_bytes()
    require(len(raw) == 4 and int.from_bytes(raw, "big") in (0, 1), "Invalid tryboot state")
    return bool(int.from_bytes(raw, "big"))


def host(paths):
    """Validate the platform without assuming there is no owned trial."""
    trial.check_host(paths)
    setup.check_idle(paths)
    require(not list(paths.at("/dev").glob("ttyRFU*")), "Boot without the FLOW2 UART before migration")
    require(not any("rpi" in line and "fw" in line and "uart" in line
                    for line in paths.at("/proc/modules").read_text().splitlines()),
            "FLOW2 UART module is still loaded; boot the restored normal image")
    require(not lexists(paths.marker), "Retire FLOW2 through scout_gpio_setup.py --disable first")
    require(not lexists(paths.at("/" + profile.MARKER)),
            "Revoke Companion approval before changing its boot setup")
    require(not lexists(paths.boot / "autoboot.txt"), "Foreign autoboot.txt must be handled by its owner")
    require(not lexists(paths.boot / "dt-blob.bin"), "Custom boot pin configuration is outside this profile")
    for directory in (paths.boot, paths.boot / "overlays"):
        setup.secure(paths, directory, directory=True)
    require(sha(setup.read(paths, paths.boot / "overlays/cardputerzero-v5-overlay.dtbo")) == trial.EXPECTED_M5,
            "CardputerZero display overlay differs from the reviewed image")
    old = setup.Paths(paths.root)
    if lexists(old.state / "receipt.json"):
        receipt, original = setup.load_receipt(old)
        require(receipt["state"] in setup.TERMINAL,
                "FLOW2 setup is active or incomplete; finish its disable operation first")
        # The old owner is left intact and can restore FLOW2 after our rollback.
        trial.validate_config(original)


def read_pin_functions(paths):
    """Read only: no writable mapping, pin setup, reset, or release operation."""
    path = paths.at("/dev/gpiomem")
    descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    try:
        require(stat.S_ISCHR(os.fstat(descriptor).st_mode), "Expected the GPIO memory device")
        with mmap.mmap(descriptor, 4096, flags=mmap.MAP_SHARED, prot=mmap.PROT_READ) as registers:
            values = {}
            for pin in (7, 22, 23):
                offset = (pin // 10) * 4
                word = int.from_bytes(registers[offset:offset + 4], "little")
                values[pin] = (word >> ((pin % 10) * 3)) & 7
            return values
    finally:
        os.close(descriptor)


def runtime(paths, *, trial_boot):
    from quartermaster.nodes.scout_companion_transport import preflight
    require(tryboot_active(paths) is trial_boot, "Boot type does not match the requested acceptance step")
    preflight(cardputer=True, root=paths.root)
    require(read_pin_functions(paths) == {7: 0, 22: 0, 23: 0},
            "BCM7/22/23 are not released inputs; no pin functions changed")


def _artifact(paths, receipt, name):
    return paths.state / (name + "." + receipt["transaction"])


def firmware_file(paths, path, *, backup=False, mode=None):
    setup.secure(paths, path, mode=mode)
    size = path.stat().st_size
    require(size == FLASH_SIZE if backup else 0 < size <= FLASH_SIZE,
            "A complete 4 MB Scout firmware backup is required" if backup else "Candidate must fit the Scout's 4 MB flash")
    data = setup.read(paths, path, mode=mode)
    require(len(data) == size, "Firmware artifact changed while reading")
    return data


def load(paths):
    setup.secure(paths, paths.state, directory=True, mode=0o700)
    raw = setup.read(paths, paths.state / "receipt.json", mode=0o600)
    value = json.loads(raw, object_pairs_hook=trial.unique_object)
    require(type(value) is dict and set(value) == KEYS, "Unknown Companion migration receipt fields")
    require(type(value["schema"]) is int and value["schema"] == 1 and value["tool"] == TOOL,
            "Unknown Companion migration receipt")
    require(type(value["transaction"]) is str and re.fullmatch(r"[0-9a-f]{32}", value["transaction"]) is not None,
            "Invalid migration transaction")
    require(type(value["state"]) is str and value["state"] in STATES, "Unknown migration state")
    for key in ("config_mode", "overlay_mode"):
        require(type(value[key]) is int and 0 <= value[key] <= 0o777 and
                not value[key] & 0o022, "Invalid boot-file permissions")
    for key in ("original_sha256", "candidate_sha256", "overlay_sha256", "firmware_image_sha256", "firmware_backup_sha256"):
        require(type(value[key]) is str and re.fullmatch(r"[0-9a-f]{64}", value[key]) is not None,
                "Invalid artifact digest")
    require(type(value["firmware_source"]) is str and re.fullmatch(r"[0-9a-f]{40}", value["firmware_source"]) is not None,
            "Invalid firmware source reference")
    require(type(value["firmware_image_size"]) is int and 0 < value["firmware_image_size"] <= FLASH_SIZE and
            value["operator_verified_firmware_and_recovery"] is True, "Firmware prerequisite receipt is incomplete")
    require(_uuid(value["stage_boot"]) and all(value[key] is None or _uuid(value[key]) for key in BOOT_KEYS[1:]),
            "Invalid boot acceptance identity")
    state = value["state"]
    if state in {"detached-verified", "seated-verified", "promoting", "promoted", "verified"}:
        require(value["detached_boot"] is not None and value["detached_boot"] != value["stage_boot"],
                "Detached boot acceptance is missing")
    if state in {"seated-verified", "promoting", "promoted", "verified"}:
        require(value["seated_boot"] is not None and value["seated_boot"] not in
                (value["stage_boot"], value["detached_boot"]), "Seated boot acceptance is missing")
    if state in {"promoting", "promoted", "verified"}:
        require(value["promotion_boot"] == value["seated_boot"], "Promotion boot evidence differs")
    if state == "verified":
        require(value["verified_boot"] is not None and value["verified_boot"] not in
                (value["stage_boot"], value["detached_boot"], value["promotion_boot"]),
                "Persistent boot acceptance is missing")
    original = setup.read(paths, _artifact(paths, value, "config.original"), mode=0o600)
    trial.validate_config(original)
    require(sha(original) == value["original_sha256"] and sha(original + SUFFIX) == value["candidate_sha256"] and
            value["overlay_sha256"] == setup.RESERVATION_SHA, "Saved configuration or overlay reference changed")
    backup = firmware_file(paths, _artifact(paths, value, "firmware.backup"), backup=True, mode=0o600)
    image = firmware_file(paths, _artifact(paths, value, "firmware.image"), mode=0o600)
    require(len(backup) == FLASH_SIZE and sha(backup) == value["firmware_backup_sha256"] and
            len(image) == value["firmware_image_size"] and sha(image) == value["firmware_image_sha256"],
            "Saved firmware artifacts changed")
    return value, original


def _owned(paths, receipt, original):
    """Validate every owned target before the first mutation, including rollback."""
    config = setup.read(paths, paths.config)
    require(config in (original, original + SUFFIX), "Boot configuration changed; no automatic overwrite")
    require(stat.S_IMODE(paths.config.stat().st_mode) == receipt["config_mode"], "Boot configuration permissions changed")
    if lexists(paths.tryboot):
        require(setup.read(paths, paths.tryboot, mode=receipt["config_mode"]) == original + SUFFIX,
                "Trial file changed; retained for its owner")
    if lexists(paths.overlay):
        require(sha(setup.read(paths, paths.overlay, mode=receipt["overlay_mode"])) == receipt["overlay_sha256"],
                "Reservation overlay changed; retained for its owner")
    return config


def _complete(paths, receipt, original, *, persistent=False):
    config = _owned(paths, receipt, original)
    require(config == original + SUFFIX if persistent else config == original, "Configuration does not match migration state")
    require(lexists(paths.overlay), "Owned reservation overlay is missing")
    require(not lexists(paths.tryboot) if persistent else lexists(paths.tryboot), "Trial file does not match migration state")


def _state(paths, receipt, state):
    receipt = dict(receipt, state=state)
    setup.write_receipt(paths, receipt)
    return receipt


def result(action, receipt=None):
    return {"action": action, "state": receipt["state"] if receipt else "not-staged",
            "reboot_performed": False, "gpio_written": False, "power_changed": False,
            "firmware_flashed": False, "gps_opened": False,
            "firmware_reference_is_operator_verified": bool(receipt)}


def check(paths, folder):
    host(paths)
    setup._source(paths, folder)
    if lexists(paths.state / "receipt.json"):
        receipt, original = load(paths)
        _owned(paths, receipt, original)
        if receipt["state"] in {"staged", "detached-verified", "seated-verified"}:
            _complete(paths, receipt, original)
        elif receipt["state"] in {"promoted", "verified"}:
            _complete(paths, receipt, original, persistent=True)
        elif receipt["state"] == "rolled-back":
            require(setup.read(paths, paths.config) == original and not lexists(paths.tryboot) and not lexists(paths.overlay),
                    "Rolled-back migration files changed")
        return result("check", receipt)
    require(not lexists(paths.tryboot) and not lexists(paths.overlay), "Unowned trial or overlay is present")
    if lexists(paths.state):
        setup.secure(paths, paths.state, directory=True, mode=0o700)
        require(not list(paths.state.iterdir()), "Unrecorded migration artifacts retained for review")
    trial.validate_config(setup.read(paths, paths.config))
    require(not tryboot_active(paths), "Boot the normal baseline before staging")
    boot_id(paths)
    return result("check")


def stage(paths, folder, *, firmware_backup, firmware_image, firmware_source, confirmed=False):
    require(confirmed is True, "Confirm detached firmware verification and a working recovery route before staging")
    require(firmware_source == profile.PROFILE["source_commit"], "Firmware source is outside the reviewed Companion profile")
    check(paths, folder)
    if lexists(paths.state / "receipt.json"):
        require(load(paths)[0]["state"] == "rolled-back", "Roll back the existing migration before staging a new trial")
    backup = firmware_file(paths, firmware_backup, backup=True)
    image = firmware_file(paths, firmware_image)
    require(0 < len(image) <= FLASH_SIZE and image != backup, "Expected a distinct merged Scout candidate image within 4 MB")
    with setup.locked(setup.Paths(paths.root)):
        check(paths, folder)
        if lexists(paths.state / "receipt.json"):
            prior, _ = load(paths)
            require(prior["state"] == "rolled-back", "Another migration transaction already owns this host")
            archive = paths.state / ("receipt." + prior["transaction"] + ".json")
            if lexists(archive):
                require(setup.read(paths, archive, mode=0o600) == setup.encoded(prior), "Archived receipt changed")
            else:
                setup.publish(paths, archive, setup.encoded(prior), 0o600)
        original = setup.read(paths, paths.config)
        overlay = setup._source(paths, folder)
        setup._mkdir(paths, paths.state, 0o700)
        receipt = {"schema": 1, "tool": TOOL, "transaction": uuid.uuid4().hex, "state": "staging",
                   "config_mode": stat.S_IMODE(paths.config.stat().st_mode),
                   "overlay_mode": stat.S_IMODE((paths.boot / "overlays/cardputerzero-v5-overlay.dtbo").stat().st_mode),
                   "original_sha256": sha(original), "candidate_sha256": sha(original + SUFFIX),
                   "overlay_sha256": sha(overlay), "firmware_source": firmware_source,
                   "firmware_image_sha256": sha(image), "firmware_backup_sha256": sha(backup),
                   "firmware_image_size": len(image), "stage_boot": boot_id(paths),
                   "detached_boot": None, "seated_boot": None, "promotion_boot": None,
                   "verified_boot": None, "operator_verified_firmware_and_recovery": True}
        # Boot files are untouched until all backups and the ownership intent are durable.
        for name, data in (("config.original", original), ("firmware.backup", backup), ("firmware.image", image)):
            setup.publish(paths, _artifact(paths, receipt, name), data, 0o600)
        setup.write_receipt(paths, receipt)
        host(paths)
        require(setup.read(paths, paths.config) == original, "Baseline changed before staging")
        setup.publish(paths, paths.overlay, overlay, receipt["overlay_mode"])
        setup.publish(paths, paths.tryboot, original + SUFFIX, receipt["config_mode"])
        _complete(paths, receipt, original)
        receipt = _state(paths, receipt, "staged")
        return result("staged-awaiting-separate-tryboot", receipt)


def accept_trial(paths, *, seated, confirmed=False):
    require(confirmed is True, "Physical display, keyboard and audio checks are required; seated acceptance also requires GPS")
    with setup.locked(setup.Paths(paths.root)):
        host(paths)
        receipt, original = load(paths)
        require(receipt["state"] == ("detached-verified" if seated else "staged"), "Trial acceptance is out of order")
        _complete(paths, receipt, original)
        current = boot_id(paths)
        require(current not in (receipt["stage_boot"], receipt["detached_boot"]), "A separate boot is required for this trial")
        runtime(paths, trial_boot=True)
        receipt["seated_boot" if seated else "detached_boot"] = current
        return result("trial-accepted", _state(paths, receipt, "seated-verified" if seated else "detached-verified"))


def promote(paths):
    with setup.locked(setup.Paths(paths.root)):
        host(paths)
        receipt, original = load(paths)
        require(receipt["state"] == "seated-verified" and receipt["detached_boot"] and receipt["seated_boot"],
                "Detached and seated trial acceptance are required before promotion")
        _complete(paths, receipt, original)
        require(boot_id(paths) == receipt["seated_boot"], "Promote only from the accepted seated trial boot")
        runtime(paths, trial_boot=True)
        receipt["promotion_boot"] = boot_id(paths)
        receipt = _state(paths, receipt, "promoting")
        # Normal config remains recoverable at every interruption; approval stays blocked.
        setup.remove_exact(paths, paths.tryboot, original + SUFFIX, mode=receipt["config_mode"])
        setup.replace_exact(paths, paths.config, original, original + SUFFIX, receipt["config_mode"])
        _complete(paths, receipt, original, persistent=True)
        return result("promoted-awaiting-normal-boot", _state(paths, receipt, "promoted"))


def verify_boot(paths, *, confirmed=False):
    require(confirmed is True, "Confirm normal display, keyboard, audio and GPS after the separate normal boot")
    with setup.locked(setup.Paths(paths.root)):
        host(paths)
        receipt, original = load(paths)
        require(receipt["state"] == "promoted", "No promoted migration is awaiting normal-boot verification")
        _complete(paths, receipt, original, persistent=True)
        require(boot_id(paths) not in (receipt["stage_boot"], receipt["detached_boot"], receipt["promotion_boot"]),
                "Reboot normally before verifying persistent setup")
        runtime(paths, trial_boot=False)
        receipt["verified_boot"] = boot_id(paths)
        return result("normal-boot-verified", _state(paths, receipt, "verified"))


def approval_ready(paths):
    """Additional gate only for hosts that used this owner; independently prepared hosts remain supported."""
    paths = Paths(paths.root)
    if not lexists(paths.state):
        return None
    receipt, original = load(paths)
    require(receipt["state"] == "verified" and receipt["verified_boot"] is not None,
            "Companion migration must pass normal-boot verification before approval")
    require(receipt["firmware_source"] == profile.PROFILE["source_commit"], "Migration firmware reference differs from this app profile")
    _complete(paths, receipt, original, persistent=True)
    require(not tryboot_active(paths), "Approval requires a normal boot")
    return {"source_commit": receipt["firmware_source"], "image_sha256": receipt["firmware_image_sha256"],
            "backup_sha256": receipt["firmware_backup_sha256"], "observed_on_device": False}


def rollback(paths):
    host(paths)
    with setup.locked(setup.Paths(paths.root)):
        host(paths)
        receipt, original = load(paths)
        _owned(paths, receipt, original)
        receipt = _state(paths, receipt, "rolling-back")
        setup.remove_exact(paths, paths.tryboot, original + SUFFIX, mode=receipt["config_mode"])
        if setup.read(paths, paths.config) == original + SUFFIX:
            setup.replace_exact(paths, paths.config, original + SUFFIX, original, receipt["config_mode"])
        require(setup.read(paths, paths.config) == original, "Baseline changed; overlay retained")
        if lexists(paths.overlay):
            overlay = setup.read(paths, paths.overlay)
            require(sha(overlay) == receipt["overlay_sha256"], "Foreign overlay retained")
            setup.remove_exact(paths, paths.overlay, overlay, mode=receipt["overlay_mode"])
        return result("rolled-back-neutral-baseline-reboot-required", _state(paths, receipt, "rolled-back"))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_mutually_exclusive_group()
    for name in ("check", "stage", "promote", "verify-boot", "rollback"):
        actions.add_argument("--" + name, action="store_true")
    actions.add_argument("--accept-trial", choices=("detached", "seated"))
    parser.add_argument("--firmware-backup", type=Path, help="Root-protected verified full 4 MB backup; stage only")
    parser.add_argument("--firmware-image", type=Path, help="Root-protected verified merged Scout candidate; stage only")
    parser.add_argument("--firmware-source", help="Exact reviewed firmware source commit; stage only")
    parser.add_argument("--confirm-firmware-and-recovery", action="store_true", help="Confirm detached flash/readback and practical host/firmware recovery")
    parser.add_argument("--confirm-physical-checks", action="store_true", help="Confirm display, keyboard, audio and, when seated, GPS checks")
    args = parser.parse_args(argv)
    if args.stage and not all((args.firmware_backup, args.firmware_image, args.firmware_source)):
        parser.error("--stage requires --firmware-backup, --firmware-image and --firmware-source")
    if not args.stage and any((args.firmware_backup, args.firmware_image, args.firmware_source, args.confirm_firmware_and_recovery)):
        parser.error("Firmware arguments are used only with --stage")
    if args.confirm_physical_checks and not (args.accept_trial or args.verify_boot):
        parser.error("Physical confirmation is used only with --accept-trial or --verify-boot")
    try:
        trial.require_root()
        paths, folder = Paths(), Path(__file__).resolve().parent / "scout_gpio_trial"
        if args.stage:
            value = stage(paths, folder, firmware_backup=args.firmware_backup, firmware_image=args.firmware_image,
                          firmware_source=args.firmware_source, confirmed=args.confirm_firmware_and_recovery)
        elif args.accept_trial:
            value = accept_trial(paths, seated=args.accept_trial == "seated", confirmed=args.confirm_physical_checks)
        elif args.promote:
            value = promote(paths)
        elif args.verify_boot:
            value = verify_boot(paths, confirmed=args.confirm_physical_checks)
        elif args.rollback:
            value = rollback(paths)
        else:
            value = check(paths, folder)
    except (setup.SetupError, OSError, ValueError) as exc:
        parser.exit(1, f"FAIL: {exc}\n")
    print(json.dumps(value, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
