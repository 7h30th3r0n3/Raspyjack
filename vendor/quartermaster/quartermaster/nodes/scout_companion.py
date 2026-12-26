"""Explicit Pingequa Companion connection through the CardputerZero top header.

This is separate from FLOW2. Neither construction nor availability checks open
GPIO, change the boot profile, configure GPS, or select a saved node role.
"""

from dataclasses import dataclass, replace
import math
import re
import time

from quartermaster.nodes import scout_gpio
from quartermaster.nodes.scout_managed import ConnectionCancelled, RECOVERY_MARK
from quartermaster.nodes.scout_port import native_fields
from quartermaster.radio import planner
from quartermaster.system import hardware


TRANSPORT = "scout-gpio-sync2w-v1"
PORT = "/run/quartermaster/scout-companion"
SOURCE_COMMIT = "b529da7fcae00802cc6e989720292a28fb4833b4"
FIRMWARE = "0.4.1"
_REQUIRED = frozenset(("wifi24", "wifi5", "compat", "noled", "espnow", "hub"))
_OPTIONAL = frozenset(("ble", "coord1", "obsclock1"))
_SEMVER = re.compile(r"([0-9]|[1-9][0-9]*)\.([0-9]|[1-9][0-9]*)\.([0-9]|[1-9][0-9]*)")


def _semver(value):
    if type(value) is not str:
        return None
    matched = _SEMVER.fullmatch(value)
    return tuple(int(part) for part in matched.groups()) if matched is not None else None


@dataclass(frozen=True)
class CompanionProfile:
    firmware: str = FIRMWARE
    accepted: bool = False
    source_commit: str = SOURCE_COMMIT
    expected_factory_id: str | None = None
    require_obsclock: bool = False

    def valid(self):
        identity = self.expected_factory_id
        return self.accepted is True and self.firmware == FIRMWARE and self.source_commit == SOURCE_COMMIT and (
            identity is None or type(identity) is str and re.fullmatch(r"[0-9a-f]{12}", identity) is not None and
            identity not in ("000000000000", "ffffffffffff"))

    def matches(self, hello):
        if not self.valid() or not isinstance(hello, dict):
            return False
        identity = hello.get("id")
        caps = hello.get("capabilities", ())
        reported_ver, min_ver = _semver(hello.get("firmware")), _semver(self.firmware)
        return type(identity) is str and re.fullmatch(r"[0-9a-f]{12}", identity) is not None and \
            identity not in ("000000000000", "ffffffffffff") and \
            (self.expected_factory_id is None or identity == self.expected_factory_id) and \
            hello.get("protocol") == "1" and reported_ver is not None and min_ver is not None and \
            reported_ver >= min_ver and \
            type(hello.get("chip")) is str and re.fullmatch(r"[0-9]{1,2}\.[0-9]{1,2}", hello["chip"]) is not None and \
            (hello.get("flash_mb"), hello.get("psram_mb"), hello.get("board")) == (4, 0, "scout-c5") and \
            isinstance(caps, (tuple, list, frozenset)) and all(type(cap) is str for cap in caps) and \
            len(caps) == len(set(caps)) and _REQUIRED <= set(caps) <= _REQUIRED | _OPTIONAL and \
            (not self.require_obsclock or "obsclock1" in caps) and \
            hello.get("country") in planner.COUNTRIES and hello.get("state") in ("idle", "run") and \
            type(hello.get("plan")) is int and 0 <= hello["plan"] <= 0xffffffff


class _OwnedPort:
    """Release only this connection's power and port leases, even on open errors."""

    def __init__(self, port, release):
        self._port, self._release = port, release
        self._released = False

    def __getattr__(self, key):
        return getattr(self._port, key)

    def close(self):
        if self._released:
            return
        try:
            self._port.close()
        finally:
            self._released = True
            self._release()


