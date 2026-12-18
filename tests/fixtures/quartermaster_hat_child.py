"""Run the real Pi app and socket display with hardware/network workers disabled."""

import importlib.abc
import os
from pathlib import Path
import socket
import subprocess
import sys
from unittest.mock import patch


class NoHardware(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split(".")[0] in {"RPi", "spidev", "gpiozero", "lgpio", "luma"}:
            raise AssertionError("The shared display must not import " + fullname)


def forbidden(*args, **kwargs):
    raise AssertionError("The display test must not access radios, services or the network")


sys.meta_path.insert(0, NoHardware())
sys.path.insert(0, os.environ["RJ_QUARTERMASTER_TEST_APP"])

from quartermaster.__main__ import main
from quartermaster.logbook.gnss import GPS
from quartermaster.nodes.esp32 import NodeManager
from quartermaster.online.uploads import Uploader
from quartermaster.system import config
from quartermaster.ui.app import App, HardwareWatch
from quartermaster.ui.keys import EvdevInput


with (patch.object(subprocess, "Popen", forbidden),
      patch.object(socket.socket, "connect", forbidden),
      patch.object(socket.socket, "connect_ex", forbidden),
      patch.object(EvdevInput, "__init__", lambda self: setattr(self, "devices", {})),
      patch.object(EvdevInput, "close", lambda self: None),
      patch.object(HardwareWatch, "start", lambda self: None),
      patch.object(NodeManager, "start", lambda self: None),
      patch.object(Uploader, "start", lambda self: None),
      patch.object(GPS, "run", lambda self, stop: stop.wait()),
      patch.object(App, "prepare_alert_tones", lambda self: None),
      patch.object(config, "load", lambda: {"splash": False, "auto_upload": False})):
    result = main(["--display", sys.argv[1], "--no-splash"])
    errors = Path.home() / "quartermaster" / "errors.log"
    if errors.exists():
        raise AssertionError(errors.read_text())
    raise SystemExit(result)
