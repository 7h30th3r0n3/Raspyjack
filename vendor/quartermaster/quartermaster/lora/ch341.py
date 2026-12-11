"""A CH341 USB bridge in its SPI mode (USB ID 1a86:5512), talked to through libusb-1.0 from this process.

The USB LoRa sticks (the Elecrow MeshStick, the MeshToad and the sticks made like it) put an SX1262 behind one. SPI
goes through the bridge's stream command, 31 bytes to a packet, with each byte sent least significant bit first, so
every byte is turned round on the way in and out. Chip select, reset and the RX enable are its D0 to D5 lines, set
with the UIO stream command, and BUSY and DIO1 are read on D4 and D6 with the status command.

This module knows nothing of LoRa. The protocol follows libpinedio-usb (the library meshtasticd drives these sticks
with), flashrom's ch341a_spi and the Linux CH341 drivers.

libusb is loaded only when a stick is opened, and every call waits a short time at most, so a stick pulled out in the
middle of a transfer costs the one thread that uses it a fraction of a second, and nothing else.
"""

import ctypes
import ctypes.util
import threading

VENDOR, PRODUCT = 0x1A86, 0x5512
OUT, IN = 0x02, 0x82
PACKET = 32
SPI_STREAM, UIO_STREAM, STATUS = 0xA8, 0xAB, 0xA0
UIO_OUT, UIO_DIR, UIO_END = 0x80, 0x40, 0x20
OUTPUTS = 0x3F                  # only D0 to D5 can drive a line
TIMEOUT_MS = 300

# libusb's error codes, as it names them.
IO, INVALID, ACCESS, NO_DEVICE, NOT_FOUND, BUSY, TIMEOUT, OVERFLOW, PIPE = -1, -2, -3, -4, -5, -6, -7, -8, -9

REVERSED = bytes(int("{:08b}".format(value)[::-1], 2) for value in range(256))


class UsbError(OSError):
    """A libusb call that failed, with libusb's own code."""

    def __init__(self, code, what=""):
        super().__init__("libusb %s %d" % (what, code))
        self.code = code


class Missing(UsbError):
    """libusb-1.0 is not installed."""

    def __init__(self):
        super().__init__(NOT_FOUND, "missing")


_lib = None
_lib_lock = threading.Lock()


def library():
    """libusb-1.0, loaded once and only when it is first needed."""
    global _lib
    with _lib_lock:
        if _lib is None:
            path = ctypes.util.find_library("usb-1.0") or "libusb-1.0.so.0"
            try:
                lib = ctypes.CDLL(path)
            except OSError:
                raise Missing() from None
            p, i, u8, ui, cp = ctypes.c_void_p, ctypes.c_int, ctypes.c_uint8, ctypes.c_uint, ctypes.c_char_p
            for name, args, result in (
                    ("libusb_init", [ctypes.POINTER(p)], i),
                    ("libusb_exit", [p], None),
                    ("libusb_get_device_list", [p, ctypes.POINTER(ctypes.POINTER(p))], ctypes.c_ssize_t),
                    ("libusb_free_device_list", [ctypes.POINTER(p), i], None),
                    ("libusb_get_bus_number", [p], u8),
                    ("libusb_get_device_address", [p], u8),
                    ("libusb_open", [p, ctypes.POINTER(p)], i),
                    ("libusb_close", [p], None),
                    ("libusb_set_auto_detach_kernel_driver", [p, i], i),
                    ("libusb_claim_interface", [p, i], i),
                    ("libusb_release_interface", [p, i], i),
                    ("libusb_bulk_transfer", [p, ctypes.c_ubyte, cp, i, ctypes.POINTER(i), ui], i)):
                function = getattr(lib, name)
                function.argtypes, function.restype = args, result
            _lib = lib
        return _lib


class Ch341:
    """One CH341 bridge, opened by where it sits on the bus. One thread uses it at a time."""

    def __init__(self, bus, address, lib=None, timeout_ms=TIMEOUT_MS):
        self.lib = lib or library()
        self.timeout = timeout_ms
        self.state = self.mode = 0
        self._context = ctypes.c_void_p()
        self._handle = ctypes.c_void_p()
        self._claimed = self._opened = False
        self._check(self.lib.libusb_init(ctypes.byref(self._context)), "init")
        self._inited = True
        try:
            self._open(bus, address)
            self._check(self.lib.libusb_set_auto_detach_kernel_driver(self._handle, 1), "detach", ok=(NOT_FOUND,))
            self._check(self.lib.libusb_claim_interface(self._handle, 0), "claim")
            self._claimed = True
        except BaseException:
            self.close()
            raise

    @staticmethod
    def _check(code, what, ok=()):
        if code < 0 and code not in ok:
            raise UsbError(code, what)
        return code

    def _open(self, bus, address):
        devices = ctypes.POINTER(ctypes.c_void_p)()
        count = self.lib.libusb_get_device_list(self._context, ctypes.byref(devices))
        self._check(count, "list")
        try:
            for index in range(count):
                device = devices[index]
                if self.lib.libusb_get_bus_number(device) == bus and \
                        self.lib.libusb_get_device_address(device) == address:
                    self._check(self.lib.libusb_open(device, ctypes.byref(self._handle)), "open")
                    self._opened = True
                    return
        finally:
            self.lib.libusb_free_device_list(devices, 1)
        raise UsbError(NO_DEVICE, "open")

    def _out(self, data):
        sent = ctypes.c_int(0)
        self._check(self.lib.libusb_bulk_transfer(self._handle, OUT, bytes(data), len(data), ctypes.byref(sent),
                                                  self.timeout), "write")
        if sent.value != len(data):
            raise UsbError(IO, "write")

    def _in(self, size):
        """Exactly `size` bytes, which may come in more than one piece."""
        got = b""
        while len(got) < size:
            buffer = ctypes.create_string_buffer(PACKET)
            read = ctypes.c_int(0)
            self._check(self.lib.libusb_bulk_transfer(self._handle, IN, buffer, PACKET, ctypes.byref(read),
                                                      self.timeout), "read")
            if read.value <= 0:
                raise UsbError(IO, "read")
            got += buffer.raw[:read.value]
        if len(got) != size:
            raise UsbError(OVERFLOW, "read")
        return got

    def lines(self, state, mode):
        """Drive D0 to D5: `mode` says which are outputs and `state` the level of each."""
        self.state, self.mode = state & OUTPUTS, mode & OUTPUTS
        self._out(bytes((UIO_STREAM, UIO_OUT | self.state, UIO_DIR | self.mode, UIO_END)))

    def pins(self):
        """The level of D0 to D7, one bit each."""
        self._out(bytes((STATUS,)))
        status = self._in(6)
        return status[0]

    def spi(self, data):
        """Shift `data` out and as many bytes in, most significant bit first, in packets of 31 bytes. Chip select is
        the caller's: it stays as it is for the whole transfer."""
        data = bytes(data)
        back = b""
        for start in range(0, len(data), PACKET - 1):
            piece = data[start:start + PACKET - 1]
            self._out(bytes((SPI_STREAM,)) + piece.translate(REVERSED))
            back += self._in(len(piece))
        return back.translate(REVERSED)

    def close(self):
        lib = self.lib
        if self._opened:
            if self._claimed:
                lib.libusb_release_interface(self._handle, 0)
                self._claimed = False
            lib.libusb_close(self._handle)
            self._opened = False
        if self._inited:
            lib.libusb_exit(self._context)
            self._inited = False
