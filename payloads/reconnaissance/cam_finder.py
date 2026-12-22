#!/usr/bin/env python3
"""
Cam Finder - find nearby WiFi security cameras.

Self-contained active scanner: uses `iw dev <iface> scan` (managed mode, no
monitor mode and no scapy), so it runs on any device that has a WiFi interface.
Access points are matched against known camera vendor OUIs and camera SSID
patterns, and the hits are shown on the LCD and saved to loot.

Controls:
  KEY1  - Rescan
  UP/DOWN - Scroll the list
  KEY3  - Exit
"""

import os
import sys
import re
import csv
import time
import subprocess
from datetime import datetime

sys.path.append(os.path.abspath(os.path.join(__file__, "..", "..", "..")))

import RPi.GPIO as GPIO
import LCD_1in44
import LCD_Config
from PIL import Image
from payloads._display_helper import ScaledDraw, scaled_font
from payloads._input_helper import get_button
from payloads._iface_helper import select_interface

PINS = {
    "UP": 6, "DOWN": 19, "LEFT": 5, "RIGHT": 26,
    "OK": 13, "KEY1": 21, "KEY2": 20, "KEY3": 16,
}
WIDTH, HEIGHT = LCD_1in44.LCD_WIDTH, LCD_1in44.LCD_HEIGHT
LOOT_DIR = "/root/Raspyjack/loot/cam_finder"

