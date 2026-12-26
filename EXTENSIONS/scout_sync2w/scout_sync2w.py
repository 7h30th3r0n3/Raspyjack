#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""SYNC-2W v4 POSIX PTY bridge (/run/ttySCOUT0) for Raspberry Pi / CardputerZero."""
from __future__ import annotations

import argparse, dataclasses, errno, fcntl, logging, math, mmap, os, pty
import select, signal, struct, subprocess, sys, termios, threading, time
from pathlib import Path
from typing import Callable, List, Optional, Sequence, Tuple

SYNC2W_PROTO_VER = 4
SYNC2W_UPLINK_MAGIC = 0xA5
SYNC2W_DOWNLINK_MAGIC = 0x5A
SYNC2W_EXIT_MAGIC_SEQ = 0x15
SYNC2W_FRAME_BYTES = 64
SYNC2W_UPLINK_WIRE_BYTES = 63
SYNC2W_MAX_TX_PAYLOAD = 56
SYNC2W_DOWNLINK_WIRE_BYTES = 63
SYNC2W_MAX_DL_PAYLOAD = 57
DL_TX_CHUNK_BYTES = 57
SYNC2W_UPLINK_CLOCKS = 505
SYNC2W_TOKEN_CLOCKS = 16
SYNC2W_GRANT_CLOCKS = 17
SYNC2W_DOWNLINK_CLOCKS = 504

FLAG_MORE_TX, FLAG_RX_FULL, FLAG_DL_ERR, FLAG_DL_DUP = 0x01, 0x02, 0x04, 0x08

TOK_ACK_NEXT = 0
TOK_NACK_RETRY = 1
TOK_REQ_DL_ACK = 2
TOK_REQ_DL_NACK = 3
TOK_EXIT_TO_UART = 4

WAIT_READY_US = 150_000
HIGH_RECHECK_NS = 2_000
RESYNC_WAIT_S = 0.280
MAX_CONSECUTIVE_BAD_FRAMES = 24
MAX_RX_FULL_WAITS = 250
BURST_MAX_FRAMES = 64

ENTER_SYNC2W_CMD, EXIT_SYNC2W_CMD = b"#SYNC2W,1*7F\n", b"#SYNC2W,0*7E\n"
GPIOMEM_MAP_BYTES = 4096
REG_GPFSEL0, REG_GPSET0, REG_GPCLR0, REG_GPLEV0 = 0, 0x1C // 4, 0x28 // 4, 0x34 // 4
REG_GPPUD, REG_GPPUDCLK0 = 0x94 // 4, 0x98 // 4
DEFAULT_CLK_PIN, DEFAULT_MISO_PIN, PROTECTED_RST_PIN = 7, 22, 23  # C-01: BCM23 ALWAYS INPUT
GNSS_UART_PINS = (14, 15)
CM0_MODEL_MARKER = "Raspberry Pi Compute Module 0"
DEFAULT_SPIDEV01_PATH = "/dev/spidev0.1"
EXT_5V_SETTLE_MS = 350
EXT_5V_SETTLE_S = EXT_5V_SETTLE_MS / 1000.0


def _build_crc16_table() -> Tuple[int, ...]:
    out: List[int] = []
    for byte in range(256):
        crc = byte << 8
        for _ in range(8):
            crc = (((crc << 1) ^ 0x1021) if (crc & 0x8000) else (crc << 1)) & 0xFFFF
        out.append(crc)
    return tuple(out)


_CRC16_TABLE = _build_crc16_table()


def crc16_ccitt(data: bytes | bytearray | memoryview) -> int:
    crc, tbl = 0xFFFF, _CRC16_TABLE
    for b in data:
        crc = ((crc << 8) & 0xFFFF) ^ tbl[((crc >> 8) ^ b) & 0xFF]
    return crc


def crc7_byte(b: int) -> int:
    crc = 0
    val = b & 0xFF
    for _ in range(8):
        crc = (crc << 1) & 0xFF
        if (val & 0x80) ^ (crc & 0x80):
            crc ^= 0x09
        val = (val << 1) & 0xFF
    return crc & 0x7F


def encode_token(op: int, seq_lo5: int) -> bytes:
    b0 = ((op & 0x07) << 5) | (seq_lo5 & 0x1F)
    b1 = ((crc7_byte(b0) << 1) | 0x01) & 0xFF
    return bytes((b0, b1))


def nmea_xor(body: bytes | str) -> int:
    x = 0
    for b in (body.encode("ascii") if isinstance(body, str) else body):
        x ^= b
    return x


def encode_downlink_frame(dl_seq: int, payload: bytes) -> bytes:
    if len(payload) > SYNC2W_MAX_DL_PAYLOAD:
        raise ValueError(f"downlink payload too large: {len(payload)} > {SYNC2W_MAX_DL_PAYLOAD}")
    seq = dl_seq & 0xFF
    pad_len = SYNC2W_MAX_DL_PAYLOAD - len(payload)
    body = bytes((SYNC2W_DOWNLINK_MAGIC, seq, len(payload))) + payload + (b"\x00" * pad_len)
    tail = (((~seq) & 0xFF) << 1 | 0x01) & 0xFF
    return body + struct.pack(">HB", crc16_ccitt(body), tail)


@dataclasses.dataclass
class UplinkFrame:
    magic: int
    version: int = 0
    flags: int = 0
    tx_seq: int = 0
    rx_ack_seq: int = 0
    payload: bytes = b""
    is_empty_fast: bool = False
    crc_ok: bool = False


def decode_uplink_frame(frame: bytes | bytearray | memoryview) -> UplinkFrame:
    if not frame or len(frame) < SYNC2W_UPLINK_WIRE_BYTES:
        return UplinkFrame(magic=(frame[0] if frame else 0), crc_ok=False)
    magic = frame[0]
    if magic != SYNC2W_UPLINK_MAGIC:
        return UplinkFrame(magic=magic, crc_ok=False)
    ver, flags = (frame[1] >> 4) & 0x0F, frame[1] & 0x0F
    tx_seq, rx_ack_seq, plen = frame[2], frame[3], frame[4]
    if ver != SYNC2W_PROTO_VER or plen > SYNC2W_MAX_TX_PAYLOAD:
        return UplinkFrame(magic, ver, flags, tx_seq, rx_ack_seq, crc_ok=False)
    ok = ((frame[61] << 8) | frame[62]) == crc16_ccitt(memoryview(frame)[:61])
    return UplinkFrame(magic, ver, flags, tx_seq, rx_ack_seq, bytes(frame[5 : 5 + plen]) if ok else b"", False, ok)


class GuardError(RuntimeError):
    pass


@dataclasses.dataclass
class GuardPaths:
    dev_dir: Path = Path("/dev")
    dt_root: Path = Path("/proc/device-tree")
    proc_modules: Path = Path("/proc/modules")
    rfu_driver_dir: Path = Path("/sys/bus/platform/drivers/rpi-fw-uart")
    ext_usb_gpio_fun: Path = Path("/sys/class/leds/ext_usb_gpio_fun/brightness")
    ext_5v_out: Path = Path("/sys/class/leds/ext_5v_out/brightness")
    dt_model: Optional[Path] = None
    proc_root: Path = Path("/proc")
    spidev01_path: Path = Path(DEFAULT_SPIDEV01_PATH)

    def resolved_dt_model(self) -> Path:
        return self.dt_model if self.dt_model is not None else (self.dt_root / "model")


