"""Direct NMEA fallback for the CardputerZero cap and operator-selected USB receivers."""

from datetime import datetime, timezone
import math
import os
from pathlib import Path, PurePosixPath
import re
import stat
import time


UART = Path("/dev/ttyS0")
CAP_GPS = "cap"
CAP_POWER = Path("/sys/class/leds/ext_5v_out/brightness")
SHARED_GPS = ".shared-gpsd"
UART_LOCK = ".cap-uart.lock"
USB_BAUDS = (9600, 115200, 38400, 4800, 19200, 57600, 230400, 460800)
GPS_BAUD_CHOICES = ("auto", *(str(baud) for baud in sorted(USB_BAUDS)))
USB_TTY = re.compile(r"tty(?:ACM|USB)[0-9]+")
USB_PROBE_SECONDS = 3


def cap_gps_available():
    """The CardputerZero exposes its cap rail and a dedicated GNSS UART."""
    return CAP_POWER.is_file() and UART.exists()


def _release_cap_power():
    # gpsd can keep using this rail after the recorder gives up its UART.
    try:
        if uart_available(UART) and int(CAP_POWER.read_text().strip()) > 0:
            CAP_POWER.write_text("0")
    except (OSError, ValueError):
        pass


def prepare_cap_gps(resources, stopped, radio_device):
    """Keep an explicitly requested cap powered across a handoff to gpsd."""
    if not cap_gps_available() or same_device(UART, radio_device):
        return False
    try:
        brightness = int(CAP_POWER.read_text().strip())
        if brightness > 0:
            return True
        if brightness != 0 or not uart_available(UART) or stopped.is_set():
            return False
        CAP_POWER.write_text("1")
        resources.callback(_release_cap_power)
        stopped.wait(0.15)
        return True
    except (OSError, ValueError):
        return False


def valid_usb_path(value):
    """Accept Linux USB serial device names, including persistent udev names."""
    path = PurePosixPath(value)
    if str(path) != value or ".." in path.parts:
        return False
    return (path.parent == PurePosixPath("/dev") and USB_TTY.fullmatch(path.name) is not None
            or path.parent in (PurePosixPath("/dev/serial/by-id"), PurePosixPath("/dev/serial/by-path")))


def same_device(first, second):
    if not first or not second:
        return False
    if os.path.realpath(first) == os.path.realpath(second):
        return True
    try:
        a, b = os.stat(first), os.stat(second)
        return os.path.samestat(a, b) or (stat.S_ISCHR(a.st_mode) and stat.S_ISCHR(b.st_mode)
                                           and a.st_rdev == b.st_rdev)
    except OSError:
        return False


def _usb_target(path, dev):
    try:
        target = Path(path).resolve(strict=True)
    except (OSError, RuntimeError):
        return None
    return target if target.parent == dev and USB_TTY.fullmatch(target.name) else None


def usb_gps_devices(exclude="", dev=Path("/dev")):
    """List selectable USB serial ports, preferring stable udev names for reconnects."""
    dev = Path(dev)
    selected = {}
    for pattern in ("serial/by-id/*", "serial/by-path/*", "ttyACM*", "ttyUSB*"):
        for path in sorted(dev.glob(pattern)):
            target = _usb_target(path, dev)
            if target is not None and not same_device(target, exclude):
                selected.setdefault(target, str(path))
    return list(selected.values())


def _coordinate(value, hemisphere, degrees):
    if hemisphere not in (("N", "S") if degrees == 2 else ("E", "W")):
        raise ValueError("Invalid coordinate hemisphere")
    if not re.fullmatch(rf"[0-9]{{{degrees + 2}}}(?:\.[0-9]+)?", value):
        raise ValueError("Invalid coordinate")
    minutes = float(value[degrees:])
    coordinate = int(value[:degrees]) + minutes / 60
    if minutes >= 60 or coordinate > (90 if degrees == 2 else 180):
        raise ValueError("Coordinate outside bounds")
    return -coordinate if hemisphere in ("S", "W") else coordinate


