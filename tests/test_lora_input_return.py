"""Test held-key recovery and the launcher -> recorder -> menu input handoff."""
import ast
from contextlib import nullcontext, redirect_stdout
import importlib.util
import io
import os
from pathlib import Path
import runpy
import select
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1]
PAYLOAD = "hardware/Evil-LORA-Tunnel.py"
BUTTONS = "examples/example_show_buttons.py"


def load_source(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def keyboard_reader():
    codes = types.SimpleNamespace(EV_KEY=1, EV_SYN=0, SYN_DROPPED=3, SYN_REPORT=0)
    with patch.dict(sys.modules, {"evdev": types.SimpleNamespace(ecodes=codes)}), \
            patch.object(threading.Thread, "start"):
        return load_source("test_evdev_reader", ROOT / "evdev_keys.py")


def event(code, value, kind=1):
    return types.SimpleNamespace(type=kind, code=code, value=value)


class PhysicalInputTest(unittest.TestCase):
    def test_cached_release_lost_and_exit_key_still_down(self):
        keys = keyboard_reader()
        device = keys._device = Mock()
        device.read_one.side_effect = [event(28, 1), None]
        device.active_keys.return_value = [1]  # Escape is physically held.
        keys._key_state[28] = True            # Enter release was missed.
        keys.reclaim_after_payload()
        self.assertFalse(keys.any_pressed())
        device.read.return_value = [event(1, 2), event(108, 1)]
        keys._read_events(device)
        self.assertEqual(keys.get_pressed_button(), "KEY_DOWN_PIN")
        device.read.return_value = [event(108, 0), event(1, 0), event(1, 1)]
        keys._read_events(device)
        self.assertEqual(keys.get_pressed_button(), "KEY3_PIN")

    def test_kernel_overrun_resyncs_on_the_next_report(self):
        keys = keyboard_reader()
        device = Mock()
        keys._key_state[28] = True
        device.active_keys.return_value = [106]
        device.read.return_value = [event(3, 0, 0), event(1, 1)]
        keys._read_events(device)
        device.read.return_value = [event(0, 0, 0)]
        keys._read_events(device)
        self.assertEqual(keys.get_pressed_button(), "KEY_RIGHT_PIN")
        self.assertFalse(keys.is_key_pressed(28))

    def test_disconnect_forgets_held_key_and_redetects_device(self):
        keys = keyboard_reader()
        first, second = Mock(), Mock()
        first.active_keys.return_value = second.active_keys.return_value = []
        first.read.return_value = [event(28, 1)]
        poll = iter(([first], OSError("disconnected"), None))

        def ready(*args):
            step = next(poll)
            if isinstance(step, OSError):
                self.assertTrue(keys.is_key_pressed(28))
                raise step
            if step is None:
                self.assertIs(keys._device, second)
                self.assertFalse(keys.is_key_pressed(28))
                raise KeyboardInterrupt
            return step, [], []

        with patch.object(keys, "_keyboard_path", side_effect=["event3", "event12"]), \
                patch.object(keys.evdev, "InputDevice", side_effect=[first, second], create=True) as opened, \
                patch.object(keys.os.path, "exists", return_value=False), \
                patch.object(keys.select, "select", side_effect=ready), patch.object(keys.time, "sleep"), \
                self.assertRaises(KeyboardInterrupt):
            keys._reader_loop()
        self.assertEqual([call.args[0] for call in opened.call_args_list], ["event3", "event12"])
        first.close.assert_called_once()
        second.close.assert_called_once()


def launcher_functions(env, required=None):
    # raspyjack.py initializes the actual panel/network at import. Execute its
    # normal launcher and menu polling functions against injected peripherals.
    path = ROOT / "raspyjack.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    if required is None:
        required = {"exec_payload", "_restore_payload_menu", "_set_last_button", "getButton"}
    tree.body = [f for f in tree.body if isinstance(f, ast.FunctionDef) and f.name in required]
    exec(compile(tree, str(path), "exec"), env)


class MenuEntryTest(unittest.TestCase):
    def test_both_categories_launch_the_same_session_action(self):
        from evil_lora_tunnel import session

        payloads = ROOT / "payloads"
        env = {"default": types.SimpleNamespace(payload_path=str(payloads)), "os": os, "_flat_payload_map": {}}
        launcher_functions(env, {"list_payloads", "list_payloads_by_category", "_build_flat_payload_list"})
        categories = env["list_payloads_by_category"]()
        label = " Evil-LORA-Tunnel"
        self.assertEqual(env["_build_flat_payload_list"]().count(label), 1)
        self.assertEqual(env["_flat_payload_map"][label], os.path.normpath(PAYLOAD))
        for category in ("reconnaissance", "hardware"):
            with self.subTest(category=category):
                route = Path(category) / "Evil-LORA-Tunnel.py"
                self.assertIn(str(route), categories[category])
                # Exercise the real CLI without claiming the radio or changing a session.
                output = io.StringIO()
                args = [str(payloads / route), "--session-action", "sample", "wifi_csv", "relative.csv"]
                with (
                    patch.object(sys, "argv", args), redirect_stdout(output),
                    patch.object(session, "session_lock", return_value=nullcontext()),
                    patch.object(session, "attach", wraps=session.attach) as attach,
                    self.assertRaises(SystemExit) as stopped,
                ):
                    runpy.run_path(str(payloads / route), run_name="__main__")
                attach.assert_called_once_with(Path("sample"), "wifi_csv", "relative.csv")
                self.assertEqual(stopped.exception.code, 1)
                self.assertIn("Native capture must be an existing absolute file path", output.getvalue())


@unittest.skipUnless(sys.platform == "linux" and importlib.util.find_spec("PIL"), "Linux AF_UNIX and Pillow")
class LauncherHandoffTest(unittest.TestCase):
    def test_late_cleanup_keeps_the_new_owners_socket(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"RJ_INPUT_SOCK": folder + "/s"}):
            old = load_source("previous_ui_bridge", ROOT / "rj_input.py")
            current = load_source("current_ui_bridge", ROOT / "rj_input.py")
            try:
                inode = os.lstat(folder + "/s")
                old.stop_listener()
                self.assertTrue(os.path.samestat(inode, os.lstat(folder + "/s")))
            finally:
                old.stop_listener()
                current.stop_listener()

    def test_next_menu_input_after_each_exit_path(self):
        # Each child executes the real payload via exec_payload's python3 command.
        # Only the LCD, radio, GPS and input events are simulated.
        for case in ("normal", "cancel_region", "init_failure", "spawn_failure", "background"):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as folder:
                self.run_handoff(Path(folder), case)

    def run_handoff(self, folder, case):
        from evil_lora_tunnel import config, session

        (folder / "sitecustomize.py").write_text((Path(__file__).with_name("fixtures")
                                                 / "lora_input_peripherals.py").read_text(encoding="utf-8"))
        # __file__ anchors the recorder's loot directory; keep every session,
        # including active-worker discovery, out of a real installation.
        install = folder / "app"
        for filename in (PAYLOAD, BUTTONS):
            entry = install / "payloads" / filename
            entry.parent.mkdir(parents=True)
            shutil.copyfile(ROOT / "payloads" / filename, entry)
        sockpath = str(folder / "input.sock")
        env = {"PYTHONPATH": os.pathsep.join((str(folder), str(ROOT))), "RJ_INPUT_SOCK": sockpath,
               "RJ_GPIO_BACKEND": "evdev", "RJ_TEST_EXIT": case, "RJ_TEST_DIR": str(folder),
               "EVIL_LORA_TUNNEL_CONFIG": str(folder / "config.json")}
        with patch.dict(os.environ, env):
            if case == "background":
                config.set_value("region", "US")
            bridge = load_source("test_input_bridge", ROOT / "rj_input.py")
            self.addCleanup(bridge.stop_listener)
            keys = keyboard_reader()
            keys._device = Mock()
            keys._device.read_one.return_value = None
            keys._device.active_keys.return_value = [1]
            keys._key_state[28] = True
            gpio = Mock()
            gpio.input.side_effect = lambda key: 0 if keys.is_key_pressed(key) else 1
            state = dict(os=os, time=time, subprocess=subprocess, rj_input=bridge, _evdev=keys,
                         _HAS_EVDEV=True, _prev_key_state={28: True}, screen_lock=threading.Event(),
                         draw_lock=threading.Lock(), PINS={"KEY_DOWN_PIN": 108, "KEY3_PIN": 1},
                         _menu_filter_active=False, GPIO=gpio, LCD=Mock(width=320, height=170),
                         color=Mock(), draw=Mock(), m=Mock(), Dialog_info=Mock(),
                         default=types.SimpleNamespace(install_path=str(install), payload_path=str(install / "payloads"),
                                                       payload_log=str(folder / "payload.log")))
            for name in ("_write_payload_state", "_setup_gpio", "RenderCurrentMenuOnce", "_mark_user_activity",
                         "_log_virtual_consume", "_should_auto_lock", "_check_payload_request"):
                state[name] = Mock(return_value=None)
            launcher_functions(state)
            def check_error_dialog(*args, **kw):
                self.assertFalse(state["screen_lock"].is_set())
                self.assertTrue(bridge._listener_thread.is_alive())
                self.assertTrue(os.path.exists(sockpath))
                self.assertFalse(keys.any_pressed())
            state["Dialog_info"].side_effect = check_error_dialog
            old_listener = bridge._listener_thread
            bridge._held.add("KEY_PRESS_PIN")
            bridge._q.put("KEY_PRESS_PIN")
            run = subprocess.run
            try:
                # Bound the test if a real handoff regresses into a stuck menu.
                spawn = OSError("fixture spawn failure") if case == "spawn_failure" else lambda *a, **kw: run(*a, timeout=30, **kw)
                with patch.object(subprocess, "run", side_effect=spawn), \
                        redirect_stdout(io.StringIO()):
                    state["exec_payload"](PAYLOAD)
                log = (folder / "payload.log").read_text()
                self.assertEqual(state["Dialog_info"].called, case in ("init_failure", "spawn_failure"), log)
                self.assertFalse(state["screen_lock"].is_set())
                self.assertFalse(old_listener.is_alive())
                self.assertTrue(bridge._listener_thread.is_alive())
                self.assertEqual(bridge.get_held_buttons(), set())
                self.assertIsNone(bridge.get_virtual_button())
                self.assertFalse(keys.any_pressed())
                self.assertEqual(state["_prev_key_state"], {})
                self.assertEqual((folder / "cleaned").exists(), case != "spawn_failure", log)

                keys._device.read.return_value = [event(1, 2), event(108, 1)]
                keys._read_events(keys._device)
                self.assertEqual(state["getButton"](), "KEY_DOWN_PIN")
                with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sender:
                    sender.sendto(b'{"type":"input","button":"OK","state":"press"}', sockpath)
                deadline = time.monotonic() + 2
                while "KEY_PRESS_PIN" not in bridge.get_held_buttons() and time.monotonic() < deadline:
                    time.sleep(.01)
                self.assertIn("KEY_PRESS_PIN", bridge.get_held_buttons())
                self.assertEqual(state["getButton"](), "KEY_PRESS_PIN")
                state["Dialog_info"].reset_mock()
                with patch.dict(os.environ, {"RJ_TEST_EXIT": "next_payload"}), \
                        patch.object(subprocess, "run", side_effect=lambda *a, **kw: run(*a, timeout=30, **kw)), \
                        redirect_stdout(io.StringIO()):
                    state["exec_payload"](BUTTONS)
                log = (folder / "payload.log").read_text()
                self.assertFalse(state["Dialog_info"].called, log)
                self.assertEqual((folder / "next_frames").read_bytes(), b"xx", log)
                if case == "background":
                    directory = Path(config.load()["last_session"])
                    self.assertEqual(session.status(directory)["status"], "capturing", log)
            finally:
                bridge.stop_listener()
                if case == "background" and config.load()["last_session"]:
                    directory = Path(config.load()["last_session"])
                    data = session.status(directory)
                    if data["status"] in ("starting", "capturing"):
                        fd = os.pidfd_open(data["pid"])
                        try:
                            self.assertEqual(data["worker_identity"], session.process_identity(data["pid"]))
                            signal.pidfd_send_signal(fd, signal.SIGTERM)
                            self.assertTrue(select.select([fd], [], [], 5)[0], "recorder did not exit")
                        finally:
                            os.close(fd)
                        self.assertEqual(session.status(directory)["status"], "closed")