@dataclasses.dataclass
class GuardReport:
    rfu_devices: List[str] = dataclasses.field(default_factory=list)
    rfu_dt_nodes: List[str] = dataclasses.field(default_factory=list)
    rfu_modules: List[str] = dataclasses.field(default_factory=list)
    rfu_bound_drivers: List[str] = dataclasses.field(default_factory=list)
    dt_model: str = ""
    is_cm0: bool = False
    spidev01_holders: List[str] = dataclasses.field(default_factory=list)
    spidev01_unreadable_pids: int = 0
    ext_usb_gpio_fun_present: bool = False
    ext_usb_gpio_fun_val: Optional[int] = None
    ext_5v_out_present: bool = False
    ext_5v_out_val: Optional[int] = None
    ext_5v_powered_on: bool = False
    warnings: List[str] = dataclasses.field(default_factory=list)

    @property
    def has_rfu_conflict(self) -> bool:
        return bool(self.rfu_devices or self.rfu_dt_nodes or self.rfu_modules or self.rfu_bound_drivers)

    @property
    def has_spidev01_conflict(self) -> bool:
        return bool(self.spidev01_holders)


def validate_pin_selection(clk_pin: int, miso_pin: int, allow_gnss_pins: bool = False) -> None:
    for name, pin in (("clk_pin", clk_pin), ("miso_pin", miso_pin)):
        if not (0 <= pin <= 27):
            raise GuardError(f"{name}={pin} out of range 0..27")
        if pin == PROTECTED_RST_PIN:
            raise GuardError(f"C-01 violation: {name}=BCM23 (EXT #3) is permanently INPUT-only")
        if not allow_gnss_pins and pin in GNSS_UART_PINS:
            raise GuardError(f"{name}=BCM{pin} collides with GNSS UART (/dev/serial0)")
    if clk_pin == miso_pin:
        raise GuardError(f"clk_pin and miso_pin must differ (BCM{clk_pin})")


def _read_dt_string(path: Path) -> str:
    try:
        return path.read_bytes().replace(b"\x00", b" ").decode("ascii", errors="ignore").strip().lower()
    except OSError:
        return ""


def _read_dt_model(path: Path) -> str:
    try:
        with open(path, "rb") as fp:
            raw = fp.read(256)
    except OSError:
        return ""
    head = raw.split(b"\x00", 1)[0]
    return head.decode("ascii", errors="ignore").strip()


def _is_cm0_model_str(model: str) -> bool:
    if not model:
        return False
    marker = CM0_MODEL_MARKER
    start = 0
    while True:
        idx = model.find(marker, start)
        if idx < 0:
            return False
        end = idx + len(marker)
        if end == len(model) or not ("0" <= model[end] <= "9"):
            return True
        start = idx + 1


def _parse_strict_sysfs_uint(path: Path) -> Optional[int]:
    try:
        with open(path, "rb") as fp:
            raw = fp.read(32)
    except OSError:
        return None
    if not raw or len(raw) >= 32 or b"\x00" in raw:
        return None
    stripped = raw.rstrip(b"\r\n")
    if not stripped or not all(48 <= b <= 57 for b in stripped):
        return None
    val = int(stripped)
    return val if val <= 0x7FFFFFFF else None


def _write_sysfs_existing(path: Path, payload: bytes) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_TRUNC)
    try:
        written = os.write(fd, payload)
        if written != len(payload):
            raise OSError(errno.EIO, f"short write to {path}")
    finally:
        os.close(fd)


def _spidev_target_matches(target: str, bases: Sequence[str]) -> bool:
    for base in bases:
        if not base:
            continue
        if target == base or target == f"{base} (deleted)":
            return True
    return False


def _scan_spidev01_holders(proc_root: Path, spidev_path: Path) -> Tuple[List[str], int]:
    holders: List[str] = []
    unreadable_pids = 0
    if not proc_root.is_dir():
        return holders, unreadable_pids
    raw_base = str(spidev_path)
    bases: List[str] = [raw_base]
    try:
        if os.path.lexists(spidev_path):
            resolved = os.path.realpath(raw_base)
            if resolved and resolved not in bases:
                bases.append(resolved)
    except OSError:
        pass
    try:
        entries = sorted(proc_root.iterdir(), key=lambda p: p.name)
    except OSError:
        return holders, unreadable_pids
    for proc_ent in entries:
        pid = proc_ent.name
        if not (pid.isascii() and pid.isdigit() and len(pid) <= 16):
            continue
        fd_dir = proc_ent / "fd"
        try:
            fd_names = sorted(os.listdir(fd_dir))
        except PermissionError:
            unreadable_pids += 1
            continue
        except OSError:
            continue
        for fd_name in fd_names:
            try:
                target = os.readlink(fd_dir / fd_name)
            except OSError:
                continue
            if _spidev_target_matches(target, bases):
                comm = "?"
                try:
                    with open(proc_ent / "comm", "rb") as fp:
                        raw_comm = fp.read(64).split(b"\x00", 1)[0].decode("ascii", errors="ignore").strip()
                    if raw_comm:
                        comm = "".join(ch if 32 <= ord(ch) <= 126 else "?" for ch in raw_comm)
                except OSError:
                    pass
                holders.append(f"pid={pid}({comm}):fd={fd_name}")
                break
        if len(holders) >= 16:
            break
    return holders, unreadable_pids


def scan_rfu_and_sysfs(paths: GuardPaths = GuardPaths()) -> GuardReport:
    rep = GuardReport()
    rep.dt_model = _read_dt_model(paths.resolved_dt_model())
    rep.is_cm0 = _is_cm0_model_str(rep.dt_model)
    rep.spidev01_holders, rep.spidev01_unreadable_pids = _scan_spidev01_holders(
        paths.proc_root, paths.spidev01_path
    )
    if rep.spidev01_unreadable_pids > 0:
        rep.warnings.append(
            f"spidev0.1 scan skipped {rep.spidev01_unreadable_pids} unreadable /proc/<pid>/fd dirs "
            "(run as root for full check)"
        )
    if paths.dev_dir.is_dir():
        rep.rfu_devices.extend(str(e) for e in sorted(paths.dev_dir.glob("ttyRFU*")))
    if paths.dt_root.is_dir():
        for root, _, files in os.walk(paths.dt_root):
            rp, rn = Path(root), Path(root).name.lower()
            matched = any(k in rn for k in ("rpi-fw-uart", "fw-uart", "fw_uart"))
            if not matched and "compatible" in files:
                c = _read_dt_string(rp / "compatible")
                matched = ("rpi-fw-uart" in c) or ("firmware-uart" in c)
            if matched:
                st = _read_dt_string(rp / "status") if (rp / "status").exists() else "okay"
                if "disabled" not in st:
                    rep.rfu_dt_nodes.append(f"{rp} (status={st or 'okay'})")
    if paths.proc_modules.is_file():
        try:
            for ln in paths.proc_modules.read_text(encoding="ascii", errors="ignore").splitlines():
                mod = ln.split(None, 1)[0] if (ln and not ln[0].isspace()) else ""
                if mod in ("rpi_fw_uart", "rpi-fw-uart"):
                    rep.rfu_modules.append(mod)
        except OSError:
            pass
    if paths.rfu_driver_dir.is_dir():
        for it in sorted(paths.rfu_driver_dir.iterdir()):
            if it.name not in ("bind", "unbind", "uevent", "module") and (it.is_symlink() or it.is_dir()):
                rep.rfu_bound_drivers.append(it.name)
    if os.path.lexists(paths.ext_usb_gpio_fun):
        rep.ext_usb_gpio_fun_present = True
        rep.ext_usb_gpio_fun_val = _parse_strict_sysfs_uint(paths.ext_usb_gpio_fun)
        if rep.ext_usb_gpio_fun_val is None:
            rep.warnings.append(f"unreadable or invalid {paths.ext_usb_gpio_fun}")
    if os.path.lexists(paths.ext_5v_out):
        rep.ext_5v_out_present = True
        rep.ext_5v_out_val = _parse_strict_sysfs_uint(paths.ext_5v_out)
        if rep.ext_5v_out_val is None:
            rep.warnings.append(f"unreadable or invalid {paths.ext_5v_out}")
        elif rep.ext_5v_out_val == 0:
            rep.warnings.append("ext_5v_out=0: top header 5V rail is OFF")
    return rep


