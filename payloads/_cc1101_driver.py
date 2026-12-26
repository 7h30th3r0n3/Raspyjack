"""
CC1101 Sub-GHz transceiver driver for CardputerZero Cap HAT & PINGEQUA Hydra RF.

Hardware: TI CC1101 on SPI0.1 (auto-detected via Device Tree spi0 cs-gpios).
  - M5 Cap (default DT, CS1=BCM7):  GDO0=BCM15, RF_SW0=BCM14, power=BCM26
  - Hydra RF (overlay DT, CS1=BCM14): GDO0=BCM7, RF_SW0=BCM15, power=ext_5v_out
Power:    ext_usb_gpio_fun=0 + ext_5v_out=1 (never written 0 on close).
Safety:   BCM23 (EXT #3) is never driven by this driver (C-01: kept INPUT).

Usage:
    from payloads._cc1101_driver import CC1101

    radio = CC1101()
    if not radio.open():
        print("CC1101 not found:", radio.last_error_hint)
    radio.set_frequency(radio.default_mhz)
    radio.start_rx()
    pkt = radio.read_packet(timeout=2.0)
    radio.close()
"""

import json
import os
import time
import struct
import threading

try:
    import spidev
    SPIDEV_OK = True
except ImportError:
    spidev = None
    SPIDEV_OK = False

try:
    import gpiod
    if hasattr(gpiod, "LineSettings"):
        GPIOD_API = 2
        GPIOD_OK = True
    elif hasattr(gpiod, "Chip") and hasattr(gpiod, "LINE_REQ_DIR_OUT"):
        GPIOD_API = 1
        GPIOD_OK = True
    else:
        gpiod = None
        GPIOD_API = 0
        GPIOD_OK = False
except ImportError:
    gpiod = None
    GPIOD_API = 0
    GPIOD_OK = False


def _busy_wait_us(us):
    end = time.monotonic_ns() + int(us * 1000)
    while time.monotonic_ns() < end:
        pass

# CC1101 SPI command strobes
SRES = 0x30
SRX = 0x34
STX = 0x35
SIDLE = 0x36
SFRX = 0x3A
SFTX = 0x3B
SNOP = 0x3D

# CC1101 status registers (read with burst bit 0xC0)
REG_PARTNUM = 0x30
REG_VERSION = 0x31
REG_FREQEST = 0x32
REG_RSSI = 0x34
REG_MARCSTATE = 0x35
REG_PKTSTATUS = 0x38
REG_RXBYTES = 0x3B
REG_TXBYTES = 0x3A

# CC1101 config registers
REG_IOCFG2 = 0x00
REG_IOCFG1 = 0x01
REG_IOCFG0 = 0x02
REG_FIFOTHR = 0x03
REG_SYNC1 = 0x04
REG_SYNC0 = 0x05
REG_PKTLEN = 0x06
REG_PKTCTRL1 = 0x07
REG_PKTCTRL0 = 0x08
REG_ADDR = 0x09
REG_CHANNR = 0x0A
REG_FSCTRL1 = 0x0B
REG_FSCTRL0 = 0x0C
REG_FREQ2 = 0x0D
REG_FREQ1 = 0x0E
REG_FREQ0 = 0x0F
REG_MDMCFG4 = 0x10
REG_MDMCFG3 = 0x11
REG_MDMCFG2 = 0x12
REG_MDMCFG1 = 0x13
REG_MDMCFG0 = 0x14
REG_DEVIATN = 0x15
REG_MCSM2 = 0x16
REG_MCSM1 = 0x17
REG_MCSM0 = 0x18
REG_FOCCFG = 0x19
REG_BSCFG = 0x1A
REG_AGCCTRL2 = 0x1B
REG_AGCCTRL1 = 0x1C
REG_AGCCTRL0 = 0x1D
REG_FREND1 = 0x21
REG_FREND0 = 0x22
REG_FSCAL3 = 0x23
REG_FSCAL2 = 0x24
REG_FSCAL1 = 0x25
REG_FSCAL0 = 0x26
REG_TEST2 = 0x2C
REG_TEST1 = 0x2D
REG_TEST0 = 0x2E

FIFO_ADDR = 0x3F
PA_TABLE = 0x3E

MARCSTATE_IDLE = 0x01
MARCSTATE_RX = 0x0D
MARCSTATE_TX = 0x13
MARCSTATE_RXFIFO_OVERFLOW = 0x11
MARCSTATE_TXFIFO_UNDERFLOW = 0x16

FOSC = 26_000_000

# Pre-computed radio profiles: (name, register_patch_dict)
# Each profile sets modulation, data rate, bandwidth, deviation.
PROFILES = {
    "2fsk_low": {
        "name": "2-FSK 1.2kbps",
        REG_MDMCFG4: 0xF5, REG_MDMCFG3: 0x83, REG_MDMCFG2: 0x00,
        REG_DEVIATN: 0x15,
        REG_AGCCTRL2: 0x03, REG_AGCCTRL1: 0x40, REG_AGCCTRL0: 0x91,
        REG_FOCCFG: 0x16, REG_BSCFG: 0x6C,
    },
    "2fsk_mid": {
        "name": "2-FSK 38.4kbps",
        REG_MDMCFG4: 0xCA, REG_MDMCFG3: 0x83, REG_MDMCFG2: 0x00,
        REG_DEVIATN: 0x34,
        REG_AGCCTRL2: 0x43, REG_AGCCTRL1: 0x40, REG_AGCCTRL0: 0x91,
        REG_FOCCFG: 0x16, REG_BSCFG: 0x6C,
    },
    "ook_4k8": {
        "name": "OOK/ASK 4.8kbps",
        REG_MDMCFG4: 0x87, REG_MDMCFG3: 0x32, REG_MDMCFG2: 0x30,
        REG_DEVIATN: 0x00,
        REG_AGCCTRL2: 0x04, REG_AGCCTRL1: 0x00, REG_AGCCTRL0: 0x92,
        REG_FOCCFG: 0x16, REG_BSCFG: 0x6C,
        REG_FREND0: 0x11,
    },
    "gfsk_100k": {
        "name": "GFSK 100kbps",
        REG_MDMCFG4: 0x5B, REG_MDMCFG3: 0xF8, REG_MDMCFG2: 0x10,
        REG_DEVIATN: 0x47,
        REG_AGCCTRL2: 0xC7, REG_AGCCTRL1: 0x00, REG_AGCCTRL0: 0xB0,
        REG_FOCCFG: 0x1D, REG_BSCFG: 0x1C,
    },
}

