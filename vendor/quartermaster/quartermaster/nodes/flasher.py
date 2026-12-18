"""Flashes the node firmware onto an ESP32-C5, C3, C6 or S3 through the loader in its ROM, over pyserial alone.

Follows Espressif's documented serial protocol: SLIP frames, the ROM's commands and its reset lines.
"""

import functools
import hashlib
import json
import operator
import os
import re
import struct
import time
import zlib
from collections import namedtuple

ASSETS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets")
MANIFEST = os.path.join(ASSETS, "node", "quartermaster-node.json")
SCOUT_MANIFEST = os.path.join(ASSETS, "node", "scout", "quartermaster-node.json")
SCOUT_GPIO_MANIFEST = os.path.join(ASSETS, "node", "scout", "gpio", "quartermaster-node.json")
SCOUT_PROFILES = ("scout", "scout-gpio")

FLASH_BEGIN, FLASH_DATA, SYNC, WRITE_REG, READ_REG = 0x02, 0x03, 0x08, 0x09, 0x0A
SPI_SET_PARAMS, SPI_ATTACH, CHANGE_BAUDRATE = 0x0B, 0x0D, 0x0F
DEFL_BEGIN, DEFL_DATA, FLASH_MD5, SECURITY_INFO = 0x10, 0x11, 0x13, 0x14
INVALID = 0x05

Chip = namedtuple("Chip", "key name efuse spi wdt force")
C5_ID, C3_ID, C6_ID, S3_ID = 23, 5, 13, 9
CHIPS = {
    C5_ID: Chip("esp32c5", "ESP32-C5", 0x600B4800, 0x60003000, "lp", None),
    C3_ID: Chip("esp32c3", "ESP32-C3", 0x60008800, 0x60002000, (0x60008000, 0x90, 0xA8, 0xAC, 0xB0), 0x600080F4),
    C6_ID: Chip("esp32c6", "ESP32-C6", 0x600B0800, 0x60003000, "lp", None),
    S3_ID: Chip("esp32s3", "ESP32-S3", 0x60007000, 0x60002000, (0x60008000, 0x98, 0xB0, 0xB4, 0xB8), 0x6000812C),
}
C5_MAGIC = (0x1101406F, 0x63E1406F, 0x5FD1406F, 0x30E1706F)
C6_MAGIC = (0x2CE0806F,)
MAGIC_REG = 0x40001000
EFUSE_REVISION = 0x600B4800 + 0x44 + 8
UART_CLKDIV = 0x60000014
PCR_SYSCLK = 0x60096110
SPI = 0x60003000
SPI_USR, SPI_USR2, SPI_MISO_DLEN, SPI_W0 = 0x18, 0x20, 0x28, 0x58
SPI_CMD_USR = 1 << 18
LP_WDT = 0x600B1C00
WDT_KEY = 0x50D83AA1
SWD_KEY = 0x8F1D312A

ROM_BAUD = 115200
NODE_BAUD = 921600
BLOCK = 0x400
SECTOR = 0x1000
OTADATA_SIZE = 0x2000
TABLE_SIZE = 0xC00
ATTEMPTS = 3


def classic(delay):
    return (("dtr", False), ("rts", True), 0.1, ("dtr", True), ("rts", False), delay, ("dtr", False))


CLASSIC, CLASSIC_SLOW = classic(0.05), classic(0.55)
USB_JTAG = (("rts", False), ("dtr", False), 0.1, ("dtr", True), ("rts", False), 0.1,
            ("rts", True), ("dtr", False), ("rts", True), 0.1, ("dtr", False), ("rts", False))

