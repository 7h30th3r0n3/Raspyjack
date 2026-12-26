#!/usr/bin/env python3
"""Host-side unit tests for RaspyJack nRF24 2.4 GHz driver & 0-TX sniffer (PR-B2)."""

from __future__ import annotations

import ast
import atexit
import json
import os
import pathlib
import re
import signal
import struct
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from payloads import _nrf24_driver as drv
from payloads.sdr import nrf24_spectrum as app


def _write_hydra_dt(base_dir: str | pathlib.Path) -> str:
    """Create a real binary Hydra RF SPI0 cs-gpios DT fixture (CS0=8, CS1=14, CS2=22).

    Isolates host-side unit tests from any live /proc/device-tree on Linux/ARM64
    targets (e.g. CardputerZero running the default Scout Cap overlay) without
    mocking out is_hydra_rf_dt_active().
    """
    dt_root = pathlib.Path(base_dir) / "_hydra_dt"
    spi_dir = dt_root / "soc" / "spi@7e204000"
    spi_dir.mkdir(parents=True, exist_ok=True)
    blob = struct.pack(">IIIIIIIII", 1, 8, 1, 1, 14, 1, 1, 22, 1)
    (spi_dir / "cs-gpios").write_bytes(blob)
    return str(dt_root)


# ---------------------------------------------------------------------------
# Hardware fakes with shared ordered event log (for strict C-01 order asserts)
# ---------------------------------------------------------------------------
class FakeNrf24Spi:
    """In-memory nRF24L01+ SPI register & RX FIFO simulator."""

    def __init__(self, event_log=None, probe_mode="valid", rpd_channels=None, rx_queue=None):
        self.event_log = event_log if event_log is not None else []
        self.probe_mode = probe_mode
        self.rpd_channels = set(rpd_channels or ())
        self.rx_queue = list(rx_queue or ())
        self.regs = {
            drv.REG_CONFIG: 0x08,
            drv.REG_EN_AA: 0x3F,
            drv.REG_EN_RXADDR: 0x03,
            drv.REG_SETUP_AW: 0x03,
            drv.REG_SETUP_RETR: 0x03,
            drv.REG_RF_CH: 0x02,
            drv.REG_RF_SETUP: 0x0E,
            drv.REG_STATUS: 0x0E,
            drv.REG_RPD: 0x00,
            drv.REG_RX_PW_P0: 0x00,
            drv.REG_DYNPD: 0x00,
            drv.REG_FEATURE: 0x00,
        }
        self.rx_addr_p0 = b"\xE7\xE7\xE7\xE7\xE7"
        self.opened = False
        self.closed = False
        self.max_speed_hz = 0
        self.mode = 0
        self.tx_ops_seen = []
        self._rf_ch_writes = 0

    def open(self, bus, cs):
        self.bus = bus
        self.cs = cs
        self.opened = True

    def close(self):
        self.closed = True
        self.event_log.append(("spi_close", self.bus, self.cs))

    def xfer2(self, data):
        cmd = data[0] & 0xFF
        if cmd in drv._FORBIDDEN_SPI_CMDS:
            self.tx_ops_seen.append(cmd)
        if self.probe_mode == "floating_ff":
            return [0xFF] * len(data)
        if self.probe_mode == "floating_00":
            return [0x00] * len(data)

        status = self.regs[drv.REG_STATUS]
        if self.probe_mode == "bad_status_reserved":
            status |= 0x80
        if cmd == drv.CMD_NOP:
            return [status]
        if cmd == drv.CMD_FLUSH_RX:
            self.rx_queue.clear()
            self.event_log.append(("flush_rx",))
            return [status]
        if cmd == drv.CMD_R_RX_PAYLOAD:
            frame = self.rx_queue.pop(0) if self.rx_queue else (b"\x00" * 32)
            return [status] + list(frame[:len(data) - 1])
        if (cmd & 0xE0) == drv.CMD_R_REGISTER:
            reg = cmd & 0x1F
            if reg == drv.REG_RX_ADDR_P0:
                return [status] + list(self.rx_addr_p0[:len(data) - 1])
            if reg == drv.REG_RPD:
                ch = self.regs[drv.REG_RF_CH]
                val = 1 if ch in self.rpd_channels else 0
                return [status, val]
            if reg == drv.REG_FIFO_STATUS:
                val = 0x00 if self.rx_queue else drv.FIFO_RX_EMPTY
                return [status, val]
            return [status, self.regs.get(reg, 0x00)]
        if (cmd & 0xE0) == drv.CMD_W_REGISTER:
            reg = cmd & 0x1F
            if reg == drv.REG_RX_ADDR_P0:
                self.rx_addr_p0 = bytes(data[1:])
                return [status] + [0x00] * (len(data) - 1)
            val = data[1] & 0xFF
            if reg == drv.REG_RF_CH:
                self._rf_ch_writes += 1
                if self.probe_mode == "second_write_fail" and self._rf_ch_writes == 2:
                    return [status, 0x00]
            if reg == drv.REG_CONFIG and val == 0x00:
                self.event_log.append(("pwr_down", 0))
            if reg == drv.REG_STATUS:
                self.regs[reg] = self.regs[reg] & (~val & 0xFF)
            else:
                self.regs[reg] = val
            return [status, 0x00]
        return [status] + [0x00] * (len(data) - 1)


