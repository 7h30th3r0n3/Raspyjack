#!/usr/bin/env python3
"""Host-side unit & integration tests for PINGEQUA Hydra RF CC1101 support (PR-B1).

Covers:
  - Device Tree spi0 cs-gpios auto-detection (<0.2ms, symbols + fallback + phandle check)
  - Continuous 3-band BGS13SN8 RF switch truth table (zero (0,0) All-OFF dead zones)
  - CC1101 double-read PARTNUM/VERSION verification + immediate REG_IOCFG1=0x2E Hi-Z
  - ext_usb_gpio_fun=0 + ext_5v_out=1 power-on (never writes 0 on close) & C-01 BCM23 guard
  - libgpiod v1 (Bookworm) and v2 (Trixie) compatibility across open/capture/tx/detect
  - Dynamic argv[2] gdo0_pin forwarding to cc1101_tx + stub-compiled C boundary tests
  - setup_hydra_rf.sh sandbox enable/idempotent/disable rollback (preserves rpi-fw-uart)
  - RF_Hat_Selector same-topology instant switch vs cross-topology reboot state machine
"""

import json
import os
import pathlib
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import textwrap
import types
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from payloads import _cc1101_driver as drv
from payloads.hardware import RF_Hat_Selector as selector


# ---------------------------------------------------------------------------
# Fake SPI & libgpiod v1 / v2 fixtures
# ---------------------------------------------------------------------------

class FakeSpiDev:
    """In-memory TI CC1101 SPI responder recording every register write."""

    def __init__(self, partnum_seq=(0x00, 0x00), version_seq=(0x14, 0x14), rssi_raw=0x10):
        self.partnum_seq = list(partnum_seq)
        self.version_seq = list(version_seq)
        self.rssi_raw = rssi_raw
        self.opened = None
        self.closed = False
        self.writes = []
        self.strobes = []
        self.regs = {}
        self.max_speed_hz = 0
        self.mode = 0

    def open(self, bus, cs):
        self.opened = (bus, cs)

    def close(self):
        self.closed = True

    def xfer2(self, data):
        cmd = data[0]
        if len(data) == 1:
            self.strobes.append(cmd)
            return [0x00]
        if cmd & 0xC0 == 0xC0:
            addr = cmd & 0x3F
            if addr == drv.REG_PARTNUM:
                val = self.partnum_seq.pop(0) if len(self.partnum_seq) > 1 else self.partnum_seq[0]
                return [0x00, val]
            if addr == drv.REG_VERSION:
                val = self.version_seq.pop(0) if len(self.version_seq) > 1 else self.version_seq[0]
                return [0x00, val]
            if addr == drv.REG_RSSI:
                return [0x00, self.rssi_raw]
            return [0x00, self.regs.get(addr, 0x00)]
        if cmd & 0x80 == 0x80:
            addr = cmd & 0x3F
            return [0x00, self.regs.get(addr, 0x00)]
        if cmd & 0x40 == 0x40:
            addr = cmd & 0x3F
            self.writes.append((addr, list(data[1:])))
            return [0x00] * len(data)
        addr = cmd & 0x3F
        self.regs[addr] = data[1]
        self.writes.append((addr, data[1]))
        return [0x00, 0x00]


def make_fake_gpiod_v2(edge_events=()):
    """Build a realistic libgpiod v2 mock module recording all line ops."""
    log = {"requested": [], "set_values": [], "released": 0, "closed": 0}

    class Value:
        INACTIVE = 0
        ACTIVE = 1

    class Direction:
        INPUT = "in"
        OUTPUT = "out"

    class Edge:
        BOTH = "both"

    class EdgeEventType:
        RISING_EDGE = 1
        FALLING_EDGE = 2

    class EdgeEvent:
        Type = EdgeEventType

        def __init__(self, ts_ns, rising):
            self.timestamp_ns = ts_ns
            self.event_type = EdgeEventType.RISING_EDGE if rising else EdgeEventType.FALLING_EDGE

    class LineSettings:
        def __init__(self, direction=None, output_value=None, edge_detection=None):
            self.direction = direction
            self.output_value = output_value
            self.edge_detection = edge_detection

    class Request:
        def __init__(self, config, consumer):
            self.config = config
            self.consumer = consumer
            self._events = [EdgeEvent(ts, r) for ts, r in edge_events]

        def set_value(self, line, val):
            log["set_values"].append((line, int(val == Value.ACTIVE)))

        def wait_edge_events(self, timeout=0.05):
            return bool(self._events)

        def read_edge_events(self):
            evs = list(self._events)
            self._events.clear()
            return evs

        def release(self):
            log["released"] += 1

    class Chip:
        def __init__(self, path):
            self.path = path

        def request_lines(self, config, consumer=""):
            log["requested"].append((consumer, sorted(config.keys())))
            return Request(config, consumer)

        def close(self):
            log["closed"] += 1

    mod = types.SimpleNamespace(
        Chip=Chip,
        LineSettings=LineSettings,
        EdgeEvent=EdgeEvent,
        line=types.SimpleNamespace(Value=Value, Direction=Direction, Edge=Edge),
    )
    return mod, log