NO_ANSWER = "No ESP32 answered. Hold BOOT, plug the board in again, and retry."
NO_PORT = "The board's port could not be opened. Plug the board in again and retry."
LOST = "The board stopped answering. Plug it in again and retry."
NOT_C5 = "This is not an ESP32-C5, C3, C6 or S3."
DRAGON = "This is a Dragon Detector. Quartermaster reads its alerts and does not flash it."
NO_BUILD = "Quartermaster has no node firmware for the %s. Update Quartermaster."
EARLY = "This %s is an early sample (revision %d.%d) and cannot run the node firmware."
NEWER = "This %s is a newer revision (%d.%d) than the node firmware knows. Update Quartermaster."
UNREADY = "The board answered but would not get ready for flashing. Plug it in again and retry."
NO_SERIAL = "A part of Quartermaster is missing (python3-serial). Reinstall Quartermaster."
TOO_BIG = "The node firmware does not fit on this board."
LOCKED = "This %s is locked against flashing (secure download mode)."
SECURE_BOOT = "This %s uses Secure Boot. Quartermaster's unsigned node firmware cannot be installed."
ENCRYPTED = "This %s uses flash encryption. Quartermaster's plain node firmware cannot be installed."
SECURITY_UNKNOWN = "The board's security settings could not be checked. Nothing was written."
NO_FLASH = "The flash chip of this board did not answer."
SMALL = "This board has %s of flash. A node needs 4 MB or more."
DAMAGED = "The node firmware that came with Quartermaster is damaged. Reinstall Quartermaster."
LAYOUT = "This node was set up another way. Use a first install, which also clears its settings."
FAILED = "Writing the firmware failed. Plug the board in again and retry."
MISMATCH = "The firmware on the board did not check out after writing. Retry."
GPS_PORT = "This port belongs to a GPS. Select the ESP32 USB port instead."
SCOUT_USB = "Scout needs its native USB port. GPIO flashing is not supported."
SCOUT_PROFILE = "This Scout needs its selected Scout firmware profile."
SCOUT_DETACH = "Detach Scout from the top connector and use only its USB socket."
CHIP_MISMATCH = "Selected %s, but found %s. Nothing was written."


class FlashError(Exception):
    """A failure in words the user can act on."""


class RestartNeeded(FlashError):
    """The firmware verified, but the board needs a manual reset."""


class Refused(Exception):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


class Silent(Exception):
    pass


def slip(packet):
    return b"\xc0" + packet.replace(b"\xdb", b"\xdb\xdd").replace(b"\xc0", b"\xdb\xdc") + b"\xc0"


def unslip(frame):
    return frame.replace(b"\xdb\xdc", b"\xc0").replace(b"\xdb\xdd", b"\xdb")


def checksum(data):
    return functools.reduce(operator.xor, data, 0xEF)


def per_mb(seconds, size):
    return max(3.0, seconds * size / 1e6)


def flash_bytes(jedec):
    size_id = (jedec >> 16) & 0xFF
    if 0x12 <= size_id <= 0x1C:
        return 1 << size_id
    if 0x32 <= size_id <= 0x3C:
        return 1 << (size_id - 0x20)
    return 0


def megabytes(size):
    return "%d MB" % (size >> 20) if size >= 1 << 20 else "%d KB" % (size >> 10)


def chip_named(key):
    return next((chip for chip in CHIPS.values() if chip.key == key), None)


def manifest_for(profile="standard"):
    """Keep the ordinary, Scout USB and Scout GPIO images in separate asset folders."""
    return {"standard": MANIFEST, "scout": SCOUT_MANIFEST, "scout-gpio": SCOUT_GPIO_MANIFEST}[profile]


def firmware_profile(version):
    """Classify only the explicit Scout version suffixes; malformed Scout versions fail closed."""
    if not isinstance(version, str):
        return None
    if re.fullmatch(r"[vV]?\d+\.\d+\.\d+-scout-gpio-exp\.\d+", version):
        return "scout-gpio"
    if re.fullmatch(r"[vV]?\d+\.\d+\.\d+-scout\.\d+", version):
        return "scout"
    return None if "-scout" in version else "standard"