def nmea_fix(line):
    """Return a gpsd-style TPV only for complete checksum-valid GGA/RMC sentences."""
    if len(line) > 128 or not line.startswith(b"$"):
        return None
    body, sep, expected = line[1:].rstrip(b"\r\n").partition(b"*")
    if not sep or not re.fullmatch(b"[0-9a-fA-F]{2}", expected):
        return None
    checksum = 0
    for byte in body:
        checksum ^= byte
    if checksum != int(expected, 16):
        return None
    try:
        fields = body.decode("ascii").split(",")
        if not re.fullmatch(r"G[A-Z](GGA|RMC)", fields[0]):
            return None
        result = {"class": "TPV", "mode": 1}
        if fields[0].endswith("RMC"):
            if fields[2] != "A":
                return result
            lat, ns, lon, ew = fields[3:7]
            clock = fields[1].split(".")[0]
            if re.fullmatch(r"[0-9]{6}", fields[9]) and re.fullmatch(r"[0-9]{6}", clock):
                utc = datetime.strptime(fields[9] + clock, "%d%m%y%H%M%S")
                result["time"] = utc.replace(tzinfo=timezone.utc).isoformat()
        else:
            if fields[6] not in {"1", "2", "3", "4", "5"}:
                return result
            lat, ns, lon, ew = fields[2:6]
            if fields[9] and fields[10] == "M":
                altitude = float(fields[9])
                if math.isfinite(altitude):
                    result["altMSL"] = altitude
        result.update(mode=2, lat=_coordinate(lat, ns, 2), lon=_coordinate(lon, ew, 3))
        return result
    except (ValueError, IndexError, UnicodeError):
        return None


def uart_available(path=None):
    """Kernel consoles and processes with an open UART retain ownership."""
    path = Path(path) if path is not None else UART
    try:
        info = path.stat()
        if not stat.S_ISCHR(info.st_mode):
            return False
        device = info.st_rdev
        consoles = Path("/proc/consoles").read_text().splitlines()
        if any(row.split()[0] == path.name for row in consoles if row.strip()):
            return False
        for directory in Path("/proc").glob("[0-9]*/fd"):
            try:
                with os.scandir(directory) as descriptors:
                    for fd in descriptors:
                        try:
                            if fd.stat().st_rdev == device:
                                return False
                        except FileNotFoundError:
                            continue
            except FileNotFoundError:
                continue
        return True
    except OSError:
        return False


def share_gps(directory):
    """Yield an active direct GNSS reader before starting the native wardriver."""
    import fcntl
    directory = Path(directory)
    (directory / SHARED_GPS).touch(mode=0o600, exist_ok=True)
    deadline = time.monotonic() + 3
    with (directory / UART_LOCK).open("a") as lock:
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise RuntimeError("Still releasing direct GPS; retry before starting Wardriving")
                time.sleep(0.05)


def _read_speed(port, stopped, marker, update, source, speed):
    """Read bounded chunks; keep a split NMEA sentence across serial timeouts."""
    pending = b""
    discard = seen = False
    deadline = time.monotonic() + USB_PROBE_SECONDS
    while not stopped.is_set() and not marker.exists():
        chunk = port.read(min(4096, port.in_waiting or 1))
        if chunk:
            lines = (pending + chunk).split(b"\n")
            pending = lines.pop()
            for line in lines:
                if discard:
                    discard = False
                    continue
                report = nmea_fix(line)
                if report is not None:
                    report.update(source=source, baud=speed)
                    update(report)
                    seen = True
                    deadline = time.monotonic() + 15
            if len(pending) > 128:
                pending, discard = b"", True
        if source == "usb" and time.monotonic() >= deadline:
            break
    return seen


def read_direct(stopped, update, directory, usb_device="", baud="auto", radio_device=""):
    """Open only the configured receiver. Yield its descriptor before acknowledging a handoff."""
    marker = directory / SHARED_GPS
    if stopped.is_set() or marker.exists():
        return
    path = UART
    speeds = (115200,)
    if usb_device:
        if not valid_usb_path(usb_device):
            return
        path = _usb_target(usb_device, Path("/dev"))
        if path is None or same_device(path, radio_device):
            return
        speeds = USB_BAUDS if baud == "auto" else (int(baud),)
    if not uart_available(path):
        return
    try:
        import fcntl
        import serial
        with (directory / UART_LOCK).open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if marker.exists() or stopped.is_set():
                return
            with serial.Serial(str(path), speeds[0], timeout=0.5, exclusive=True) as port:
                for i, speed in enumerate(speeds):
                    if i:
                        port.baudrate = speed
                        port.reset_input_buffer()
                    seen = _read_speed(port, stopped, marker, update, "usb" if usb_device else "cap", speed)
                    if seen or stopped.is_set() or marker.exists():
                        return
    except (ImportError, OSError):
        # Capture continues with no fix while the GNSS or pyserial is absent.
        return


def read_cap_uart(stopped, update, directory):
    read_direct(stopped, update, directory)
