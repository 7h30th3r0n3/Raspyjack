"""Explicit CardputerZero Scout factory status over its separate GPIO serial link.

This checks an already-configured link. It never configures GPIO, power, boot,
GPS, or a node, and sends only one PING followed by QUIET. The firmware UART's
31-byte usable receive ring cannot carry the factory IDENT/INFO replies safely.
"""

from dataclasses import dataclass
import os
from pathlib import Path
import re
import stat
import struct
import subprocess
import sys
import time


PORT = "/dev/ttyRFU0"
_MODEL = b"Raspberry Pi Compute Module 0 Rev 1.0\0"
_DT = "/sys/firmware/devicetree/base"
_GPIO = "/soc/gpio@7e200000"
_UART = "/soc/rpi_fw_uart@7e000000"
_PINS = _GPIO + "/rpi_fw_uart_pins@4"
_SPI = "/soc/spi@7e204000"
_DISPLAY = _SPI + "/st7789v@0"
_GPS = "/soc/serial@7e215040"
_DEVICE = "3f000000.rpi_fw_uart"
_DRIVER = "/sys/bus/platform/drivers/rpi_fw-uart"
_PONG = b"PONG scoutCapFw=1.1.0\r\n"
_QUIET = b"OK QUIET\r\n"
_MAX_LINE = 31
_MAX_BYTES = 512
_IDLE = 0.08
_CLOCK = 400_000_000
_DURATION = 5.5
_NOT_CONFIGURED = "Scout GPIO link is not configured."
_POWER_OFF = "Check Cap and Grove power in Settings."
_CLOCK_ERROR = "GPIO clock check failed. Leave the GPS setup unchanged."
_FAILED = "Could not verify factory firmware over GPIO."
_CHANGED = "GPIO connection changed. Try again."
_QUIET_ERROR = "Returning the Scout to idle was not confirmed."
_CANCELLED = "Check cancelled"


class CheckError(Exception):
    """Displayable diagnostics that contain no device output or OS details."""


@dataclass(frozen=True)
class Status:
    version: str
    transport: str = "Top GPIO"
    quiet_confirmed: bool = True
    quiet_release_byte: bool = False


def _require(condition, message=_NOT_CONFIGURED):
    if not condition:
        raise CheckError(message)


def _cells(*values):
    return struct.pack(">" + "I" * len(values), *values)


def _cell(value):
    _require(len(value) == 4)
    return struct.unpack(">I", value)[0]


def _enabled(properties):
    return properties.get("status", b"okay\0") in (b"okay\0", b"ok\0")


def _stamp(value):
    return value.st_dev, value.st_ino, value.st_rdev, value.st_ctime_ns


@dataclass(frozen=True)
class _Snapshot:
    model: bytes
    cardputer_control: bool
    powered: bool
    character_device: bool
    symlink: bool
    stamp: tuple
    device_number: tuple
    sysfs_number: tuple
    driver: str
    platform: str
    of_node: str
    display_of_node: str
    display_bound: bool
    spi_devices: tuple
    aux_clock: int
    nodes: dict


