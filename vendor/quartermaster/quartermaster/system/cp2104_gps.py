"""Receive NMEA from one explicitly selected CP2104 without a kernel serial driver."""

from contextlib import contextmanager, suppress
from functools import partial
from pathlib import Path
from urllib.parse import quote

from quartermaster.system.hardware import USB_GPS, _read


USB_DEVICES = Path("/sys/bus/usb/devices")
VENDOR_ID, PRODUCT_ID = 0x10C4, 0xEA60
USB_ID = f"{VENDOR_ID:04x}:{PRODUCT_ID:04x}"

# Silicon Labs AN571, CP210x interface control requests.
WRITE_INTERFACE = 0x41
IFC_ENABLE, SET_BAUDRATE, SET_LINE_CTL = 0x00, 0x1E, 0x03
LINE_8N1 = 0x0800
CONTROL_TIMEOUT_MS = 500


def candidate(serial_number):
    """Report the selected unbound receiver if its USB serial number is unambiguous."""
    if not serial_number:
        return []
    try:
        devices = list(USB_DEVICES.iterdir())
    except OSError:
        return []
    matches = [device for device in devices if _read(device / "serial") == serial_number
               and f"{_read(device / 'idVendor')}:{_read(device / 'idProduct')}".lower() == USB_ID]
    if len(matches) != 1:
        return []
    device = matches[0]
    if any((interface / "driver").is_symlink() for interface in device.glob("*:*")):
        return []
    try:
        bus, address = int(_read(device / "busnum")), int(_read(device / "devnum"))
    except ValueError:
        return []
    path = "/dev/quartermaster-usb/cp2104/serial-" + quote(serial_number, safe="")
    return [{"path": path, "kind": "usb", "likely": True, "label": USB_GPS[USB_ID], "usb_id": USB_ID,
             "open_serial": partial(_open_serial, serial_number, bus, address)}]


def _bulk_input(configuration):
    for interface in configuration:
        if interface.bAlternateSetting != 0 or interface.bInterfaceClass != 0xff:
            continue
        for endpoint in interface:
            if endpoint.bEndpointAddress & 0x80 and endpoint.bmAttributes & 0x03 == 2:
                return interface.bInterfaceNumber, endpoint
    raise OSError("CP2104 has no serial input endpoint")


@contextmanager
def _open_serial(serial_number, bus, address, port, baudrate, *, timeout=0.5, exclusive=True):
    # The port is the candidate's synthetic identifier. USB claims are always exclusive.
    # Import only after sysfs identifies the opted-in receiver.
    try:
        from usb import core, util
        from usb.backend import libusb1
    except ImportError as exc:
        raise OSError("The CP2104 GPS requires PyUSB and libusb") from exc
    # Use ROCKNIX's library path because its ldconfig is outside the path
    # ctypes uses for discovery.
    backend = libusb1.get_backend(find_library=lambda _: "/usr/lib/libusb-1.0.so.0")
    if backend is None:
        backend = libusb1.get_backend()
    if backend is None:
        raise OSError("The CP2104 GPS requires libusb")
    device = core.find(idVendor=VENDOR_ID, idProduct=PRODUCT_ID, bus=bus, address=address, backend=backend)
    if device is None:
        raise OSError("The selected CP2104 GPS was unplugged")

    try:
        # Recheck after opening in case the enumeration address was reused.
        if device.serial_number != serial_number:
            raise OSError("The selected CP2104 GPS changed")
        interface, endpoint = _bulk_input(device.get_active_configuration())
        # Claiming is exclusive. When a kernel driver owns the interface this
        # fails, so the existing tty stays with the kernel driver.
        util.claim_interface(device, interface)

        def control(request, value=0, payload=None):
            device.ctrl_transfer(WRITE_INTERFACE, request, value, interface, payload, timeout=CONTROL_TIMEOUT_MS)

        control(IFC_ENABLE, 1)
        try:
            control(SET_BAUDRATE, payload=baudrate.to_bytes(4, "little"))
            control(SET_LINE_CTL, LINE_8N1)
            yield _Reader(endpoint, round(timeout * 1000), core.USBTimeoutError)
        finally:
            with suppress(core.USBError):
                control(IFC_ENABLE)
    finally:
        with suppress(core.USBError):
            util.dispose_resources(device)


class _Reader:
    """A bounded serial-like byte stream for the existing NMEA line reader."""

    def __init__(self, endpoint, timeout_ms, timeout_error):
        self._endpoint = endpoint
        self._timeout_ms = max(1, timeout_ms)
        self._timeout_error = timeout_error
        self._buffer = b""

    @property
    def in_waiting(self):
        return len(self._buffer)

    def read(self, size):
        if size <= 0:
            return b""
        if not self._buffer:
            try:
                self._buffer = bytes(self._endpoint.read(self._endpoint.wMaxPacketSize, timeout=self._timeout_ms))
            except self._timeout_error:
                return b""
        data, self._buffer = self._buffer[:size], self._buffer[size:]
        return data