# Default register config (after reset, then patched for packet mode)
_DEFAULT_CONFIG = {
    REG_IOCFG2: 0x29,
    REG_IOCFG1: 0x2E,   # GDO1/MISO high-impedance when CSn is deasserted (shared SPI0)
    REG_IOCFG0: 0x06,   # GDO0 = asserts on sync word, deasserts end of packet
    REG_FIFOTHR: 0x47,
    REG_SYNC1: 0xD3, REG_SYNC0: 0x91,
    REG_PKTLEN: 0x3D,   # max 61 bytes
    REG_PKTCTRL1: 0x04, # append status (RSSI+LQI+CRC_OK)
    REG_PKTCTRL0: 0x05, # variable length, CRC enabled, whitening
    REG_ADDR: 0x00,
    REG_CHANNR: 0x00,
    REG_FSCTRL1: 0x06,
    REG_FSCTRL0: 0x00,
    REG_MDMCFG1: 0x22,
    REG_MDMCFG0: 0xF8,
    REG_MCSM2: 0x07,
    REG_MCSM1: 0x30,   # CCA mode, stay in RX after packet, go to IDLE after TX
    REG_MCSM0: 0x18,
    REG_FREND1: 0x56,
    REG_FREND0: 0x10,
    REG_FSCAL3: 0xE9,
    REG_FSCAL2: 0x2A,
    REG_FSCAL1: 0x00,
    REG_FSCAL0: 0x1F,
    REG_TEST2: 0x81,
    REG_TEST1: 0x35,
    REG_TEST0: 0x09,
}

# PA table for ~+10 dBm at each band
_PA_TABLE_BY_BAND = {
    315: [0xC0],
    433: [0xC0],
    868: [0xC2],
    915: [0xC0],
}

# Antenna-path RF switch control. Both M5 Cap and PINGEQUA Hydra RF share an
# isomorphic SP3T BGS13SN8 switch topology:
#   RF_SW0 -> host GPIO (BCM14 on M5 Cap, BCM15 on Hydra RF)
#   RF_SW1 -> CC1101 GDO2 pin (driven via IOCFG2, NOT a host GPIO)
# Continuous truth table (RF_SW0, IOCFG2) across 300-928 MHz (eliminates the
# BGS13SN8 (0,0) All-OFF dead zones during wideband sweeps):
#   < 360.0 MHz        -> (SW0=0, IOCFG2=0x6F)  315 MHz path
#   360.0 .. 600.0 MHz -> (SW0=1, IOCFG2=0x2F)  433 MHz path
#   > 600.0 MHz        -> (SW0=1, IOCFG2=0x6F)  868/915 MHz path
_RF_SW_BY_BAND = {       # Kept for backwards compatibility
    315: 0,
    433: 1,
    868: 1,
    915: 1,
}
_RF_SW1_BY_BAND = {      # Kept for backwards compatibility
    315: 1,
    433: 0,
    868: 1,
    915: 1,
}
_IOCFG2_SW1_HIGH = 0x6F  # GDO2 constant 1 -> RF_SW1 = 1
_IOCFG2_SW1_LOW = 0x2F   # GDO2 constant 0 -> RF_SW1 = 0
_IOCFG1_HIZ = 0x2E       # GDO1 high-impedance 3-state (release shared SPI0 MISO)

_EXT_5V_PATH = "/sys/class/leds/ext_5v_out/brightness"
_EXT_USB_FUN_PATH = "/sys/class/leds/ext_usb_gpio_fun/brightness"
_DEFAULT_CONF_PATHS = (
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "gui_conf.json"),
    "/root/Raspyjack/gui_conf.json",
)
_C01_FORBIDDEN_OUTPUT_PIN = 23  # EXT #3 (BCM23): C-01 safety — never drive from CC1101
_UNSET = object()

HYDRA_BAND_PROFILES = {
    "hydra_424": {
        "band": 424,
        "default_mhz": 433.92,
        "scan_window": (430.0, 440.0),
        "label": "Hydra RF 424",
    },
    "hydra_824": {
        "band": 824,
        "default_mhz": 868.35,
        "scan_window": (863.0, 870.0),
        "label": "Hydra RF 824",
    },
    "hydra_924": {
        "band": 924,
        "default_mhz": 915.0,
        "scan_window": (902.0, 928.0),
        "label": "Hydra RF 924",
    },
    "m5_cap": {
        "band": 433,
        "default_mhz": 433.92,
        "scan_window": (300.0, 928.0),
        "label": "M5 Cap",
    },
}


def rf_switch_state_for_freq(freq_mhz):
    """Return continuous (rf_sw0, iocfg2) control pair for *freq_mhz*."""
    freq = float(freq_mhz)
    if freq < 360.0:
        return (0, _IOCFG2_SW1_HIGH)
    if freq <= 600.0:
        return (1, _IOCFG2_SW1_LOW)
    return (1, _IOCFG2_SW1_HIGH)


