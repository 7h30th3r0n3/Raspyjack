#!/usr/bin/env python3

import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import webui_mode  # noqa: E402


class WebuiModeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.config_path = pathlib.Path(self.tmp.name) / "gui_conf.json"

    def test_normalize_accepts_valid_modes(self):
        self.assertEqual(webui_mode.normalize_webui_mode("with-app"), "with-app")

    def test_normalize_trims_and_lowercases(self):
        self.assertEqual(webui_mode.normalize_webui_mode(" Off "), "off")

    def test_normalize_invalid_falls_back(self):
        for raw in (None, 123, "", "banana", ["off"]):
            with self.subTest(raw=raw):
                self.assertEqual(webui_mode.normalize_webui_mode(raw), "always")

    def test_read_missing_file_returns_default(self):
        self.assertEqual(webui_mode.read_webui_mode(str(self.config_path)), "always")

    def test_read_corrupt_json_returns_default(self):
        self.config_path.write_text("{not json", encoding="utf-8")
        self.assertEqual(webui_mode.read_webui_mode(str(self.config_path)), "always")

    def test_read_non_object_json_returns_default(self):
        self.config_path.write_text("[1, 2]", encoding="utf-8")
        self.assertEqual(webui_mode.read_webui_mode(str(self.config_path)), "always")

    def test_read_returns_configured_mode(self):
        self.config_path.write_text(json.dumps({"WEBUI_MODE": "off"}), encoding="utf-8")
        self.assertEqual(webui_mode.read_webui_mode(str(self.config_path)), "off")

    def test_merge_preserves_mode_from_existing_file(self):
        self.config_path.write_text(json.dumps({"WEBUI_MODE": "with-app"}), encoding="utf-8")
        merged = webui_mode.merge_webui_mode({"DISPLAY": {}}, str(self.config_path))
        self.assertEqual(merged["WEBUI_MODE"], "with-app")
        self.assertEqual(merged["DISPLAY"], {})

    def test_merge_without_file_uses_default(self):
        merged = webui_mode.merge_webui_mode({}, str(self.config_path))
        self.assertEqual(merged["WEBUI_MODE"], "always")


class WriteWebuiModeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.config_path = pathlib.Path(self.tmp.name) / "gui_conf.json"

    def test_write_preserves_other_keys(self):
        self.config_path.write_text(json.dumps({"DISPLAY": {"flip": True}, "WEBUI_MODE": "always"}), encoding="utf-8")
        webui_mode.write_webui_mode(str(self.config_path), "off")
        data = json.loads(self.config_path.read_text(encoding="utf-8"))
        self.assertEqual(data, {"DISPLAY": {"flip": True}, "WEBUI_MODE": "off"})

    def test_write_creates_missing_file(self):
        webui_mode.write_webui_mode(str(self.config_path), "with-app")
        self.assertEqual(json.loads(self.config_path.read_text(encoding="utf-8")), {"WEBUI_MODE": "with-app"})

    def test_write_rejects_invalid_mode_without_touching_file(self):
        self.config_path.write_text('{"A": 1}', encoding="utf-8")
        with self.assertRaises(ValueError):
            webui_mode.write_webui_mode(str(self.config_path), "banana")
        self.assertEqual(self.config_path.read_text(encoding="utf-8"), '{"A": 1}')

    def test_write_refuses_to_overwrite_corrupt_config(self):
        self.config_path.write_text("{not json", encoding="utf-8")
        with self.assertRaises(ValueError):
            webui_mode.write_webui_mode(str(self.config_path), "off")
        self.assertEqual(self.config_path.read_text(encoding="utf-8"), "{not json")

    @unittest.skipIf(os.name == "nt", "POSIX file modes")
    def test_write_keeps_config_private(self):
        webui_mode.write_webui_mode(str(self.config_path), "off")
        self.assertEqual(self.config_path.stat().st_mode & 0o777, 0o600)

    def test_write_leaves_no_temporary_file(self):
        webui_mode.write_webui_mode(str(self.config_path), "off")
        self.assertEqual([p.name for p in pathlib.Path(self.tmp.name).iterdir()], ["gui_conf.json"])


class ApplyWebuiModeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.config_path = str(pathlib.Path(self.tmp.name) / "gui_conf.json")
        self.calls = []

    def runner(self, returncode=0, stdout="", stderr=""):
        def run(command, **kwargs):
            self.calls.append(command)
            return subprocess.CompletedProcess(command, returncode, stdout, stderr)

        return run

    def test_ok_runs_script_with_mode_and_saves_config(self):
        status, detail = webui_mode.apply_webui_mode(
            "off", self.config_path, "/x/set_webui_mode.sh", run=self.runner(stdout="WebUI services mode: off\n")
        )
        self.assertEqual((status, detail), ("ok", "off"))
        self.assertEqual(self.calls, [["bash", "/x/set_webui_mode.sh", "off"]])
        self.assertEqual(webui_mode.read_webui_mode(self.config_path), "off")

    def test_fallback_is_reported_when_script_warns(self):
        stderr = f"set_webui_mode: raspyjack.service not found; 'with-app' needs systemd, {webui_mode.FALLBACK_MARKER}.\n"
        status, _detail = webui_mode.apply_webui_mode(
            "with-app", self.config_path, "/x/s.sh", run=self.runner(stderr=stderr)
        )
        self.assertEqual(status, "fallback")
        self.assertEqual(webui_mode.read_webui_mode(self.config_path), "with-app")

    def test_script_failure_is_reported_with_last_stderr_line(self):
        status, detail = webui_mode.apply_webui_mode(
            "off", self.config_path, "/x/s.sh", run=self.runner(returncode=1, stderr="first\nsystemctl failed for: caddy.service\n")
        )
        self.assertEqual(status, "error")
        self.assertEqual(detail, "systemctl failed for: caddy.service")

    def test_unwritable_config_is_an_error_and_script_is_not_run(self):
        pathlib.Path(self.config_path).write_text("{not json", encoding="utf-8")
        status, _detail = webui_mode.apply_webui_mode("off", self.config_path, "/x/s.sh", run=self.runner())
        self.assertEqual(status, "error")
        self.assertEqual(self.calls, [])

    def test_script_that_cannot_start_is_an_error(self):
        def run(command, **kwargs):
            raise FileNotFoundError("bash")

        status, _detail = webui_mode.apply_webui_mode("off", self.config_path, "/x/s.sh", run=run)
        self.assertEqual(status, "error")


SCRIPT = ROOT / "scripts" / "set_webui_mode.sh"
MANAGED_UNITS = (
    "raspyjack-device",
    "raspyjack-webui",
    "caddy",
    "raspyjack-caddy-autoconfig",
)


def _find_working_bash():
    candidates = [shutil.which("bash"), r"C:\Program Files\Git\bin\bash.exe", "/bin/bash"]
    for candidate in candidates:
        if not candidate:
            continue
        try:
            probe = subprocess.run([candidate, "-c", "exit 0"], capture_output=True, timeout=10)
        except (OSError, subprocess.SubprocessError):
            continue
        if probe.returncode == 0:
            return candidate
    return None


BASH = _find_working_bash()

FAKE_SYSTEMCTL = """#!/bin/bash
echo "$*" >> "$RJ_FAKE_LOG"
if [ "$1" = "is-active" ]; then
  echo "${RJ_FAKE_APP_STATE:-inactive}"
  [ "${RJ_FAKE_APP_STATE:-inactive}" = "active" ]
  exit $?
fi
if [ "$1" = "cat" ] && [ "$2" = "raspyjack.service" ]; then
  [ "${RJ_FAKE_NO_APP_UNIT:-0}" != "1" ]
  exit $?
fi
if [ "$1" = "cat" ] && [ "${RJ_FAKE_NO_MANAGED_UNITS:-0}" = "1" ]; then
  exit 1
fi
IFS='|' read -ra failures <<< "${RJ_FAKE_FAIL:-}"
for failure in "${failures[@]}"; do
  [ -n "$failure" ] && [ "$*" = "$failure" ] && exit 1
done
exit 0
"""


