"""Scout setup facts must never become live device claims or serial probes."""

import contextlib
import importlib.util
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from payloads import _scout_helper as scout


class ScoutTests(unittest.TestCase):
    def result(self, **values):
        fields = {"version": "1.5.7", "profile": True, "uart": True, "kernel": True}
        fields.update(values)
        return json.dumps(fields)

    @contextlib.contextmanager
    def inspection(self, *, euid=0, uid=1000, output=None):
        user = SimpleNamespace(pw_uid=uid, pw_gid=1000, pw_name="pi", pw_dir="/home/pi")
        login = Mock(return_value=user)
        error = type("LaunchError", (Exception,), {})
        module = SimpleNamespace(login_user=login, LaunchError=error)
        with tempfile.TemporaryDirectory() as folder, contextlib.ExitStack() as stack:
            stack.enter_context(patch.object(scout, "INSTALL", Path(folder)))
            trusted = stack.enter_context(patch.object(scout, "_trusted_install", return_value=True))
            stack.enter_context(patch.object(scout.sys, "platform", "linux"))
            stack.enter_context(patch.object(scout.os, "geteuid", return_value=euid, create=True))
            stack.enter_context(patch.object(scout.os, "getgrouplist", return_value=[1000, 20], create=True))
            stack.enter_context(patch.dict(sys.modules, {"payloads.reconnaissance.Quartermaster": module}))
            run = stack.enter_context(patch.object(scout.subprocess, "run", return_value=SimpleNamespace(
                returncode=0, stdout=self.result() if output is None else output)))
            yield SimpleNamespace(run=run, trusted=trusted, login=login, error=error)

    def test_non_cardputer_returns_without_host_inspection(self):
        with patch.object(scout, "_trusted_install") as trusted, patch.object(scout.subprocess, "run") as run, \
                patch.object(Path, "is_dir", side_effect=AssertionError("No filesystem inspection")):
            for display in ("ST7735_128", "ST7789_240", "r36max", "", None):
                self.assertEqual(scout.inspect(display), scout.Status("unsupported"))
            trusted.assert_not_called()
            run.assert_not_called()

    def test_absent_install_does_not_import_or_run_package(self):
        with patch.object(scout.sys, "platform", "linux"), patch.object(Path, "is_dir", return_value=False), \
                patch.object(scout, "_trusted_install") as trusted, patch.object(scout.subprocess, "run") as run:
            self.assertEqual(scout.inspect(scout.CARDPUTER).state, "missing")
            trusted.assert_not_called()
            run.assert_not_called()

    def test_unsafe_installed_source_never_executes(self):
        with self.inspection() as check:
            check.trusted.return_value = False
            self.assertEqual(scout.inspect(scout.CARDPUTER).state, "untrusted")
            check.login.assert_not_called()
            check.run.assert_not_called()

    def test_root_inspector_drops_identity_and_ignores_environment(self):
        with self.inspection() as check, patch.dict(os.environ, {"PYTHONPATH": "/tmp/untrusted", "PYTHONSTARTUP": "/tmp/startup"}):
            result = scout.inspect(scout.CARDPUTER)
            self.assertEqual(result, scout.Status("checked", "1.5.7", True, True, True))
            args, options = check.run.call_args
            self.assertEqual(args[0], [str(scout.PYTHON), "-I", "-B", "-c", scout._INSPECT])
            self.assertEqual((options["user"], options["group"], options["extra_groups"]), (1000, 1000, [1000, 20]))
            self.assertEqual(options["cwd"], "/")
            self.assertEqual(options["timeout"], 5)
            self.assertEqual(options["stdin"], subprocess.DEVNULL)
            self.assertTrue(options["close_fds"])
            self.assertEqual(options["env"], {"HOME": "/home/pi", "USER": "pi", "LOGNAME": "pi",
                                               "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"})

    def test_same_normal_user_does_not_request_setgroups(self):
        with self.inspection(euid=1000) as check:
            self.assertEqual(scout.inspect(scout.CARDPUTER).state, "checked")
            for field in ("user", "group", "extra_groups"):
                self.assertNotIn(field, check.run.call_args.kwargs)

    def test_invalid_or_different_target_user_never_executes(self):
        for uid, euid in ((0, 0), (999, 0), (60000, 0), (1001, 1000)):
            with self.inspection(uid=uid, euid=euid) as check:
                self.assertEqual(scout.inspect(scout.CARDPUTER).state, "user")
                check.run.assert_not_called()
        with self.inspection() as check:
            check.login.side_effect = check.error("Untrusted detail")
            result = scout.inspect(scout.CARDPUTER)
            self.assertEqual(result.state, "user")
            self.assertNotIn("Untrusted detail", scout.summary(result))
            check.run.assert_not_called()

    def test_failure_and_timeout_are_unknown_never_live(self):
        for exception in (OSError("private path"), subprocess.TimeoutExpired("inspect", 5)):
            with self.inspection() as check:
                check.run.side_effect = exception
                result = scout.inspect(scout.CARDPUTER)
                self.assertEqual(result.state, "unavailable")
                self.assertIn("not checked", scout.summary(result))
                self.assertNotIn("private path", scout.summary(result))
        with self.inspection() as check:
            check.run.return_value.returncode = 1
            self.assertEqual(scout.inspect(scout.CARDPUTER).state, "unavailable")

    def test_unexpected_output_is_not_accepted(self):
        invalid = ["", "x" * 2049, "[]", "null", "{}", self.result(profile=1), self.result(uart="true"),
                   self.result(kernel=1), self.result(version="1.5.7\nConnected"), self.result(extra=True),
                   self.result(profile=False), self.result(kernel=None)]
        for raw in invalid:
            with self.subTest(raw=raw[:50]), self.inspection(output=raw):
                self.assertEqual(scout.inspect(scout.CARDPUTER).state, "unavailable")

    def test_missing_profile_and_uart_remain_setup_facts(self):
        with self.inspection(output=self.result(profile=False, uart=False, kernel=None)):
            result = scout.inspect(scout.CARDPUTER)
            text = scout.summary(result)
            self.assertEqual(result.state, "checked")
            self.assertIn("Setup: not approved", text)
            self.assertIn("UART: not present", text)
            self.assertIn("Kernel: not checked", text)
            self.assertIn("C5/GPS live: check in app", text)
        for profile, uart, kernel in ((True, True, True), (True, False, True), (True, True, False)):
            result = scout.Status("checked", "1.5.7", profile, uart, kernel)
            self.assertNotIn("connected", scout.summary(result).lower())
            self.assertNotIn("locked", scout.summary(result).lower())

    def test_installed_source_ownership_and_type_checks(self):
        path = Mock()
        for mode, uid, expected in ((stat.S_IFREG | 0o644, 0, True), (stat.S_IFREG | 0o664, 0, False),
                                    (stat.S_IFREG | 0o646, 0, False), (stat.S_IFREG | 0o644, 1000, False),
                                    (stat.S_IFLNK | 0o777, 0, False), (stat.S_IFCHR | 0o600, 0, False)):
            path.lstat.return_value = SimpleNamespace(st_mode=mode, st_uid=uid)
            self.assertEqual(scout._owned(path, directory=False), expected)
        path.lstat.return_value = SimpleNamespace(st_mode=stat.S_IFDIR | 0o755, st_uid=0)
        self.assertTrue(scout._owned(path, directory=True))
        self.assertFalse(scout._owned(path, directory=False))

    def test_all_imported_package_files_are_checked(self):
        with tempfile.TemporaryDirectory() as folder:
            install = Path(folder)
            package = install / "quartermaster"
            (package / "nodes").mkdir(parents=True)
            (package / "__init__.py").write_text("", encoding="utf-8")
            (package / "nodes" / "scout_profile.py").write_text("", encoding="utf-8")
            unsafe = package / "nodes" / "scout_managed.py"
            unsafe.write_text("", encoding="utf-8")
            with patch.object(scout, "INSTALL", install), patch.object(scout, "_owned", side_effect=lambda path, directory: path != unsafe):
                self.assertFalse(scout._trusted_install())

    def test_direct_payload_import_cannot_open_hardware(self):
        spec = importlib.util.spec_from_file_location("scout_cap_payload", ROOT / "payloads/hardware/Scout-Cap.py")
        module = importlib.util.module_from_spec(spec)
        with patch.object(subprocess, "run", side_effect=AssertionError("No child process")):
            spec.loader.exec_module(module)
        self.assertNotIn("serial", module.__dict__)


if __name__ == "__main__":
    unittest.main()
