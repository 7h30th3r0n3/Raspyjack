"""Synthetic process/package checks; never inspect or alter host services."""

import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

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

    def test_unchanged_helper_does_not_wait_or_inspect_its_process(self):
        with patch.object(guard, "app_running", return_value=False), \
                patch.object(guard, "helper_digest", return_value="a" * 64), \
                patch.object(guard, "process_identity") as identity:
            sleep = Mock(side_effect=AssertionError("Unchanged helper must not wait"))
            guard.ready(self.previous(), sleep=sleep)
        identity.assert_not_called()
        sleep.assert_not_called()

    def test_changed_helper_waits_for_its_normal_exit_without_signals(self):
        clock = Clock()
        old = self.previous()["helper"]
        with patch.object(guard, "app_running", return_value=False), \
                patch.object(guard, "helper_digest", return_value="b" * 64), \
                patch.object(guard, "process_identity", side_effect=[old, old, None]):
            guard.ready(self.previous(), clock=clock, sleep=clock.sleep)
        self.assertEqual(clock.now, 0.5)

    def test_reused_pid_is_not_the_previous_helper(self):
        clock = Clock()
        with patch.object(guard, "app_running", return_value=False), \
                patch.object(guard, "helper_digest", return_value="b" * 64), \
                patch.object(guard, "process_identity", return_value={"pid": 321, "start_ticks": 999}):
            guard.ready(self.previous(), clock=clock, sleep=clock.sleep)
        self.assertEqual(clock.now, 0.0)

    def test_still_owned_helper_defers_after_bounded_drain_budget(self):
        clock = Clock()
        with patch.object(guard, "app_running", return_value=False), \
                patch.object(guard, "helper_digest", return_value="b" * 64), \
                patch.object(guard, "process_identity", return_value=self.previous()["helper"]):
            with self.assertRaises(guard.Deferred) as raised:
                guard.ready(self.previous(), clock=clock, sleep=clock.sleep)
        self.assertEqual(raised.exception.code, 75)
        self.assertEqual(clock.now, guard.WAIT_SECONDS)
        self.assertIn("Close its radio clients", str(raised.exception))

    def test_app_opened_during_wait_defers_without_waiting_further(self):
        clock = Clock()
        with patch.object(guard, "app_running", side_effect=[False, True]), \
                patch.object(guard, "helper_digest", return_value="b" * 64), \
                patch.object(guard, "process_identity", return_value=self.previous()["helper"]):
            with self.assertRaises(guard.Deferred) as raised:
                guard.ready(self.previous(), clock=clock, sleep=clock.sleep)
        self.assertEqual(raised.exception.code, 73)
        self.assertEqual(clock.now, 0.0)

    def test_missing_helper_and_malformed_snapshot_fail_closed(self):
        with patch.object(guard, "app_running", return_value=False), \
                patch.object(guard, "helper_digest", return_value=None):
            with self.assertRaises(ValueError):
                guard.ready(self.previous())
        for previous in ({}, {**self.previous(), "sha256": "invalid"}, {**self.previous(), "schema": True},
                         {**self.previous(), "helper": {"pid": True, "start_ticks": 1}}):
            with self.subTest(previous=previous), self.assertRaises(ValueError):
                guard.ready(previous)

    def test_shell_checks_wrap_only_the_actual_apt_install(self):
        script = (ROOT / "scripts/install_quartermaster.sh").read_text()
        before = '/usr/bin/python3 -I "$guard" before "$scratch/helper-before.json"'
        after = '/usr/bin/python3 -I "$guard" after "$scratch/helper-before.json"'
        self.assertLess(script.index('if [ -n "$output" ]'), script.index(before))
        self.assertLess(script.index("is already installed."), script.index(before))
        self.assertLess(script.index(before), script.index("/usr/bin/apt-get"))
        self.assertLess(script.index("/usr/bin/apt-get"), script.index(after))
        self.assertNotIn("systemctl restart", script)
        self.assertNotIn("systemctl stop", script)


if __name__ == "__main__":
    unittest.main()