def make_fake_gpiod_v1(edge_events=()):
    """Build a realistic libgpiod v1 (Bookworm) mock module recording all line ops."""
    log = {"requested": [], "set_values": [], "released": 0, "closed": 0}

    class LineEvent:
        RISING_EDGE = 1
        FALLING_EDGE = 2

        def __init__(self, ts_ns, rising):
            self.sec = ts_ns // 1_000_000_000
            self.nsec = ts_ns % 1_000_000_000
            self.type = self.RISING_EDGE if rising else self.FALLING_EDGE

    class Line:
        def __init__(self, pin):
            self.pin = pin
            self._events = [LineEvent(ts, r) for ts, r in edge_events]

        def request(self, consumer="", type=0, default_val=0):
            log["requested"].append((consumer, self.pin, type, default_val))

        def set_value(self, val):
            log["set_values"].append((self.pin, int(val)))

        def event_wait(self, sec=0, nsec=0):
            return bool(self._events)

        def event_read(self):
            return self._events.pop(0)

        def release(self):
            log["released"] += 1

    class Chip:
        def __init__(self, path):
            self.path = path

        def get_line(self, pin):
            return Line(pin)

        def close(self):
            log["closed"] += 1

    mod = types.SimpleNamespace(
        Chip=Chip,
        LineEvent=LineEvent,
        LINE_REQ_DIR_OUT=2,
        LINE_REQ_EV_BOTH_EDGES=5,
    )
    return mod, log


def write_dt_cs_gpios(dt_root, cs1_pin, ph0=0x00000010, ph1=0x00000010, use_symbol=True):
    """Populate a fake /proc/device-tree layout with spi0 cs-gpios."""
    dt = pathlib.Path(dt_root)
    if use_symbol:
        sym_dir = dt / "__symbols__"
        sym_dir.mkdir(parents=True, exist_ok=True)
        (sym_dir / "spi0").write_bytes(b"/soc/spi@7e204000\x00")
    spi_dir = dt / "soc" / "spi@7e204000"
    spi_dir.mkdir(parents=True, exist_ok=True)
    raw = struct.pack(">IIIIII", ph0, 8, 1, ph1, cs1_pin, 1)
    (spi_dir / "cs-gpios").write_bytes(raw)


# ---------------------------------------------------------------------------
# Test suites
# ---------------------------------------------------------------------------

class DeviceTreeDetectionTests(unittest.TestCase):
    def test_reads_cs1_via_symbols_hydra_and_default(self):
        with tempfile.TemporaryDirectory() as td:
            write_dt_cs_gpios(td, cs1_pin=14, use_symbol=True)
            self.assertEqual(drv.read_spi0_cs1_gpio(td), 14)
            hw = drv.resolve_hat_hardware(dt_root=td, conf_paths=())
            self.assertEqual(hw["topology"], "hydra_rf")
            self.assertEqual(hw["gdo0_line"], 7)
            self.assertEqual(hw["rf_sw0_line"], 15)
            self.assertIsNone(hw["power_line"])
            self.assertEqual(hw["profile"], "hydra_424")
            self.assertEqual(hw["default_mhz"], 433.92)
            self.assertFalse(hw["overlay_mismatch"])

        with tempfile.TemporaryDirectory() as td:
            write_dt_cs_gpios(td, cs1_pin=7, use_symbol=False)
            self.assertEqual(drv.read_spi0_cs1_gpio(td), 7)
            hw = drv.resolve_hat_hardware(dt_root=td, conf_paths=())
            self.assertEqual(hw["topology"], "default")
            self.assertEqual(hw["gdo0_line"], 15)
            self.assertEqual(hw["rf_sw0_line"], 14)
            self.assertEqual(hw["power_line"], 26)
            self.assertEqual(hw["profile"], "m5_cap")

    def test_rejects_mismatched_phandle_and_truncated_blob(self):
        with tempfile.TemporaryDirectory() as td:
            write_dt_cs_gpios(td, cs1_pin=14, ph0=0x10, ph1=0x20, use_symbol=True)
            self.assertIsNone(drv.read_spi0_cs1_gpio(td))

        with tempfile.TemporaryDirectory() as td:
            spi_dir = pathlib.Path(td) / "soc" / "spi@7e204000"
            spi_dir.mkdir(parents=True)
            (spi_dir / "cs-gpios").write_bytes(b"\x00" * 16)
            self.assertIsNone(drv.read_spi0_cs1_gpio(td))

    def test_gui_conf_band_and_overlay_mismatch_hint(self):
        with tempfile.TemporaryDirectory() as td:
            conf = pathlib.Path(td) / "gui_conf.json"
            conf.write_text(json.dumps({"RF_HAT": {"profile": "hydra_824", "band": 824}}))

            dt_hydra = pathlib.Path(td) / "dt_hydra"
            write_dt_cs_gpios(dt_hydra, cs1_pin=14)
            hw_ok = drv.resolve_hat_hardware(dt_root=str(dt_hydra), conf_paths=(str(conf),))
            self.assertEqual(hw_ok["profile"], "hydra_824")
            self.assertAlmostEqual(hw_ok["default_mhz"], 868.35)
            self.assertEqual(hw_ok["scan_window"], (863.0, 870.0))
            self.assertFalse(hw_ok["overlay_mismatch"])

            dt_default = pathlib.Path(td) / "dt_default"
            write_dt_cs_gpios(dt_default, cs1_pin=7)
            hw_mis = drv.resolve_hat_hardware(dt_root=str(dt_default), conf_paths=(str(conf),))
            self.assertTrue(hw_mis["overlay_mismatch"])


class ContinuousRfSwitchTests(unittest.TestCase):
    def test_continuous_truth_table_no_all_off_dead_zones(self):
        cases = [
            (300.0, (0, 0x6F)),
            (315.0, (0, 0x6F)),
            (359.99, (0, 0x6F)),
            (360.0, (1, 0x2F)),
            (375.0, (1, 0x2F)),   # previously fell into (0,0) dead zone
            (433.92, (1, 0x2F)),
            (500.0, (1, 0x2F)),   # previously fell into (0,0) dead zone
            (600.0, (1, 0x2F)),
            (600.01, (1, 0x6F)),
            (750.0, (1, 0x6F)),   # previously fell into (0,0) dead zone
            (868.35, (1, 0x6F)),
            (915.0, (1, 0x6F)),
            (928.0, (1, 0x6F)),
        ]
        for freq, expected in cases:
            got = drv.rf_switch_state_for_freq(freq)
            self.assertEqual(got, expected, f"freq={freq} MHz")
            # Never emit BGS13SN8 All-OFF state (SW0=0, SW1=0 -> IOCFG2=0x2F)
            self.assertNotEqual(got, (0, 0x2F), f"All-OFF blind spot at {freq} MHz")


