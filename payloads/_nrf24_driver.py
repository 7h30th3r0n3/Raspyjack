"""
Pure-passive (0-TX) nRF24L01+ 2.4 GHz driver for RaspyJack.

Supports:
  - M5Stack CardputerZero + PINGEQUA Hydra RF (424 / 824 / 924):
      SPI0.2 (/dev/spidev0.2, CSN=BCM22), CE=BCM23, shared ext_5v_out rail.
  - Raspberry Pi + Waveshare LCD HAT DIY wiring:
      Default SPI0.1 (/dev/spidev0.1, CSN=BCM7), CE=BCM22 (avoids LCD RST=27,
      DC=25, BL=24 and Waveshare joystick/button pins). Overridable via
      gui_conf.json ("NRF24" section) or RJ_NRF24_BUS / RJ_NRF24_CS / RJ_NRF24_CE.

Safety guarantees:
  1. Strict 0-TX hardware interlock: refuses PTX configuration, Auto-ACK
     (EN_AA != 0), retransmits (SETUP_RETR != 0), forbidden RF_SETUP carrier
     or lock bits, TX address writes, dynamic/ACK payloads, and all TX SPI
     opcodes. Passive spectrum sweep and promiscuous RX sniffing only.
  2. Cross-HAT BCM23 (EXT #3) C-01 safety: on probe failure, close(),
     context-manager exit, atexit, or signal shutdown, strictly executes:
       (a) CE -> LOW
       (b) PWR_UP = 0 (CONFIG = 0x00)
       (c) Reconfigure CE pin back to Direction.INPUT (Hi-Z) before release.
  3. Shared CardputerZero ext_5v_out rail: sets ext_usb_gpio_fun=0 and
     ext_5v_out=1 when needed and NEVER writes 0 on exit.
"""

from __future__ import annotations

import atexit
import json
import os
import struct
import time
import weakref

try:
    import spidev
    SPIDEV_OK = True
except ImportError:
    spidev = None
    SPIDEV_OK = False

try:
    import gpiod
    GPIOD_OK = True
except ImportError:
    gpiod = None
    GPIOD_OK = False

try:
    import RPi.GPIO as _RPI_GPIO
    RPIGPIO_OK = True
except ImportError:
    _RPI_GPIO = None
    RPIGPIO_OK = False


# ---------------------------------------------------------------------------
# Nordic nRF24L01+ Product Specification v1.0 register & opcode constants
# ---------------------------------------------------------------------------
CMD_R_REGISTER = 0x00
CMD_W_REGISTER = 0x20
CMD_R_RX_PAYLOAD = 0x61
CMD_FLUSH_RX = 0xE2
CMD_NOP = 0xFF

# Opcodes blocked at the SPI transport boundary (0-TX passive-only guard):
# W_TX_PAYLOAD (0xA0), W_ACK_PAYLOAD pipe 0..7 (0xA8..0xAF),
# W_TX_PAYLOAD_NOACK (0xB0), REUSE_TX_PL (0xE3).
_FORBIDDEN_SPI_CMDS = frozenset((
    0xA0, 0xB0, 0xE3,
    0xA8, 0xA9, 0xAA, 0xAB, 0xAC, 0xAD, 0xAE, 0xAF,
))

REG_CONFIG = 0x00
REG_EN_AA = 0x01
REG_EN_RXADDR = 0x02
REG_SETUP_AW = 0x03
REG_SETUP_RETR = 0x04
REG_RF_CH = 0x05
REG_RF_SETUP = 0x06
REG_STATUS = 0x07
REG_RPD = 0x09
REG_RX_ADDR_P0 = 0x0A
REG_TX_ADDR_FORBIDDEN = 0x10
REG_RX_PW_P0 = 0x11
REG_FIFO_STATUS = 0x17
REG_DYNPD = 0x1C
REG_FEATURE = 0x1D

CONFIG_PRIM_RX = 0x01
CONFIG_PWR_UP = 0x02
CONFIG_MASK_ALL_IRQ = 0x70
CONFIG_PASSIVE_RX = CONFIG_MASK_ALL_IRQ | CONFIG_PWR_UP | CONFIG_PRIM_RX  # 0x73

STATUS_RESERVED_BIT = 0x80
STATUS_CLEAR_IRQ = 0x70
FIFO_RX_EMPTY = 0x01

# Bit 7 and bit 4 of RF_SETUP are permanently forbidden (0-TX guard)
_RF_SETUP_FORBIDDEN_MASK = 0x90

DATA_RATES = {
    "1Mbps": 0x00,
    "2Mbps": 0x08,
    "250kbps": 0x20,
}

NUM_CHANNELS = 126  # 0..125 -> 2400..2525 MHz
MAX_CHANNEL = 125

