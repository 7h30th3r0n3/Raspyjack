"""Installed as sitecustomize only in the isolated LoRa launcher handoff test."""
import json
import os
from pathlib import Path
import socket
import sys
import time
import types
from unittest.mock import Mock

from evil_lora_tunnel import cap, config, session

folder = Path(os.environ["RJ_TEST_DIR"])
case = os.environ["RJ_TEST_EXIT"]
buttons = iter({"normal": ["KEY3"], "cancel_region": ["OK", "LEFT", "KEY3"], "init_failure": [],
                "next_payload": ["DOWN", "KEY3"],
                "background": ["OK", "LEFT", "DOWN", "OK", "DOWN", "OK"]}[case])


class Screen:
    width, height = 320, 170

    def LCD_Init(self, direction):
        if case == "init_failure":
            raise OSError("simulated LCD initialization failure")

    def LCD_Clear(self):
        pass

    def LCD_ShowImage(self, image, x, y):
        button = next(buttons)
        if case == "next_payload":
            with (folder / "next_frames").open("ab") as stream:
                stream.write(b"x")
        if case == "background" and button == "LEFT":
            directory = Path(config.load()["last_session"])
            deadline = time.monotonic() + 5
            while session.status(directory)["status"] != "capturing":
                if time.monotonic() > deadline:
                    raise AssertionError("fixture receiver did not start")
                time.sleep(.02)
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sender:
            for state in ("press", "release"):
                message = {"type": "input", "button": button, "state": state}
                sender.sendto(json.dumps(message).encode(), os.environ["RJ_INPUT_SOCK"])


sys.modules["LCD_1in44"] = types.SimpleNamespace(LCD=Screen, LCD_WIDTH=320, LCD_HEIGHT=170,
                                                _DISPLAY_TYPE="CARDPUTER_320", SCAN_DIR_DFT=0)
gpio = Mock()
gpio.input.return_value = 1
# Do not provide a real RPi.GPIO. The Cardputer must choose the evdev shim.
gpio.cleanup.side_effect = lambda: (folder / "cleaned").touch()
sys.modules["gpio_shim"] = gpio
if case == "next_payload":
    sys.modules["RPi"] = types.SimpleNamespace(GPIO=gpio)
    sys.modules["RPi.GPIO"] = gpio
    sys.modules["LCD_Config"] = types.ModuleType("LCD_Config")
session.LOCK_PATH = folder / "radio.lock"
session.GPS.run = lambda self, stop: stop.wait()
radio = Mock()
radio.diagnostics = {}
radio.receive.side_effect = lambda timeout: time.sleep(timeout)
cap.CapRadio = lambda profile: radio
