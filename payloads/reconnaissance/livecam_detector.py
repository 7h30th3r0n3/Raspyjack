#!/usr/bin/env python3
"""
RaspyJack LiveCam Detector
================================
Camera detection via OUI/SSID patterns.

NOTE: this payload used to inherit the old monitor-mode wardriving engine
(class WardrivingScanner), which no longer exists after wardriving.py was
rewritten as a procedural module. The passive live-traffic monitoring, JA3 TLS
fingerprinting and mDNS/UPnP discovery it added on top of that engine are
pending a rebuild against the new scanner. Until then this entry performs the
same active camera scan as Cam Finder (iw-based, works on any WiFi interface)
so it detects nearby cameras instead of crashing on launch.

Controls:
  KEY1 - Rescan
  UP/DOWN - Scroll
  KEY3 - Exit
"""

import os
import sys
import time

sys.path.append(os.path.abspath(os.path.join(__file__, "..", "..", "..")))

import RPi.GPIO as GPIO
import LCD_1in44
import LCD_Config
from PIL import Image
from payloads._display_helper import ScaledDraw, scaled_font
from payloads.reconnaissance import cam_finder


def main():
    # Brief, honest notice that live-monitoring is deferred, then run the
    # working active camera scan.
    try:
        GPIO.setmode(GPIO.BCM)
        LCD_Config.GPIO_Init()
        lcd = LCD_1in44.LCD()
        lcd.LCD_Init(LCD_1in44.SCAN_DIR_DFT)
        font_sm = scaled_font(8)
        img = Image.new("RGB", (LCD_1in44.LCD_WIDTH, LCD_1in44.LCD_HEIGHT), "black")
        d = ScaledDraw(img)
        d.text((2, 20), "LiveCam Detector", font=scaled_font(10), fill="#00CCFF")
        d.text((2, 45), "Live-monitor mode is", font=font_sm, fill="#888")
        d.text((2, 57), "being rebuilt.", font=font_sm, fill="#888")
        d.text((2, 75), "Running camera scan", font=font_sm, fill="#00FF00")
        d.text((2, 87), "(same as Cam Finder)", font=font_sm, fill="#00FF00")
        lcd.LCD_ShowImage(img, 0, 0)
        time.sleep(2.0)
    except Exception:
        pass
    return cam_finder.main()


if __name__ == "__main__":
    raise SystemExit(main())