_EXT_5V_PATH = "/sys/class/leds/ext_5v_out/brightness"
_EXT_USB_FUN_PATH = "/sys/class/leds/ext_usb_gpio_fun/brightness"
_DEFAULT_GPIO_CHIP = "/dev/gpiochip0"
_DT_ROOT = "/proc/device-tree"

_CONF_PATHS = (
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "gui_conf.json"),
    "/root/Raspyjack/gui_conf.json",
)


# ---------------------------------------------------------------------------
# Helpers: hardware discovery, shared 5V rail, DT inspection
# ---------------------------------------------------------------------------
def _busy_wait_us(usec: int) -> None:
    if usec <= 0:
        return
    if usec >= 1000:
        time.sleep(usec / 1_000_000.0)
        return
    deadline = time.perf_counter() + (usec / 1_000_000.0)
    while time.perf_counter() < deadline:
        pass


def _enable_ext_5v_rail(ext5v_path=None, ext_usb_path=None) -> bool:
    """Ensure ext_usb_gpio_fun=0 and ext_5v_out=1 (never writes 0 on exit).

    Returns True if ext_5v_out transitioned from off to on (cold power-up).
    """
    if ext5v_path is None:
        ext5v_path = _EXT_5V_PATH
    if ext_usb_path is None:
        ext_usb_path = _EXT_USB_FUN_PATH
    if ext_usb_path and os.path.exists(ext_usb_path):
        try:
            with open(ext_usb_path, "w", encoding="utf-8") as fh:
                fh.write("0")
        except OSError:
            pass
    if not ext5v_path or not os.path.exists(ext5v_path):
        return False
    was_on = False
    try:
        with open(ext5v_path, "r", encoding="utf-8") as fh:
            was_on = fh.read().strip() not in ("", "0")
    except OSError:
        was_on = False
    try:
        with open(ext5v_path, "w", encoding="utf-8") as fh:
            fh.write("1")
    except OSError:
        pass
    return not was_on


def _read_spi0_cs_entries(dt_root: str = _DT_ROOT) -> list[tuple[int, int]] | None:
    """Return raw [(phandle, pin), ...] from SPI0 cs-gpios, or None if DT node absent."""
    sym_path = os.path.join(dt_root, "__symbols__", "spi0")
    candidates = []
    if os.path.isfile(sym_path):
        try:
            with open(sym_path, "rb") as fh:
                rel = fh.read().split(b"\x00", 1)[0].decode("ascii", "ignore").lstrip("/")
            if rel:
                candidates.append(os.path.join(dt_root, rel, "cs-gpios"))
        except OSError:
            pass
    candidates.append(os.path.join(dt_root, "soc", "spi@7e204000", "cs-gpios"))
    candidates.append(os.path.join(dt_root, "spi@7e204000", "cs-gpios"))

    raw = None
    found_file = False
    for path in candidates:
        if os.path.isfile(path):
            found_file = True
            try:
                with open(path, "rb") as fh:
                    raw = fh.read()
                break
            except OSError:
                continue
    if not found_file:
        return None
    if not raw or len(raw) < 12 or (len(raw) % 12) != 0:
        return []

    entries: list[tuple[int, int]] = []
    for off in range(0, len(raw), 12):
        ph, pin, _flags = struct.unpack(">III", raw[off:off + 12])
        if ph == 0 or pin > 53:
            return []
        entries.append((ph, pin))
    return entries


def read_spi0_cs_gpios(dt_root: str = _DT_ROOT) -> list[int]:
    """Return CS pin numbers from SPI0 cs-gpios (allows heterogenous CS2 phandle e.g. gpiospi)."""
    entries = _read_spi0_cs_entries(dt_root)
    if not entries:
        return []
    # Require CS0 and CS1 to share the main GPIO controller phandle; CS2 may use gpiospi.
    if len(entries) >= 2 and entries[0][0] != entries[1][0]:
        return []
    return [pin for _ph, pin in entries]


def is_hydra_rf_dt_active(dt_root: str = _DT_ROOT) -> bool | None:
    """Return True if Hydra RF overlay is active (CS0/CS1 same phandle, CS1==14, >=3 CS entries).

    Returns None when no SPI0 cs-gpios DT node is present on the host (e.g. non-Linux tests).
    """
    entries = _read_spi0_cs_entries(dt_root)
    if entries is None:
        return None
    if len(entries) < 3:
        return False
    return entries[0][0] == entries[1][0] and entries[1][1] == 14 and entries[2][0] != 0


def read_nrf24_config(conf_paths=None) -> dict:
    """Read optional NRF24 override block from gui_conf.json."""
    paths = conf_paths if conf_paths is not None else _CONF_PATHS
    for p in paths:
        if p and os.path.isfile(p):
            try:
                with open(p, "r", encoding="utf-8") as fh:
                    data = json.load(fh)
                sec = data.get("NRF24")
                if isinstance(sec, dict):
                    return sec
            except Exception:
                pass
            break
    return {}