def verify_selection(chip, expected="auto", profile="standard", native=True):
    """User selection narrows detected hardware; it never overrides the ROM identity."""
    if (expected != "auto" and chip_named(expected) is None) or profile not in ("standard", *SCOUT_PROFILES):
        raise FlashError("Unknown node firmware selection. Select the board again.")
    if profile in SCOUT_PROFILES:
        expected = "esp32c5"
        if not native:
            raise FlashError(SCOUT_USB)
    if expected != "auto" and (chip is None or chip.key != expected):
        raise FlashError(CHIP_MISMATCH % (chip_named(expected).name, chip.name if chip else "unknown chip"))


def manifest_chips(manifest):
    """The chips a manifest has firmware for. A manifest of before 1.2.0 is for the ESP32-C5 alone."""
    if isinstance(manifest.get("chips"), dict):
        return dict(manifest["chips"])
    return {manifest.get("chip", "esp32c5"): manifest}


def load(manifest_path=MANIFEST, chip="esp32c5"):
    """The manifest of one chip and a reader of its pieces, each checked against its size and SHA-256. An app given
    as a slice of the merged image is cut from it."""
    try:
        with open(manifest_path, encoding="utf-8") as f:
            top = json.load(f)
        chips = manifest_chips(top)
    except (OSError, ValueError, AttributeError) as e:
        raise FlashError(DAMAGED) from e
    if chip not in chips:
        named = chip_named(chip)
        raise FlashError(NO_BUILD % (named.name if named else chip))
    try:
        manifest = dict(chips[chip])
        profile = top.get("profile", "standard")
        if profile not in ("standard", *SCOUT_PROFILES) or manifest.get("profile", profile) != profile:
            raise ValueError("conflicting firmware profiles")
        if profile in SCOUT_PROFILES and (set(chips) != {"esp32c5"} or top.get("board") != "scout-c5"
                                   or top.get("transport") != "native-usb"):
            raise ValueError("invalid Scout firmware metadata")
        if profile == "scout-gpio" and (top.get("gpio_transport") != "scout-gpio-poll-v2" or
                                        type(top.get("gpio_baudrate")) is not int or top["gpio_baudrate"] != 38400):
            raise ValueError("invalid Scout GPIO transport metadata")
        manifest.setdefault("version", top.get("version"))
        manifest["profile"] = profile
    except (TypeError, ValueError, AttributeError) as e:
        raise FlashError(DAMAGED) from e
    folder = os.path.dirname(os.path.abspath(manifest_path))

    def piece(name, seen=()):
        try:
            if name in seen:
                raise ValueError("cyclic firmware slice")
            entry = manifest[name]
            offset = int(entry["offset"])
            if offset < 0 or int(entry["size"]) <= 0:
                raise ValueError("invalid firmware range")
            if entry.get("slice"):
                whole, base = piece(entry["slice"], seen + (name,))
                if offset < base:
                    raise ValueError("firmware slice before its image")
                data = whole[offset - base:offset - base + int(entry["size"])]
            else:
                with open(os.path.join(folder, os.path.basename(entry["file"])), "rb") as f:
                    data = f.read()
            ok = len(data) == entry["size"] and hashlib.sha256(data).hexdigest() == entry["sha256"]
        except (OSError, KeyError, TypeError, ValueError, AttributeError) as e:
            raise FlashError(DAMAGED) from e
        if not ok or offset % SECTOR:
            raise FlashError(DAMAGED)
        return data, offset
    return manifest, piece


