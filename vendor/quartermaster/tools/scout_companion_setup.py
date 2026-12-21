"""Check or explicitly approve a separately prepared CardputerZero SYNC-2W host.

The default check is read-only. Approval writes one protected profile marker;
it never changes boot files, unloads a driver, powers a cap, opens GPS or GPIO,
flashes firmware, or starts a service. Existing FLOW2 setup must be migrated
separately before approval is possible. See docs/Scout-Companion.md.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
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
    status = prerequisites(paths)
    marker = paths.at("/" + profile.MARKER)
    valid = profile.read(paths.root, os.geteuid()) is not None
    setup.require(valid or not setup.lexists(marker),
                  "Existing companion marker is invalid or unprotected; no changes made")
    return {"profile": profile.PROFILE["profile"], "approved": valid,
            "firmware_source_commit": profile.PROFILE["source_commit"],
            "host_checks": status, "hardware_acceptance": "not established by this check"}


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


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--check", action="store_true", help="Read-only host checks (default)")
    actions.add_argument("--approve", action="store_true", help="Approve the already prepared host only")
    actions.add_argument("--revoke", action="store_true", help="Remove only the exact companion approval")
    parser.add_argument("--firmware-source", help="Reviewed source commit, required with --approve")
    args = parser.parse_args(argv)
    if not args.approve and args.firmware_source is not None:
        parser.error("--firmware-source is used only with --approve")
    try:
        setup.trial.require_root()
        paths = setup.Paths()
        result = approve(paths, args.firmware_source) if args.approve else revoke(paths) if args.revoke else check(paths)
    except (setup.SetupError, OSError, ValueError) as exc:
        parser.exit(1, f"FAIL: {exc}\n")
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
