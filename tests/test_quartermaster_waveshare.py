"""Both HATs retain their working driver across setup, child errors and app exit."""

from contextlib import contextmanager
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
from unittest.mock import Mock, patch

# Load before temporary module dictionaries, as the actual LCD driver uses it.
importlib.import_module("numpy")

from test_quartermaster import ROOT, launcher, menu_functions


PROFILES = (("ST7735_128", 128), ("ST7789_240", 240))
PINS = dict(zip(launcher.HAT_KEYS, (6, 19, 5, 26, 13, 21, 20, 16)))


@contextmanager
def real_panel(folder, display, flip=False):
    """Load the shipped LCD modules with fake SPI/GPIO, not a substitute renderer."""
    folder = Path(folder)
    for name in ("LCD_Config.py", "LCD_1in44.py"):
        shutil.copyfile(ROOT / name, folder / name)
    (folder / "gui_conf.json").write_text(json.dumps({"DISPLAY": {"type": display, "flip": flip}}))
    gpio, spi = Mock(), Mock()
    gpio.cleanup.side_effect = AssertionError("The shared display must keep its GPIO pins")
    spi.close.side_effect = AssertionError("The shared display must keep its SPI device")
    with patch.dict(sys.modules, {"RPi": SimpleNamespace(GPIO=gpio), "RPi.GPIO": gpio,
                                   "spidev": SimpleNamespace(SpiDev=Mock(return_value=spi))}):
        modules = {}
        for name in ("LCD_Config", "LCD_1in44"):
            spec = importlib.util.spec_from_file_location(name, folder / (name + ".py"))
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            modules[name] = module
            if name == "LCD_Config":
                config_patch = patch.dict(sys.modules, {name: module})
                config_patch.start()
        try:
            panel = modules["LCD_1in44"].LCD()
            with patch.object(modules["LCD_1in44"].time, "sleep"):
                panel.LCD_Init(modules["LCD_1in44"].SCAN_DIR_DFT)
            spi.reset_mock()
            gpio.output.reset_mock()
            yield panel, gpio, spi
        finally:
            config_patch.stop()