def make_fake_gpiod_v2(event_log, support_reconfigure=True):
    class _Value:
        INACTIVE = 0
        ACTIVE = 1

    class _Direction:
        INPUT = "INPUT"
        OUTPUT = "OUTPUT"

    class line:
        Value = _Value
        Direction = _Direction

    Value = _Value
    Direction = _Direction

    class LineSettings:
        def __init__(self, direction=None, output_value=None):
            self.direction = direction
            self.output_value = output_value

    class Request:
        def __init__(self, config, consumer):
            self.config = dict(config)
            self.consumer = consumer
            for pin, cfg in self.config.items():
                if cfg.direction == Direction.OUTPUT:
                    event_log.append(("ce_claim_out", pin, cfg.output_value))
                elif cfg.direction == Direction.INPUT:
                    event_log.append(("ce_input", pin))

        def set_value(self, pin, val):
            event_log.append(("ce_set", pin, val))

        if support_reconfigure:
            def reconfigure_lines(self, config):
                for pin, cfg in config.items():
                    if cfg.direction == Direction.INPUT:
                        event_log.append(("ce_input", pin))

        def release(self):
            event_log.append(("gpiod_v2_release", self.consumer))

    class Chip:
        def __init__(self, path):
            self.path = path

        def request_lines(self, config, consumer=""):
            return Request(config, consumer)

        def close(self):
            event_log.append(("gpiod_v2_chip_close", self.path))

    ns = type("FakeGpiodV2", (), {})()
    ns.line = line
    ns.LineSettings = LineSettings
    ns.Chip = Chip
    return ns


def make_fake_gpiod_v1(event_log):
    class Line:
        def __init__(self, pin):
            self.pin = pin

        def request(self, consumer="", type=None, default_val=0):
            if type == 1:
                event_log.append(("ce_claim_out", self.pin, default_val))
            elif type == 2:
                event_log.append(("ce_input", self.pin))

        def set_value(self, val):
            event_log.append(("ce_set", self.pin, val))

        def release(self):
            event_log.append(("gpiod_v1_release", self.pin))

    class Chip:
        def __init__(self, path):
            self.path = path

        def get_line(self, pin):
            return Line(pin)

        def close(self):
            event_log.append(("gpiod_v1_chip_close", self.path))

    ns = type("FakeGpiodV1", (), {})()
    ns.LINE_REQ_DIR_OUT = 1
    ns.LINE_REQ_DIR_IN = 2
    ns.Chip = Chip
    return ns


def build_esb_raw_frame(addr_bytes: bytes, payload: bytes, pid: int = 1, no_ack: int = 0, bit_offset: int = 0) -> bytes:
    """Test-only helper: pack a valid Nordic ESB frame with CRC-16/CCITT."""
    assert len(addr_bytes) == 5
    prefix_bits = [0] * bit_offset
    addr_bits = drv._bytes_to_bits(addr_bytes)
    plen = len(payload)
    pcf_bits = [(plen >> s) & 1 for s in range(5, -1, -1)]
    pcf_bits += [(pid >> 1) & 1, pid & 1, no_ack & 1]
    pay_bits = drv._bytes_to_bits(payload)
    body = addr_bits + pcf_bits + pay_bits
    crc = drv.crc16_ccitt_bits(body)
    crc_bits = [(crc >> s) & 1 for s in range(15, -1, -1)]
    all_bits = prefix_bits + body + crc_bits
    while len(all_bits) < 32 * 8:
        all_bits.append(0)
    return drv._bits_to_bytes(all_bits[:32 * 8])


class FakeCanvas:
    def __init__(self, mode, size, color):
        self.mode = mode
        self.size = size
        self.color = color
        self.texts = []
        self.rects = []


class FakeImageMod:
    @staticmethod
    def new(mode, size, color="#000000"):
        return FakeCanvas(mode, size, color)


class FakeDrawMod:
    class _Drawer:
        def __init__(self, canvas):
            self.canvas = canvas

        def text(self, xy, text, **kw):
            self.canvas.texts.append(str(text))

        def rectangle(self, box, **kw):
            self.canvas.rects.append(box)

    @classmethod
    def Draw(cls, canvas):
        return cls._Drawer(canvas)


