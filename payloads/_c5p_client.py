"""Pure C5+ v1.0 compact TSV serial client for dual-band ESP32-C5 companions.

Protocol specification: CC0 1.0 Public Domain (C5+ v1.0 compact TSV).
Host driver: MIT License (clean-room implementation for RaspyJack).

Safety invariants:
  - Never drives GPIO / BCM23 (companion recovery uses software protocol only).
  - Never opens /dev/ttyRFU0 (31-byte VPU FIFO cannot carry Wi-Fi scan streams).
  - Opens serial ports with DTR=False, RTS=False before open() so native USB-CDC
    ESP32-C5 devices are not auto-reset on connect.
  - Acquires a non-blocking exclusive flock() on the serial descriptor so
    _gps_helper.py and concurrent tools skip the active companion port.
  - Sends C5+STOP and C5+QUIET on close so shared UART companions return to
    high-impedance QUIET_HIZ.
"""

from __future__ import annotations

import contextlib
from dataclasses import dataclass, field
import errno
import glob
import importlib
import json
import os
import re
import time
from typing import Callable, Dict, FrozenSet, Iterable, Iterator, List, Optional, Sequence, Tuple

try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX host
    fcntl = None  # type: ignore[assignment]


SYNC2W_PTY_PATH = "/run/ttySCOUT0"
FORBIDDEN_HIGH_THROUGHPUT_PORTS = frozenset({"/dev/ttyRFU0"})
ESP_USB_VIDS = frozenset({0x303A})
ESP_NATIVE_USB_IDS = frozenset({(0x303A, 0x1001)})
VALID_SCAN_BANDS = frozenset({"ALL", "2G", "5G"})

_BSSID_RE = re.compile(r"^[0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5}$")
_ONBOARD_UART_RE = re.compile(r"^(?:ttyS|ttyAMA)\d+$")
_READ_SLICE_TIMEOUT = 0.25


class C5PError(RuntimeError):
    """Base error for C5+ companion communication."""


class C5PPortError(C5PError):
    """Invalid, forbidden, unavailable, or already-locked serial port."""


class C5PTimeoutError(C5PError):
    """Timed out waiting for a companion response."""


class C5PProtocolError(C5PError):
    """Unexpected or malformed response from companion."""


class C5PBusyError(C5PProtocolError):
    """Companion radio arbiter reported @ERR\\tBUSY."""


@dataclass(frozen=True)
class C5PHello:
    proto: str
    version: str
    chip: str
    bands: Tuple[str, ...]


@dataclass(frozen=True)
class C5PIdent:
    fields: Dict[str, str] = field(default_factory=dict)
    brand: str = ""
    device: str = ""
    rev: str = ""
    gnss: str = ""


@dataclass(frozen=True)
class C5PAccessPoint:
    bssid: str
    channel: int
    rssi: int
    enc: str
    ssid: str

    @property
    def band(self) -> str:
        if 1 <= self.channel <= 14:
            return "2G"
        if self.channel >= 36:
            return "5G"
        return "UNKNOWN"

    @property
    def freq_mhz(self) -> int:
        """Standard Wi-Fi center frequency in MHz (0 if channel is out of range)."""
        if 1 <= self.channel <= 13:
            return 2407 + self.channel * 5
        if self.channel == 14:
            return 2484
        if 36 <= self.channel <= 177:
            return 5000 + self.channel * 5
        return 0

    @property
    def wigle_auth(self) -> str:
        """WiGLE v1.4 AuthMode string for direct consumption by recon & wardriving."""
        return enc_to_wigle_auth(self.enc)


def _normalize_line(raw: bytes | str) -> str:
    if isinstance(raw, bytes):
        text = raw.decode("ascii", errors="replace")
    else:
        text = raw
    return text.rstrip("\r\n")


def is_forbidden_port(port: str) -> bool:
    """Return True if *port* (or its symlink target) is forbidden for scan streams."""
    if not port or not str(port).strip():
        return True
    cleaned = os.path.normpath(str(port).strip())
    try:
        resolved = os.path.realpath(cleaned)
    except OSError:
        resolved = cleaned
    for candidate in (cleaned, resolved):
        if candidate in FORBIDDEN_HIGH_THROUGHPUT_PORTS or os.path.basename(candidate) == "ttyRFU0":
            return True
    return False