@unittest.skipUnless(BASH, "a working bash is required")
class SetWebuiModeScriptTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = pathlib.Path(self.tmp.name)
        self.systemd_dir = base / "systemd"
        self.systemd_dir.mkdir()
        self.log = base / "systemctl.log"
        self.log.write_text("", encoding="utf-8")
        self.gui_conf = base / "gui_conf.json"
        self.fake_systemctl = base / "fake-systemctl"
        self.fake_systemctl.write_text(FAKE_SYSTEMCTL, encoding="utf-8", newline="\n")
        # The script execs this path directly ("$SYSTEMCTL" ...), so it must be
        # executable; without +x every call failed (permission denied), was
        # swallowed, and no drop-ins were ever written.
        self.fake_systemctl.chmod(0o755)

    def run_script(
        self, *args, app_active=False, app_state=None, app_unit_exists=True, fail=(), managed_units_exist=True
    ):
        env = dict(os.environ)
        env["RJ_FAKE_NO_APP_UNIT"] = "0" if app_unit_exists else "1"
        env["RJ_FAKE_NO_MANAGED_UNITS"] = "0" if managed_units_exist else "1"
        env["RJ_FAKE_FAIL"] = "|".join(fail)
        env.update(
            {
                "RJ_SYSTEMCTL": self.fake_systemctl.as_posix(),
                "RJ_SYSTEMD_DIR": self.systemd_dir.as_posix(),
                "RJ_GUI_CONF": self.gui_conf.as_posix(),
                "RJ_APP_DIR": ROOT.as_posix(),
                "RJ_PYTHON": pathlib.Path(sys.executable).as_posix(),
                "RJ_FAKE_LOG": self.log.as_posix(),
                "RJ_FAKE_APP_STATE": app_state or ("active" if app_active else "inactive"),
            }
        )
        return subprocess.run(
            [BASH, SCRIPT.as_posix(), *args], env=env, capture_output=True, text=True, timeout=60
        )

    def log_lines(self):
        return self.log.read_text(encoding="utf-8").splitlines()

    def dropin(self, unit):
        return self.systemd_dir / f"{unit}.service.d" / "mode.conf"

    def seed_dropins(self):
        for unit in (*MANAGED_UNITS, "raspyjack"):
            path = self.dropin(unit)
            path.parent.mkdir()
            path.write_text("[Unit]\nPartOf=raspyjack.service\n", encoding="utf-8")

    def test_always_removes_dropins_and_enables_all(self):
        self.seed_dropins()
        result = self.run_script("always")
        self.assertEqual(result.returncode, 0, result.stderr)
        for unit in (*MANAGED_UNITS, "raspyjack"):
            self.assertFalse(self.dropin(unit).exists(), unit)
        lines = self.log_lines()
        for unit in MANAGED_UNITS:
            self.assertIn(f"enable --now {unit}.service", lines)

    def test_with_app_writes_partof_and_wants(self):
        result = self.run_script("with-app")
        self.assertEqual(result.returncode, 0, result.stderr)
        for unit in MANAGED_UNITS:
            self.assertIn("PartOf=raspyjack.service", self.dropin(unit).read_text(encoding="utf-8"))
        wants = self.dropin("raspyjack").read_text(encoding="utf-8")
        for unit in MANAGED_UNITS:
            self.assertIn(f"{unit}.service", wants)
        self.assertIn("Wants=", wants)
        lines = self.log_lines()
        for unit in MANAGED_UNITS:
            self.assertIn(f"disable {unit}.service", lines)
        self.assertFalse([line for line in lines if line.startswith("enable")])
        self.assertFalse([line for line in lines if line.startswith("start")])

    def test_with_app_starts_services_when_app_active(self):
        result = self.run_script("with-app", app_active=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = self.log_lines()
        for unit in MANAGED_UNITS:
            self.assertIn(f"start {unit}.service", lines)

    def test_with_app_stops_services_when_app_inactive(self):
        result = self.run_script("with-app", app_active=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = self.log_lines()
        for unit in MANAGED_UNITS:
            self.assertIn(f"stop {unit}.service", lines)

    def test_fallback_warning_carries_the_marker_the_menu_looks_for(self):
        result = self.run_script("with-app", app_unit_exists=False)
        self.assertIn(webui_mode.FALLBACK_MARKER, result.stderr)

    def test_with_app_binds_and_orders_after_app(self):
        self.assertEqual(self.run_script("with-app").returncode, 0)
        for unit in MANAGED_UNITS:
            content = self.dropin(unit).read_text(encoding="utf-8")
            self.assertIn("BindsTo=raspyjack.service", content, unit)
            self.assertIn("After=raspyjack.service", content, unit)

    def test_with_app_falls_back_to_always_without_app_unit(self):
        result = self.run_script("with-app", app_unit_exists=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("raspyjack.service", result.stderr)
        for unit in (*MANAGED_UNITS, "raspyjack"):
            self.assertFalse(self.dropin(unit).exists(), unit)
        lines = self.log_lines()
        for unit in MANAGED_UNITS:
            self.assertIn(f"enable --now {unit}.service", lines)

    def test_off_stops_dependents_before_the_device_server(self):
        self.assertEqual(self.run_script("off").returncode, 0)
        order = [
            line.split()[-1]
            for line in self.log_lines()
            if line.startswith("disable --now")
        ]
        self.assertEqual(order[-1], "raspyjack-device.service")
        self.assertLess(order.index("caddy.service"), order.index("raspyjack-webui.service"))

    def test_failed_unit_is_reported_but_others_still_processed(self):
        result = self.run_script("always", fail=("enable --now caddy.service",))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("caddy.service", result.stderr)
        self.assertIn("enable --now raspyjack-caddy-autoconfig.service", self.log_lines())

    def test_with_app_treats_activating_app_as_running(self):
        result = self.run_script("with-app", app_state="activating")
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = self.log_lines()
        for unit in MANAGED_UNITS:
            self.assertIn(f"start {unit}.service", lines)
            self.assertNotIn(f"stop {unit}.service", lines)

    def test_with_app_without_managed_units_writes_no_app_dropin(self):
        result = self.run_script("with-app", managed_units_exist=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(self.dropin("raspyjack").exists())

    def test_with_app_fails_when_dropins_cannot_be_written(self):
        blocker = pathlib.Path(self.tmp.name) / "not-a-directory"
        blocker.write_text("", encoding="utf-8")
        self.systemd_dir = blocker
        result = self.run_script("with-app")
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("WebUI services mode", result.stdout)

    def test_off_disables_now(self):
        self.seed_dropins()
        result = self.run_script("off")
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = self.log_lines()
        for unit in MANAGED_UNITS:
            self.assertIn(f"disable --now {unit}.service", lines)
            self.assertFalse(self.dropin(unit).exists(), unit)

    def test_no_argument_reads_gui_conf(self):
        self.gui_conf.write_text(json.dumps({"WEBUI_MODE": "off"}), encoding="utf-8")
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("disable --now raspyjack-webui.service", self.log_lines())

    def test_no_argument_without_gui_conf_behaves_as_always(self):
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("enable --now raspyjack-webui.service", self.log_lines())

    def test_invalid_argument_exits_nonzero_and_writes_nothing(self):
        result = self.run_script("banana")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.log_lines(), [])
        self.assertEqual(list(self.systemd_dir.iterdir()), [])

    def test_roundtrip_leaves_no_orphans(self):
        self.assertEqual(self.run_script("with-app").returncode, 0)
        self.assertEqual(self.run_script("always").returncode, 0)
        self.assertEqual(list(self.systemd_dir.rglob("mode.conf")), [])
        self.assertEqual(list(self.systemd_dir.iterdir()), [])


class InstallerWiringTests(unittest.TestCase):
    UNCONDITIONAL = (
        "enable --now raspyjack-device.service",
        "enable --now raspyjack-webui.service",
        "enable --now caddy.service",
    )

    def assert_wired(self, path):
        text = path.read_text(encoding="utf-8")
        for needle in self.UNCONDITIONAL:
            self.assertNotIn(needle, text, f"{path.name} still has '{needle}'")
        self.assertIn("set_webui_mode.sh", text)

    def test_installer_has_no_unconditional_enable_now(self):
        self.assert_wired(ROOT / "install_raspyjack.sh")

    def test_postinst_has_no_unconditional_enable_now(self):
        self.assert_wired(ROOT / "scripts" / "packaging" / "postinst")

    def test_installer_autoconfig_skip_check_does_not_depend_on_enabled_state(self):
        text = (ROOT / "install_raspyjack.sh").read_text(encoding="utf-8")
        self.assertNotIn("is-enabled raspyjack-caddy-autoconfig", text)

    def test_installer_downgrades_tls_status_when_caddy_is_not_running(self):
        text = (ROOT / "install_raspyjack.sh").read_text(encoding="utf-8")
        applied = text[text.index("set_webui_mode.sh"):]
        self.assertIn("is-active --quiet caddy.service", applied)
        self.assertIn("TLS_SETUP_OK=0", applied)

    def test_direct_autoconfig_run_is_skipped_in_off_mode(self):
        for path, marker in (
            (ROOT / "scripts" / "packaging" / "postinst", "raspyjack-caddy-autoconfig.sh >/dev/null"),
            (ROOT / "install_raspyjack.sh", "sudo /usr/local/sbin/raspyjack-caddy-autoconfig.sh"),
        ):
            lines = path.read_text(encoding="utf-8").splitlines()
            index = next(i for i, line in enumerate(lines) if marker in line)
            guard = lines[index - 1]
            self.assertIn("webui_mode.py", guard, path.name)
            self.assertIn('"off"', guard, path.name)

    def test_postinst_does_not_hide_script_warnings(self):
        text = (ROOT / "scripts" / "packaging" / "postinst").read_text(encoding="utf-8")
        line = next(l for l in text.splitlines() if "set_webui_mode.sh" in l and l.lstrip().startswith("bash"))
        self.assertNotIn("2>&1", line)
        self.assertNotIn("/dev/null", line)

    def test_build_syntax_check_covers_webui_mode(self):
        text = (ROOT / "scripts" / "packaging" / "build.sh").read_text(encoding="utf-8")
        self.assertIn("webui_mode.py", text)


class MenuWiringTests(unittest.TestCase):
    def test_system_menu_exposes_the_three_modes(self):
        text = (ROOT / "raspyjack.py").read_text(encoding="utf-8")
        system_menu = text[text.index('"af": ('):text.index('"ah": (')]
        self.assertIn('[" WebUI services"', system_menu)
        for mode in ("always", "with-app", "off"):
            self.assertIn(f'partial(SetWebuiMode, "{mode}")', system_menu)
        self.assertIn("ShowWebuiMode", system_menu)

    def test_every_webui_menu_label_has_an_icon(self):
        icons = json.loads((ROOT / "menu_icons.json").read_text(encoding="utf-8"))["submenus"]
        text = (ROOT / "raspyjack.py").read_text(encoding="utf-8")
        system_menu = text[text.index('"af": ('):text.index('"ah": (')]
        labels = re.findall(r'\[("[^"]+"),\s', system_menu)
        self.assertGreaterEqual(len(labels), 7)
        for label in labels:
            self.assertTrue(icons.get(json.loads(label)), f"no icon for {label}")

    def test_every_mode_has_an_on_screen_explanation(self):
        text = (ROOT / "raspyjack.py").read_text(encoding="utf-8")
        descriptions = text[text.index("WEBUI_MODE_DESCRIPTIONS = {"):text.index("def SetWebuiMode")]
        for mode in ("always", "with-app", "off"):
            self.assertIn(f'"{mode}":', descriptions)
        self.assertIn("WEBUI_MODE_DESCRIPTIONS[mode]", text)

    def test_webui_dialogs_hold_the_screen_instead_of_returning_at_once(self):
        text = (ROOT / "raspyjack.py").read_text(encoding="utf-8")
        handlers = text[text.index("def SetWebuiMode"):text.index("def Restart():")]
        self.assertNotIn("wait=True, timeout", handlers)
        self.assertNotIn('Dialog("Applying', handlers)
        self.assertIn("wait=False, timeout", handlers)


class RestartUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        secret = tempfile.NamedTemporaryFile(prefix="rj_test_secret_", delete=False)
        secret.write(b"test-secret\n")
        secret.close()
        cls.secret_path = secret.name
        cls.previous_secret_env = os.environ.get("RJ_WEB_AUTH_SECRET_FILE")
        os.environ["RJ_WEB_AUTH_SECRET_FILE"] = secret.name
        import web_server

        cls.web_server = web_server

    @classmethod
    def tearDownClass(cls):
        if cls.previous_secret_env is None:
            os.environ.pop("RJ_WEB_AUTH_SECRET_FILE", None)
        else:
            os.environ["RJ_WEB_AUTH_SECRET_FILE"] = cls.previous_secret_env
        try:
            os.unlink(cls.secret_path)
        except OSError:
            pass

    def test_restart_ui_uses_no_block(self):
        responses = []
        with mock.patch.object(self.web_server.subprocess, "run") as run, mock.patch.object(
            self.web_server, "_json_response", lambda handler, payload, **kwargs: responses.append(payload)
        ):
            self.web_server.RaspyJackHandler._handle_system_restart_ui(object())
        self.assertEqual(run.call_args.args[0], ["systemctl", "restart", "--no-block", "raspyjack.service"])
        self.assertEqual(responses, [{"ok": True}])


if __name__ == "__main__":
    unittest.main()