# ---------------------------------------------------------------------------
# Camera vendor OUIs
# Merged from ESP32 camera_scanner.cpp reference + original research
# ---------------------------------------------------------------------------
CAMERA_OUIS = {
    # ---- Flock Safety ----
    "58:8E:81": "Flock Safety", "CC:CC:CC": "Flock Safety",
    "EC:1B:BD": "Flock Safety", "90:35:EA": "Flock Safety",
    "04:0D:84": "Flock Safety", "F0:82:C0": "Flock Safety",
    "1C:34:F1": "Flock Safety", "38:5B:44": "Flock Safety",
    "94:34:69": "Flock Safety", "B4:E3:F9": "Flock Safety",
    "70:C9:4E": "Flock Safety", "3C:91:80": "Flock Safety",
    "D8:F3:BC": "Flock Safety", "80:30:49": "Flock Safety",
    "14:5A:FC": "Flock Safety", "74:4C:A1": "Flock Safety",
    "08:3A:88": "Flock Safety", "9C:2F:9D": "Flock Safety",
    "94:08:53": "Flock Safety", "E4:AA:EA": "Flock Safety",
    # ---- Ring (Amazon) ----
    "50:14:79": "Ring", "08:62:66": "Ring", "B4:79:A7": "Ring",
    "DC:4F:22": "Ring", "FC:E9:98": "Ring", "74:42:7F": "Ring",
    "48:02:2A": "Ring", "AC:9F:C3": "Ring", "64:9A:63": "Ring",
    "B0:72:BF": "Ring", "34:3E:A4": "Ring", "54:E0:19": "Ring",
    "5C:47:5E": "Ring", "90:48:6C": "Ring", "CC:3B:FB": "Ring",
    "C4:DB:AD": "Ring", "24:2B:D6": "Ring", "00:FC:8B": "Ring",
    "B0:09:DA": "Ring", "3C:24:F0": "Ring", "D4:03:DC": "Ring",
    "A0:3E:6B": "Ring", "90:A6:2F": "Ring",
    # ---- Blink (Amazon / Immedia) ----
    "3C:A0:70": "Blink", "70:AD:43": "Blink", "74:AB:93": "Blink",
    "50:DC:E7": "Blink", "68:37:E9": "Blink", "A0:02:DC": "Blink",
    "38:F7:3D": "Blink", "18:7F:88": "Blink", "34:D2:70": "Blink",
    "74:C6:3B": "Blink", "18:74:2E": "Blink", "FC:65:DE": "Blink",
    "B4:74:43": "Blink", "9C:76:13": "Blink",
    # ---- Amazon (generic Ring/Blink/Echo) ----
    "44:73:D6": "Amazon", "AC:63:BE": "Amazon",
    "E0:B9:4D": "Amazon", "FC:A1:83": "Amazon",
    # ---- Nest / Google ----
    "00:24:E4": "Nest", "18:B4:30": "Nest", "30:8C:FB": "Nest",
    "64:16:66": "Nest", "F4:F5:D8": "Nest", "F4:F5:E8": "Nest",
    # ---- Wyze ----
    "78:8B:77": "Wyze", "2C:AA:8E": "Wyze",
    "D0:3F:27": "Wyze", "7C:78:B2": "Wyze",
    # ---- Arlo (Netgear) ----
    "00:1F:7A": "Arlo", "00:0F:B5": "Arlo",
    "28:B3:71": "Arlo", "9C:34:26": "Arlo",
    "CC:40:D0": "Arlo", "84:38:35": "Arlo",
    # ---- Eufy (Anker) ----
    "8C:85:80": "Eufy", "98:8E:79": "Eufy",
    # ---- Hikvision ----
    "00:18:DD": "Hikvision", "C0:56:E3": "Hikvision",
    "4C:BD:8F": "Hikvision", "BC:AD:28": "Hikvision",
    "44:19:B6": "Hikvision", "C4:2F:90": "Hikvision",
    "A4:CF:12": "Hikvision",
    # ---- Dahua ----
    "3C:EF:8C": "Dahua", "A0:BD:1D": "Dahua", "E0:50:8B": "Dahua",
    # ---- Reolink ----
    "8C:85:90": "Reolink", "EC:71:DB": "Reolink", "B8:A4:4F": "Reolink",
    # ---- Amcrest ----
    "9C:8E:CD": "Amcrest",
    # ---- SimpliSafe ----
    "7C:64:56": "SimpliSafe",
    # ---- TP-Link (Tapo / Kasa cams) ----
    "A0:63:91": "TP-Link", "B0:4E:26": "TP-Link",
    "CC:32:E5": "TP-Link", "F4:F2:6D": "TP-Link",
    "60:32:B1": "TP-Link", "6C:5A:B0": "TP-Link",
    "54:AF:97": "TP-Link", "5C:62:8B": "TP-Link",
    # ---- Ubiquiti (UniFi Protect) ----
    "74:83:C2": "UniFi", "04:18:D6": "UniFi", "18:E8:29": "UniFi",
    "24:A4:3C": "UniFi", "44:D9:E7": "UniFi", "68:72:51": "UniFi",
    "68:D7:9A": "UniFi", "78:45:58": "UniFi", "80:2A:A8": "UniFi",
    "9C:05:D6": "UniFi", "AC:8B:A9": "UniFi", "B4:FB:E4": "UniFi",
    "DC:9F:DB": "UniFi", "E0:63:DA": "UniFi", "F4:92:BF": "UniFi",
    "FC:EC:DA": "UniFi", "24:5A:4C": "UniFi", "78:8A:20": "UniFi",
    # ---- Axis Communications ----
    "00:40:8C": "Axis", "AC:CC:8E": "Axis",
    # ---- Samsung SmartCam ----
    "D0:03:9B": "Samsung",
    # ---- FLIR ----
    "00:40:7F": "FLIR",
    # ---- Vivotek ----
    "00:02:D1": "Vivotek",
    # ---- Swann ----
    "7C:2E:BD": "Swann",
    # ---- Lorex ----
    "00:0E:8F": "Lorex",
    # ---- Logitech (Circle) ----
    "C4:AD:34": "Logitech",
    # ---- Foscam ----
    "C0:56:27": "Foscam",
}