def attempt_unload_rfu(
    report: GuardReport,
    paths: GuardPaths = GuardPaths(),
    run_cmd: Callable[[Sequence[str]], int] | None = None,
) -> List[str]:
    if run_cmd is None:
        def _run(cmd: Sequence[str]) -> int:
            try:
                return subprocess.run(cmd, check=False, capture_output=True, text=True, timeout=5).returncode
            except OSError:
                return 127
        run_cmd = _run
    actions: List[str] = []
    ub = paths.rfu_driver_dir / "unbind"
    if report.rfu_bound_drivers and ub.exists():
        for dev in report.rfu_bound_drivers:
            try:
                ub.write_text(dev + "\n", encoding="ascii")
                actions.append(f"unbound {dev}")
            except OSError as exc:
                actions.append(f"unbind {dev} failed: {exc}")
    for mod in report.rfu_modules:
        actions.append(f"rmmod {mod} rc={run_cmd(['rmmod', mod])}")
    return actions


def enforce_hardware_guards(
    clk_pin: int,
    miso_pin: int,
    unload_rfu: bool = False,
    enforce_ext_usb_zero: bool = False,
    allow_gnss_pins: bool = False,
    paths: GuardPaths = GuardPaths(),
    run_cmd: Callable[[Sequence[str]], int] | None = None,
    require_cm0: bool = False,
    power_on_ext_5v: bool = False,
    sleep_fn: Callable[[float], None] | None = None,
) -> GuardReport:
    validate_pin_selection(clk_pin, miso_pin, allow_gnss_pins=allow_gnss_pins)
    rep = scan_rfu_and_sysfs(paths)
    if require_cm0 and not rep.is_cm0:
        model_desc = rep.dt_model or "<missing>"
        raise GuardError(
            f"BLOCKED (--require-cm0): {paths.resolved_dt_model()}='{model_desc}' "
            f"does not contain '{CM0_MODEL_MARKER}'"
        )
    if rep.has_spidev01_conflict:
        raise GuardError(
            f"BLOCKED: {paths.spidev01_path} is open by {', '.join(rep.spidev01_holders)} "
            "(collides with BCM7/SPI0_CE1)"
        )
    if rep.has_rfu_conflict:
        if not unload_rfu:
            raise GuardError(
                f"BLOCKED: rpi-fw-uart (/dev/ttyRFU0) conflict (devices={rep.rfu_devices}, "
                f"dt={rep.rfu_dt_nodes}, modules={rep.rfu_modules}, drivers={rep.rfu_bound_drivers})."
            )
        acts = attempt_unload_rfu(rep, paths=paths, run_cmd=run_cmd)
        rep = scan_rfu_and_sysfs(paths)
        if rep.has_rfu_conflict:
            raise GuardError(f"BLOCKED: --unload-rfu ({'; '.join(acts or ['none'])}) did not clear rpi-fw-uart.")
        if rep.has_spidev01_conflict:
            raise GuardError(
                f"BLOCKED: {paths.spidev01_path} is open by {', '.join(rep.spidev01_holders)} "
                "(collides with BCM7/SPI0_CE1)"
            )
    if rep.ext_usb_gpio_fun_present and rep.ext_usb_gpio_fun_val != 0:
        if enforce_ext_usb_zero:
            try:
                _write_sysfs_existing(paths.ext_usb_gpio_fun, b"0\n")
            except OSError as exc:
                raise GuardError(f"BLOCKED: failed to force {paths.ext_usb_gpio_fun}=0: {exc}") from exc
            rep.ext_usb_gpio_fun_val = _parse_strict_sysfs_uint(paths.ext_usb_gpio_fun)
        if rep.ext_usb_gpio_fun_val != 0:
            vdesc = "unreadable/invalid" if rep.ext_usb_gpio_fun_val is None else str(rep.ext_usb_gpio_fun_val)
            raise GuardError(f"BLOCKED (C-01): {paths.ext_usb_gpio_fun}={vdesc} (must be verified 0)")
    if power_on_ext_5v:
        # Note: ONLY transitions 0->1 (+350ms settle). Exit paths NEVER write 0 to protect shared GNSS.
        if not rep.ext_5v_out_present:
            raise GuardError(f"BLOCKED (--power-on-ext-5v): {paths.ext_5v_out} not found")
        if rep.ext_5v_out_val is None:
            raise GuardError(f"BLOCKED (--power-on-ext-5v): {paths.ext_5v_out} unreadable/invalid")
        if rep.ext_5v_out_val == 0:
            try:
                _write_sysfs_existing(paths.ext_5v_out, b"1\n")
            except OSError as exc:
                raise GuardError(f"BLOCKED (--power-on-ext-5v): failed to write 1 to {paths.ext_5v_out}: {exc}") from exc
            new_val = _parse_strict_sysfs_uint(paths.ext_5v_out)
            if new_val is None or new_val < 1:
                vdesc = "unreadable/invalid" if new_val is None else str(new_val)
                raise GuardError(f"BLOCKED (--power-on-ext-5v): {paths.ext_5v_out} readback={vdesc} (expected >=1)")
            rep.ext_5v_out_val = new_val
            rep.ext_5v_powered_on = True
            rep.warnings = [w for w in rep.warnings if not w.startswith("ext_5v_out=0:")]
            (sleep_fn or time.sleep)(EXT_5V_SETTLE_S)
    return rep


