#!/usr/bin/env python3
"""Check compiled isolation for an explicitly selected experimental Scout profile."""

import argparse
import json
from pathlib import Path
import subprocess


REQUIRED = {"CONFIG_QM_SCOUT_GPIO=y", "CONFIG_IDF_TARGET_ESP32C5=y", "CONFIG_ESP_CONSOLE_NONE=y",
            "CONFIG_ESP_CONSOLE_SECONDARY_NONE=y", "CONFIG_BOOTLOADER_LOG_LEVEL_NONE=y"}


def check(build, nm="riscv32-esp-elf-nm", *, bench=False, flow=False):
    build = Path(build)
    settings = set((build / "sdkconfig").read_text(encoding="utf-8").splitlines())
    missing = REQUIRED - settings
    if missing or "CONFIG_QM_SCOUT_USB=y" in settings:
        raise ValueError("Experimental Scout GPIO configuration is missing or mixed")
    if ("CONFIG_QM_SCOUT_GPIO_FLOW=y" in settings) != flow or (flow and bench):
        raise ValueError("Experimental Scout GPIO flow selection does not match the requested check")
    if ("CONFIG_QM_SCOUT_GPIO_POLL_BENCH=y" in settings) != (bench or flow):
        raise ValueError("Experimental Scout GPIO bench selection does not match the requested check")
    description = json.loads((build / "project_description.json").read_text(encoding="utf-8"))
    if description.get("target") != "esp32c5":
        raise ValueError("Scout requires an ESP32-C5 build")
    objects = build / "esp-idf/main/CMakeFiles/__idf_main.dir"
    for name in ("main", "uplink"):
        output = subprocess.check_output([nm, "-u", str(objects / (name + ".c.obj"))], text=True)
        symbols = {line.split()[-1] for line in output.splitlines() if line.strip()}
        forbidden = {s for s in symbols if s.startswith(("gpio_", "uart_")) or s == "led_init"}
        if forbidden:
            raise ValueError("Disarmed Scout %s uses GPIO/UART setup: %s" % (name, ", ".join(sorted(forbidden))))
        if name == "uplink" and not {"usb_serial_jtag_read_bytes", "usb_serial_jtag_write_bytes"} <= symbols:
            raise ValueError("Disarmed Scout uplink is missing native USB input or output")
        hooks = {s for s in symbols if s.startswith("scout_gpio_uart_")}
        wanted = {"scout_gpio_uart_init", "scout_gpio_uart_poll", "scout_gpio_uart_abort"}
        wanted |= {"scout_gpio_uart_epoch", "scout_gpio_uart_enqueue_epoch"} if flow else {"scout_gpio_uart_enqueue"}
        if (name == "uplink" and (bench or flow) and hooks != wanted) or \
                (not (bench or flow) and hooks):
            raise ValueError("Scout GPIO transport hooks do not match the selected profile")
    if bench or flow:
        output = subprocess.check_output([nm, "-u", str(objects / "scout_gpio_uart.c.obj")], text=True)
        symbols = {line.split()[-1] for line in output.splitlines() if line.strip()}
        expected = {"gpio_reset_pin", "gpio_set_direction", "gpio_set_pull_mode", "uart_driver_install",
                    "uart_driver_delete", "uart_param_config", "uart_set_pin", "uart_read_bytes",
                    "uart_write_bytes", "uart_wait_tx_done"}
        actual = {s for s in symbols if s.startswith(("gpio_", "uart_"))}
        core_feed = "qm_sp2_feed" if flow else "qm_sp_feed"
        forbidden_core = "qm_sp_feed" if flow else "qm_sp2_feed"
        if actual != expected or core_feed not in symbols or forbidden_core in symbols:
            raise ValueError("Scout GPIO bench adapter uses unexpected hardware interfaces")
    return description["project_version"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("build", type=Path)
    parser.add_argument("--nm", default="riscv32-esp-elf-nm")
    parser.add_argument("--bench", action="store_true", help="explicitly check the slow polling bench profile")
    parser.add_argument("--flow", action="store_true", help="explicitly check the experimental v2 record-flow profile")
    args = parser.parse_args()
    try:
        version = check(args.build, args.nm, bench=args.bench, flow=args.flow)
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        parser.exit(1, "Experimental Scout build check failed: %s\n" % error)
    mode = "experimental v2 record flow" if args.flow else "explicit slow polling bench" if args.bench else "GPIO transport disarmed"
    print("Scout %s: %s; configuration and compiled isolation checked" % (version, mode))


if __name__ == "__main__":
    main()