# ---------------------------------------------------------------------------
# SSID patterns that indicate a camera device (case-insensitive substring)
# Merged from ESP32 camera_scanner.cpp camera_ssid_patterns[]
# ---------------------------------------------------------------------------
CAMERA_SSID_PATTERNS = [
    ("ring-", "Ring"), ("ring_", "Ring"), ("ring setup", "Ring"),
    ("blink-", "Blink"), ("blinkcam-", "Blink"), ("blink_up-", "Blink"),
    ("blink setup", "Blink"),
    ("arlo-", "Arlo"),
    ("nest-", "Nest"),
    ("wyze-", "Wyze"),
    ("camera-", "Camera"), ("cam-", "Camera"),
    ("doorbell-", "Doorbell"),
    ("ipc-", "IP Camera"), ("webcam-", "Camera"),
    ("nvr-", "NVR"), ("dvr-", "DVR"),
    ("flockcam-", "Flock Safety"), ("flock", "Flock Safety"),
    ("fs ext battery", "Flock Safety"), ("fs_", "Flock Safety"),
    ("penguin", "Flock Safety"), ("pigvision", "Flock Safety"),
    ("amcrest-", "Amcrest"), ("reolink-", "Reolink"),
    ("hikvision-", "Hikvision"), ("dahua-", "Dahua"),
    ("tp-link-", "TP-Link"), ("foscam-", "Foscam"),
    ("swann-", "Swann"), ("lorex-", "Lorex"),
    ("qsee-", "QSee"), ("annke-", "ANNKE"),
    ("uniview-", "Uniview"), ("bosch-", "Bosch"),
    ("pelco-", "Pelco"), ("axis-", "Axis"),
    ("sony-", "Sony"), ("panasonic-", "Panasonic"),
    ("samsung-", "Samsung"),
]


def _is_camera_mac(mac):
    """Return vendor name if MAC matches a known camera OUI, else None."""
    oui = (mac or "")[:8].upper()
    return CAMERA_OUIS.get(oui)


def _is_camera_ssid(ssid):
    """Return vendor/label if SSID matches a known camera pattern, else None."""
    if not ssid:
        return None
    low = ssid.lower()
    for pattern, label in CAMERA_SSID_PATTERNS:
        if pattern in low:
            return label
    # Generic "cam" token: only match "cam" as a word-ish token to avoid
    # false positives like "Camden" or "Campus".
    if re.search(r"(^|[^a-z])cam([^a-z]|$)", low):
        return "Camera"
    return None


def _freq_to_channel(freq_mhz):
    try:
        f = int(freq_mhz)
    except (TypeError, ValueError):
        return 0
    if f == 2484:
        return 14
    if 2412 <= f <= 2472:
        return (f - 2407) // 5
    if 5000 <= f <= 5900:
        return (f - 5000) // 5
    return 0


def parse_iw_scan(text):
    """Parse `iw dev <iface> scan` output into a list of AP dicts."""
    aps = []
    cur = None
    for raw in text.splitlines():
        line = raw.strip()
        m = re.match(r"^BSS ([0-9a-fA-F:]{17})", line)
        if m:
            if cur:
                aps.append(cur)
            cur = {"bssid": m.group(1).upper(), "ssid": "",
                   "signal": None, "freq": 0, "channel": 0}
            continue
        if cur is None:
            continue
        if line.startswith("freq:"):
            try:
                cur["freq"] = int(float(line.split(":", 1)[1].strip()))
                cur["channel"] = _freq_to_channel(cur["freq"])
            except ValueError:
                pass
        elif line.startswith("signal:"):
            m2 = re.search(r"(-?\d+(?:\.\d+)?)", line)
            if m2:
                cur["signal"] = int(float(m2.group(1)))
        elif line.startswith("SSID:"):
            cur["ssid"] = line.split(":", 1)[1].strip()
        elif line.startswith("DS Parameter set: channel") and not cur["channel"]:
            m3 = re.search(r"channel\s+(\d+)", line)
            if m3:
                cur["channel"] = int(m3.group(1))
    if cur:
        aps.append(cur)
    return aps


def scan_cameras(iface):
    """Scan with iw and return the subset of APs that look like cameras."""
    subprocess.run(["ip", "link", "set", iface, "up"],
                   capture_output=True, timeout=10)
    try:
        res = subprocess.run(["iw", "dev", iface, "scan"],
                             capture_output=True, text=True, timeout=30)
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
        return [], "scan failed"
    if res.returncode != 0:
        return [], (res.stderr.strip()[:30] or "scan error")
    hits = []
    for ap in parse_iw_scan(res.stdout):
        vendor = _is_camera_mac(ap["bssid"]) or _is_camera_ssid(ap["ssid"])
        if vendor:
            ap["vendor"] = vendor
            hits.append(ap)
    hits.sort(key=lambda a: (a["signal"] is None, -(a["signal"] or -999)))
    return hits, None


