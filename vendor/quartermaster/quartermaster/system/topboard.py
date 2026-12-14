"""Opt-in ownership of the CardputerZero top connector for GPIO expansion boards.

Selecting an adapter reserves shared resources; it is not detection or a serial driver.
The selection is fixed for this process. Power is deliberately not a saved preference.
"""

import os
from pathlib import Path
import re
import stat

from quartermaster.system import hardware


BOARDS = (("standard", "Standard"), ("babelfin", "BabelFin"), ("cardconverter-v2", "CardConverter V2"),
          ("palpack", "PALPack"))
MODULES = (("none", "None"), ("c5-node", "C5 Node"))


class TopBoard:
    def __init__(self, selected="standard", *, module="none", cardputer=True, switch=None, supply=None,
                 uart=None, cmdline=Path("/proc/cmdline")):
        self.selected = selected if cardputer and selected in dict(BOARDS) else "standard"
        self.active = self.selected != "standard"
        self.label = dict(BOARDS)[self.selected]
        self.module = module if module in dict(MODULES) else "none"
        self.gps_enabled = self.selected == "palpack"
        self.node_enabled = self.active and not self.gps_enabled and self.module == "c5-node"
        self.uart = uart or hardware.top_port
        self.cmdline = Path(cmdline)
        self.switch = Path(switch) if switch is not None else hardware.TOP_USB
        self.supply = Path(supply) if supply is not None else hardware.TOP_PORT_POWER
        self.prepared = False
        self.ready = False
        self.error = ""

    @staticmethod
    def _read(path):
        try:
            value = int(path.read_text().strip())
            return value if value >= 0 else None
        except (OSError, ValueError, TypeError):
            return None

    def _power(self, on):
        try:
            # Never create a control file on a machine without this board support.
            if self._read(self.supply) is None:
                return False
            self.supply.write_text("1" if on else "0")
            value = self._read(self.supply)
            return value is not None and (value > 0) == on
        except (OSError, ValueError, TypeError):
            return False

    def prepare(self, *, retry=False):
        """Power off before routing GPIO. Standard mode never touches the connector."""
        if not self.active or (self.prepared and not retry):
            return self.ready
        self.prepared, self.ready = True, False
        if not self._power(False):
            self.error = "Cannot confirm top power is off"
            return False
        if self._read(self.switch) is None or not hardware.set_top_usb(False, self.switch, self.supply) or \
                self._read(self.switch) != 0:
            self.error = "Cannot select GPIO routing"
            return False
        self.ready, self.error = True, ""
        return True

    def node_port(self):
        """Only offer a powered adapter's hardware UART, never Bluetooth or a kernel console."""
        return self._serial_port() if self.node_enabled else None

    def gps_port(self):
        """PALPack uses the verified powered UART for GPS, with its scanner on USB."""
        return self._serial_port() if self.gps_enabled else None

    def _serial_port(self):
        if not self.ready or self._read(self.switch) != 0 or \
                (self._read(self.supply) or 0) <= 0:
            return None
        port = self.uart()
        try:
            real = Path(os.path.realpath(port)) if port else None
            if real is None or not re.fullmatch(r"tty(?:AMA|S)\d+", real.name) or \
                    not stat.S_ISCHR(real.stat().st_mode):
                self.error = "Hardware UART unavailable"
                return None
            consoles = [word.partition("=")[2].split(",")[0]
                        for word in self.cmdline.read_text().split() if word.startswith("console=")]
            if any(name in ("serial0", real.name, str(real)) for name in consoles):
                self.error = "UART is a kernel console"
                return None
        except (OSError, ValueError, TypeError):
            self.error = "Cannot verify UART availability"
            return None
        self.error = ""
        return str(real)

    def status(self):
        """Read controls only. This cannot identify a passive adapter or its module."""
        if not self.active:
            return {"route": "Standard", "power": "Managed normally", "ready": False, "error": ""}
        route, power = self._read(self.switch), self._read(self.supply)
        return {"route": "Unknown" if route is None else "GPIO" if route == 0 else "USB",
                "power": "Unknown" if power is None else "Off" if power == 0 else "On",
                "ready": self.ready and route == 0, "error": self.error}

    def set_power(self, on):
        if not self.active:
            return False
        if on and (not self.ready or self._read(self.switch) != 0):
            self._power(False)
            self.ready = False
            self.error = "GPIO not ready; use Retry setup"
            return False
        if not self._power(bool(on)):
            if on:
                self._power(False)
            self.ready = False
            self.error = "Cannot confirm top power state"
            return False
        self.error = ""
        return True

    def close(self):
        if self.active:
            self.set_power(False)
            self.ready = False
        # Leave GPIO selected: an adapter may still be physically fitted.