def read_spi0_cs1_gpio(dt_root="/proc/device-tree"):
    """Read SPI0 CS1 BCM GPIO from Device Tree cs-gpios (<0.2 ms, read-only).

    Resolves /proc/device-tree/__symbols__/spi0 first, falling back to
    soc/spi@7e204000/cs-gpios and spi@7e204000/cs-gpios. Validates that CS1
    shares the same GPIO controller phandle as CS0 (ph1 == ph0).
    Returns the BCM pin number (e.g. 14 for Hydra RF, 7 for M5 Cap) or None.
    """
    candidates = []
    sym_path = os.path.join(dt_root, "__symbols__", "spi0")
    try:
        with open(sym_path, "rb") as fh:
            raw_sym = fh.read().split(b"\x00", 1)[0].decode("ascii", errors="ignore").strip()
        if raw_sym:
            rel = raw_sym.lstrip("/")
            if rel and ".." not in rel.split("/"):
                candidates.append(os.path.join(dt_root, rel, "cs-gpios"))
    except OSError:
        pass
    candidates.append(os.path.join(dt_root, "soc", "spi@7e204000", "cs-gpios"))
    candidates.append(os.path.join(dt_root, "spi@7e204000", "cs-gpios"))

    for path in candidates:
        try:
            with open(path, "rb") as fh:
                raw = fh.read(24)
        except OSError:
            continue
        if len(raw) < 24:
            continue
        ph0, _pin0, _flags0, ph1, pin1, _flags1 = struct.unpack(">IIIIII", raw[:24])
        if ph0 != 0 and ph1 == ph0 and 0 <= pin1 <= 53:
            return int(pin1)
    return None


def read_rf_hat_config(conf_paths=None):
    """Read optional RF_HAT section from gui_conf.json (returns dict)."""
    paths = _DEFAULT_CONF_PATHS if conf_paths is None else conf_paths
    for p in paths:
        if not p or not os.path.isfile(p):
            continue
        try:
            with open(p, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict) and isinstance(data.get("RF_HAT"), dict):
                return dict(data["RF_HAT"])
        except Exception:
            continue
    return {}


def resolve_hat_hardware(dt_root="/proc/device-tree", conf_paths=None):
    """Resolve active SPI0 CC1101 topology, pins, and default band profile."""
    cs1 = read_spi0_cs1_gpio(dt_root=dt_root)
    cfg = read_rf_hat_config(conf_paths=conf_paths)
    cfg_profile = str(cfg.get("profile", "") or "").strip().lower()

    if cs1 == 14:
        profile = cfg_profile if cfg_profile in ("hydra_424", "hydra_824", "hydra_924") else "hydra_424"
        meta = HYDRA_BAND_PROFILES[profile]
        return {
            "topology": "hydra_rf",
            "cs1_gpio": cs1,
            "gdo0_line": 7,
            "rf_sw0_line": 15,
            "power_line": None,
            "profile": profile,
            "default_mhz": meta["default_mhz"],
            "scan_window": meta["scan_window"],
            "overlay_mismatch": False,
        }

    meta = HYDRA_BAND_PROFILES["m5_cap"]
    return {
        "topology": "default",
        "cs1_gpio": cs1,
        "gdo0_line": 15,
        "rf_sw0_line": 14,
        "power_line": 26,
        "profile": "m5_cap",
        "default_mhz": meta["default_mhz"],
        "scan_window": meta["scan_window"],
        "overlay_mismatch": cfg_profile.startswith("hydra_"),
    }


def _enable_ext_5v_rail(ext5v_path=None, ext_usb_path=None):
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
            cur = fh.read().strip()
        was_on = cur not in ("", "0")
    except OSError:
        was_on = False
    try:
        with open(ext5v_path, "w", encoding="utf-8") as fh:
            fh.write("1")
    except OSError:
        pass
    return not was_on


class _GpioOutputHandle:
    """Unified output handle for libgpiod v1 and v2."""

    def __init__(self, api, chip, req_or_lines):
        self._api = api
        self._chip = chip
        self._req = req_or_lines if api == 2 else None
        self._lines = req_or_lines if api == 1 else {}

    def set_value(self, line, high):
        if self._api == 2:
            lv = gpiod.line.Value.ACTIVE if high else gpiod.line.Value.INACTIVE
            self._req.set_value(line, lv)
        elif self._api == 1:
            self._lines[line].set_value(1 if high else 0)

    def release(self):
        if self._api == 2 and self._req is not None:
            try:
                self._req.release()
            except Exception:
                pass
            self._req = None
        elif self._api == 1 and self._lines:
            for ln in self._lines.values():
                try:
                    ln.release()
                except Exception:
                    pass
            self._lines = {}
        if self._chip is not None:
            try:
                self._chip.close()
            except Exception:
                pass
            self._chip = None


class _GpioEdgeHandle:
    """Unified both-edge input handle for libgpiod v1 and v2."""

    def __init__(self, api, chip, req_or_line):
        self._api = api
        self._chip = chip
        self._req = req_or_line if api == 2 else None
        self._line = req_or_line if api == 1 else None

    def read_edges(self, timeout_s=0.05):
        """Wait up to *timeout_s* and return list of (timestamp_ns, is_rising)."""
        events = []
        if self._api == 2:
            if self._req.wait_edge_events(timeout=timeout_s):
                for ev in self._req.read_edge_events():
                    is_rise = ev.event_type == gpiod.EdgeEvent.Type.RISING_EDGE
                    events.append((ev.timestamp_ns, is_rise))
        elif self._api == 1:
            sec = int(timeout_s)
            nsec = int((timeout_s - sec) * 1_000_000_000)
            if self._line.event_wait(sec=sec, nsec=nsec):
                ev = self._line.event_read()
                ts_ns = getattr(ev, "timestamp_ns", None)
                if ts_ns is None:
                    ts_ns = int(ev.sec) * 1_000_000_000 + int(ev.nsec)
                ev_type = getattr(ev, "type", getattr(ev, "event_type", None))
                rising_const = getattr(gpiod, "LineEvent", None)
                rising_val = getattr(rising_const, "RISING_EDGE", 1) if rising_const else 1
                events.append((ts_ns, ev_type == rising_val))
        return events

    def release(self):
        if self._api == 2 and self._req is not None:
            try:
                self._req.release()
            except Exception:
                pass
            self._req = None
        elif self._api == 1 and self._line is not None:
            try:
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