def resolve_nrf24_hardware(
    bus=None,
    cs=None,
    ce_pin=None,
    ext5v_path=_EXT_5V_PATH,
    conf_paths=None,
    environ=None,
) -> dict:
    """Resolve SPI bus/cs, CE BCM pin, and CardputerZero 5V rail policy."""
    env = os.environ if environ is None else environ
    is_cardputerzero = bool(ext5v_path and os.path.exists(ext5v_path))

    if bus is not None or cs is not None or ce_pin is not None:
        return {
            "profile": "hydra_cardputerzero" if is_cardputerzero else "custom_arg",
            "bus": 0 if bus is None else int(bus),
            "cs": (2 if is_cardputerzero else 1) if cs is None else int(cs),
            "ce_pin": (23 if is_cardputerzero else 22) if ce_pin is None else int(ce_pin),
            "enable_ext_5v": is_cardputerzero,
        }

    env_bus = env.get("RJ_NRF24_BUS")
    env_cs = env.get("RJ_NRF24_CS")
    env_ce = env.get("RJ_NRF24_CE")
    if env_bus is not None or env_cs is not None or env_ce is not None:
        return {
            "profile": "custom_env",
            "bus": int(env_bus) if env_bus is not None else 0,
            "cs": int(env_cs) if env_cs is not None else (2 if is_cardputerzero else 1),
            "ce_pin": int(env_ce) if env_ce is not None else (23 if is_cardputerzero else 22),
            "enable_ext_5v": is_cardputerzero,
        }

    conf = read_nrf24_config(conf_paths=conf_paths)
    if any(k in conf for k in ("bus", "cs", "ce_pin", "ce")):
        return {
            "profile": "custom_conf",
            "bus": int(conf.get("bus", 0)),
            "cs": int(conf.get("cs", 2 if is_cardputerzero else 1)),
            "ce_pin": int(conf.get("ce_pin", conf.get("ce", 23 if is_cardputerzero else 22))),
            "enable_ext_5v": is_cardputerzero,
        }

    if is_cardputerzero:
        return {
            "profile": "hydra_cardputerzero",
            "bus": 0,
            "cs": 2,
            "ce_pin": 23,
            "enable_ext_5v": True,
        }

    return {
        "profile": "waveshare_diy",
        "bus": 0,
        "cs": 1,
        "ce_pin": 22,
        "enable_ext_5v": False,
    }