def _save_loot(hits):
    if not hits:
        return None
    os.makedirs(LOOT_DIR, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = os.path.join(LOOT_DIR, f"cam_scan_{ts}.csv")
    try:
        with open(path, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["bssid", "ssid", "vendor", "channel", "signal_dbm"])
            for h in hits:
                w.writerow([h["bssid"], h["ssid"], h["vendor"],
                            h["channel"], h["signal"] if h["signal"] is not None else ""])
        return path
    except OSError:
        return None


def _render(lcd, font, font_sm, hits, scroll, scanning, err):
    img = Image.new("RGB", (WIDTH, HEIGHT), "black")
    d = ScaledDraw(img)
    d.text((2, 1), "CAM FINDER", font=font, fill="#00CCFF")
    d.text((2, 14), f"{len(hits)} cam(s)", font=font_sm, fill="#FFAA00")

    if scanning:
        d.text((2, 55), "Scanning...", font=font, fill="#00FF00")
    elif err:
        d.text((2, 40), "Error:", font=font_sm, fill="#FF4444")
        d.text((2, 52), err, font=font_sm, fill="#FF4444")
        d.text((2, 110), "KEY1 rescan  KEY3 exit", font=font_sm, fill="#666")
    elif not hits:
        d.text((2, 50), "No cameras found", font=font_sm, fill="#888")
        d.text((2, 110), "KEY1 rescan  KEY3 exit", font=font_sm, fill="#666")
    else:
        y = 28
        rows = 7
        for h in hits[scroll:scroll + rows]:
            sig = f"{h['signal']}" if h["signal"] is not None else "?"
            name = (h["ssid"] or "<hidden>")[:14]
            d.text((2, y), f"{h['vendor'][:9]} {sig}", font=font_sm, fill="#FF4444")
            d.text((2, y + 9), f" {name} c{h['channel']}", font=font_sm, fill="#AAAAAA")
            y += 20
        if scroll + rows < len(hits):
            d.text((WIDTH - 10, HEIGHT - 10), "v", font=font_sm, fill="#00FF00")
    lcd.LCD_ShowImage(img, 0, 0)


def main():
    os.makedirs(LOOT_DIR, exist_ok=True)
    GPIO.setmode(GPIO.BCM)
    for pin in PINS.values():
        GPIO.setup(pin, GPIO.IN, pull_up_down=GPIO.PUD_UP)

    LCD_Config.GPIO_Init()
    lcd = LCD_1in44.LCD()
    lcd.LCD_Init(LCD_1in44.SCAN_DIR_DFT)
    lcd.LCD_Clear()
    font = scaled_font(10)
    font_sm = scaled_font(8)

    iface = select_interface(lcd, font, PINS, GPIO, iface_type="wifi",
                             title="Cam Finder: pick WiFi")
    if not iface:
        GPIO.cleanup()
        return 1

    hits, err, scroll = [], None, 0
    try:
        while True:
            _render(lcd, font, font_sm, [], 0, True, None)
            hits, err = scan_cameras(iface)
            scroll = 0
            if hits:
                _save_loot(hits)
            _render(lcd, font, font_sm, hits, scroll, False, err)

            # Wait for input
            while True:
                btn = get_button(PINS, GPIO)
                if btn == "KEY3":
                    raise KeyboardInterrupt
                if btn == "KEY1":
                    break  # rescan
                if btn == "DOWN" and scroll + 7 < len(hits):
                    scroll += 1
                    _render(lcd, font, font_sm, hits, scroll, False, err)
                elif btn == "UP" and scroll > 0:
                    scroll -= 1
                    _render(lcd, font, font_sm, hits, scroll, False, err)
                time.sleep(0.08)
    except KeyboardInterrupt:
        pass
    finally:
        try:
            lcd.LCD_Clear()
        except Exception:
            pass
        GPIO.cleanup()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
