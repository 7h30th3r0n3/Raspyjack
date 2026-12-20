"""Explicit host readiness check. Never opens a USB receiver or starts RF.

The CLI prints local setup facts only. A successful result is not evidence of
reception, host-tool/firmware compatibility or adequate power under load.
"""

import json
import os
from pathlib import Path
import re
import shutil

from quartermaster.aircraft import hackrf


def usb_access(device, sys_usb=Path("/sys/bus/usb/devices"), dev_usb=Path("/dev/bus/usb")):
    """Check this user's device-node permissions without opening that node."""
    try:
        folder = Path(sys_usb) / device["port"]
        bus = int((folder / "busnum").read_text().strip())
        number = int((folder / "devnum").read_text().strip())
        if not (0 < bus < 1000 and 0 < number < 1000):
            return None
        node = Path(dev_usb) / ("%03d" % bus) / ("%03d" % number)
        if not node.exists():
            return None
        return os.access(node, os.R_OK | os.W_OK)
    except (OSError, ValueError, KeyError):
        return None


def inspect(serial="", *, which=shutil.which, inventory=None, probe=None,
            access=None, reserve=None, cancelled=None):
    """Return bounded software checks; all radio commands are help/version only."""
    found = (inventory or hackrf.devices)()
    checks = []
    result = {"ready": False, "device": None, "checks": checks,
              "rf_tested": False, "sample_rate": hackrf.RATE}

    def add(name, ok, detail):
        checks.append({"name": name, "ok": ok, "detail": detail})

    try:
        device = hackrf.select_device(found, serial)
    except (hackrf.Unavailable, ValueError) as exc:
        add("Receiver", False, str(exc))
    else:
        result["device"] = device
        add("Receiver", True, device["label"])
        allowed = (access or usb_access)(device)
        add("USB", allowed is True, "OK" if allowed is True else
            "HackRF USB permission was denied. Check its udev rules" if allowed is False else
            "Not checked")
        try:
            with (reserve or hackrf.acquire)(device["serial"]):
                pass
        except (OSError, hackrf.Unavailable, ValueError) as exc:
            add("Status", False, str(exc) if isinstance(exc, hackrf.Unavailable) else "Check unavailable")
        else:
            add("Status", True, "Quartermaster reservation available")
    transfer = which("hackrf_transfer")
    decoder = which("dump1090-fa") or which("dump1090")
    if not transfer or not decoder:
        add("Software", False, "Install hackrf and dump1090-fa for HackRF aircraft reception")
    elif cancelled is not None and cancelled():
        add("Software", False, "Check cancelled")
    else:
        try:
            tools = (probe or hackrf.probe)(transfer, decoder, cancelled=cancelled)
        except (hackrf.Unavailable, OSError) as exc:
            add("Software", False, str(exc) if isinstance(exc, hackrf.Unavailable) else "Host check failed")
        else:
            version = re.search(r"\bdump1090-fa\s+[A-Za-z0-9.+_~:-]{1,80}", tools.version)
            add("Software", True, version.group(0) if version else tools.version[:80])
    # A Spectrum tool is optional and does not gate ADS-B readiness.
    result["spectrum"] = bool(which("hackrf_sweep"))
    result["ready"] = all(check["ok"] for check in checks)
    return result


def main():
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serial", default="", help="Full 32-digit USB serial; omit for the only connected receiver")
    args = parser.parse_args()
    result = inspect(args.serial)
    print(json.dumps(result, indent=2))
    return 0 if result["ready"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
