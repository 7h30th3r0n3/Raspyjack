"""Short receive-only spectrum checks using the installed SDR tools. No raw IQ files or transmit commands."""

import math
from pathlib import Path
import re

from quartermaster.system import hardware, sticks

SECONDS = 8
BANDS = (("fm", "FM broadcast", 88, 108), ("433", "433 MHz", 430, 440),
         ("868", "868 MHz", 863, 870), ("915", "915 MHz", 902, 928))


def receivers(sys_usb=Path("/sys/bus/usb/devices")):
    """Identify devices without opening them. HackRF Pro uses the compatible HackRF One USB identity."""
    found = []
    rtl = hardware.rtl_sdr_dongles(sys_usb)
    facts = sticks.found(sys_usb)
    for index, item in enumerate(rtl):
        detail = facts.get(item["port"])
        found.append(dict(kind="rtl", port=item["port"], label=sticks.model(detail),
                          serial=detail.serial if detail else "", index=index))
    try:
        entries = sorted(Path(sys_usb).iterdir())
    except OSError:
        return found
    for entry in entries:
        try:
            if (entry / "idVendor").read_text().strip().lower() != "1d50" or \
                    (entry / "idProduct").read_text().strip().lower() != "6089":
                continue
            serial = (entry / "serial").read_text().strip()
            product = (entry / "product").read_text().strip()
        except OSError:
            continue
        found.append(dict(kind="hackrf", port=entry.name, serial=serial, label=product[:40] or "HackRF"))
    return found


def command(binary, device, band, ppm=0):
    """Only fixed-size receive sweeps. RF amplifier and antenna power stay off on HackRF."""
    _, _, low, high = next(row for row in BANDS if row[0] == band)
    if device["kind"] == "hackrf":
        serial = device.get("serial", "")
        if not re.fullmatch(r"[0-9a-fA-F]{32}", serial):
            raise ValueError("The HackRF serial number is unavailable")
        return [binary, "-d", serial, "-f", "%d:%d" % (low, high), "-w", "250000", "-1",
                "-a", "0", "-p", "0", "-l", "16", "-g", "16", "-P", "estimate"]
    ppm = ppm if type(ppm) is int and -200 <= ppm <= 200 else 0
    return [binary, "-d", str(device.get("serial") or device["index"]), "-f", "%dM:%dM:100k" % (low, high),
            "-p", str(ppm), "-i", "1", "-1"]


def peaks(text, band, limit=8):
    """Strongest distinct bins from bounded CSV output. Values are relative dB, not calibrated power."""
    _, _, low, high = next(row for row in BANDS if row[0] == band)
    bins = {}
    for line in text[-65536:].splitlines():
        columns = line.split(",")
        if not 7 <= len(columns) <= 1030:
            continue
        try:
            start, end, step, samples = map(float, columns[2:6])
            if not all(math.isfinite(n) for n in (start, end, step, samples)) or \
                    not 0 < step <= 5000000 or not 0 < end - start <= 40000000 or samples <= 0:
                continue
            for index, cell in enumerate(columns[6:]):
                frequency, power = start + (index + .5) * step, float(cell)
                if not math.isfinite(power) or not -200 <= power <= 100 or frequency >= end:
                    continue
                if low * 1e6 <= frequency <= high * 1e6:
                    key = round(frequency)
                    bins[key] = max(power, bins.get(key, -200))
        except (ValueError, OverflowError):
            continue
    return sorted(bins.items(), key=lambda row: (-row[1], row[0]))[:limit]
