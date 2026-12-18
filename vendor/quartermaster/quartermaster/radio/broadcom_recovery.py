"""Bounded recovery of the R36MAX's supported Broadcom USB Bluetooth adapter."""

from collections import deque
from contextlib import suppress
import fcntl
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
from threading import Lock
import time
from typing import NamedTuple

from quartermaster.system import faults, hardware, powerguard


SYS_BLUETOOTH = Path("/sys/class/bluetooth")
DEV_USB = Path("/dev/bus/usb")
USBDEVFS_RESET = 0x5514
VENDOR_ID, PRODUCT_ID = 0x0a5c, 0x21e8
ADAPTER_PATH = re.compile(r"/org/bluez/(hci[0-9]+)")
LE_TIMEOUT_COMMANDS = ("0x2001", "0x200c")  # LE Set Event Mask and LE Set Scan Enable
FAILURES = 2
WINDOW = 35.0
COOLDOWN = 45.0
RESET_LIMIT = 2
RESET_DEADLINE = 5.0
QUIET_RESTART_AFTER = 25.0


class UsbTarget(NamedTuple):
    interface: Path
    inode: int
    bus: int
    address: int


def selected_adapter(adapter_path):
    """Locate the supported device through the selected BlueZ adapter's kernel interface."""
    if not isinstance(adapter_path, str):
        return None
    match = ADAPTER_PATH.fullmatch(adapter_path)
    if match is None:
        return None
    interface = hardware._target(SYS_BLUETOOTH / match[1] / "device")
    if interface is None:
        return None
    driver = hardware._target(interface / "driver")
    if driver is None or driver.name != "btusb":
        return None
    device = hardware._usb_parent(interface)
    if device is None:
        return None
    try:
        vendor = int(hardware._read(device / "idVendor"), 16)
        product = int(hardware._read(device / "idProduct"), 16)
        if (vendor, product) != (VENDOR_ID, PRODUCT_ID):
            return None
        bus = int(hardware._read(device / "busnum"))
        address = int(hardware._read(device / "devnum"))
        if bus > 0 and 1 <= address <= 127:
            return UsbTarget(interface, interface.stat().st_ino, bus, address)
    except (OSError, ValueError):
        pass
    return None


def reset_adapter(adapter_path, target):
    """Reset only the previously selected device. Run outside the scanner worker."""
    if target is None or selected_adapter(adapter_path) != target:
        return False
    usbfs = DEV_USB / f"{target.bus:03d}" / f"{target.address:03d}"
    fd = os.open(usbfs, os.O_RDWR | os.O_CLOEXEC | os.O_NOFOLLOW)
    try:
        if not stat.S_ISCHR(os.fstat(fd).st_mode):
            return False
        descriptor = os.read(fd, 18)
        ids = (int.from_bytes(descriptor[8:10], "little"), int.from_bytes(descriptor[10:12], "little"))
        if len(descriptor) != 18 or descriptor[:2] != b"\x12\x01" or ids != (VENDOR_ID, PRODUCT_ID):
            return False
        if selected_adapter(adapter_path) != target:
            return False
        fcntl.ioctl(fd, USBDEVFS_RESET, 0)
        return True
    finally:
        os.close(fd)


