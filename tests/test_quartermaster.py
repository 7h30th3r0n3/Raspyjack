"""Exercise the external-app handoff without booting RaspyJack's hardware UI."""

import ast
import contextlib
from functools import partial
import importlib.util
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, mock_open, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from payloads.reconnaissance import Quartermaster as launcher


def menu_functions(names, **namespace):
    # Importing the whole module starts RaspyJack's hardware UI.
    namespace.setdefault("_HAS_EVDEV", False)
    namespace.setdefault("_prev_key_state", {})
    namespace.setdefault("_set_last_button", Mock())
    namespace.setdefault("time", time)
    tree = ast.parse((ROOT / "raspyjack.py").read_text(encoding="utf-8"))
    body = [node for node in tree.body if getattr(node, "name", None) in names]
    exec(compile(ast.Module(body, []), "raspyjack.py", "exec"), namespace)
    return namespace


class QuartermasterTests(unittest.TestCase):
    def test_setup_deferrals_do_not_look_like_successful_launches(self):
        messages = {73: "Save and quit", 74: "Setup check failed", 75: "Waiting for radio cleanup", 1: "Setup failed"}
        for code, message in messages.items():
            with self.subTest(code=code), patch("builtins.open", mock_open()), \
                    patch.object(launcher.subprocess, "run", return_value=SimpleNamespace(returncode=code)), \
                    self.assertRaisesRegex(launcher.LaunchError, message):
                launcher.install("pi", "/unused/payload.log")

    def test_joystick_uses_the_live_map_and_never_repeats_confirmation(self):
        held = {13}
        for order in [(6, 19, 5, 26, 13, 21, 20, 16), (19, 6, 26, 5, 13, 16, 20, 21)]:
            held.add(13)
            keys = launcher.HatKeys(dict(zip(launcher.HAT_KEYS, order)), lambda pin: pin not in held)
            self.assertFalse(keys.poll(1))
            held.clear()
            keys.poll(2)
            for n, (pin, code) in enumerate(zip(order, [0, 1, 2, 3, 4, 4, 5])):
                now = 3 + n
                held.add(pin)
                self.assertEqual(keys.poll(now), bytes([code]))
                held.clear()
                self.assertFalse(keys.poll(now + 0.01))
                held.add(pin)
                self.assertFalse(keys.poll(now + 0.05))
                self.assertEqual(keys.poll(now + 0.41), bytes([code | 128]) if n < 4 else b"")
                held.clear()
                self.assertFalse(keys.poll(now + 0.6))
            home = order[7]
            held.add(home)
            self.assertFalse(keys.poll(11))
            held.clear()
            self.assertEqual(keys.poll(11.1), bytes([7]))
            held.add(home)
            self.assertFalse(keys.poll(12))
            self.assertEqual(keys.poll(12.65), bytes([6]))
            held.clear()
            self.assertFalse(keys.poll(13))

    def test_linked_child_renders_two_private_frames_and_returns(self):
        pins = dict(zip(launcher.HAT_KEYS, range(8)))
        for display, side in (("ST7735_128", 128), ("ST7789_240", 240)):
            panel = Mock(display_type=display)
            program = (
                "import os, socket\n"
                "s = socket.socket(fileno=int(os.environ['QUARTERMASTER_HAT_FD']))\n"
                f"for pixel in (b'ABC', b'XYZ'):\n"
                f"    frame = pixel * {side * side}\n"
                "    s.sendall(frame[:113])\n"
                "    s.sendall(frame[113:])\n"
                "s.close()\n"
            )
            for _ in range(2):
                panel.reset_mock()
                self.assertEqual(launcher.run_hat([sys.executable, "-c", program], {"env": {}},
                                                  panel, pins, lambda pin: True), 0)
                self.assertEqual(panel.LCD_ShowImage.call_count, 2)
                for call, rgb in zip(panel.LCD_ShowImage.call_args_list, ((65, 66, 67), (88, 89, 90))):
                    self.assertEqual(call.args[0].size, (side, side))
                    self.assertEqual(call.args[0].getpixel((side - 1, side - 1)), rgb)
                    self.assertEqual(call.kwargs, {"mirror": False})

    def test_display_start_timeout_and_partial_frame_never_draw(self):
        for partial_frame in (False, True):
            panel = Mock(display_type="ST7735_128")
            host, child = socket.socketpair()
            with host, child, self.assertRaises(launcher.LaunchError):
                if partial_frame:
                    child.sendall(b"broken")
                    child.close()
                launcher._frames(host, panel, Mock(**{"poll.return_value": b""}), startup=1 if partial_frame else 0)
            panel.LCD_ShowImage.assert_not_called()

    def test_menu_keeps_the_panel_and_returns_after_link_failure_or_exit(self):
        for failure in (None, launcher.LaunchError("No complete frame."), OSError("disconnected")):
            lock = threading.Event()
            guard = threading.Lock()
            menu = menu_functions({"launch_quartermaster"}, LCD=Mock(display_type="ST7789_240"),
                                  LCD_Config=Mock(), PINS={}, image=object(), GPIO=Mock(),
                                  subprocess=subprocess, screen_lock=lock, draw_lock=guard,
                                  _setup_gpio=Mock(), rj_input=Mock(), _wait_for_button_release=Mock(),
                                  _mark_user_activity=Mock(), RenderCurrentMenuOnce=Mock(),
                                  mark_display_dirty=Mock(), Dialog=Mock(), Dialog_info=Mock())
            with patch.object(launcher, "prepare", return_value=(["app"], {})), \
                    patch.object(launcher, "upgrade_target", return_value=None), \
                    patch.object(launcher, "check_hat"), \
                    patch.object(launcher, "run_hat", return_value=0, side_effect=failure) as run:
                menu["launch_quartermaster"]()
            run.assert_called_once()
            self.assertFalse(lock.is_set() or guard.locked())
            menu["LCD_Config"].quartermaster_display.assert_not_called()
            menu["_setup_gpio"].assert_not_called()
            menu["RenderCurrentMenuOnce"].assert_called_once()
            menu["rj_input"].flush.assert_called_once()
            self.assertEqual(menu["Dialog"].called, failure is not None)

    def test_discovery_and_normal_dispatch_restore_payload_status(self):
        state, launch = Mock(), Mock()
        menu = menu_functions({"list_payloads", "list_payloads_by_category", "exec_payload"},
                              os=os, default=SimpleNamespace(payload_path=str(ROOT / "payloads")),
                              _write_payload_state=state, launch_quartermaster=launch)
        path = "reconnaissance/Quartermaster.py"
        categories = menu["list_payloads_by_category"]()
        self.assertEqual([p for p in categories["reconnaissance"] if "quartermaster" in p.lower()], [path])
        menu["exec_payload"](path)
        launch.assert_called_once_with()
        self.assertEqual([entry.args for entry in state.call_args_list], [(True, path), (False,)])
        launch.side_effect = RuntimeError("child interrupted")
        with self.assertRaises(RuntimeError):
            menu["exec_payload"](path[:-3])
        self.assertEqual(state.call_args.args, (False,))

    def test_cardputer_return_discards_held_exit_and_old_menu_keys_on_repeated_launches(self):
        codes = SimpleNamespace(EV_KEY=1, EV_SYN=0, SYN_DROPPED=3, SYN_REPORT=0)
        with patch.dict(sys.modules, {"evdev": SimpleNamespace(ecodes=codes)}), \
                patch.object(threading.Thread, "start"):
            spec = importlib.util.spec_from_file_location("qm_return_keys", ROOT / "evdev_keys.py")
            keys = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(keys)
        device = keys._device = Mock()
        device.read_one.return_value = None
        device.active_keys.return_value = [1]  # The app's exit key remains physically held.
        menu = menu_functions({"launch_quartermaster", "_set_last_button"},
                              LCD=SimpleNamespace(display_type="CARDPUTER_320"),
                              LCD_Config=SimpleNamespace(quartermaster_display=lambda pins: contextlib.nullcontext()),
                              PINS={}, screen_lock=threading.Event(), draw_lock=threading.Lock(),
                              _setup_gpio=Mock(), rj_input=SimpleNamespace(flush=Mock()),
                              _HAS_EVDEV=True, _evdev=keys, _wait_for_button_release=Mock(),
                              _mark_user_activity=Mock(), RenderCurrentMenuOnce=Mock(),
                              mark_display_dirty=Mock(), Dialog=Mock())

        for outcome in (0, 3, OSError("child failed to start")):
            def run(*args, **kwargs):
                keys._key_state.update({1: True, 28: True})  # A missed release can leave a stale Enter too.
                menu["_prev_key_state"][16] = True
                menu["_set_last_button"]("KEY_PRESS_PIN", 1)
                if isinstance(outcome, Exception):
                    raise outcome
                return SimpleNamespace(returncode=outcome)

            menu["subprocess"] = SimpleNamespace(run=run, SubprocessError=subprocess.SubprocessError)
            for attempt in range(2):
                with self.subTest(outcome=outcome, attempt=attempt), \
                        patch.object(launcher, "prepare", return_value=([launcher.CARDPUTER], {})), \
                        patch.object(launcher, "upgrade_target", return_value=None):
                    menu["launch_quartermaster"]()
                    self.assertFalse(keys.any_pressed())
                    self.assertEqual(menu["_prev_key_state"], {})
                    self.assertIsNone(menu["_last_button"])
                    self.assertFalse(menu["screen_lock"].is_set() or menu["draw_lock"].locked())
                    # Auto-repeat from the held exit key stays suppressed; a fresh press still works.
                    device.read.return_value = [SimpleNamespace(type=1, code=1, value=2)]
                    keys._read_events(device)
                    self.assertIsNone(keys.get_pressed_button())
                    device.read.return_value = [SimpleNamespace(type=1, code=1, value=0),
                                                SimpleNamespace(type=1, code=1, value=1)]
                    keys._read_events(device)
                    self.assertEqual(keys.get_pressed_button(), "KEY3_PIN")

    def test_scout_page_opens_the_regular_app_or_returns_without_launching(self):
        import payloads

        for button in ("KEY_PRESS_PIN", "KEY3_PIN", "KEY_LEFT_PIN"):
            status = object()
            helper = SimpleNamespace(inspect=Mock(return_value=status), summary=Mock(return_value="Scout Cap\nSetup ready"))
            menu = menu_functions({"show_scout_cap"}, LCD=SimpleNamespace(display_type="CARDPUTER_320"),
                                  Dialog=Mock(), Dialog_info=Mock(), getButton=Mock(side_effect=["KEY_DOWN_PIN", button]),
                                  launch_quartermaster=Mock(), _wait_for_button_release=Mock(),
                                  _mark_user_activity=Mock(), RenderCurrentMenuOnce=Mock(), mark_display_dirty=Mock())
            with self.subTest(button=button), patch.object(payloads, "_scout_helper", helper, create=True):
                menu["show_scout_cap"]()
                helper.inspect.assert_called_once_with("CARDPUTER_320")
                helper.summary.assert_called_once_with(status)
                menu["Dialog_info"].assert_called_once_with("Scout Cap\nSetup ready\nOK: Quartermaster / Esc: Back", wait=False)
                self.assertEqual(menu["launch_quartermaster"].call_count, int(button == "KEY_PRESS_PIN"))
                menu["RenderCurrentMenuOnce"].assert_called_once()
                menu["mark_display_dirty"].assert_called_once()
                menu["Dialog"].assert_not_called()

    def test_scout_page_rejects_other_displays_before_loading_the_helper(self):
        for display in ("ST7735_128", "ST7789_240", "unknown"):
            menu = menu_functions({"show_scout_cap"}, LCD=SimpleNamespace(display_type=display),
                                  Dialog=Mock(), _wait_for_button_release=Mock(), _mark_user_activity=Mock(),
                                  RenderCurrentMenuOnce=Mock(), mark_display_dirty=Mock(), launch_quartermaster=Mock())
            with self.subTest(display=display), patch("builtins.__import__", side_effect=AssertionError("Unexpected helper import")):
                menu["show_scout_cap"]()
            menu["Dialog"].assert_called_once_with("Scout Cap needs\nCardputerZero.")
            menu["launch_quartermaster"].assert_not_called()
            menu["RenderCurrentMenuOnce"].assert_called_once()

    def test_scout_menu_visibility_and_dispatch_leave_other_payloads_available(self):
        with tempfile.TemporaryDirectory() as folder:
            payloads = Path(folder)
            scout = os.path.join("hardware", "Scout-Cap.py")
            regular = os.path.join("reconnaissance", "Quartermaster.py")
            for name in (scout, regular, "example.py"):
                path = payloads / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
            for display in ("CARDPUTER_320", "ST7735_128", "ST7789_240"):
                state, show = Mock(), Mock()
                menu = menu_functions({"list_payloads", "list_payloads_by_category", "_build_flat_payload_list", "exec_payload"},
                                      os=os, LCD=SimpleNamespace(display_type=display), _flat_payload_map={},
                                      default=SimpleNamespace(payload_path=str(payloads)),
                                      show_scout_cap=show, _write_payload_state=state)
                with self.subTest(display=display):
                    listing = menu["list_payloads"]()
                    self.assertEqual(scout in listing, display == "CARDPUTER_320")
                    self.assertIn(regular, listing)
                    self.assertIn("example.py", listing)
                    categories = menu["list_payloads_by_category"]()
                    self.assertEqual(scout in categories.get("hardware", []), display == "CARDPUTER_320")
                    self.assertEqual(" Scout-Cap" in menu["_build_flat_payload_list"](), display == "CARDPUTER_320")
                    # Old favorites and direct requests still pass through the page's platform guard.
                    route = os.path.join("hardware", "..", "hardware", "Scout-Cap")
                    menu["exec_payload"](route)
                    show.assert_called_once_with()
                    self.assertEqual([call.args for call in state.call_args_list], [(True, route), (False,)])
                    show.side_effect = RuntimeError("page interrupted")
                    with self.assertRaises(RuntimeError):
                        menu["exec_payload"](route)
                    self.assertEqual(state.call_args.args, (False,))

    def test_scout_saved_favorite_and_autostart_are_retained_but_inactive_on_diy(self):
        tree = ast.parse((ROOT / "raspyjack.py").read_text(encoding="utf-8"))
        menu_class = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "DisposableMenu")
        methods = [node for node in menu_class.body if getattr(node, "name", None) in ("_inject_favorites", "_inject_autostart")]
        with tempfile.TemporaryDirectory() as folder:
            payloads = Path(folder)
            scout, regular = os.path.join("hardware", "Scout-Cap.py"), os.path.join("reconnaissance", "Quartermaster.py")
            for name in (scout, regular):
                path = payloads / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
            for display in ("CARDPUTER_320", "ST7735_128", "ST7789_240"):
                launch = Mock()
                env = dict(os=os, json=json, partial=partial, exec_payload=launch,
                           LCD=SimpleNamespace(display_type=display),
                           default=SimpleNamespace(payload_path=str(payloads), install_path=folder + os.sep))
                exec(compile(ast.Module(methods, []), "raspyjack.py", "exec"), env)
                menu = SimpleNamespace(menu={"a": ([" Payload", "ap"], [" Lock", "lock"])}, _fav_labels=set())
                files = mock_open(read_data=json.dumps({"favorites": [scout, regular], "autostart": scout}))
                with self.subTest(display=display), patch("builtins.open", files):
                    env["_inject_favorites"](menu)
                    env["_inject_autostart"](menu)
                labels = [entry[0] for entry in menu.menu["a"]]
                self.assertEqual(" Scout-Cap" in labels, display == "CARDPUTER_320")
                self.assertIn(" Quartermaster", labels)
                self.assertEqual(launch.call_count, int(display == "CARDPUTER_320"))
                files().write.assert_not_called()

    def test_first_launch_cancellation_install_failure_and_retry(self):
        for target, display in (("cardputer", "CARDPUTER_320"), ("pi", "ST7735_128"), ("pi", "ST7789_240")):
            for answer, install_error in ((False, None), (True, launcher.LaunchError("Setup failed.")), (True, None)):
                with self.subTest(display=display, consent=answer, error=install_error):
                    run, error_dialog = Mock(return_value=SimpleNamespace(returncode=0)), Mock()
                    menu = menu_functions({"launch_quartermaster"},
                                          LCD=Mock(display_type=display), image=object(), GPIO=Mock(),
                                          LCD_Config=SimpleNamespace(quartermaster_display=lambda pins: contextlib.nullcontext()),
                                          PINS={}, default=SimpleNamespace(payload_log="/tmp/payload.log"),
                                          subprocess=SimpleNamespace(run=run, SubprocessError=subprocess.SubprocessError),
                                          YNDialog=Mock(return_value=answer), Dialog_info=Mock(), Dialog=error_dialog,
                                          screen_lock=threading.Event(), draw_lock=threading.Lock(),
                                          _setup_gpio=Mock(), rj_input=SimpleNamespace(flush=Mock()),
                                          _wait_for_button_release=Mock(), _mark_user_activity=Mock(),
                                          RenderCurrentMenuOnce=Mock(), mark_display_dirty=Mock())
                    prepared = [launcher.SetupNeeded(target), (["quartermaster"], {"cwd": "/home/pi"})]
                    with patch.object(launcher, "prepare", side_effect=prepared) as prepare, \
                         patch.object(launcher, "install", side_effect=install_error) as install, \
                         patch.object(launcher, "check_hat") as check_hat, \
                         patch.object(launcher, "run_hat", return_value=0) as run_hat:
                        menu["launch_quartermaster"]()
                    if answer:
                        install.assert_called_once_with(target, "/tmp/payload.log")
                    else:
                        install.assert_not_called()
                    if answer and not install_error:
                        self.assertEqual(prepare.call_count, 2)
                        if target == "cardputer":
                            run.assert_called_once_with(["quartermaster"], cwd="/home/pi")
                            check_hat.assert_not_called()
                            run_hat.assert_not_called()
                        else:
                            check_hat.assert_called_once_with({"cwd": "/home/pi"})
                            run_hat.assert_called_once()
                            run.assert_not_called()
                        menu["RenderCurrentMenuOnce"].assert_called_once_with()
                    else:
                        self.assertEqual(prepare.call_count, 1)
                        run.assert_not_called()
                    if install_error:
                        error_dialog.assert_called_once_with("Setup failed.")

    @unittest.skipUnless(shutil.which("dpkg"), "Debian package version comparison")
    def test_only_an_older_installed_package_offers_an_update(self):
        real_run = subprocess.run
        for path, target, package in ((launcher.CARDPUTER, "cardputer", "quartermaster"),
                                      (launcher.DIY, "pi", "quartermaster-pi")):
            for version, expected in (("1.3.1", target), ("1.4.19", target), ("1.4.23~raspyjack1", target),
                                      ("1.4.23", target), ("1.5.1", target), ("1.5.2", target),
                                      ("1.5.2-0.5", target), ("1.5.3~rc.1", target), ("1.5.3", target), ("1.5.4", target), ("1.5.5~rc6", target), ("1.5.5", target), ("1.5.6~rc5", target), ("1.5.6", target), ("1.5.7~rc1", target), ("1.5.7", target),
                                      ("1.5.7-1", target), ("1.5.8~rc1", target), ("1.5.8~rc2", target),
                                      ("1.5.8", target), ("1.5.8-1", target), ("1.5.9~rc1", target),
                                      ("1.5.9~rc2", target), ("1.5.9~rc3", target),
                                      ("1.5.9", target), ("1.5.9-1", target), ("1.5.10", target),
                                      ("1.5.10-1", target), ("1.5.11~rc1", target),
                                      ("1.5.11", target), ("1.5.11-1", target), ("1.5.12~rc1", target),
                                      ("1.5.12~rc7", target), ("1.5.12", target),
                                      ("1.5.12-1", target), ("1.5.13~rc1", target), ("1.5.13~rc2", target),
                                      ("1.5.13", None), ("1.5.13-1", None), ("1.5.14", None),
                                      ("2.0", None), (None, None)):
                def run(args, **kwargs):
                    if args[0] == "/usr/bin/dpkg-query":
                        self.assertEqual(args[-1], package)
                        return SimpleNamespace(stdout=f"installed\t{version}" if version else "", returncode=0 if version else 1)
                    return real_run(args, **kwargs)
                with self.subTest(target=target, version=version), patch.object(launcher.subprocess, "run", side_effect=run):
                    self.assertEqual(launcher.upgrade_target([path]), expected)

    def test_bundle_is_the_upstream_release_and_orders_with_its_updates(self):
        vendor = ROOT / "vendor/quartermaster"
        build = json.loads((vendor / "app-builder.json").read_text())["version"]
        with patch.dict(sys.modules), patch.object(sys, "path", [str(vendor), *sys.path]):
            from quartermaster import __version__
            from quartermaster.online.updates_check import newer

            self.assertEqual(__version__, build)
            self.assertEqual(build, "1.5.13")
            order = ["1.4.23", "1.5.1", "1.5.2", "1.5.2-1", "1.5.3", "1.5.4", "1.5.5", "1.5.6", "1.5.7", "1.5.8", "1.5.9", "1.5.10", "1.5.11", "1.5.12", build, "1.5.14"]
            self.assertTrue(all(newer(right, left) for left, right in zip(order, order[1:])))
            self.assertTrue(newer(build, "1.5.12~rc7"))
            self.assertTrue(newer(build, "1.5.13~rc2"))
            self.assertFalse(newer("1.5.12~rc7", "1.5.11"))
            self.assertFalse(newer(build, build))

    def test_platform_launchers_keep_home_groups_and_drop_the_root_environment(self):
        user = SimpleNamespace(pw_name="builder", pw_uid=1010, pw_gid=1011, pw_dir="/home/builder",
                               pw_shell="/bin/bash")
        with (patch.dict(os.environ, {"HOME": "/root", "PYTHONPATH": "/root/Raspyjack"}, clear=True),
              patch.object(launcher.pwd, "getpwall", return_value=[user]),
              patch.object(os, "getgrouplist", return_value=[1011, 22, 44]),
              patch.object(os, "access", return_value=True), patch.object(launcher, "already_running", return_value=False)):
            for profile, want in (("ST7735_128", "st7735-128"), ("ST7789_240", "st7789-240"),
                                  ("CARDPUTER_320", None)):
                command, options = launcher.prepare(profile, "/dev/fb1")
                if want:
                    self.assertEqual(command, [launcher.DIY, "--display", want])
                else:
                    self.assertEqual(command, [launcher.CARDPUTER])
                    self.assertEqual(options["env"]["APPLAUNCH_LINUX_FBDEV_DEVICE"], "/dev/fb1")
                self.assertEqual((options["user"], options["group"], options["extra_groups"]), (1010, 1011, [1011, 22, 44]))
                self.assertEqual(options["cwd"], options["env"]["HOME"])
                self.assertEqual(options["cwd"], user.pw_dir)
                self.assertNotIn("PYTHONPATH", options["env"])

    def test_normal_launch_checks_pending_install_even_when_no_upgrade_is_needed(self):
        user = SimpleNamespace(pw_name="builder", pw_uid=1010, pw_gid=1011, pw_dir="/home/builder")
        with tempfile.TemporaryDirectory() as folder:
            receipt = Path(folder) / "pending.json"
            receipt.write_text("opaque receipt inspected only by the guard")
            with patch.object(launcher, "INSTALL_RECEIPT", receipt), \
                    patch.object(launcher, "already_running", return_value=False), \
                    patch.object(launcher, "login_user", return_value=user), \
                    patch.object(launcher.os, "access", return_value=True), \
                    patch.object(launcher.subprocess, "run", return_value=SimpleNamespace(returncode=75)) as run, \
                    self.assertRaisesRegex(launcher.LaunchError, "Waiting for radio cleanup"):
                launcher.prepare("ST7735_128", None)
            self.assertEqual(run.call_args.args[0][-1], "check")
            self.assertEqual(run.call_args.kwargs["timeout"], 5)

    def test_missing_install_receipt_does_not_spawn_an_extra_process(self):
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(launcher, "INSTALL_RECEIPT", Path(folder) / "absent"), \
                patch.object(launcher.subprocess, "run") as run:
            launcher.check_install_handoff()
        run.assert_not_called()

    def test_ambiguous_or_root_account_is_never_used(self):
        def user(name, uid):
            return SimpleNamespace(pw_name=name, pw_uid=uid, pw_shell="/bin/bash")
        first, second = user("pi", 1000), user("ops", 1001)
        with (patch.dict(os.environ, {}, clear=True),
              patch.object(launcher.pwd, "getpwall", return_value=[first, second, user("root", 0)])):
            with self.assertRaises(launcher.LaunchError):
                launcher.login_user()
            os.environ["RJ_QUARTERMASTER_USER"] = "ops"
            self.assertIs(launcher.login_user(), second)
            os.environ["RJ_QUARTERMASTER_USER"] = "root"
            with self.assertRaises(launcher.LaunchError):
                launcher.login_user()

    def test_active_process_and_missing_package(self):
        with tempfile.TemporaryDirectory() as folder:
            proc = Path(folder)
            task = proc / "1234" / "cmdline"
            task.parent.mkdir()
            task.write_bytes(b"/usr/bin/python3\0-m\0quartermaster\0--display\0st7789-240\0")
            self.assertTrue(launcher.already_running(proc))
            task.write_bytes(task.read_bytes() + b"--probe\0")
            self.assertFalse(launcher.already_running(proc))
        for display, expected in (("CARDPUTER_320", "cardputer"), ("ST7735_128", "pi"), ("ST7789_240", "pi")):
            with patch.object(os, "access", return_value=False), patch.object(launcher, "login_user"), \
                 patch.object(launcher, "already_running", return_value=False), self.assertRaises(launcher.SetupNeeded) as caught:
                launcher.prepare(display, "/dev/fb1")
            self.assertEqual(caught.exception.target, expected)
        with (patch.object(os, "access", return_value=True), patch.object(launcher, "already_running", return_value=True),
              self.assertRaisesRegex(launcher.LaunchError, "already running")):
            launcher.prepare("ST7735_128", None)

    def test_pi_display_releases_and_reopens_bus_on_error(self):
        for profile in ("ST7735_128", "ST7789_240"):
            with tempfile.TemporaryDirectory() as folder:
                source = Path(folder) / "LCD_Config.py"
                shutil.copyfile(ROOT / source.name, source)
                source.with_name("gui_conf.json").write_text(json.dumps({"DISPLAY": {"type": profile}}))
                gpio, spidev = Mock(), Mock()
                with patch.dict(sys.modules, {"RPi": SimpleNamespace(GPIO=gpio), "RPi.GPIO": gpio, "spidev": spidev}):
                    spec = importlib.util.spec_from_file_location("hat_config", source)
                    config = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(config)
                    with self.assertRaises(OSError), config.quartermaster_display([6, 19, 5, 26, 13, 21, 20, 16]):
                        gpio.cleanup.assert_called_once_with((6, 19, 5, 26, 13, 21, 20, 16, 27, 25, 8, 24))
                        config.SPI.close.assert_called_once()
                        raise OSError("device disconnected")
                    config.SPI.open.assert_called_once_with(0, 0)

    @unittest.skipUnless(os.name == "posix", "needs POSIX mmap flags")
    def test_cardputer_framebuffer_is_closed_and_reopened(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "LCD_Config.py"
            shutil.copyfile(ROOT / source.name, source)
            source.with_name("gui_conf.json").write_text('{"DISPLAY": {"type": "CARDPUTER_320"}}')
            fb = Path(folder) / "fb-test"
            fb.write_bytes(bytes(320 * 170 * 2))
            with patch.dict(os.environ, {"RJ_FB_DEVICE": str(fb)}):
                spec = importlib.util.spec_from_file_location("fb_config", source)
                config = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(config)
            config.GPIO_Init()
            original = config._fb_mmap
            with config.quartermaster_display([]):
                self.assertTrue(original.closed)
                self.assertIsNone(config._fb_fd)
                with fb.open("r+b") as child_fb:
                    child_fb.write(b"QM")
            config.GPIO_Init()
            self.assertEqual(config._fb_mmap[:2], b"QM")
            with config.quartermaster_display([]):
                pass

    @unittest.skipUnless(hasattr(os, "geteuid") and os.geteuid() == 0, "needs a root Linux test process")
    def test_child_runs_nonroot_and_writes_only_in_its_home(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            path.chmod(0o711)
            home = path / "home"
            home.mkdir()
            uid = gid = 31019
            os.chown(home, uid, gid)
            script = path / "quartermaster"
            script.write_text("#!/usr/bin/python3\nimport json, os\nfrom pathlib import Path\n"
                              "Path('result').write_text(json.dumps([os.getuid(), os.getgid(), os.getgroups(), "
                              "str(Path.home()), str(Path.cwd()), os.getenv('PYTHONPATH')]))\n")
            script.chmod(0o755)
            user = SimpleNamespace(pw_name="builder", pw_uid=uid, pw_gid=gid, pw_dir=str(home), pw_shell="/bin/sh")
            with (patch.dict(os.environ, {"RJ_QUARTERMASTER_USER": "builder", "PYTHONPATH": "/root/Raspyjack"}),
                  patch.object(launcher, "CARDPUTER", str(script)), patch.object(launcher.pwd, "getpwall", return_value=[user]),
                  patch.object(os, "getgrouplist", return_value=[gid]), patch.object(launcher, "already_running", return_value=False)):
                command, options = launcher.prepare("CARDPUTER_320", "/dev/fb0")
            subprocess.run(command, **options, check=True)
            result = home / "result"
            self.assertEqual(result.stat().st_uid, uid)
            self.assertEqual(json.loads(result.read_text()), [uid, gid, [gid], str(home), str(home), None])

    def test_parent_waits_with_display_locked_then_restores_menu_on_error(self):
        lock, drawing = threading.Event(), threading.Lock()
        events = []

        @contextlib.contextmanager
        def handoff(pins):
            self.assertTrue(lock.is_set() and drawing.locked())
            events.append("release")
            try:
                yield
            finally:
                events.append("reclaim")

        def run(*args, **kwargs):
            self.assertTrue(lock.is_set() and drawing.locked())
            events.append("run")
            raise OSError("launch failed")

        def track(name):
            return lambda *args: events.append(name)
        namespace = dict(LCD=SimpleNamespace(display_type="CARDPUTER_320"),
                         default=SimpleNamespace(payload_log="/tmp/payload.log"),
                         LCD_Config=SimpleNamespace(quartermaster_display=handoff, FB_DEVICE="/dev/fb1"), PINS={},
                         subprocess=Mock(run=run, SubprocessError=RuntimeError), screen_lock=lock, draw_lock=drawing,
                         _setup_gpio=track("reinit"), rj_input=SimpleNamespace(flush=track("flush")),
                         _wait_for_button_release=track("release keys"), _mark_user_activity=track("activity"),
                         RenderCurrentMenuOnce=track("menu"), mark_display_dirty=track("refresh"), Dialog=track("dialog"))
        namespace = menu_functions({"launch_quartermaster"}, **namespace)
        for answer in (False, True):
            events.clear()
            namespace["YNDialog"] = Mock(return_value=answer)
            namespace["Dialog_info"] = Mock()
            with patch.object(launcher, "prepare", return_value=([launcher.CARDPUTER], {})) as prepare, \
                 patch.object(launcher, "upgrade_target", return_value="cardputer"), patch.object(launcher, "install") as install:
                namespace["launch_quartermaster"]()
            namespace["YNDialog"].assert_called_once_with("Update", b="Quartermaster?")
            if answer:
                install.assert_called_once_with("cardputer", "/tmp/payload.log")
            else:
                install.assert_not_called()
            self.assertEqual(prepare.call_count, 2 if answer else 1)
            self.assertFalse(lock.is_set() or drawing.locked())
            self.assertEqual(events, ["release keys", "release", "run", "reclaim", "reinit", "flush", "release keys",
                                      "activity", "menu", "refresh", "dialog"])


if __name__ == "__main__":
    unittest.main()