class CompanionConnector:
    """Strict, opt-in connector accepted by the existing native-node manager."""

    def __init__(self, *, cardputer=False, enabled=False, profile=None, cancelled=None,
                 scan_band="5", rails=None, recovery=False, leases=hardware,
                 monotonic=time.monotonic, port_factory=None):
        self.cardputer, self.enabled = cardputer is True, enabled is True
        self.profile, self.cancelled = profile, cancelled or (lambda: False)
        self.scan_band = scan_band if scan_band in ("2.4", "5", "all") else "5"
        self.rails, self.recovery, self.leases = rails, recovery is True, leases
        self.monotonic, self.port_factory = monotonic, port_factory
        self.error, self._phase = "", "preparing"

    def available(self):
        return self.cardputer and self.enabled and type(self.profile) is CompanionProfile and self.profile.valid()

    def progress_snapshot(self):
        return {"phase": self._phase, "remaining_seconds": None}

    def recovery_factory(self, node_id):
        values = {key: getattr(self, key) for key in (
            "cardputer", "enabled", "scan_band", "rails", "leases", "monotonic", "port_factory")}
        values["profile"] = replace(self.profile, expected_factory_id=node_id)
        return lambda cancelled: CompanionConnector(**values, recovery=True, cancelled=cancelled)

    def open(self):
        from quartermaster.nodes.esp32 import command, hello_record, identity_record
        from quartermaster.nodes.scout_companion_transport import open_port

        if not self.available():
            raise ValueError("Pingequa Companion host profile is not approved")
        owner, held, powered, raw = object(), [], False, None
        self.error, self._phase = "", "preparing"

        def check():
            if self.cancelled():
                raise ConnectionCancelled("Scout connection was cancelled")

        def release():
            nonlocal powered
            if raw is not None and getattr(raw, "failure_reason", ""):
                self.leases.mark_port(PORT, RECOVERY_MARK)
            if powered:
                self.rails.restore(owner)
                powered = False
            for path in reversed(held):
                self.leases.let_go_port(path, owner)
            held.clear()

        try:
            check()
            # The common FLOW2 lease also fences in-process factory checks. The
            # transport's independent kernel lock fences other processes.
            if self.leases.port_mark(scout_gpio.PORT) not in (None, "checked"):
                raise ValueError("Existing Scout GPIO session must be closed before Companion migration")
            allowed = (None, "checked", RECOVERY_MARK) if self.recovery else (None, "checked")
            if self.leases.port_mark(PORT) not in allowed:
                raise ValueError("Scout Companion connection requires recovery")
            for path in (scout_gpio.PORT, PORT):
                if not self.leases.hold_port(path, owner):
                    raise ValueError("Scout GPIO link is busy")
                held.append(path)
            if self.rails is not None:
                if not self.rails.retain_on(owner, [hardware.TOP_PORT_POWER]):
                    raise ValueError("Scout power is unavailable; no GPIO connection opened")
                powered = True
            raw = (self.port_factory or open_port)(cardputer=True, approved_profile=self.profile,
                                                   cancelled=self.cancelled, monotonic=self.monotonic)
            port = _OwnedPort(raw, release)
            self._phase = "verifying"
            # A transport restart must discard old sessions before it returns.
            # STOP and USB then establish idle wired mode before a fresh HELLO.
            for name in ("STOP", "USB"):
                self._exchange(raw, command(name), name, check)
            hello_command = command("HELLO")
            if raw.write(hello_command) != len(hello_command):
                raise OSError("Incomplete Scout Companion command")
            identity = hello = None
            acknowledged = False
            began = self.monotonic()
            for _ in range(256):
                check()
                now = self.monotonic()
                if not math.isfinite(now) or not began <= now <= began + 8:
                    raise OSError("Scout Companion identity timed out")
                line, _ = raw.read_node_record()
                if not line:
                    continue
                fields, kind, offset, source = native_fields(line)
                if offset or source or kind in (b"W", b"B", b"R"):
                    raise ValueError("Scout Companion did not enter an idle session")
                fields = [item.decode("ascii") for item in fields]
                if kind == b"I":
                    identity = identity_record(fields)
                elif kind == b"H":
                    hello = hello_record(fields)
                    if identity is None or not self.profile.matches(hello) or hello["state"] != "idle":
                        raise ValueError("Scout Companion firmware or hub capability is not verified")
                    hello_fields = fields
                elif kind == b"A" and len(fields) == 5 and fields[2] == "HELLO":
                    if fields[3] != "ok":
                        raise ValueError("Scout Companion HELLO was refused")
                    acknowledged = True
                    if hello is None:
                        identity = None
                elif hello is None:
                    identity = None
                if identity and hello and acknowledged:
                    if identity["factory"] != hello["id"]:
                        raise ValueError("Scout Companion identity and HELLO disagree")
                    port.verified_hello, port.verified_identity = hello_fields, [
                        "I", "1", identity["factory"], identity["legacy"], "efuse6"]
                    port.profile = replace(self.profile, expected_factory_id=hello["id"])
                    locked_firmware = hello["firmware"]
                    port.verify_hello = lambda candidate, profile=port.profile, fw=locked_firmware: (
                        profile.matches(candidate) and isinstance(candidate, dict) and
                        candidate.get("firmware") == fw)
                    self.leases.mark_port(PORT, None)
                    self._phase = "connected"
                    return port
            raise OSError("Scout Companion identity did not complete")
        except Exception as exc:
            self._phase = "cancelled" if isinstance(exc, ConnectionCancelled) else "failed"
            self.error = "Scout connection was cancelled" if isinstance(exc, ConnectionCancelled) else \
                "Pingequa Companion connection failed; check its separate host profile and firmware"
            try:
                if raw is not None:
                    raw.close()
            finally:
                release()
            raise

    def _exchange(self, port, line, name, check):
        if port.write(line) != len(line):
            raise OSError("Incomplete Scout Companion command")
        began = self.monotonic()
        for _ in range(256):
            check()
            now = self.monotonic()
            if not math.isfinite(now) or not began <= now <= began + 8:
                break
            data, _ = port.read_node_record()
            if not data:
                continue
            fields, kind, offset, source = native_fields(data)
            if kind == b"A" and not offset and source is None and len(fields) == 5 and fields[2] == name.encode("ascii"):
                if fields[3] != b"ok":
                    raise ValueError("Scout Companion idle command was refused")
                return
        raise OSError("Scout Companion idle acknowledgement timed out")
