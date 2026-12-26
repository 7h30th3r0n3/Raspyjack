"""Read-only, per-radio Wi-Fi block evidence. Unknown state is never a block."""

from itertools import islice
from pathlib import Path
import re

NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,14}\Z")
PHY = re.compile(r"phy[0-9]+\Z")
HARD = "Wi-Fi hardware-blocked; check the radio switch"
SOFT = "Wi-Fi soft-blocked; enable Wi-Fi in OS settings"
NM_OFF = "Wi-Fi off in NetworkManager; enable Wi-Fi in OS settings"
DOWN = "Wi-Fi interface is down; check OS network settings"


def _read(path):
    try:
        with path.open() as handle:
            return handle.read(128).strip()
    except (OSError, UnicodeError):
        return ""


def read(interface, phy="", *, sys_net=Path("/sys/class/net"), sys_rfkill=Path("/sys/class/rfkill")):
    state = {"rfkill": "", "admin_up": None}
    if not isinstance(interface, str) or not NAME.fullmatch(interface):
        return state
    base = Path(sys_net) / interface
    current = _read(base / "phy80211" / "name")
    if not PHY.fullmatch(current) or (phy and current != phy):
        return state  # A replaced wlan name is not evidence about the old radio.
    flags = _read(base / "flags")
    if re.fullmatch(r"0x[0-9a-fA-F]{1,8}", flags):
        state["admin_up"] = bool(int(flags, 16) & 1)
    # Unassociated managed Wi-Fi commonly has operstate=down even with IFF_UP.
    # That says nothing about whether scanning is possible, so do not use it.
    try:
        switches = list(islice(Path(sys_rfkill).iterdir(), 128))
    except OSError:
        return state
    for switch in switches:
        if _read(switch / "type") != "wlan" or _read(switch / "name") != current:
            continue
        if _read(switch / "hard") == "1":
            state["rfkill"] = "hard"
            break
        if _read(switch / "soft") == "1":
            state["rfkill"] = "soft"
    return state


def words(state, *, nm_disabled=False, failed=False):
    if state.get("rfkill") == "hard":
        return HARD
    if nm_disabled:
        return NM_OFF
    if state.get("rfkill") == "soft":
        return SOFT
    if failed and state.get("admin_up") is False:
        return DOWN
    return ""
