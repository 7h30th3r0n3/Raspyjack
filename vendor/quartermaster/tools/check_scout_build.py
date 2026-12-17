#!/usr/bin/env python3
"""Check that a compiled Scout profile keeps its application transport on native USB."""

import argparse
import json
from pathlib import Path
import subprocess


REQUIRED = {"CONFIG_QM_SCOUT_USB=y", "CONFIG_IDF_TARGET_ESP32C5=y", "CONFIG_ESP_CONSOLE_NONE=y",
            "CONFIG_ESP_CONSOLE_SECONDARY_NONE=y", "CONFIG_BOOTLOADER_LOG_LEVEL_NONE=y"}


def check(build, nm="riscv32-esp-elf-nm"):
    build = Path(build)
    settings = set((build / "sdkconfig").read_text(encoding="utf-8").splitlines())
    missing = REQUIRED - settings
    if "CONFIG_QM_SCOUT_GPIO=y" in settings:
        raise ValueError("Scout USB configuration cannot enable the experimental GPIO profile")
    if missing:
        raise ValueError("Scout configuration is missing: " + ", ".join(sorted(missing)))
    description = json.loads((build / "project_description.json").read_text(encoding="utf-8"))
    if description.get("target") != "esp32c5":
        raise ValueError("Scout requires an ESP32-C5 build")
    objects = build / "esp-idf/main/CMakeFiles/__idf_main.dir"
    for name in ("main", "uplink"):
        output = subprocess.check_output([nm, "-u", str(objects / (name + ".c.obj"))], text=True)
        symbols = {line.split()[-1] for line in output.splitlines() if line.strip()}
        forbidden = {s for s in symbols if s.startswith(("gpio_", "uart_")) or s == "led_init"}
        if forbidden:
            raise ValueError("Scout %s uses GPIO/UART setup: %s" % (name, ", ".join(sorted(forbidden))))
        if name == "uplink" and not {"usb_serial_jtag_read_bytes", "usb_serial_jtag_write_bytes"} <= symbols:
            raise ValueError("Scout uplink is missing native USB input or output")
    return description["project_version"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path)
    parser.add_argument("--nm", default="riscv32-esp-elf-nm")
    args = parser.parse_args()
    try:
        version = check(args.build, args.nm)
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        parser.exit(1, "Scout build check failed: %s\n" % error)
    print("Scout %s: configuration and compiled native-USB transport checked" % version)


if __name__ == "__main__":
    main()