def parse_hello_line(line: str) -> Optional[C5PHello]:
    """Parse locked 5-column C5+ v1.0 handshake: @OK\\tC5P\\t1.0\\tESP32-C5\\t2G,5G."""
    clean = _normalize_line(line)
    parts = clean.split("\t")
    if len(parts) != 5:
        return None
    if parts[0] != "@OK" or parts[1] != "C5P":
        return None
    version = parts[2].strip()
    chip = parts[3].strip()
    bands = tuple(b.strip() for b in parts[4].split(",") if b.strip())
    if not version or not chip or not bands:
        return None
    return C5PHello(proto="C5P", version=version, chip=chip, bands=bands)


def parse_ident_line(line: str) -> Optional[C5PIdent]:
    """Parse generalized 3-column C5+IDENT reply: @OK\\tIDENT\\tk=v,k=v,..."""
    clean = _normalize_line(line)
    parts = clean.split("\t")
    if len(parts) != 3 or parts[0] != "@OK" or parts[1] != "IDENT":
        return None
    body = parts[2].strip()
    if not body:
        return None
    fields: Dict[str, str] = {}
    for item in body.split(","):
        token = item.strip()
        if not token or "=" not in token:
            continue
        key, _, val = token.partition("=")
        k = key.strip()
        v = val.strip()
        if k:
            fields[k] = v
    if not fields:
        return None
    return C5PIdent(
        fields=fields,
        brand=fields.get("brand", ""),
        device=fields.get("device", ""),
        rev=fields.get("rev", ""),
        gnss=fields.get("gnss", ""),
    )


def parse_ap_line(line: str) -> Optional[C5PAccessPoint]:
    """Parse 6-column TSV AP record: @AP\\t<BSSID>\\t<CH>\\t<RSSI>\\t<ENC>\\t<SSID>."""
    clean = _normalize_line(line)
    if not clean.startswith("@AP\t"):
        return None
    parts = clean.split("\t", 5)
    if len(parts) != 6 or parts[0] != "@AP":
        return None
    bssid = parts[1].strip().upper()
    if not _BSSID_RE.match(bssid):
        return None
    try:
        channel = int(parts[2].strip())
        rssi = int(parts[3].strip())
    except ValueError:
        return None
    if not (1 <= channel <= 196):
        return None
    if not (-128 <= rssi <= 0):
        return None
    enc = parts[4].strip()
    if not enc:
        return None
    ssid = parts[5]
    return C5PAccessPoint(bssid=bssid, channel=channel, rssi=rssi, enc=enc, ssid=ssid)


def parse_done_line(line: str) -> Optional[int]:
    """Parse 2-column scan completion marker: @DONE\\t<count>."""
    clean = _normalize_line(line)
    parts = clean.split("\t")
    if len(parts) != 2 or parts[0] != "@DONE":
        return None
    try:
        count = int(parts[1].strip())
    except ValueError:
        return None
    if count < 0:
        return None
    return count


def parse_err_line(line: str) -> Optional[Tuple[str, str]]:
    """Parse companion error line: @ERR\\t<code>[\\t<detail>]."""
    clean = _normalize_line(line)
    parts = clean.split("\t", 2)
    if len(parts) < 2 or parts[0] != "@ERR":
        return None
    code = parts[1].strip()
    if not code:
        return None
    detail = parts[2].strip() if len(parts) >= 3 else ""
    return code, detail


def parse_ok_ack(line: str, expected_cmd: str) -> bool:
    """Return True if *line* is an @OK\\t<expected_cmd>[\\t...] acknowledgment."""
    clean = _normalize_line(line)
    parts = clean.split("\t")
    return len(parts) >= 2 and parts[0] == "@OK" and parts[1] == expected_cmd


