#!/usr/bin/env python3
"""Tests for the WEBUI_MODE setting (webui_mode.py and scripts/set_webui_mode.sh)."""

import json
import pathlib
import sys
import tempfile
import unittest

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


if __name__ == "__main__":
    unittest.main()
