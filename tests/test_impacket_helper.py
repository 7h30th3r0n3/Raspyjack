#!/usr/bin/env python3
"""Unit tests for _impacket_helper.resolve_impacket.

Debian ships some impacket tools as /usr/bin/impacket-<name> but most example
scripts only under /usr/share/doc/python3-impacket/examples/<name>.py, which
must run via python3. The resolver must handle both.
"""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(__file__, "..", "..")))

from payloads import _impacket_helper as helper


class ResolveImpacket(unittest.TestCase):
    def setUp(self):
        self._orig_dirs = helper._EXAMPLE_DIRS
        self._orig_which = helper.shutil.which

    def tearDown(self):
        helper._EXAMPLE_DIRS = self._orig_dirs
        helper.shutil.which = self._orig_which

    def test_examples_dir_fallback_runs_via_python3(self):
        tmp = tempfile.mkdtemp()
        for stem in ("GetUserSPNs", "psexec", "ntlmrelayx", "smbserver"):
            open(os.path.join(tmp, f"{stem}.py"), "w").close()
        helper._EXAMPLE_DIRS = (tmp,)
        helper.shutil.which = lambda name: None  # nothing on PATH (the Debian case)
        cmd = helper.resolve_impacket("ntlmrelayx")
        self.assertEqual(cmd, ["python3", os.path.join(tmp, "ntlmrelayx.py")])
        # accepts a ".py" suffix too
        self.assertEqual(
            helper.resolve_impacket("psexec.py"),
            ["python3", os.path.join(tmp, "psexec.py")],
        )

    def test_path_binary_takes_precedence(self):
        helper._EXAMPLE_DIRS = ()
        helper.shutil.which = lambda name: "/usr/bin/impacket-wmiexec" if name == "impacket-wmiexec" else None
        self.assertEqual(helper.resolve_impacket("wmiexec"), ["/usr/bin/impacket-wmiexec"])

    def test_missing_tool_returns_none(self):
        helper._EXAMPLE_DIRS = ()
        helper.shutil.which = lambda name: None
        self.assertIsNone(helper.resolve_impacket("DoesNotExist"))

    def test_impacket_available(self):
        helper._EXAMPLE_DIRS = ()
        helper.shutil.which = lambda name: None
        self.assertFalse(helper.impacket_available("GetUserSPNs"))


if __name__ == "__main__":
    unittest.main()
