"""USB LoRa sticks: an SX1262 behind a CH341 bridge, such as the Elecrow MeshStick and the MeshToad.

They are found in sysfs without being opened: the bridge's USB ID is 1a86:5512, and the product name the stick's
EEPROM gives says which stick it is. The pins are those of meshtasticd's own files for these sticks
(lora-usb-meshstick-1262.yaml, lora-meshstick-1262.yaml and lora-usb-meshtoad-e22.yaml): chip select on D0, RX enable
on D1, reset on D2, BUSY on D4 and DIO1 on D6, with a 1.8 V TCXO on DIO3 and the RF switch on DIO2. A stick that gives
no known name is wired as a MeshToad, as sticks such as the Glytch Mesh Mod are set up for.

A radio here is the same SX1262 driver as the cap's: only how its bytes and lines get there differs.
"""

from collections import namedtuple
from contextlib import ExitStack
from pathlib import Path
import threading
import time

from quartermaster.lora import ch341, sx1262

SYS_USB = Path("/sys/bus/usb/devices")
VENDOR, PRODUCT = "1a86", "5512"
CS, RXEN, RESET, SCK, MOSI, BUSY, DIO1 = 0x01, 0x02, 0x04, 0x08, 0x20, 0x10, 0x40
DIRECTIONS = 0x2F               # CS, RX enable, reset, SCK and MOSI drive; BUSY and DIO1 are read
PROBE = CS | SCK | MOSI         # all an unnamed CH341 is given to drive before it answers as a radio
IDLE = CS | RESET
SYNC_AT_RESET = b"\x14\x24"     # the SX1262's LoRa sync word out of reset: anything else is not one

Kind = namedtuple("Kind", "label rxen max_dbm tx_gain")
KINDS = {
    "meshstick": Kind("MeshStick", True, 22, 0),
    "meshstick-v1": Kind("MeshStick", False, 22, 0),
    # A MeshToad can have a 1 W amplifier and draw up to 900 mA, more than a USB port may give a Cardputer: its own
    # file suggests 10 dBm, and the amplifier's gain is taken off what a send may use.
    "meshtoad": Kind("MeshToad", True, 10, 8),
    "unknown": Kind("LoRa stick", True, 10, 8),
}

Stick = namedtuple("Stick", "port bus address product serial kind")


class NotLora(sx1262.RadioError):
    """The device answered, and not as a LoRa radio. Only this, never a USB error on the way, means it is no radio."""

    def __init__(self):
        super().__init__(sx1262.ABSENT)


def looks_like_lora(sync):
    """Whether two bytes read at the SX1262's sync word register are a LoRa sync word, which it keeps as two bytes
    that each end in 4 (0x14 0x24 out of reset, 0x24 0xB4 for Meshtastic). Nothing else gives that by chance: a
    device that is not there reads all zeros or all ones."""
    return len(sync) == 2 and all(byte & 0x0F == 4 for byte in sync)


def kind_of(product):
    name = (product or "").strip().upper()
    if name.startswith("MESHSTICK 1262"):
        return "meshstick"
    if name.startswith("MESHSTICK"):
        return "meshstick-v1"
    if name.startswith("MESHTOAD"):
        return "meshtoad"
    return "unknown"


def _read(path):
    try:
        return path.read_text(errors="replace").strip()
    except OSError:
        return ""


def find(sys_usb=None):
    """The LoRa sticks plugged in, in port order, read from sysfs alone. A stick is never opened here."""
    root = Path(sys_usb or SYS_USB)
    sticks = []
    try:
        entries = sorted(root.iterdir(), key=lambda entry: entry.name)
    except OSError:
        return sticks
    for entry in entries:
        if ":" in entry.name:
            continue
        if _read(entry / "idVendor").lower() != VENDOR or _read(entry / "idProduct").lower() != PRODUCT:
            continue
        try:
            bus, address = int(_read(entry / "busnum")), int(_read(entry / "devnum"))
        except ValueError:
            continue
        product = _read(entry / "product")[:64]
        sticks.append(Stick(entry.name, bus, address, product, _read(entry / "serial")[:32], kind_of(product)))
    return sticks


def label(stick):
    return KINDS[stick.kind].label if stick is not None else "LoRa stick"


class _Spi:
    """spidev's xfer2 for the SX1262 driver, through the bridge. The RX enable follows what the radio is told to
    do: on with SetRx, off with standby, SetTx and sleep, so the receive path is open only while it listens."""

    def __init__(self, device, rxen):
        self.device, self.rxen = device, rxen

    def xfer2(self, data):
        data = bytes(data)
        state = self.device.state
        if self.rxen and data:
            if data[0] == 0x82:
                state |= RXEN
            elif data[0] in (0x80, 0x83, 0x84):
                state &= ~RXEN
        try:
            self.device.lines(state & ~CS, DIRECTIONS)
            try:
                back = self.device.spi(data)
            finally:
                self.device.lines(state | CS, DIRECTIONS)
        except ch341.UsbError:
            raise sx1262.RadioError(sx1262.ABSENT) from None
        return list(back)


