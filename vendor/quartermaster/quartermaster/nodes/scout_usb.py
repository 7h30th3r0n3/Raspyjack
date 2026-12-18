"""One user-selected USB identity check. Never added to automatic node discovery."""

import os
from dataclasses import dataclass

from quartermaster.nodes import scout_status
from quartermaster.system import hardware


class CheckError(Exception):
    """Short, displayable diagnostics without raw serial or OS messages."""


@dataclass(frozen=True)
class Target:
    name: str
    path: str
    real: str
    stamp: tuple
    version: str = ""  # Already identified on a live Quartermaster connection.


def _stamp(stat):
    return stat.st_dev, stat.st_ino, stat.st_rdev, stat.st_ctime_ns


def _reserved(manager, path, real):
    gps = manager.gps_source
    if gps.startswith("/") and os.path.realpath(gps) == real:
        return True
    with manager.lock:
        return (manager.top_real == real or real in manager.away or path in manager.lent or
                real in manager.dragons or real in manager.twins)


def targets(manager, inventory):
    """Passive only. Espressif's native USB ID is common to many different boards."""
    if not manager.allow_scout:
        return []
    nodes = {os.path.realpath(n["port"]): n for n in manager.known() + manager.detected()
             if n["connected"] and n["port"]}
    result = []
    for item in inventory:
        path, real, name = item["path"], item["real"], item["name"]
        if not item["native"] or _reserved(manager, path, real):
            continue
        node = nodes.get(real)
        if node:
            if node["board"] != "scout-c5" or not node["firmware"]:
                continue
        elif hardware.port_mark(real) not in (None, "checked"):
            continue
        try:
            if os.path.realpath(path) == real:
                result.append(Target(name, path, real, _stamp(os.stat(real)), node["firmware"] if node else ""))
        except OSError:
            continue
    return result


def _validate(manager, target, cancelled):
    if cancelled():
        raise CheckError("Check cancelled")
    if not manager.allow_scout or target.version:
        raise CheckError("Check unavailable")
    if (manager.owner is not None or _reserved(manager, target.path, target.real) or
            hardware.port_mark(target.real) not in (None, "checked")):
        raise CheckError("Port in use")
    if (manager._present().get(target.real) != (target.name, target.path) or
            hardware.usb_id_of(target.name, manager.sys_tty) != hardware.NODE_NATIVE or
            os.path.realpath(target.path) != target.real or _stamp(os.stat(target.real)) != target.stamp):
        raise CheckError("USB device changed")


def check(manager, target, cancelled):
    """Lease just this port and verify the same connection before and after opening it."""
    owner = object()
    if not hardware.hold_port(target.real, owner):
        raise CheckError("Port busy. Try again shortly.")
    try:
        _validate(manager, target, cancelled)
        factory = manager._factory()
        if factory is None:
            raise CheckError("Serial support unavailable")
        port = factory()
        try:
            port.port, port.baudrate = target.real, 115200
            port.timeout, port.write_timeout = 0.05, 0.25
            port.exclusive = True
            port.dtr, port.rts = True, False
            port.open()
            if hasattr(port, "fileno") and _stamp(os.fstat(port.fileno())) != target.stamp:
                raise CheckError("USB device changed")
            _validate(manager, target, cancelled)
            status = scout_status.identify(port, clock=manager.clock, cancelled=cancelled)
            _validate(manager, target, cancelled)
            return status
        finally:
            port.close()
    except scout_status.IdentificationError as exc:
        raise CheckError(str(exc)) from None
    except (OSError, ValueError):
        raise CheckError("Check the USB connection") from None
    finally:
        hardware.let_go_port(target.real, owner)