def _validate(s, *, require_power=True):
    _require(s.model == _MODEL and s.cardputer_control, "CardputerZero only")
    if require_power:
        _require(s.powered, _POWER_OFF)
    _require(s.character_device and not s.symlink and s.device_number == s.sysfs_number)
    _require((s.driver, s.platform, s.of_node) == (_DRIVER, _DEVICE, _DT + _UART))
    _require(s.display_bound and s.display_of_node == _DT + _DISPLAY and s.spi_devices == ("spi0.0",))
    _require(s.aux_clock == _CLOCK, _CLOCK_ERROR)
    nodes = s.nodes
    paths = (_GPIO, _UART, _PINS, _SPI, _GPIO + "/spi0_cs_pins", _SPI + "/spidev@1",
             "/gpio-spi-cs", _DISPLAY, _GPS)
    _require(all(path in nodes for path in paths))
    gpio, pins = (_cell(nodes[path].get("phandle", b"")) for path in (_GPIO, _PINS))
    _require(gpio not in (0, 0xFFFFFFFF) and pins not in (0, 0xFFFFFFFF, gpio))
    expected = {
        (_GPIO, "compatible"): b"brcm,bcm2835-gpio\0",
        (_GPIO, "gpio-controller"): b"", (_GPIO, "#gpio-cells"): _cells(2),
        (_UART, "compatible"): b"raspberrypi,firmware-uart\0",
        (_UART, "reg"): _cells(0x7E000000, 0x100),
        (_UART, "tx-gpios"): _cells(gpio, 7, 0), (_UART, "rx-gpios"): _cells(gpio, 22, 0),
        (_UART, "pinctrl-names"): b"default\0", (_UART, "pinctrl-0"): _cells(pins),
        (_PINS, "brcm,pins"): _cells(7, 22), (_PINS, "brcm,function"): _cells(1, 0),
        (_PINS, "brcm,pull"): _cells(0, 2),
        (_SPI, "compatible"): b"brcm,bcm2835-spi\0",
        (_SPI, "cs-gpios"): _cells(gpio, 8, 1), (_SPI, "num-cs"): _cells(3),
        (_GPIO + "/spi0_cs_pins", "brcm,pins"): _cells(8),
        (_GPIO + "/spi0_cs_pins", "brcm,function"): _cells(1),
        (_SPI + "/spidev@1", "status"): b"disabled\0",
        ("/gpio-spi-cs", "status"): b"disabled\0",
        (_DISPLAY, "reg"): _cells(0),
        (_DISPLAY, "compatible"): b"cardputerzero,st7789v_lcd\0panel-mipi-dbi-m5stack\0",
        (_GPS, "compatible"): b"brcm,bcm2835-aux-uart\0",
        (_GPS, "reg"): _cells(0x7E215040, 0x40),
    }
    _require(all(nodes[path].get(key) == value for (path, key), value in expected.items()))
    _require(all(_enabled(nodes[path]) for path in (_GPIO, _UART, _SPI, _DISPLAY, _GPS)))
    _require([path for path in nodes if path.rpartition("/")[0] == _SPI and _enabled(nodes[path])] ==
             [_DISPLAY])


def _platform(tty, sysfs):
    """Only the direct or exact two-level serial-base hierarchy is accepted."""
    platform = sysfs / "devices/platform/soc" / _DEVICE
    _require(platform.is_dir() and platform.resolve(strict=True) == platform)
    leaf = (tty / "device").resolve(strict=True)
    modern = platform / (_DEVICE + ":0") / (_DEVICE + ":0.0")
    _require(leaf in (platform, modern))
    if leaf == modern:
        _require((leaf / "driver").resolve(strict=True) == sysfs / "bus/serial-base/drivers/port")
    driver = sysfs / "bus/platform/drivers/rpi_fw-uart"
    _require((platform / "driver").resolve(strict=True) == driver and
             (driver / _DEVICE).resolve(strict=True) == platform)
    target = sysfs / "firmware/devicetree/base" / _UART.lstrip("/")
    _require((platform / "of_node").resolve(strict=True) == target and
             (leaf / "of_node").resolve(strict=True) == target)
    return platform