# ---------------------------------------------------------------------------
# CE GPIO controller with libgpiod v2 / v1 / RPi.GPIO support & C-01 Hi-Z
# ---------------------------------------------------------------------------
class _CeGpioController:
    """Manage nRF24 CE pin with guaranteed LOW -> Direction.INPUT release."""

    def __init__(self, pin: int, chip_path: str = _DEFAULT_GPIO_CHIP, consumer: str = "nrf24-ce"):
        self.pin = int(pin)
        self.chip_path = chip_path
        self.consumer = consumer
        self._api = 0
        self._chip = None
        self._req = None
        self._line = None
        self._claimed = False

    @staticmethod
    def _detect_gpiod_api() -> int:
        if not GPIOD_OK or gpiod is None:
            return 0
        if hasattr(gpiod, "LineSettings"):
            return 2
        if hasattr(gpiod, "Chip") and hasattr(gpiod, "LINE_REQ_DIR_OUT"):
            return 1
        return 0

    def claim_low(self) -> bool:
        """Claim CE pin as OUTPUT initialized strictly LOW."""
        api = self._detect_gpiod_api()
        if api == 2:
            chip = gpiod.Chip(self.chip_path)
            cfg = {
                self.pin: gpiod.LineSettings(
                    direction=gpiod.line.Direction.OUTPUT,
                    output_value=gpiod.line.Value.INACTIVE,
                )
            }
            try:
                req = chip.request_lines(config=cfg, consumer=self.consumer)
            except Exception:
                try:
                    chip.close()
                except Exception:
                    pass
                raise
            self._api = 2
            self._chip = chip
            self._req = req
            self._claimed = True
            return True

        if api == 1:
            chip = gpiod.Chip(self.chip_path)
            try:
                ln = chip.get_line(self.pin)
                try:
                    ln.request(
                        consumer=self.consumer,
                        type=gpiod.LINE_REQ_DIR_OUT,
                        default_val=0,
                    )
                except TypeError:
                    ln.request(
                        consumer=self.consumer,
                        type=gpiod.LINE_REQ_DIR_OUT,
                        default_vals=[0],
                    )
            except Exception:
                try:
                    chip.close()
                except Exception:
                    pass
                raise
            self._api = 1
            self._chip = chip
            self._line = ln
            self._claimed = True
            return True

        if RPIGPIO_OK and _RPI_GPIO is not None:
            _RPI_GPIO.setmode(_RPI_GPIO.BCM)
            _RPI_GPIO.setup(self.pin, _RPI_GPIO.OUT, initial=_RPI_GPIO.LOW)
            self._api = -1
            self._claimed = True
            return True

        return False

    def set_ce(self, high: bool) -> None:
        if not self._claimed:
            return
        if self._api == 2 and self._req is not None:
            lv = gpiod.line.Value.ACTIVE if high else gpiod.line.Value.INACTIVE
            self._req.set_value(self.pin, lv)
        elif self._api == 1 and self._line is not None:
            self._line.set_value(1 if high else 0)
        elif self._api == -1 and _RPI_GPIO is not None:
            _RPI_GPIO.output(self.pin, _RPI_GPIO.HIGH if high else _RPI_GPIO.LOW)

    def force_low(self) -> None:
        try:
            self.set_ce(False)
        except Exception:
            pass

    def release_to_input(self) -> None:
        """Reconfigure CE strictly to Direction.INPUT (Hi-Z) before releasing."""
        if not self._claimed:
            return
        try:
            if self._api == 2:
                if self._req is not None:
                    try:
                        self._req.set_value(self.pin, gpiod.line.Value.INACTIVE)
                    except Exception:
                        pass
                    reconfigured = False
                    if hasattr(self._req, "reconfigure_lines"):
                        try:
                            in_cfg = {
                                self.pin: gpiod.LineSettings(
                                    direction=gpiod.line.Direction.INPUT
                                )
                            }
                            self._req.reconfigure_lines(in_cfg)
                            reconfigured = True
                        except Exception:
                            reconfigured = False
                    try:
                        self._req.release()
                    except Exception:
                        pass
                    self._req = None
                    if not reconfigured and self._chip is not None:
                        try:
                            in_req = self._chip.request_lines(
                                config={
                                    self.pin: gpiod.LineSettings(
                                        direction=gpiod.line.Direction.INPUT
                                    )
                                },
                                consumer=f"{self.consumer}-hiz",
                            )
                            in_req.release()
                        except Exception:
                            pass
                if self._chip is not None:
                    try:
                        self._chip.close()
                    except Exception:
                        pass
                    self._chip = None

            elif self._api == 1:
                if self._line is not None:
                    try:
                        self._line.set_value(0)
                    except Exception:
                        pass
                    try:
                        self._line.release()
                    except Exception:
                        pass
                    try:
                        in_dir = getattr(gpiod, "LINE_REQ_DIR_IN", 2)
                        self._line.request(consumer=f"{self.consumer}-hiz", type=in_dir)
                        self._line.release()
                    except Exception:
                        pass
                    self._line = None
                if self._chip is not None:
                    try:
                        self._chip.close()
                    except Exception:
                        pass
                    self._chip = None

            elif self._api == -1 and _RPI_GPIO is not None:
                try:
                    _RPI_GPIO.output(self.pin, _RPI_GPIO.LOW)
                except Exception:
                    pass
                try:
                    _RPI_GPIO.setup(
                        self.pin,
                        _RPI_GPIO.IN,
                        pull_up_down=getattr(_RPI_GPIO, "PUD_OFF", 0),
                    )
                except Exception:
                    pass
        finally:
            self._claimed = False
            self._api = 0


# ---------------------------------------------------------------------------
# Pure-Python Nordic ESB promiscuous frame decoder (CRC-16/CCITT verified)
# ---------------------------------------------------------------------------
def crc16_ccitt_bits(bits: list[int], init: int = 0xFFFF) -> int:
    """Compute Nordic ESB CRC-16/CCITT-FALSE (poly 0x1021) over MSB-first bits."""
    crc = init & 0xFFFF
    for bit in bits:
        msb = (crc >> 15) & 1
        crc = ((crc << 1) & 0xFFFF)
        if msb ^ (bit & 1):
            crc ^= 0x1021
    return crc


def _bytes_to_bits(data: bytes) -> list[int]:
    bits = []
    for byte in data:
        for shift in range(7, -1, -1):
            bits.append((byte >> shift) & 1)
    return bits


def _bits_to_int(bits: list[int]) -> int:
    val = 0
    for b in bits:
        val = (val << 1) | (b & 1)
    return val


def _bits_to_bytes(bits: list[int]) -> bytes:
    out = bytearray()
    for i in range(0, len(bits) - 7, 8):
        out.append(_bits_to_int(bits[i:i + 8]))
    return bytes(out)


_NOISE_ADDRESSES = frozenset((
    b"\x00\x00\x00\x00\x00",
    b"\xFF\xFF\xFF\xFF\xFF",
    b"\xAA\xAA\xAA\xAA\xAA",
    b"\x55\x55\x55\x55\x55",
))