class DriverLifecycleAndGpiodTests(unittest.TestCase):
    def _setup_sysfs(self, td, initial_5v="0"):
        ext5v = pathlib.Path(td) / "ext_5v_out"
        ext_usb = pathlib.Path(td) / "ext_usb_gpio_fun"
        ext5v.write_text(initial_5v)
        ext_usb.write_text("1")
        return str(ext5v), str(ext_usb)

    def test_hydra_open_double_read_iocfg1_hiz_and_no_power_off_zero(self):
        with tempfile.TemporaryDirectory() as td:
            write_dt_cs_gpios(td, cs1_pin=14)
            conf = pathlib.Path(td) / "gui_conf.json"
            conf.write_text(json.dumps({"RF_HAT": {"profile": "hydra_924", "band": 924}}))
            ext5v, ext_usb = self._setup_sysfs(td, initial_5v="0")

            fake_spi = FakeSpiDev(partnum_seq=(0x00, 0x00), version_seq=(0x14, 0x14))
            fake_gpiod, glog = make_fake_gpiod_v2()

            with mock.patch.object(drv, "spidev", types.SimpleNamespace(SpiDev=lambda: fake_spi)), \
                 mock.patch.object(drv, "SPIDEV_OK", True), \
                 mock.patch.object(drv, "gpiod", fake_gpiod), \
                 mock.patch.object(drv, "GPIOD_OK", True), \
                 mock.patch.object(drv, "_EXT_5V_PATH", ext5v), \
                 mock.patch.object(drv, "_EXT_USB_FUN_PATH", ext_usb), \
                 mock.patch.object(drv.time, "sleep", return_value=None), \
                 mock.patch.dict(os.environ, {"RJ_CC1101_TRANSPORT": "spi"}):
                radio = drv.CC1101(dt_root=td, conf_paths=(str(conf),))
                self.assertTrue(radio.open())
                self.assertEqual(radio.hat_topology, "hydra_rf")
                self.assertEqual(radio.hat_profile, "hydra_924")
                self.assertAlmostEqual(radio.default_mhz, 915.0)
                self.assertEqual(radio._gdo0_line, 7)
                self.assertEqual(radio._rf_sw0_line, 15)
                self.assertIsNone(radio._power_line)

                # ext_usb_gpio_fun=0 and ext_5v_out=1 must be set
                self.assertEqual(pathlib.Path(ext_usb).read_text(), "0")
                self.assertEqual(pathlib.Path(ext5v).read_text(), "1")

                # Hydra must NOT drive BCM26 (M5 Cap POWER_EN) or BCM23 (C-01)
                requested_pins = [p for _, pins in glog["requested"] for p in pins]
                self.assertEqual(requested_pins, [15])
                self.assertNotIn(26, requested_pins)
                self.assertNotIn(23, requested_pins)

                # REG_IOCFG1=0x2E must be the very first register write right after chip ID verification
                self.assertEqual(fake_spi.writes[0], (drv.REG_IOCFG1, 0x2E))
                self.assertEqual(fake_spi.regs[drv.REG_IOCFG1], 0x2E)
                self.assertEqual(fake_spi.regs[drv.REG_IOCFG2], 0x6F)  # 915 MHz

                radio.close()
                # Never write 0 to ext_5v_out on close!
                self.assertEqual(pathlib.Path(ext5v).read_text(), "1")

    def test_open_rejects_bad_partnum_or_unstable_version_and_sets_hint(self):
        for part_seq, ver_seq in [
            ((0xFF, 0xFF), (0x14, 0x14)),
            ((0x00, 0x01), (0x14, 0x14)),
            ((0x00, 0x00), (0x14, 0x04)),
            ((0x00, 0x00), (0x00, 0x00)),
            ((0x00, 0x00), (0xFF, 0xFF)),
        ]:
            with tempfile.TemporaryDirectory() as td:
                write_dt_cs_gpios(td, cs1_pin=7)
                conf = pathlib.Path(td) / "gui_conf.json"
                conf.write_text(json.dumps({"RF_HAT": {"profile": "hydra_424"}}))
                ext5v, ext_usb = self._setup_sysfs(td, initial_5v="1")
                fake_spi = FakeSpiDev(partnum_seq=part_seq, version_seq=ver_seq)
                fake_gpiod, _ = make_fake_gpiod_v2()

                with mock.patch.object(drv, "spidev", types.SimpleNamespace(SpiDev=lambda: fake_spi)), \
                     mock.patch.object(drv, "SPIDEV_OK", True), \
                     mock.patch.object(drv, "gpiod", fake_gpiod), \
                     mock.patch.object(drv, "GPIOD_OK", True), \
                     mock.patch.object(drv, "_EXT_5V_PATH", ext5v), \
                     mock.patch.object(drv, "_EXT_USB_FUN_PATH", ext_usb), \
                     mock.patch.object(drv.time, "sleep", return_value=None), \
                     mock.patch.dict(os.environ, {"RJ_CC1101_TRANSPORT": "spi"}):
                    radio = drv.CC1101(dt_root=td, conf_paths=(str(conf),))
                    self.assertFalse(radio.open())
                    self.assertIn("RF_Hat_Selector", radio.last_error_hint)
                    self.assertIn("reboot", radio.last_error_hint.lower())

    def test_c01_forbids_bcm23_output_request(self):
        fake_gpiod, _ = make_fake_gpiod_v2()
        with mock.patch.object(drv, "gpiod", fake_gpiod), \
             mock.patch.object(drv, "GPIOD_OK", True):
            with self.assertRaises(ValueError):
                drv._GpioAdapter.request_outputs("/dev/gpiochip0", {23: True}, consumer="bad")

    def test_libgpiod_v1_bookworm_full_path(self):
        with tempfile.TemporaryDirectory() as td:
            write_dt_cs_gpios(td, cs1_pin=14)
            ext5v, ext_usb = self._setup_sysfs(td, initial_5v="1")
            fake_spi = FakeSpiDev(partnum_seq=(0x00, 0x00), version_seq=(0x14, 0x14))
            t0 = 1_000_000_000
            edges = [(t0, True), (t0 + 400_000, False), (t0 + 1_200_000, True)]
            fake_gpiod_v1, glog = make_fake_gpiod_v1(edge_events=edges)

            with mock.patch.object(drv, "spidev", types.SimpleNamespace(SpiDev=lambda: fake_spi)), \
                 mock.patch.object(drv, "SPIDEV_OK", True), \
                 mock.patch.object(drv, "gpiod", fake_gpiod_v1), \
                 mock.patch.object(drv, "GPIOD_OK", True), \
                 mock.patch.object(drv, "_EXT_5V_PATH", ext5v), \
                 mock.patch.object(drv, "_EXT_USB_FUN_PATH", ext_usb), \
                 mock.patch.object(drv.time, "sleep", return_value=None), \
                 mock.patch.dict(os.environ, {"RJ_CC1101_TRANSPORT": "spi"}):
                radio = drv.CC1101(dt_root=td, conf_paths=())
                self.assertTrue(radio.open())
                radio.set_frequency(315.0)
                self.assertIn((15, 0), glog["set_values"])
                radio.set_frequency(868.35)
                self.assertIn((15, 1), glog["set_values"])

                pulses = radio.capture_raw(duration_s=0.05, rssi_gate=False, silence_s=0.02)
                self.assertTrue(any(p == 400 for p in pulses), f"unexpected pulses={pulses}")

                ok_tx = radio._send_pulses_gpiod([350, -350], repeat=1)
                self.assertTrue(ok_tx)
                # GDO0 for Hydra RF must be BCM7
                self.assertIn((7, 1), glog["set_values"])
                self.assertIn((7, 0), glog["set_values"])
                radio.close()

    def test_send_pulses_native_passes_dynamic_gdo0_argv2(self):
        for cs1_pin, expected_gdo0 in [(14, "7"), (7, "15")]:
            with tempfile.TemporaryDirectory() as td:
                write_dt_cs_gpios(td, cs1_pin=cs1_pin)
                radio = drv.CC1101(dt_root=td, conf_paths=())
                radio._spi = FakeSpiDev()
                captured_cmd = []

                def fake_run(cmd, **kwargs):
                    captured_cmd.append(cmd)
                    return types.SimpleNamespace(returncode=0)

                with mock.patch("shutil.which", return_value="/usr/local/bin/cc1101_tx"), \
                     mock.patch("subprocess.run", side_effect=fake_run), \
                     mock.patch.object(drv.time, "sleep", return_value=None):
                    self.assertTrue(radio._send_pulses_native([300, -300], repeat=3))
                self.assertEqual(captured_cmd[0], ["/usr/local/bin/cc1101_tx", "3", expected_gdo0])

    def test_detect_hat_hydra_skips_bcm26_and_writes_iocfg1_hiz(self):
        with tempfile.TemporaryDirectory() as td:
            write_dt_cs_gpios(td, cs1_pin=14)
            ext5v, ext_usb = self._setup_sysfs(td, initial_5v="0")
            fake_spi = FakeSpiDev(partnum_seq=(0x00, 0x00), version_seq=(0x14, 0x14))
            fake_gpiod, glog = make_fake_gpiod_v2()

            orig_exists = os.path.exists

            def fake_exists(p):
                if p == "/dev/spidev0.1":
                    return True
                return orig_exists(p)

            with mock.patch.object(drv, "spidev", types.SimpleNamespace(SpiDev=lambda: fake_spi)), \
                 mock.patch.object(drv, "SPIDEV_OK", True), \
                 mock.patch.object(drv, "gpiod", fake_gpiod), \
                 mock.patch.object(drv, "GPIOD_OK", True), \
                 mock.patch.object(drv, "_EXT_5V_PATH", ext5v), \
                 mock.patch.object(drv, "_EXT_USB_FUN_PATH", ext_usb), \
                 mock.patch.object(drv.os.path, "exists", side_effect=fake_exists), \
                 mock.patch.object(drv.time, "sleep", return_value=None):
                self.assertTrue(drv.CC1101.detect_hat(dt_root=td, conf_paths=()))
                self.assertEqual(pathlib.Path(ext_usb).read_text(), "0")
                self.assertEqual(pathlib.Path(ext5v).read_text(), "1")
                self.assertEqual(glog["requested"], [])
                self.assertIn((drv.REG_IOCFG1, 0x2E), fake_spi.writes)

    def test_open_fails_closed_when_gpio_busy(self):
        with tempfile.TemporaryDirectory() as td:
            write_dt_cs_gpios(td, cs1_pin=14)
            ext5v, ext_usb = self._setup_sysfs(td, initial_5v="1")
            fake_spi = FakeSpiDev()
            fake_gpiod, _ = make_fake_gpiod_v2()

            with mock.patch.object(drv, "spidev", types.SimpleNamespace(SpiDev=lambda: fake_spi)), \
                 mock.patch.object(drv, "SPIDEV_OK", True), \
                 mock.patch.object(drv, "gpiod", fake_gpiod), \
                 mock.patch.object(drv, "GPIOD_OK", True), \
                 mock.patch.object(drv, "_EXT_5V_PATH", ext5v), \
                 mock.patch.object(drv, "_EXT_USB_FUN_PATH", ext_usb), \
                 mock.patch.object(drv._GpioAdapter, "request_outputs", side_effect=OSError("Device or resource busy")), \
                 mock.patch.dict(os.environ, {"RJ_CC1101_TRANSPORT": "spi"}):
                radio = drv.CC1101(dt_root=td, conf_paths=())
                self.assertFalse(radio.open())
                self.assertIn("BCM15", radio.last_error_hint)
                self.assertIn("busy", radio.last_error_hint.lower())