class GpioTransport:
    def setup_pins(self) -> None: raise NotImplementedError
    def release_pins(self) -> None: raise NotImplementedError
    def set_clk(self, high: bool) -> None: raise NotImplementedError
    def read_miso(self) -> int: raise NotImplementedError
    def set_sdio_mode(self, output: bool, val: int = 0) -> None: raise NotImplementedError
    def read_pin_fsel(self, pin: int) -> int: raise NotImplementedError
    def now_ns(self) -> int: return time.monotonic_ns()
    def sleep_s(self, seconds: float) -> None: time.sleep(seconds)

    def busy_wait_until_ns(self, target_ns: int) -> int:
        now = self.now_ns()
        while now < target_ns:
            now = self.now_ns()
        return now

    def wait_sdio_level(self, target: int, timeout_us: int = WAIT_READY_US) -> bool:
        self.set_sdio_mode(False)
        t0 = self.now_ns()
        spin_lim = t0 + 1_500_000
        deadline = t0 + timeout_us * 1000
        while True:
            if self.read_miso() == target:
                if target == 1:
                    self.busy_wait_until_ns(self.now_ns() + HIGH_RECHECK_NS)
                    if self.read_miso() != 1:
                        continue
                return True
            now = self.now_ns()
            if now >= deadline:
                return False
            if now >= spin_lim:
                self.sleep_s(0.00015)

    def clock_rx_bits(self, nbits: int) -> bytearray:
        self.set_sdio_mode(False)
        full_bytes = nbits // 8
        out = bytearray(full_bytes)
        for b in range(nbits):
            self.set_clk(True)
            bit = self.read_miso()
            self.set_clk(False)
            if b < full_bytes * 8 and bit:
                out[b >> 3] |= 0x80 >> (b & 7)
        return out

    def clock_tx_bits_pretristate(self, data: bytes | bytearray, nbits: int) -> None:
        first_b = 1 if (data[0] & 0x80) else 0
        self.set_sdio_mode(True, first_b)
        for b in range(nbits):
            bit_val = 1 if (data[b >> 3] & (0x80 >> (b & 7))) else 0
            self.set_sdio_mode(True, bit_val)
            self.set_clk(True)
            if b == nbits - 1:
                self.set_sdio_mode(False)
            self.set_clk(False)

    def bitbang_uart_tx(self, data: bytes, baud: int = 115200) -> bool:
        self.set_sdio_mode(False)
        bit_ns = round(1_000_000_000 / baud)
        max_jit = bit_ns // 2
        self.set_clk(True)
        self.busy_wait_until_ns(self.now_ns() + 2_000_000)
        for byte in data:
            t_next = self.now_ns() + bit_ns
            self.set_clk(False)
            if (self.busy_wait_until_ns(t_next) - t_next) > max_jit:
                self.set_clk(True); return False
            for b in range(8):
                self.set_clk(bool((byte >> b) & 1))
                t_next += bit_ns
                if (self.busy_wait_until_ns(t_next) - t_next) > max_jit:
                    self.set_clk(True); return False
            self.set_clk(True)
            t_next += 3 * bit_ns
            self.busy_wait_until_ns(t_next)
        return True


