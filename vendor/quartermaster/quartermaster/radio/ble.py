"""Bluetooth scanning through BlueZ over D-Bus. It never connects to or pairs with a device."""

from contextlib import suppress
import hashlib
import time

from quartermaster.radio.wifi import ScanUnavailable
from quartermaster.system import faults, hardware, radio_choices

RESTART_SECONDS = 5.0
RECONNECTING = "Bluetooth controller timed out. Reconnecting…"
OBSERVATION_LIMIT = 20000
MIN_POLL_IDLE = 0.05


def fresh_observation(item, previous):
    """A changed BlueZ observation, including evidence arriving later at an unchanged signal strength.

    Identical cached snapshots are not new receptions. Only a small fingerprint is retained for each address.
    """
    address = item.get("address")
    if not address:
        return False
    fields = (item.get("address_type", 1), bool(item.get("classic")), item.get("name") or "",
              tuple(sorted(str(value) for value in item.get("uuids") or ())),
              tuple(sorted((int(key), bytes(value)) for key, value in (item.get("manufacturer") or {}).items())),
              tuple(sorted((str(key), bytes(value)) for key, value in (item.get("service_data") or {}).items())),
              bytes(item.get("raw_ad") or b""), item.get("tx_power"), item.get("appearance"))
    stamp = (item["rssi"], hashlib.blake2s(repr(fields).encode("utf-8", "replace"), digest_size=16).digest())
    if previous.get(address) == stamp:
        return False
    previous.pop(address, None)
    if len(previous) >= OBSERVATION_LIMIT:
        previous.pop(next(iter(previous)))
    previous[address] = stamp
    return True


def poll_delay(interval, began, now):
    """Honor the configured start-to-start cadence while leaving a small idle period under heavy load."""
    interval = max(0.0, float(interval))
    return max(min(interval, MIN_POLL_IDLE), interval - max(0.0, now - began))


def ble_refusal(name, text=""):
    """A short, fixable reason BlueZ refused to power on or start discovery."""
    name, text = str(name or ""), str(text or "").lower()
    if name.endswith(".Blocked") or "rfkill" in text or "blocked" in text:
        return "Bluetooth is switched off: run  sudo rfkill unblock bluetooth"
    if name.endswith((".AccessDenied", ".NotPermitted", ".NotAuthorized")):
        return "No Bluetooth permission: reboot once after installing"
    if name.endswith(".NotReady"):
        return "Bluetooth adapter is not ready: run  sudo rfkill unblock bluetooth"
    return "Bluetooth refused the scan (%s)" % (name.rsplit(".", 1)[-1] or "unknown")