# ---------------------------------------------------------------------------
# Test suites
# ---------------------------------------------------------------------------
class HardwareTopologyAndRailTests(unittest.TestCase):
    def test_cardputerzero_hydra_vs_waveshare_diy_and_overrides(self):
        with tempfile.TemporaryDirectory() as tmp:
            ext5v = os.path.join(tmp, "ext_5v_out")
            # Waveshare DIY when ext_5v_out absent
            hw_diy = drv.resolve_nrf24_hardware(ext5v_path=ext5v, conf_paths=[], environ={})
            self.assertEqual(hw_diy["profile"], "waveshare_diy")
            self.assertEqual((hw_diy["bus"], hw_diy["cs"], hw_diy["ce_pin"]), (0, 1, 22))
            self.assertFalse(hw_diy["enable_ext_5v"])

            # CardputerZero Hydra RF when ext_5v_out present
            pathlib.Path(ext5v).write_text("0\n", encoding="utf-8")
            hw_cz = drv.resolve_nrf24_hardware(ext5v_path=ext5v, conf_paths=[], environ={})
            self.assertEqual(hw_cz["profile"], "hydra_cardputerzero")
            self.assertEqual((hw_cz["bus"], hw_cz["cs"], hw_cz["ce_pin"]), (0, 2, 23))
            self.assertTrue(hw_cz["enable_ext_5v"])

            # gui_conf.json override
            conf_path = os.path.join(tmp, "gui_conf.json")
            pathlib.Path(conf_path).write_text(
                json.dumps({"NRF24": {"bus": 1, "cs": 0, "ce_pin": 17}}), encoding="utf-8"
            )
            hw_conf = drv.resolve_nrf24_hardware(ext5v_path=ext5v, conf_paths=[conf_path], environ={})
            self.assertEqual(hw_conf["profile"], "custom_conf")
            self.assertEqual((hw_conf["bus"], hw_conf["cs"], hw_conf["ce_pin"]), (1, 0, 17))

            # Env override wins over gui_conf.json
            hw_env = drv.resolve_nrf24_hardware(
                ext5v_path=ext5v,
                conf_paths=[conf_path],
                environ={"RJ_NRF24_BUS": "1", "RJ_NRF24_CS": "2", "RJ_NRF24_CE": "24"},
            )
            self.assertEqual(hw_env["profile"], "custom_env")
            self.assertEqual((hw_env["bus"], hw_env["cs"], hw_env["ce_pin"]), (1, 2, 24))

    def test_ext_5v_rail_enabled_on_open_and_never_written_zero_on_close(self):
        with tempfile.TemporaryDirectory() as tmp:
            ext5v = pathlib.Path(tmp) / "ext_5v_out"
            extusb = pathlib.Path(tmp) / "ext_usb_gpio_fun"
            ext5v.write_text("0", encoding="utf-8")
            extusb.write_text("1", encoding="utf-8")
            log = []
            fake_spi = FakeNrf24Spi(event_log=log)
            fake_gpiod = make_fake_gpiod_v2(log)

            with mock.patch.object(drv, "SPIDEV_OK", True), \
                 mock.patch.object(drv, "spidev", mock.Mock(SpiDev=lambda: fake_spi)), \
                 mock.patch.object(drv, "GPIOD_OK", True), \
                 mock.patch.object(drv, "gpiod", fake_gpiod):
                radio = drv.NRF24(
                    ext5v_path=str(ext5v),
                    ext_usb_path=str(extusb),
                    dt_root=_write_hydra_dt(tmp),
                    conf_paths=[],
                    exists_fn=lambda p: True,
                )
                self.assertTrue(radio.open())
                self.assertEqual(extusb.read_text(encoding="utf-8"), "0")
                self.assertEqual(ext5v.read_text(encoding="utf-8"), "1")
                radio.close()
                # Shared CardputerZero 5V rail MUST stay "1" after close()
                self.assertEqual(ext5v.read_text(encoding="utf-8"), "1")

    def test_missing_spidev_sets_hydra_selector_hint(self):
        with tempfile.TemporaryDirectory() as tmp:
            ext5v = pathlib.Path(tmp) / "ext_5v_out"
            ext5v.write_text("1", encoding="utf-8")
            dt_root = pathlib.Path(tmp) / "dt"
            (dt_root / "soc" / "spi@7e204000").mkdir(parents=True)
            # Default CardputerZero cs-gpios: CS0=8, CS1=7 (Hydra overlay not enabled)
            blob = struct.pack(">IIIIII", 1, 8, 1, 1, 7, 1)
            (dt_root / "soc" / "spi@7e204000" / "cs-gpios").write_bytes(blob)

            with mock.patch.object(drv, "SPIDEV_OK", True), \
                 mock.patch.object(drv, "spidev", mock.Mock()):
                radio = drv.NRF24(
                    ext5v_path=str(ext5v),
                    dt_root=str(dt_root),
                    conf_paths=[],
                    exists_fn=lambda p: False,
                )
                self.assertFalse(radio.open())
                self.assertIn("RF_Hat_Selector", radio.last_error_hint)


