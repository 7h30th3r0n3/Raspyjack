#!/usr/bin/env python3
"""Static guards over every payload.

These would have caught the rgb565 / ROWS_VISIBLE / ROW_H NameError crashes:
cheap checks that run on all payloads without any hardware.
"""

import os
import py_compile
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAYLOADS = ROOT / "payloads"


class StaticPayloadChecks(unittest.TestCase):
    def _all_py(self):
        return sorted(PAYLOADS.rglob("*.py"))

    def test_all_payloads_compile(self):
        failures = []
        for path in self._all_py():
            try:
                py_compile.compile(str(path), doraise=True)
            except py_compile.PyCompileError as exc:
                failures.append(f"{path}: {exc}")
        self.assertEqual(failures, [], "payloads fail to byte-compile:\n" + "\n".join(failures))

    def test_no_undefined_names(self):
        try:
            import pyflakes  # noqa: F401
        except ImportError:
            self.skipTest("pyflakes not installed")
        proc = subprocess.run(
            [sys.executable, "-m", "pyflakes", str(PAYLOADS)],
            capture_output=True, text=True,
        )
        undefined = [ln for ln in proc.stdout.splitlines() if "undefined name" in ln]
        self.assertEqual(
            undefined, [],
            "undefined names (runtime NameError crashes):\n" + "\n".join(undefined),
        )


if __name__ == "__main__":
    unittest.main()