class WaveshareTests(unittest.TestCase):
    def test_missing_bridge_never_reaches_the_legacy_gpio_cleanup(self):
        for display, _ in PROFILES:
            with self.subTest(display=display), tempfile.TemporaryDirectory() as folder, \
                    real_panel(folder, display) as (panel, gpio, spi):
                menu = menu_functions({"launch_quartermaster"}, LCD=panel, LCD_Config=sys.modules["LCD_Config"],
                                      PINS=PINS, Dialog=Mock(), Dialog_info=Mock(), subprocess=subprocess,
                                      screen_lock=threading.Event(), draw_lock=threading.Lock(),
                                      _wait_for_button_release=Mock(), _setup_gpio=Mock())
                with patch.object(launcher, "prepare", return_value=([launcher.DIY], {})), \
                        patch.object(launcher, "upgrade_target", return_value=None), \
                        patch.object(launcher, "HAT_LINK", Path(folder) / "missing.py"), \
                        patch.object(launcher.subprocess, "run", return_value=SimpleNamespace(
                            returncode=0, stdout="quartermaster-pi\tinstalled")) as run:
                    menu["launch_quartermaster"]()
                self.assertEqual(run.call_count, 1)  # Package identity only; never the app.
                gpio.cleanup.assert_not_called()
                spi.close.assert_not_called()
                menu["_setup_gpio"].assert_not_called()
                menu["Dialog"].assert_called_once_with("Pi display link missing.\nReinstall Pi package.")
                self.assertFalse(menu["screen_lock"].is_set() or menu["draw_lock"].locked())

    def test_bad_pi_installation_never_releases_the_working_display(self):
        for display, _ in PROFILES:
            for failure in ("Pi package missing.", "Pi display link missing.", "Pi display link failed."):
                menu = menu_functions({"launch_quartermaster"}, LCD=Mock(display_type=display),
                                      LCD_Config=Mock(), Dialog=Mock(), Dialog_info=Mock(),
                                      screen_lock=threading.Event(), draw_lock=threading.Lock())
                with self.subTest(display=display, failure=failure), \
                        patch.object(launcher, "prepare", return_value=([launcher.DIY], {})), \
                        patch.object(launcher, "upgrade_target", return_value=None), \
                        patch.object(launcher, "check_hat", side_effect=launcher.LaunchError(failure)), \
                        patch.object(launcher, "run_hat") as child:
                    menu["launch_quartermaster"]()
                child.assert_not_called()
                menu["LCD_Config"].quartermaster_display.assert_not_called()
                menu["LCD"].LCD_ShowImage.assert_not_called()
                menu["Dialog"].assert_called_once_with(failure)
                self.assertFalse(menu["screen_lock"].is_set() or menu["draw_lock"].locked())

    def test_pi_preflight_checks_package_identity_and_import_as_the_login_user(self):
        options = {"env": {"HOME": "/home/test", "PATH": "/usr/bin:/bin"}, "user": 1001,
                   "group": 1002, "extra_groups": [1002, 20], "cwd": "/home/test", "stdin": subprocess.DEVNULL}
        for identity in ("quartermaster installed", "quartermaster-pi config-files", ""):
            with self.subTest(identity=identity), \
                    patch.object(launcher.subprocess, "run", return_value=SimpleNamespace(returncode=0, stdout=identity)) as run:
                with self.assertRaisesRegex(launcher.LaunchError, "Pi package missing"):
                    launcher.check_hat(options)
                self.assertEqual(run.call_count, 1)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "quartermaster/ui/hat_link.py"
            with patch.object(launcher, "HAT_LINK", path):
                identity = SimpleNamespace(returncode=0, stdout="quartermaster-pi\tinstalled")
                with patch.object(launcher.subprocess, "run", return_value=identity) as run:
                    with self.assertRaisesRegex(launcher.LaunchError, "link missing"):
                        launcher.check_hat(options)
                    self.assertEqual(run.call_count, 1)
                path.parent.mkdir(parents=True)
                path.touch()
                for code in (0, 1):
                    result = SimpleNamespace(returncode=code, stderr="ImportError: missing dependency")
                    with patch.object(launcher.subprocess, "run", side_effect=[identity, result]) as run:
                        if code:
                            with self.assertRaisesRegex(launcher.LaunchError, "link failed"):
                                launcher.check_hat(options)
                        else:
                            launcher.check_hat(options)
                        args, kwargs = run.call_args
                        self.assertEqual(args[0][:3], ["/usr/bin/python3", "-I", "-c"])
                        for key, value in options.items():
                            self.assertEqual(kwargs[key], value)
                        self.assertEqual(kwargs["timeout"], 20)
                with patch.object(launcher.subprocess, "run", side_effect=subprocess.TimeoutExpired("dpkg-query", 5)):
                    with self.assertRaisesRegex(launcher.LaunchError, "timed out"):
                        launcher.check_hat(options)

    def test_startup_timeout_or_cancel_reaps_child_and_retains_menu_on_both_hats(self):
        for display, _ in PROFILES:
            for cancel in (False, True):
                panel = Mock(display_type=display)
                children = []
                real_popen = subprocess.Popen

                def spawn(*args, **kwargs):
                    child = real_popen(*args, **kwargs)
                    children.append(child)
                    return child

                with patch.object(launcher, "HatKeys", return_value=Mock(**{"poll.return_value": b"\x05" if cancel else b""})), \
                        patch.object(launcher.subprocess, "Popen", side_effect=spawn), \
                        self.assertRaisesRegex(launcher.LaunchError, "cancelled" if cancel else "No display frame"):
                    launcher.run_hat([sys.executable, "-c", "import time; time.sleep(60)"], {"env": {}},
                                     panel, PINS, lambda pin: True, startup=0.04)
                self.assertIsNotNone(children[0].poll())
                panel.LCD_ShowImage.assert_not_called()

    def test_preflight_imports_the_actual_pi_bridge_and_detects_broken_dependencies(self):
        app = Path(os.environ.get("RJ_QUARTERMASTER_TEST_APP", ROOT / "vendor/quartermaster"))
        actual_run = subprocess.run

        def run(args, **kwargs):
            if args[0] == "/usr/bin/dpkg-query":
                return SimpleNamespace(returncode=0, stdout="quartermaster-pi\tinstalled")
            # The test interpreter supplies the same dependencies as the package's
            # system interpreter. Only dpkg's installed database is synthetic.
            return actual_run([sys.executable, *args[1:]], **kwargs)

        with tempfile.TemporaryDirectory() as folder:
            options = {"env": {"HOME": folder, "PATH": "/usr/bin:/bin"}, "cwd": folder,
                       "stdin": subprocess.DEVNULL}
            with patch.object(launcher, "HAT_LINK", app / "quartermaster/ui/hat_link.py"), \
                    patch.object(launcher.subprocess, "run", side_effect=run):
                launcher.check_hat(options)
            broken = Path(folder) / "quartermaster/ui/hat_link.py"
            broken.parent.mkdir(parents=True)
            broken.write_text("import dependency_that_is_not_installed\n")
            with patch.object(launcher, "HAT_LINK", broken), \
                    patch.object(launcher.subprocess, "run", side_effect=run):
                with self.assertRaisesRegex(launcher.LaunchError, "link failed"):
                    launcher.check_hat(options)

    def test_back_is_forwarded_after_a_frame_and_does_not_kill_an_active_app(self):
        from PIL import Image

        for display, side in PROFILES:
            host, child = socket.socketpair()
            with host, child:
                # One complete frame, then no changes: a static menu or recording
                # is allowed to remain still, and Back must go to the child.
                panel = Mock(display_type=display)
                keys = Mock(**{"poll.side_effect": [b"", b"\x05", b""]})
                ready = threading.Event()

                def peer():
                    child.sendall(Image.new("RGB", (side, side), "gold").tobytes())
                    self.assertEqual(child.recv(1), b"\x05")
                    ready.set()
                    child.close()

                worker = threading.Thread(target=peer)
                worker.start()
                # Polls while a large frame is being assembled may be numerous.
                keys.poll.side_effect = lambda now: b"\x05" if panel.LCD_ShowImage.called else b""
                launcher._frames(host, panel, keys, startup=1)
                worker.join(1)
                self.assertTrue(ready.is_set())
                self.assertFalse(worker.is_alive())
                panel.LCD_ShowImage.assert_called_once()

    def test_mixed_driver_api_failure_returns_to_the_menu_without_gpio_takeover(self):
        for display, _ in PROFILES:
            panel = Mock(display_type=display)
            panel.LCD_ShowImage.side_effect = TypeError("unexpected keyword argument 'mirror'")
            menu = menu_functions({"launch_quartermaster"}, LCD=panel, LCD_Config=Mock(), PINS=PINS,
                                  image=object(), GPIO=Mock(), subprocess=subprocess,
                                  screen_lock=threading.Event(), draw_lock=threading.Lock(),
                                  _setup_gpio=Mock(), rj_input=Mock(), _wait_for_button_release=Mock(),
                                  _mark_user_activity=Mock(), RenderCurrentMenuOnce=Mock(),
                                  mark_display_dirty=Mock(), Dialog=Mock(), Dialog_info=Mock())
            with patch.object(launcher, "prepare", return_value=([launcher.DIY], {})), \
                    patch.object(launcher, "upgrade_target", return_value=None), \
                    patch.object(launcher, "check_hat"), patch.object(launcher, "run_hat") as run:
                menu["launch_quartermaster"]()
            run.assert_not_called()
            menu["_setup_gpio"].assert_not_called()
            menu["LCD_Config"].quartermaster_display.assert_not_called()
            menu["RenderCurrentMenuOnce"].assert_called_once()
            menu["Dialog"].assert_called_once()
            self.assertFalse(menu["screen_lock"].is_set() or menu["draw_lock"].locked())

    def test_real_pi_app_and_lcd_driver_render_and_quit_twice_on_each_hat(self):
        app = Path(os.environ.get("RJ_QUARTERMASTER_TEST_APP", ROOT / "vendor/quartermaster"))
        child = ROOT / "tests/fixtures/quartermaster_hat_child.py"
        for display, side in PROFILES:
            for flip in (False, True):
                with self.subTest(display=display, flip=flip), tempfile.TemporaryDirectory() as folder, \
                        real_panel(folder, display, flip) as (panel, gpio, spi):
                    for attempt in range(2):
                        started, frames = [], []
                        original = panel.LCD_ShowImage

                        def draw(image, *args, **kwargs):
                            frames.append(image.copy())
                            if not started:
                                started.append(time.monotonic())
                            return original(image, *args, **kwargs)

                        began = time.monotonic()

                        def read(pin):
                            if time.monotonic() - began > 12:
                                raise AssertionError("The synthetic app did not return")
                            if not started:
                                return True
                            elapsed = time.monotonic() - started[0]
                            # Back -> choose Quit -> confirm, through the live GPIO mapping.
                            for lo, hi, name in ((.20, .30, "KEY2_PIN"), (.55, .65, "KEY_RIGHT_PIN"),
                                                 (.90, 1.00, "KEY_PRESS_PIN")):
                                if lo <= elapsed < hi and pin == PINS[name]:
                                    return False
                            return True

                        env = {"HOME": folder, "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8",
                               "RJ_QUARTERMASTER_TEST_APP": str(app)}
                        with patch.object(panel, "LCD_ShowImage", side_effect=draw):
                            code = launcher.run_hat([sys.executable, str(child), launcher.HATS[display]],
                                                     {"env": env, "cwd": folder}, panel, PINS, read, startup=10)
                        self.assertEqual(code, 0)
                        self.assertGreaterEqual(len(frames), 3)
                        self.assertTrue(all(frame.size == (side, side) and frame.getbbox() for frame in frames))
                        gpio.cleanup.assert_not_called()
                        spi.close.assert_not_called()
                        self.assertTrue(spi.writebytes.called)
                        # There is no backlight/panel reset after its initial setup.
                        self.assertNotIn(24, [call.args[0] for call in gpio.output.call_args_list])

    @unittest.skipUnless(shutil.which("dpkg") and shutil.which("bash"), "Debian shell/package tools")
    def test_repair_reinstalls_equal_version_but_never_downgrades_or_removes_other_variant(self):
        source = (ROOT / "scripts/install_quartermaster.sh").read_text()
        for target in ("pi", "cardputer"):
            for version, repair, other, missing, expected, install, before, after in (
                    ("1.5.7", False, False, False, 0, False, 0, 0), ("1.5.7", True, False, False, 0, True, 0, 0),
                    ("1.5.8", True, False, False, 1, False, 0, 0), ("1.5.8", False, False, False, 0, False, 0, 0),
                    ("1.5.6", True, False, False, 0, True, 0, 0), ("1.5.7", True, True, False, 1, False, 0, 0),
                    ("1.5.8", True, False, True, 1, False, 0, 0), ("1.5.8", False, False, True, 1, False, 0, 0),
                    ("1.5.7", False, False, True, 0, True, 0, 0),
                    ("1.5.6", True, False, False, 73, False, 73, 0),
                    ("1.5.6", True, False, False, 74, False, 74, 0),
                    ("1.5.6", True, False, False, 75, True, 0, 75),
                    ("1.5.6", True, False, False, 74, True, 0, 74),
                    ("1.5.7", False, False, False, 75, False, 75, 0),
                    ("1.5.7", False, False, False, 74, False, 74, 0)):
                with self.subTest(target=target, version=version, repair=repair, other=other, missing=missing,
                                  before=before, after=after), \
                        tempfile.TemporaryDirectory() as folder:
                    root = Path(folder)
                    commands = root / "bin"
                    commands.mkdir()
                    app = root / "launcher"
                    if not missing:
                        app.touch(mode=0o755)
                    package = "quartermaster-pi" if target == "pi" else "quartermaster"

                    def tool(name, program):
                        path = commands / name
                        path.write_text("#!/bin/sh\nset -eu\n" + program)
                        path.chmod(0o755)
                        return path

                    # Every mutating installer command is replaced before execution.
                    # Version comparisons still use Debian's real dpkg implementation.
                    builder = tool("python", 'case "$2" in *quartermaster_install_guard.py) '
                                   f'case "$3" in before|check) exit {before};; after) exit {after};; esac;; esac\n'
                                   'for out; do :; done\ntouch "$out/package.deb"\nprintf "%s\\n" "$out/package.deb"\n')
                    deb = tool("dpkg-deb", f'case "$3" in Package) echo {package};; Version) echo 1.5.7;; *) exit 99;; esac\n')
                    apt = tool("apt-get", f'printf "%s\\n" "$*" > "{root / "apt-call"}"\n'
                               f'touch "{app}"\nchmod 0755 "{app}"\n')
                    tool("id", "echo 0\n")
                    tool("dpkg-query", f'case "$*" in *Version*) echo {version};; '
                         f'*" {package}") echo installed;; *) echo {"installed" if other else "not-installed"};; esac\n')
                    scripts = root / "scripts"
                    scripts.mkdir()
                    (scripts / "quartermaster_install_guard.py").touch()
                    vendor = root / "vendor/quartermaster/tools"
                    vendor.mkdir(parents=True)
                    (vendor / "build_deb.py").touch()
                    script = source.replace("/usr/bin/python3", str(builder)).replace("/usr/bin/dpkg-deb", str(deb))
                    script = script.replace('"$(dpkg-deb ', '"$(' + str(deb) + " ")
                    script = script.replace("/usr/bin/apt-get", str(apt))
                    script = script.replace("launcher=/usr/bin/quartermaster", "launcher=" + str(app))
                    script = script.replace("launcher=/usr/share/APPLaunch/bin/quartermaster", "launcher=" + str(app))
                    path = scripts / "install_quartermaster.sh"
                    path.write_text(script)
                    env = dict(os.environ, PATH=str(commands) + ":/usr/bin:/bin")
                    args = ["/bin/bash", str(path), "--target", target] + (["--repair"] if repair else [])
                    result = subprocess.run(args, env=env, capture_output=True, text=True, timeout=10)
                    self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
                    self.assertEqual((root / "apt-call").exists(), install, result.stdout + result.stderr)
                    if install:
                        self.assertIn("--no-remove", (root / "apt-call").read_text())
                        self.assertIn("--reinstall", (root / "apt-call").read_text())


if __name__ == "__main__":
    unittest.main()
