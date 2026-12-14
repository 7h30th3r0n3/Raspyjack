"""Opt-in HG HAT telemetry for a Zero 2 W with a Waveshare display.

Register definitions: HG's supplied Pwnagotchi HAT package (pwnagotchihat.py,
GPL-3.0, credited to jayofelony). This reader never writes control registers,
changes USB role, claims interrupt pins, or arms the MCU power-cut timer.
"""

from contextlib import closing
from pathlib import Path
import time


PROFILES = ("st7735-128", "st7789-240")
MODEL = Path("/proc/device-tree/model")
RTC = Path("/sys/class/rtc")
ADDRESS, SIGNATURE_REGISTER, SIGNATURE = 0x50, 0x08, 0x6C
MAX_AGE = 12


def bus(number):
    try:
        from smbus import SMBus
    except ImportError:
        from smbus2 import SMBus
    return SMBus(number)


def decode(values):
    """Reject partial, out-of-range and uninitialised samples; never invent a percentage."""
    if not isinstance(values, (list, tuple, bytes, bytearray)) or len(values) != 6 or any(
            type(value) is not int or not 0 <= value <= 255 for value in values):
        raise ValueError("Invalid HG power data")
    high, low, charge, mode, percent, adapter = values
    millivolts = high * 256 + low
    if charge not in (0, 1) or mode not in (0, 1) or adapter not in (0, 1) or percent > 100:
        raise ValueError("Invalid HG power status")
    if not 2000 <= millivolts <= 5000:
        raise ValueError("HG battery voltage unavailable")
    return {"percent": percent, "charging": charge == 0, "voltage": millivolts / 1000,
            "usb_mode": "HUB" if mode == 0 else "OTG", "adapter_present": adapter == 1}


def rtc_name(root=RTC):
    try:
        for rtc in sorted(root.glob("rtc*")):
            name = (rtc / "name").read_text().strip()
            if "pcf85063" in name.lower():
                return rtc.name
    except OSError:
        pass
    return ""


class HGHat:
    def __init__(self, profile, *, selected=False, model=MODEL, rtc=RTC, factory=bus, clock=time.monotonic):
        self.enabled = selected and profile in PROFILES
        self.model, self.rtc, self.factory, self.clock = Path(model), Path(rtc), factory, clock
        self._status = {"error": "Waiting for HG HAT", "reading": None, "rtc": "", "at": 0}

    def battery(self):
        """Called by the hardware worker every five seconds, never by the drawing thread."""
        if not self.enabled:
            return None
        sample, error = None, ""
        try:
            model = self.model.read_text().rstrip("\x00\n")
            if not model.startswith("Raspberry Pi Zero 2 W ") and model != "Raspberry Pi Zero 2 W":
                raise ValueError("HG profile requires Raspberry Pi Zero 2 W")
            with closing(self.factory(1)) as device:
                if device.read_byte_data(ADDRESS, SIGNATURE_REGISTER) != SIGNATURE:
                    raise ValueError("HG HAT signature not recognised")
                sample = decode(device.read_i2c_block_data(ADDRESS, 0, 6))
        except FileNotFoundError:
            error = "Enable I2C for the HG HAT; see the DIY guide"
        except PermissionError:
            error = "HG I2C access denied; see the DIY guide"
        except ImportError:
            error = "HG needs python3-smbus or python3-smbus2"
        except ValueError as exc:
            error = str(exc)
        except OSError:
            error = "HG HAT is not responding on I2C bus 1"
        if error:
            sample = None
        self._status = {"error": error, "reading": sample, "rtc": rtc_name(self.rtc), "at": self.clock()}
        return {"percent": sample["percent"], "charging": sample["charging"]} if sample else None

    def status(self):
        state = dict(self._status)
        if state["reading"] and self.clock() - state["at"] > MAX_AGE:
            state.update(reading=None, error="HG reading is stale")
        return state
