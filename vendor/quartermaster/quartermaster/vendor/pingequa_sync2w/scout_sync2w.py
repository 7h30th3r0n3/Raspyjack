#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""SYNC-2W v1 host bridge for Raspberry Pi / CardputerZero -> ESP32-C5 Companion.

Exposes a POSIX PTY symlink (default: /run/ttySCOUT0) over CardputerZero's top
14-pin header (BCM7 -> C5 GPIO6 CLK/PWM, BCM22 <- C5 GPIO7 FSPIQ MISO) with:
  - Zero-dependency pure Python mmap("/dev/gpiomem") backend (target 8-12 KB/s)
  - Optional single-file C accelerator backend (sync2w_fast, target 20-30 KB/s)
  - Hard conflict guards: /dev/ttyRFU* & /proc/device-tree rpi-fw-uart check,
    ext_usb_gpio_fun == 0 guard, and BCM23 (EXT #3) = INPUT enforcement (C-01)
  - Protocol-agnostic transparent stream for Quartermaster v1, C5+, Evil,
    M5PORKCHOP, and Marauder-Lite without disabling Raspberry Pi audio.
"""

from __future__ import annotations

import argparse
import dataclasses
import errno
import fcntl
import logging
import mmap
import os
import pty
import select
import signal
import struct
import subprocess
import sys
import termios
import threading
import time
from pathlib import Path
from typing import Callable, List, Optional, Sequence, Tuple

# ---------------------------------------------------------------------------
# SYNC-2W v1 wire protocol constants (exact match with src/core/c5c_board_config.h)
# ---------------------------------------------------------------------------
SYNC2W_PROTO_VER = 1
SYNC2W_UPLINK_MAGIC = 0xA5
SYNC2W_EMPTY_MAGIC = 0x00
SYNC2W_DOWNLINK_MAGIC = 0x5A
SYNC2W_FRAME_BYTES = 64
SYNC2W_MAX_TX_PAYLOAD = 57
SYNC2W_MAX_DL_PAYLOAD = 64
SYNC2W_MAX_DL_FRAME_BYTES = 69

FLAG_MORE_TX = 0x01
FLAG_RX_FULL = 0x02
FLAG_DL_ERR = 0x04
FLAG_DL_DUP = 0x08

# Pulse targets (microseconds) centered inside firmware tolerance windows
CLK_MAX_US = 110
ACK_TARGET_US = 210         # fw window: 160..340 us
ENTER_DL_TARGET_US = 550    # fw window: 450..720 us (also RESTART_DOWNLINK)
NAK_TARGET_US = 1150        # fw window: 900..1600 us
EXIT_TARGET_US = 4500       # fw window: >= 3000 us
DL_BIT0_TARGET_US = 6       # fw window: 3..18 us
DL_BIT1_TARGET_US = 34      # fw window: 26..65 us
COMMIT_TARGET_US = 210      # fw window: 160..340 us

# Safe host measurement thresholds to detect OS preemption mid-pulse
DL_BIT0_SAFE_MIN_US = 3
DL_BIT0_SAFE_MAX_US = 17
DL_BIT1_SAFE_MIN_US = 27
DL_BIT1_SAFE_MAX_US = 63
DL_TX_CHUNK_BYTES = 12
PREEMPT_CLK_WARN_US = 95
PREEMPT_EXIT_SUSPECT_US = 2800

ENTER_SYNC2W_CMD = b"#SYNC2W,1*7F\n"
EXIT_SYNC2W_CMD = b"#SYNC2W,0*7E\n"

# BCM2835 / BCM2837 / BCM2710 / BCM2711 /dev/gpiomem 32-bit word indices
GPIOMEM_MAP_BYTES = 4096
REG_GPFSEL0 = 0x00 // 4
REG_GPSET0 = 0x1C // 4
REG_GPCLR0 = 0x28 // 4
REG_GPLEV0 = 0x34 // 4

DEFAULT_CLK_PIN = 7         # EXT #13 -> C5 GPIO6 (UART1 RX / FSPICLK_IN)
DEFAULT_MISO_PIN = 22       # EXT #5  <- C5 GPIO7 (UART1 TX / FSPIQ_OUT)
PROTECTED_RST_PIN = 23      # EXT #3  -> C-01 hard rule: ALWAYS INPUT, NEVER DRIVE
GNSS_UART_PINS = (14, 15)   # EXT #12/#14 -> /dev/serial0 GNSS UART


def _build_crc16_table() -> Tuple[int, ...]:
    table: List[int] = []
    for byte in range(256):
        crc = byte << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x1021) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
        table.append(crc)
    return tuple(table)


_CRC16_TABLE = _build_crc16_table()


def crc16_ccitt(data: bytes | bytearray | memoryview) -> int:
    """CRC-16/CCITT-FALSE (init=0xFFFF, poly=0x1021), identical to Sync2WireCodec::crc16Ccitt."""
    crc = 0xFFFF
    table = _CRC16_TABLE
    for b in data:
        crc = ((crc << 8) & 0xFFFF) ^ table[((crc >> 8) ^ b) & 0xFF]
    return crc


def nmea_xor(body: bytes | str) -> int:
    raw = body.encode("ascii") if isinstance(body, str) else body
    x = 0
    for b in raw:
        x ^= b
    return x


def encode_downlink_frame(dl_seq: int, payload: bytes) -> bytes:
    """Encode a SYNC-2W v1 downlink frame: [0x5A, dl_seq, len, payload..., crc_hi, crc_lo]."""
    if len(payload) > SYNC2W_MAX_DL_PAYLOAD:
        raise ValueError(f"downlink payload too large: {len(payload)} > {SYNC2W_MAX_DL_PAYLOAD}")
    head = bytes((SYNC2W_DOWNLINK_MAGIC, dl_seq & 0xFF, len(payload))) + payload
    crc = crc16_ccitt(head)
    return head + struct.pack(">H", crc)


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
    """Decode and validate a 64-byte SYNC-2W v1 uplink frame."""
    if len(frame) == 1 and frame[0] == SYNC2W_EMPTY_MAGIC:
        return UplinkFrame(magic=0, is_empty_fast=True, crc_ok=True)
    if len(frame) != SYNC2W_FRAME_BYTES:
        return UplinkFrame(magic=frame[0] if frame else 0, crc_ok=False)
    magic = frame[0]
    if magic == SYNC2W_EMPTY_MAGIC:
        return UplinkFrame(magic=0, is_empty_fast=True, crc_ok=True)
    if magic != SYNC2W_UPLINK_MAGIC:
        return UplinkFrame(magic=magic, crc_ok=False)
    ver = (frame[1] >> 4) & 0x0F
    flags = frame[1] & 0x0F
    tx_seq = frame[2]
    rx_ack_seq = frame[3]
    plen = frame[4]
    if ver != SYNC2W_PROTO_VER or plen > SYNC2W_MAX_TX_PAYLOAD:
        return UplinkFrame(
            magic=magic,
            version=ver,
            flags=flags,
            tx_seq=tx_seq,
            rx_ack_seq=rx_ack_seq,
            crc_ok=False,
        )
    expected_crc = crc16_ccitt(memoryview(frame)[: SYNC2W_FRAME_BYTES - 2])
    got_crc = (frame[SYNC2W_FRAME_BYTES - 2] << 8) | frame[SYNC2W_FRAME_BYTES - 1]
    ok = got_crc == expected_crc
    payload = bytes(frame[5 : 5 + plen]) if ok else b""
    return UplinkFrame(
        magic=magic,
        version=ver,
        flags=flags,
        tx_seq=tx_seq,
        rx_ack_seq=rx_ack_seq,
        payload=payload,
        is_empty_fast=False,
        crc_ok=ok,
    )


# ---------------------------------------------------------------------------
# Hardware & OS safety guards (ttyRFU0, Device Tree, ext_usb_gpio_fun, BCM23)
# ---------------------------------------------------------------------------
class GuardError(RuntimeError):
    """Raised when a hardware/driver safety guard blocks unsafe GPIO operation."""


@dataclasses.dataclass
class GuardPaths:
    dev_dir: Path = Path("/dev")
    dt_root: Path = Path("/proc/device-tree")
    proc_modules: Path = Path("/proc/modules")
    rfu_driver_dir: Path = Path("/sys/bus/platform/drivers/rpi-fw-uart")
    ext_usb_gpio_fun: Path = Path("/sys/class/leds/ext_usb_gpio_fun/brightness")
    ext_5v_out: Path = Path("/sys/class/leds/ext_5v_out/brightness")


@dataclasses.dataclass
class GuardReport:
    rfu_devices: List[str] = dataclasses.field(default_factory=list)
    rfu_dt_nodes: List[str] = dataclasses.field(default_factory=list)
    rfu_modules: List[str] = dataclasses.field(default_factory=list)
    rfu_bound_drivers: List[str] = dataclasses.field(default_factory=list)
    ext_usb_gpio_fun_present: bool = False
    ext_usb_gpio_fun_val: Optional[int] = None
    ext_5v_out_val: Optional[int] = None
    warnings: List[str] = dataclasses.field(default_factory=list)

    @property
    def has_rfu_conflict(self) -> bool:
        return bool(
            self.rfu_devices
            or self.rfu_dt_nodes
            or self.rfu_modules
            or self.rfu_bound_drivers
        )


def validate_pin_selection(
    clk_pin: int,
    miso_pin: int,
    allow_gnss_pins: bool = False,
) -> None:
    """Enforce pin sanity and C-01 (BCM23 forbidden) + GNSS UART protection."""
    for name, pin in (("clk_pin", clk_pin), ("miso_pin", miso_pin)):
        if not (0 <= pin <= 27):
            raise GuardError(f"{name}={pin} out of valid Raspberry Pi header range 0..27")
        if pin == PROTECTED_RST_PIN:
            raise GuardError(
                f"C-01 violation: {name}=BCM23 (EXT #3) is permanently reserved as INPUT-only"
            )
        if not allow_gnss_pins and pin in GNSS_UART_PINS:
            raise GuardError(
                f"{name}=BCM{pin} collides with CardputerZero hardware GNSS UART (/dev/serial0)"
            )
    if clk_pin == miso_pin:
        raise GuardError(f"clk_pin and miso_pin must differ (both set to BCM{clk_pin})")


def _read_dt_string(path: Path) -> str:
    try:
        raw = path.read_bytes()
    except OSError:
        return ""
    return raw.replace(b"\x00", b" ").decode("ascii", errors="ignore").strip().lower()


def scan_rfu_and_sysfs(paths: GuardPaths = GuardPaths()) -> GuardReport:
    """Inspect /dev/ttyRFU*, /proc/device-tree, /proc/modules, and CardputerZero sysfs."""
    report = GuardReport()

    # 1. /dev/ttyRFU*
    if paths.dev_dir.is_dir():
        for entry in sorted(paths.dev_dir.glob("ttyRFU*")):
            report.rfu_devices.append(str(entry))

    # 2. /proc/device-tree rpi-fw-uart nodes (ignore explicitly status="disabled")
    if paths.dt_root.is_dir():
        for root, dirs, files in os.walk(paths.dt_root):
            rpath = Path(root)
            rname = rpath.name.lower()
            matched = ("rpi-fw-uart" in rname) or ("fw-uart" in rname) or ("fw_uart" in rname)
            if not matched and "compatible" in files:
                compat = _read_dt_string(rpath / "compatible")
                if "rpi-fw-uart" in compat or "firmware-uart" in compat:
                    matched = True
            if matched:
                status_file = rpath / "status"
                status = _read_dt_string(status_file) if status_file.exists() else "okay"
                if "disabled" not in status:
                    report.rfu_dt_nodes.append(f"{rpath} (status={status or 'okay'})")

    # 3. /proc/modules
    if paths.proc_modules.is_file():
        try:
            for line in paths.proc_modules.read_text(encoding="ascii", errors="ignore").splitlines():
                mod = line.split(" ", 1)[0].strip()
                if mod in ("rpi_fw_uart", "rpi-fw-uart"):
                    report.rfu_modules.append(mod)
        except OSError:
            pass

    # 4. /sys/bus/platform/drivers/rpi-fw-uart bound devices
    if paths.rfu_driver_dir.is_dir():
        for item in sorted(paths.rfu_driver_dir.iterdir()):
            if item.name in ("bind", "unbind", "uevent", "module"):
                continue
            if item.is_symlink() or item.is_dir():
                report.rfu_bound_drivers.append(item.name)

    # 5. CardputerZero ext_usb_gpio_fun (MUST be 0; fail-closed if present but unreadable/corrupt)
    if os.path.lexists(paths.ext_usb_gpio_fun):
        report.ext_usb_gpio_fun_present = True
        try:
            txt = paths.ext_usb_gpio_fun.read_text(encoding="ascii", errors="ignore").strip()
            report.ext_usb_gpio_fun_val = int(txt)
        except (OSError, ValueError):
            report.ext_usb_gpio_fun_val = None
            report.warnings.append(f"unreadable or invalid {paths.ext_usb_gpio_fun}")

    # 6. Informational check for EXT 5V rail
    if paths.ext_5v_out.is_file():
        try:
            txt = paths.ext_5v_out.read_text(encoding="ascii", errors="ignore").strip()
            report.ext_5v_out_val = int(txt)
            if report.ext_5v_out_val == 0:
                report.warnings.append(
                    "ext_5v_out=0: top header 5V rail is OFF; enable with "
                    "'echo 1 | sudo tee /sys/class/leds/ext_5v_out/brightness'"
                )
        except (OSError, ValueError):
            pass

    return report


def attempt_unload_rfu(
    report: GuardReport,
    paths: GuardPaths = GuardPaths(),
    run_cmd: Callable[[Sequence[str]], int] | None = None,
) -> List[str]:
    """Best-effort unbind/rmmod for rpi-fw-uart when --unload-rfu is explicitly requested."""
    actions: List[str] = []
    if run_cmd is None:
        def _default_run(cmd: Sequence[str]) -> int:
            try:
                res = subprocess.run(cmd, check=False, capture_output=True, text=True, timeout=5)
                return res.returncode
            except OSError:
                return 127
        run_cmd = _default_run

    unbind_path = paths.rfu_driver_dir / "unbind"
    if report.rfu_bound_drivers and unbind_path.exists():
        for dev_name in report.rfu_bound_drivers:
            try:
                unbind_path.write_text(dev_name + "\n", encoding="ascii")
                actions.append(f"unbound {dev_name}")
            except OSError as exc:
                actions.append(f"unbind {dev_name} failed: {exc}")

    for mod in report.rfu_modules:
        rc = run_cmd(["rmmod", mod])
        actions.append(f"rmmod {mod} rc={rc}")

    return actions


def enforce_hardware_guards(
    clk_pin: int,
    miso_pin: int,
    unload_rfu: bool = False,
    enforce_ext_usb_zero: bool = False,
    allow_gnss_pins: bool = False,
    paths: GuardPaths = GuardPaths(),
    run_cmd: Callable[[Sequence[str]], int] | None = None,
) -> GuardReport:
    """Run all pre-flight safety guards. Raises GuardError on any unresolved conflict."""
    validate_pin_selection(clk_pin, miso_pin, allow_gnss_pins=allow_gnss_pins)
    report = scan_rfu_and_sysfs(paths)

    if report.has_rfu_conflict:
        if not unload_rfu:
            details = []
            if report.rfu_devices:
                details.append(f"devices={report.rfu_devices}")
            if report.rfu_dt_nodes:
                details.append(f"device-tree={report.rfu_dt_nodes}")
            if report.rfu_modules:
                details.append(f"modules={report.rfu_modules}")
            if report.rfu_bound_drivers:
                details.append(f"drivers={report.rfu_bound_drivers}")
            raise GuardError(
                "BLOCKED: Raspberry Pi VPU rpi-fw-uart (/dev/ttyRFU0) conflict detected ("
                + ", ".join(details)
                + "). Driving BCM7 while VPU owns rpi-fw-uart causes dual-core GPIO contention. "
                "Re-run with --unload-rfu or disable 'dtoverlay=rpi-fw-uart' in "
                "/boot/firmware/config.txt and reboot."
            )

        actions = attempt_unload_rfu(report, paths=paths, run_cmd=run_cmd)
        report = scan_rfu_and_sysfs(paths)
        if report.has_rfu_conflict:
            raise GuardError(
                "BLOCKED: --unload-rfu attempted ("
                + "; ".join(actions or ["no dynamic driver found"])
                + "), but rpi-fw-uart is still active in VPU/Device Tree "
                f"(devices={report.rfu_devices}, dt={report.rfu_dt_nodes}). "
                "Remove 'dtoverlay=rpi-fw-uart' from /boot/firmware/config.txt and reboot."
            )

    if report.ext_usb_gpio_fun_present and report.ext_usb_gpio_fun_val != 0:
        if enforce_ext_usb_zero:
            try:
                paths.ext_usb_gpio_fun.write_text("0\n", encoding="ascii")
                verify = int(paths.ext_usb_gpio_fun.read_text(encoding="ascii").strip())
                report.ext_usb_gpio_fun_val = verify
            except (OSError, ValueError) as exc:
                raise GuardError(
                    f"BLOCKED: failed to force {paths.ext_usb_gpio_fun}=0: {exc}"
                ) from exc
        if report.ext_usb_gpio_fun_val != 0:
            val_desc = (
                "unreadable/invalid"
                if report.ext_usb_gpio_fun_val is None
                else str(report.ext_usb_gpio_fun_val)
            )
            raise GuardError(
                f"BLOCKED (C-01): {paths.ext_usb_gpio_fun}={val_desc} "
                "(must be verified 0 so top-header USB4 D- does not collide with EXT #3). "
                "Run 'echo 0 | sudo tee /sys/class/leds/ext_usb_gpio_fun/brightness' "
                "or pass --enforce-ext-usb-zero."
            )

    return report


# ---------------------------------------------------------------------------
# GPIO Transport abstraction + /dev/gpiomem pure-Python mmap backend
# ---------------------------------------------------------------------------
class GpioTransport:
    """Low-level GPIO & timing interface shared by real /dev/gpiomem and test simulators."""

    def setup_pins(self) -> None:
        raise NotImplementedError

    def release_pins(self) -> None:
        raise NotImplementedError

    def now_ns(self) -> int:
        return time.monotonic_ns()

    def set_clk(self, high: bool) -> None:
        raise NotImplementedError

    def read_miso(self) -> int:
        raise NotImplementedError

    def read_pin_fsel(self, pin: int) -> int:
        raise NotImplementedError

    def sleep_s(self, seconds: float) -> None:
        time.sleep(seconds)

    def busy_wait_until_ns(self, target_ns: int) -> int:
        now = self.now_ns()
        while now < target_ns:
            now = self.now_ns()
        return now

    def emit_pulse_us(self, high_us: int, low_gap_us: int = 15) -> int:
        """Emit one HIGH pulse on CLK and return actual measured HIGH duration in us."""
        t0 = self.now_ns()
        self.set_clk(True)
        t_high_end = self.busy_wait_until_ns(t0 + high_us * 1000)
        self.set_clk(False)
        actual_us = (t_high_end - t0) // 1000
        if low_gap_us > 0:
            self.busy_wait_until_ns(t_high_end + low_gap_us * 1000)
        return actual_us

    def clock_read_byte(self) -> Tuple[int, int]:
        """Clock 8 SPI Mode-0 bits (MSB first), returning (byte_val, total_elapsed_us)."""
        t0 = self.now_ns()
        val = 0
        for _ in range(8):
            self.set_clk(True)
            bit = self.read_miso()
            self.set_clk(False)
            val = (val << 1) | (1 if bit else 0)
        elapsed_us = (self.now_ns() - t0) // 1000
        return val, elapsed_us

    def bitbang_uart_tx(self, data: bytes, baud: int = 115200) -> bool:
        """Bit-bang 8N1 UART TX on CLK pin. Returns False if severe OS preemption occurred."""
        bit_ns = round(1_000_000_000 / baud)
        max_jitter_ns = bit_ns // 2
        self.set_clk(True)
        self.busy_wait_until_ns(self.now_ns() + 2_000_000)  # 2 ms idle mark

        for byte in data:
            t_start = self.now_ns()
            # Start bit (LOW)
            self.set_clk(False)
            t_next = t_start + bit_ns
            now = self.busy_wait_until_ns(t_next)
            if (now - t_next) > max_jitter_ns:
                self.set_clk(True)
                return False

            # 8 data bits (LSB first)
            for b in range(8):
                self.set_clk(bool((byte >> b) & 1))
                t_next += bit_ns
                now = self.busy_wait_until_ns(t_next)
                if (now - t_next) > max_jitter_ns:
                    self.set_clk(True)
                    return False

            # Stop bit (HIGH)
            self.set_clk(True)
            t_next += bit_ns
            self.busy_wait_until_ns(t_next)

        return True


class GpioMemTransport(GpioTransport):
    """Pure-Python /dev/gpiomem mmap backend with C-01 BCM23=INPUT enforcement."""

    def __init__(
        self,
        clk_pin: int = DEFAULT_CLK_PIN,
        miso_pin: int = DEFAULT_MISO_PIN,
        gpiomem_path: str = "/dev/gpiomem",
        clk_half_nops: int = 1,
    ) -> None:
        self.clk_pin = clk_pin
        self.miso_pin = miso_pin
        self.gpiomem_path = gpiomem_path
        self.clk_half_nops = max(0, int(clk_half_nops))
        self.clk_mask = 1 << clk_pin
        self.miso_mask = 1 << miso_pin
        self._fd: Optional[int] = None
        self._mm: Optional[mmap.mmap] = None
        self._regs: Optional[memoryview] = None
        self.bcm23_was_corrected: bool = False

    def open(self) -> None:
        if self._regs is not None:
            return
        flags = os.O_RDWR
        if hasattr(os, "O_SYNC"):
            flags |= os.O_SYNC
        fd = os.open(self.gpiomem_path, flags)
        try:
            mm = mmap.mmap(
                fd,
                GPIOMEM_MAP_BYTES,
                mmap.MAP_SHARED,
                mmap.PROT_READ | mmap.PROT_WRITE,
                0,
            )
            regs = memoryview(mm).cast("I")
        except Exception:
            os.close(fd)
            raise
        self._fd = fd
        self._mm = mm
        self._regs = regs

    def close(self) -> None:
        if self._regs is not None:
            self._regs.release()
            self._regs = None
        if self._mm is not None:
            self._mm.close()
            self._mm = None
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None

    def _set_fsel(self, pin: int, mode: int) -> None:
        assert self._regs is not None
        reg_idx = REG_GPFSEL0 + (pin // 10)
        shift = (pin % 10) * 3
        cur = self._regs[reg_idx]
        self._regs[reg_idx] = (cur & ~(0b111 << shift)) | ((mode & 0b111) << shift)

    def read_pin_fsel(self, pin: int) -> int:
        assert self._regs is not None
        reg_idx = REG_GPFSEL0 + (pin // 10)
        shift = (pin % 10) * 3
        return (self._regs[reg_idx] >> shift) & 0b111

    def setup_pins(self) -> None:
        self.open()
        assert self._regs is not None
        # C-01 hard guard: BCM23 (EXT #3) MUST stay INPUT (0b000) and is NEVER driven
        if self.read_pin_fsel(PROTECTED_RST_PIN) != 0:
            self._set_fsel(PROTECTED_RST_PIN, 0)
            self.bcm23_was_corrected = True
        # MISO (BCM22) = INPUT (0b000)
        self._set_fsel(self.miso_pin, 0)
        # Pre-drive CLK HIGH (UART1 idle) before switching CLK to OUTPUT (0b001)
        self._regs[REG_GPSET0] = self.clk_mask
        self._set_fsel(self.clk_pin, 1)

    def release_pins(self) -> None:
        if self._regs is not None:
            # Return CLK to Hi-Z INPUT so C5 GPIO6 weak pull-up/down controls idle safely
            self._set_fsel(self.clk_pin, 0)
            self._set_fsel(self.miso_pin, 0)
            # Re-verify C-01 BCM23 stays INPUT
            if self.read_pin_fsel(PROTECTED_RST_PIN) != 0:
                self._set_fsel(PROTECTED_RST_PIN, 0)
        self.close()

    def set_clk(self, high: bool) -> None:
        assert self._regs is not None
        self._regs[REG_GPSET0 if high else REG_GPCLR0] = self.clk_mask

    def read_miso(self) -> int:
        assert self._regs is not None
        return 1 if (self._regs[REG_GPLEV0] & self.miso_mask) else 0

    def bitbang_uart_tx(self, data: bytes, baud: int = 115200) -> bool:
        """Tight local-variable 8N1 UART TX for reliable 115200 bps on Pi Zero 2W."""
        regs = self._regs
        assert regs is not None
        clk_mask = self.clk_mask
        now_ns = time.monotonic_ns
        set_idx = REG_GPSET0
        clr_idx = REG_GPCLR0
        bit_ns = round(1_000_000_000 / baud)
        max_jitter_ns = bit_ns  # tolerate Python loop jitter (<1 bit) while catching OS preempts

        regs[set_idx] = clk_mask
        t_idle = now_ns() + 2_000_000
        while now_ns() < t_idle:
            pass

        for byte in data:
            t_start = now_ns()
            # Start bit (LOW)
            regs[clr_idx] = clk_mask
            t_next = t_start + bit_ns
            now = now_ns()
            while now < t_next:
                now = now_ns()
            if (now - t_next) > max_jitter_ns:
                regs[set_idx] = clk_mask
                return False

            # 8 data bits (LSB first)
            for b in (0, 1, 2, 3, 4, 5, 6, 7):
                regs[set_idx if ((byte >> b) & 1) else clr_idx] = clk_mask
                t_next += bit_ns
                now = now_ns()
                while now < t_next:
                    now = now_ns()
                if (now - t_next) > max_jitter_ns:
                    regs[set_idx] = clk_mask
                    return False

            # Stop bit (HIGH)
            regs[set_idx] = clk_mask
            t_next += bit_ns
            while now_ns() < t_next:
                pass

        return True

    def clock_read_byte(self) -> Tuple[int, int]:
        """Unrolled 8-bit SPI Mode-0 shift loop for 8-12+ KB/s pure-Python throughput."""
        regs = self._regs
        assert regs is not None
        clk_mask = self.clk_mask
        miso_mask = self.miso_mask
        nops = self.clk_half_nops
        t0 = time.monotonic_ns()

        # Bit 7 (MSB)
        regs[REG_GPSET0] = clk_mask
        for _ in range(nops):
            _ = regs[REG_GPLEV0]
        v = 128 if (regs[REG_GPLEV0] & miso_mask) else 0
        regs[REG_GPCLR0] = clk_mask
        for _ in range(nops):
            _ = regs[REG_GPLEV0]

        # Bit 6
        regs[REG_GPSET0] = clk_mask
        for _ in range(nops):
            _ = regs[REG_GPLEV0]
        if regs[REG_GPLEV0] & miso_mask:
            v |= 64
        regs[REG_GPCLR0] = clk_mask
        for _ in range(nops):
            _ = regs[REG_GPLEV0]

        # Bit 5
        regs[REG_GPSET0] = clk_mask
        for _ in range(nops):
            _ = regs[REG_GPLEV0]
        if regs[REG_GPLEV0] & miso_mask:
            v |= 32
        regs[REG_GPCLR0] = clk_mask
        for _ in range(nops):
            _ = regs[REG_GPLEV0]

        # Bit 4
        regs[REG_GPSET0] = clk_mask
        for _ in range(nops):
            _ = regs[REG_GPLEV0]
        if regs[REG_GPLEV0] & miso_mask:
            v |= 16
        regs[REG_GPCLR0] = clk_mask
        for _ in range(nops):
            _ = regs[REG_GPLEV0]

        # Bit 3
        regs[REG_GPSET0] = clk_mask
        for _ in range(nops):
            _ = regs[REG_GPLEV0]
        if regs[REG_GPLEV0] & miso_mask:
            v |= 8
        regs[REG_GPCLR0] = clk_mask
        for _ in range(nops):
            _ = regs[REG_GPLEV0]

        # Bit 2
        regs[REG_GPSET0] = clk_mask
        for _ in range(nops):
            _ = regs[REG_GPLEV0]
        if regs[REG_GPLEV0] & miso_mask:
            v |= 4
        regs[REG_GPCLR0] = clk_mask
        for _ in range(nops):
            _ = regs[REG_GPLEV0]

        # Bit 1
        regs[REG_GPSET0] = clk_mask
        for _ in range(nops):
            _ = regs[REG_GPLEV0]
        if regs[REG_GPLEV0] & miso_mask:
            v |= 2
        regs[REG_GPCLR0] = clk_mask
        for _ in range(nops):
            _ = regs[REG_GPLEV0]

        # Bit 0 (LSB)
        regs[REG_GPSET0] = clk_mask
        for _ in range(nops):
            _ = regs[REG_GPLEV0]
        if regs[REG_GPLEV0] & miso_mask:
            v |= 1
        regs[REG_GPCLR0] = clk_mask

        elapsed_us = (time.monotonic_ns() - t0) // 1000
        return v, elapsed_us


# ---------------------------------------------------------------------------
# SYNC-2W v1 host protocol engine
# ---------------------------------------------------------------------------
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


class Sync2wHostEngine:
    """Host-side SYNC-2W v1 state machine driving any GpioTransport."""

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
        self._next_dl_seq: int = 0
        self._has_last_tx_seq: bool = False
        self._last_tx_seq: int = 0
        self._last_rx_ack_seq: Optional[int] = None
        self._last_flags: int = 0
        self._last_frame_ok: bool = False
        self._connected: bool = False

    def _reset_session_seq(self) -> None:
        self._next_dl_seq = 0
        self._has_last_tx_seq = False
        self._last_tx_seq = 0
        self._last_rx_ack_seq = None
        self._last_flags = 0

    def send_exit_to_uart(self) -> None:
        """Send universal >=3000 us EXIT_TO_UART pulse to return C5 to 115200 QUIET_HIZ."""
        self.io.set_clk(False)
        self.io.busy_wait_until_ns(self.io.now_ns() + 100_000)
        self.io.emit_pulse_us(EXIT_TARGET_US, low_gap_us=100)
        self.io.set_clk(True)
        self._connected = False

    def handshake(self, reset_first: bool = True) -> bool:
        """Reset any stale SYNC-2W session, send #SYNC2W,1*7F at 115200, and verify probe."""
        if reset_first:
            self.send_exit_to_uart()
            self.io.sleep_s(self.handshake_settle_s)

        for _ in range(self.max_handshake_attempts):
            self._reset_session_seq()
            # Clear any partial UART RX line with a bare LF then send #SYNC2W,1*7F\n
            tx_ok = False
            for _ in range(5):
                if self.io.bitbang_uart_tx(b"\n" + ENTER_SYNC2W_CMD, baud=115200):
                    tx_ok = True
                    break
                self.io.sleep_s(0.005)
            if not tx_ok:
                self.io.sleep_s(0.01)
                continue
            # Wait for C5 to flush @A,0,SYNC2W,ok,1*HH, detach UART1, and arm GPSPI2
            self.io.sleep_s(self.handshake_settle_s)
            # Idle CLK LOW (SPI Mode 0 CPOL=0)
            self.io.set_clk(False)
            self.io.busy_wait_until_ns(self.io.now_ns() + 150_000)

            # Send 0-byte downlink probe (dl_seq=0) and verify C5 returns valid 0xA5 rx_ack_seq=0
            if self.send_downlink_chunk(b"", max_retries=2):
                self._connected = True
                self.stats.handshakes += 1
                return True

            # Retry cleanly after forcing UART idle
            self.send_exit_to_uart()
            self.io.sleep_s(self.handshake_settle_s)

        return False

    def _emit_downlink_bits(self, wire: bytes) -> Tuple[bool, bool]:
        """Emit PWM bits for one downlink frame.

        Returns (ok, exited_downlink_state):
          - (True, False): all bits sent within safe pulse windows
          - (False, False): bit distorted (<140 us), safe to send RESTART_DOWNLINK
          - (False, True): severe OS preemption (>=140 us), may have left DownlinkPwm
        """
        for byte in wire:
            for shift in (7, 6, 5, 4, 3, 2, 1, 0):
                bit = (byte >> shift) & 1
                target = DL_BIT1_TARGET_US if bit else DL_BIT0_TARGET_US
                actual_us = self.io.emit_pulse_us(target, low_gap_us=12)
                if actual_us >= PREEMPT_EXIT_SUSPECT_US:
                    self.stats.preempt_recoveries += 1
                    self._connected = False
                    return False, True
                if bit:
                    if not (DL_BIT1_SAFE_MIN_US <= actual_us <= DL_BIT1_SAFE_MAX_US):
                        return False, actual_us >= 140
                else:
                    if not (DL_BIT0_SAFE_MIN_US <= actual_us <= DL_BIT0_SAFE_MAX_US):
                        return False, actual_us >= 140
        return True, False

    def poll_uplink(self) -> Tuple[bytes, bool, Optional[UplinkFrame]]:
        """Read one uplink slot.

        Returns (new_payload_bytes, has_more_tx, decoded_frame_or_none).
        """
        buf = bytearray(SYNC2W_FRAME_BYTES)
        b0, dt0 = self.io.clock_read_byte()
        if dt0 >= PREEMPT_EXIT_SUSPECT_US:
            self.stats.preempt_recoveries += 1
            self._connected = False
            return b"", False, None
        if dt0 >= PREEMPT_CLK_WARN_US:
            self.stats.preempt_recoveries += 1
            self.io.emit_pulse_us(NAK_TARGET_US, low_gap_us=100)
            return b"", False, None

        if b0 == SYNC2W_EMPTY_MAGIC:
            self.stats.uplink_empty_fast += 1
            # ACK_NEXT keeps GPSPI2 bit-counter reset to 0 and feeds the 30s C5 watchdog
            self.io.emit_pulse_us(ACK_TARGET_US, low_gap_us=100)
            return b"", False, UplinkFrame(magic=0, is_empty_fast=True, crc_ok=True)

        if b0 != SYNC2W_UPLINK_MAGIC:
            self.stats.uplink_crc_retries += 1
            self.io.emit_pulse_us(NAK_TARGET_US, low_gap_us=100)
            return b"", False, None

        buf[0] = b0
        for idx in range(1, SYNC2W_FRAME_BYTES):
            bi, dti = self.io.clock_read_byte()
            if dti >= PREEMPT_EXIT_SUSPECT_US:
                self.stats.preempt_recoveries += 1
                self._connected = False
                return b"", False, None
            if dti >= PREEMPT_CLK_WARN_US:
                self.stats.preempt_recoveries += 1
                self.io.emit_pulse_us(NAK_TARGET_US, low_gap_us=100)
                return b"", False, None
            buf[idx] = bi

        frame = decode_uplink_frame(buf)
        if not frame.crc_ok:
            self.stats.uplink_crc_retries += 1
            self.io.emit_pulse_us(NAK_TARGET_US, low_gap_us=100)
            return b"", False, frame

        self._last_rx_ack_seq = frame.rx_ack_seq
        self._last_flags = frame.flags
        self._last_frame_ok = True

        out_bytes = b""
        if frame.payload:
            if self._has_last_tx_seq and frame.tx_seq == self._last_tx_seq:
                self.stats.uplink_dup_frames += 1
            else:
                self._has_last_tx_seq = True
                self._last_tx_seq = frame.tx_seq
                out_bytes = frame.payload
                self.stats.uplink_data_frames += 1
                self.stats.rx_bytes += len(out_bytes)
        else:
            self.stats.uplink_ack_frames += 1

        # Advance C5 frame pointer
        ack_dt = self.io.emit_pulse_us(ACK_TARGET_US, low_gap_us=100)
        if ack_dt >= PREEMPT_EXIT_SUSPECT_US:
            self.stats.preempt_recoveries += 1
            self._connected = False
        more = bool(frame.flags & FLAG_MORE_TX)
        return out_bytes, more, frame

    def send_downlink_chunk(
        self,
        payload: bytes,
        on_uplink: Optional[Callable[[bytes], None]] = None,
        max_retries: int = 8,
    ) -> bool:
        """Reliably transmit <=64 B over DOWNLINK_PWM with idempotent dl_seq confirmation."""
        if len(payload) > SYNC2W_MAX_DL_PAYLOAD:
            raise ValueError("chunk exceeds 64 bytes")
        dl_seq = self._next_dl_seq
        wire = encode_downlink_frame(dl_seq, payload)

        for attempt in range(max_retries):
            # Enter DownlinkPwm (560 us)
            enter_dt = self.io.emit_pulse_us(ENTER_DL_TARGET_US, low_gap_us=20)
            if enter_dt >= PREEMPT_EXIT_SUSPECT_US:
                self.stats.preempt_recoveries += 1
                self._connected = False
                return False
            if not (450 <= enter_dt <= 720):
                # Resync via NAK_RETRY and retry
                self.io.emit_pulse_us(NAK_TARGET_US, low_gap_us=20)
                self.stats.downlink_retries += 1
                continue

            # Transmit bits with up to 4 inline RESTART_DOWNLINK recoveries
            bits_sent = False
            left_dl = False
            for _ in range(12):
                ok, exited_dl = self._emit_downlink_bits(wire)
                if ok:
                    bits_sent = True
                    break
                if exited_dl:
                    left_dl = True
                    break
                # Still in DownlinkPwm -> RESTART_DOWNLINK (560 us) clears partial buffer
                self.stats.downlink_restarts += 1
                rst_dt = self.io.emit_pulse_us(ENTER_DL_TARGET_US, low_gap_us=20)
                if rst_dt >= PREEMPT_EXIT_SUSPECT_US:
                    self.stats.preempt_recoveries += 1
                    self._connected = False
                    return False
                if not (450 <= rst_dt <= 720):
                    left_dl = True
                    break

            if bits_sent:
                commit_dt = self.io.emit_pulse_us(COMMIT_TARGET_US, low_gap_us=100)
                if commit_dt >= PREEMPT_EXIT_SUSPECT_US:
                    self.stats.preempt_recoveries += 1
                    self._connected = False
                    return False
                if not (160 <= commit_dt <= 340):
                    # COMMIT landed outside firmware 160..340us window (e.g. RESTART/dead-band)
                    # Force C5 back to UplinkSpi before polling ACK / retrying with same dl_seq
                    self.stats.preempt_recoveries += 1
                    self.io.emit_pulse_us(NAK_TARGET_US, low_gap_us=100)
            elif not left_dl:
                # Exhausted inline restarts -> abort cleanly back to UplinkSpi
                self.io.emit_pulse_us(NAK_TARGET_US, low_gap_us=100)
                self.stats.downlink_retries += 1
                continue
            else:
                # If preemption triggered EXIT_TO_UART (>=2800us), abort immediately for reconnect
                if not self._connected:
                    return False
                # Ensure C5 is back in UplinkSpi before reading ACK
                self.io.emit_pulse_us(NAK_TARGET_US, low_gap_us=100)

            # Read up to 3 uplink slots to confirm rx_ack_seq == dl_seq
            for _ in range(3):
                rx_chunk, _, frame = self.poll_uplink()
                if rx_chunk and on_uplink is not None:
                    on_uplink(rx_chunk)
                if frame is not None and frame.crc_ok and not frame.is_empty_fast:
                    if frame.rx_ack_seq == dl_seq and not (frame.flags & FLAG_DL_ERR):
                        self._next_dl_seq = (dl_seq + 1) & 0xFF
                        self.stats.downlink_frames_ok += 1
                        self.stats.tx_bytes += len(payload)
                        return True
                    if frame.flags & FLAG_RX_FULL:
                        self.io.sleep_s(0.002)
                    break

            self.stats.downlink_retries += 1
            if attempt >= 2:
                self.io.sleep_s(0.001)

        return False

    def send_downlink_bytes(
        self,
        data: bytes,
        on_uplink: Optional[Callable[[bytes], None]] = None,
    ) -> bool:
        off = 0
        total = len(data)
        while off < total:
            chunk = data[off : off + DL_TX_CHUNK_BYTES]
            if not self.send_downlink_chunk(chunk, on_uplink=on_uplink):
                return False
            off += len(chunk)
        return True


# ---------------------------------------------------------------------------
# POSIX PTY virtual serial bridge (/run/ttySCOUT0)
# ---------------------------------------------------------------------------
def _configure_raw_pty(fd: int) -> None:
    attrs = termios.tcgetattr(fd)
    attrs[0] = 0
    attrs[1] = 0
    attrs[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
    attrs[3] = 0
    attrs[6][termios.VMIN] = 0
    attrs[6][termios.VTIME] = 0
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
    """Bridges a Sync2wHostEngine to a POSIX PTY symlink with reconnect tolerance."""

    def __init__(
        self,
        engine: Sync2wHostEngine,
        pty_symlink: Path = Path("/run/ttySCOUT0"),
        idle_sleep_s: float = 0.002,
        stats_interval_s: float = 0.0,
        logger: Optional[logging.Logger] = None,
    ) -> None:
        self.engine = engine
        self.pty_symlink = pty_symlink
        self.idle_sleep_s = idle_sleep_s
        self.stats_interval_s = stats_interval_s
        self.log = logger or logging.getLogger("scout_sync2w")

        self._master_fd: Optional[int] = None
        self._slave_keepalive_fd: Optional[int] = None
        self._slave_path: Optional[str] = None
        self._stop_event = threading.Event()
        self._rx_queue = bytearray()
        self._rx_queue_cap = 65536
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
            # Keep master non-blocking; hold slave_fd open so client close never triggers EIO
            flags = fcntl.fcntl(master_fd, fcntl.F_GETFL)
            fcntl.fcntl(master_fd, fcntl.F_SETFL, flags | os.O_NONBLOCK)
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
        self._master_fd = master_fd
        self._slave_keepalive_fd = slave_fd
        self._slave_path = slave_name
        return slave_name

    @staticmethod
    def _resolve_slave_name(master_fd: int, slave_fd: int) -> str:
        try:
            return os.ttyname(slave_fd)
        except OSError:
            pass
        # Linux fallback via /proc/self/fd
        proc_fd = Path(f"/proc/self/fd/{slave_fd}")
        if proc_fd.is_symlink():
            return os.readlink(proc_fd)
        # macOS fallback via TIOCPTYGNAME (0x40807453)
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
        if self._slave_keepalive_fd is not None:
            try:
                os.close(self._slave_keepalive_fd)
            finally:
                self._slave_keepalive_fd = None
        if self._master_fd is not None:
            try:
                os.close(self._master_fd)
            finally:
                self._master_fd = None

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
            written = os.write(self._master_fd, bytes(self._rx_queue[:4096]))
            if written > 0:
                del self._rx_queue[:written]
        except BlockingIOError:
            pass
        except OSError as exc:
            if exc.errno not in (errno.EAGAIN, errno.EWOULDBLOCK, errno.EIO):
                raise

    def _read_pty_tx(self) -> bytes:
        if self._master_fd is None:
            return b""
        try:
            rlist, _, _ = select.select([self._master_fd], [], [], 0.0)
            if not rlist:
                return b""
            return os.read(self._master_fd, 256)
        except BlockingIOError:
            return b""
        except OSError as exc:
            if exc.errno in (errno.EAGAIN, errno.EWOULDBLOCK, errno.EIO):
                return b""
            raise

    def step_once(self) -> bool:
        """Execute one poll/forward iteration. Returns True if active traffic occurred."""
        active = False
        self._flush_pty_rx()

        # Reconnect transparently if preemption forced an EXIT_TO_UART
        if not self.engine._connected:
            if not self.engine.handshake(reset_first=True):
                self.engine.io.sleep_s(0.05)
                return False

        # 1. Host -> C5 downlink (client wrote to /run/ttySCOUT0)
        tx_data = self._read_pty_tx()
        if tx_data:
            active = True
            ok = self.engine.send_downlink_bytes(tx_data, on_uplink=self._enqueue_pty_rx)
            self._flush_pty_rx()
            if not ok:
                self.engine._connected = False
                return False

        # 2. C5 -> Host uplink (burst-drain while FLAG_MORE_TX is set, capped per turn)
        for _ in range(32):
            rx_chunk, more, _ = self.engine.poll_uplink()
            if rx_chunk:
                active = True
                self._enqueue_pty_rx(rx_chunk)
                self._flush_pty_rx()
            if not more or not self.engine._connected or self._stop_event.is_set():
                break

        return active

    def run(self, ready_event: Optional[threading.Event] = None) -> int:
        self.engine.io.setup_pins()
        try:
            if not self.engine.handshake(reset_first=True):
                self.log.error("SYNC-2W handshake with ESP32-C5 failed")
                return 2
            slave_name = self.open_pty()
            self.log.info(
                "SYNC-2W bridge ready: %s -> %s (backend=python-mmap)",
                self.pty_symlink,
                slave_name,
            )
            if ready_event is not None:
                ready_event.set()

            last_stats_t = time.monotonic()
            last_rx_bytes = 0
            idle_streak = 0
            while not self._stop_event.is_set():
                active = self.step_once()
                if active:
                    idle_streak = 0
                else:
                    idle_streak += 1
                    wait_s = self.idle_sleep_s
                    if idle_streak >= 6 and wait_s < 0.020:
                        wait_s = 0.020
                    elif idle_streak >= 2 and wait_s < 0.006:
                        wait_s = 0.006
                    if self._master_fd is not None and wait_s > 0.0:
                        try:
                            select.select([self._master_fd], [], [], wait_s)
                        except OSError:
                            self.engine.io.sleep_s(wait_s)
                    else:
                        self.engine.io.sleep_s(wait_s)
                if self.stats_interval_s > 0.0:
                    now = time.monotonic()
                    dt = now - last_stats_t
                    if dt >= self.stats_interval_s:
                        st = self.engine.stats
                        rate = (st.rx_bytes - last_rx_bytes) / dt
                        self.log.info(
                            "stats rx=%dB (%.1f B/s) tx=%dB frames=%d empty=%d "
                            "crc_retry=%d dl_ok=%d dl_rst=%d preempt=%d",
                            st.rx_bytes,
                            rate,
                            st.tx_bytes,
                            st.uplink_data_frames,
                            st.uplink_empty_fast,
                            st.uplink_crc_retries,
                            st.downlink_frames_ok,
                            st.downlink_restarts,
                            st.preempt_recoveries,
                        )
                        last_rx_bytes = st.rx_bytes
                        last_stats_t = now
            self.log.info("Stopping SYNC-2W bridge cleanly...")
            return 0
        finally:
            try:
                self.engine.send_exit_to_uart()
            except Exception:
                pass
            self.close_pty()
            self.engine.io.release_pins()


def _find_c_binary() -> Optional[Path]:
    candidate = Path(__file__).resolve().parent / "sync2w_fast"
    if candidate.is_file() and os.access(candidate, os.X_OK):
        return candidate
    return None


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="SYNC-2W v1 /run/ttySCOUT0 POSIX PTY bridge for Raspberry Pi / CardputerZero"
    )
    p.add_argument(
        "--backend",
        choices=("auto", "python", "c"),
        default="auto",
        help="GPIO backend: auto (prefer compiled sync2w_fast), python (mmap), or c",
    )
    p.add_argument(
        "--pty",
        default="/run/ttySCOUT0",
        help="Symlink path exposed as virtual serial port (default: /run/ttySCOUT0)",
    )
    p.add_argument(
        "--clk-pin",
        type=int,
        default=DEFAULT_CLK_PIN,
        help="Raspberry Pi BCM pin for CLK/PWM -> C5 GPIO6 (default: 7)",
    )
    p.add_argument(
        "--miso-pin",
        type=int,
        default=DEFAULT_MISO_PIN,
        help="Raspberry Pi BCM pin for MISO <- C5 GPIO7 (default: 22)",
    )
    p.add_argument(
        "--gpiomem",
        default="/dev/gpiomem",
        help="Path to gpiomem device (default: /dev/gpiomem)",
    )
    p.add_argument(
        "--clk-half-nops",
        type=int,
        default=1,
        help="Dummy register reads per SPI half-cycle in Python mmap mode (default: 1)",
    )
    p.add_argument(
        "--idle-sleep-ms",
        type=float,
        default=2.0,
        help="Idle poll sleep in milliseconds when bus is quiet (default: 2.0)",
    )
    p.add_argument(
        "--unload-rfu",
        action="store_true",
        help="Attempt to unbind/rmmod rpi-fw-uart before re-checking for VPU conflict",
    )
    p.add_argument(
        "--enforce-ext-usb-zero",
        action="store_true",
        help="Write 0 to /sys/class/leds/ext_usb_gpio_fun/brightness if non-zero",
    )
    p.add_argument(
        "--allow-gnss-pins",
        action="store_true",
        help="Allow BCM14/15 selection on custom non-CardputerZero boards",
    )
    p.add_argument(
        "--stats-interval",
        type=float,
        default=10.0,
        help="Log throughput/error stats every N seconds (0 disables, default: 10)",
    )
    p.add_argument(
        "--check-only",
        action="store_true",
        help="Run hardware/driver conflict guards only and exit 0 if safe",
    )
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_arg_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    log = logging.getLogger("scout_sync2w")

    try:
        report = enforce_hardware_guards(
            clk_pin=args.clk_pin,
            miso_pin=args.miso_pin,
            unload_rfu=args.unload_rfu,
            enforce_ext_usb_zero=args.enforce_ext_usb_zero,
            allow_gnss_pins=args.allow_gnss_pins,
        )
    except GuardError as exc:
        log.error("%s", exc)
        return 1

    for warn in report.warnings:
        log.warning("%s", warn)

    if args.check_only:
        log.info(
            "Pre-flight guards PASS (clk=BCM%d miso=BCM%d BCM23=INPUT-protected ext_usb_gpio_fun=%s)",
            args.clk_pin,
            args.miso_pin,
            report.ext_usb_gpio_fun_val,
        )
        return 0

    if not (0.0 <= args.idle_sleep_ms <= 100.0):
        log.error("Invalid --idle-sleep-ms=%s (expected 0..100)", args.idle_sleep_ms)
        return 2

    c_bin = _find_c_binary()
    if args.backend == "c" or (args.backend == "auto" and c_bin is not None):
        if c_bin is None:
            log.error(
                "C backend requested (--backend c) but %s/sync2w_fast is not built. "
                "Compile with: cc -O2 -Wall -Wextra %s/sync2w_fast.c -o %s/sync2w_fast",
                Path(__file__).resolve().parent,
                Path(__file__).resolve().parent,
                Path(__file__).resolve().parent,
            )
            return 1
        idle_us = 0 if args.idle_sleep_ms <= 0 else max(100, int(round(args.idle_sleep_ms * 1000.0)))
        cmd = [
            str(c_bin),
            "--pty",
            args.pty,
            "--clk-pin",
            str(args.clk_pin),
            "--miso-pin",
            str(args.miso_pin),
            "--gpiomem",
            args.gpiomem,
            "--idle-sleep-us",
            str(idle_us),
            "--stats-interval",
            str(max(0, int(round(args.stats_interval)))),
        ]
        if args.unload_rfu:
            cmd.append("--unload-rfu")
        if args.enforce_ext_usb_zero:
            cmd.append("--enforce-ext-usb-zero")
        if args.allow_gnss_pins:
            cmd.append("--allow-gnss-pins")
        log.info("Launching C accelerator backend: %s", " ".join(cmd))
        os.execv(str(c_bin), cmd)

    transport = GpioMemTransport(
        clk_pin=args.clk_pin,
        miso_pin=args.miso_pin,
        gpiomem_path=args.gpiomem,
        clk_half_nops=args.clk_half_nops,
    )
    engine = Sync2wHostEngine(transport)
    bridge = ScoutSync2wBridge(
        engine=engine,
        pty_symlink=Path(args.pty),
        idle_sleep_s=max(0.0002, args.idle_sleep_ms / 1000.0),
        stats_interval_s=max(0.0, args.stats_interval),
        logger=log,
    )

    def _on_sig(_signum: int, _frame: object) -> None:
        # Async-signal-safe: never call logging (acquires lock) inside signal handler
        bridge.stop()

    signal.signal(signal.SIGINT, _on_sig)
    signal.signal(signal.SIGTERM, _on_sig)
    return bridge.run()


if __name__ == "__main__":
    sys.exit(main())