def checked_images(manifest, piece, chip):
    """Check image identity as well as hashes before either a first install or an update.

    ESP-IDF puts esp_app_desc_t at the start of the first app segment (image offset 0x20).
    Its version distinguishes the GPIO-free Scout build from the standard C5 build; a matching
    file hash alone cannot detect a correctly hashed image packaged under the wrong profile.
    """
    merged, base = piece("merged")
    app, app_offset = piece("app")
    try:
        chip_id = next(key for key, value in CHIPS.items() if value.key == chip)
        boot = int(manifest.get("bootloader_offset", 0x2000 if chip == "esp32c5" else 0))
        version = manifest["version"]
        if not isinstance(version, str) or not version:
            raise ValueError("missing firmware version")
        if firmware_profile(version) != manifest["profile"]:
            raise ValueError("firmware version does not match its profile")
        if base != 0 or boot < base or boot >= app_offset or app_offset < base:
            raise ValueError("invalid firmware offsets")
        if merged[app_offset - base:app_offset - base + len(app)] != app:
            raise ValueError("first-install and update applications differ")

        def image_header(data):
            if len(data) < 24 or data[0] != 0xE9 or not 1 <= data[1] <= 16:
                raise ValueError("invalid ESP image header")
            if struct.unpack_from("<H", data, 12)[0] != chip_id:
                raise ValueError("image is for another chip")

        def app_header(data):
            image_header(data)
            if len(data) < 0x120 or struct.unpack_from("<I", data, 28)[0] < 256:
                raise ValueError("missing application descriptor")
            if struct.unpack_from("<I", data, 32)[0] != 0xABCD5432:
                raise ValueError("invalid application descriptor")
            actual_version = data[48:80].split(b"\0", 1)[0].decode("utf-8")
            project = data[80:112].split(b"\0", 1)[0].decode("utf-8")
            if actual_version != version or project != "quartermaster-node":
                raise ValueError("application does not match its manifest")

        image_header(merged[boot - base:])
        app_header(merged[app_offset - base:])
        app_header(app)
    except (KeyError, TypeError, ValueError, StopIteration, struct.error) as e:
        raise FlashError(DAMAGED) from e
    return (merged, base), (app, app_offset)