class _Environment:
    def __init__(self, root=Path("/"), run=subprocess.run, baudrate=115200):
        if type(baudrate) is not int or baudrate not in (38400, 115200):
            raise ValueError("Unreviewed Scout UART speed")
        self.root, self.run, self.baudrate = root, run, baudrate

    def path(self, name):
        return self.root / name.lstrip("/")

    def relative(self, path):
        return "/" + path.relative_to(self.root).as_posix()

    def snapshot(self):
        dt = self.path(_DT)
        model = (dt / "model").read_bytes()
        control = self.path("/sys/class/leds/ext_usb_gpio_fun/brightness").is_file()
        _require(model == _MODEL and control, "CardputerZero only")
        tty = self.path("/sys/class/tty/ttyRFU0")
        platform = _platform(tty, self.path("/sys"))
        paths = {_GPIO, _UART, _PINS, _SPI, _GPIO + "/spi0_cs_pins", _SPI + "/spidev@1",
                 "/gpio-spi-cs", _DISPLAY, _GPS}
        paths.update("/" + item.relative_to(dt).as_posix()
                     for item in self.path(_DT + _SPI).iterdir() if item.is_dir())
        nodes = {name: {item.name: item.read_bytes() for item in self.path(_DT + name).iterdir()
                        if item.is_file()} for name in paths if self.path(_DT + name).is_dir()}
        port = self.path(PORT)
        info = port.lstat()
        numbers = (tty / "dev").read_text().strip().split(":")
        _require(len(numbers) == 2 and all(value.isdecimal() for value in numbers))
        display = self.path("/sys/bus/spi/devices/spi0.0")
        power = self.path("/sys/class/leds/ext_5v_out/brightness").read_text().strip()
        _require(power.isdecimal(), _POWER_OFF)
        clocks = [line.split() for line in self.path("/sys/kernel/debug/clk/clk_summary").read_text().splitlines()
                  if line.split() and line.split()[0] == "aux_uart"]
        _require(len(clocks) == 1 and len(clocks[0]) >= 5 and clocks[0][4].isdigit(), _CLOCK_ERROR)
        return _Snapshot(
            model, control, int(power) > 0, stat.S_ISCHR(info.st_mode), port.is_symlink(), _stamp(info),
            (os.major(info.st_rdev), os.minor(info.st_rdev)), tuple(map(int, numbers)),
            self.relative((platform / "driver").resolve(strict=True)), platform.name,
            self.relative((platform / "of_node").resolve(strict=True)),
            self.relative((display / "of_node").resolve(strict=True)), (display / "driver").is_symlink(),
            tuple(sorted(item.name for item in display.parent.glob("spi0.*"))), int(clocks[0][4]), nodes,
        )

    def clock(self, remaining):
        _require(remaining > 0, _CLOCK_ERROR)
        result = self.run(["/usr/bin/vcgencmd", "measure_clock", "core"], capture_output=True,
                          text=True, timeout=min(0.4, remaining), check=True)
        match = re.fullmatch(r"frequency\(\d+\)=(\d+)\s*", result.stdout)
        _require(match is not None and abs(int(match[1]) - _CLOCK) <= 100000, _CLOCK_ERROR)

    def open(self):
        import serial
        from serial.serialposix import Serial

        class FixedSerial(Serial):
            # Opening a GPIO identity link must not assert modem lines or hide
            # stale bytes behind pyserial's implicit input-buffer discard.
            def _update_dtr_state(self):
                pass

            def _update_rts_state(self):
                pass

            def _reset_input_buffer(self):
                pass

        port = FixedSerial(port=None, baudrate=self.baudrate, bytesize=serial.EIGHTBITS,
                           parity=serial.PARITY_NONE, stopbits=serial.STOPBITS_ONE,
                           timeout=0.02, write_timeout=0.2, xonxoff=False, rtscts=False,
                           dsrdtr=False, exclusive=True)
        port.port = PORT
        try:
            port.open()
        except BaseException:
            port.close()
            raise
        return port

    def verify_open(self, port, snapshot):
        _require(_stamp(os.fstat(port.fileno())) == snapshot.stamp, _CHANGED)


class _Line:
    def __init__(self, quiet=False):
        self.quiet = quiet
        self.expected = _QUIET if quiet else _PONG
        self.data = bytearray()

    @property
    def release(self):
        return self.quiet and bytes(self.data) == _QUIET + b"\x80"

    @property
    def complete(self):
        return bytes(self.data) == self.expected or self.release

    def feed(self, data):
        self.data.extend(data)
        # Factory 1.1.0 can produce one release byte after flushing QUIET and
        # detaching TX. Only this exact suffix is accepted; PONG stays strict.
        _require(len(self.data) <= _MAX_LINE and
                 (self.expected.startswith(self.data) or self.release), _FAILED)


