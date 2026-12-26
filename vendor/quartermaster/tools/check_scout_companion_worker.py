#!/usr/bin/env python3
"""Verify the constrained native SYNC-2W v4 Companion worker source, build, self-test and boundaries.

Runs without root or hardware access so local development and CI across x86_64 and ARM64 share the
same compiler flags, self-test banner and source integrity checks as tools/scout_companion_setup.py.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from quartermaster.nodes import scout_companion_transport as transport_mod


ORIGIN_HASH_LINE = re.compile(r"^\*\s+`([^`]+)`:\s+`([0-9a-f]{64})`\s*$")
REQUIRED_ORIGIN_FILES = frozenset(("scout_sync2w.py", "sync2w_fast.c"))
LF_CHECKED_FILES = ("scout_sync2w.py", "sync2w_fast.c", "qm_sync2w_worker.c", "ORIGIN.md", "LICENSE")
REJECTED_CLI_INVOCATIONS = ((), ("--help",), ("--pty",), ("--unload-driver",), ("--worker", "extra"))
EXPECTED_CLI_ERROR = "This is a private Quartermaster worker"
FORBIDDEN_SYMBOLS = frozenset((
    "openpty", "forkpty", "posix_openpt", "ptsname", "ptsname_r", "grantpt", "unlockpt",
    "system", "popen",
))


def parse_origin_hashes(origin_path):
    """Return canonical LF SHA-256 hashes declared in ORIGIN.md."""
    hashes = {}
    for line in Path(origin_path).read_text(encoding="utf-8").splitlines():
        match = ORIGIN_HASH_LINE.match(line.strip())
        if match is None:
            continue
        name, digest = match.group(1), match.group(2)
        if name in hashes:
            raise ValueError(f"Duplicate ORIGIN.md hash entry: {name}")
        hashes[name] = digest
    missing = REQUIRED_ORIGIN_FILES - set(hashes)
    if missing:
        raise ValueError("ORIGIN.md is missing canonical hashes for: " + ", ".join(sorted(missing)))
    return hashes


def check_sources(vendor_dir=None):
    """Verify required vendored files exist, use LF line endings, and match ORIGIN.md hashes."""
    sources = transport_mod.native_worker_sources(vendor_dir)
    base = sources["vendor_dir"]
    for name in LF_CHECKED_FILES:
        path = base / name
        if not path.is_file():
            raise ValueError(f"Missing vendored SYNC-2W file: {name}")
        if b"\r" in path.read_bytes():
            raise ValueError(f"CRLF line ending found in vendored SYNC-2W file: {name}")
    declared = parse_origin_hashes(base / "ORIGIN.md")
    actual = {}
    for name, expected in declared.items():
        path = base / name
        if not path.is_file():
            raise ValueError(f"ORIGIN.md references missing file: {name}")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if digest != expected:
            raise ValueError(f"SHA-256 mismatch for {name}: expected {expected}, got {digest}")
        actual[name] = digest
    return {
        "vendor_dir": str(base),
        "origin_hashes": actual,
        "engine_source_sha256": sources["engine_source_sha256"],
        "worker_source_sha256": sources["worker_source_sha256"],
    }


def check_cli_boundaries(binary_path, *, timeout=10):
    """Verify the worker refuses public daemon flags and unexpected arguments with exit code 2."""
    checked = []
    for args in REJECTED_CLI_INVOCATIONS:
        result = subprocess.run([str(binary_path), *args], capture_output=True, text=True, timeout=timeout)
        if result.returncode != 2 or EXPECTED_CLI_ERROR not in result.stderr:
            raise ValueError(
                f"Worker did not reject args {list(args)!r} as private (rc={result.returncode})"
            )
        checked.append(list(args))
    return checked


def normalize_nm_symbol(line):
    """Extract a canonical C symbol name from Linux ELF or macOS Mach-O `nm -u` output."""
    text = line.strip()
    if not text:
        return None
    parts = text.split()
    symbol = parts[-1]
    if symbol.endswith(":"):
        return None
    symbol = symbol.split("@", 1)[0].split("$", 1)[0]
    if symbol.endswith("_chk"):
        if symbol.startswith("___") and len(symbol) > 7:
            return symbol[3:-4]
        if symbol.startswith("__") and len(symbol) > 6:
            return symbol[2:-4]
    if symbol.startswith("_"):
        symbol = symbol[1:]
    return symbol or None


def _run_nm(nm_path, args, binary_path, timeout):
    result = subprocess.run([nm_path, *args, str(binary_path)], capture_output=True, text=True, timeout=timeout)
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip() or f"exit {result.returncode}"
        raise ValueError("Symbol inspection failed: " + detail)
    return {sym for line in result.stdout.splitlines() if (sym := normalize_nm_symbol(line))}


def check_symbols(binary_path, *, nm="nm", require_nm=False, timeout=15):
    """Verify the compiled worker does not import stripped PTY daemon or shell execution symbols."""
    nm_path = shutil.which(nm) if type(nm) is str and nm else None
    if nm_path is None:
        if require_nm:
            raise ValueError(f"Symbol inspection tool is unavailable: {nm}")
        return {"checked": False, "tool": None, "reason": "nm unavailable"}
    symbols = _run_nm(nm_path, ("-u",), binary_path, timeout)
    if not symbols:
        # Stripped Linux ELF binaries omit .symtab; fall back to .dynsym before rejecting empty output.
        try:
            symbols = _run_nm(nm_path, ("-D", "-u"), binary_path, timeout)
        except ValueError:
            symbols = set()
    if not symbols:
        raise ValueError("Symbol inspection returned no undefined symbols")
    forbidden = sorted(symbols & FORBIDDEN_SYMBOLS)
    if forbidden:
        raise ValueError("Compiled worker imports forbidden symbols: " + ", ".join(forbidden))
    return {"checked": True, "tool": nm_path, "undefined_symbol_count": len(symbols)}


def check(*, compiler="cc", vendor_dir=None, extra_cflags=(), nm="nm", require_nm=False):
    """Run all source, build, self-test, CLI boundary and symbol guards."""
    source_report = check_sources(vendor_dir)
    with tempfile.TemporaryDirectory(prefix="qm-sync2w-check-") as temp_dir:
        binary_path = Path(temp_dir) / "sync2w-worker"
        built = transport_mod.compile_native_worker(
            output_path=binary_path,
            compiler=compiler,
            vendor_dir=vendor_dir,
            extra_cflags=extra_cflags,
        )
        cli_checked = check_cli_boundaries(binary_path)
        symbol_report = check_symbols(binary_path, nm=nm, require_nm=require_nm)
    return {
        "machine": platform.machine(),
        "compiler": built["compiler"],
        "cflags": list(built["cflags"]),
        "binary_sha256": built["binary_sha256"],
        "self_test": built["self_test_stdout"],
        "sources": source_report,
        "cli_rejected": cli_checked,
        "symbols": symbol_report,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compiler", default="cc", help="C compiler binary or path (default: cc)")
    parser.add_argument("--vendor-dir", type=Path, default=None, help="Override vendored SYNC-2W directory")
    parser.add_argument("--extra-cflag", action="append", default=[],
                        help="Additional compiler flag appended to the shared warning-as-error flags")
    parser.add_argument("--nm", default="nm", help="Symbol inspection binary (default: nm)")
    parser.add_argument("--require-nm", action="store_true", help="Fail if nm is unavailable")
    parser.add_argument("--json", action="store_true", help="Emit the full verification report as JSON")
    args = parser.parse_args(argv)
    try:
        report = check(
            compiler=args.compiler,
            vendor_dir=args.vendor_dir,
            extra_cflags=tuple(args.extra_cflag),
            nm=args.nm,
            require_nm=args.require_nm,
        )
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"Scout Companion worker check failed: {exc}\n")
    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        symbol_note = (f"nm ok ({report['symbols']['undefined_symbol_count']} undef)"
                       if report["symbols"]["checked"] else "nm skipped")
        print(
            f"Scout Companion worker ({report['machine']}, {Path(report['compiler']).name}): "
            f"{report['self_test']} | {symbol_note} | sha256={report['binary_sha256'][:12]}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