def parse_promiscuous_esb_frame(raw: bytes, preamble: int = 0xAA) -> dict | None:
    """Decode a 5-byte-address Enhanced ShockBurst frame from raw promiscuous RX.

    Searches bit offsets 0..15 for a valid ESB packet whose 9-bit Packet Control
    Field (6-bit payload length + 2-bit PID + 1-bit NO_ACK) matches a verified
    16-bit CRC-16/CCITT checksum over [Address (40b) + PCF (9b) + Payload].
    Returns None for noise or CRC mismatches.
    """
    if not raw or len(raw) < 9:
        return None
    bits = _bytes_to_bits(raw)
    total_bits = len(bits)
    expected_msb = 1 if (preamble & 0xFF) == 0xAA else 0

    for offset in range(0, 16):
        # Need at least 40 (addr) + 9 (PCF) + 16 (CRC) = 65 bits
        if offset + 65 > total_bits:
            break
        if bits[offset] != expected_msb:
            continue
        addr_bits = bits[offset:offset + 40]
        addr_bytes = _bits_to_bytes(addr_bits)
        if addr_bytes in _NOISE_ADDRESSES:
            continue

        pcf_start = offset + 40
        plen = _bits_to_int(bits[pcf_start:pcf_start + 6])
        if plen > 24:
            continue

        payload_start = pcf_start + 9
        crc_start = payload_start + plen * 8
        crc_end = crc_start + 16
        if crc_end > total_bits:
            continue

        calc_crc = crc16_ccitt_bits(bits[offset:crc_start])
        frame_crc = _bits_to_int(bits[crc_start:crc_end])
        if calc_crc != frame_crc:
            continue

        pid = _bits_to_int(bits[pcf_start + 6:pcf_start + 8])
        no_ack = bits[pcf_start + 8]
        payload = _bits_to_bytes(bits[payload_start:crc_start])
        addr_str = ":".join(f"{b:02X}" for b in addr_bytes)
        return {
            "address": addr_str,
            "address_bytes": addr_bytes,
            "pid": pid,
            "no_ack": no_ack,
            "payload": payload,
            "payload_len": plen,
            "crc_ok": True,
            "bit_offset": offset,
        }
    return None


