"""The battery level, and the 5 V supplies of the cap connector and the Grove port.

The CardputerZero leaves both supplies off, so a GPS on the Cap LoRa-1262 or on the Grove port
stays silent until they are switched on. Whatever this app switches on, it switches off again.
"""

from pathlib import Path
import re
import threading
import time

RAILS = (Path("/sys/class/leds/ext_5v_out/brightness"), Path("/sys/class/leds/grove_5v_out/brightness"))
SUPPLIES = Path("/sys/class/power_supply")
TOP_USB = Path("/sys/class/leds/ext_usb_gpio_fun/brightness")


def top_usb_keeps(path, switch=TOP_USB):
    """True for the top port's 5 V while its D+ and D- are a USB port: a USB board there runs on it, so it stays on."""
    return Path(path) == RAILS[0] and _word(Path(switch)) not in ("", "0", None)


def _word(path):
    """What a file says: "" when it is not there, None when it is there and cannot be read."""
    try:
        return path.read_text(errors="replace").strip()
    except FileNotFoundError:
        return ""
    # A read the kernel answers with "try again" reaches Python as a TypeError.
    except (OSError, TypeError):
        return None


def battery(root=SUPPLIES):
    """The device's own battery as {"percent", "charging"}, or None when the system reports none.

    A wireless keyboard or mouse reports a battery of its own, marked with the scope "Device".
    A reading with a part that could not be read is no reading: the fuel gauge misses one now and then.
    """
    try:
        supplies = sorted(Path(root).iterdir())
    except OSError:
        return None
    for supply in supplies:
        if _word(supply / "type") != "Battery" or _word(supply / "scope") == "Device":
            continue
        level, status, present = (_word(supply / name) for name in ("capacity", "status", "present"))
        if None in (level, status, present):
            return None
        if re.fullmatch("[0-9]{1,3}", level) and int(level) <= 100 and present != "0":
            return {"percent": int(level), "charging": status == "Charging"}
    return None


class Rails:
    """Switches the supplies on for whoever needs them, and off again once nobody does.

    Each user names itself, "gps" or "lora", so that the GPS never cuts the supply the LoRa radio runs on."""

    def __init__(self, paths=RAILS, keep=top_usb_keeps):
        self.paths = [Path(path) for path in paths]
        self.keep = keep
        self._original = {}
        self._switched_at = {}
        self._users = {}
        self._lock = threading.Lock()

    def switched_on_at(self, path):
        """Monotonic timestamp when this Rails instance switched path on from 0, else None."""
        with self._lock:
            return self._switched_at.get(Path(path))

    def on(self, user="gps", paths=None):
        """Switch on every supply that is off. True when one was switched on just now."""
        switched = False
        with self._lock:
            for path in self.paths if paths is None else [Path(path) for path in paths]:
                if path in self._original:
                    self._users[path].add(user)
                    continue
                try:
                    value = path.read_text().strip()
                    if value == "0":
                        path.write_text("1")
                        self._original[path] = value
                        self._switched_at[path] = time.monotonic()
                        self._users.setdefault(path, set()).add(user)
                        switched = True
                except OSError:
                    continue
        return switched

    def retain_on(self, user, paths=None):
        """Retain supplies that are already on, without switching anything on.

        This shares the existing owners' lifetime. Supplies enabled outside
        this Rails instance stay untouched when the passive claim is released.
        The caller must use the same Rails instance as the other supply users.
        """
        if user is None:
            return False
        wanted = list(dict.fromkeys(self.paths if paths is None else [Path(path) for path in paths]))
        if not wanted:
            return False
        with self._lock:
            try:
                values = [path.read_text().strip() for path in wanted]
                if any(not value.isdecimal() or int(value) <= 0 for value in values):
                    return False
            except (OSError, TypeError, ValueError):
                return False
            for path in wanted:
                self._users.setdefault(path, set()).add(user)
        return True

    def restore(self, user="gps"):
        """Put back what was switched on, except a supply someone else still needs."""
        with self._lock:
            for path in list(dict.fromkeys((*self._original, *self._users))):
                users = self._users.get(path, set())
                users.discard(user)
                if users and user is not None:
                    continue
                try:
                    if path in self._original and not (self._original[path] == "0" and self.keep(path)):
                        path.write_text(self._original[path])
                except OSError:
                    pass
                self._original.pop(path, None)
                self._switched_at.pop(path, None)
                self._users.pop(path, None)

    def restore_all(self):
        self.restore(None)