def enc_to_wigle_auth(enc: str) -> str:
    """Convert C5+ ENC token to a WiGLE v1.4 AuthMode string."""
    key = (enc or "").strip().upper()
    mapping = {
        "OPEN": "[ESS]",
        "WEP": "[WEP][ESS]",
        "WPA": "[WPA-PSK-TKIP][ESS]",
        "WPA2": "[WPA2-PSK-CCMP][ESS]",
        "WPA_WPA2": "[WPA-PSK-CCMP+TKIP][WPA2-PSK-CCMP+TKIP][ESS]",
        "WPA2_ENT": "[WPA2-EAP-CCMP][ESS]",
        "WPA3": "[WPA3-SAE-CCMP][ESS]",
        "WPA2_WPA3": "[WPA2-PSK-CCMP][WPA3-SAE-CCMP][ESS]",
        "OWE": "[OWE][ESS]",
        "WAPI": "[WAPI][ESS]",
        "UNKNOWN": "[ESS]",
    }
    return mapping.get(key, f"[{key}][ESS]" if key else "[ESS]")


def candidate_ports(
    port: Optional[str] = None,
    *,
    env: Optional[Dict[str, str]] = None,
    sync2w_pty: str = SYNC2W_PTY_PATH,
    list_ports_fn: Optional[Callable[[], Iterable[object]]] = None,
    glob_fn: Callable[[str], Sequence[str]] = glob.glob,
    exists_fn: Callable[[str], bool] = os.path.exists,
) -> List[str]:
    """Return ordered candidate serial devices for a C5+ companion.

    Priority:
      1. Explicit *port* or RJ_C5P_PORT env override (strictly refuses /dev/ttyRFU0).
      2. Active SYNC-2W v4 POSIX PTY (/run/ttySCOUT0).
      3. Espressif USB-CDC ports (VID 0x303A) via pyserial list_ports.
      4. Fallback /dev/ttyACM* and /dev/ttyUSB* only when VID metadata is unavailable.
    Never yields /dev/ttyRFU0, /dev/ttyS*, or /dev/ttyAMA*.
    """
    env_map = os.environ if env is None else env
    forced = port if port is not None else env_map.get("RJ_C5P_PORT")
    if forced is not None and str(forced).strip():
        forced_path = str(forced).strip()
        if is_forbidden_port(forced_path):
            raise C5PPortError(
                f"Refusing {forced_path}: /dev/ttyRFU0 31B VPU buffer is unsupported for C5+ scan streams"
            )
        return [forced_path]

    ordered: List[str] = []
    if sync2w_pty and exists_fn(sync2w_pty) and not is_forbidden_port(sync2w_pty):
        ordered.append(sync2w_pty)

    had_vid_info = False
    comports_getter = list_ports_fn
    if comports_getter is None:
        try:
            from serial.tools import list_ports as _lp
            comports_getter = _lp.comports
        except Exception:
            comports_getter = None

    if comports_getter is not None:
        try:
            infos = list(comports_getter())
            esp = [
                getattr(p, "device", "")
                for p in infos
                if getattr(p, "vid", None) in ESP_USB_VIDS
            ]
            if any(getattr(p, "vid", None) is not None for p in infos):
                had_vid_info = True
                ordered.extend(d for d in esp if d)
            else:
                ordered.extend(
                    getattr(p, "device", "")
                    for p in infos
                    if getattr(p, "device", "")
                )
        except Exception:
            pass

    if not had_vid_info:
        for pattern in ("/dev/ttyACM*", "/dev/ttyUSB*"):
            try:
                ordered.extend(sorted(glob_fn(pattern)))
            except Exception:
                pass

    deduped: List[str] = []
    seen: set[str] = set()
    for dev in ordered:
        if not dev or is_forbidden_port(dev):
            continue
        try:
            key = os.path.realpath(dev)
        except OSError:
            key = dev
        if _ONBOARD_UART_RE.match(os.path.basename(dev)) or _ONBOARD_UART_RE.match(os.path.basename(key)):
            continue
        if key in seen or dev in seen:
            continue
        seen.add(key)
        seen.add(dev)
        deduped.append(dev)
    return deduped