class GpioMemTransport(GpioTransport):
    def __init__(
        self,
        clk_pin: int = DEFAULT_CLK_PIN,
        miso_pin: int = DEFAULT_MISO_PIN,
        gpiomem_path: str = "/dev/gpiomem",
        clk_half_nops: int = 1,
    ) -> None:
        if not (0 <= clk_pin <= 27 and 0 <= miso_pin <= 27):
            raise GuardError(f"GpioMemTransport pin out of range 0..27 (clk={clk_pin}, miso={miso_pin})")
        validate_pin_selection(clk_pin, miso_pin, allow_gnss_pins=True)
        self.clk_pin, self.miso_pin, self.gpiomem_path = clk_pin, miso_pin, gpiomem_path
        self.clk_half_nops = max(1, int(clk_half_nops))
        self.clk_mask, self.miso_mask = 1 << clk_pin, 1 << miso_pin
        self._fd: Optional[int] = None
        self._mm: Optional[mmap.mmap] = None
        self._regs: Optional[memoryview] = None
        self.bcm23_was_corrected: bool = False

    def open(self) -> None:
        if self._regs is not None:
            return
        fd = os.open(self.gpiomem_path, os.O_RDWR | getattr(os, "O_SYNC", 0))
        try:
            mm = mmap.mmap(fd, GPIOMEM_MAP_BYTES, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE, 0)
            regs = memoryview(mm).cast("I")
        except Exception:
            os.close(fd); raise
        self._fd, self._mm, self._regs = fd, mm, regs

    def close(self) -> None:
        if self._regs is not None: self._regs.release(); self._regs = None
        if self._mm is not None: self._mm.close(); self._mm = None
        if self._fd is not None: os.close(self._fd); self._fd = None

    def _set_fsel(self, pin: int, mode: int) -> None:
        assert self._regs is not None
        r, s = REG_GPFSEL0 + (pin // 10), (pin % 10) * 3
        self._regs[r] = (self._regs[r] & ~(0b111 << s)) | ((mode & 0b111) << s)

    def read_pin_fsel(self, pin: int) -> int:
        assert self._regs is not None
        return (self._regs[REG_GPFSEL0 + (pin // 10)] >> ((pin % 10) * 3)) & 0b111

    def _bcm2837_set_pull(self, pin: int, pud_mode: int) -> None:
        assert self._regs is not None
        regs = self._regs
        regs[REG_GPPUD] = pud_mode; _ = regs[REG_GPLEV0]
        self.busy_wait_until_ns(self.now_ns() + 5_000)
        regs[REG_GPPUDCLK0] = 1 << pin; _ = regs[REG_GPLEV0]
        self.busy_wait_until_ns(self.now_ns() + 5_000)
        regs[REG_GPPUD] = 0; regs[REG_GPPUDCLK0] = 0; _ = regs[REG_GPLEV0]

    def setup_pins(self) -> None:
        self.open()
        assert self._regs is not None
        # C-01 hard guard: BCM23 (EXT #3) MUST stay INPUT (0b000) and is NEVER driven
        if self.read_pin_fsel(PROTECTED_RST_PIN) != 0:
            self._set_fsel(PROTECTED_RST_PIN, 0)
            self.bcm23_was_corrected = True
        self._set_fsel(self.miso_pin, 0)
        self._bcm2837_set_pull(self.miso_pin, 2)  # Enable internal pull-up on BCM22 (SDIO)
        self._regs[REG_GPSET0] = self.clk_mask
        self._set_fsel(self.clk_pin, 1)
        _ = self._regs[REG_GPLEV0]

    def release_pins(self) -> None:
        if self._regs is not None:
            self._set_fsel(self.miso_pin, 0)
            self._set_fsel(self.clk_pin, 0)
            if self.read_pin_fsel(PROTECTED_RST_PIN) != 0:
                self._set_fsel(PROTECTED_RST_PIN, 0)
            _ = self._regs[REG_GPLEV0]
        self.close()

    def set_clk(self, high: bool) -> None:
        assert self._regs is not None
        self._regs[REG_GPSET0 if high else REG_GPCLR0] = self.clk_mask
        _ = self._regs[REG_GPLEV0]

    def set_sdio_mode(self, output: bool, val: int = 0) -> None:
        assert self._regs is not None
        if output:
            self._regs[REG_GPSET0 if val else REG_GPCLR0] = self.miso_mask
            self._set_fsel(self.miso_pin, 1)
        else:
            self._set_fsel(self.miso_pin, 0)
        _ = self._regs[REG_GPLEV0]

    def read_miso(self) -> int:
        assert self._regs is not None
        return 1 if (self._regs[REG_GPLEV0] & self.miso_mask) else 0

    def clock_rx_bits(self, nbits: int) -> bytearray:
        regs = self._regs
        assert regs is not None
        self._set_fsel(self.miso_pin, 0); _ = regs[REG_GPLEV0]
        clk, miso, nops = self.clk_mask, self.miso_mask, self.clk_half_nops
        s_idx, c_idx, l_idx = REG_GPSET0, REG_GPCLR0, REG_GPLEV0
        full_bytes = nbits // 8
        out = bytearray(full_bytes)
        if nops == 1:
            for bi in range(full_bytes):
                v = 0
                for weight in (128, 64, 32, 16, 8, 4, 2, 1):
                    regs[s_idx] = clk
                    _ = regs[l_idx]
                    if regs[l_idx] & miso:
                        v |= weight
                    regs[c_idx] = clk
                    _ = regs[l_idx]
                out[bi] = v
            for _ in range(nbits - full_bytes * 8):
                regs[s_idx] = clk; _ = regs[l_idx]
                regs[c_idx] = clk; _ = regs[l_idx]
            return out
        for bi in range(full_bytes):
            v = 0
            for weight in (128, 64, 32, 16, 8, 4, 2, 1):
                regs[s_idx] = clk
                for _ in range(nops):
                    _ = regs[l_idx]
                if regs[l_idx] & miso:
                    v |= weight
                regs[c_idx] = clk
                for _ in range(nops):
                    _ = regs[l_idx]
            out[bi] = v
        rem = nbits - full_bytes * 8
        for _ in range(rem):
            regs[s_idx] = clk
            for _ in range(nops):
                _ = regs[l_idx]
            _ = regs[l_idx]
            regs[c_idx] = clk
            for _ in range(nops):
                _ = regs[l_idx]
        return out

    def clock_tx_bits_pretristate(self, data: bytes | bytearray, nbits: int) -> None:
        regs = self._regs
        assert regs is not None
        clk, miso, nops = self.clk_mask, self.miso_mask, self.clk_half_nops
        s_idx, c_idx, l_idx = REG_GPSET0, REG_GPCLR0, REG_GPLEV0
        regs[s_idx if (data[0] & 0x80) else c_idx] = miso
        self._set_fsel(self.miso_pin, 1); _ = regs[l_idx]
        last_b = nbits - 1
        for b in range(nbits):
            regs[s_idx if (data[b >> 3] & (0x80 >> (b & 7))) else c_idx] = miso
            regs[s_idx] = clk
            for _ in range(nops):
                _ = regs[l_idx]
            if b == last_b:
                self._set_fsel(self.miso_pin, 0); _ = regs[l_idx]
            regs[c_idx] = clk
            for _ in range(nops):
                _ = regs[l_idx]

    def bitbang_uart_tx(self, data: bytes, baud: int = 115200) -> bool:
        regs = self._regs
        assert regs is not None
        self._set_fsel(self.miso_pin, 0); _ = regs[REG_GPLEV0]
        clk, now_ns, bit_ns = self.clk_mask, time.monotonic_ns, round(1_000_000_000 / baud)
        regs[REG_GPSET0] = clk; _ = regs[REG_GPLEV0]
        t_idle = now_ns() + 2_000_000
        while now_ns() < t_idle:
            pass
        for byte in data:
            t_next = now_ns() + bit_ns
            regs[REG_GPCLR0] = clk; _ = regs[REG_GPLEV0]
            now = now_ns()
            while now < t_next:
                now = now_ns()
            if (now - t_next) > bit_ns:
                regs[REG_GPSET0] = clk; _ = regs[REG_GPLEV0]; return False
            for b in (0, 1, 2, 3, 4, 5, 6, 7):
                regs[REG_GPSET0 if ((byte >> b) & 1) else REG_GPCLR0] = clk
                _ = regs[REG_GPLEV0]
                t_next += bit_ns
                now = now_ns()
                while now < t_next:
                    now = now_ns()
                if (now - t_next) > bit_ns:
                    regs[REG_GPSET0] = clk; _ = regs[REG_GPLEV0]; return False
            regs[REG_GPSET0] = clk; _ = regs[REG_GPLEV0]
            t_next += 3 * bit_ns
            while now_ns() < t_next:
                pass
        return True


@dataclasses.dataclass
class LinkStats:
    rx_bytes: int = 0
    tx_bytes: int = 0
    uplink_data_frames: int = 0
    uplink_ack_frames: int = 0
    uplink_empty_fast: int = 0
    uplink_crc_retries: int = 0
    uplink_dup_frames: int = 0
    downlink_frames_ok: int = 0
    downlink_restarts: int = 0
    downlink_retries: int = 0
    preempt_recoveries: int = 0
    handshakes: int = 0
    uni_rx_bytes: int = 0
    uni_rx_ns: int = 0

    @property
    def uni_kbps(self) -> float:
        return ((self.uni_rx_bytes / (self.uni_rx_ns / 1e9)) / 1024.0) if self.uni_rx_ns > 0 else 0.0


class Sync2wHostEngine:
    def __init__(
        self,
        transport: GpioTransport,
        max_handshake_attempts: int = 8,
        handshake_settle_s: float = 0.030,
    ) -> None:
        self.io = transport
        self.max_handshake_attempts = max_handshake_attempts
        self.handshake_settle_s = handshake_settle_s
        self.stats = LinkStats()
        self._next_dl_seq = self._last_tx_seq = self._last_flags = self._consecutive_bad_frames = 0
        self._has_last_tx_seq = self._last_frame_ok = self.last_chunk_saw_peer = self._connected = False
        self._last_rx_ack_seq: Optional[int] = None

    def _reset_session_seq(self) -> None:
        self._next_dl_seq = self._last_tx_seq = self._last_flags = self._consecutive_bad_frames = 0
        self._has_last_tx_seq = False
        self._last_rx_ack_seq = None

    def _note_bad_uplink_frame(self) -> None:
        self._consecutive_bad_frames += 1
        if self._connected and self._consecutive_bad_frames >= MAX_CONSECUTIVE_BAD_FRAMES:
            self._connected = False
            self._consecutive_bad_frames = 0

    def _wait_resync_idle(self) -> None:
        self.io.set_sdio_mode(False)
        self.io.set_clk(False)
        self.stats.preempt_recoveries += 1
        self.io.sleep_s(RESYNC_WAIT_S)

    def _run_cycle(
        self,
        *,
        has_dl: bool = False,
        dl_seq: int = 0,
        dl_payload: bytes = b"",
        is_exit: bool = False,
    ) -> Tuple[bytes, bool, Optional[UplinkFrame], bool, bool]:
        if not self.io.wait_sdio_level(0, WAIT_READY_US):
            self._note_bad_uplink_frame()
            return b"", False, None, False, False

        raw = self.io.clock_rx_bits(SYNC2W_UPLINK_CLOCKS)
        frame = decode_uplink_frame(raw)
        out_bytes = b""
        more_tx = False
        if frame.crc_ok:
            self._consecutive_bad_frames = 0
            self._last_rx_ack_seq, self._last_flags, self._last_frame_ok = frame.rx_ack_seq, frame.flags, True
            more_tx = bool(frame.flags & FLAG_MORE_TX)
            if frame.payload:
                if self._has_last_tx_seq and frame.tx_seq == self._last_tx_seq:
                    self.stats.uplink_dup_frames += 1
                else:
                    self._has_last_tx_seq, self._last_tx_seq = True, frame.tx_seq
                    out_bytes = frame.payload
                    self.stats.uplink_data_frames += 1
                    self.stats.rx_bytes += len(out_bytes)
            else:
                self.stats.uplink_empty_fast += 1
                self.stats.uplink_ack_frames += 1
        else:
            if self._connected:
                self.stats.uplink_crc_retries += 1
            self._note_bad_uplink_frame()

        if not self.io.wait_sdio_level(1, WAIT_READY_US):
            self._wait_resync_idle()
            return out_bytes, more_tx, frame, False, False

        if is_exit:
            tok = encode_token(TOK_EXIT_TO_UART, SYNC2W_EXIT_MAGIC_SEQ)
        elif has_dl:
            tok = encode_token(TOK_REQ_DL_ACK if frame.crc_ok else TOK_REQ_DL_NACK, frame.tx_seq & 0x1F if frame.crc_ok else 0)
        else:
            tok = encode_token(TOK_ACK_NEXT if frame.crc_ok else TOK_NACK_RETRY, frame.tx_seq & 0x1F if frame.crc_ok else 0)
        self.io.clock_tx_bits_pretristate(tok, SYNC2W_TOKEN_CLOCKS)

        if is_exit or not has_dl:
            return out_bytes, more_tx, frame, False, False

        if not self.io.wait_sdio_level(0, WAIT_READY_US):
            self._wait_resync_idle()
            return out_bytes, more_tx, frame, False, False
        grant = self.io.clock_rx_bits(SYNC2W_GRANT_CLOCKS)
        if (grant[0] & 0xC0) != 0x40 or grant[1] != ((~grant[0]) & 0xFF):
            self.stats.downlink_retries += 1
            self._wait_resync_idle()
            return out_bytes, more_tx, frame, False, False
        if (grant[0] & 0x20) == 0:
            return out_bytes, more_tx, frame, False, True

        if not self.io.wait_sdio_level(1, WAIT_READY_US):
            self._wait_resync_idle()
            return out_bytes, more_tx, frame, False, False
        dl_wire = encode_downlink_frame(dl_seq, dl_payload)
        self.io.clock_tx_bits_pretristate(dl_wire, SYNC2W_DOWNLINK_CLOCKS)
        return out_bytes, more_tx, frame, True, False

    def send_exit_to_uart(self) -> None:
        self.io.set_sdio_mode(False)
        self.io.set_clk(False)
        if self.io.wait_sdio_level(0, 5_000):
            self._run_cycle(is_exit=True)
        self.io.set_clk(True)
        self._connected = False

    def handshake(self, reset_first: bool = True) -> bool:
        if reset_first:
            if self.io.read_miso() != 0:
                self.io.set_clk(False)
                self.io.sleep_s(RESYNC_WAIT_S)
            self.send_exit_to_uart()
            self.io.sleep_s(self.handshake_settle_s)
        for _ in range(self.max_handshake_attempts):
            self._reset_session_seq()
            tx_ok = any(
                self.io.bitbang_uart_tx(b"\n" + ENTER_SYNC2W_CMD, baud=115200) or (self.io.sleep_s(0.005) and False)
                for _ in range(5)
            )
            if not tx_ok:
                self.io.sleep_s(0.01); continue
            self.io.sleep_s(0.010)
            self.io.set_clk(False)
            self.io.sleep_s(0.005)
            if self.send_downlink_chunk(b"", max_retries=2):
                self._connected = True
                self._consecutive_bad_frames = 0
                self.stats.handshakes += 1
                return True
            self.send_exit_to_uart()
            self.io.sleep_s(self.handshake_settle_s)
        return False

    def poll_uplink(self) -> Tuple[bytes, bool, Optional[UplinkFrame]]:
        out_b, more_tx, frame, _, _ = self._run_cycle(has_dl=False)
        return out_b, more_tx, frame

    def send_downlink_chunk(
        self,
        payload: bytes,
        on_uplink: Optional[Callable[[bytes], None]] = None,
        max_retries: int = 8,
    ) -> bool:
        if len(payload) > SYNC2W_MAX_DL_PAYLOAD:
            raise ValueError(f"chunk exceeds {SYNC2W_MAX_DL_PAYLOAD} bytes")
        dl_seq = self._next_dl_seq
        self.last_chunk_saw_peer = False
        err_attempt, rx_full_waits = 0, 0

        while err_attempt < max_retries:
            rx1, _, f1, dl_sent, dl_rx_full = self._run_cycle(has_dl=True, dl_seq=dl_seq, dl_payload=payload)
            if rx1 and on_uplink is not None:
                on_uplink(rx1)
            if f1 is not None and f1.crc_ok:
                self.last_chunk_saw_peer = True
            if dl_rx_full:
                if rx_full_waits < MAX_RX_FULL_WAITS:
                    rx_full_waits += 1
                    self.io.sleep_s(0.004)
                    continue
                return False
            if not dl_sent:
                err_attempt += 1
                self.stats.downlink_retries += 1
                continue

            rx2, _, f2 = self.poll_uplink()
            if rx2 and on_uplink is not None:
                on_uplink(rx2)
            if f2 is not None and f2.crc_ok:
                self.last_chunk_saw_peer = True
                if f2.rx_ack_seq == dl_seq and not (f2.flags & FLAG_DL_ERR):
                    self._next_dl_seq = (dl_seq + 1) & 0xFF
                    self.stats.downlink_frames_ok += 1
                    self.stats.tx_bytes += len(payload)
                    return True
                if (f2.flags & FLAG_RX_FULL) and not (f2.flags & FLAG_DL_ERR) and rx_full_waits < MAX_RX_FULL_WAITS:
                    rx_full_waits += 1
                    self.io.sleep_s(0.004)
                    continue
            err_attempt += 1
            self.stats.downlink_retries += 1
        return False

    def send_downlink_progress(
        self, data: bytes, on_uplink: Optional[Callable[[bytes], None]] = None
    ) -> Tuple[int, bool]:
        off, total = 0, len(data)
        while off < total:
            chunk = data[off : off + DL_TX_CHUNK_BYTES]
            if not self.send_downlink_chunk(chunk, on_uplink=on_uplink):
                return off, self.last_chunk_saw_peer
            off += len(chunk)
        return off, True

    def send_downlink_bytes(self, data: bytes, on_uplink: Optional[Callable[[bytes], None]] = None) -> bool:
        sent, _ = self.send_downlink_progress(data, on_uplink=on_uplink)
        return sent == len(data)


def _configure_raw_pty(fd: int) -> None:
    attrs = termios.tcgetattr(fd)
    attrs[0] = attrs[1] = attrs[3] = 0
    attrs[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
    attrs[6][termios.VMIN] = attrs[6][termios.VTIME] = 0
    termios.tcsetattr(fd, termios.TCSANOW, attrs)


def _atomic_symlink(target: str, link_path: Path) -> None:
    link_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_link = link_path.parent / f".{link_path.name}.tmp.{os.getpid()}"
    try:
        tmp_link.unlink()
    except FileNotFoundError:
        pass
    os.symlink(target, tmp_link)
    os.replace(tmp_link, link_path)


class ScoutSync2wBridge:
    def __init__(
        self,
        engine: Sync2wHostEngine,
        pty_symlink: Path = Path("/run/ttySCOUT0"),
        idle_sleep_s: float = 0.002,
        stats_interval_s: float = 0.0,
        logger: Optional[logging.Logger] = None,
    ) -> None:
        self.engine, self.pty_symlink = engine, pty_symlink
        self.idle_sleep_s, self.stats_interval_s = idle_sleep_s, stats_interval_s
        self.log = logger or logging.getLogger("scout_sync2w")
        self._master_fd: Optional[int] = None
        self._slave_keepalive_fd: Optional[int] = None
        self._slave_path: Optional[str] = None
        self._stop_event = threading.Event()
        self._rx_queue, self._rx_queue_cap = bytearray(), 65536
        self._tx_pending, self._tx_pending_cap = bytearray(), 16384
        self.pty_rx_dropped: int = 0

    @property
    def slave_path(self) -> Optional[str]:
        return self._slave_path

    def open_pty(self) -> str:
        master_fd, slave_fd = pty.openpty()
        try:
            slave_name = self._resolve_slave_name(master_fd, slave_fd)
            _configure_raw_pty(slave_fd)
            _configure_raw_pty(master_fd)
            fcntl.fcntl(master_fd, fcntl.F_SETFL, fcntl.fcntl(master_fd, fcntl.F_GETFL) | os.O_NONBLOCK)
            try:
                os.chmod(slave_name, 0o660)
            except OSError:
                pass
            _atomic_symlink(slave_name, self.pty_symlink)
        except Exception:
            try:
                os.close(slave_fd)
            finally:
                os.close(master_fd)
            raise
        self._master_fd, self._slave_keepalive_fd, self._slave_path = master_fd, slave_fd, slave_name
        return slave_name

    @staticmethod
    def _resolve_slave_name(master_fd: int, slave_fd: int) -> str:
        try:
            return os.ttyname(slave_fd)
        except OSError:
            pass
        proc_fd = Path(f"/proc/self/fd/{slave_fd}")
        if proc_fd.is_symlink():
            return os.readlink(proc_fd)
        if sys.platform == "darwin":
            buf = bytearray(128)
            fcntl.ioctl(master_fd, 0x40807453, buf)
            return buf.split(b"\x00", 1)[0].decode("utf-8")
        raise OSError(errno.ENOTTY, "unable to resolve PTY slave device path")

    def close_pty(self) -> None:
        if self.pty_symlink.is_symlink():
            try:
                if os.readlink(self.pty_symlink) == self._slave_path:
                    self.pty_symlink.unlink()
            except OSError:
                pass
        for attr in ("_slave_keepalive_fd", "_master_fd"):
            fd = getattr(self, attr)
            if fd is not None:
                try:
                    os.close(fd)
                finally:
                    setattr(self, attr, None)

    def stop(self) -> None:
        self._stop_event.set()

    def _enqueue_pty_rx(self, data: bytes) -> None:
        if not data:
            return
        space = self._rx_queue_cap - len(self._rx_queue)
        if len(data) > space:
            drop = len(data) - space
            del self._rx_queue[:drop]
            self.pty_rx_dropped += drop
        self._rx_queue.extend(data)

    def _flush_pty_rx(self) -> None:
        if self._master_fd is None or not self._rx_queue:
            return
        try:
            n = os.write(self._master_fd, bytes(self._rx_queue[:4096]))
            if n > 0:
                del self._rx_queue[:n]
        except OSError as exc:
            if exc.errno not in (errno.EAGAIN, errno.EWOULDBLOCK, errno.EIO):
                raise

    def _read_pty_tx(self, max_bytes: int = 256) -> bytes:
        if self._master_fd is None or max_bytes <= 0:
            return b""
        try:
            r, _, _ = select.select([self._master_fd], [], [], 0.0)
            return os.read(self._master_fd, max_bytes) if r else b""
        except OSError as exc:
            if exc.errno in (errno.EAGAIN, errno.EWOULDBLOCK, errno.EIO):
                return b""
            raise

    def step_once(self) -> bool:
        active = False
        self._flush_pty_rx()
        if not self.engine._connected:
            if not self.engine.handshake(reset_first=True):
                self.engine.io.sleep_s(0.05)
                return False

        tx_room = min(256, self._tx_pending_cap - len(self._tx_pending))
        if tx_room > 0:
            inc = self._read_pty_tx(max_bytes=tx_room)
            if inc:
                self._tx_pending.extend(inc)

        if self._tx_pending:
            active = True
            batch = bytes(self._tx_pending[:256])
            sent, saw_peer = self.engine.send_downlink_progress(batch, on_uplink=self._enqueue_pty_rx)
            if sent > 0:
                del self._tx_pending[:sent]
            self._flush_pty_rx()
            if sent < len(batch) and not saw_peer:
                self.engine._connected = False
                if not self.engine.handshake(reset_first=True):
                    return False
                rem = bytes(self._tx_pending[:256])
                sent2, saw_peer2 = self.engine.send_downlink_progress(rem, on_uplink=self._enqueue_pty_rx)
                if sent2 > 0:
                    del self._tx_pending[:sent2]
                self._flush_pty_rx()
                if sent2 < len(rem) and not saw_peer2:
                    self.engine._connected = False
                    return False

        burst_t0_ns = burst_t1_ns = burst_frames = burst_bytes = 0
        for _ in range(BURST_MAX_FRAMES):
            t_pre = self.engine.io.now_ns()
            rx_chunk, more, _ = self.engine.poll_uplink()
            if rx_chunk:
                active = True
                if burst_frames == 0:
                    burst_t0_ns = t_pre
                burst_frames += 1
                burst_bytes += len(rx_chunk)
                burst_t1_ns = self.engine.io.now_ns()
                self._enqueue_pty_rx(rx_chunk)
                self._flush_pty_rx()
            if not more or not self.engine._connected or self._stop_event.is_set():
                break
        if burst_frames >= 6 and burst_bytes >= 300 and burst_t1_ns > burst_t0_ns:
            self.engine.stats.uni_rx_bytes += burst_bytes
            self.engine.stats.uni_rx_ns += burst_t1_ns - burst_t0_ns
        return active

    def _log_stats(self, last_rx_bytes: int, dt: float) -> None:
        st = self.engine.stats
        rate = max(0.0, (st.rx_bytes - last_rx_bytes) / max(0.001, dt))
        self.log.info(
            "stats rx=%dB (%.1f B/s) tx=%dB frames=%d empty=%d "
            "crc_retry=%d dl_ok=%d dl_rst=%d preempt=%d handshakes=%d pty_drop=%d uni_kbps=%.2f",
            st.rx_bytes, rate, st.tx_bytes, st.uplink_data_frames, st.uplink_empty_fast,
            st.uplink_crc_retries, st.downlink_frames_ok, st.downlink_restarts,
            st.preempt_recoveries, st.handshakes, self.pty_rx_dropped, st.uni_kbps,
        )

    def run(self, ready_event: Optional[threading.Event] = None) -> int:
        self.engine.io.setup_pins()
        try:
            if not self.engine.handshake(reset_first=True):
                self.log.error("SYNC-2W handshake with ESP32-C5 failed")
                return 2
            slave_name = self.open_pty()
            self.log.info("SYNC-2W bridge ready: %s -> %s (backend=python-mmap v4)", self.pty_symlink, slave_name)
            if ready_event is not None:
                ready_event.set()
            last_stats_t, last_rx_bytes, idle_streak = time.monotonic(), 0, 0
            while not self._stop_event.is_set():
                if self.step_once():
                    idle_streak = 0
                else:
                    idle_streak += 1
                    wait_s = max(self.idle_sleep_s, 0.020 if idle_streak >= 6 else (0.006 if idle_streak >= 2 else 0.0))
                    if self._master_fd is not None and wait_s > 0.0:
                        try:
                            select.select([self._master_fd], [], [], wait_s)
                        except OSError:
                            self.engine.io.sleep_s(wait_s)
                    else:
                        self.engine.io.sleep_s(wait_s)
                if self.stats_interval_s > 0.0 and (time.monotonic() - last_stats_t) >= self.stats_interval_s:
                    now = time.monotonic()
                    self._log_stats(last_rx_bytes, now - last_stats_t)
                    last_rx_bytes, last_stats_t = self.engine.stats.rx_bytes, now
            self._log_stats(last_rx_bytes, time.monotonic() - last_stats_t)
            return 0
        finally:
            try:
                self.engine.send_exit_to_uart()
            except Exception:
                pass
            self.close_pty()
            self.engine.io.release_pins()


def _find_c_binary() -> Optional[Path]:
    cand = Path(__file__).resolve().parent / "sync2w_fast"
    return cand if (cand.is_file() and os.access(cand, os.X_OK)) else None


def _apply_linux_tuning_py(cpu: Optional[int], rt_prio: int, log: logging.Logger) -> None:
    got_rt = False
    if rt_prio > 0 and hasattr(os, "sched_setscheduler") and hasattr(os, "SCHED_FIFO"):
        try:
            os.sched_setscheduler(0, os.SCHED_FIFO, os.sched_param(rt_prio)); got_rt = True
        except OSError as exc:
            log.warning("SCHED_FIFO prio=%d unavailable (%s), keeping SCHED_OTHER", rt_prio, exc)
    if hasattr(os, "sched_setaffinity") and ((cpu is not None and cpu >= 0) or (cpu is None and got_rt)):
        try:
            os.sched_setaffinity(0, {cpu if (cpu is not None and cpu >= 0) else max(0, (os.cpu_count() or 1) - 1)})
        except OSError:
            pass


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="SYNC-2W v4 /run/ttySCOUT0 POSIX PTY bridge for CardputerZero")
    p.add_argument("--backend", choices=("auto", "python", "c"), default="auto")
    p.add_argument("--pty", default="/run/ttySCOUT0")
    p.add_argument("--clk-pin", type=int, default=DEFAULT_CLK_PIN)
    p.add_argument("--miso-pin", type=int, default=DEFAULT_MISO_PIN)
    p.add_argument("--gpiomem", default="/dev/gpiomem")
    p.add_argument("--half-period-ns", type=int, default=400)
    p.add_argument("--clk-half-nops", type=int, default=1)
    p.add_argument("--idle-sleep-ms", type=float, default=2.0)
    p.add_argument("--cpu", type=int, default=None)
    p.add_argument("--rt", action="store_true")
    p.add_argument("--rt-prio", type=int, default=0)
    p.add_argument("--unload-rfu", action="store_true")
    p.add_argument("--enforce-ext-usb-zero", action="store_true")
    p.add_argument("--allow-gnss-pins", action="store_true")
    p.add_argument("--require-cm0", action="store_true")
    p.add_argument("--power-on-ext-5v", action="store_true")
    p.add_argument("--stats-interval", type=float, default=10.0)
    p.add_argument("--check-only", action="store_true")
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_arg_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    log = logging.getLogger("scout_sync2w")
    eff_rt = args.rt_prio if args.rt_prio != 0 else (50 if args.rt else 0)
    if (
        not (math.isfinite(args.idle_sleep_ms) and 0.0 <= args.idle_sleep_ms <= 100.0)
        or not (math.isfinite(args.stats_interval) and 0.0 <= args.stats_interval <= 3600.0)
        or not (150 <= args.half_period_ns <= 20000)
        or not (0 <= eff_rt <= 99)
        or (args.cpu is not None and not (-1 <= args.cpu <= 255))
    ):
        log.error("Invalid timing/CPU/RT CLI range"); return 2
    try:
        rep = enforce_hardware_guards(
            args.clk_pin,
            args.miso_pin,
            args.unload_rfu,
            args.enforce_ext_usb_zero,
            args.allow_gnss_pins,
            require_cm0=args.require_cm0,
            power_on_ext_5v=args.power_on_ext_5v,
        )
    except GuardError as exc:
        log.error("%s", exc); return 1
    if rep.ext_5v_powered_on:
        log.info(
            "ext_5v_out transitioned 0->1 and settled %dms (kept ON at exit for shared GNSS)",
            EXT_5V_SETTLE_MS,
        )
    for w in rep.warnings:
        log.warning("%s", w)
    if args.check_only:
        log.info("Pre-flight guards PASS (clk=BCM%d miso=BCM%d BCM23=INPUT-protected)", args.clk_pin, args.miso_pin)
        return 0

    c_bin = _find_c_binary()
    if args.backend == "c" or (args.backend == "auto" and c_bin is not None):
        if c_bin is None:
            log.error("sync2w_fast binary not built in %s", Path(__file__).resolve().parent); return 1
        idle_us = 0 if args.idle_sleep_ms <= 0 else max(100, int(round(args.idle_sleep_ms * 1000.0)))
        cmd = [
            str(c_bin), "--pty", args.pty, "--clk-pin", str(args.clk_pin), "--miso-pin", str(args.miso_pin),
            "--gpiomem", args.gpiomem, "--half-period-ns", str(args.half_period_ns),
            "--idle-sleep-us", str(idle_us), "--stats-interval", str(max(0, int(round(args.stats_interval)))),
        ]
        if args.cpu is not None:
            cmd.extend(["--cpu", str(args.cpu)])
        if eff_rt > 0:
            cmd.extend(["--rt-prio", str(eff_rt)])
        for flg, en in (
            ("--unload-rfu", args.unload_rfu),
            ("--enforce-ext-usb-zero", args.enforce_ext_usb_zero),
            ("--allow-gnss-pins", args.allow_gnss_pins),
            ("--require-cm0", args.require_cm0),
            ("--power-on-ext-5v", args.power_on_ext_5v),
        ):
            if en:
                cmd.append(flg)
        os.execv(str(c_bin), cmd)

    _apply_linux_tuning_py(args.cpu, eff_rt, log)
    bridge = ScoutSync2wBridge(
        Sync2wHostEngine(GpioMemTransport(args.clk_pin, args.miso_pin, args.gpiomem, args.clk_half_nops)),
        Path(args.pty), max(0.0002, args.idle_sleep_ms / 1000.0), max(0.0, args.stats_interval), log,
    )
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda _s, _f: bridge.stop())
    return bridge.run()


if __name__ == "__main__":
    sys.exit(main())
