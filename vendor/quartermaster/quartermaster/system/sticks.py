"""What USB itself says about each RTL-SDR stick: its serial number, whether it is an RTL-SDR Blog V4, and whether the
kernel's TV driver sits on it. All of it is read from sysfs, so no program opens the stick to find out and a stick a
wardrive listens with is never disturbed."""

import os
from collections import namedtuple
from pathlib import Path

from quartermaster.system import hardware
from quartermaster.system.names import one_line

# The TV receiver driver Linux loads for the same chip. A stick it holds cannot be read as a radio until it lets go.
TV_DRIVERS = ("dvb_usb_rtl28xxu", "dvb_usb_v2", "rtl2832", "rtl2832_sdr")
# The RTL-SDR Blog V4 is told by these two strings, which is also how its driver knows it.
V4_MAKER, V4_PRODUCT = "RTLSDRBlog", "Blog V4"
TEXT = 40

Stick = namedtuple("Stick", "port usb_id maker product serial driver")


def v4(stick):
    """Whether a stick is an RTL-SDR Blog V4, which only a new enough rtl-sdr can tune."""
    return stick is not None and stick.maker == V4_MAKER and stick.product == V4_PRODUCT


def model(stick):
    """The name a stick goes by on the screen."""
    if stick is None:
        return "RTL-SDR"
    if v4(stick):
        return "RTL-SDR Blog V4"
    return " ".join(part for part in (stick.maker, stick.product) if part) or "RTL-SDR"


def tv_driver(stick):
    """Whether the kernel's TV driver holds the stick right now."""
    return stick is not None and stick.driver in TV_DRIVERS


def _driver(node):
    """The kernel driver bound to the stick's first interface, or "" when none is."""
    try:
        return os.path.basename(os.readlink(node / ("%s:1.0" % node.name) / "driver"))
    except OSError:
        return ""


def _said(path):
    """One string a USB device gives about itself, kept short and to what a screen can draw."""
    try:
        text = Path(path).read_text(errors="replace")
    except OSError:
        return ""
    return one_line(text).strip()[:TEXT]


def found(sys_usb=Path("/sys/bus/usb/devices")):
    """Every RTL-SDR stick on USB by its port, in the order the ports sort: {port: Stick}."""
    sticks = {}
    try:
        nodes = sorted(Path(sys_usb).iterdir())
    except OSError:
        return sticks
    for node in nodes:
        if not (node / "idVendor").is_file():
            continue
        usb_id = "%s:%s" % (_said(node / "idVendor").lower(), _said(node / "idProduct").lower())
        if usb_id not in hardware.RTL_SDR:
            continue
        sticks[node.name] = Stick(node.name, usb_id, _said(node / "manufacturer"), _said(node / "product"),
                                  _said(node / "serial"), _driver(node))
    return sticks