def _acquire_nonblocking_flock(ser: object) -> Optional[int]:
    if fcntl is None:
        return None
    fileno_fn = getattr(ser, "fileno", None)
    if not callable(fileno_fn):
        return None
    try:
        fd = int(fileno_fn())
    except Exception:
        return None
    if fd < 0:
        return None
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        if exc.errno in (errno.EAGAIN, errno.EWOULDBLOCK, errno.EACCES):
            raise C5PPortError(f"Serial port fd={fd} is locked by another process") from exc
        # PTYs or virtual transports on some platforms may return ENOTSUP/EINVAL
        if exc.errno in (errno.EINVAL, errno.ENOTSUP, errno.EOPNOTSUPP):
            return None
        raise C5PPortError(f"Failed to flock serial port fd={fd}: {exc}") from exc
    return fd


def _release_flock(fd: Optional[int]) -> None:
    if fd is None or fcntl is None:
        return
    try:
        fcntl.flock(fd, fcntl.LOCK_UN)
    except OSError:
        pass


def open_serial_no_reset(
    port: str,
    *,
    baudrate: int = 115200,
    timeout: float = 1.0,
    serial_module: object = None,
) -> Tuple[object, Optional[int]]:
    """Open *port* with DTR=False, RTS=False set before open() and acquire flock."""
    if is_forbidden_port(port):
        raise C5PPortError(
            f"Refusing {port}: /dev/ttyRFU0 31B VPU buffer is unsupported for C5+ scan streams"
        )
    mod = serial_module
    if mod is None:
        import serial as _serial
        mod = _serial

    read_timeout = min(max(0.05, float(timeout)), _READ_SLICE_TIMEOUT)
    ser = mod.Serial(baudrate=baudrate, timeout=read_timeout, write_timeout=timeout)
    ser.port = port
    try:
        ser.dtr = False
        ser.rts = False
    except Exception:
        pass
    ser.open()
    try:
        lock_fd = _acquire_nonblocking_flock(ser)
    except Exception:
        try:
            ser.close()
        except Exception:
            pass
        raise
    return ser, lock_fd