class _GpioAdapter:
    """Compatibility wrapper over libgpiod v1 (Bookworm) and v2 (Trixie)."""

    @staticmethod
    def _detect_api():
        if gpiod is None:
            return 0
        if hasattr(gpiod, "LineSettings"):
            return 2
        if hasattr(gpiod, "Chip") and hasattr(gpiod, "LINE_REQ_DIR_OUT"):
            return 1
        return 0

    @classmethod
    def available(cls):
        return bool(GPIOD_OK and cls._detect_api() in (1, 2))

    @classmethod
    def request_outputs(cls, chip_path, lines_initial, consumer):
        """Request output lines: lines_initial = {bcm_pin: bool_high}."""
        if _C01_FORBIDDEN_OUTPUT_PIN in lines_initial:
            raise ValueError("BCM23 is forbidden as CC1101 output (C-01 safety)")
        api = cls._detect_api()
        if api == 0 or not lines_initial:
            return None
        chip = gpiod.Chip(chip_path)
        if api == 2:
            cfg = {}
            for pin, high in lines_initial.items():
                cfg[pin] = gpiod.LineSettings(
                    direction=gpiod.line.Direction.OUTPUT,
                    output_value=(gpiod.line.Value.ACTIVE if high else gpiod.line.Value.INACTIVE),
                )
            try:
                req = chip.request_lines(config=cfg, consumer=consumer)
            except Exception:
                try:
                    chip.close()
                except Exception:
                    pass
                raise
            return _GpioOutputHandle(2, chip, req)

        # libgpiod v1 (Bookworm: single-line request uses default_val=int)
        acquired = {}
        try:
            for pin, high in lines_initial.items():
                ln = chip.get_line(pin)
                iv = 1 if high else 0
                try:
                    ln.request(
                        consumer=consumer,
                        type=gpiod.LINE_REQ_DIR_OUT,
                        default_val=iv,
                    )
                except TypeError:
                    ln.request(
                        consumer=consumer,
                        type=gpiod.LINE_REQ_DIR_OUT,
                        default_vals=[iv],
                    )
                acquired[pin] = ln
        except Exception:
            for ln in acquired.values():
                try:
                    ln.release()
                except Exception:
                    pass
            try:
                chip.close()
            except Exception:
                pass
            raise
        return _GpioOutputHandle(1, chip, acquired)

    @classmethod
    def request_edge_input(cls, chip_path, pin, consumer):
        """Request a single input line with both-edge detection."""
        api = cls._detect_api()
        if api == 0:
            return None
        chip = gpiod.Chip(chip_path)
        if api == 2:
            cfg = gpiod.LineSettings(
                direction=gpiod.line.Direction.INPUT,
                edge_detection=gpiod.line.Edge.BOTH,
            )
            try:
                req = chip.request_lines(config={pin: cfg}, consumer=consumer)
            except Exception:
                try:
                    chip.close()
                except Exception:
                    pass
                raise
            return _GpioEdgeHandle(2, chip, req)

        # libgpiod v1
        try:
            ln = chip.get_line(pin)
            ln.request(consumer=consumer, type=gpiod.LINE_REQ_EV_BOTH_EDGES)
        except Exception:
            try:
                chip.close()
            except Exception:
                pass
            raise
        return _GpioEdgeHandle(1, chip, ln)