class C01Bcm23SafetyOrderTests(unittest.TestCase):
    def _assert_c01_shutdown_order(self, log, fake_spi, pin=23):
        """Assert strict final shutdown sequence: CE LOW -> PWR_UP=0 -> CE INPUT."""
        # Final hardware state must be powered down (PWR_UP = 0)
        self.assertEqual(
            fake_spi.regs[drv.REG_CONFIG] & drv.CONFIG_PWR_UP,
            0,
            f"nRF24 left with PWR_UP=1 after close(): REG_CONFIG=0x{fake_spi.regs[drv.REG_CONFIG]:02X}",
        )

        # Locate the last active CE=HIGH (if radio entered RX/sniffer) so probe's
        # initial CONFIG=0x00 cannot mask a missing close() shutdown sequence.
        last_high = -1
        for idx, ev in enumerate(log):
            if ev == ("ce_set", pin, 1):
                last_high = idx

        tail = log[last_high + 1:] if last_high >= 0 else log
        pwr_rel = None
        for idx, ev in enumerate(tail):
            if ev == ("pwr_down", 0):
                pwr_rel = idx
        self.assertIsNotNone(
            pwr_rel,
            f"Missing PWR_UP=0 after active RX in shutdown tail: {tail}",
        )

        # Immediately before PWR_UP=0, the most recent CE state must be LOW (0)
        ce_states_before_pwr = [
            ev[2] for ev in tail[:pwr_rel]
            if len(ev) == 3 and ev[0] in ("ce_set", "ce_claim_out") and ev[1] == pin
        ]
        self.assertTrue(
            ce_states_before_pwr and ce_states_before_pwr[-1] == 0,
            f"CE was not driven LOW immediately before PWR_UP=0: {tail}",
        )

        # Must reconfigure CE to Direction.INPUT strictly AFTER PWR_UP=0
        input_after = [
            idx for idx, ev in enumerate(tail[pwr_rel + 1:])
            if ev == ("ce_input", pin)
        ]
        self.assertTrue(
            input_after,
            f"BCM{pin} was not reconfigured to Direction.INPUT after PWR_UP=0: {tail}",
        )

    def _make_open_radio(self, log, fake_spi, fake_gpiod, tmp_dir):
        ext5v = pathlib.Path(tmp_dir) / "ext_5v_out"
        ext5v.write_text("1", encoding="utf-8")
        return drv.NRF24(
            ext5v_path=str(ext5v),
            dt_root=_write_hydra_dt(tmp_dir),
            conf_paths=[],
            exists_fn=lambda p: True,
        )

    def test_c01_normal_close_gpiod_v2_and_fallback_and_v1(self):
        for label, factory in (
            ("v2_reconf", lambda log: make_fake_gpiod_v2(log, support_reconfigure=True)),
            ("v2_fallback", lambda log: make_fake_gpiod_v2(log, support_reconfigure=False)),
            ("v1_bookworm", lambda log: make_fake_gpiod_v1(log)),
        ):
            with self.subTest(backend=label), tempfile.TemporaryDirectory() as tmp:
                log = []
                fake_spi = FakeNrf24Spi(event_log=log)
                fake_gpiod = factory(log)
                with mock.patch.object(drv, "SPIDEV_OK", True), \
                     mock.patch.object(drv, "spidev", mock.Mock(SpiDev=lambda: fake_spi)), \
                     mock.patch.object(drv, "GPIOD_OK", True), \
                     mock.patch.object(drv, "gpiod", fake_gpiod):
                    radio = self._make_open_radio(log, fake_spi, fake_gpiod, tmp)
                    self.assertTrue(radio.open())
                    radio.enter_promiscuous_sniffer(channel=10)
                    radio.close()
                    # Idempotent second close must not fail
                    radio.close()
                    self._assert_c01_shutdown_order(log, fake_spi, pin=23)

    def test_c01_probe_failure_and_default_dt_never_drive_bcm23(self):
        # 1) Default CardputerZero DT (CS1=7, e.g. Scout Cap seated) must fail closed
        #    before opening SPI or touching BCM23 at all.
        with tempfile.TemporaryDirectory() as tmp:
            log = []
            fake_spi = FakeNrf24Spi(event_log=log)
            fake_gpiod = make_fake_gpiod_v2(log)
            ext5v = pathlib.Path(tmp) / "ext_5v_out"
            ext5v.write_text("1", encoding="utf-8")
            dt_def = pathlib.Path(tmp) / "dt_def"
            (dt_def / "soc" / "spi@7e204000").mkdir(parents=True)
            # Default CardputerZero DT: CS0=8, CS1=7, CS2=gpiospi(0)
            (dt_def / "soc" / "spi@7e204000" / "cs-gpios").write_bytes(
                struct.pack(">IIIIIIIII", 1, 8, 1, 1, 7, 1, 2, 0, 1)
            )
            with mock.patch.object(drv, "SPIDEV_OK", True), \
                 mock.patch.object(drv, "spidev", mock.Mock(SpiDev=lambda: fake_spi)), \
                 mock.patch.object(drv, "GPIOD_OK", True), \
                 mock.patch.object(drv, "gpiod", fake_gpiod):
                radio = drv.NRF24(
                    ext5v_path=str(ext5v),
                    dt_root=str(dt_def),
                    conf_paths=[],
                    exists_fn=lambda p: True,
                )
                self.assertFalse(radio.open())
                self.assertIn("RF_Hat_Selector", radio.last_error_hint)
                self.assertEqual(log, [], f"Default DT must not touch SPI or BCM23: {log}")
                self.assertFalse(fake_spi.opened)

        # 2) Hydra DT with heterogeneous --cs2-gpiospi phandle (<&gpio 8>, <&gpio 14>, <&gpiospi 0>)
        #    must be accepted by is_hydra_rf_dt_active() and open() cleanly.
        with tempfile.TemporaryDirectory() as tmp:
            log = []
            fake_spi = FakeNrf24Spi(event_log=log)
            fake_gpiod = make_fake_gpiod_v2(log)
            ext5v = pathlib.Path(tmp) / "ext_5v_out"
            ext5v.write_text("1", encoding="utf-8")
            dt_gpiospi = pathlib.Path(tmp) / "dt_gpiospi"
            (dt_gpiospi / "soc" / "spi@7e204000").mkdir(parents=True)
            (dt_gpiospi / "soc" / "spi@7e204000" / "cs-gpios").write_bytes(
                struct.pack(">IIIIIIIII", 1, 8, 1, 1, 14, 1, 99, 0, 1)
            )
            self.assertTrue(drv.is_hydra_rf_dt_active(str(dt_gpiospi)))
            with mock.patch.object(drv, "SPIDEV_OK", True), \
                 mock.patch.object(drv, "spidev", mock.Mock(SpiDev=lambda: fake_spi)), \
                 mock.patch.object(drv, "GPIOD_OK", True), \
                 mock.patch.object(drv, "gpiod", fake_gpiod):
                radio = drv.NRF24(
                    ext5v_path=str(ext5v),
                    dt_root=str(dt_gpiospi),
                    conf_paths=[],
                    exists_fn=lambda p: True,
                )
                self.assertTrue(radio.open())
                radio.close()
                self._assert_c01_shutdown_order(log, fake_spi, pin=23)

        # 3) On SPI probe mismatch (floating bus / ST25R3916), open() must NEVER claim/drive
        #    BCM23 or write nRF24 power-down registers to an unverified SPI device.
        for mode in ("floating_ff", "floating_00", "bad_status_reserved", "second_write_fail"):
            with self.subTest(probe_mode=mode), tempfile.TemporaryDirectory() as tmp:
                log = []
                fake_spi = FakeNrf24Spi(event_log=log, probe_mode=mode)
                fake_gpiod = make_fake_gpiod_v2(log)
                with mock.patch.object(drv, "SPIDEV_OK", True), \
                     mock.patch.object(drv, "spidev", mock.Mock(SpiDev=lambda: fake_spi)), \
                     mock.patch.object(drv, "GPIOD_OK", True), \
                     mock.patch.object(drv, "gpiod", fake_gpiod):
                    radio = self._make_open_radio(log, fake_spi, fake_gpiod, tmp)
                    self.assertFalse(radio.open())
                    ce_events = [ev for ev in log if str(ev[0]).startswith("ce_")]
                    self.assertEqual(ce_events, [], f"Probe failure must never drive BCM23: {log}")
                    self.assertNotIn(("pwr_down", 0), log)

    def test_c01_exception_crash_in_context_manager_and_atexit(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = []
            fake_spi = FakeNrf24Spi(event_log=log)
            fake_gpiod = make_fake_gpiod_v2(log)
            with mock.patch.object(drv, "SPIDEV_OK", True), \
                 mock.patch.object(drv, "spidev", mock.Mock(SpiDev=lambda: fake_spi)), \
                 mock.patch.object(drv, "GPIOD_OK", True), \
                 mock.patch.object(drv, "gpiod", fake_gpiod):
                with self.assertRaises(RuntimeError):
                    with self._make_open_radio(log, fake_spi, fake_gpiod, tmp) as radio:
                        self.assertTrue(radio.open())
                        radio.enter_promiscuous_sniffer(channel=5)
                        raise RuntimeError("simulated mid-flight crash")
                self._assert_c01_shutdown_order(log, fake_spi, pin=23)

        # Verify atexit callback releases BCM23 if user forgot to call close()
        with tempfile.TemporaryDirectory() as tmp:
            log = []
            fake_spi = FakeNrf24Spi(event_log=log)
            fake_gpiod = make_fake_gpiod_v2(log)
            captured_cbs = []
            with mock.patch.object(drv, "SPIDEV_OK", True), \
                 mock.patch.object(drv, "spidev", mock.Mock(SpiDev=lambda: fake_spi)), \
                 mock.patch.object(drv, "GPIOD_OK", True), \
                 mock.patch.object(drv, "gpiod", fake_gpiod), \
                 mock.patch.object(atexit, "register", side_effect=lambda cb: captured_cbs.append(cb)):
                radio = self._make_open_radio(log, fake_spi, fake_gpiod, tmp)
                self.assertTrue(radio.open())
                radio.enter_promiscuous_sniffer(channel=12)
                self.assertEqual(len(captured_cbs), 1)
                captured_cbs[0]()
                self._assert_c01_shutdown_order(log, fake_spi, pin=23)

    def test_c01_signal_shutdown_in_spectrum_payload(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = []
            fake_spi = FakeNrf24Spi(event_log=log)
            fake_gpiod = make_fake_gpiod_v2(log)

            class FakeGpio:
                BCM = 11
                IN = 1
                PUD_UP = 22
                cleaned = None
                def setmode(self, m): pass
                def setup(self, p, d, pull_up_down=None): pass
                def cleanup(self, pins=None): self.cleaned = pins

            class FakeLcd:
                SCAN_DIR_DFT = 0
                class LCD:
                    width = 320
                    height = 170
                    def LCD_Init(self, d): pass
                    def LCD_ShowImage(self, img, x, y): pass
                    def LCD_Clear(self): pass

            calls = {"n": 0}
            def fake_btn(pins, gpio):
                calls["n"] += 1
                if calls["n"] == 2:
                    app._sig_handler(signal.SIGTERM, None)
                return None

            with mock.patch.object(drv, "SPIDEV_OK", True), \
                 mock.patch.object(drv, "spidev", mock.Mock(SpiDev=lambda: fake_spi)), \
                 mock.patch.object(drv, "GPIOD_OK", True), \
                 mock.patch.object(drv, "gpiod", fake_gpiod):
                fg = FakeGpio()
                rc = app.main(
                    radio_factory=lambda: self._make_open_radio(log, fake_spi, fake_gpiod, tmp),
                    gpio_mod=fg,
                    lcd_mod=FakeLcd,
                    get_button_fn=fake_btn,
                    image_mod=FakeImageMod,
                    draw_mod=FakeDrawMod,
                )
                self.assertEqual(rc, 0)
                self._assert_c01_shutdown_order(log, fake_spi, pin=23)
                self.assertEqual(sorted(fg.cleaned), sorted(app.PINS.values()))

    def test_c01_rpigpio_fallback_and_main_loop_crash_release_bcm23(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = []
            fake_spi = FakeNrf24Spi(event_log=log)

            class FakeRpiGpio:
                BCM = 11
                OUT = 0
                IN = 1
                LOW = 0
                HIGH = 1
                PUD_OFF = 20
                PUD_UP = 22

                def __init__(self):
                    self.cleaned_calls = []

                def setmode(self, m):
                    pass

                def setup(self, pin, direction, initial=None, pull_up_down=None):
                    if direction == self.OUT:
                        log.append(("ce_claim_out", pin, initial))
                    elif direction == self.IN and pin == 23:
                        log.append(("ce_input", pin))

                def output(self, pin, val):
                    log.append(("ce_set", pin, val))

                def cleanup(self, pins=None):
                    if pins is None:
                        raise AssertionError("Argumentless GPIO.cleanup() is forbidden")
                    if isinstance(pins, list):
                        # Exercise single-pin fallback path too
                        raise TypeError("single pin only")
                    self.cleaned_calls.append(pins)

            class FakeLcd:
                SCAN_DIR_DFT = 0

                class LCD:
                    width = 320
                    height = 170

                    def LCD_Init(self, d):
                        pass

                    def LCD_ShowImage(self, img, x, y):
                        pass

                    def LCD_Clear(self):
                        pass

            def crashing_btn(pins, gpio):
                raise RuntimeError("boom in UI loop")

            fake_rpi = FakeRpiGpio()
            with mock.patch.object(drv, "SPIDEV_OK", True), \
                 mock.patch.object(drv, "spidev", mock.Mock(SpiDev=lambda: fake_spi)), \
                 mock.patch.object(drv, "GPIOD_OK", False), \
                 mock.patch.object(drv, "gpiod", None), \
                 mock.patch.object(drv, "RPIGPIO_OK", True), \
                 mock.patch.object(drv, "_RPI_GPIO", fake_rpi):
                with self.assertRaises(RuntimeError):
                    app.main(
                        radio_factory=lambda: self._make_open_radio(log, fake_spi, None, tmp),
                        gpio_mod=fake_rpi,
                        lcd_mod=FakeLcd,
                        get_button_fn=crashing_btn,
                        image_mod=FakeImageMod,
                        draw_mod=FakeDrawMod,
                    )
                self._assert_c01_shutdown_order(log, fake_spi, pin=23)
                self.assertEqual(sorted(fake_rpi.cleaned_calls), sorted(app.PINS.values()))
                self.assertNotIn(23, fake_rpi.cleaned_calls)


class ZeroTxPassiveGuardTests(unittest.TestCase):
    def test_runtime_0tx_interlock_rejects_all_tx_paths(self):
        log = []
        fake_spi = FakeNrf24Spi(event_log=log)
        fake_gpiod = make_fake_gpiod_v2(log)
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.object(drv, "SPIDEV_OK", True), \
             mock.patch.object(drv, "spidev", mock.Mock(SpiDev=lambda: fake_spi)), \
             mock.patch.object(drv, "GPIOD_OK", True), \
             mock.patch.object(drv, "gpiod", fake_gpiod):
            ext5v = pathlib.Path(tmp) / "ext_5v_out"
            ext5v.write_text("1", encoding="utf-8")
            with drv.NRF24(
                ext5v_path=str(ext5v),
                dt_root=_write_hydra_dt(tmp),
                conf_paths=[],
                exists_fn=lambda p: True,
            ) as radio:
                self.assertTrue(radio.open())
                # PTX mode forbidden (PWR_UP=1, PRIM_RX=0)
                with self.assertRaises(ValueError):
                    radio.write_register(drv.REG_CONFIG, drv.CONFIG_PWR_UP)
                # Auto-ACK forbidden (EN_AA != 0)
                with self.assertRaises(ValueError):
                    radio.write_register(drv.REG_EN_AA, 0x01)
                # Retransmit forbidden
                with self.assertRaises(ValueError):
                    radio.write_register(drv.REG_SETUP_RETR, 0x11)
                # RF_SETUP bit 7 (0x80) and bit 4 (0x10) forbidden
                with self.assertRaises(ValueError):
                    radio.write_register(drv.REG_RF_SETUP, 0x80)
                with self.assertRaises(ValueError):
                    radio.write_register(drv.REG_RF_SETUP, 0x10)
                # TX_ADDR write forbidden
                with self.assertRaises(ValueError):
                    radio.write_register_multi(drv.REG_TX_ADDR_FORBIDDEN, b"\xAA\xBB\xCC\xDD\xEE")
                # Dynamic/ACK payloads forbidden
                with self.assertRaises(ValueError):
                    radio.write_register(drv.REG_DYNPD, 0x01)
                with self.assertRaises(ValueError):
                    radio.write_register(drv.REG_FEATURE, 0x04)
                # Raw TX SPI opcodes forbidden (including full W_ACK_PAYLOAD pipe range 0xA8..0xAF)
                for bad_cmd in (0xA0, 0xB0, 0xE3, 0xA8, 0xA9, 0xAA, 0xAB, 0xAC, 0xAD, 0xAE, 0xAF):
                    with self.assertRaises(ValueError):
                        radio._xfer([bad_cmd, 0x00])
                self.assertEqual(fake_spi.tx_ops_seen, [])

    def test_ast_static_0tx_and_cleanroom_guard(self):
        targets = (
            ROOT / "payloads" / "_nrf24_driver.py",
            ROOT / "payloads" / "sdr" / "nrf24_spectrum.py",
        )
        forbidden_ident_re = re.compile(
            r"(CONT_WAVE|PLL_LOCK|W_TX_PAYLOAD|REUSE_TX|W_ACK_PAYLOAD|jam|jammer|transmit|send_tx)",
            re.IGNORECASE,
        )
        cleanroom_tokens = (
            "Quartermaster",
            "BruceDevices",
            r"\bBruce\b",
            r"\bragnar\b",
            r"Scout\s*Lite",
            r"\bV1\.[1-9]\b",
            "-".join(("Co", "Authored", "By")),
            " ".join(("Generated", "with")),
        )
        cleanroom_re = re.compile("(" + "|".join(cleanroom_tokens) + ")", re.IGNORECASE)
        for path in targets:
            src = path.read_text(encoding="utf-8")
            self.assertIsNone(
                cleanroom_re.search(src),
                f"Cleanroom/brand/signature violation in {path}",
            )
            tree = ast.parse(src, filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    self.assertIsNone(
                        forbidden_ident_re.search(node.name),
                        f"Forbidden TX/jamming symbol '{node.name}' in {path}",
                    )
                elif isinstance(node, ast.Name):
                    self.assertIsNone(
                        forbidden_ident_re.search(node.id),
                        f"Forbidden TX/jamming identifier '{node.id}' in {path}",
                    )


class SpectrumAndEsbSnifferTests(unittest.TestCase):
    def test_126_channel_spectrum_sweep_detects_active_channels(self):
        log = []
        active = {12, 37, 62, 125}
        fake_spi = FakeNrf24Spi(event_log=log, rpd_channels=active)
        fake_gpiod = make_fake_gpiod_v2(log)
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.object(drv, "SPIDEV_OK", True), \
             mock.patch.object(drv, "spidev", mock.Mock(SpiDev=lambda: fake_spi)), \
             mock.patch.object(drv, "GPIOD_OK", True), \
             mock.patch.object(drv, "gpiod", fake_gpiod):
            ext5v = pathlib.Path(tmp) / "ext_5v_out"
            ext5v.write_text("1", encoding="utf-8")
            with drv.NRF24(
                ext5v_path=str(ext5v),
                dt_root=_write_hydra_dt(tmp),
                conf_paths=[],
                exists_fn=lambda p: True,
            ) as radio:
                self.assertTrue(radio.open())
                hits = radio.sweep_spectrum(samples_per_ch=3, dwell_us=0, start_ch=0, end_ch=125)
                self.assertEqual(len(hits), 126)
                for ch in range(126):
                    self.assertEqual(hits[ch], 3 if ch in active else 0)
                self.assertEqual(fake_spi.regs[drv.REG_EN_AA], 0x00)
                self.assertEqual(fake_spi.regs[drv.REG_CONFIG], drv.CONFIG_PASSIVE_RX)

    def test_esb_promiscuous_crc16_decode_and_noise_rejection(self):
        # MSB=1 address -> preamble 0xAA; MSB=0 address -> preamble 0x55
        cases = (
            (b"\xDE\xAD\xBE\xEF\x42", "DE:AD:BE:EF:42", 0xAA),
            (b"\x42\x13\x37\x99\x01", "42:13:37:99:01", 0x55),
        )
        payload = b"\x00\xC1\x01\x00\x05\x00\x00\x00\x00\x3E"
        for addr, addr_str, pre in cases:
            for offset in (0, 3, 7):
                frame = build_esb_raw_frame(addr, payload, pid=2, no_ack=1, bit_offset=offset)
                pkt = drv.parse_promiscuous_esb_frame(frame, preamble=pre)
                self.assertIsNotNone(pkt, f"Failed to decode ESB frame pre=0x{pre:02X} offset={offset}")
                self.assertEqual(pkt["address"], addr_str)
                self.assertEqual(pkt["payload"], payload)
                self.assertEqual(pkt["pid"], 2)
                self.assertEqual(pkt["no_ack"], 1)
                self.assertTrue(pkt["crc_ok"])

        # Mismatched preamble MSB must be rejected (MSB=1 addr under 0x55 and vice versa)
        f_msb1 = build_esb_raw_frame(b"\xDE\xAD\xBE\xEF\x42", payload, pid=2, no_ack=1, bit_offset=0)
        self.assertIsNone(drv.parse_promiscuous_esb_frame(f_msb1, preamble=0x55))
        f_msb0 = build_esb_raw_frame(b"\x42\x13\x37\x99\x01", payload, pid=2, no_ack=1, bit_offset=0)
        self.assertIsNone(drv.parse_promiscuous_esb_frame(f_msb0, preamble=0xAA))

        # Corrupt 1 bit -> CRC-16 must reject
        bad = bytearray(build_esb_raw_frame(cases[0][0], payload, pid=2, no_ack=1, bit_offset=0))
        bad[6] ^= 0x01
        self.assertIsNone(drv.parse_promiscuous_esb_frame(bytes(bad), preamble=0xAA))

        # Pure noise / zero / 0xFF rejected
        self.assertIsNone(drv.parse_promiscuous_esb_frame(b"\x00" * 32, preamble=0xAA))
        self.assertIsNone(drv.parse_promiscuous_esb_frame(b"\xFF" * 32, preamble=0xAA))

    def test_sniffer_end_to_end_and_dual_view_rendering(self):
        addr = b"\xA1\xB2\xC3\xD4\xE5"
        frame = build_esb_raw_frame(addr, b"\x01\x02\x03\x04", pid=1, no_ack=0, bit_offset=2)
        log = []
        fake_spi = FakeNrf24Spi(event_log=log, rpd_channels={10, 40}, rx_queue=[frame])
        fake_gpiod = make_fake_gpiod_v2(log)
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.object(drv, "SPIDEV_OK", True), \
             mock.patch.object(drv, "spidev", mock.Mock(SpiDev=lambda: fake_spi)), \
             mock.patch.object(drv, "GPIOD_OK", True), \
             mock.patch.object(drv, "gpiod", fake_gpiod):
            ext5v = pathlib.Path(tmp) / "ext_5v_out"
            ext5v.write_text("1", encoding="utf-8")
            with drv.NRF24(
                ext5v_path=str(ext5v),
                dt_root=_write_hydra_dt(tmp),
                conf_paths=[],
                exists_fn=lambda p: True,
            ) as radio:
                self.assertTrue(radio.open())
                state = app.AnalyzerState()
                radio.enter_spectrum_mode("2Mbps")
                hits = radio.sweep_spectrum(samples_per_ch=2, dwell_us=0)
                state.update_spectrum(0, hits, samples_per_ch=2)

                # Toggle OK -> ESB Sniffer (flushes stale FIFO on mode entry, LSByte-first RX_ADDR_P0)
                self.assertEqual(state.toggle_view(radio), "sniffer")
                self.assertEqual(fake_spi.regs[drv.REG_SETUP_AW], 0x00)
                self.assertEqual(fake_spi.regs[drv.REG_EN_AA], 0x00)
                self.assertEqual(fake_spi.regs[drv.REG_RX_PW_P0], 32)
                self.assertEqual(fake_spi.rx_addr_p0, b"\xAA\x00")
                self.assertEqual(fake_spi.rx_queue, [])

                # Deliver a live over-the-air ESB frame after entering sniffer mode
                fake_spi.rx_queue.append(frame)
                pkts = radio.sniff_esb_packets(max_frames=4)
                self.assertEqual(len(pkts), 1)
                self.assertEqual(pkts[0]["address"], "A1:B2:C3:D4:E5")
                state.tracker.record(pkts[0], now=100.0)
                self.assertEqual(len(state.tracker.entries()), 1)

                # Preamble flips 0xAA -> 0x55 when hop wraps around (LSByte-first -> b"\x55\x00")
                state.hop_idx = len(app.SNIFFER_HOP_CHANNELS) - 1
                state.step_sniffer_hop(radio)
                self.assertEqual(state.sniff_preamble, 0x55)
                self.assertEqual(fake_spi.rx_addr_p0, b"\x55\x00")

                # Single-channel LOCK mode also alternates preamble 0x55 -> 0xAA
                state.hop_enabled = False
                locked_ch = state.sniff_channel
                state.step_sniffer_hop(radio)
                self.assertEqual(state.sniff_channel, locked_ch)
                self.assertEqual(state.sniff_preamble, 0xAA)
                self.assertEqual(fake_spi.rx_addr_p0, b"\xAA\x00")

                # Pillow < 10.1 bitmap font anchor ValueError fallback renders cleanly
                class BitmapRejectDraw:
                    class _D:
                        def __init__(self, c):
                            self.c = c

                        def text(self, xy, text, anchor=None, **kw):
                            if anchor is not None:
                                raise ValueError("Only supported for TrueType fonts")
                            self.c.texts.append(str(text))

                        def rectangle(self, box, **kw):
                            self.c.rects.append(box)

                    @classmethod
                    def Draw(cls, c):
                        return cls._D(c)

                fb_img = app.render_sniffer_frame(
                    state, 128, 128, image_mod=FakeImageMod, draw_mod=BitmapRejectDraw
                )
                self.assertTrue(any("OK:SPEC" in t for t in fb_img.texts))

                # Export JSON loot
                out = state.tracker.export_json(tmp)
                data = json.loads(pathlib.Path(out).read_text(encoding="utf-8"))
                self.assertEqual(data["mode"], "passive_0tx_esb_sniffer")
                self.assertEqual(data["devices"][0]["address"], "A1:B2:C3:D4:E5")

                # Render both views at CardputerZero (320x170) & Waveshare (128x128)
                for w, h in ((320, 170), (128, 128)):
                    img_spec = app.render_spectrum_frame(
                        state, w, h, image_mod=FakeImageMod, draw_mod=FakeDrawMod
                    )
                    img_sniff = app.render_sniffer_frame(
                        state, w, h, image_mod=FakeImageMod, draw_mod=FakeDrawMod
                    )
                    self.assertEqual(img_spec.size, (w, h))
                    self.assertEqual(img_sniff.size, (w, h))
                    self.assertIn("nRF24 0-TX", img_spec.texts)
                    self.assertIn("2400", img_spec.texts)
                    self.assertIn("2525", img_spec.texts)
                    self.assertTrue(any("A1:B2:C3" in t for t in img_sniff.texts))


if __name__ == "__main__":
    unittest.main()