class C5PClient:
    """Line-oriented C5+ v1.0 TSV client over USB-CDC or SYNC-2W PTY."""

    def __init__(
        self,
        port: str,
        *,
        baudrate: int = 115200,
        timeout: float = 1.0,
        serial_module: object = None,
        transport: object = None,
        monotonic_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        if is_forbidden_port(port):
            raise C5PPortError(
                f"Refusing {port}: /dev/ttyRFU0 31B VPU buffer is unsupported for C5+ scan streams"
            )
        self.port = port
        self.baudrate = baudrate
        self.timeout = timeout
        self._serial_module = serial_module
        self._ser = transport
        self._lock_fd: Optional[int] = None
        self._owns_transport = transport is None
        self._monotonic = monotonic_fn
        self._closed = False

    def open(self) -> "C5PClient":
        if self._ser is None:
            self._ser, self._lock_fd = open_serial_no_reset(
                self.port,
                baudrate=self.baudrate,
                timeout=self.timeout,
                serial_module=self._serial_module,
            )
            self._closed = False
            try:
                reset_in = getattr(self._ser, "reset_input_buffer", None)
                if callable(reset_in):
                    reset_in()
            except Exception:
                pass
        return self

    def __enter__(self) -> "C5PClient":
        return self.open()

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close(send_quiet=True)

    @property
    def is_open(self) -> bool:
        return self._ser is not None and not self._closed

    def _require_open(self) -> object:
        if self._ser is None or self._closed:
            raise C5PPortError("C5PClient is not open")
        return self._ser

    def _write_cmd(self, cmd: str) -> None:
        ser = self._require_open()
        raw = (cmd + "\n").encode("ascii")
        ser.write(raw)
        flush_fn = getattr(ser, "flush", None)
        if callable(flush_fn):
            try:
                flush_fn()
            except Exception:
                pass

    def _read_line(self, deadline: float) -> Optional[str]:
        ser = self._require_open()
        if deadline - self._monotonic() <= 0:
            return None
        # Keep serial timeout fixed to avoid per-line tcsetattr() / USB SET_LINE_CODING churn.
        raw = ser.readline()
        if not raw:
            return None
        return _normalize_line(raw)

    def ensure_tsv_mode(self, timeout: float = 1.0) -> bool:
        """Send C5+JSON 0 so a companion left in JSONL mode returns to compact TSV."""
        self._write_cmd("C5+JSON 0")
        deadline = self._monotonic() + timeout
        while self._monotonic() < deadline:
            line = self._read_line(deadline)
            if line is None:
                continue
            if not line:
                continue
            if parse_ok_ack(line, "JSON"):
                return True
            err = parse_err_line(line)
            if err is not None:
                raise C5PProtocolError(f"C5+JSON 0 failed: {err[0]} {err[1]}".strip())
        return False

    def hello(self, timeout: float = 1.5) -> C5PHello:
        """Send bare C5+HELLO and validate the locked 5-column TSV handshake."""
        self._write_cmd("C5+HELLO")
        deadline = self._monotonic() + timeout
        while self._monotonic() < deadline:
            line = self._read_line(deadline)
            if not line:
                continue
            parsed = parse_hello_line(line)
            if parsed is not None:
                return parsed
            err = parse_err_line(line)
            if err is not None:
                code, detail = err
                if code == "BUSY":
                    raise C5PBusyError(detail or "Companion busy")
                raise C5PProtocolError(f"C5+HELLO error: {code} {detail}".strip())
        raise C5PTimeoutError(f"Timed out waiting for C5+HELLO reply on {self.port}")

    def ident(self, timeout: float = 1.5) -> C5PIdent:
        """Send C5+IDENT and parse generalized key=value hardware/GNSS fields."""
        self._write_cmd("C5+IDENT")
        deadline = self._monotonic() + timeout
        while self._monotonic() < deadline:
            line = self._read_line(deadline)
            if not line:
                continue
            parsed = parse_ident_line(line)
            if parsed is not None:
                return parsed
            err = parse_err_line(line)
            if err is not None:
                code, detail = err
                if code == "BUSY":
                    raise C5PBusyError(detail or "Companion busy")
                raise C5PProtocolError(f"C5+IDENT error: {code} {detail}".strip())
        raise C5PTimeoutError(f"Timed out waiting for C5+IDENT reply on {self.port}")

    def scan(self, band: str = "ALL", timeout: float = 15.0) -> List[C5PAccessPoint]:
        """Run a one-shot C5+SCAN [ALL|2G|5G] and return parsed access points."""
        norm_band = (band or "ALL").strip().upper()
        if norm_band not in VALID_SCAN_BANDS:
            raise ValueError(f"Invalid C5+ scan band: {band!r} (expected ALL, 2G, or 5G)")
        self._write_cmd(f"C5+SCAN {norm_band}")
        deadline = self._monotonic() + timeout
        aps: List[C5PAccessPoint] = []
        while self._monotonic() < deadline:
            line = self._read_line(deadline)
            if not line:
                continue
            ap = parse_ap_line(line)
            if ap is not None:
                aps.append(ap)
                continue
            done_count = parse_done_line(line)
            if done_count is not None:
                return aps
            err = parse_err_line(line)
            if err is not None:
                code, detail = err
                if code == "BUSY":
                    raise C5PBusyError(detail or "Companion radio busy")
                raise C5PProtocolError(f"C5+SCAN error: {code} {detail}".strip())
        raise C5PTimeoutError(
            f"Timed out waiting for @DONE after {len(aps)} APs on {self.port}"
        )

    def stop(self, timeout: float = 0.8) -> bool:
        """Send C5+STOP to release any active scan lease."""
        self._write_cmd("C5+STOP")
        deadline = self._monotonic() + timeout
        while self._monotonic() < deadline:
            line = self._read_line(deadline)
            if not line:
                continue
            if parse_ok_ack(line, "STOP"):
                return True
        return False

    def quiet(self, timeout: float = 0.5) -> bool:
        """Send C5+QUIET to return shared UART TX to Hi-Z (silent if already Hi-Z)."""
        self._write_cmd("C5+QUIET")
        deadline = self._monotonic() + timeout
        while self._monotonic() < deadline:
            line = self._read_line(deadline)
            if not line:
                continue
            if parse_ok_ack(line, "QUIET"):
                return True
        return False

    def close(self, *, send_quiet: bool = True) -> None:
        """Release scan lease, request QUIET_HIZ, unlock flock, and close serial."""
        if self._closed:
            return
        ser = self._ser
        try:
            if ser is not None and send_quiet:
                try:
                    self.stop(timeout=0.3)
                except Exception:
                    pass
                try:
                    self.quiet(timeout=0.25)
                except Exception:
                    pass
        finally:
            self._closed = True
            _release_flock(self._lock_fd)
            self._lock_fd = None
            if ser is not None and self._owns_transport:
                try:
                    ser.close()
                except Exception:
                    pass
            self._ser = None


def detect(
    port: Optional[str] = None,
    *,
    baudrate: int = 115200,
    timeout: float = 1.0,
    serial_module: object = None,
    env: Optional[Dict[str, str]] = None,
    sync2w_pty: str = SYNC2W_PTY_PATH,
    list_ports_fn: Optional[Callable[[], Iterable[object]]] = None,
    glob_fn: Callable[[str], Sequence[str]] = glob.glob,
    exists_fn: Callable[[str], bool] = os.path.exists,
) -> Optional[Tuple[C5PClient, C5PHello, Optional[C5PIdent]]]:
    """Probe candidate ports for a C5+ v1.0 companion without resetting USB-CDC."""
    ports = candidate_ports(
        port=port,
        env=env,
        sync2w_pty=sync2w_pty,
        list_ports_fn=list_ports_fn,
        glob_fn=glob_fn,
        exists_fn=exists_fn,
    )
    for dev in ports:
        client = C5PClient(
            dev,
            baudrate=baudrate,
            timeout=timeout,
            serial_module=serial_module,
        )
        try:
            client.open()
        except Exception:
            continue
        hello_reply: Optional[C5PHello] = None
        for _attempt in range(2):
            try:
                client.ensure_tsv_mode(timeout=min(timeout, 0.5))
            except Exception:
                pass
            try:
                hello_reply = client.hello(timeout=timeout)
                break
            except C5PError:
                time.sleep(0.1)
            except Exception:
                break
        if hello_reply is not None:
            ident_reply: Optional[C5PIdent] = None
            try:
                ident_reply = client.ident(timeout=timeout)
            except Exception:
                ident_reply = None
            return client, hello_reply, ident_reply
        client.close(send_quiet=False)
    return None


CARDPUTER_DISPLAY = "CARDPUTER_320"
DEFAULT_DISPLAY = "ST7735_128"


def _default_gui_conf_paths() -> Tuple[str, ...]:
    return (
        os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "gui_conf.json")),
        "/root/Raspyjack/gui_conf.json",
    )