class CC1101:
    """CC1101 transceiver driver for CardputerZero Cap HAT & PINGEQUA Hydra RF."""

    def __init__(self, spi_bus=0, spi_cs=1, speed_hz=500000,
                 gpio_chip="/dev/gpiochip0", gdo0_line=None,
                 rf_sw0_line=None, power_line=_UNSET,
                 dt_root="/proc/device-tree", conf_paths=None):
        hw = resolve_hat_hardware(dt_root=dt_root, conf_paths=conf_paths)
        self._hw = hw
        self.hat_topology = hw["topology"]
        self.hat_profile = hw["profile"]
        self.default_mhz = hw["default_mhz"]
        self.scan_window = hw["scan_window"]
        self.last_error_hint = ""

        self._spi_bus = spi_bus
        self._spi_cs = spi_cs
        self._speed = speed_hz
        self._gpio_chip_path = gpio_chip
        self._gdo0_line = hw["gdo0_line"] if gdo0_line is None else gdo0_line
        self._rf_sw0_line = hw["rf_sw0_line"] if rf_sw0_line is None else rf_sw0_line
        self._power_line = hw["power_line"] if power_line is _UNSET else power_line

        self._spi = None
        self._gpio_req = None
        self._freq_mhz = self.default_mhz
        self._profile = "2fsk_mid"
        self._opened = False
        self._lock = threading.Lock()
        # USB bridge (ESP32-S3) transport; None when running on the SPI HAT.
        self._transport = None
        self.is_usb = False

    def _verify_chip_id(self):
        """Double-read PARTNUM (0x00) and VERSION (stable, not 0x00/0xFF)."""
        part1 = self._read_status(REG_PARTNUM)
        ver1 = self._read_status(REG_VERSION)
        part2 = self._read_status(REG_PARTNUM)
        ver2 = self._read_status(REG_VERSION)
        return (
            part1 == 0x00
            and part2 == 0x00
            and ver1 == ver2
            and ver1 not in (0x00, 0xFF)
        )

    def _failure_hint(self):
        if self._hw.get("overlay_mismatch"):
            return "Hydra overlay inactive: run RF_Hat_Selector & reboot"
        if self.hat_topology == "hydra_rf":
            return "Hydra RF not responding on SPI0.1 (CS=BCM14)"
        return "Check Cap or run Hardware > RF_Hat_Selector"

    def open(self):
        if self._opened:
            return True
        self.last_error_hint = ""
        # Transport selection: RJ_CC1101_TRANSPORT = auto (default) | usb | spi
        mode = os.environ.get("RJ_CC1101_TRANSPORT", "auto").lower()
        if mode in ("auto", "usb"):
            if self._try_open_usb():
                return True
            if mode == "usb":
                self.last_error_hint = "USB CC1101 bridge not found"
                return False
        # --- SPI HAT path (CardputerZero Cap HAT / PINGEQUA Hydra RF) ---
        if not SPIDEV_OK:
            self.last_error_hint = "python3-spidev missing"
            return False
        if not _GpioAdapter.available():
            self.last_error_hint = "python3-libgpiod missing"
            return False
        try:
            cold_boot = self._power_on()
            time.sleep(0.3 if cold_boot else 0.02)
            self._spi = spidev.SpiDev()
            self._spi.open(self._spi_bus, self._spi_cs)
            self._spi.max_speed_hz = self._speed
            self._spi.mode = 0
            self._reset()
            time.sleep(0.05)
            if not self._verify_chip_id():
                self.last_error_hint = self._failure_hint()
                self.close()
                return False
            # Release MISO to Hi-Z immediately when CSn is deasserted (shared SPI0).
            self._write_reg(REG_IOCFG1, _IOCFG1_HIZ)
            self._apply_config()
            self.set_frequency(self._freq_mhz)
            self._opened = True
            self.last_error_hint = ""
            return True
        except Exception:
            if not self.last_error_hint:
                self.last_error_hint = self._failure_hint()
            self.close()
            return False

    def _try_open_usb(self):
        """Probe for the ESP32-S3 USB bridge; wire it up as self._spi if found."""
        try:
            from payloads import _cc1101_usb as usbmod
        except Exception:
            try:
                import _cc1101_usb as usbmod  # when payloads/ is on sys.path
            except Exception:
                return False
        try:
            link = usbmod.detect()
        except Exception:
            link = None
        if link is None:
            return False
        self._transport = link
        self._spi = link            # duck-typed: provides xfer2()
        self.is_usb = True
        try:
            link.power(1)
            time.sleep(0.05)
        except Exception:
            pass
        try:
            self._reset()
            time.sleep(0.05)
            if not self._verify_chip_id():
                self.close()
                return False
            self._write_reg(REG_IOCFG1, _IOCFG1_HIZ)
            self._apply_config()
            self.set_frequency(self._freq_mhz)
            self.hat_profile = "usb"
            self._opened = True
            return True
        except Exception:
            self.close()
            return False

    def close(self):
        self._opened = False
        if self.is_usb:
            if self._transport:
                try:
                    self._strobe(SIDLE)
                except Exception:
                    pass
                try:
                    self._transport.power(0)
                except Exception:
                    pass
                try:
                    self._transport.close()
                except Exception:
                    pass
            self._transport = None
            self._spi = None
            self.is_usb = False
            return
        if self._spi:
            try:
                self._strobe(SIDLE)
            except Exception:
                pass
            try:
                self._spi.close()
            except Exception:
                pass
            self._spi = None
        self._power_off()

    def _power_on(self):
        cold_boot = _enable_ext_5v_rail()
        lines = {}
        if self._power_line is not None:
            lines[self._power_line] = True
        if self._rf_sw0_line is not None:
            sw0, _ = rf_switch_state_for_freq(self._freq_mhz)
            lines[self._rf_sw0_line] = bool(sw0)
        if lines and _GpioAdapter.available():
            try:
                self._gpio_req = _GpioAdapter.request_outputs(
                    self._gpio_chip_path, lines, consumer="raspyjack-cc1101",
                )
            except Exception as exc:
                self._gpio_req = None
                pin_list = ",".join(f"BCM{p}" for p in sorted(lines))
                self.last_error_hint = f"GPIO busy ({pin_list}): {exc}"
                raise
        return cold_boot

    def _power_off(self):
        # Never write 0 to ext_5v_out on close: the rail is shared with the
        # top-port LNA GNSS and ST7789 LCD header on CardputerZero.
        if self._gpio_req:
            try:
                self._gpio_req.release()
            except Exception:
                pass
            self._gpio_req = None

    def _set_rf_switch(self, band_mhz):
        val, iocfg2 = rf_switch_state_for_freq(band_mhz)
        # RF_SW1 is wired to the CC1101 GDO2 pin -> set it via IOCFG2 so the
        # antenna reaches the correct band filter on both native SPI and USB.
        try:
            self._write_reg(REG_IOCFG2, iocfg2)
        except Exception:
            pass
        if self.is_usb:
            try:
                self._transport.rf_switch(val)
            except Exception:
                pass
            return
        if self._gpio_req and self._rf_sw0_line is not None:
            try:
                self._gpio_req.set_value(self._rf_sw0_line, bool(val))
            except Exception:
                pass

    def _strobe(self, cmd):
        with self._lock:
            r = self._spi.xfer2([cmd])
            return r[0] if r else 0

    def _write_reg(self, addr, value):
        with self._lock:
            self._spi.xfer2([addr, value])

    def _read_reg(self, addr):
        with self._lock:
            r = self._spi.xfer2([addr | 0x80, 0x00])
            return r[1]

    def _read_status(self, addr):
        with self._lock:
            r = self._spi.xfer2([addr | 0xC0, 0x00])
            return r[1]

    def _write_burst(self, addr, data):
        with self._lock:
            self._spi.xfer2([addr | 0x40] + list(data))

    def _read_burst(self, addr, length):
        with self._lock:
            r = self._spi.xfer2([addr | 0xC0] + [0x00] * length)
            return r[1:]

    def _reset(self):
        self._strobe(SRES)
        time.sleep(0.01)

    def _apply_config(self):
        for reg, val in _DEFAULT_CONFIG.items():
            self._write_reg(reg, val)
        profile = PROFILES.get(self._profile, PROFILES["2fsk_mid"])
        for reg, val in profile.items():
            if isinstance(reg, int):
                self._write_reg(reg, val)

    def _set_pa_table(self, band_mhz):
        freq = float(band_mhz)
        if freq < 360.0:
            pa = _PA_TABLE_BY_BAND[315]
        elif freq <= 600.0:
            pa = _PA_TABLE_BY_BAND[433]
        elif freq < 890.0:
            pa = _PA_TABLE_BY_BAND[868]
        else:
            pa = _PA_TABLE_BY_BAND[915]
        self._write_burst(PA_TABLE, pa)

    # -- Public API --

    def set_profile(self, name):
        if name not in PROFILES:
            return False
        self._profile = name
        if self._opened:
            self._strobe(SIDLE)
            profile = PROFILES[name]
            for reg, val in profile.items():
                if isinstance(reg, int):
                    self._write_reg(reg, val)
        return True

    def set_frequency(self, freq_mhz):
        self._freq_mhz = freq_mhz
        freq_hz = int(freq_mhz * 1_000_000)
        freq_word = int(freq_hz * (2**16) / FOSC)
        self._write_reg(REG_FREQ2, (freq_word >> 16) & 0xFF)
        self._write_reg(REG_FREQ1, (freq_word >> 8) & 0xFF)
        self._write_reg(REG_FREQ0, freq_word & 0xFF)
        self._set_rf_switch(freq_mhz)
        self._set_pa_table(freq_mhz)

    def get_frequency(self):
        return self._freq_mhz

    def idle(self):
        self._strobe(SIDLE)

    def start_rx(self):
        self._strobe(SIDLE)
        self._strobe(SFRX)
        self._strobe(SRX)

    def start_tx(self):
        self._strobe(STX)

    def get_rssi(self):
        raw = self._read_status(REG_RSSI)
        if raw >= 128:
            rssi = (raw - 256) / 2.0 - 74
        else:
            rssi = raw / 2.0 - 74
        return rssi

    def get_marcstate(self):
        return self._read_status(REG_MARCSTATE) & 0x1F

    def get_version(self):
        return self._read_status(REG_VERSION)

    def read_packet(self, timeout=2.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            state = self.get_marcstate()
            if state == MARCSTATE_RXFIFO_OVERFLOW:
                self._strobe(SFRX)
                self._strobe(SRX)
                continue
            rxbytes = self._read_status(REG_RXBYTES)
            if rxbytes & 0x7F:
                pkt_len = self._read_reg(FIFO_ADDR)
                if pkt_len == 0 or pkt_len > 61:
                    self._strobe(SFRX)
                    self._strobe(SRX)
                    continue
                data = self._read_burst(FIFO_ADDR, pkt_len + 2)
                payload = bytes(data[:pkt_len])
                rssi_raw = data[pkt_len]
                lqi_crc = data[pkt_len + 1]
                crc_ok = bool(lqi_crc & 0x80)
                lqi = lqi_crc & 0x7F
                if rssi_raw >= 128:
                    rssi = (rssi_raw - 256) / 2.0 - 74
                else:
                    rssi = rssi_raw / 2.0 - 74
                if state != MARCSTATE_RX:
                    self._strobe(SRX)
                return {
                    "data": payload,
                    "rssi": rssi,
                    "lqi": lqi,
                    "crc_ok": crc_ok,
                    "length": pkt_len,
                }
            time.sleep(0.01)
        return None

    def send_packet(self, data):
        if len(data) > 61:
            data = data[:61]
        self._strobe(SIDLE)
        self._strobe(SFTX)
        self._write_burst(FIFO_ADDR, [len(data)] + list(data))
        self._strobe(STX)
        deadline = time.time() + 2.0
        while time.time() < deadline:
            state = self.get_marcstate()
            if state == MARCSTATE_IDLE or state == MARCSTATE_RX:
                return True
            if state == MARCSTATE_TXFIFO_UNDERFLOW:
                self._strobe(SFTX)
                return False
            time.sleep(0.005)
        return False

    def set_raw_rx(self, for_capture=False):
        self._strobe(SIDLE)
        self._write_reg(REG_IOCFG0, 0x0D)  # GDO0 = serial data output
        self._write_reg(REG_PKTCTRL0, 0x32)  # async serial, infinite length
        self._write_reg(REG_MDMCFG2, self._read_reg(REG_MDMCFG2) & 0xF8)  # sync off
        if for_capture:
            # Use fixed OOK threshold to suppress noise on idle channel
            # AGCCTRL2[6:5]=00 (reduce max DVGA gain)
            # AGCCTRL2[2:0]=011 (MAGN_TARGET=33dB)
            self._write_reg(0x1B, 0x03)  # AGCCTRL2: low max gain, MAGN=33dB
            self._write_reg(0x1C, 0x00)  # AGCCTRL1: no carrier sense
            self._write_reg(0x1D, 0xB2)  # AGCCTRL0: OOK fixed threshold, FILTER=16
        self._strobe(SFRX)
        self._strobe(SRX)

    def capture_raw(self, duration_s=1.0, rssi_gate=True, rssi_threshold=-50.0,
                    silence_s=0.5):
        """Capture raw OOK edges as a signed-µs pulse list (+ = high/carrier,
        - = low). Works transparently over the USB bridge (device-side RMT/ISR
        timing) and the SPI HAT (gpiod edge timestamps). Call set_raw_rx()
        first to put the CC1101 into async-serial mode.
        """
        # RSSI gating: only capture once a signal is above threshold.
        if rssi_gate:
            deadline = time.time() + duration_s
            while time.time() < deadline:
                try:
                    if self.get_rssi() > rssi_threshold:
                        break
                except Exception:
                    break
                time.sleep(0.005)
            else:
                return []

        if self.is_usb:
            try:
                return self._transport.rx_raw(
                    duration_s=duration_s, idle_us=int(silence_s * 1_000_000))
            except Exception:
                return []

        # --- SPI HAT path: timestamp GDO0 edges via libgpiod v1/v2 ---
        if not _GpioAdapter.available():
            return []
        pulses = []
        try:
            req = _GpioAdapter.request_edge_input(
                self._gpio_chip_path, self._gdo0_line, consumer="cc1101-raw",
            )
            if req is None:
                return pulses
        except Exception:
            return pulses
        last_time = time.monotonic_ns()
        last_level = False
        last_edge = time.time()
        deadline = time.time() + duration_s
        try:
            while time.time() < deadline:
                for now_ns, is_rising in req.read_edges(timeout_s=0.05):
                    dur_us = (now_ns - last_time) / 1000
                    if 50 < dur_us < 200000:
                        pulses.append(int(dur_us) if last_level else -int(dur_us))
                        last_edge = time.time()
                    last_level = bool(is_rising)
                    last_time = now_ns
                if time.time() - last_edge > silence_s:
                    break
        except Exception:
            pass
        finally:
            try:
                req.release()
            except Exception:
                pass
        return pulses

    def send_raw_pulses(self, pulses, repeat=1, te_us=None):
        """Send raw OOK pulses via CC1101.

        Uses FIFO streaming for protocols with clean quantization (integer
        pulse ratios), falls back to Python gpiod async GPIO for protocols
        with non-integer ratios where FIFO quantization causes >5% error.
        Positive pulse = HIGH (carrier on), negative = LOW (carrier off).
        """
        if not pulses:
            return False

        pulses = list(pulses)
        if pulses[-1] > 0:
            pulses.append(-10000)
        elif abs(pulses[-1]) < 5000:
            pulses[-1] = -10000

        # USB bridge: timing is done on the ESP32 (RMT). Repeat is handled
        # device-side, so send a single frame + repeat count.
        if self.is_usb:
            try:
                return bool(self._transport.tx_raw(pulses, repeat=max(1, int(repeat))))
            except Exception:
                return False

        if repeat > 1:
            frame = list(pulses)
            for _ in range(repeat - 1):
                if frame[0] < 0:
                    pulses.append(100)
                    pulses.append(-100)
                pulses.extend(frame)
            repeat = 1

        if te_us is None:
            durs = [abs(p) for p in pulses if abs(p) < 50000]
            te_us = min(durs) if durs else 320
            te_us = max(100, min(te_us, 2000))

        max_err = 0
        for p in pulses:
            if abs(p) >= 50000:
                continue
            slots = max(1, round(abs(p) / te_us))
            actual = slots * te_us
            err = abs(abs(p) - actual) / abs(p) if p != 0 else 0
            if err > max_err:
                max_err = err
        ok = self._send_pulses_native(pulses, repeat)
        if ok:
            return True
        if GPIOD_OK:
            return self._send_pulses_gpiod(pulses, repeat)

        te_slots = []
        for pulse in pulses:
            dur = abs(pulse)
            slots = max(1, round(dur / te_us))
            is_high = pulse > 0
            te_slots.extend([1 if is_high else 0] * slots)

        if repeat > 1 and te_slots and te_slots[0] == 0 and te_slots[-1] == 0:
            sep = [1] + [0] * max(1, round(100 / te_us))
            all_slots = []
            for r in range(repeat):
                all_slots.extend(te_slots)
                if r < repeat - 1:
                    all_slots.extend(sep)
        else:
            all_slots = te_slots * repeat
        while len(all_slots) % 8 != 0:
            all_slots.append(0)
        tx_bytes = []
        for i in range(0, len(all_slots), 8):
            byte = 0
            for j in range(8):
                byte = (byte << 1) | all_slots[i + j]
            tx_bytes.append(byte)

        self._strobe(SIDLE)
        saved_mdm4 = self._read_reg(REG_MDMCFG4)
        saved_mdm3 = self._read_reg(REG_MDMCFG3)
        saved_mdm2 = self._read_reg(REG_MDMCFG2)
        saved_pktctrl = self._read_reg(REG_PKTCTRL0)
        saved_pktlen = self._read_reg(0x06)
        saved_frend0 = self._read_reg(0x22)
        saved_iocfg0 = self._read_reg(REG_IOCFG0)

        fosc = 26_000_000
        target_rate = 1_000_000 / te_us
        best_e, best_m, best_err = 0, 0, 1e9
        for e in range(13):
            m_f = (target_rate * (2**28) / (fosc * (2**e))) - 256
            m = max(0, min(255, round(m_f)))
            actual = (256 + m) * (2**e) * fosc / (2**28)
            err = abs(actual - target_rate)
            if err < best_err:
                best_e, best_m, best_err = e, m, err

        self._write_reg(REG_MDMCFG4, (saved_mdm4 & 0xF0) | (best_e & 0x0F))
        self._write_reg(REG_MDMCFG3, best_m)
        self._write_reg(REG_MDMCFG2, 0x30)  # OOK, no sync
        self._write_reg(REG_PKTCTRL0, 0x02)  # infinite packet length
        self._write_reg(0x22, 0x11)  # FREND0: PA_POWER=1
        self._write_burst(0x3E, [0x00, 0xC0, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00])
        self._write_reg(REG_IOCFG0, 0x02)  # GDO0 = TX FIFO below threshold

        try:
            self._strobe(SFTX)
            first_chunk = tx_bytes[:61]
            self._write_burst(FIFO_ADDR, first_chunk)
            self._strobe(STX)
            pos = len(first_chunk)

            while pos < len(tx_bytes):
                state = self.get_marcstate()
                if state == MARCSTATE_TXFIFO_UNDERFLOW:
                    self._strobe(SFTX)
                    break
                txbytes_free = 64 - (self._read_status(0xFA) & 0x7F)
                if txbytes_free >= 32:
                    chunk_size = min(32, len(tx_bytes) - pos)
                    self._write_burst(FIFO_ADDR, tx_bytes[pos:pos + chunk_size])
                    pos += chunk_size
                else:
                    time.sleep(0.0002)

            deadline = time.time() + 5.0
            while time.time() < deadline:
                state = self.get_marcstate()
                if state == MARCSTATE_IDLE or state == MARCSTATE_TXFIFO_UNDERFLOW:
                    break
                time.sleep(0.001)
            return True
        except Exception:
            return False
        finally:
            self._strobe(SIDLE)
            self._write_reg(REG_MDMCFG4, saved_mdm4)
            self._write_reg(REG_MDMCFG3, saved_mdm3)
            self._write_reg(REG_MDMCFG2, saved_mdm2)
            self._write_reg(REG_PKTCTRL0, saved_pktctrl)
            self._write_reg(0x06, saved_pktlen)
            self._write_reg(0x22, saved_frend0)
            self._write_reg(REG_IOCFG0, saved_iocfg0)

    def _send_pulses_native(self, pulses, repeat):
        """Send via cc1101_tx C binary (µs-precise libgpiod bitbang)."""
        import shutil, subprocess
        tx_bin = shutil.which("cc1101_tx")
        if not tx_bin:
            return False
        self._strobe(SIDLE)
        saved_iocfg0 = self._read_reg(REG_IOCFG0)
        saved_mdm2 = self._read_reg(REG_MDMCFG2)
        saved_pktctrl = self._read_reg(REG_PKTCTRL0)
        saved_frend0 = self._read_reg(0x22)
        self._write_reg(REG_IOCFG0, 0x2E)
        self._write_reg(REG_MDMCFG2, 0x30)
        self._write_reg(REG_PKTCTRL0, 0x32)
        self._write_reg(0x22, 0x11)
        self._write_burst(0x3E, [0x00, 0xC0, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00])
        try:
            self._strobe(STX)
            time.sleep(0.001)
            pulse_str = "\n".join(str(p) for p in pulses) + "\n---\n"
            proc = subprocess.run(
                [tx_bin, str(repeat), str(self._gdo0_line)],
                input=pulse_str, capture_output=True, text=True, timeout=30,
            )
            return proc.returncode == 0
        except Exception:
            return False
        finally:
            self._strobe(SIDLE)
            self._write_reg(REG_IOCFG0, saved_iocfg0)
            self._write_reg(REG_MDMCFG2, saved_mdm2)
            self._write_reg(REG_PKTCTRL0, saved_pktctrl)
            self._write_reg(0x22, saved_frend0)

    def _send_pulses_gpiod(self, pulses, repeat):
        """Send via Python gpiod async GPIO (for non-integer TE ratios)."""
        self._strobe(SIDLE)
        saved_iocfg0 = self._read_reg(REG_IOCFG0)
        saved_mdm2 = self._read_reg(REG_MDMCFG2)
        saved_pktctrl = self._read_reg(REG_PKTCTRL0)
        saved_frend0 = self._read_reg(0x22)

        self._write_reg(REG_IOCFG0, 0x2E)
        self._write_reg(REG_MDMCFG2, 0x30)
        self._write_reg(REG_PKTCTRL0, 0x32)
        self._write_reg(0x22, 0x11)
        self._write_burst(0x3E, [0x00, 0xC0, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00])

        gdo0_req = None
        try:
            self._strobe(STX)
            time.sleep(0.001)
            gdo0_req = _GpioAdapter.request_outputs(
                self._gpio_chip_path,
                {self._gdo0_line: False},
                consumer="cc1101-tx",
            )
            if gdo0_req is None:
                return False
            for _ in range(repeat):
                for pulse in pulses:
                    dur_us = abs(pulse)
                    gdo0_req.set_value(self._gdo0_line, pulse > 0)
                    if dur_us >= 1000:
                        time.sleep(dur_us / 1_000_000)
                    else:
                        end = time.monotonic_ns() + dur_us * 1000
                        while time.monotonic_ns() < end:
                            pass
                gdo0_req.set_value(self._gdo0_line, False)
                time.sleep(0.001)
            return True
        except Exception:
            return False
        finally:
            if gdo0_req:
                try:
                    gdo0_req.set_value(self._gdo0_line, False)
                except Exception:
                    pass
                gdo0_req.release()
            self._strobe(SIDLE)
            self._write_reg(REG_IOCFG0, saved_iocfg0)
            self._write_reg(REG_MDMCFG2, saved_mdm2)
            self._write_reg(REG_PKTCTRL0, saved_pktctrl)
            self._write_reg(0x22, saved_frend0)

    def set_packet_rx(self):
        self._strobe(SIDLE)
        self._write_reg(REG_IOCFG0, 0x06)
        self._write_reg(REG_PKTCTRL0, 0x05)
        self._strobe(SFRX)
        self._strobe(SRX)

    def detect_hat(dt_root="/proc/device-tree", conf_paths=None):
        if not SPIDEV_OK:
            return False
        if not os.path.exists("/dev/spidev0.1"):
            return False
        if not os.path.exists(_EXT_5V_PATH):
            return False
        hw = resolve_hat_hardware(dt_root=dt_root, conf_paths=conf_paths)
        req = None
        spi = None
        try:
            cold_boot = _enable_ext_5v_rail()
            time.sleep(0.15 if cold_boot else 0.02)
            if hw["power_line"] is not None and _GpioAdapter.available():
                req = _GpioAdapter.request_outputs(
                    "/dev/gpiochip0",
                    {hw["power_line"]: True},
                    consumer="cc1101-detect",
                )
                time.sleep(0.15)
            spi = spidev.SpiDev()
            spi.open(0, 1)
            spi.max_speed_hz = 500000
            spi.mode = 0
            spi.xfer2([SRES])
            time.sleep(0.01)
            part1 = spi.xfer2([REG_PARTNUM | 0xC0, 0x00])[1]
            ver1 = spi.xfer2([REG_VERSION | 0xC0, 0x00])[1]
            part2 = spi.xfer2([REG_PARTNUM | 0xC0, 0x00])[1]
            ver2 = spi.xfer2([REG_VERSION | 0xC0, 0x00])[1]
            ok = (
                part1 == 0x00
                and part2 == 0x00
                and ver1 == ver2
                and ver1 not in (0x00, 0xFF)
            )
            if ok:
                spi.xfer2([REG_IOCFG1, _IOCFG1_HIZ])
            return ok
        except Exception:
            return False
        finally:
            if spi is not None:
                try:
                    spi.close()
                except Exception:
                    pass
            if req is not None:
                try:
                    req.release()
                except Exception:
                    pass
    detect_hat = staticmethod(detect_hat)