# ---------------------------------------------------------------------------
# NRF24 passive-only driver
# ---------------------------------------------------------------------------
class NRF24:
    """Pure-passive (0-TX) nRF24L01+ driver for spectrum sweep and ESB sniffing."""

    def __init__(
        self,
        bus=None,
        cs=None,
        ce_pin=None,
        speed_hz: int = 4_000_000,
        gpio_chip: str = _DEFAULT_GPIO_CHIP,
        ext5v_path: str = _EXT_5V_PATH,
        ext_usb_path: str = _EXT_USB_FUN_PATH,
        conf_paths=None,
        dt_root: str = _DT_ROOT,
        exists_fn=None,
    ):
        hw = resolve_nrf24_hardware(
            bus=bus,
            cs=cs,
            ce_pin=ce_pin,
            ext5v_path=ext5v_path,
            conf_paths=conf_paths,
        )
        self.hat_profile = hw["profile"]
        self.bus = hw["bus"]
        self.cs = hw["cs"]
        self.ce_pin = hw["ce_pin"]
        self.enable_ext_5v = hw["enable_ext_5v"]
        self.speed_hz = int(speed_hz)
        self._gpio_chip = gpio_chip
        self._ext5v_path = ext5v_path
        self._ext_usb_path = ext_usb_path
        self._dt_root = dt_root
        self._exists = os.path.exists if exists_fn is None else exists_fn

        self._spi = None
        self._ce = None
        self._chip_verified = False
        self._opened = False
        self._atexit_cb = None
        self.last_error_hint = ""
        self._channel = 2
        self._data_rate = "2Mbps"
        self._mode = "idle"

    def _failure_hint(self, reason: str = "") -> str:
        if self.hat_profile == "hydra_cardputerzero":
            if is_hydra_rf_dt_active(self._dt_root) is not True:
                return "Enable Hydra RF via RF_Hat_Selector"
            return reason or "Hydra nRF24 not responding on SPI0.2"
        return reason or f"Check nRF24 SPI{self.bus}.{self.cs} + CE=BCM{self.ce_pin}"

    # -- Low-level SPI with strict 0-TX transport guard ---------------------

    def _xfer(self, data: list[int]) -> list[int]:
        if not data:
            raise ValueError("Empty SPI transfer")
        cmd = data[0] & 0xFF
        if cmd in _FORBIDDEN_SPI_CMDS:
            raise ValueError(f"0-TX passive-only guard: forbidden SPI opcode 0x{cmd:02X}")
        if self._spi is None:
            raise RuntimeError("nRF24 SPI device is not open")
        return list(self._spi.xfer2(list(data)))

    def read_status(self) -> int:
        return self._xfer([CMD_NOP])[0] & 0xFF

    def read_register(self, reg: int) -> int:
        reg &= 0x1F
        return self._xfer([CMD_R_REGISTER | reg, 0xFF])[1] & 0xFF

    def read_register_multi(self, reg: int, length: int) -> bytes:
        reg &= 0x1F
        resp = self._xfer([CMD_R_REGISTER | reg] + [0xFF] * length)
        return bytes(resp[1:])

    def write_register(self, reg: int, value: int) -> int:
        reg &= 0x1F
        val = value & 0xFF
        self._validate_passive_reg_write(reg, val)
        return self._xfer([CMD_W_REGISTER | reg, val])[0] & 0xFF

    def write_register_multi(self, reg: int, data: bytes) -> int:
        reg &= 0x1F
        if reg == REG_TX_ADDR_FORBIDDEN:
            raise ValueError("0-TX passive-only guard: TX_ADDR write is forbidden")
        if reg in (REG_CONFIG, REG_EN_AA, REG_SETUP_RETR, REG_RF_SETUP, REG_DYNPD, REG_FEATURE):
            for b in data:
                self._validate_passive_reg_write(reg, b & 0xFF)
        return self._xfer([CMD_W_REGISTER | reg] + [b & 0xFF for b in data])[0] & 0xFF

    @staticmethod
    def _validate_passive_reg_write(reg: int, val: int) -> None:
        if reg == REG_CONFIG:
            if (val & CONFIG_PWR_UP) and not (val & CONFIG_PRIM_RX):
                raise ValueError("0-TX passive-only guard: PTX mode (PWR_UP=1, PRIM_RX=0) is forbidden")
        elif reg == REG_EN_AA:
            if val != 0x00:
                raise ValueError("0-TX passive-only guard: EN_AA must remain 0x00 (no Auto-ACK)")
        elif reg == REG_SETUP_RETR:
            if val != 0x00:
                raise ValueError("0-TX passive-only guard: SETUP_RETR must remain 0x00")
        elif reg == REG_RF_SETUP:
            if (val & _RF_SETUP_FORBIDDEN_MASK) != 0:
                raise ValueError("0-TX passive-only guard: carrier/lock RF_SETUP bits are forbidden")
        elif reg == REG_TX_ADDR_FORBIDDEN:
            raise ValueError("0-TX passive-only guard: TX_ADDR write is forbidden")
        elif reg in (REG_DYNPD, REG_FEATURE):
            if val != 0x00:
                raise ValueError("0-TX passive-only guard: dynamic/ACK payload features must remain 0x00")

    def flush_rx(self) -> int:
        return self._xfer([CMD_FLUSH_RX])[0] & 0xFF

    # -- Chip presence verification -----------------------------------------

    @staticmethod
    def _is_valid_status(status: int) -> bool:
        return status != 0xFF and (status & STATUS_RESERVED_BIT) == 0

    def _probe_chip(self) -> bool:
        """Double-pattern register round-trip check rejecting floating SPI & ST25R."""
        if not self._is_valid_status(self.read_status()):
            return False

        orig_ch = self.read_register(REG_RF_CH)
        self.write_register(REG_RF_CH, 0x2A)
        rd1 = self.read_register(REG_RF_CH)
        self.write_register(REG_RF_CH, 0x55)
        rd2 = self.read_register(REG_RF_CH)
        self.write_register(REG_RF_CH, orig_ch & 0x7F)
        if rd1 != 0x2A or rd2 != 0x55:
            return False

        self.write_register(REG_CONFIG, 0x00)
        if self.read_register(REG_CONFIG) != 0x00:
            return False

        if not self._is_valid_status(self.read_status()):
            return False
        return True

    # -- Lifecycle (with C-01 guaranteed CE LOW -> PWR_UP=0 -> INPUT) -------

    def _register_atexit(self) -> None:
        if self._atexit_cb is not None:
            return
        ref = weakref.ref(self)

        def _cleanup():
            inst = ref()
            if inst is not None:
                inst.close()

        self._atexit_cb = _cleanup
        atexit.register(_cleanup)

    def _unregister_atexit(self) -> None:
        if self._atexit_cb is not None:
            try:
                atexit.unregister(self._atexit_cb)
            except Exception:
                pass
            self._atexit_cb = None

    def open(self) -> bool:
        self.last_error_hint = ""
        self._chip_verified = False
        if not SPIDEV_OK or spidev is None:
            self.last_error_hint = "python3-spidev not installed"
            return False

        # C-01 pre-flight DT gate: on CardputerZero Hydra profile, refuse before
        # touching SPI or BCM23 whenever the active DT is not the Hydra RF overlay.
        if self.hat_profile == "hydra_cardputerzero" and self.ce_pin == 23:
            if is_hydra_rf_dt_active(self._dt_root) is False:
                self.last_error_hint = "Enable Hydra RF via RF_Hat_Selector"
                return False

        if self.enable_ext_5v:
            cold = _enable_ext_5v_rail(self._ext5v_path, self._ext_usb_path)
            if cold:
                time.sleep(0.05)

        dev_path = f"/dev/spidev{self.bus}.{self.cs}"
        if not self._exists(dev_path):
            self.last_error_hint = self._failure_hint(f"{dev_path} missing")
            return False

        try:
            spi = spidev.SpiDev()
            spi.open(self.bus, self.cs)
            spi.max_speed_hz = self.speed_hz
            spi.mode = 0
            self._spi = spi

            # C-01 safety: verify nRF24 presence over SPI BEFORE claiming/driving CE (BCM23)
            # so a wrong cap (e.g. Scout Cap on default DT) never sees a BCM23 output pulse.
            if not self._probe_chip():
                self.last_error_hint = self._failure_hint("nRF24 probe mismatch")
                self.close()
                return False
            self._chip_verified = True

            ce = _CeGpioController(self.ce_pin, chip_path=self._gpio_chip)
            if not ce.claim_low():
                self.last_error_hint = f"No GPIO backend for CE BCM{self.ce_pin}"
                self.close()
                return False
            self._ce = ce
            self._register_atexit()

            # Safe passive defaults (still powered down until mode entered)
            self.write_register(REG_EN_AA, 0x00)
            self.write_register(REG_SETUP_RETR, 0x00)
            self.write_register(REG_DYNPD, 0x00)
            self.write_register(REG_FEATURE, 0x00)
            self.flush_rx()
            self.write_register(REG_STATUS, STATUS_CLEAR_IRQ)

            self._opened = True
            self._mode = "idle"
            return True
        except Exception as exc:
            self.last_error_hint = self._failure_hint(str(exc)[:32])
            self.close()
            return False

    def close(self) -> None:
        """C-01 strict shutdown order: CE LOW -> PWR_UP=0 -> CE Direction.INPUT."""
        self._unregister_atexit()

        # Step 1: CE -> LOW first (immediately halt any RX/RF activity)
        if self._ce is not None:
            self._ce.force_low()

        # Step 2: Power down verified nRF24 (PWR_UP = 0) & flush RX while SPI is open
        if self._spi is not None:
            if self._chip_verified:
                try:
                    self.write_register(REG_CONFIG, 0x00)
                    self.flush_rx()
                    self.write_register(REG_STATUS, STATUS_CLEAR_IRQ)
                except Exception:
                    pass
            try:
                self._spi.close()
            except Exception:
                pass
            self._spi = None

        # Step 3: Reconfigure CE pin (BCM23 on Hydra RF) to Direction.INPUT (Hi-Z)
        if self._ce is not None:
            try:
                self._ce.release_to_input()
            finally:
                self._ce = None

        # Never write 0 to ext_5v_out (shared with CardputerZero LCD/GNSS rail)
        self._chip_verified = False
        self._opened = False
        self._mode = "closed"

    def __enter__(self) -> "NRF24":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> bool:
        self.close()
        return False

    # -- Passive Mode 1: 126-channel 2.4 GHz spectrum sweep -----------------

    def enter_spectrum_mode(self, data_rate: str = "2Mbps") -> None:
        if data_rate not in DATA_RATES:
            raise ValueError(f"Unsupported data_rate: {data_rate}")
        if self._ce is not None:
            self._ce.set_ce(False)
        self.write_register(REG_CONFIG, CONFIG_PASSIVE_RX)
        self.write_register(REG_EN_AA, 0x00)
        self.write_register(REG_EN_RXADDR, 0x00)
        self.write_register(REG_SETUP_RETR, 0x00)
        self.write_register(REG_DYNPD, 0x00)
        self.write_register(REG_FEATURE, 0x00)
        self.write_register(REG_RF_SETUP, DATA_RATES[data_rate])
        self.flush_rx()
        self.write_register(REG_STATUS, STATUS_CLEAR_IRQ)
        self._data_rate = data_rate
        self._mode = "spectrum"
        time.sleep(0.002)  # Tpd2stby = 1.5 ms max

    def sweep_spectrum(
        self,
        samples_per_ch: int = 4,
        dwell_us: int = 170,
        start_ch: int = 0,
        end_ch: int = MAX_CHANNEL,
    ) -> list[int]:
        """Sweep channels [start_ch..end_ch] and return per-channel RPD hit counts."""
        start_ch = max(0, min(MAX_CHANNEL, int(start_ch)))
        end_ch = max(start_ch, min(MAX_CHANNEL, int(end_ch)))
        samples = max(1, int(samples_per_ch))
        dwell = max(0, int(dwell_us))

        if self._spi is None or self._ce is None:
            raise RuntimeError("nRF24 is not open")
        if self._mode != "spectrum":
            self.enter_spectrum_mode(self._data_rate)

        hits = [0] * (end_ch - start_ch + 1)
        for _ in range(samples):
            for idx, ch in enumerate(range(start_ch, end_ch + 1)):
                self.write_register(REG_RF_CH, ch)
                self._ce.set_ce(True)
                _busy_wait_us(dwell)
                rpd = self.read_register(REG_RPD) & 0x01
                self._ce.set_ce(False)
                if rpd:
                    hits[idx] += 1
        return hits

    # -- Passive Mode 2: 0-TX Promiscuous ESB Address Sniffer ---------------

    def enter_promiscuous_sniffer(
        self,
        channel: int = 2,
        data_rate: str = "2Mbps",
        preamble: int = 0xAA,
    ) -> None:
        if data_rate not in DATA_RATES:
            raise ValueError(f"Unsupported data_rate: {data_rate}")
        ch = max(0, min(MAX_CHANNEL, int(channel)))
        pre = 0xAA if (preamble & 0xFF) == 0xAA else 0x55

        if self._ce is not None:
            self._ce.set_ce(False)
        self.write_register(REG_CONFIG, CONFIG_PASSIVE_RX)
        self.write_register(REG_EN_AA, 0x00)
        self.write_register(REG_SETUP_RETR, 0x00)
        self.write_register(REG_DYNPD, 0x00)
        self.write_register(REG_FEATURE, 0x00)
        self.write_register(REG_EN_RXADDR, 0x01)
        self.write_register(REG_SETUP_AW, 0x00)  # 2-byte promiscuous sync
        self.write_register(REG_RF_SETUP, DATA_RATES[data_rate])
        self.write_register(REG_RF_CH, ch)
        # nRF24L01+ Table 28: RX_ADDR_P0 is written LSByte-first, matched MSByte-first
        # on air. Writing (pre, 0x00) sets LSByte=pre, MSByte=0x00 so on-air sync
        # matches [0x00, pre], aligning 'pre' directly before the 5-byte ESB address.
        self.write_register_multi(REG_RX_ADDR_P0, bytes((pre, 0x00)))
        self.write_register(REG_RX_PW_P0, 32)
        self.flush_rx()
        self.write_register(REG_STATUS, STATUS_CLEAR_IRQ)

        self._channel = ch
        self._data_rate = data_rate
        self._preamble = pre
        self._mode = "sniffer"
        time.sleep(0.002)
        if self._ce is not None:
            self._ce.set_ce(True)

    def set_channel(self, channel: int) -> None:
        ch = max(0, min(MAX_CHANNEL, int(channel)))
        was_sniffing = self._mode == "sniffer"
        if was_sniffing and self._ce is not None:
            self._ce.set_ce(False)
        self.write_register(REG_RF_CH, ch)
        self.flush_rx()
        self.write_register(REG_STATUS, STATUS_CLEAR_IRQ)
        self._channel = ch
        if was_sniffing and self._ce is not None:
            self._ce.set_ce(True)

    def set_promiscuous_preamble(self, preamble: int) -> None:
        """Switch promiscuous 2-byte sync preamble between 0xAA (MSB=1) and 0x55 (MSB=0)."""
        pre = 0xAA if (preamble & 0xFF) == 0xAA else 0x55
        was_sniffing = self._mode == "sniffer"
        if was_sniffing and self._ce is not None:
            self._ce.set_ce(False)
        self.write_register_multi(REG_RX_ADDR_P0, bytes((pre, 0x00)))
        self.flush_rx()
        self.write_register(REG_STATUS, STATUS_CLEAR_IRQ)
        self._preamble = pre
        if was_sniffing and self._ce is not None:
            self._ce.set_ce(True)

    def poll_promiscuous_frames(self, max_frames: int = 8) -> list[bytes]:
        """Drain up to max_frames 32-byte raw RX payloads from FIFO."""
        frames = []
        for _ in range(max(1, int(max_frames))):
            fifo = self.read_register(REG_FIFO_STATUS)
            if fifo & FIFO_RX_EMPTY:
                break
            resp = self._xfer([CMD_R_RX_PAYLOAD] + [0xFF] * 32)
            frames.append(bytes(resp[1:33]))
        if frames:
            self.write_register(REG_STATUS, STATUS_CLEAR_IRQ)
        return frames

    def sniff_esb_packets(self, max_frames: int = 8) -> list[dict]:
        """Poll RX FIFO and return CRC-16 verified Enhanced ShockBurst packets."""
        preamble = getattr(self, "_preamble", 0xAA)
        verified = []
        for raw in self.poll_promiscuous_frames(max_frames=max_frames):
            pkt = parse_promiscuous_esb_frame(raw, preamble=preamble)
            if pkt is not None:
                pkt["channel"] = self._channel
                pkt["freq_mhz"] = 2400 + self._channel
                pkt["data_rate"] = self._data_rate
                verified.append(pkt)
        return verified
