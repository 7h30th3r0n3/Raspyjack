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



class ScoutSync2wTests(unittest.TestCase):
    def setUp(self):
        scout._ACTIVE_PROCS.clear()

    def tearDown(self):
        scout._ACTIVE_PROCS.clear()

    def _make_fake_sync2w_dir(self, root: Path, *, with_c_bin: bool = False) -> Path:
        sdir = root / "scout_sync2w"
        sdir.mkdir(parents=True, exist_ok=True)
        (sdir / "scout_sync2w.py").write_text("#!/usr/bin/env python3\n", encoding="utf-8")
        if with_c_bin:
            cbin = sdir / "sync2w_fast"
            cbin.write_text("#!/bin/sh\n", encoding="utf-8")
            os.chmod(cbin, 0o755)
        return sdir

    def _make_proc_entry(self, proc_root: Path, pid: int, argv: list[str], *,
                         fds: dict[str, str] | None = None, state: str = "S") -> None:
        pdir = proc_root / str(pid)
        pdir.mkdir(parents=True, exist_ok=True)
        (pdir / "cmdline").write_bytes(b"\x00".join(a.encode("utf-8") for a in argv) + b"\x00")
        (pdir / "stat").write_text(f"{pid} (proc) {state} 1 1 1 0 -1 0\n", encoding="ascii")
        if fds:
            fddir = pdir / "fd"
            fddir.mkdir(parents=True, exist_ok=True)
            for fd_name, target in fds.items():
                os.symlink(target, fddir / fd_name)

    def test_inspect_sync2w_non_cardputer_zero_fs_access(self):
        with (
            patch.object(scout.sys, "platform", "linux"),
            patch.object(Path, "is_file", side_effect=AssertionError("No FS access")),
            patch.object(scout.os, "listdir", side_effect=AssertionError("No FS access")),
        ):
            for display in ("ST7735_128", "ST7789_240", "r36max", "", None):
                st = scout.inspect_sync2w(display)
                self.assertEqual(st.state, "unsupported")
                self.assertEqual(scout.sync2w_summary(st), "SYNC-2W: CardputerZero only")

    def test_inspect_sync2w_ready_c_and_py_and_no_forbidden_claim_words(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            proc = root / "proc"
            dev = root / "dev"
            proc.mkdir()
            dev.mkdir()
            # LCD /dev/spidev0.0 holder MUST NOT block SYNC-2W
            self._make_proc_entry(proc, 4242, ["/usr/bin/python3", "raspyjack.py"], fds={"3": "/dev/spidev0.0"})
            sdir = self._make_fake_sync2w_dir(root, with_c_bin=False)
            with patch.object(scout.sys, "platform", "linux"):
                st_py = scout.inspect_sync2w(
                    scout.CARDPUTER,
                    sync2w_dir=sdir,
                    pty_path=root / "ttySCOUT0",
                    pid_file=root / "sync2w.pid",
                    proc_root=proc,
                    dev_root=dev,
                )
                self.assertEqual(st_py.state, "ready")
                self.assertFalse(st_py.c_binary_present)
                self.assertEqual(scout.sync2w_summary(st_py), "SYNC-2W: ready (Py)")

            sdir_c = self._make_fake_sync2w_dir(root / "with_c", with_c_bin=True)
            with patch.object(scout.sys, "platform", "linux"):
                st_c = scout.inspect_sync2w(
                    scout.CARDPUTER,
                    sync2w_dir=sdir_c,
                    pty_path=root / "ttySCOUT0",
                    pid_file=root / "sync2w.pid",
                    proc_root=proc,
                    dev_root=dev,
                )
                self.assertEqual(st_c.state, "ready")
                self.assertTrue(st_c.c_binary_present)
                self.assertEqual(scout.sync2w_summary(st_c), "SYNC-2W: ready (C)")

            custom_act = scout.Sync2wStatus("active", True, True, True, 1234, pty_path="/tmp/customSCOUT0")
            self.assertEqual(scout.sync2w_summary(custom_act), "SYNC-2W: active (/tmp/customSCOUT0)")

            for st in (
                st_py,
                st_c,
                custom_act,
                scout.Sync2wStatus("active", True, True, True, 1234),
                scout.Sync2wStatus("busy", True, False, False, None, False, True),
                scout.Sync2wStatus("busy", True, False, False, None, True, False),
                scout.Sync2wStatus("missing"),
                scout.Sync2wStatus("unsupported"),
                scout.Sync2wStatus("unavailable"),
            ):
                line = scout.sync2w_summary(st).lower()
                self.assertNotIn("connected", line)
                self.assertNotIn("locked", line)

    def test_inspect_sync2w_detects_spidev01_and_rfu_conflicts(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            proc = root / "proc"
            dev = root / "dev"
            proc.mkdir()
            dev.mkdir()
            sdir = self._make_fake_sync2w_dir(root)
            self._make_proc_entry(proc, 5555, ["/usr/bin/python3", "cc1101_spectrum.py"], fds={"4": "/dev/spidev0.1"})
            with patch.object(scout.sys, "platform", "linux"):
                st_spi = scout.inspect_sync2w(
                    scout.CARDPUTER,
                    sync2w_dir=sdir,
                    pty_path=root / "ttySCOUT0",
                    pid_file=root / "sync2w.pid",
                    proc_root=proc,
                    dev_root=dev,
                )
                self.assertEqual(st_spi.state, "busy")
                self.assertTrue(st_spi.spidev01_conflict)
                self.assertEqual(scout.sync2w_summary(st_spi), "SYNC-2W: busy (spidev0.1)")

            # Clear spidev0.1 and test /dev/ttyRFU0 conflict
            os.unlink(proc / "5555" / "fd" / "4")
            (dev / "ttyRFU0").write_text("", encoding="ascii")
            with patch.object(scout.sys, "platform", "linux"):
                st_rfu = scout.inspect_sync2w(
                    scout.CARDPUTER,
                    sync2w_dir=sdir,
                    pty_path=root / "ttySCOUT0",
                    pid_file=root / "sync2w.pid",
                    proc_root=proc,
                    dev_root=dev,
                )
                self.assertEqual(st_rfu.state, "busy")
                self.assertTrue(st_rfu.rfu_conflict)
                self.assertEqual(scout.sync2w_summary(st_rfu), "SYNC-2W: busy (ttyRFU0)")

    def test_inspect_sync2w_detects_active_and_ignores_unrelated_or_zombie_pid(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            proc = root / "proc"
            dev = root / "dev"
            proc.mkdir()
            dev.mkdir()
            sdir = self._make_fake_sync2w_dir(root)
            pidf = root / "sync2w.pid"
            # Unrelated process mentioning scout_sync2w.py (e.g. grep) must NOT match
            self._make_proc_entry(proc, 7001, ["/usr/bin/grep", "scout_sync2w.py"])
            # Zombie sync2w_fast must NOT match
            self._make_proc_entry(proc, 7002, ["/opt/sync2w_fast"], state="Z")
            pidf.write_text("7001\n", encoding="ascii")
            with (
                patch.object(scout.sys, "platform", "linux"),
                patch.object(scout, "_is_char_device", return_value=True),
            ):
                st_idle = scout.inspect_sync2w(
                    scout.CARDPUTER,
                    sync2w_dir=sdir,
                    pty_path=root / "ttySCOUT0",
                    pid_file=pidf,
                    proc_root=proc,
                    dev_root=dev,
                )
                self.assertEqual(st_idle.state, "ready")
                self.assertIsNone(st_idle.bridge_pid)

            # Real running python3 scout_sync2w.py + char PTY -> active
            self._make_proc_entry(proc, 7003, ["/usr/bin/python3", "-B", "/opt/EXTENSIONS/scout_sync2w/scout_sync2w.py"])
            pidf.write_text("7003\n", encoding="ascii")
            with (
                patch.object(scout.sys, "platform", "linux"),
                patch.object(scout, "_is_char_device", return_value=True),
            ):
                st_act = scout.inspect_sync2w(
                    scout.CARDPUTER,
                    sync2w_dir=sdir,
                    pty_path=root / "ttySCOUT0",
                    pid_file=pidf,
                    proc_root=proc,
                    dev_root=dev,
                )
                self.assertEqual(st_act.state, "active")
                self.assertEqual(st_act.bridge_pid, 7003)

    def test_build_sync2w_command_locks_safety_flags_and_rejects_symlink(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sdir = self._make_fake_sync2w_dir(root)
            cmd = scout.build_sync2w_command(sync2w_dir=sdir, pty_path=Path("/run/ttySCOUT0"))
            self.assertIn("--require-cm0", cmd)
            self.assertIn("--enforce-ext-usb-zero", cmd)
            self.assertIn("--power-on-ext-5v", cmd)
            self.assertIn("--backend", cmd)
            self.assertNotIn("--allow-gnss-pins", cmd)
            self.assertNotIn("--unload-rfu", cmd)

            # Symlinked script must be refused
            sym_dir = root / "sym"
            sym_dir.mkdir()
            os.symlink(sdir / "scout_sync2w.py", sym_dir / "scout_sync2w.py")
            with self.assertRaises(RuntimeError):
                scout.build_sync2w_command(sync2w_dir=sym_dir)

    def test_start_clears_stale_pty_symlink_before_popen(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            proc = root / "proc"
            dev = root / "dev"
            proc.mkdir()
            dev.mkdir()
            sdir = self._make_fake_sync2w_dir(root)
            pidf = root / "sync2w.pid"
            pty = root / "ttySCOUT0"
            # Simulate stale /run/ttySCOUT0 -> /dev/null (an existing char device, like recycled /dev/pts/0)
            os.symlink("/dev/null", pty)
            self.assertTrue(scout._is_char_device(pty))

            popen_saw_symlink = []
            fake_proc = Mock(pid=8333)
            fake_proc.poll.return_value = 1

            def fake_popen(*args, **kwargs):
                popen_saw_symlink.append(pty.is_symlink())
                return fake_proc

            with (
                patch.object(scout.sys, "platform", "linux"),
                patch.object(scout.subprocess, "Popen", side_effect=fake_popen),
            ):
                ok, msg = scout.start_sync2w_bridge(
                    scout.CARDPUTER,
                    sync2w_dir=sdir,
                    pty_path=pty,
                    pid_file=pidf,
                    log_file=root / "sync2w.log",
                    timeout=0.3,
                    poll_interval=0.01,
                    proc_root=proc,
                    dev_root=dev,
                )
            self.assertEqual(popen_saw_symlink, [False])
            self.assertFalse(ok)
            self.assertIn("exited (1)", msg)
            self.assertFalse(pty.is_symlink())
            self.assertFalse(pidf.exists())
            self.assertNotIn(8333, scout._ACTIVE_PROCS)

    def test_start_timeout_and_early_exit_real_subprocess_reaps_cleanly(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            proc = root / "proc"
            dev = root / "dev"
            proc.mkdir()
            dev.mkdir()
            sdir = self._make_fake_sync2w_dir(root)
            pidf = root / "sync2w.pid"
            pty = root / "ttySCOUT0"

            # 1) Real subprocess exits early with code 2 -> cleanly reaped (0 ResourceWarning under -W error)
            (sdir / "scout_sync2w.py").write_text("import sys\nsys.exit(2)\n", encoding="utf-8")
            with patch.object(scout.sys, "platform", "linux"):
                ok, msg = scout.start_sync2w_bridge(
                    scout.CARDPUTER,
                    sync2w_dir=sdir,
                    pty_path=pty,
                    pid_file=pidf,
                    log_file=root / "sync2w.log",
                    timeout=0.5,
                    poll_interval=0.01,
                    proc_root=proc,
                    dev_root=dev,
                    python_bin=sys.executable,
                )
            self.assertFalse(ok)
            self.assertIn("exited (2)", msg)
            self.assertEqual(scout._ACTIVE_PROCS, {})
            self.assertFalse(pidf.exists())

            # 2) Real subprocess hangs without creating PTY -> terminated, reaped, PID cleaned
            (sdir / "scout_sync2w.py").write_text("import time\ntime.sleep(30)\n", encoding="utf-8")
            with patch.object(scout.sys, "platform", "linux"):
                ok, msg = scout.start_sync2w_bridge(
                    scout.CARDPUTER,
                    sync2w_dir=sdir,
                    pty_path=pty,
                    pid_file=pidf,
                    log_file=root / "sync2w.log",
                    timeout=0.12,
                    poll_interval=0.02,
                    proc_root=proc,
                    dev_root=dev,
                    python_bin=sys.executable,
                )
            self.assertFalse(ok)
            self.assertIn("timeout", msg.lower())
            self.assertEqual(scout._ACTIVE_PROCS, {})
            self.assertFalse(pidf.exists())

    def test_start_and_stop_sync2w_bridge_lifecycle_and_sigkill_recheck(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            proc = root / "proc"
            dev = root / "dev"
            proc.mkdir()
            dev.mkdir()
            sdir = self._make_fake_sync2w_dir(root)
            pidf = root / "sync2w.pid"
            pty = root / "ttySCOUT0"

            # Non-CardputerZero refused before spawning
            with patch.object(scout.subprocess, "Popen") as popen:
                ok, msg = scout.start_sync2w_bridge("ST7789_240", sync2w_dir=sdir, pty_path=pty, pid_file=pidf)
                self.assertFalse(ok)
                self.assertIn("CardputerZero", msg)
                popen.assert_not_called()

            # spidev0.1 busy -> fail-closed before Popen
            self._make_proc_entry(proc, 8111, ["/usr/bin/python3", "nrf24.py"], fds={"3": "/dev/spidev0.1"})
            with patch.object(scout.sys, "platform", "linux"), patch.object(scout.subprocess, "Popen") as popen:
                ok, msg = scout.start_sync2w_bridge(
                    scout.CARDPUTER, sync2w_dir=sdir, pty_path=pty, pid_file=pidf, proc_root=proc, dev_root=dev
                )
                self.assertFalse(ok)
                self.assertIn("spidev0.1", msg)
                popen.assert_not_called()

            os.unlink(proc / "8111" / "fd" / "3")

            # Normal launch -> waits for PTY char device -> writes PID atomically
            fake_proc = Mock(pid=8222)
            fake_proc.poll.return_value = None
            char_states = iter([False, False, True])
            with (
                patch.object(scout.sys, "platform", "linux"),
                patch.object(scout.subprocess, "Popen", return_value=fake_proc) as popen,
                patch.object(scout, "_is_char_device", side_effect=lambda _p: next(char_states, True)),
            ):
                ok, msg = scout.start_sync2w_bridge(
                    scout.CARDPUTER,
                    sync2w_dir=sdir,
                    pty_path=pty,
                    pid_file=pidf,
                    log_file=root / "sync2w.log",
                    timeout=1.0,
                    poll_interval=0.01,
                    proc_root=proc,
                    dev_root=dev,
                )
                self.assertTrue(ok)
                self.assertIn("SYNC-2W active", msg)
                self.assertEqual(pidf.read_text(encoding="ascii").strip(), "8222")
                launched_cmd = popen.call_args.args[0]
                self.assertIn("--require-cm0", launched_cmd)
                self.assertIn("--power-on-ext-5v", launched_cmd)

            # Stop sends SIGTERM (not SIGKILL) for clean EXIT_TO_UART and removes PID file
            self._make_proc_entry(proc, 8222, ["/usr/bin/python3", "-B", str(sdir / "scout_sync2w.py")])
            kill_calls = []

            def fake_kill_clean(pid, sig):
                kill_calls.append((pid, sig))
                if sig == scout.signal.SIGTERM:
                    (proc / "8222" / "cmdline").unlink()

            with patch.object(scout.os, "kill", side_effect=fake_kill_clean):
                ok, msg = scout.stop_sync2w_bridge(
                    pty_path=pty, pid_file=pidf, proc_root=proc, timeout=0.5, poll_interval=0.01
                )
                self.assertTrue(ok)
                self.assertEqual(msg, "SYNC-2W stopped")
                self.assertEqual(kill_calls, [(8222, scout.signal.SIGTERM)])
                self.assertFalse(pidf.exists())

            # Stop timeout -> escalates to SIGKILL ONLY if PID is still scout_sync2w
            self._make_proc_entry(proc, 8223, ["/usr/bin/python3", "-B", str(sdir / "scout_sync2w.py")])
            pidf.write_text("8223\n", encoding="ascii")
            kill_calls.clear()
            with patch.object(scout.os, "kill", side_effect=lambda p, s: kill_calls.append((p, s))):
                ok, msg = scout.stop_sync2w_bridge(
                    pty_path=pty, pid_file=pidf, proc_root=proc, timeout=0.1, poll_interval=0.02
                )
                self.assertTrue(ok)
                self.assertEqual(kill_calls[0], (8223, scout.signal.SIGTERM))
                self.assertEqual(kill_calls[-1], (8223, scout.signal.SIGKILL))

            # TOCTOU PID reuse before SIGKILL -> must NOT send SIGKILL to recycled PID
            self._make_proc_entry(proc, 8224, ["/usr/bin/python3", "-B", str(sdir / "scout_sync2w.py")])
            pidf.write_text("8224\n", encoding="ascii")
            kill_calls.clear()
            orig_is_sync2w = scout._proc_cmdline_is_sync2w
            checks = {"n": 0}

            def race_is_sync2w(pid, proc_root):
                if pid == 8224:
                    checks["n"] += 1
                    # Keep true during _find_sync2w_pid and poll loop, then flip right before SIGKILL check
                    if checks["n"] >= 3:
                        return False
                return orig_is_sync2w(pid, proc_root)

            with (
                patch.object(scout.os, "kill", side_effect=lambda p, s: kill_calls.append((p, s))),
                patch.object(scout, "_proc_cmdline_is_sync2w", side_effect=race_is_sync2w),
                patch.object(scout.time, "monotonic", side_effect=[0.0, 0.05, 0.2]),
            ):
                scout.stop_sync2w_bridge(
                    pty_path=pty, pid_file=pidf, proc_root=proc, timeout=0.1, poll_interval=0.01
                )
                self.assertNotIn((8224, scout.signal.SIGKILL), kill_calls)

    def test_show_scout_cap_key1_launches_sync2w_and_c5_recon_and_key2_and_ok_stop(self):
        import ast
        import payloads

        tree = ast.parse((ROOT / "raspyjack.py").read_text(encoding="utf-8"))
        body = [node for node in tree.body if getattr(node, "name", None) == "show_scout_cap"]

        def run_show(buttons, s2w_states, *, c5_present=True,
                     start_res=(True, "SYNC-2W active\n/run/ttySCOUT0"),
                     exec_side_effect=None, stop_tracker=None):
            s2w_iter = iter(s2w_states)
            last_s2w = {"val": None}

            def _next_s2w(_d, **_kw):
                val = next(s2w_iter)
                last_s2w["val"] = val
                return val

            start_mock = Mock(return_value=start_res)

            def _do_stop():
                if stop_tracker is not None:
                    stop_tracker.append(1)
                return True, "SYNC-2W stopped"

            stop_mock = Mock(side_effect=_do_stop)

            def _make_lease(display, **kwargs):
                return scout.Sync2wBridgeLease(
                    display,
                    inspect_fn=lambda _d, **_k: last_s2w["val"],
                    start_fn=lambda d, **_k: start_mock(d),
                    stop_fn=lambda **_k: stop_mock(),
                    **kwargs,
                )

            helper = SimpleNamespace(
                inspect=Mock(return_value=scout.Status("checked", "1.5.11", True, False, True)),
                summary=Mock(return_value="Scout Cap\nQuartermaster 1.5.11"),
                inspect_sync2w=Mock(side_effect=_next_s2w),
                sync2w_summary=scout.sync2w_summary,
                start_sync2w_bridge=start_mock,
                stop_sync2w_bridge=stop_mock,
                sync2w_bridge_lease=_make_lease,
                has_c5_recon_payload=Mock(return_value=c5_present),
                C5_RECON_PAYLOAD=scout.C5_RECON_PAYLOAD,
            )
            ns = {
                "LCD": SimpleNamespace(display_type="CARDPUTER_320"),
                "Dialog": Mock(),
                "Dialog_info": Mock(),
                "getButton": Mock(side_effect=list(buttons)),
                "launch_quartermaster": Mock(),
                "exec_payload": Mock(side_effect=exec_side_effect),
                "_wait_for_button_release": Mock(),
                "_mark_user_activity": Mock(),
                "RenderCurrentMenuOnce": Mock(),
                "mark_display_dirty": Mock(),
            }
            exec(compile(ast.Module(body, []), "raspyjack.py", "exec"), ns)
            with patch.object(payloads, "_scout_helper", helper, create=True):
                ns["show_scout_cap"]()
            return ns, helper

        # 1) KEY1 when ready + PR-A1 installed -> lease starts SYNC-2W, runs c5_dualband_recon.py,
        #    and ALWAYS stops the auto-started bridge when the payload exits.
        ns, helper = run_show(["KEY1_PIN"], [scout.Sync2wStatus("ready", True, True)], c5_present=True)
        helper.start_sync2w_bridge.assert_called_once_with("CARDPUTER_320")
        ns["exec_payload"].assert_called_once_with(scout.C5_RECON_PAYLOAD)
        helper.stop_sync2w_bridge.assert_called_once_with()
        ns["launch_quartermaster"].assert_not_called()

        # 1b) KEY1 when ready + exec_payload raises -> lease still stops the auto-started bridge
        crash_stops = []
        with self.assertRaises(RuntimeError):
            run_show(
                ["KEY1_PIN"],
                [scout.Sync2wStatus("ready", True, True)],
                c5_present=True,
                exec_side_effect=RuntimeError("payload crash"),
                stop_tracker=crash_stops,
            )
        self.assertEqual(len(crash_stops), 1)

        # 1c) KEY1 when already active + PR-A1 installed -> lease borrows bridge and does NOT stop it
        ns, helper = run_show(
            ["KEY1_PIN"],
            [scout.Sync2wStatus("active", True, True, True, 9010, pty_path="/run/ttySCOUT0")],
            c5_present=True,
        )
        helper.start_sync2w_bridge.assert_not_called()
        ns["exec_payload"].assert_called_once_with(scout.C5_RECON_PAYLOAD)
        helper.stop_sync2w_bridge.assert_not_called()

        # 2) KEY1 when ready + standalone (no PR-A1) -> starts SYNC-2W, shows dialog, refreshes, then KEY2 stops it
        ns, helper = run_show(
            ["KEY1_PIN", "KEY2_PIN", "KEY3_PIN"],
            [
                scout.Sync2wStatus("ready", True, False),
                scout.Sync2wStatus("active", True, False, True, 9001),
                scout.Sync2wStatus("ready", True, False),
            ],
            c5_present=False,
        )
        helper.start_sync2w_bridge.assert_called_once_with("CARDPUTER_320")
        helper.stop_sync2w_bridge.assert_called_once_with()
        ns["exec_payload"].assert_not_called()

        # 3) KEY1 when busy (spidev0.1) -> shows detail dialog, does NOT call start_sync2w_bridge
        ns, helper = run_show(
            ["KEY1_PIN", "KEY3_PIN"],
            [
                scout.Sync2wStatus("busy", True, True, False, None, False, True, "spidev0.1 busy (RF HAT)"),
                scout.Sync2wStatus("busy", True, True, False, None, False, True, "spidev0.1 busy (RF HAT)"),
            ],
            c5_present=True,
        )
        helper.start_sync2w_bridge.assert_not_called()
        ns["Dialog"].assert_called_once_with("spidev0.1 busy (RF HAT)")

        # 4) Stale bridge (state="unavailable" with live bridge_pid) -> KEY2 can still stop and recover
        ns, helper = run_show(
            ["KEY2_PIN", "KEY3_PIN"],
            [
                scout.Sync2wStatus("unavailable", True, False, False, 9002, False, False, "SYNC-2W starting or stale"),
                scout.Sync2wStatus("ready", True, False),
            ],
            c5_present=False,
        )
        helper.stop_sync2w_bridge.assert_called_once_with()

        # 5) OK (launch Quartermaster) while SYNC-2W is active -> stops SYNC-2W cleanly BEFORE launching QM
        ns, helper = run_show(
            ["KEY_PRESS_PIN"],
            [scout.Sync2wStatus("active", True, True, True, 9003)],
            c5_present=True,
        )
        helper.stop_sync2w_bridge.assert_called_once_with()
        ns["launch_quartermaster"].assert_called_once_with()

    def test_sync2w_bridge_lease_ownership_borrow_toctou_and_idempotency(self):
        # 1) Ready -> starts bridge, owns it, stops once even if release() called twice or on exception
        stop_calls = []
        start_calls = []
        lease = scout.sync2w_bridge_lease(
            scout.CARDPUTER,
            pty_path="/run/ttySCOUT0",
            inspect_fn=lambda _d, **_k: scout.Sync2wStatus("ready", True, True, pty_path="/run/ttySCOUT0"),
            start_fn=lambda d, **_k: (start_calls.append(d) or (True, True, "SYNC-2W active\n/run/ttySCOUT0")),
            stop_fn=lambda **_k: (stop_calls.append(1) or (True, "SYNC-2W stopped")),
        )
        with lease as entered:
            self.assertTrue(entered.active)
            self.assertTrue(entered.owned)
            self.assertEqual(entered.pty_path, "/run/ttySCOUT0")
            entered.release()
            entered.release()
        self.assertEqual(len(start_calls), 1)
        self.assertEqual(len(stop_calls), 1)
        self.assertFalse(lease.owned)
        with self.assertRaises(RuntimeError):
            lease.__enter__()

        # 1b) Owned lease stops bridge even when body raises an exception
        exc_stops = []
        with self.assertRaises(ValueError):
            with scout.sync2w_bridge_lease(
                scout.CARDPUTER,
                pty_path="/run/ttySCOUT0",
                inspect_fn=lambda _d, **_k: scout.Sync2wStatus("ready", True, True, pty_path="/run/ttySCOUT0"),
                start_fn=lambda _d, **_k: (True, True, "SYNC-2W active\n/run/ttySCOUT0"),
                stop_fn=lambda **_k: (exc_stops.append(1) or (True, "SYNC-2W stopped")),
            ) as exc_lease:
                self.assertTrue(exc_lease.owned)
                raise ValueError("boom inside lease")
        self.assertEqual(len(exc_stops), 1)

        # 2) Already active -> borrows without starting or stopping
        stop_calls.clear()
        start_calls.clear()
        with scout.sync2w_bridge_lease(
            scout.CARDPUTER,
            inspect_fn=lambda _d, **_k: scout.Sync2wStatus("active", True, True, True, 5555, pty_path="/run/ttySCOUT0"),
            start_fn=lambda d, **_k: (start_calls.append(d) or (True, True, "started")),
            stop_fn=lambda **_k: (stop_calls.append(1) or (True, "stopped")),
        ) as borrowed:
            self.assertTrue(borrowed.active)
            self.assertFalse(borrowed.owned)
            self.assertEqual(borrowed.pty_path, "/run/ttySCOUT0")
        self.assertEqual(start_calls, [])
        self.assertEqual(stop_calls, [])

        # 3) TOCTOU race: inspect saw ready, but bridge became active right before start
        stop_calls.clear()
        with scout.sync2w_bridge_lease(
            scout.CARDPUTER,
            inspect_fn=lambda _d, **_k: scout.Sync2wStatus("ready", True, True, pty_path="/run/ttySCOUT0"),
            start_fn=lambda _d, **_k: (True, False, "SYNC-2W active\n/run/ttySCOUT0"),
            stop_fn=lambda **_k: (stop_calls.append(1) or (True, "stopped")),
        ) as raced:
            self.assertTrue(raced.active)
            self.assertFalse(raced.owned)
        self.assertEqual(stop_calls, [])

        # 4) Busy / unsupported -> fails closed with actionable detail and zero start/stop calls
        stop_calls.clear()
        start_calls.clear()
        with scout.sync2w_bridge_lease(
            scout.CARDPUTER,
            inspect_fn=lambda _d, **_k: scout.Sync2wStatus(
                "busy", True, True, False, None, False, True, "spidev0.1 busy (RF HAT)", "/run/ttySCOUT0"
            ),
            start_fn=lambda d, **_k: (start_calls.append(d) or (True, True, "started")),
            stop_fn=lambda **_k: (stop_calls.append(1) or (True, "stopped")),
        ) as busy:
            self.assertFalse(busy.active)
            self.assertFalse(busy.owned)
            self.assertEqual(busy.state, "busy")
            self.assertEqual(busy.detail, "spidev0.1 busy (RF HAT)")
        self.assertEqual(start_calls, [])
        self.assertEqual(stop_calls, [])

        # 5) Start failure -> inactive, not owned, never calls stop
        stop_calls.clear()
        with scout.sync2w_bridge_lease(
            scout.CARDPUTER,
            inspect_fn=lambda _d, **_k: scout.Sync2wStatus("ready", True, True, pty_path="/run/ttySCOUT0"),
            start_fn=lambda _d, **_k: (False, False, "SYNC-2W start timeout"),
            stop_fn=lambda **_k: (stop_calls.append(1) or (True, "stopped")),
        ) as failed:
            self.assertFalse(failed.active)
            self.assertFalse(failed.owned)
            self.assertEqual(failed.detail, "SYNC-2W start timeout")
        self.assertEqual(stop_calls, [])

if __name__ == "__main__":
    unittest.main()
