"""Receive-only MeshStick SX1262 and MeshToad E22 over a CH341 USB-SPI bridge.

The USB transactions follow the Pager port and openHop Core's CH341 transport
(e07722ea96093752ac8b3c6772d653f8b68224bf, MIT, Copyright 2025 Lloyd Newton).
The two pin maps are the meshtastic/firmware lora-usb-meshstick-1262.yaml and
lora-usb-meshtoad-e22.yaml profiles at 3447d5016c55b9e53a1bf4c029d33b3b2eeb14df.
"""

from pathlib import Path
import errno
import re
import time

from . import RadioError
from .cap import SX1262Radio


USB_PROFILES = {"meshstick": "Elecrow MeshStick SX1262", "meshtoad": "MeshToad E22 SX1262"}
_SYS_USB = Path("/sys/bus/usb/devices")
_VID, _PID = 0x1A86, 0x5512
_REVERSE = bytes(int(f"{value:08b}"[::-1], 2) for value in range(256))


def valid_port(value):
    """Linux bus-port topology, for example 1-1.2. Device addresses can change on reconnect."""
    return (isinstance(value, str) and
            re.fullmatch(r"[1-9][0-9]{0,2}-[1-9][0-9]{0,2}(?:\.[1-9][0-9]{0,2}){0,6}", value) is not None)


def _is_bridge(node):
    try:
        return (node.joinpath("idVendor").read_text().strip().lower() == "1a86" and
                node.joinpath("idProduct").read_text().strip().lower() == "5512")
    except OSError:
        return False


def list_bridges():
    """Read sysfs descriptors only. The same bridge ID is also sold for non-radio uses."""
    try:
        return sorted(node.name for node in _SYS_USB.iterdir() if valid_port(node.name) and _is_bridge(node))
    except FileNotFoundError:
        return []


def _product(node):
    try:
        with (node / "product").open(encoding="utf-8", errors="replace") as stream:
            value = stream.read(256)
    except FileNotFoundError:
        return ""  # CH341 boards without an EEPROM may have no model descriptor.
    return " ".join("".join(c if " " <= c <= "~" else " " for c in value).split())


def bridge_label(port):
    """Add the reported product name when available; never use it as a device selector."""
    if not valid_port(port):
        return "Invalid USB port"
    node = _SYS_USB / port
    if not _is_bridge(node):
        return port
    try:
        product = _product(node)
    except OSError:
        return port
    generic = {"ch341", "ch341a", "usb", "usb2", "0", "2", "spi", "i2c", "uart", "epp", "lpt", "to",
               "converter", "serial", "adapter", "bridge", "device", "parallel", "port"}
    if not set(re.findall(r"[a-z0-9]+", product.lower())) - generic:
        return port
    return f"{port}  {product[:48]}"


def _locate(port, board):
    if board not in USB_PROFILES or not valid_port(port):
        raise RadioError("Choose a supported USB LoRa board and its physical USB port")
    node = _SYS_USB / port
    if not _is_bridge(node):
        raise RadioError(f"No CH341 SPI bridge at USB port {port}")
    try:
        product = _product(node).lower()
    except OSError as exc:
        raise RadioError(f"Cannot read the USB descriptor at {port}") from exc
    if any(model in product and model != board for model in USB_PROFILES):
        raise RadioError(f"USB port {port} reports a different board; check the selection")
    if re.search(r"(?:sx)?12(?:6[18]|7[2689]|80)|lr11(?:10|21)|piggy|frametastic|rak19714", product):
        raise RadioError(f"USB port {port} reports an unsupported radio model")
    try:
        return int((node / "busnum").read_text()), int((node / "devnum").read_text())
    except (OSError, ValueError) as exc:
        raise RadioError(f"USB port {port} changed; reselect the radio") from exc