def detect_display_type(
    lcd: object = None,
    *,
    conf_paths: Optional[Sequence[str]] = None,
    fb_name_paths: Optional[Sequence[str]] = None,
) -> str:
    """Resolve RaspyJack display type consistently for LCD payloads and headless CLI/workers."""
    if lcd is not None:
        lcd_type = getattr(lcd, "display_type", None)
        if isinstance(lcd_type, str) and lcd_type.strip():
            return lcd_type.strip()

    dtype = DEFAULT_DISPLAY
    paths = _default_gui_conf_paths() if conf_paths is None else conf_paths
    for conf_path in paths:
        if not conf_path or not os.path.isfile(conf_path):
            continue
        try:
            with open(conf_path, "r", encoding="utf-8") as handle:
                cfg = json.load(handle)
            found = cfg.get("DISPLAY", {}).get("type", "") if isinstance(cfg, dict) else ""
            if isinstance(found, str) and found.strip():
                dtype = found.strip()
        except Exception:
            pass
        break

    if dtype != CARDPUTER_DISPLAY:
        fb_paths = (
            tuple(f"/sys/class/graphics/fb{i}/name" for i in range(4))
            if fb_name_paths is None
            else fb_name_paths
        )
        for fb_path in fb_paths:
            try:
                with open(fb_path, "r", encoding="ascii", errors="ignore") as handle:
                    fb_name = handle.read()
                if "st7789v_m5st" in fb_name or "panel-mipi-dbi" in fb_name:
                    return CARDPUTER_DISPLAY
            except OSError:
                continue
    return dtype


