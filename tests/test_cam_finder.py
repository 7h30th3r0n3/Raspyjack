#!/usr/bin/env python3
"""Unit tests for cam_finder: iw-scan parsing + camera matching.

Also imports cam_finder and livecam_detector to guard against the
WardrivingScanner regression (they used to crash on import).
"""

import os
import sys
import unittest
from unittest.mock import MagicMock

sys.path.insert(0, os.path.abspath(os.path.join(__file__, "..", "..")))

_lcd = MagicMock()
_lcd.LCD_WIDTH = 128
_lcd.LCD_HEIGHT = 128
_lcd.SCAN_DIR_DFT = 0
for mod in ("RPi", "RPi.GPIO", "LCD_Config", "spidev"):
    sys.modules.setdefault(mod, MagicMock())
sys.modules["LCD_1in44"] = _lcd

# Only stub PIL when it is genuinely unavailable, so environments that have
# Pillow (e.g. CI) still use the real module and other tests are unaffected.
try:
    import PIL  # noqa: F401
except ImportError:
    sys.modules["PIL"] = MagicMock()
    sys.modules["PIL.Image"] = MagicMock()

from payloads.reconnaissance import cam_finder
from payloads.reconnaissance import livecam_detector  # noqa: F401  (import guard)

SAMPLE = """BSS 50:14:79:aa:bb:cc(on wlan0)
\tfreq: 2437
\tsignal: -42.00 dBm
\tSSID: Ring-Front-Door
BSS 00:11:22:33:44:55(on wlan0)
\tfreq: 5240
\tsignal: -70.00 dBm
\tSSID: Camden Apartments WiFi
BSS de:ad:be:ef:00:01(on wlan0)
\tfreq: 2412
\tsignal: -55.00 dBm
\tSSID: MyHomeNetwork
BSS a4:cf:12:00:00:99(on wlan0)
\tfreq: 2462
\tsignal: -61.00 dBm
\tSSID:
BSS 11:22:33:44:55:66(on wlan0)
\tfreq: 2412
\tsignal: -80.00 dBm
\tSSID: office-webcam-2
"""


class CamFinderParsing(unittest.TestCase):
    def test_parse_counts_and_fields(self):
        aps = cam_finder.parse_iw_scan(SAMPLE)
        self.assertEqual(len(aps), 5)
        first = aps[0]
        self.assertEqual(first["bssid"], "50:14:79:AA:BB:CC")
        self.assertEqual(first["ssid"], "Ring-Front-Door")
        self.assertEqual(first["signal"], -42)
        self.assertEqual(first["channel"], 6)

    def test_freq_to_channel(self):
        self.assertEqual(cam_finder._freq_to_channel(2412), 1)
        self.assertEqual(cam_finder._freq_to_channel(2437), 6)
        self.assertEqual(cam_finder._freq_to_channel(2484), 14)
        self.assertEqual(cam_finder._freq_to_channel(5240), 48)
        self.assertEqual(cam_finder._freq_to_channel("bad"), 0)


class CameraMatching(unittest.TestCase):
    def test_oui_match(self):
        self.assertEqual(cam_finder._is_camera_mac("50:14:79:AA:BB:CC"), "Ring")
        self.assertEqual(cam_finder._is_camera_mac("A4:CF:12:00:00:99"), "Hikvision")
        self.assertIsNone(cam_finder._is_camera_mac("DE:AD:BE:EF:00:01"))

    def test_ssid_match(self):
        self.assertEqual(cam_finder._is_camera_ssid("Ring-Front-Door"), "Ring")
        self.assertEqual(cam_finder._is_camera_ssid("office-webcam-2"), "Camera")

    def test_ssid_no_false_positive(self):
        # Regression: the old `"cam" in ssid.lower()` matched these.
        self.assertIsNone(cam_finder._is_camera_ssid("Camden Apartments WiFi"))
        self.assertIsNone(cam_finder._is_camera_ssid("Campus-Guest"))
        self.assertIsNone(cam_finder._is_camera_ssid("MyHomeNetwork"))
        self.assertIsNone(cam_finder._is_camera_ssid(""))

    def test_hidden_ssid_still_matches_by_oui(self):
        hits = []
        for ap in cam_finder.parse_iw_scan(SAMPLE):
            vendor = cam_finder._is_camera_mac(ap["bssid"]) or cam_finder._is_camera_ssid(ap["ssid"])
            if vendor:
                hits.append(ap["bssid"])
        self.assertIn("A4:CF:12:00:00:99", hits)   # Hikvision OUI, empty SSID
        self.assertIn("50:14:79:AA:BB:CC", hits)   # Ring
        self.assertIn("11:22:33:44:55:66", hits)   # webcam SSID
        self.assertNotIn("00:11:22:33:44:55", hits)  # Camden
        self.assertNotIn("DE:AD:BE:EF:00:01", hits)  # home network


if __name__ == "__main__":
    unittest.main()