class _CH341:
    # CS, RXEN, RESET, SCK and MOSI outputs. BUSY (D4) and IRQ (D6) stay inputs.
    OUTPUTS = 0x2F
    IDLE = 0x2D  # Deassert CS and RESET, RXEN low, SPI pins idle as in the Pager driver.

    def __init__(self, device):
        self.device = device
        self.state = self.IDLE

    def write(self, data):
        try:
            written = self.device.write(0x02, data, timeout=500)
        except OSError as exc:
            raise RadioError(f"USB LoRa bridge write failed: {exc}") from exc
        if written != len(data):
            raise RadioError("Short CH341 USB write")

    def read(self, count):
        try:
            data = bytes(self.device.read(0x82, count, timeout=500))
        except OSError as exc:
            raise RadioError(f"USB LoRa bridge read failed: {exc}") from exc
        if len(data) != count:
            raise RadioError("Short CH341 USB reply")
        return data

    def outputs(self, state):
        self.write(bytes((0xAB, 0x80 | state, 0x40 | self.OUTPUTS, 0x20)))
        self.state = state

    def active(self, pin):
        self.write(b"\xa0")
        return bool(self.read(6)[0] & (1 << pin))

    def xfer2(self, outgoing):
        # The chip clocks LSB-first, so reverse each byte in both directions.
        # Keep CS asserted across *all* USB chunks in one SX1262 transaction.
        source = bytes(outgoing).translate(_REVERSE)
        incoming = bytearray()
        self.outputs(self.state & ~1)
        try:
            for offset in range(0, len(source), 31):
                chunk = source[offset:offset + 31]
                self.write(b"\xa8" + chunk)
                incoming.extend(self.read(len(chunk)))
        finally:
            self.outputs(self.state | 1)
        return incoming.translate(_REVERSE)


class UsbRadio(SX1262Radio):
    busy_pin, irq_pin = 4, 6
    tcxo_voltage = 0x02  # The two USB board profiles use DIO3 at 1.8 V.

    def __init__(self, profile, port_id, board):
        super().__init__(profile)
        self.port = port_id
        self.board = board

    def _open_bus(self, stack):
        bus, address = _locate(self.port, self.board)
        ports = tuple(map(int, self.port.split("-")[1].split(".")))
        try:
            import usb.core
            import usb.util
        except ImportError as exc:
            raise RadioError("USB LoRa needs Debian python3-usb and libusb-1.0-0") from exc
        try:
            device = usb.core.find(idVendor=_VID, idProduct=_PID, bus=bus, address=address)
            if device is None:
                raise RadioError("Selected USB radio moved or is unavailable")
            stack.callback(usb.util.dispose_resources, device)
            if tuple(device.port_numbers or ()) != ports:
                raise RadioError("Selected USB radio moved or its port path is unavailable")
            if device.is_kernel_driver_active(0):
                raise RadioError("USB LoRa interface is owned by a kernel driver")
            try:
                interface = device.get_active_configuration()[(0, 0)]
            except (IndexError, KeyError) as exc:
                raise RadioError("Selected bridge has no CH341 interface 0") from exc
            bulk = {ep.bEndpointAddress for ep in interface if ep.bmAttributes & 3 == 2 and ep.wMaxPacketSize >= 32}
            if not {0x02, 0x82} <= bulk:
                raise RadioError("Selected bridge has no CH341 SPI bulk endpoints")
            usb.util.claim_interface(device, 0)
            stack.callback(usb.util.release_interface, device, 0)
            # Recheck descriptor identity after the exclusive interface claim, before pin I/O.
            if _locate(self.port, self.board) != (bus, address):
                raise RadioError("USB radio changed during open; reselect its physical port")
            for _ in range(32):
                try:
                    if not device.read(0x82, 32, timeout=10):
                        break
                except usb.core.USBTimeoutError:
                    break
            else:
                raise RadioError("CH341 reply buffer did not become idle")
            self._gpio = self._spi = _CH341(device)
            stack.callback(self._gpio.outputs, _CH341.IDLE)
            self._gpio.outputs(_CH341.IDLE)
            self._gpio.outputs(_CH341.IDLE & ~(1 << 2))
            time.sleep(0.002)
            self._gpio.outputs(_CH341.IDLE)
        except usb.core.NoBackendError as exc:
            raise RadioError("USB LoRa needs the libusb-1.0-0 backend") from exc
        except NotImplementedError as exc:
            raise RadioError("The USB backend cannot verify exclusive access to the bridge") from exc
        except usb.core.USBError as exc:
            if exc.errno == errno.EBUSY:
                raise RadioError("USB LoRa interface busy; another program owns it") from exc
            if exc.errno in (errno.EPERM, errno.EACCES):
                raise RadioError("Permission denied opening the USB LoRa interface") from exc
            raise RadioError(f"Cannot open the selected CH341 radio: {exc}") from exc

    def _start_rx(self):
        self._gpio.outputs(self._gpio.state | (1 << 1))
        super()._start_rx()