def _infer_transport_kind(port_path: str, *, explicit_port: Optional[str], sync2w_pty: str) -> str:
    if explicit_port is not None and str(explicit_port).strip():
        try:
            if os.path.realpath(port_path) == os.path.realpath(sync2w_pty):
                return "sync2w"
        except OSError:
            pass
        if port_path == sync2w_pty:
            return "sync2w"
        return "explicit"
    if port_path == sync2w_pty:
        return "sync2w"
    try:
        if sync2w_pty and os.path.exists(sync2w_pty) and os.path.realpath(port_path) == os.path.realpath(sync2w_pty):
            return "sync2w"
    except OSError:
        pass
    return "usb_cdc"


def _explicit_port_blocks_auto_bridge(
    port: Optional[str],
    env: Optional[Dict[str, str]],
    sync2w_pty: str,
) -> bool:
    """Return True when caller explicitly requested a non-SYNC-2W port."""
    env_map = os.environ if env is None else env
    forced = port if port is not None else env_map.get("RJ_C5P_PORT")
    if forced is None or not str(forced).strip():
        return False
    forced_str = str(forced).strip()
    if forced_str == sync2w_pty:
        return False
    try:
        if os.path.realpath(forced_str) == os.path.realpath(sync2w_pty):
            return False
    except OSError:
        pass
    return True


def _load_sync2w_lease_factory(scout_helper: object = None):
    """Runtime capability discovery for payloads._scout_helper.sync2w_bridge_lease.

    Keeps PR-A1 independently mergeable without a static import dependency on PR-A2.
    """
    mod = scout_helper
    if mod is None:
        try:
            mod = importlib.import_module("payloads._scout_helper")
        except Exception:
            return None
    factory = getattr(mod, "sync2w_bridge_lease", None)
    return factory if callable(factory) else None


def _derive_v1_capabilities(hello: C5PHello) -> FrozenSet[str]:
    caps = set()
    for band in hello.bands:
        if band == "2G":
            caps.add("SCAN_2G")
        elif band == "5G":
            caps.add("SCAN_5G")
    return frozenset(caps)