class Flasher:
    """connect(), then install() or write() and hard_reset(). Every failure is a FlashError in plain words."""

    def __init__(self, port_path, serial_factory=None, clock=time.monotonic, sleep=time.sleep, baud=460800):
        self.path, self.factory, self.clock, self.sleep, self.baud = port_path, serial_factory, clock, sleep, baud
        self.port = None
        self.rx = bytearray()
        self.native = False
        self.deflate = True
        self.revision = None
        self.chip = None
        self.flash_size = 0
        self.loader = False
        self.security_checked = False
        self.ready = False
        self._flash_attempted = False

    def __enter__(self):
        return self

    def __exit__(self, kind, *_):
        """Restart unchanged firmware after a preflight refusal; never boot a failed flash attempt."""
        if kind is not None and self.loader and not self._flash_attempted:
            try:
                self.hard_reset()
            except FlashError:
                pass
        self.close()

    def open(self):
        """Linux raises DTR and RTS on open and pyserial then sets DTR before RTS. Keeping DTR up until RTS is down
        never shows the board RTS alone, which resets it on either kind of port."""
        self.security_checked = False
        self.ready = False
        factory = self.factory
        if factory is None:
            try:
                import serial
            except ImportError as e:
                raise FlashError(NO_SERIAL) from e
            factory = serial.Serial
        port = factory()
        port.port, port.baudrate, port.timeout, port.write_timeout = self.path, ROM_BAUD, 0.02, 10
        port.exclusive = True
        port.dtr = True
        port.rts = False
        try:
            port.open()
        except (OSError, ValueError) as e:
            raise FlashError(NO_PORT) from e
        self.port = port
        self._lines((("dtr", False),))

    def close(self):
        self.security_checked = False
        self.ready = False
        if self.port is not None:
            try:
                self.port.close()
            except OSError:
                pass
            self.port = None

    def connect(self, native_usb):
        """Asks a running node to restart into its ROM loader, else resets the board into it with the lines that fit
        the port, then the others. Then checks the board can take the node firmware."""
        self.native = native_usb
        self.security_checked = False
        self.ready = False
        if self.port is None:
            self.open()
        usb, uart = (USB_JTAG, USB_JTAG), (CLASSIC, CLASSIC_SLOW)
        for sequence in (None,) + (usb + uart if native_usb else uart + usb):
            if self._reset_and_sync(sequence):
                break
        else:
            raise FlashError(NO_ANSWER)
        self.loader = True
        try:
            self._identify()
            self._calm_watchdogs()
            if not native_usb and sequence is not USB_JTAG:
                self._speed_up()
            self._attach()
            self.ready = True
        except Silent as e:
            raise FlashError(LOST) from e
        except Refused as e:
            raise FlashError(UNREADY) from e

    def write(self, image, offset, progress=None):
        """Writes image at offset, compressed where the ROM takes it, and checks it with the ROM's MD5.
        progress(done, total) starts over once when a compressed write did not check out and is written plainly."""
        if self.port is None:
            raise FlashError(LOST)
        if not self.security_checked:
            raise FlashError(SECURITY_UNKNOWN)
        if offset % SECTOR or offset + len(image) > self.flash_size:
            raise FlashError(TOO_BIG)
        packed = zlib.compress(image, 9) if self.deflate else None
        try:
            if packed is not None and len(packed) < len(image):
                try:
                    self._send(image, offset, progress, packed)
                    if self._verified(image, offset):
                        return
                except Refused as e:
                    if e.reason != INVALID:
                        raise
                    self.deflate = False
            self._send(image, offset, progress)
            if not self._verified(image, offset):
                raise FlashError(MISMATCH)
        except Silent as e:
            raise FlashError(LOST) from e
        except Refused as e:
            raise FlashError(FAILED) from e

    def install(self, manifest_path=MANIFEST, mode="first", progress=None):
        """first: the whole image from offset 0. update: only the app into ota_0, keeping NVS. Then resets."""
        if self.port is None:
            raise FlashError(LOST)
        if self.chip is None or not self.security_checked:
            raise FlashError(SECURITY_UNKNOWN)
        manifest, piece = load(manifest_path, self.chip.key if self.chip else "esp32c5")
        verify_selection(self.chip, profile=manifest["profile"], native=self.native)
        (merged, base), app = checked_images(manifest, piece, self.chip.key)
        if mode == "first":
            parts = [(merged, base)]
        elif mode == "update":
            try:
                table = int(manifest.get("partition_table_offset", 0x8000))
                partitions = manifest["partition_offsets"]
                otadata, ota_0 = int(partitions["otadata"]), int(partitions["ota_0"])
                ota_1 = int(partitions.get("ota_1", self.flash_size))
            except (KeyError, TypeError, ValueError, AttributeError) as e:
                raise FlashError(DAMAGED) from e
            expected = merged[table - base:table - base + TABLE_SIZE]
            if len(expected) != TABLE_SIZE or otadata % SECTOR or app[1] != ota_0 or ota_0 + len(app[0]) > ota_1:
                raise FlashError(DAMAGED)
            try:
                same = self._md5(table, TABLE_SIZE) == hashlib.md5(expected).hexdigest()
            except Silent as e:
                raise FlashError(LOST) from e
            except Refused as e:
                raise FlashError(FAILED) from e
            if not same:
                raise FlashError(LAYOUT)
            parts = [app, (b"\xff" * OTADATA_SIZE, otadata)]
        else:
            raise ValueError(mode)
        total, done = sum(len(data) for data, _ in parts), 0
        for data, offset in parts:
            self.write(data, offset, progress and (lambda n, _t, before=done: progress(before + n, total)))
            done += len(data)
        try:
            self.hard_reset()
        except FlashError as exc:
            raise RestartNeeded("Firmware verified. Reset the board with BOOT released.") from exc

    def hard_reset(self):
        """Restart the chip, using a full system reset for a verified native-USB C5, then close the port."""
        if self.port is None:
            return
        try:
            if self.native and self.ready and self.security_checked and self.chip == CHIPS[C5_ID]:
                self._reset_c5_usb()
                return
            hold = 0.2 if self.native else 0.1
            if self.chip is not None and self.chip.force:
                try:
                    self._write_reg(self.chip.force, 0, 1)
                except (FlashError, Silent, Refused):
                    pass
            self._lines((("dtr", False), ("rts", True), hold, ("rts", False)) + ((0.2,) if self.native else ()))
        finally:
            self.close()

    def _reset_c5_usb(self):
        """esptool 5.4 ESP32C5ROM.watchdog_reset: RTS alone can leave native USB in download mode."""
        # C5 explicitly enables ESP32C3ROM.watchdog_reset using the LP watchdog addresses inherited from C6.
        # These are volatile watchdog registers; this does not alter GPIO, flash or eFuses.
        armed = False
        try:
            try:
                self._write_reg(LP_WDT + 0x18, WDT_KEY)
                self._write_reg(LP_WDT + 0x04, 2000)
                self._write_reg(LP_WDT, (1 << 31) | (5 << 28) | (1 << 8) | 2)
                armed = True  # Only an acknowledged arm command permits an expected USB disconnect.
            finally:
                try:
                    self._write_reg(LP_WDT + 0x18, 0)
                except (FlashError, Silent, Refused) as exc:
                    # Preserve any earlier error. After arming, USB may disappear before the lock reply.
                    disconnected = isinstance(exc, Silent) or isinstance(exc, FlashError) and str(exc) == LOST
                    if armed and not disconnected:
                        raise
        except Silent as exc:
            raise FlashError(LOST) from exc
        except Refused as exc:
            raise FlashError(UNREADY) from exc
        self.sleep(0.5)

    def _lines(self, steps):
        try:
            for step in steps:
                if isinstance(step, float):
                    self.sleep(step)
                else:
                    setattr(self.port, step[0], step[1])
        except OSError as e:
            raise FlashError(LOST) from e

    def _flush(self):
        try:
            self.port.reset_input_buffer()
        except OSError as e:
            raise FlashError(LOST) from e
        self.rx.clear()

    def _reset_and_sync(self, sequence):
        """sequence None asks the node firmware for its ROM loader, which it takes up to 2 s to reach."""
        if sequence is None:
            try:
                self.port.baudrate = NODE_BAUD
                self.port.write(b"#BOOTLOADER\n")
                self.port.flush()
                self.port.baudrate = ROM_BAUD
            except (OSError, ValueError) as e:
                raise FlashError(LOST) from e
        else:
            self._lines(sequence)
        self._flush()
        for _ in range(5 if sequence else 20):
            try:
                self._command(SYNC, b"\x07\x07\x12\x20" + b"\x55" * 32, timeout=0.1)
            except (Silent, Refused):
                continue
            self.sleep(0.05)
            self._flush()
            return True
        return False

    def _frame(self, deadline):
        rx = self.rx
        while True:
            start = rx.find(0xC0)
            if start < 0:
                rx.clear()
            else:
                end = rx.find(0xC0, start + 1)
                if end > 0:
                    frame = bytes(rx[start + 1:end])
                    del rx[:end]
                    if frame:
                        return unslip(frame)
                    continue
            if self.clock() > deadline:
                raise Silent()
            rx += self.port.read(max(1, self.port.in_waiting))

    def _command(self, op, data=b"", chk=0, timeout=3.0, size=0):
        """Sends one command; the value and the first size bytes of the answer. Refused carries the ROM's reason."""
        try:
            self.port.write(slip(struct.pack("<BBHI", 0, op, len(data), chk) + data))
            deadline = self.clock() + timeout
            while True:
                frame = self._frame(deadline)
                if len(frame) >= 8 and frame[0] == 1 and frame[1] == op:
                    break
        except OSError as e:
            raise FlashError(LOST) from e
        status = frame[8 + size:10 + size]
        if len(status) < 2 or status[0]:
            raise Refused(status[1] if len(status) == 2 else 0)
        return struct.unpack_from("<I", frame, 4)[0], frame[8:8 + size]

    def _read(self, address):
        return self._command(READ_REG, struct.pack("<I", address))[0]

    def _write_reg(self, address, value, mask=0xFFFFFFFF):
        self._command(WRITE_REG, struct.pack("<IIII", address, value, mask, 0))

    def _identify(self):
        chip = None
        flags = crypt_count = None
        try:
            info = self._command(SECURITY_INFO, size=20)[1]
            flags, chip = struct.unpack_from("<I", info)[0], struct.unpack_from("<I", info, 12)[0]
            crypt_count = info[4]
        except Refused:
            pass
        if chip is None:
            try:
                magic = self._read(MAGIC_REG)
                chip = C5_ID if magic in C5_MAGIC else C6_ID if magic in C6_MAGIC else 0
            except Refused:
                chip = 0
        self.chip = CHIPS.get(chip)
        if self.chip is None:
            raise FlashError(NOT_C5)
        name = self.chip.name
        if flags is not None and flags & 1 << 2:
            raise FlashError(LOCKED % name)
        self.revision = self._revision()
        if chip == C5_ID and self.revision[0] == 0 or chip == C3_ID and self.revision < (0, 3):
            raise FlashError(EARLY % ((name,) + self.revision))
        if self.revision[0] >= (2 if chip in (C5_ID, C3_ID) else 1):
            raise FlashError(NEWER % ((name,) + self.revision))
        self._check_security(flags, crypt_count)

    def _check_security(self, flags, crypt_count):
        """The shipped images are unsigned and unencrypted; never replace a protected installation."""
        # esptool 5.4 loader.get_security_info: flags bit 0 is SECURE_BOOT_EN, byte 4 is SPI_BOOT_CRYPT_CNT.
        # cmds.get_security_info and targets.esp32 count set bits: odd means encryption is enabled.
        if flags is None:
            # Preserve ROMs identified by their magic register. These read-only eFuse fields are defined by
            # esptool 5.4 targets.esp32c5/esp32c6; the C5 uses different bits from the C6/C3/S3 layout.
            c5 = self.chip.key == "esp32c5"
            try:
                secure_boot = bool(self._read(self.chip.efuse + 0x38) & (1 << (25 if c5 else 20)))
                crypt_count = self._read(self.chip.efuse + 0x34) & (0x7 << (16 if c5 else 18))
            except (Refused, Silent, FlashError) as exc:
                raise FlashError(SECURITY_UNKNOWN) from exc
        else:
            secure_boot = bool(flags & 1)
        if secure_boot:
            raise FlashError(SECURE_BOOT % self.chip.name)
        if bin(crypt_count).count("1") % 2:
            raise FlashError(ENCRYPTED % self.chip.name)
        self.security_checked = True

    def _revision(self):
        """(major, minor) of the chip, read from its eFuses as Espressif's tools read them."""
        block1 = self.chip.efuse + 0x44
        if self.chip.key == "esp32c5":
            word = self._read(EFUSE_REVISION)
            return (word >> 4) & 0x03, word & 0x0F
        word3 = self._read(block1 + 12)
        if self.chip.key == "esp32c6":
            return (word3 >> 22) & 0x03, (word3 >> 18) & 0x0F
        word5 = self._read(block1 + 20)
        minor = ((word5 >> 23) & 1) << 3 | (word3 >> 18) & 0x07
        major = (word5 >> 24) & 0x03
        if self.chip.key == "esp32s3" and minor & 0x07 == 0 and (word3 >> 24) & 0x07 == 1 and \
                self._read(self.chip.efuse + 0x5C + 16) & 0x03 == 1:
            return 0, 0
        return major, minor

    def _calm_watchdogs(self):
        """The USB Serial/JTAG port leaves the RTC watchdogs running, and they would reset the board mid-write.
        Harmless on a UART boot, so it is done on every port in case the port was taken for the wrong kind."""
        if self.chip.wdt == "lp":
            self._write_reg(LP_WDT + 0x18, WDT_KEY)
            self._write_reg(LP_WDT, 0)
            self._write_reg(LP_WDT + 0x18, 0)
            self._write_reg(LP_WDT + 0x20, WDT_KEY)
            self._write_reg(LP_WDT + 0x1C, self._read(LP_WDT + 0x1C) | 1 << 18)
            self._write_reg(LP_WDT + 0x20, 0)
            return
        base, config0, protect, swd, swd_protect = self.chip.wdt
        self._write_reg(base + protect, WDT_KEY)
        self._write_reg(base + config0, 0)
        self._write_reg(base + protect, 0)
        self._write_reg(base + swd_protect, SWD_KEY)
        self._write_reg(base + swd, self._read(base + swd) | 1 << 31)
        self._write_reg(base + swd_protect, 0)

    def _speed_up(self):
        """The ROM may take a 48 MHz crystal for 40 MHz, or the reverse; the baud rate asked for allows for that."""
        if self.baud == ROM_BAUD:
            return
        asked = self.baud
        if self.chip.key == "esp32c5":
            expected = (self._read(PCR_SYSCLK) >> 24) & 0x7F
            seen = ROM_BAUD * (self._read(UART_CLKDIV) & 0xFFFFF) / 1e6
            crystal = 48 if seen > 45 else 40 if seen > 33 else 26
            if (crystal, expected) in ((48, 40), (40, 48)):
                asked = self.baud * expected // crystal
        try:
            self._command(CHANGE_BAUDRATE, struct.pack("<II", asked, 0))
        except Refused:
            return
        try:
            self.port.baudrate = self.baud
        except (OSError, ValueError) as e:
            raise FlashError(LOST) from e
        self.sleep(0.05)
        self._flush()

    def _attach(self):
        spi = self.chip.spi
        self._command(SPI_ATTACH, struct.pack("<II", 0, 0))
        usr, usr2 = self._read(spi + SPI_USR), self._read(spi + SPI_USR2)
        self._write_reg(spi + SPI_MISO_DLEN, 24 - 1)
        self._write_reg(spi + SPI_USR, 1 << 31 | 1 << 28)
        self._write_reg(spi + SPI_USR2, 7 << 28 | 0x9F)
        self._write_reg(spi + SPI_W0, 0)
        self._write_reg(spi, SPI_CMD_USR)
        if all(self._read(spi) & SPI_CMD_USR for _ in range(10)):
            raise FlashError(NO_FLASH)
        jedec = self._read(spi + SPI_W0) & 0xFFFFFF
        self._write_reg(spi + SPI_USR, usr)
        self._write_reg(spi + SPI_USR2, usr2)
        self.flash_size = flash_bytes(jedec)
        if not self.flash_size:
            raise FlashError(NO_FLASH)
        if self.flash_size < 4 << 20:
            raise FlashError(SMALL % megabytes(self.flash_size))
        self._command(SPI_SET_PARAMS, struct.pack("<IIIIII", 0, self.flash_size, 0x10000, SECTOR, 256, 0xFFFF))

    def _send(self, image, offset, progress, packed=None):
        data = image if packed is None else packed
        blocks = -(-len(data) // BLOCK)
        if packed is None:
            begin, op, size = FLASH_BEGIN, FLASH_DATA, len(image)
        else:
            begin, op, size = DEFL_BEGIN, DEFL_DATA, -(-len(image) // BLOCK) * BLOCK
            unpacked = zlib.decompressobj()
        # BEGIN may erase flash even if its reply is lost. Keep this set across all parts and retries.
        self._flash_attempted = True
        self._command(begin, struct.pack("<IIIII", size, blocks, BLOCK, offset, 0), timeout=per_mb(40, size))
        done = 0
        for seq in range(blocks):
            block = data[seq * BLOCK:(seq + 1) * BLOCK]
            if packed is None:
                grown = len(block)
                block += b"\xff" * (BLOCK - grown)
            else:
                grown = len(unpacked.decompress(block))
            header = struct.pack("<IIII", len(block), seq, 0, 0)
            for attempt in range(ATTEMPTS):
                try:
                    self._command(op, header + block, checksum(block), timeout=per_mb(40, grown))
                    break
                except Refused:
                    if attempt == ATTEMPTS - 1:
                        raise
            done += grown
            if progress:
                progress(done, len(image))

    def _md5(self, offset, size):
        return self._command(FLASH_MD5, struct.pack("<IIII", offset, size, 0, 0), timeout=per_mb(8, size),
                             size=32)[1].decode("ascii", "replace")

    def _verified(self, image, offset):
        return self._md5(offset, len(image)) == hashlib.md5(image).hexdigest()
