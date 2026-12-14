#!/usr/bin/env python3
"""Read-only host inspection for BabelFin and CardConverter V2 bench work.

Uses only Python's standard library. It never opens a serial device, writes GPIO/sysfs,
changes settings, starts probes or flashes firmware. A selected adapter is not detected
hardware, and this report cannot qualify its wiring, power capacity or attached module.
"""

import argparse
import json
from pathlib import Path
import re
import stat


ADAPTERS = {"babelfin": "Rabbit-Labs BabelFin", "cardconverter-v2": "CardConverter V2"}
SWITCH = "sys/class/leds/ext_usb_gpio_fun/brightness"
POWER = "sys/class/leds/ext_5v_out/brightness"
UART_NAME = re.compile(r"tty(?:AMA|S)\d+")


def _read(path):
    try:
        return path.read_text(encoding="utf-8").strip(), None
    except FileNotFoundError:
        return None, "missing"
    except (OSError, UnicodeError):
        return None, "unreadable"


def _level(path):
    value, error = _read(path)
    if error:
        return {"value": None, "state": error}
    if not re.fullmatch(r"[0-9]{1,3}", value) or int(value) > 255:
        return {"value": None, "state": "invalid"}
    return {"value": int(value), "state": "on" if int(value) else "off"}


def _character_target(path):
    # Inspect metadata only. Even reading a serial device could consume GPS/node data.
    try:
        target = path.resolve(strict=True)
        if UART_NAME.fullmatch(target.name) and stat.S_ISCHR(target.stat().st_mode):
            return target
    except (OSError, RuntimeError):
        pass
    return None


def _uart(dev):
    bluetooth = _character_target(dev / "serial1")
    for alias in ("serial0", "ttyS0"):
        target = _character_target(dev / alias)
        if target is not None and target != bluetooth:
            return {"alias": alias, "device": str(target), "state": "present"}
    return {"alias": None, "device": None, "state": "unresolved"}


def inspect(adapter, root=Path("/")):
    """Collect host observations only; root can point to fixtures for offline tests."""
    root = Path(root)
    switch, power = _level(root / SWITCH), _level(root / POWER)
    uart = _uart(root / "dev")
    command_line, error = _read(root / "proc/cmdline")
    names = {"serial0", "ttyS0"}
    if uart["device"]:
        names.add(Path(uart["device"]).name)
    consoles = []
    if command_line is not None:
        for token in command_line.split():
            if token.startswith("console="):
                name = token[8:].split(",", 1)[0].removeprefix("/dev/")
                if name in names:
                    consoles.append(name)
    issues = []
    if switch["state"] == "on":
        issues.append("Top-port USB routing is enabled; these adapters require GPIO routing.")
    elif switch["state"] != "off":
        issues.append("Top-port GPIO/USB routing could not be read; do not infer GPIO mode.")
    if power["state"] == "off":
        issues.append("The expansion 5 V output reports off. This tool will not enable it.")
    elif power["state"] != "on":
        issues.append("Expansion power state could not be read.")
    if uart["state"] != "present":
        issues.append("No eligible top UART was resolved. A device named by serial1 is excluded.")
    if consoles:
        issues.append("A kernel console uses a possible top-UART name; resolve ownership before serial tests.")
    if error:
        issues.append("Kernel console configuration could not be read.")
    return {
        "adapter_requested": ADAPTERS[adapter],
        "adapter_detected": False,
        "inspection_only": True,
        "uart_qualified": False,
        "gpio_usb_switch": switch,
        "expansion_5v": power,
        "uart": uart,
        "uart_consoles": sorted(set(consoles)),
        "issues": issues,
        "limits": [
            "Published 18-pin routing: pin 13 -> Zero GPIO15/RX; pin 14 -> Zero GPIO14/TX.",
            "A standard Flipper UART accessory expects host TX on 13 and host RX on 14.",
            "Physical continuity, module pin mapping and a compatible UART path remain unverified.",
            "Host state does not prove board presence, voltage, available current or module compatibility.",
            "UART aliases are OS metadata; this tool does not inspect the GPIO14/15 alternate-function state.",
            "Running applications and serial services may own the UART; this tool does not stop them.",
            "No live UART qualification, radio collection or firmware change was performed.",
        ],
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adapter", choices=ADAPTERS, required=True,
                        help="adapter being evaluated; this is a user selection, not automatic detection")
    parser.add_argument("--json", action="store_true", help="print the inspection report as JSON")
    args = parser.parse_args(argv)
    report = inspect(args.adapter)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print("Quartermaster adapter bench check (read-only)")
        print("Selected: %s; adapter presence is not detected" % report["adapter_requested"])
        switch = report["gpio_usb_switch"]
        route = {"off": "GPIO", "on": "USB"}.get(switch["state"], switch["state"])
        print("Top-port route: %s" % route)
        print("Expansion 5 V control: %s (not a voltage measurement)" % report["expansion_5v"]["state"])
        print("Top UART candidate: %s" % (report["uart"]["device"] or "unresolved"))
        print("UART qualification: pending; this report does not authorize a powered connection")
        for issue in report["issues"]:
            print("Check: " + issue)
        for limit in report["limits"]:
            print("Note: " + limit)
    # Success means the report was produced, not that an adapter passed electrical testing.
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