@dataclass
class C5PSession:
    """App-wide managed C5+ companion session (reusable by recon, wardriving, and surveys)."""

    client: C5PClient
    hello: C5PHello
    ident: Optional[C5PIdent]
    protocol_version: str = "1.0"
    capabilities: FrozenSet[str] = field(default_factory=frozenset)
    transport_kind: str = "usb_cdc"
    bridge_owned: bool = False
    bridge_detail: str = ""

    def scan_aps(self, band: str = "ALL", *, timeout: float = 12.0) -> List[C5PAccessPoint]:
        """Run one passive dual-band or single-band scan."""
        return self.client.scan(band=band, timeout=timeout)

    def iter_scans(
        self,
        *,
        band: str = "ALL",
        interval_s: float = 4.0,
        scan_timeout: float = 12.0,
        stop_event: object = None,
        monotonic_fn: Callable[[], float] = time.monotonic,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> Iterator[List[C5PAccessPoint]]:
        """Yield scan batches until *stop_event* is set (ready for background workers like wardriving)."""
        wait_fn = getattr(stop_event, "wait", None) if stop_event is not None else None
        is_set_fn = getattr(stop_event, "is_set", None) if stop_event is not None else None
        interval = max(0.0, float(interval_s))
        while True:
            if callable(is_set_fn) and is_set_fn():
                return
            started = monotonic_fn()
            yield self.scan_aps(band=band, timeout=scan_timeout)
            if callable(is_set_fn) and is_set_fn():
                return
            remaining = interval - (monotonic_fn() - started)
            if remaining > 0.0:
                if callable(wait_fn):
                    if wait_fn(remaining):
                        return
                else:
                    sleep_fn(remaining)


@contextlib.contextmanager
def open_c5p_session(
    port: Optional[str] = None,
    *,
    auto_bridge: bool = True,
    display_type: Optional[str] = None,
    lcd: object = None,
    baudrate: int = 115200,
    timeout: float = 1.0,
    bridge_timeout: float = 5.0,
    serial_module: object = None,
    env: Optional[Dict[str, str]] = None,
    sync2w_pty: str = SYNC2W_PTY_PATH,
    list_ports_fn: Optional[Callable[[], Iterable[object]]] = None,
    glob_fn: Callable[[str], Sequence[str]] = glob.glob,
    exists_fn: Callable[[str], bool] = os.path.exists,
    scout_helper: object = None,
    detect_fn: Optional[Callable[..., Optional[Tuple[C5PClient, C5PHello, Optional[C5PIdent]]]]] = None,
    on_status: Optional[Callable[[str], None]] = None,
) -> Iterator[C5PSession]:
    """Open a managed C5+ session with optional RAII SYNC-2W v4 bridge lifecycle.

    Strict LIFO teardown via ExitStack guarantees:
      1. client.close(send_quiet=True) ALWAYS runs while the bridge PTY is still alive.
      2. The SYNC-2W bridge is stopped AFTER client close, and ONLY if this session started it.
      3. Handshake failure after starting a bridge immediately rolls back the bridge (zero leaks).
    """
    prober = detect_fn if callable(detect_fn) else detect
    with contextlib.ExitStack() as stack:
        found = prober(
            port=port,
            baudrate=baudrate,
            timeout=timeout,
            serial_module=serial_module,
            env=env,
            sync2w_pty=sync2w_pty,
            list_ports_fn=list_ports_fn,
            glob_fn=glob_fn,
            exists_fn=exists_fn,
        )
        lease = None
        lease_pty = ""
        bridge_detail = ""

        if found is None and auto_bridge and not _explicit_port_blocks_auto_bridge(port, env, sync2w_pty):
            lease_factory = _load_sync2w_lease_factory(scout_helper)
            if callable(lease_factory):
                disp = display_type if display_type else detect_display_type(lcd=lcd)
                if callable(on_status) and disp == CARDPUTER_DISPLAY:
                    mod = scout_helper
                    if mod is None:
                        try:
                            mod = importlib.import_module("payloads._scout_helper")
                        except Exception:
                            mod = None
                    inspect_fn = getattr(mod, "inspect_sync2w", None) if mod is not None else None
                    should_announce = True
                    if callable(inspect_fn):
                        try:
                            should_announce = getattr(inspect_fn(disp, pty_path=sync2w_pty), "state", "") == "ready"
                        except Exception:
                            should_announce = False
                    if should_announce:
                        on_status("Starting SYNC-2W")
                lease = stack.enter_context(
                    lease_factory(disp, pty_path=sync2w_pty, timeout=bridge_timeout)
                )
                bridge_detail = str(getattr(lease, "detail", "") or "").strip()
                if getattr(lease, "active", False):
                    lease_pty = str(getattr(lease, "pty_path", "") or sync2w_pty)
                    found = prober(
                        port=lease_pty,
                        baudrate=baudrate,
                        timeout=timeout,
                        serial_module=serial_module,
                        env=env,
                        sync2w_pty=lease_pty,
                        list_ports_fn=list_ports_fn,
                        glob_fn=glob_fn,
                        exists_fn=exists_fn,
                    )
                    if found is None:
                        raise C5PError("SYNC-2W active but C5+ did not respond")

        if found is None:
            if bridge_detail and getattr(lease, "state", "") not in ("", "unsupported", "missing"):
                raise C5PError(bridge_detail.splitlines()[0])
            raise C5PError("No C5+ companion detected (connect USB-CDC or start SYNC-2W)")

        client, hello, ident = found
        # Register client teardown AFTER bridge lease so ExitStack unwinds strictly LIFO:
        # client.close(send_quiet=True) first -> lease.__exit__() second.
        stack.callback(client.close, send_quiet=True)

        transport = _infer_transport_kind(
            getattr(client, "port", ""),
            explicit_port=port if port is not None else (os.environ if env is None else env).get("RJ_C5P_PORT"),
            sync2w_pty=lease_pty or sync2w_pty,
        )
        yield C5PSession(
            client=client,
            hello=hello,
            ident=ident,
            protocol_version=hello.version or "1.0",
            capabilities=_derive_v1_capabilities(hello),
            transport_kind=transport,
            bridge_owned=bool(getattr(lease, "owned", False)),
            bridge_detail=bridge_detail,
        )