class _Gpio:
    """BUSY, DIO1 and reset, on the bridge's lines."""

    def __init__(self, device):
        self.device = device

    def active(self, pin):
        bit = {sx1262.BUSY: BUSY, sx1262.IRQ: DIO1}[pin]
        try:
            return bool(self.device.pins() & bit)
        except ch341.UsbError:
            raise sx1262.RadioError(sx1262.ABSENT) from None

    def pulse_reset(self, stack):
        try:
            self.device.lines(self.device.state & ~RESET, DIRECTIONS)
            time.sleep(0.002)
            self.device.lines(self.device.state | RESET, DIRECTIONS)
        except ch341.UsbError:
            raise sx1262.RadioError(sx1262.ABSENT) from None


_WORDS = {ch341.ACCESS: sx1262.DENIED, ch341.BUSY: sx1262.BUSY_ELSEWHERE}


class UsbRadio(sx1262.CapRadio):
    """The SX1262 on a USB stick: the cap's driver, with its bytes going through the CH341."""

    tcxo = b"\x02\x00\x01\x40"  # 1.8 V, 5 ms to settle, as meshtasticd sets these sticks
    poll = 1 / 30               # each look at DIO1 is a USB round trip: meshtasticd looks 30 times a second

    def __init__(self, stick, device=None, find=find):
        super().__init__(None)
        self.stick = stick
        kind = KINDS[stick.kind]
        self.rxen, self.max_dbm, self.tx_gain = kind.rxen, kind.max_dbm, kind.tx_gain
        self.device_class = device or ch341.Ch341
        self.find = find

    def open(self, profile=None):
        """Open the bridge, wake the radio and check that it answers as an SX1262 in LoRa mode."""
        if self._resources is not None:
            return self
        if not any(stick[:3] == self.stick[:3] for stick in self.find()):
            raise sx1262.RadioError(sx1262.ABSENT)
        with ExitStack() as stack:
            try:
                device = self.device_class(self.stick.bus, self.stick.address)
            except ch341.Missing:
                raise sx1262.RadioError(sx1262.MISSING) from None
            except ch341.UsbError as exc:
                raise sx1262.RadioError(_WORDS.get(exc.code, sx1262.ABSENT)) from None
            except OSError:
                raise sx1262.RadioError(sx1262.ABSENT) from None
            stack.callback(device.close)
            self._spi, self._gpio = _Spi(device, self.rxen), _Gpio(device)
            self._owner = threading.get_ident()
            try:
                if self.stick.kind == "unknown":
                    self._probe(device)
                device.lines(IDLE, DIRECTIONS)
                stack.callback(self._rest, device)
                self._gpio.pulse_reset(stack)
                time.sleep(0.010)
                # Read only, and before anything is written to the radio.
                if self._read_register(0x0740, 2) != SYNC_AT_RESET:
                    raise NotLora()
                self._wake(stack, profile)
            except (ch341.UsbError, OSError):
                raise sx1262.RadioError(sx1262.ABSENT) from None
            self._resources = stack.pop_all()
        return self

    @staticmethod
    def _probe(device):
        """A CH341 that does not name itself as a stick is read before anything else, and with as little as can be:
        only chip select, the clock and data out are driven, never its reset or RX enable lines. Every line is an
        input first, which lets go of a reset an earlier open left low, and one fall of chip select wakes a radio
        that was put to sleep. It is read only once BUSY is low, as an SX1262's is when it can be talked to. One that
        does not answer with a LoRa sync word is not a radio, and every line it was given goes back to being an
        input, as it was."""
        try:
            device.lines(0, 0)
            device.lines(CS, PROBE)
            device.lines(0, PROBE)
            device.lines(CS, PROBE)
            deadline = time.monotonic() + 0.1
            while device.pins() & BUSY:
                if time.monotonic() >= deadline:
                    raise NotLora()
                time.sleep(0.002)
            device.lines(0, PROBE)
            try:
                back = device.spi(b"\x1d\x07\x40\x00\x00\x00")
            finally:
                device.lines(CS, PROBE)
            if len(back) != 6 or not looks_like_lora(back[-2:]):
                raise NotLora()
        except BaseException:
            try:
                device.lines(0, 0)
            except ch341.UsbError:
                pass
            raise

    @staticmethod
    def _rest(device):
        """Chip select up and the RX enable off, so the stick is left quiet."""
        try:
            device.lines(IDLE, DIRECTIONS)
        except ch341.UsbError:
            pass