def _start_reset(adapter_path, target):
    command = [sys.executable, "-B", "-m", "quartermaster.radio.broadcom_recovery", adapter_path,
               *(str(value) for value in target)]
    return subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class BroadcomRecovery:
    """Watch fresh scan timeouts and reset the selected idle adapter under a per-drive budget."""

    def __init__(self, *, active=lambda: True, clock=time.monotonic, kmsg=None, launch=None):
        self._active = active
        self._clock = clock
        self._open_kmsg = kmsg if kmsg is not None else lambda: powerguard.Kmsg(powerguard.KMSG)
        self._launch = launch if launch is not None else _start_reset
        self._lock = Lock()
        self._log = self._child = None
        self._deadline = None
        self._clear_session()

    def _clear_session(self):
        self._selection = None
        self._timeouts = deque(maxlen=FAILURES)
        self._last_poll = None
        self._attempts = 0
        self._next_reset = 0.0
        self._rssi = {}
        self._rssi_baseline = False
        self._quiet_since = None
        self._quiet_restarted = False

    def _begin(self):
        if self._log is None and self._active():
            self._log = self._open_kmsg()
            self._last_poll = self._clock()

    def begin(self):
        """Set the kernel log baseline before attempting a new drive's first BlueZ scan."""
        with self._lock:
            if not self._active():
                return False
            self._begin()
            return True

    def _cancel(self):
        if self._deadline is not None:
            with suppress(OSError):
                self._child.kill()
            self._deadline = None

    def _pending(self):
        if self._child is None:
            return False
        if self._child.poll() is not None:
            self._child = self._deadline = None
            return False
        if self._deadline is not None and self._clock() < self._deadline and self._active():
            return True
        self._cancel()
        return False

    def in_progress(self):
        """Pause discovery only until the reset exits or its deadline expires."""
        with self._lock:
            return self._pending()

    def take_quiet_restart(self):
        """Allow one soft discovery restart per stretch without new readings."""
        with self._lock:
            if (not self._active() or self._quiet_restarted or self._quiet_since is None
                    or self._clock() - self._quiet_since < QUIET_RESTART_AFTER):
                return False
            self._quiet_restarted = True
            return True

    def check(self, adapter_path, objects):
        """Consume new scan errors and return whether a guarded reset was launched."""
        with self._lock:
            if not self._active() or self._pending():
                return False
            self._begin()
            if self._log is None:
                return False
            now = self._clock()
            lines = self._log.lines()
            if now - self._last_poll > WINDOW:
                lines = ()
            self._last_poll = now
            target = selected_adapter(adapter_path)
            selection = adapter_path, target
            if selection != self._selection:
                self._selection = selection
                self._timeouts.clear()
                self._rssi_baseline = False
                self._quiet_since = None
            adapter = objects.get(adapter_path, {}).get("org.bluez.Adapter1")
            if target is None or adapter is None:
                self._quiet_since = None
                return False

            devices = {path: ifaces["org.bluez.Device1"] for path, ifaces in objects.items()
                       if path.startswith(adapter_path + "/") and "org.bluez.Device1" in ifaces}
            connected = any(device.get("Connected") for device in devices.values())
            quiet_eligible = adapter.get("Discovering") and adapter.get("Powered", True) and not connected
            if not quiet_eligible:
                self._quiet_since = None
            elif self._quiet_since is None:
                self._quiet_since = now
            if adapter.get("Discovering"):
                readings = {path.rsplit("/", 1)[-1]: int(device["RSSI"])
                            for path, device in devices.items() if "RSSI" in device}
                changed = self._rssi_baseline and any(self._rssi.get(key) != rssi for key, rssi in readings.items())
                self._rssi.update(readings)
                self._rssi_baseline = True
                if changed:
                    self._attempts = 0
                    self._timeouts.clear()
                    self._quiet_since = now if quiet_eligible else None
                    self._quiet_restarted = False
                    return False

            hci = adapter_path.rsplit("/", 1)[1]
            count = sum(lines.count(f"Bluetooth: {hci}: command {opcode} tx timeout")
                        for opcode in LE_TIMEOUT_COMMANDS)
            self._timeouts.extend([now] * min(count, FAILURES))
            if len(self._timeouts) < FAILURES or now - self._timeouts[0] > WINDOW:
                return False
            if self._child is not None or now < self._next_reset or self._attempts >= RESET_LIMIT:
                return False
            if connected or not self._active():
                return False

            self._attempts += 1
            self._next_reset = now + COOLDOWN
            self._timeouts.clear()
            self._rssi_baseline = False
            self._quiet_since = None
            try:
                self._child = self._launch(adapter_path, target)
            except OSError:
                faults.note("Starting Broadcom Bluetooth recovery")
                return False
            self._deadline = now + RESET_DEADLINE
            return True

    def close(self):
        """End recovery for this drive and release the log reader."""
        with self._lock:
            if self._log is not None:
                self._log.close()
                self._log = None
            if self._child is not None:
                self._cancel()
                with suppress(subprocess.TimeoutExpired):
                    self._child.wait(timeout=0.1)
                self._pending()
            self._clear_session()


def _main(argv):
    if len(argv) != 5:
        return 2
    adapter_path, interface, inode, bus, address = argv
    try:
        target = UsbTarget(Path(interface), int(inode), int(bus), int(address))
        return 0 if reset_adapter(adapter_path, target) else 1
    except (OSError, ValueError):
        return 1


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