class Cc1101TxCStubTests(unittest.TestCase):
    """Compile scripts/cc1101_tx.c against a stub libgpiod v2 header and verify all 6 pin uses."""

    @classmethod
    def setUpClass(cls):
        cc = shutil.which("cc") or shutil.which("gcc")
        if not cc:
            raise unittest.SkipTest("No C compiler available")
        cls._tmpdir = tempfile.TemporaryDirectory()
        td = pathlib.Path(cls._tmpdir.name)

        # Minimal stub gpiod.h logging every requested offset & set_value offset
        (td / "gpiod.h").write_text(textwrap.dedent("""\
            #ifndef STUB_GPIOD_H
            #define STUB_GPIOD_H
            #include <stdio.h>
            #include <stdlib.h>
            struct gpiod_chip { int dummy; };
            struct gpiod_line_settings { int dir; int val; };
            struct gpiod_line_config { unsigned int offset; };
            struct gpiod_request_config { const char *consumer; };
            struct gpiod_line_request { unsigned int offset; };
            enum gpiod_line_direction { GPIOD_LINE_DIRECTION_OUTPUT = 1 };
            enum gpiod_line_value { GPIOD_LINE_VALUE_INACTIVE = 0, GPIOD_LINE_VALUE_ACTIVE = 1 };

            static inline struct gpiod_chip *gpiod_chip_open(const char *p) {
                (void)p;
                return (struct gpiod_chip *)calloc(1, sizeof(struct gpiod_chip));
            }
            static inline void gpiod_chip_close(struct gpiod_chip *c) { free(c); }
            static inline struct gpiod_line_settings *gpiod_line_settings_new(void) {
                return (struct gpiod_line_settings *)calloc(1, sizeof(struct gpiod_line_settings));
            }
            static inline void gpiod_line_settings_set_direction(struct gpiod_line_settings *s, int d) { s->dir = d; }
            static inline void gpiod_line_settings_set_output_value(struct gpiod_line_settings *s, int v) { s->val = v; }
            static inline void gpiod_line_settings_free(struct gpiod_line_settings *s) { free(s); }
            static inline struct gpiod_line_config *gpiod_line_config_new(void) {
                return (struct gpiod_line_config *)calloc(1, sizeof(struct gpiod_line_config));
            }
            static inline int gpiod_line_config_add_line_settings(
                struct gpiod_line_config *c, const unsigned int *offsets, size_t n, struct gpiod_line_settings *s) {
                (void)n; (void)s;
                c->offset = offsets[0];
                printf("REQ:%u\\n", offsets[0]);
                return 0;
            }
            static inline void gpiod_line_config_free(struct gpiod_line_config *c) { free(c); }
            static inline struct gpiod_request_config *gpiod_request_config_new(void) {
                return (struct gpiod_request_config *)calloc(1, sizeof(struct gpiod_request_config));
            }
            static inline void gpiod_request_config_set_consumer(struct gpiod_request_config *r, const char *n) { r->consumer = n; }
            static inline void gpiod_request_config_free(struct gpiod_request_config *r) { free(r); }
            static inline struct gpiod_line_request *gpiod_chip_request_lines(
                struct gpiod_chip *chip, struct gpiod_request_config *rc, struct gpiod_line_config *lc) {
                (void)chip; (void)rc;
                struct gpiod_line_request *req = (struct gpiod_line_request *)calloc(1, sizeof(struct gpiod_line_request));
                req->offset = lc->offset;
                return req;
            }
            static inline int gpiod_line_request_set_value(
                struct gpiod_line_request *req, unsigned int offset, enum gpiod_line_value val) {
                (void)req;
                printf("SET:%u=%d\\n", offset, (int)val);
                return 0;
            }
            static inline void gpiod_line_request_release(struct gpiod_line_request *r) { free(r); }
            #ifndef SCHED_FIFO
            #define SCHED_FIFO 1
            #endif
            #ifndef CLOCK_MONOTONIC_RAW
            #define CLOCK_MONOTONIC_RAW CLOCK_MONOTONIC
            #endif
            #ifdef __APPLE__
            #include <sched.h>
            static inline int stub_sched_setscheduler(int pid, int pol, const struct sched_param *p) {
                (void)pid; (void)pol; (void)p; return 0;
            }
            #define sched_setscheduler stub_sched_setscheduler
            #endif
            #endif
        """))

        cls._bin = str(td / "cc1101_tx_stub")
        src = str(ROOT / "scripts" / "cc1101_tx.c")
        proc = subprocess.run(
            [cc, "-Wall", "-Wextra", "-O1", f"-I{td}", src, "-o", cls._bin],
            capture_output=True, text=True,
        )
        if proc.returncode != 0:
            raise AssertionError(f"cc1101_tx.c stub compile failed:\n{proc.stderr}")

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "_tmpdir"):
            cls._tmpdir.cleanup()

    def test_all_six_sites_use_argv2_including_separator_path(self):
        # Same-polarity start & end (-10, 10, -10) with repeat=2 hits ALL 6 pin sites:
        # 1) offset in request_lines, 2) pulse loop set_value, 3) end-of-frame INACTIVE,
        # 4) separator ACTIVE, 5) separator INACTIVE, 6) final cleanup INACTIVE.
        proc = subprocess.run(
            [self._bin, "2", "7"],
            input="-10\n10\n-10\n---\n",
            capture_output=True, text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
        self.assertIn("REQ:7", lines)
        set_lines = [ln for ln in lines if ln.startswith("SET:")]
        # 2 repeats * 3 pulses + 2 frame-ends + 2 separator edges + 1 final = 11 SET calls
        self.assertEqual(len(set_lines), 11, f"unexpected SET trace: {set_lines}")
        for ln in set_lines:
            self.assertTrue(ln.startswith("SET:7="), f"hardcoded pin leaked: {ln}")

    def test_default_pin_and_bounds(self):
        proc = subprocess.run([self._bin, "1"], input="10\n-10\n---\n", capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("REQ:15", proc.stdout)
        self.assertIn("SET:15=1", proc.stdout)

        for valid_pin in ("2", "27"):
            p = subprocess.run([self._bin, "1", valid_pin], input="10\n---\n", capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, f"valid pin {valid_pin} failed: {p.stderr}")
            self.assertIn(f"REQ:{valid_pin}", p.stdout)

        for bad_pin in ("1", "28", "0", "-5", "7abc", "", "23", "8", "9", "10", "11"):
            p = subprocess.run([self._bin, "1", bad_pin], input="10\n---\n", capture_output=True, text=True)
            self.assertEqual(p.returncode, 2, f"bad/forbidden pin {bad_pin!r} must exit 2, got {p.returncode}")
            if bad_pin == "23":
                self.assertIn("BCM23", p.stderr)


class SetupScriptAndSelectorTests(unittest.TestCase):
    def _make_fake_dtc(self, td):
        dtc = pathlib.Path(td) / "fake_dtc"
        dtc.write_text("#!/usr/bin/env bash\n"
                       "out=''\n"
                       "while [[ $# -gt 0 ]]; do\n"
                       "  if [[ \"$1\" == '-o' ]]; then out=\"$2\"; shift 2; continue; fi\n"
                       "  shift\n"
                       "done\n"
                       "printf 'FAKE_DTBO' > \"$out\"\n")
        dtc.chmod(dtc.stat().st_mode | stat.S_IEXEC)
        return str(dtc)

    def test_setup_hydra_rf_enable_idempotent_and_disable_exact_rollback(self):
        script = str(ROOT / "scripts" / "setup_hydra_rf.sh")
        with tempfile.TemporaryDirectory() as td:
            cfg = pathlib.Path(td) / "config.txt"
            orig_cfg = (
                "# Raspberry Pi config\n"
                "dtparam=spi=on\n"
                "dtoverlay=rpi-fw-uart,tx=7,rx=22\n"
                "enable_uart=1\n"
            )
            cfg.write_text(orig_cfg)
            overlays = pathlib.Path(td) / "overlays"
            gui_conf = pathlib.Path(td) / "gui_conf.json"
            gui_conf.write_text(json.dumps({"DISPLAY": {"type": "CARDPUTER_320"}}))
            os.chmod(gui_conf, 0o644)
            state_dir = pathlib.Path(td) / "state"
            fake_dtc = self._make_fake_dtc(td)

            env = dict(os.environ)
            env.update({
                "RJ_BOOT_CONFIG": str(cfg),
                "RJ_OVERLAYS_DIR": str(overlays),
                "RJ_GUI_CONF": str(gui_conf),
                "RJ_STATE_DIR": str(state_dir),
                "RJ_DTC_BIN": fake_dtc,
                "RJ_SKIP_SYSTEMCTL": "1",
            })

            # 1) Enable 824
            p1 = subprocess.run(["bash", script, "--enable", "824", "--no-reboot"],
                                env=env, capture_output=True, text=True)
            self.assertEqual(p1.returncode, 0, p1.stderr)
            self.assertTrue((overlays / "hydra-rf-cardputerzero.dtbo").is_file())
            self.assertEqual((state_dir / "config.txt.pre-hydra.bak").read_text(), orig_cfg)
            txt1 = cfg.read_text()
            self.assertIn("dtoverlay=hydra-rf-cardputerzero", txt1)
            self.assertIn("# [HYDRA_RF_DISABLED] dtoverlay=rpi-fw-uart,tx=7,rx=22", txt1)
            self.assertEqual(json.loads(gui_conf.read_text())["RF_HAT"]["profile"], "hydra_824")
            self.assertEqual(json.loads(gui_conf.read_text())["DISPLAY"]["type"], "CARDPUTER_320")

            # 2) Repeated enable 924 must stay idempotent and keep original backup
            p2 = subprocess.run(["bash", script, "--enable", "924", "--no-reboot"],
                                env=env, capture_output=True, text=True)
            self.assertEqual(p2.returncode, 0, p2.stderr)
            txt2 = cfg.read_text()
            self.assertEqual(txt2.count("dtoverlay=hydra-rf-cardputerzero"), 1)
            self.assertEqual(txt2.count("# [HYDRA_RF_DISABLED] "), 1)
            self.assertEqual((state_dir / "config.txt.pre-hydra.bak").read_text(), orig_cfg)
            self.assertEqual(json.loads(gui_conf.read_text())["RF_HAT"]["profile"], "hydra_924")

            # 3) Disable must restore exact config.txt (including rpi-fw-uart for Scout Cap)
            p3 = subprocess.run(["bash", script, "--disable", "--no-reboot"],
                                env=env, capture_output=True, text=True)
            self.assertEqual(p3.returncode, 0, p3.stderr)
            self.assertEqual(cfg.read_text(), orig_cfg)
            self.assertEqual(json.loads(gui_conf.read_text())["RF_HAT"]["profile"], "default")

            # 4) Repeated disable must stay idempotent
            p4 = subprocess.run(["bash", script, "--disable", "--no-reboot"],
                                env=env, capture_output=True, text=True)
            self.assertEqual(p4.returncode, 0, p4.stderr)
            self.assertEqual(cfg.read_text(), orig_cfg)

            # 5) Invalid band must fail with exit 2
            p5 = subprocess.run(["bash", script, "--enable", "500", "--no-reboot"],
                                env=env, capture_output=True, text=True)
            self.assertEqual(p5.returncode, 2)

            # 6) Preserves file mode (0o644 and non-default 0o640) regardless of host umask
            self.assertEqual(os.stat(gui_conf).st_mode & 0o777, 0o644)
            os.chmod(gui_conf, 0o640)
            p_mode = subprocess.run(["bash", script, "--enable", "824", "--no-reboot"],
                                    env=env, capture_output=True, text=True)
            self.assertEqual(p_mode.returncode, 0, p_mode.stderr)
            self.assertEqual(os.stat(gui_conf).st_mode & 0o777, 0o640)
            os.chmod(gui_conf, 0o644)

            # 7) Switching --cs2-gpiospi -> native gpio22 invalidates dtbo cache
            env_gp = dict(env, RJ_FORCE_GPIOSPI="1")
            p6 = subprocess.run(["bash", script, "--enable", "424", "--cs2-gpiospi", "--no-reboot"],
                                env=env_gp, capture_output=True, text=True)
            self.assertEqual(p6.returncode, 0, p6.stderr)
            self.assertEqual((state_dir / "dtbo.variant").read_text().strip(), "gpiospi")
            p7 = subprocess.run(["bash", script, "--enable", "424", "--no-reboot"],
                                env=env, capture_output=True, text=True)
            self.assertEqual(p7.returncode, 0, p7.stderr)
            self.assertEqual((state_dir / "dtbo.variant").read_text().strip(), "gpio22")

            # 8) Unclosed MANAGED_BEGIN must fail closed and preserve config.txt untouched
            unclosed_cfg = pathlib.Path(td) / "config_unclosed.txt"
            unclosed_text = (
                "dtparam=spi=on\n"
                "# >>> RASPYJACK HYDRA RF MANAGED BLOCK >>>\n"
                "dtoverlay=hydra-rf-cardputerzero\n"
                "enable_uart=1\n"
            )
            unclosed_cfg.write_text(unclosed_text)
            p8 = subprocess.run(["bash", script, "--enable", "424", "--no-reboot"],
                                env=dict(env, RJ_BOOT_CONFIG=str(unclosed_cfg)),
                                capture_output=True, text=True)
            self.assertNotEqual(p8.returncode, 0)
            self.assertIn("unclosed", p8.stderr.lower())
            self.assertEqual(unclosed_cfg.read_text(), unclosed_text)

            # 9) Active dtoverlay=disable-bt / miniuart-bt must fail closed (BCM14 conflict)
            bt_cfg = pathlib.Path(td) / "config_bt.txt"
            bt_text = "dtparam=spi=on\ndtoverlay=disable-bt\n"
            bt_cfg.write_text(bt_text)
            p9 = subprocess.run(["bash", script, "--enable", "424", "--no-reboot"],
                                env=dict(env, RJ_BOOT_CONFIG=str(bt_cfg)),
                                capture_output=True, text=True)
            self.assertNotEqual(p9.returncode, 0)
            self.assertIn("disable-bt", p9.stderr)
            self.assertEqual(bt_cfg.read_text(), bt_text)

            # 10) Corrupt gui_conf.json must fail closed without clobbering existing file
            corrupt_gui = pathlib.Path(td) / "gui_corrupt.json"
            corrupt_gui.write_text("{broken json", encoding="utf-8")
            p10 = subprocess.run(["bash", script, "--enable", "424", "--no-reboot"],
                                 env=dict(env, RJ_GUI_CONF=str(corrupt_gui)),
                                 capture_output=True, text=True)
            self.assertNotEqual(p10.returncode, 0)
            self.assertEqual(corrupt_gui.read_text(encoding="utf-8"), "{broken json")

            # 11) stop_scout_sync2w_if_active must stop real sync2w_fast & scout_sync2w.py
            #     without killing unrelated test_scout_sync2w.py processes
            fake_proc = pathlib.Path(td) / "proc"
            fake_proc.mkdir()
            sleeper_c = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
            sleeper_py = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
            sleeper_unrelated = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
            try:
                for proc_obj, cmdline in (
                    (sleeper_c, b"/usr/local/bin/sync2w_fast\x00--pty\x00/run/ttySCOUT0\x00"),
                    (sleeper_py, b"python3\x00/root/Raspyjack/EXTENSIONS/scout_sync2w/scout_sync2w.py\x00"),
                    (sleeper_unrelated, b"python3\x00/tmp/test_scout_sync2w.py\x00"),
                ):
                    pdir = fake_proc / str(proc_obj.pid)
                    pdir.mkdir()
                    (pdir / "cmdline").write_bytes(cmdline)
                    (pdir / "stat").write_text(f"{proc_obj.pid} (proc) S 1 1 1 0 0\n")
                pid_file = pathlib.Path(td) / "scout_sync2w.pid"
                pid_file.write_text(f"{sleeper_c.pid}\n")
                p11 = subprocess.run(
                    ["bash", script, "--enable", "424", "--no-reboot"],
                    env=dict(env, RJ_PROC_ROOT=str(fake_proc), RJ_SYNC2W_PID_FILE=str(pid_file)),
                    capture_output=True, text=True,
                )
                self.assertEqual(p11.returncode, 0, p11.stderr)
                for proc_obj in (sleeper_c, sleeper_py):
                    try:
                        proc_obj.wait(timeout=1.5)
                    except subprocess.TimeoutExpired:
                        pass
                self.assertIsNotNone(sleeper_c.poll(), "sync2w_fast bridge was not stopped")
                self.assertIsNotNone(sleeper_py.poll(), "scout_sync2w.py bridge was not stopped")
                self.assertIsNone(sleeper_unrelated.poll(), "test_scout_sync2w.py was wrongly killed")
                self.assertFalse(pid_file.exists(), "stale scout_sync2w.pid was not removed")
            finally:
                for proc_obj in (sleeper_c, sleeper_py, sleeper_unrelated):
                    if proc_obj.poll() is None:
                        proc_obj.terminate()
                        try:
                            proc_obj.wait(timeout=2.0)
                        except subprocess.TimeoutExpired:
                            proc_obj.kill()
                            proc_obj.wait(timeout=2.0)

    def test_rf_hat_selector_same_topology_instant_vs_cross_topology_reboot(self):
        with tempfile.TemporaryDirectory() as td:
            conf = pathlib.Path(td) / "gui_conf.json"
            conf.write_text(json.dumps({"DISPLAY": {"type": "CARDPUTER_320"}}))
            os.chmod(conf, 0o644)

            # Same-topology Hydra switch: instant, zero script calls, no reboot
            dt_hydra = pathlib.Path(td) / "dt_hydra"
            write_dt_cs_gpios(dt_hydra, cs1_pin=14)
            calls = []

            def fake_runner(cmd, **kwargs):
                calls.append(cmd)
                return types.SimpleNamespace(returncode=0, stdout="", stderr="")

            res_inst = selector.apply_rf_hat_selection(
                "hydra_824", conf_path=str(conf), dt_root=str(dt_hydra), runner=fake_runner,
            )
            self.assertTrue(res_inst["ok"])
            self.assertFalse(res_inst["reboot_required"])
            self.assertEqual(calls, [])
            saved = json.loads(conf.read_text())
            self.assertEqual(saved["RF_HAT"]["profile"], "hydra_824")
            self.assertEqual(saved["DISPLAY"]["type"], "CARDPUTER_320")
            self.assertEqual(os.stat(conf).st_mode & 0o777, 0o644)
            os.chmod(conf, 0o640)
            res_mode = selector.apply_rf_hat_selection(
                "hydra_924", conf_path=str(conf), dt_root=str(dt_hydra), runner=fake_runner,
            )
            self.assertTrue(res_mode["ok"])
            self.assertEqual(os.stat(conf).st_mode & 0o777, 0o640)
            os.chmod(conf, 0o644)

            # Pending --disable then changing mind back to Hydra before reboot re-enables overlay
            conf.write_text(json.dumps({"RF_HAT": {"profile": "default", "band": 433, "topology": "default"}}))
            res_undo = selector.apply_rf_hat_selection(
                "hydra_424", conf_path=str(conf), dt_root=str(dt_hydra), runner=fake_runner,
            )
            self.assertTrue(res_undo["ok"])
            self.assertFalse(res_undo["reboot_required"])
            self.assertIn("--enable", calls[-1])

            # Cross-topology Hydra -> Default: invokes --disable --no-reboot & requires reboot
            res_dis = selector.apply_rf_hat_selection(
                "default", conf_path=str(conf), dt_root=str(dt_hydra), runner=fake_runner,
            )
            self.assertTrue(res_dis["ok"])
            self.assertTrue(res_dis["reboot_required"])
            self.assertIn("--disable", calls[-1])

            # Cross-topology Default -> Hydra 924: invokes --enable 924 & requires reboot
            dt_def = pathlib.Path(td) / "dt_def"
            write_dt_cs_gpios(dt_def, cs1_pin=7)
            res_en = selector.apply_rf_hat_selection(
                "hydra_924", conf_path=str(conf), dt_root=str(dt_def), runner=fake_runner,
            )
            self.assertTrue(res_en["ok"])
            self.assertTrue(res_en["reboot_required"])
            self.assertIn("--enable", calls[-1])
            self.assertIn("924", calls[-1])

            # Default DT pending-disable failure must propagate ok=False
            conf.write_text(json.dumps({"RF_HAT": {"profile": "hydra_924", "band": 924, "topology": "hydra_rf"}}))
            res_fail = selector.apply_rf_hat_selection(
                "default", conf_path=str(conf), dt_root=str(dt_def),
                runner=lambda cmd, **kw: types.SimpleNamespace(returncode=1, stdout="", stderr="disk ro"),
            )
            self.assertFalse(res_fail["ok"])
            self.assertIn("disk ro", res_fail["message"])

            # Corrupt gui_conf.json must fail closed in RF_Hat_Selector without wiping config
            bad_conf = pathlib.Path(td) / "bad_gui_conf.json"
            bad_conf.write_text("{corrupt", encoding="utf-8")
            res_corrupt = selector.apply_rf_hat_selection(
                "hydra_824", conf_path=str(bad_conf), dt_root=str(dt_hydra), runner=fake_runner,
            )
            self.assertFalse(res_corrupt["ok"])
            self.assertEqual(bad_conf.read_text(encoding="utf-8"), "{corrupt")


class OverlayAndSdrIntegrationContractTests(unittest.TestCase):
    def test_dts_overlay_pins_and_c01_safety(self):
        dts = (ROOT / "EXTENSIONS" / "hydra_rf" / "hydra-rf-cardputerzero.dts").read_text()
        self.assertIn("brcm,pins = <8 14>;", dts)
        self.assertIn("<&gpio 8 1>, <&gpio 14 1>, <&gpio 22 1>;", dts)
        self.assertIn("target = <&uart1>;", dts)
        self.assertIn('status = "disabled";', dts)
        # Never configure BCM23 as an output in the DT overlay
        self.assertNotIn("<&gpio 23", dts)

    def test_sdr_apps_wire_default_mhz_and_error_hint(self):
        for rel in (
            "payloads/sdr/cap_flipper_subghz.py",
            "payloads/sdr/cc1101_spectrum.py",
            "payloads/sdr/cc1101_chat.py",
        ):
            src = (ROOT / rel).read_text()
            self.assertIn("default_mhz", src, f"{rel} missing default_mhz linkage")
            self.assertIn("last_error_hint", src, f"{rel} missing last_error_hint linkage")


if __name__ == "__main__":
    unittest.main()