class _Reader:
    def __init__(self, port, clock, deadline, cancelled):
        self.port, self.clock, self.deadline, self.cancelled = port, clock, deadline, cancelled
        self.total = self.reads = 0

    def read(self, cleanup=False):
        if not cleanup:
            _require(not self.cancelled(), _CANCELLED)
        size = min(_MAX_LINE, _MAX_BYTES - self.total)
        _require(size > 0 and self.reads < 2048, _FAILED)
        self.reads += 1
        data = self.port.read(size)
        _require(type(data) is bytes and len(data) <= size, _FAILED)
        self.total += len(data)
        if not cleanup:
            _require(not self.cancelled(), _CANCELLED)
        return data

    def drain(self):
        until, idle = min(self.deadline, self.clock() + 0.2), self.clock()
        stale = False
        while self.clock() < until:
            if self.read():
                stale, idle = True, self.clock()
            elif self.clock() - idle >= _IDLE:
                _require(not stale, "GPIO link is not idle. Try again shortly.")
                return
        raise CheckError(_FAILED)

    def reply(self, quiet=False):
        line, complete_at = _Line(quiet), None
        # Reserve time for the fixed QUIET write/ack after PING, even on failure.
        until = min(self.clock() + 2.0, self.deadline if quiet else self.deadline - 2.2)
        while self.clock() < until:
            # Once PING is sent, finish its bounded response before QUIET even
            # after cancellation. Overlapping replies would overflow the RX ring.
            data = self.read(cleanup=True)
            if data:
                line.feed(data)
                if line.complete:
                    complete_at = self.clock()
            elif complete_at is not None and self.clock() - complete_at >= _IDLE:
                return line.release
        raise CheckError(_QUIET_ERROR if quiet else _FAILED)


def _exchange(port, clock, deadline, cancelled):
    reader = _Reader(port, clock, deadline, cancelled)
    sent, release, error = False, False, None
    try:
        reader.drain()
        _require(not cancelled(), _CANCELLED)
        _require(clock() + 2.3 < deadline, _FAILED)
        sent = True  # A failed/partial write can still reach the factory parser.
        _require(port.write(b"PING\n") == 5, _FAILED)
        reader.reply()
    except CheckError as exc:
        error = exc
    except (Exception, KeyboardInterrupt):
        error = CheckError(_FAILED)
    finally:
        if sent:
            try:
                _require(port.write(b"QUIET\n") == 6, _QUIET_ERROR)
                release = reader.reply(quiet=True)
            except (Exception, KeyboardInterrupt):
                error = CheckError(_QUIET_ERROR)
    if error is not None:
        raise error
    _require(not cancelled(), _CANCELLED)
    return Status("1.1.0", quiet_release_byte=release)


def _check(environment, leases, clock, cancelled):
    deadline = clock() + _DURATION
    owner, held, port, status, error = object(), False, None, None, None
    try:
        _require(not cancelled(), _CANCELLED)
        before = environment.snapshot()
        _validate(before)
        _require(leases.port_mark(PORT) in (None, "checked"), "Scout GPIO link is busy.")
        held = leases.hold_port(PORT, owner)
        _require(held, "Scout GPIO link is busy.")
        environment.clock(deadline - clock())
        _require(not cancelled() and clock() < deadline, _CANCELLED)
        port = environment.open()
        environment.verify_open(port, before)
        after = environment.snapshot()
        _validate(after)
        _require(after == before, _CHANGED)
        environment.clock(deadline - clock())
        status = _exchange(port, clock, deadline - 0.45, cancelled)
    except CheckError as exc:
        error = exc
    except (Exception, KeyboardInterrupt):
        error = CheckError(_NOT_CONFIGURED if port is None else _FAILED)
    finally:
        if port is not None:
            try:
                port.close()
                environment.clock(deadline - clock())
            except (Exception, KeyboardInterrupt):
                error = CheckError(_CLOCK_ERROR)
        if held:
            leases.let_go_port(PORT, owner)
    if error is not None:
        raise error
    _require(not cancelled(), _CANCELLED)
    _require(clock() <= deadline, _FAILED)
    return status


def configured(*, cardputer: bool) -> bool:
    """Passively recognize a prepared interface, not a connected Scout identity.

    This only reads sysfs and device-tree properties. Power may be off so the
    accessory remains accessible and an explicit check can explain that state.
    No serial connection, command, port lease, or clock subprocess is started.
    """
    if cardputer is not True or not sys.platform.startswith("linux"):
        return False
    try:
        _validate(_Environment().snapshot(), require_power=False)
        return True
    except Exception:
        return False


def check(*, cardputer: bool, cancelled=lambda: False) -> Status:
    """Run in a worker after an explicit user action; return no scanning capability.

    Cancellation after PING still attempts bounded QUIET cleanup. The serial and
    clock subprocess timeouts share a 5.5-second job budget. Importing this module
    performs no hardware access, and a non-Cardputer caller cannot start a check.
    """
    _require(cardputer is True and sys.platform.startswith("linux"), "CardputerZero only")
    from quartermaster.system import hardware
    return _check(_Environment(), hardware, time.monotonic, cancelled)
