"""Check or explicitly approve a separately prepared CardputerZero SYNC-2W host.

The default check is read-only. Approval writes one protected profile marker;
it never changes boot files, unloads a driver, powers a cap, opens GPS or GPIO,
flashes firmware, or starts a service. Existing FLOW2 setup must be migrated
separately before approval is possible. See docs/Scout-Companion.md.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

if __package__:
    from . import scout_gpio_setup as setup
    from . import scout_companion_migrate as migration
else:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import scout_gpio_setup as setup
    import scout_companion_migrate as migration

from quartermaster.nodes import scout_companion_profile as profile


def prerequisites(paths):
    """All checks are read-only. The transport repeats them before opening GPIO."""
    from quartermaster.nodes.scout_companion_transport import preflight
    setup.require(not setup.lexists(paths.at("/" + profile.FLOW_MARKER)),
                  "FLOW2 approval is still present; migrate the host separately before approving SYNC-2W")
    setup.check_idle(paths)
    for name in ("tryboot.txt", "autoboot.txt"):
        setup.require(not setup.lexists(paths.boot / name),
                      "A boot trial is present; finish or remove it through its owner first")
    migration.approval_ready(paths)
    return preflight(cardputer=True, root=paths.root)


def check(paths):
    from quartermaster.nodes import scout_companion_transport as transport_mod
    status = prerequisites(paths)
    marker = paths.at("/" + profile.MARKER)
    valid = profile.read(paths.root, os.geteuid()) is not None
    setup.require(valid or not setup.lexists(marker),
                  "Existing companion marker is invalid or unprotected; no changes made")
    verifier = getattr(transport_mod, "verified_native_worker", None)
    native_ready = bool(verifier(root=paths.root, owner=os.geteuid())) if callable(verifier) else False
    return {"profile": profile.PROFILE["profile"], "approved": valid,
            "firmware_source_commit": profile.PROFILE["source_commit"],
            "native_worker_ready": native_ready,
            "host_checks": status, "hardware_acceptance": "established for SYNC-2W v4 on reviewed profile"}


def approve(paths, source_commit):
    setup.require(source_commit == profile.PROFILE["source_commit"],
                  "Approval requires the reviewed firmware source commit")
    check(paths)  # No files or locks are created until the read-only checks pass.
    marker = paths.at("/" + profile.MARKER)
    with setup.locked(paths):
        check(paths)
        setup._mkdir(paths, marker.parent, 0o755)
        if not setup.lexists(marker):
            setup.publish(paths, marker, setup.encoded(profile.PROFILE), 0o644)
        setup.require(profile.read(paths.root, os.geteuid()) == profile.PROFILE,
                      "Companion approval verification failed")
    return check(paths)


def revoke(paths):
    """Remove only this exact marker, even when host prerequisites have changed."""
    setup.check_idle(paths)
    marker = paths.at("/" + profile.MARKER)
    if not setup.lexists(marker):
        return {"profile": profile.PROFILE["profile"], "approved": False}
    with setup.locked(paths):
        setup.check_idle(paths)
        raw = setup.read(paths, marker)
        value = json.loads(raw, object_pairs_hook=profile._unique)
        setup.require(value == profile.PROFILE and all(type(value[key]) is type(expected)
                      for key, expected in profile.PROFILE.items()),
                      "Changed companion marker retained for review")
        setup.remove_exact(paths, marker, raw)
    return {"profile": profile.PROFILE["profile"], "approved": False}


def _existing_worker_pair(paths, receipt_path, binary_path):
    raw_receipt = setup.read(paths, receipt_path, mode=0o644)
    try:
        value = json.loads(raw_receipt, object_pairs_hook=profile._unique)
    except (ValueError, UnicodeDecodeError) as exc:
        raise setup.SetupError("Changed companion worker receipt retained for review") from exc
    expected_keys = {"schema", "engine_source_sha256", "worker_source_sha256", "binary_sha256"}
    setup.require(type(value) is dict and set(value) == expected_keys and
                  type(value["schema"]) is int and value["schema"] == 1 and
                  all(type(value[k]) is str and len(value[k]) == 64 for k in expected_keys - {"schema"}),
                  "Changed companion worker receipt retained for review")
    raw_binary = setup.read(paths, binary_path, mode=0o755)
    setup.require(hashlib.sha256(raw_binary).hexdigest() == value["binary_sha256"],
                  "Changed companion worker binary retained for review")
    return raw_receipt, raw_binary


def build_worker(paths, *, compiler="cc", vendor_dir=None):
    """Compile, self-test and publish the constrained root-owned C SYNC-2W v4 worker."""
    from quartermaster.nodes import scout_companion_transport as transport_mod
    setup.check_idle(paths)
    try:
        built = transport_mod.compile_native_worker(compiler=compiler, vendor_dir=vendor_dir)
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        raise setup.SetupError(str(exc)) from exc
    sources = built["sources"]
    binary_bytes = built["binary_bytes"]
    receipt_obj = {
        "schema": 1,
        "engine_source_sha256": sources["engine_source_sha256"],
        "worker_source_sha256": sources["worker_source_sha256"],
        "binary_sha256": built["binary_sha256"],
    }
    receipt_bytes = setup.encoded(receipt_obj)
    worker_dir = paths.at("/" + transport_mod.NATIVE_WORKER_DIR)
    binary_path = paths.at("/" + transport_mod.NATIVE_WORKER_BIN)
    receipt_path = paths.at("/" + transport_mod.NATIVE_WORKER_RECEIPT)
    with setup.locked(paths):
        setup.check_idle(paths)
        for parent in (paths.at("/var"), paths.at("/var/lib"), paths.at("/var/lib/quartermaster")):
            if setup.lexists(parent):
                setup.secure(paths, parent, directory=True, mode=None)
            else:
                setup._mkdir(paths, parent, 0o755)
        setup._mkdir(paths, worker_dir, 0o755)
        has_receipt, has_binary = setup.lexists(receipt_path), setup.lexists(binary_path)
        setup.require(has_receipt == has_binary, "Incomplete companion worker state retained for review")
        if has_receipt:
            old_receipt, old_binary = _existing_worker_pair(paths, receipt_path, binary_path)
            if old_binary != binary_bytes:
                setup.replace_exact(paths, binary_path, old_binary, binary_bytes, 0o755)
            if old_receipt != receipt_bytes:
                setup.replace_exact(paths, receipt_path, old_receipt, receipt_bytes, 0o644)
        else:
            setup.publish(paths, binary_path, binary_bytes, 0o755)
            setup.publish(paths, receipt_path, receipt_bytes, 0o644)
        verified = transport_mod.verified_native_worker(root=paths.root, owner=os.geteuid(), vendor_dir=vendor_dir)
        setup.require(verified == [str(binary_path), "--worker"], "Companion native worker verification failed")
    return {"profile": profile.PROFILE["profile"], "native_worker_ready": True,
            "binary_sha256": receipt_obj["binary_sha256"]}


def remove_worker(paths):
    """Remove only an unchanged native worker owned by this integration."""
    from quartermaster.nodes import scout_companion_transport as transport_mod
    setup.check_idle(paths)
    binary_path = paths.at("/" + transport_mod.NATIVE_WORKER_BIN)
    receipt_path = paths.at("/" + transport_mod.NATIVE_WORKER_RECEIPT)
    if not setup.lexists(receipt_path) and not setup.lexists(binary_path):
        return {"profile": profile.PROFILE["profile"], "native_worker_ready": False}
    with setup.locked(paths):
        setup.check_idle(paths)
        has_receipt, has_binary = setup.lexists(receipt_path), setup.lexists(binary_path)
        setup.require(has_receipt and has_binary, "Incomplete companion worker state retained for review")
        old_receipt, old_binary = _existing_worker_pair(paths, receipt_path, binary_path)
        setup.remove_exact(paths, receipt_path, old_receipt, mode=0o644)
        setup.remove_exact(paths, binary_path, old_binary, mode=0o755)
    return {"profile": profile.PROFILE["profile"], "native_worker_ready": False}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--check", action="store_true", help="Read-only host checks (default)")
    actions.add_argument("--approve", action="store_true", help="Approve the already prepared host only")
    actions.add_argument("--revoke", action="store_true", help="Remove only the exact companion approval")
    actions.add_argument("--build-worker", action="store_true",
                         help="Compile, self-test and install the constrained root-owned C SYNC-2W v4 worker")
    actions.add_argument("--remove-worker", action="store_true",
                         help="Remove only an unchanged owned C SYNC-2W v4 worker")
    parser.add_argument("--firmware-source", help="Reviewed source commit, required with --approve")
    args = parser.parse_args(argv)
    if not args.approve and args.firmware_source is not None:
        parser.error("--firmware-source is used only with --approve")
    try:
        setup.trial.require_root()
        paths = setup.Paths()
        if args.approve:
            result = approve(paths, args.firmware_source)
        elif args.revoke:
            result = revoke(paths)
        elif args.build_worker:
            result = build_worker(paths)
        elif args.remove_worker:
            result = remove_worker(paths)
        else:
            result = check(paths)
    except (setup.SetupError, OSError, ValueError) as exc:
        parser.exit(1, f"FAIL: {exc}\n")
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
