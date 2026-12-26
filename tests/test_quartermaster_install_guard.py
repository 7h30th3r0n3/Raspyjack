"""Synthetic process/package checks; never inspect or alter host services."""

import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("quartermaster_install_guard", ROOT / "scripts/quartermaster_install_guard.py")
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


def process_stat(pid=321, start=42, state="S"):
    fields = [state] + ["0"] * 19
    fields[19] = str(start)
    return "%d (a name ) with parentheses) %s\n" % (pid, " ".join(fields))


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class InstallGuardTests(unittest.TestCase):
    def previous(self):
        return {"schema": 1, "sha256": "a" * 64, "helper": {"pid": 321, "start_ticks": 42}}

    def test_only_quartermaster_module_counts_as_an_active_app(self):
        with tempfile.TemporaryDirectory() as folder:
            proc = Path(folder)
            entry = proc / "321"
            entry.mkdir()
            command = entry / "cmdline"
            command.write_bytes(b"python3\0-m\0other\0")
            self.assertFalse(guard.app_running(proc))
            command.write_bytes(b"python3\0-m\0quartermaster\0PRIVATE ARGUMENT\0")
            self.assertTrue(guard.app_running(proc))
            command.unlink()
            self.assertFalse(guard.app_running(proc))

    def test_process_identity_handles_names_reuse_zombies_and_missing_pid(self):
        with tempfile.TemporaryDirectory() as folder:
            proc = Path(folder)
            (proc / "321").mkdir()
            info = proc / "321/stat"
            info.write_text(process_stat())
            self.assertEqual(guard.process_identity(321, proc), {"pid": 321, "start_ticks": 42})
            info.write_text(process_stat(start=43))
            self.assertEqual(guard.process_identity(321, proc)["start_ticks"], 43)
            info.write_text(process_stat(state="Z"))
            self.assertIsNone(guard.process_identity(321, proc))
            info.unlink()
            self.assertIsNone(guard.process_identity(321, proc))

    def test_digest_compares_contents_not_timestamps(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "radiod.py"
            self.assertIsNone(guard.helper_digest(path))
            path.write_bytes(b"same content")
            original = guard.helper_digest(path)
            path.unlink()
            path.write_bytes(b"same content")
            self.assertEqual(guard.helper_digest(path), original)
            path.write_bytes(b"new content")
            self.assertNotEqual(guard.helper_digest(path), original)

    def test_active_app_refuses_before_any_snapshot_or_hash(self):
        with patch.object(guard, "app_running", return_value=True), patch.object(guard, "helper_digest") as digest:
            with self.assertRaises(guard.Deferred) as raised:
                guard.snapshot()
        self.assertEqual(raised.exception.code, 73)
        digest.assert_not_called()

    def test_snapshot_records_only_hash_and_numeric_identity(self):
        with patch.object(guard, "app_running", return_value=False), \
                patch.object(guard, "helper_digest", return_value="a" * 64), \
                patch.object(guard, "helper_identity", return_value={"pid": 321, "start_ticks": 42}):
            self.assertEqual(guard.snapshot(), self.previous())


    def test_shell_checks_wrap_only_the_actual_apt_install(self):
        script = (ROOT / "scripts/install_quartermaster.sh").read_text()
        before = '/usr/bin/python3 -I "$guard" before "$scratch/helper-before.json"'
        after = '/usr/bin/python3 -I "$guard" after "$scratch/helper-before.json"'
        self.assertLess(script.index('if [ -n "$output" ]'), script.index(before))
        self.assertLess(script.index("is already installed."), script.index(before))
        self.assertLess(script.index('/usr/bin/python3 -I "$guard" check'), script.index("is already installed."))
        self.assertLess(script.index(before), script.index("/usr/bin/apt-get"))
        self.assertLess(script.index("/usr/bin/apt-get"), script.index(after))
        self.assertNotIn("systemctl restart", script)
        self.assertNotIn("systemctl stop", script)


class PersistentHandoffTests(unittest.TestCase):
    BOOT = "12345678-1234-1234-1234-123456789abc"

    def record(self, helper=None, phase="installing"):
        return {"schema": 1, "boot": self.BOOT, "phase": phase,
                "previous": {"schema": 1, "sha256": "a" * 64, "helper": helper},
                "installed": "b" * 64 if phase == "waiting" else None,
                "owners": [helper] if phase == "waiting" and helper else []}

    def finish(self, record, current, installed="b" * 64):
        with patch.object(guard, "read_record", return_value=record), \
                patch.object(guard, "boot_identity", return_value=self.BOOT), \
                patch.object(guard, "app_running", return_value=False), \
                patch.object(guard, "uptime_ticks", return_value=100), \
                patch.object(guard, "helper_digest", return_value=installed), \
                patch.object(guard, "helper_identity", return_value=current) as identity, \
                patch.object(guard, "save_record") as save, patch.object(guard, "check_pending") as check:
            guard.finish(record["previous"])
        save.assert_called_once_with(record)
        check.assert_called_once_with(budget=guard.WAIT_SECONDS)
        if installed == record["previous"]["sha256"]:
            identity.assert_not_called()
        return record

    def test_activation_during_apt_is_captured_even_when_preflight_had_no_helper(self):
        current = {"pid": 12, "start_ticks": 95}
        result = self.finish(self.record(), current)
        self.assertEqual(result["owners"], [current])
        self.assertEqual(result["phase"], "waiting")

    def test_definite_start_after_installed_file_observation_needs_no_wait(self):
        result = self.finish(self.record(), {"pid": 12, "start_ticks": 101})
        self.assertEqual(result["owners"], [])

    def test_same_tick_start_remains_uncertain(self):
        current = {"pid": 12, "start_ticks": 100}
        self.assertEqual(self.finish(self.record(), current)["owners"], [current])

    def test_uptime_cutoff_includes_decimal_precision_without_float_rounding(self):
        for rate, expected in ((100, 114), (250, 285), (1024, 1168)):
            with self.subTest(rate=rate), patch.object(guard, "limited", return_value=b"1.13 0.00\n"), \
                    patch.object(guard.os, "sysconf", create=True, return_value=rate):
                self.assertEqual(guard.uptime_ticks(), expected)

    def test_decimal_same_tick_helper_is_not_declared_new_in_finish(self):
        record = self.record()
        owner = {"pid": 12, "start_ticks": 113}
        with patch.object(guard, "read_record", return_value=record), \
                patch.object(guard, "boot_identity", return_value=self.BOOT), \
                patch.object(guard, "app_running", return_value=False), \
                patch.object(guard, "limited", return_value=b"1.13 0.00\n"), \
                patch.object(guard.os, "sysconf", create=True, return_value=100), \
                patch.object(guard, "helper_digest", return_value="b" * 64), \
                patch.object(guard, "helper_identity", return_value=owner), \
                patch.object(guard, "save_record"), patch.object(guard, "check_pending"):
            guard.finish(record["previous"])
        self.assertEqual(record["owners"], [owner])

    def test_prior_and_replacement_helper_identities_are_both_preserved(self):
        old, current = {"pid": 11, "start_ticks": 5}, {"pid": 12, "start_ticks": 95}
        self.assertEqual(self.finish(self.record(old), current)["owners"], [old, current])

    def test_unchanged_content_does_not_inspect_or_wait_for_a_helper(self):
        result = self.finish(self.record(), None, installed="a" * 64)
        self.assertEqual(result["owners"], [])

    def test_timeout_keeps_receipt_and_equal_version_retry_stays_blocked(self):
        owner = {"pid": 12, "start_ticks": 95}
        record = self.record(owner, "waiting")
        clock = Clock()
        with patch.object(guard, "read_record", return_value=record), \
                patch.object(guard, "boot_identity", return_value=self.BOOT), \
                patch.object(guard, "app_running", return_value=False), \
                patch.object(guard, "helper_digest", return_value="b" * 64), \
                patch.object(guard, "process_identity", return_value=owner) as identity, \
                patch.object(guard, "clear_record") as clear:
            with self.assertRaises(guard.Deferred) as raised:
                guard.check_pending(budget=30, clock=clock, sleep=clock.sleep)
            self.assertEqual(raised.exception.code, 75)
            self.assertEqual(clock.now, 30)
            with self.assertRaises(guard.Deferred) as retry:
                guard.check_pending(clock=clock, sleep=clock.sleep)
            self.assertEqual(retry.exception.code, 75)
            self.assertEqual(clock.now, 30)  # Normal launch never adds a menu wait.
            clear.assert_not_called()
            identity.return_value = None
            guard.check_pending(clock=clock, sleep=clock.sleep)
            clear.assert_called_once_with(record)

    def test_interrupted_install_cannot_be_cleared_by_pid_exit(self):
        with patch.object(guard, "read_record", return_value=self.record()), \
                patch.object(guard, "app_running", return_value=False), \
                patch.object(guard, "clear_record") as clear, \
                self.assertRaises(guard.Deferred) as raised:
            guard.check_pending()
        self.assertEqual(raised.exception.code, 74)
        self.assertIn("--repair", str(raised.exception))
        clear.assert_not_called()

    def test_changed_again_file_cannot_reuse_prior_success(self):
        with patch.object(guard, "read_record", return_value=self.record(phase="waiting")), \
                patch.object(guard, "app_running", return_value=False), \
                patch.object(guard, "helper_digest", return_value="c" * 64), \
                patch.object(guard, "clear_record") as clear, self.assertRaises(guard.Deferred) as raised:
            guard.check_pending()
        self.assertEqual(raised.exception.code, 74)
        clear.assert_not_called()

    def test_reboot_and_pid_reuse_do_not_retain_an_old_owner(self):
        record = self.record({"pid": 12, "start_ticks": 95}, "waiting")
        for boot, live in (("aaaaaaaa-1234-1234-1234-123456789abc", record["owners"][0]),
                           (self.BOOT, {"pid": 12, "start_ticks": 96})):
            with self.subTest(boot=boot), patch.object(guard, "read_record", return_value=record), \
                    patch.object(guard, "boot_identity", return_value=boot), \
                    patch.object(guard, "app_running", return_value=False), \
                    patch.object(guard, "helper_digest", return_value="b" * 64), \
                    patch.object(guard, "process_identity", return_value=live), \
                    patch.object(guard, "clear_record") as clear:
                guard.check_pending()
                clear.assert_called_once_with(record)

    def test_before_receipt_is_saved_before_apt_can_run(self):
        previous = self.record()["previous"]
        with patch.object(guard, "read_record", return_value=None), \
                patch.object(guard, "app_running", return_value=False), \
                patch.object(guard, "boot_identity", return_value=self.BOOT), \
                patch.object(guard, "snapshot", return_value=previous), \
                patch.object(guard, "save_record") as save:
            self.assertEqual(guard.begin(), previous)
        save.assert_called_once_with(self.record())

    def test_explicit_repair_waits_for_uncertain_owner_before_new_transaction(self):
        interrupted = self.record()
        owner = {"pid": 12, "start_ticks": 95}
        with patch.object(guard, "read_record", return_value=interrupted), \
                patch.object(guard, "app_running", return_value=False), \
                patch.object(guard, "boot_identity", return_value=self.BOOT), \
                patch.object(guard, "helper_identity", return_value=owner), \
                patch.object(guard, "wait_owners", side_effect=guard.Deferred(75, "waiting")) as wait, \
                patch.object(guard, "save_record") as save, patch.object(guard, "clear_record") as clear, \
                self.assertRaises(guard.Deferred):
            guard.begin(repair=True)
        wait.assert_called_once_with([owner])
        save.assert_not_called()
        clear.assert_not_called()

    def test_receipt_schema_rejects_unbounded_or_ambiguous_state(self):
        self.assertTrue(guard.valid_record(self.record()))
        for bad in ({**self.record(), "schema": True}, {**self.record(), "boot": "not a boot"},
                    {**self.record(), "owners": [{"pid": 1, "start_ticks": 2}]},
                    {**self.record(phase="waiting"), "owners": [{"pid": 1, "start_ticks": 2}] * 3},
                    {**self.record(phase="waiting"), "installed": None}):
            self.assertFalse(guard.valid_record(bad))

    def test_after_does_not_settle_a_missing_helper_or_changed_transaction(self):
        record = self.record()
        with patch.object(guard, "read_record", return_value=record), \
                patch.object(guard, "boot_identity", return_value=self.BOOT), \
                patch.object(guard, "app_running", return_value=False), \
                patch.object(guard, "helper_digest", return_value=None), \
                patch.object(guard, "save_record") as save, self.assertRaises(ValueError):
            guard.finish(record["previous"])
        save.assert_not_called()
        with patch.object(guard, "read_record", return_value=None), self.assertRaises(ValueError):
            guard.finish(record["previous"])

    @unittest.skipUnless(os.name == "posix" and hasattr(os, "geteuid") and os.geteuid() == 0,
                         "Linux root ownership and no-follow semantics")
    def test_receipt_permissions_bounds_and_symlinks(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(guard, "secure_parents"):
            path = Path(folder) / "pending.json"
            record = self.record()
            guard.save_record(record, path)
            self.assertEqual(path.stat().st_mode & 0o777, 0o644)
            self.assertEqual(guard.read_record(path), record)
            path.chmod(0o666)
            with self.assertRaises(ValueError):
                guard.read_record(path)
            path.chmod(0o644)
            path.write_bytes(b" " * 4097)
            with self.assertRaises(ValueError):
                guard.read_record(path)
            path.write_text(json.dumps(record))
            other = Path(folder) / "linked.json"
            other.symlink_to(path)
            with self.assertRaises(OSError):
                guard.read_record(other)
            os.chown(path, 12345, 12345)
            with self.assertRaises(ValueError):
                guard.read_record(path)

    @unittest.skipUnless(os.name == "posix", "Linux state directory permissions")
    def test_state_parent_symlink_is_not_followed(self):
        with tempfile.TemporaryDirectory() as folder:
            # /tmp is intentionally not an acceptable root-owned state ancestor.
            with self.assertRaises(ValueError):
                guard.secure_parents(Path(folder) / "pending.json", create=True)


if __name__ == "__main__":
    unittest.main()