class BleScanner:
    """BlueZ discovery over D-Bus; one long-lived connection keeps discovery on."""

    name = "BLE"

    def __init__(self, recovery=None, source="auto", adapters=None, assignments=None, prefer_internal=False):
        self.bus = self.adapter = self.manager = None
        self.adapter_path = None
        self.started = False
        self._restarted = None
        self.recovery = recovery
        self.source = source
        self.prefer_internal = prefer_internal
        self.assignments = dict(assignments or {})
        self.adapters = hardware.bluetooth_adapters if adapters is None else adapters

    def open(self):
        """Connect to BlueZ and start LE discovery. Safe to call again after a refusal."""
        if self.started:
            return self
        calls = {}
        private = self.recovery is not None or bool(self.assignments) or self.prefer_internal
        if private:
            calls["timeout"] = 4
        if self.recovery is not None:
            if self.recovery.in_progress():
                raise ScanUnavailable(RECONNECTING)
            if not self.recovery.begin():
                raise ScanUnavailable("Bluetooth discovery stopped")
        try:
            import dbus
        except ImportError as exc:
            raise ScanUnavailable("BLE needs python3-dbus") from exc
        self.dbus = dbus
        bus = None
        try:
            try:
                bus = dbus.SystemBus(private=True) if private else dbus.SystemBus()
                manager = dbus.Interface(bus.get_object("org.bluez", "/"), "org.freedesktop.DBus.ObjectManager")
                objects = manager.GetManagedObjects(**calls)
            except dbus.exceptions.DBusException as exc:
                if "AccessDenied" in str(exc.get_dbus_name()):
                    raise ScanUnavailable(ble_refusal(exc.get_dbus_name())) from exc
                raise ScanUnavailable("Bluetooth service (bluetoothd) is not running") from exc
            self._start_discovery(bus, manager, objects, calls)
            return self
        finally:
            if private and bus is not None and bus is not self.bus:
                with suppress(Exception):
                    bus.close()

    def _start_discovery(self, bus, manager, objects, calls):
        dbus = self.dbus
        available = [p for p, ifaces in objects.items() if "org.bluez.Adapter1" in ifaces]
        if self.source == "auto" and self.prefer_internal and not any(
                mode == "selected" for mode in self.assignments.values()):
            radios = self.adapters()
            eligible = radio_choices.bluetooth_names(radios, self.source, self.assignments)
            internal = {r["name"] for r in radios if r.get("external") is False and r["name"] in eligible}
            path = next((p for p in available if str(p).rsplit("/", 1)[-1] in internal), None)
            if path is None:
                path = next((p for p in available if str(p).rsplit("/", 1)[-1] in eligible), None)
        elif self.source == "auto" and not self.assignments:
            path = next(iter(available), None)
        else:
            eligible = radio_choices.bluetooth_names(self.adapters(), self.source, self.assignments)
            path = next((p for p in available if str(p).rsplit("/", 1)[-1] in eligible), None)
        if path is None:
            if self.assignments:
                self.adapter_path = None
            else:
                self._recover_if_stalled(self.adapter_path, objects)
            missing = {"external": "No USB Bluetooth adapter found",
                       "internal": "No built-in Bluetooth adapter found"}
            if self.assignments:
                raise ScanUnavailable("No selected Bluetooth radio found. Check Radio assignments.")
            raise ScanUnavailable(missing.get(self.source, "No Bluetooth adapter found"))
        self.adapter_path = path
        adapter = dbus.Interface(bus.get_object("org.bluez", path), "org.bluez.Adapter1")
        props = dbus.Interface(bus.get_object("org.bluez", path), "org.freedesktop.DBus.Properties")
        try:
            if not props.Get("org.bluez.Adapter1", "Powered", **calls):
                props.Set("org.bluez.Adapter1", "Powered", dbus.Boolean(True), **calls)
            adapter.SetDiscoveryFilter({"Transport": dbus.String("le"), "DuplicateData": dbus.Boolean(True)}, **calls)
            adapter.StartDiscovery(**calls)
        except dbus.exceptions.DBusException as exc:
            if self.recovery is not None or "InProgress" not in str(exc.get_dbus_name()):
                if self.recovery is not None:
                    try:
                        self._recover_if_stalled(path, manager.GetManagedObjects(timeout=3))
                    except dbus.exceptions.DBusException:
                        pass
                raise ScanUnavailable(ble_refusal(exc.get_dbus_name(), str(exc))) from exc
        if self.recovery is not None and not self.recovery.begin():
            raise ScanUnavailable("Bluetooth discovery stopped")
        # Only a fully started scanner is kept, so a refusal (Bluetooth blocked, adapter
        # still powering up) is retried on the next scan instead of silently finding nothing.
        self.bus, self.manager, self.adapter_path, self.adapter = bus, manager, path, adapter
        self.started = True

    def scan(self):
        if not self.started:
            self.open()
        if self.assignments:
            eligible = radio_choices.bluetooth_names(self.adapters(), self.source, self.assignments)
            if str(self.adapter_path).rsplit("/", 1)[-1] not in eligible:
                # hci numbers can be reused after unplugging. Do not read or reset a replacement controller.
                self._close_discovery(stop=False)
                self.adapter_path = None
                raise ScanUnavailable("Selected Bluetooth radio changed. Waiting for its assignment.")
        try:
            calls = {"timeout": 4} if self.recovery is not None or self.assignments or self.prefer_internal else {}
            objects = self.manager.GetManagedObjects(byte_arrays=True, **calls)
        except self.dbus.exceptions.DBusException as exc:
            self._close_discovery()
            raise ScanUnavailable("Bluetooth service stopped") from exc
        self._recover_if_stalled(self.adapter_path, objects)
        if self.recovery is not None and self.recovery.take_quiet_restart():
            self._restarted = time.monotonic()
            self._close_discovery()
            self.open()
            return []
        if not self._discovering(objects):
            now = time.monotonic()
            if self._restarted is None or now - self._restarted >= RESTART_SECONDS:
                self._restarted = now
                self._close_discovery()
                self.open()
        seen = []
        for path, interfaces in objects.items():
            device = interfaces.get("org.bluez.Device1")
            if not device or not str(path).startswith(str(self.adapter_path)) or "RSSI" not in device:
                continue
            try:
                seen.append(self._record(device))
            except Exception:
                faults.note("Reading a Bluetooth device")
        return seen

    def _recover_if_stalled(self, path, objects):
        if self.recovery is not None and path and self.recovery.check(path, objects):
            # The USB reset removes the old discovery session. Don't wait on
            # the timed-out controller again before reopening the scan.
            self._close_discovery(stop=False)
            raise ScanUnavailable(RECONNECTING)

    def _discovering(self, objects):
        """False once BlueZ dropped the scan: the adapter was removed, powered off or stopped discovery."""
        adapter = objects.get(self.adapter_path, {}).get("org.bluez.Adapter1")
        return adapter is not None and bool(adapter.get("Powered", True)) and bool(adapter.get("Discovering", True))

    @staticmethod
    def _record(device):
        manufacturer = {int(k): bytes(v) for k, v in device.get("ManufacturerData", {}).items()}
        service_data = {str(k): bytes(v) for k, v in device.get("ServiceData", {}).items()}
        uuids = [str(u) for u in device.get("UUIDs", [])]
        name = str(device.get("Name", "")) if "Name" in device else ""
        return {"address": str(device.get("Address", "")).upper(),
                "address_type": 0 if str(device.get("AddressType", "random")) == "public" else 1,
                "rssi": int(device["RSSI"]), "name": name, "uuids": uuids,
                "manufacturer": manufacturer, "service_data": service_data,
                "tx_power": int(device["TxPower"]) if "TxPower" in device else None,
                "appearance": int(device["Appearance"]) if "Appearance" in device else None,
                "classic": "Class" in device and str(device.get("AddressType", "")) == "public"
                and not device.get("ManufacturerData") and not device.get("ServiceData")}

    def close(self):
        self._close_discovery()
        if self.recovery is not None:
            self.recovery.close()

    def _close_discovery(self, *, stop=True):
        bus, adapter, started = self.bus, self.adapter, self.started
        self.started = False
        self.bus = self.adapter = self.manager = None
        if stop and started and adapter is not None:
            with suppress(Exception):
                if self.recovery is not None or self.assignments or self.prefer_internal:
                    adapter.StopDiscovery(timeout=3)
                else:
                    adapter.StopDiscovery()
        if (self.recovery is not None or self.assignments or self.prefer_internal) and bus is not None:
            with suppress(Exception):
                bus.close()
