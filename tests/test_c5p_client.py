#!/usr/bin/env python3
"""Host-side unit tests for PR-A1: C5+ v1.0 TSV client, GPS guards, and dual-band recon."""

import csv
from datetime import datetime, timezone
import errno
import os
from pathlib import Path
import re
import sys
import tempfile
from types import SimpleNamespace
from typing import List
import unittest
from unittest import mock
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from payloads import _c5p_client as c5p
from payloads import _gps_helper as gps_helper
from payloads.reconnaissance import c5_dualband_recon as recon


class FakeClock:
    def __init__(self, start=100.0, step=0.05):
        self.now = start
        self.step = step

    def __call__(self):
        val = self.now
        self.now += self.step
        return val


class FakeTransport:
    """In-memory line-oriented serial stub recording TX commands and serving RX lines."""

    def __init__(self, rx_lines=None, *, fileno_val=-1):
        self.rx_lines = [
            ln.encode("ascii") if isinstance(ln, str) else ln
            for ln in (rx_lines or [])
        ]
        self.tx_commands = []
        self.closed = False
        self._timeout = 0.25
        self.timeout_writes = 0
        self.dtr = None
        self.rts = None
        self.port = None
        self.opened = False
        self.events = []
        self._fileno = fileno_val

    @property
    def timeout(self):
        return self._timeout

    @timeout.setter
    def timeout(self, value):
        self._timeout = value
        self.timeout_writes += 1

    def open(self):
        self.events.append(("open", self.port, self.dtr, self.rts))
        self.opened = True

    def fileno(self):
        return self._fileno

    def reset_input_buffer(self):
        self.events.append(("reset_input_buffer",))

    def write(self, data):
        text = data.decode("ascii", errors="replace")
        self.tx_commands.append(text)
        self.events.append(("write", text))
        return len(data)

    def flush(self):
        self.events.append(("flush",))

    def readline(self):
        if self.rx_lines:
            return self.rx_lines.pop(0)
        return b""

    def close(self):
        self.closed = True
        self.events.append(("close",))


class TestC5PProtocolParsers(unittest.TestCase):
    def test_parse_hello_valid_and_invalid(self):
        hello = c5p.parse_hello_line("@OK\tC5P\t1.0\tESP32-C5\t2G,5G\r\n")
        self.assertEqual(hello, c5p.C5PHello("C5P", "1.0", "ESP32-C5", ("2G", "5G")))
        self.assertIsNone(c5p.parse_hello_line("@OK\tC5P\t1.0\tESP32-C5"))
        self.assertIsNone(c5p.parse_hello_line("@OK\tC5P\t1.0\tESP32-C5\t2G,5G\textra"))
        self.assertIsNone(c5p.parse_hello_line("@ok\tC5P\t1.0\tESP32-C5\t2G,5G"))
        self.assertIsNone(c5p.parse_hello_line("@OK\tC5P\t1.0\tESP32-C5\t,,,"))

    def test_parse_ident_generalized_gnss_and_extra_fields(self):
        ident = c5p.parse_ident_line(
            "@OK\tIDENT\tbrand=PINGEQUA,device=ScoutCap,rev=1.0,gnss=AT6668_115200,extra=foo=bar\n"
        )
        self.assertIsNotNone(ident)
        self.assertEqual(ident.brand, "PINGEQUA")
        self.assertEqual(ident.device, "ScoutCap")
        self.assertEqual(ident.rev, "1.0")
        self.assertEqual(ident.gnss, "AT6668_115200")
        self.assertEqual(ident.fields["extra"], "foo=bar")

        self.assertIsNone(c5p.parse_ident_line("@OK\tIDENT\t"))
        self.assertIsNone(c5p.parse_ident_line("@OK\tIDENT\tnoequals"))

    def test_parse_ap_2g_5g_hidden_and_reject_malformed(self):
        ap2 = c5p.parse_ap_line("@AP\taa:bb:cc:dd:ee:01\t6\t-62\tWPA2\tHome WiFi\n")
        self.assertIsNotNone(ap2)
        self.assertEqual(ap2.bssid, "AA:BB:CC:DD:EE:01")
        self.assertEqual(ap2.channel, 6)
        self.assertEqual(ap2.rssi, -62)
        self.assertEqual(ap2.enc, "WPA2")
        self.assertEqual(ap2.ssid, "Home WiFi")
        self.assertEqual(ap2.band, "2G")

        ap5 = c5p.parse_ap_line("@AP\t11:22:33:44:55:66\t149\t-54\tWPA3\t\n")
        self.assertIsNotNone(ap5)
        self.assertEqual(ap5.band, "5G")
        self.assertEqual(ap5.ssid, "")

        # Reject bad MAC, out-of-range channel/rssi, missing columns
        self.assertIsNone(c5p.parse_ap_line("@AP\tNOT_A_MAC\t36\t-50\tWPA2\tLab"))
        self.assertIsNone(c5p.parse_ap_line("@AP\tAA:BB:CC:DD:EE:FF\t0\t-50\tWPA2\tLab"))
        self.assertIsNone(c5p.parse_ap_line("@AP\tAA:BB:CC:DD:EE:FF\t36\t12\tWPA2\tLab"))
        self.assertIsNone(c5p.parse_ap_line("@AP\tAA:BB:CC:DD:EE:FF\t36\t-50\t\tLab"))
        self.assertIsNone(c5p.parse_ap_line("@AP\tAA:BB:CC:DD:EE:FF\t36\t-50\tWPA2"))

    def test_parse_done_and_err(self):
        self.assertEqual(c5p.parse_done_line("@DONE\t12\n"), 12)
        self.assertEqual(c5p.parse_done_line("@DONE\t0"), 0)
        self.assertIsNone(c5p.parse_done_line("@DONE\t-1"))
        self.assertIsNone(c5p.parse_done_line("@DONE\tabc"))
        self.assertEqual(c5p.parse_err_line("@ERR\tBUSY\n"), ("BUSY", ""))
        self.assertEqual(c5p.parse_err_line("@ERR\tINVALID_ARG\tbad_band"), ("INVALID_ARG", "bad_band"))

    def test_source_never_emits_fictional_scan_seq(self):
        src = (ROOT / "payloads" / "_c5p_client.py").read_text(encoding="utf-8")
        # Ensure we never emit fictional "SCAN <seq>" commands on the wire
        self.assertIsNone(re.search(r'["\']SCAN\s+\{', src))
        self.assertIsNone(re.search(r'["\']SCAN\s+\d+', src))

    def test_enc_to_wigle_auth_mapping(self):
        self.assertEqual(c5p.enc_to_wigle_auth("OPEN"), "[ESS]")
        self.assertEqual(c5p.enc_to_wigle_auth("WEP"), "[WEP][ESS]")
        self.assertEqual(c5p.enc_to_wigle_auth("WPA2"), "[WPA2-PSK-CCMP][ESS]")
        self.assertEqual(c5p.enc_to_wigle_auth("WPA3"), "[WPA3-SAE-CCMP][ESS]")
        self.assertEqual(c5p.enc_to_wigle_auth("WPA2_ENT"), "[WPA2-EAP-CCMP][ESS]")


class TestC5PPortGuardsAndNoReset(unittest.TestCase):
    def test_refuses_ttyrfu0_directly_via_env_or_symlink(self):
        self.assertTrue(c5p.is_forbidden_port("/dev/ttyRFU0"))
        self.assertTrue(c5p.is_forbidden_port("/dev//ttyRFU0"))
        with self.assertRaises(c5p.C5PPortError):
            c5p.candidate_ports(port="/dev/ttyRFU0")
        with self.assertRaises(c5p.C5PPortError):
            c5p.candidate_ports(env={"RJ_C5P_PORT": "/dev/ttyRFU0"})
        with self.assertRaises(c5p.C5PPortError):
            c5p.C5PClient("/dev/ttyRFU0")

        with tempfile.TemporaryDirectory() as tmp:
            alias = os.path.join(tmp, "scout_link")
            os.symlink("/dev/ttyRFU0", alias)
            self.assertTrue(c5p.is_forbidden_port(alias))
            with self.assertRaises(c5p.C5PPortError):
                c5p.candidate_ports(port=alias)

    def test_candidate_ports_priority_and_filters_uart_and_ttyrfu0(self):
        with tempfile.TemporaryDirectory() as tmp:
            serial0_alias = os.path.join(tmp, "serial0")
            os.symlink("/dev/ttyAMA0", serial0_alias)
            fake_ports = [
                SimpleNamespace(device="/dev/ttyRFU0", vid=0x303A, pid=0x1001),
                SimpleNamespace(device="/dev/ttyACM1", vid=0x1546, pid=0x01A8),  # u-blox GPS
                SimpleNamespace(device="/dev/ttyACM0", vid=0x303A, pid=0x1001),  # ESP32-C5
                SimpleNamespace(device="/dev/ttyS0", vid=0x303A, pid=0x1001),
                SimpleNamespace(device=serial0_alias, vid=0x303A, pid=0x1001),
            ]
            found = c5p.candidate_ports(
                env={},
                sync2w_pty="/run/ttySCOUT0",
                list_ports_fn=lambda: fake_ports,
                exists_fn=lambda p: p == "/run/ttySCOUT0",
                glob_fn=lambda pat: [],
            )
            self.assertEqual(found, ["/run/ttySCOUT0", "/dev/ttyACM0"])

    def test_open_serial_sets_dtr_rts_false_before_open_and_acquires_flock(self):
        created = []

        class FakeSerialModule:
            @staticmethod
            def Serial(**kwargs):
                stub = FakeTransport(fileno_val=42)
                created.append(stub)
                return stub

        with patch.object(c5p.fcntl, "flock") as mock_flock:
            ser, lock_fd = c5p.open_serial_no_reset(
                "/dev/ttyACM0", serial_module=FakeSerialModule
            )
            self.assertIs(ser, created[0])
            self.assertEqual(lock_fd, 42)
            # DTR/RTS must both be False when open() is called
            self.assertEqual(ser.events[0], ("open", "/dev/ttyACM0", False, False))
            mock_flock.assert_called_once_with(42, c5p.fcntl.LOCK_EX | c5p.fcntl.LOCK_NB)

    def test_open_serial_closes_port_if_flock_contended(self):
        created = []

        class FakeSerialModule:
            @staticmethod
            def Serial(**kwargs):
                stub = FakeTransport(fileno_val=77)
                created.append(stub)
                return stub

        busy_err = OSError(errno.EAGAIN, "Resource temporarily unavailable")
        with patch.object(c5p.fcntl, "flock", side_effect=busy_err):
            with self.assertRaises(c5p.C5PPortError):
                c5p.open_serial_no_reset("/dev/ttyACM0", serial_module=FakeSerialModule)
        self.assertTrue(created[0].closed)


class TestC5PClientSession(unittest.TestCase):
    def test_full_hello_ident_scan_and_quiet_close(self):
        transport = FakeTransport([
            "boot noise ignored\n",
            "@OK\tC5P\t1.0\tESP32-C5\t2G,5G\n",
            "@OK\tIDENT\tbrand=PINGEQUA,device=ScoutCap,rev=1.0,gnss=AT6668_115200\n",
            "garbage line\n",
            "@AP\tAA:BB:CC:DD:EE:01\t6\t-60\tWPA2\tCorp2G\n",
            "@AP\tAA:BB:CC:DD:EE:02\t36\t-52\tWPA3\tCorp5G\n",
            "@DONE\t2\n",
            "@OK\tSTOP\n",
            "@OK\tQUIET\n",
        ])
        client = c5p.C5PClient("/dev/ttyACM0", transport=transport, monotonic_fn=FakeClock())
        hello = client.hello()
        self.assertEqual(hello.bands, ("2G", "5G"))
        ident = client.ident()
        self.assertEqual(ident.gnss, "AT6668_115200")
        aps = client.scan("ALL")
        self.assertEqual(len(aps), 2)
        self.assertEqual({ap.band for ap in aps}, {"2G", "5G"})
        client.close(send_quiet=True)

        self.assertEqual(
            transport.tx_commands,
            ["C5+HELLO\n", "C5+IDENT\n", "C5+SCAN ALL\n", "C5+STOP\n", "C5+QUIET\n"],
        )
        # Never mutate ser.timeout per line (avoids USB SET_LINE_CODING churn on cdc_acm)
        self.assertEqual(transport.timeout_writes, 0)

    def test_scan_busy_raises_and_invalid_band_rejected(self):
        transport = FakeTransport(["@ERR\tBUSY\n"])
        client = c5p.C5PClient("/dev/ttyACM0", transport=transport, monotonic_fn=FakeClock())
        with self.assertRaises(c5p.C5PBusyError):
            client.scan("5G")
        with self.assertRaises(ValueError):
            client.scan("6G")

    def test_quiet_already_hiz_silent_is_nonfatal(self):
        transport = FakeTransport([])
        client = c5p.C5PClient("/dev/ttyACM0", transport=transport, monotonic_fn=FakeClock(step=0.3))
        self.assertFalse(client.quiet(timeout=0.5))
        self.assertEqual(transport.tx_commands, ["C5+QUIET\n"])

    def test_detect_probes_sync2w_and_reads_ident(self):
        created = []

        class FakeSerialMod:
            @staticmethod
            def Serial(**kwargs):
                stub = FakeTransport([
                    "@OK\tJSON\t0\n",
                    "@OK\tC5P\t1.0\tESP32-C5\t2G,5G\n",
                    "@OK\tIDENT\tbrand=PINGEQUA,device=ScoutCap,rev=1.0,gnss=AT6668_115200\n",
                    "@OK\tSTOP\n",
                    "@OK\tQUIET\n",
                ])
                created.append(stub)
                return stub

        found = c5p.detect(
            env={},
            serial_module=FakeSerialMod,
            sync2w_pty="/run/ttySCOUT0",
            exists_fn=lambda p: p == "/run/ttySCOUT0",
            list_ports_fn=lambda: [],
            glob_fn=lambda pat: [],
        )
        self.assertIsNotNone(found)
        client, hello, ident = found
        self.assertEqual(client.port, "/run/ttySCOUT0")
        self.assertEqual(hello.chip, "ESP32-C5")
        self.assertEqual(ident.gnss, "AT6668_115200")
        client.close(send_quiet=True)
        self.assertTrue(created[0].closed)


class TestGpsHelperGuards(unittest.TestCase):
    def test_skips_espressif_303a_1001_via_list_ports(self):
        fake_ports = [
            SimpleNamespace(device="/dev/ttyACM0", vid=0x303A, pid=0x1001),
            SimpleNamespace(device="/dev/ttyACM1", vid=0x1546, pid=0x01A8),
        ]
        with patch("serial.tools.list_ports.comports", return_value=fake_ports):
            self.assertTrue(gps_helper._is_skipped_usb_device("/dev/ttyACM0"))
            self.assertFalse(gps_helper._is_skipped_usb_device("/dev/ttyACM1"))

    def test_skips_espressif_303a_1001_via_sysfs_fallback(self):
        """Exercise real Linux /sys/class/tty/<tty>/device symlink resolution."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Build realistic sysfs hierarchy:
            #   <root>/devices/usb1/1-1/{idVendor,idProduct}
            #   <root>/devices/usb1/1-1/1-1:1.0  (USB CDC interface)
            #   <root>/sys_tty/ttyACM0/device -> <root>/devices/usb1/1-1/1-1:1.0
            c5_dev = root / "devices" / "usb1" / "1-1"
            c5_iface = c5_dev / "1-1:1.0"
            c5_iface.mkdir(parents=True)
            (c5_dev / "idVendor").write_text("303a\n", encoding="ascii")
            (c5_dev / "idProduct").write_text("1001\n", encoding="ascii")

            gps_dev = root / "devices" / "usb1" / "1-2"
            gps_iface = gps_dev / "1-2:1.0"
            gps_iface.mkdir(parents=True)
            (gps_dev / "idVendor").write_text("1546\n", encoding="ascii")
            (gps_dev / "idProduct").write_text("01a8\n", encoding="ascii")

            sys_tty = root / "sys_tty"
            (sys_tty / "ttyACM0").mkdir(parents=True)
            (sys_tty / "ttyACM1").mkdir(parents=True)
            os.symlink(c5_iface, sys_tty / "ttyACM0" / "device")
            os.symlink(gps_iface, sys_tty / "ttyACM1" / "device")

            with patch("serial.tools.list_ports.comports", side_effect=RuntimeError("no list_ports")), \
                    patch.object(gps_helper, "_SYSFS_TTY_DIR", str(sys_tty)):
                self.assertTrue(gps_helper._is_skipped_usb_device("/dev/ttyACM0"))
                self.assertFalse(gps_helper._is_skipped_usb_device("/dev/ttyACM1"))

    def test_is_port_locked_detects_active_flock(self):
        import fcntl as _fcntl

        with tempfile.NamedTemporaryFile() as tmp:
            # Hold an exclusive lock on another fd to the same file
            holder = os.open(tmp.name, os.O_RDWR)
            try:
                _fcntl.flock(holder, _fcntl.LOCK_EX | _fcntl.LOCK_NB)
                self.assertTrue(gps_helper._is_port_locked(tmp.name))
                _fcntl.flock(holder, _fcntl.LOCK_UN)
                self.assertFalse(gps_helper._is_port_locked(tmp.name))
            finally:
                os.close(holder)

    def test_detect_gps_skips_c5_and_locked_ports_and_opens_no_reset(self):
        opened_calls = []

        class FakeSerialObj:
            def __init__(self, baudrate=9600, timeout=1.5):
                self.baudrate = baudrate
                self.timeout = timeout
                self.port = None
                self.dtr = None
                self.rts = None

            def open(self):
                opened_calls.append((self.port, self.baudrate, self.dtr, self.rts))

            def read(self, _n):
                return b"$GNGGA,123519,4807.038,N,01131.000,E,1,08,0.9,545.4,M,,*47\r\n"

            def close(self):
                pass

        existing = {"/dev/ttyACM0", "/dev/ttyACM1", "/dev/ttyS0"}
        with patch.object(gps_helper.os.path, "isdir", return_value=False), \
                patch.object(gps_helper.os.path, "exists", side_effect=lambda p: p in existing), \
                patch.object(gps_helper, "_is_skipped_usb_device", side_effect=lambda p: p == "/dev/ttyACM0"), \
                patch.object(gps_helper, "_is_port_locked", side_effect=lambda p: p == "/dev/ttyACM1"), \
                patch.object(gps_helper.serial, "Serial", side_effect=lambda **kw: FakeSerialObj(**kw)), \
                patch.object(gps_helper.time, "sleep"):
            dev, baud = gps_helper.detect_gps()
            self.assertEqual((dev, baud), ("/dev/ttyS0", 9600))
            # Only /dev/ttyS0 was opened, and with DTR=False, RTS=False before open()
            self.assertEqual(opened_calls, [("/dev/ttyS0", 9600, False, False)])

    def test_start_gps_reuses_running_gpsd_by_default(self):
        with patch.object(gps_helper, "_is_gpsd_running", return_value=True), \
                patch.object(gps_helper.subprocess, "run") as mock_run, \
                patch.object(gps_helper, "detect_gps") as mock_detect:
            self.assertTrue(gps_helper.start_gps())
            mock_run.assert_not_called()
            mock_detect.assert_not_called()

    def test_start_gps_force_restart_probes_and_starts(self):
        with patch.object(gps_helper, "_is_gpsd_running", return_value=True), \
                patch.object(gps_helper.subprocess, "run") as mock_run, \
                patch.object(gps_helper.subprocess, "Popen") as mock_popen, \
                patch.object(gps_helper, "detect_gps", return_value=("/dev/ttyS0", 115200)), \
                patch.object(gps_helper, "_release_serial_port") as mock_release, \
                patch.object(gps_helper.time, "sleep"):
            self.assertTrue(gps_helper.start_gps(force_restart=True))
            mock_release.assert_called_once_with("/dev/ttyS0")
            mock_popen.assert_called_once()
            self.assertGreaterEqual(mock_run.call_count, 2)


class TestDualBandReconSessionAndWigle(unittest.TestCase):
    def test_session_csv_path_matches_webui_contract(self):
        dt = datetime(2026, 12, 24, 9, 30, 45, tzinfo=timezone.utc)
        p = recon.make_session_csv_path("/root/Raspyjack/loot/wardriving/sessions", now=dt)
        self.assertEqual(
            p,
            "/root/Raspyjack/loot/wardriving/sessions/c5_20261224_093045_wigle.csv",
        )
        self.assertTrue(os.path.basename(p).startswith("c5_"))
        self.assertTrue(p.endswith("_wigle.csv"))

    def test_gps_validation_rejects_null_island_and_no_fix(self):
        self.assertIsNone(recon.extract_valid_gps(None))
        self.assertIsNone(recon.extract_valid_gps({"mode": 1, "lat": 37.7, "lon": -122.4}))
        self.assertIsNone(recon.extract_valid_gps({"mode": 3, "lat": 0.0, "lon": 0.0}))
        self.assertIsNone(recon.extract_valid_gps({"mode": 3, "lat": 91.0, "lon": 10.0}))
        fix = recon.extract_valid_gps({"mode": 3, "lat": 37.7749, "lon": -122.4194, "alt": 15.2, "sats": 9})
        self.assertIsNotNone(fix)
        self.assertAlmostEqual(fix.lat, 37.7749)
        self.assertEqual(fix.sats, 9)

    def test_session_dedupe_preserves_gps_and_exports_valid_wigle_csv(self):
        session = recon.DualBandSession()
        fix = recon.GpsFix(lat=37.774929, lon=-122.419416, alt=12.5, accuracy=10.0, sats=8, mode=3)
        t1 = datetime(2026, 12, 24, 10, 0, 0, tzinfo=timezone.utc)
        t2 = datetime(2026, 12, 24, 10, 0, 10, tzinfo=timezone.utc)

        aps1 = [
            c5p.C5PAccessPoint("AA:BB:CC:DD:EE:01", 6, -65, "WPA2", "Office,2G"),
            c5p.C5PAccessPoint("AA:BB:CC:DD:EE:02", 149, -51, "WPA3", "Office5G"),
        ]
        aps2 = [
            c5p.C5PAccessPoint("AA:BB:CC:DD:EE:01", 6, -58, "WPA2", "Office,2G"),
            c5p.C5PAccessPoint("AA:BB:CC:DD:EE:03", 36, -70, "OPEN", ""),
        ]
        session.record_scan(aps1, gps=fix, now=t1)
        session.record_scan(aps2, gps=None, now=t2)

        counts = session.counts()
        self.assertEqual(counts["total"], 3)
        self.assertEqual(counts["band_2g"], 1)
        self.assertEqual(counts["band_5g"], 2)
        self.assertEqual(counts["with_gps"], 2)
        self.assertEqual(counts["scans"], 2)

        # Existing GPS must be preserved when a later scan has no fix
        self.assertIsNotNone(session.records["AA:BB:CC:DD:EE:01"].gps)
        self.assertEqual(session.records["AA:BB:CC:DD:EE:01"].rssi, -58)

        with tempfile.TemporaryDirectory() as tmp:
            out_csv = recon.make_session_csv_path(tmp, now=t1)
            written = session.export_wigle_csv(out_csv)
            self.assertEqual(written, 3)

            raw = Path(out_csv).read_text(encoding="utf-8")
            self.assertNotIn("\r\n", raw)
            lines = raw.splitlines()
            self.assertTrue(lines[0].startswith("WigleWifi-1.4,"))
            self.assertEqual(
                lines[1].split(","),
                list(recon.WIGLE_COLUMNS),
            )
            parsed = list(csv.DictReader(lines[1:]))
            self.assertEqual(len(parsed), 3)
            # Sorted by strongest RSSI descending: -51, -58, -70
            self.assertEqual([r["MAC"] for r in parsed], [
                "AA:BB:CC:DD:EE:02",
                "AA:BB:CC:DD:EE:01",
                "AA:BB:CC:DD:EE:03",
            ])
            self.assertEqual(parsed[0]["AuthMode"], "[WPA3-SAE-CCMP][ESS]")
            self.assertEqual(parsed[1]["SSID"], "Office,2G")
            self.assertEqual(parsed[1]["CurrentLatitude"], "37.774929")
            self.assertEqual(parsed[2]["CurrentLatitude"], "0.000000")
            self.assertEqual(parsed[2]["Type"], "WIFI")


class TestC5PSessionAndBridgeOrchestration(unittest.TestCase):
    def _make_fake_client(self, events: List[str], port: str = "/run/ttySCOUT0", aps=None):
        ap_list = aps if aps is not None else [
            c5p.C5PAccessPoint("AA:BB:CC:DD:EE:11", 36, -52, "WPA2", "Lab5G")
        ]

        class _FakeClient:
            def __init__(self):
                self.port = port

            def scan(self, band="ALL", timeout=12.0):
                events.append(f"scan:{band}")
                return list(ap_list)

            def close(self, *, send_quiet=True):
                events.append(f"client_close:quiet={send_quiet}")

        hello = c5p.C5PHello("C5P", "1.0", "ESP32-C5", ("2G", "5G"))
        ident = c5p.C5PIdent(brand="PINGEQUA", device="scout-cap", rev="1.0", gnss="AT6668_115200")
        return _FakeClient(), hello, ident

    def _make_fake_lease_helper(self, events: List[str], *, active=True, owned=True,
                                state="active", detail="", pty_path="/run/ttySCOUT0"):
        class _FakeLease:
            def __init__(self, display, **kwargs):
                self.display = display
                self.kwargs = kwargs
                self.active = active
                self.owned = owned
                self.state = state
                self.detail = detail
                self.pty_path = pty_path

            def __enter__(self):
                events.append(f"lease_enter:{self.display}")
                return self

            def __exit__(self, exc_type, exc, tb):
                events.append(f"lease_exit:owned={self.owned}")
                return False

        return SimpleNamespace(sync2w_bridge_lease=lambda disp, **kw: _FakeLease(disp, **kw))

    def test_auto_bridge_strict_lifo_close_before_stop(self):
        events: List[str] = []
        fake_tuple = self._make_fake_client(events, port="/run/ttySCOUT0")
        helper = self._make_fake_lease_helper(events, active=True, owned=True)
        calls = {"n": 0}

        def fake_detect(**kwargs):
            calls["n"] += 1
            if calls["n"] == 1:
                return None
            self.assertEqual(kwargs.get("port"), "/run/ttySCOUT0")
            return fake_tuple

        with c5p.open_c5p_session(
            auto_bridge=True,
            display_type="CARDPUTER_320",
            scout_helper=helper,
            detect_fn=fake_detect,
        ) as sess:
            self.assertTrue(sess.bridge_owned)
            self.assertEqual(sess.transport_kind, "sync2w")
            self.assertEqual(sess.protocol_version, "1.0")
            self.assertEqual(sess.capabilities, frozenset({"SCAN_2G", "SCAN_5G"}))
            aps = sess.scan_aps("5G")
            self.assertEqual(len(aps), 1)
            self.assertEqual(aps[0].freq_mhz, 5180)
            self.assertEqual(aps[0].wigle_auth, "[WPA2-PSK-CCMP][ESS]")

        self.assertEqual(events, [
            "lease_enter:CARDPUTER_320",
            "scan:5G",
            "client_close:quiet=True",
            "lease_exit:owned=True",
        ])

    def test_auto_bridge_rolls_back_lease_when_c5_handshake_fails(self):
        events: List[str] = []
        helper = self._make_fake_lease_helper(events, active=True, owned=True)

        with self.assertRaisesRegex(c5p.C5PError, "did not respond"):
            with c5p.open_c5p_session(
                auto_bridge=True,
                display_type="CARDPUTER_320",
                scout_helper=helper,
                detect_fn=lambda **_kw: None,
            ):
                pass

        self.assertEqual(events, [
            "lease_enter:CARDPUTER_320",
            "lease_exit:owned=True",
        ])

    def test_direct_port_hit_never_touches_bridge_lease(self):
        events: List[str] = []
        fake_tuple = self._make_fake_client(events, port="/run/ttySCOUT0")
        helper = self._make_fake_lease_helper(events, active=True, owned=True)

        with c5p.open_c5p_session(
            auto_bridge=True,
            display_type="CARDPUTER_320",
            scout_helper=helper,
            detect_fn=lambda **_kw: fake_tuple,
        ) as sess:
            self.assertFalse(sess.bridge_owned)
            self.assertEqual(sess.transport_kind, "sync2w")

        self.assertEqual(events, ["client_close:quiet=True"])

    def test_explicit_non_sync2w_port_or_flag_blocks_auto_bridge(self):
        events: List[str] = []
        helper = self._make_fake_lease_helper(events, active=True, owned=True)

        # Explicit USB port blocks auto-bridge
        with self.assertRaises(c5p.C5PError):
            with c5p.open_c5p_session(
                port="/dev/ttyACM0",
                auto_bridge=True,
                display_type="CARDPUTER_320",
                scout_helper=helper,
                detect_fn=lambda **_kw: None,
            ):
                pass
        # Explicit RJ_C5P_PORT env blocks auto-bridge
        with self.assertRaises(c5p.C5PError):
            with c5p.open_c5p_session(
                env={"RJ_C5P_PORT": "/dev/ttyACM1"},
                auto_bridge=True,
                display_type="CARDPUTER_320",
                scout_helper=helper,
                detect_fn=lambda **_kw: None,
            ):
                pass
        # --no-auto-bridge (auto_bridge=False) blocks auto-bridge
        with self.assertRaises(c5p.C5PError):
            with c5p.open_c5p_session(
                auto_bridge=False,
                display_type="CARDPUTER_320",
                scout_helper=helper,
                detect_fn=lambda **_kw: None,
            ):
                pass
        self.assertEqual(events, [])

    def test_busy_bridge_surfaces_actionable_diagnostic_and_standalone_degrades_gracefully(self):
        events: List[str] = []
        busy_helper = self._make_fake_lease_helper(
            events, active=False, owned=False, state="busy", detail="spidev0.1 busy (RF HAT)"
        )
        with self.assertRaisesRegex(c5p.C5PError, "spidev0.1 busy"):
            with c5p.open_c5p_session(
                auto_bridge=True,
                display_type="CARDPUTER_320",
                scout_helper=busy_helper,
                detect_fn=lambda **_kw: None,
            ):
                pass

        # Standalone PR-A1 (no sync2w_bridge_lease in _scout_helper) degrades cleanly
        standalone_helper = SimpleNamespace()
        with self.assertRaisesRegex(c5p.C5PError, "No C5\\+ companion detected"):
            with c5p.open_c5p_session(
                auto_bridge=True,
                display_type="CARDPUTER_320",
                scout_helper=standalone_helper,
                detect_fn=lambda **_kw: None,
            ):
                pass

    def test_detect_display_type_and_iter_scans_and_freq_contract(self):
        self.assertEqual(c5p.detect_display_type(SimpleNamespace(display_type="CARDPUTER_320")), "CARDPUTER_320")
        with tempfile.TemporaryDirectory() as td:
            conf = Path(td) / "gui_conf.json"
            conf.write_text('{"DISPLAY": {"type": "CARDPUTER_320"}}', encoding="utf-8")
            self.assertEqual(
                c5p.detect_display_type(conf_paths=[str(conf)], fb_name_paths=[]),
                "CARDPUTER_320",
            )
            fb = Path(td) / "fb0_name"
            fb.write_text("st7789v_m5st\n", encoding="ascii")
            self.assertEqual(
                c5p.detect_display_type(conf_paths=[], fb_name_paths=[str(fb)]),
                "CARDPUTER_320",
            )
            self.assertEqual(
                c5p.detect_display_type(conf_paths=[], fb_name_paths=[]),
                "ST7735_128",
            )

        # iter_scans stops cleanly on stop_event (contract for wardriving workers)
        events: List[str] = []
        client, hello, ident = self._make_fake_client(events)
        sess = c5p.C5PSession(client=client, hello=hello, ident=ident)

        class _FakeStopEvent:
            def __init__(self, limit):
                self.n = 0
                self.limit = limit

            def is_set(self):
                return self.n >= self.limit

            def wait(self, _timeout):
                self.n += 1
                return self.is_set()

        stop_ev = _FakeStopEvent(limit=2)
        batches = list(sess.iter_scans(band="ALL", interval_s=0.1, stop_event=stop_ev, monotonic_fn=lambda: 0.0))
        self.assertEqual(len(batches), 2)
        self.assertEqual(c5p.C5PAccessPoint("AA:BB:CC:DD:EE:01", 1, -60, "OPEN", "").freq_mhz, 2412)
        self.assertEqual(c5p.C5PAccessPoint("AA:BB:CC:DD:EE:01", 14, -60, "OPEN", "").freq_mhz, 2484)
        self.assertEqual(c5p.C5PAccessPoint("AA:BB:CC:DD:EE:01", 149, -60, "OPEN", "").freq_mhz, 5745)

    def test_recon_run_once_and_no_unused_c5phello_import(self):
        src = (ROOT / "payloads" / "reconnaissance" / "c5_dualband_recon.py").read_text(encoding="utf-8")
        self.assertNotIn("C5PHello", src)

        events: List[str] = []
        fake_tuple = self._make_fake_client(events)
        helper = self._make_fake_lease_helper(events, active=True, owned=True)
        calls = {"n": 0}

        def fake_detect(**_kw):
            calls["n"] += 1
            return None if calls["n"] == 1 else fake_tuple

        with tempfile.TemporaryDirectory() as td, \
             mock.patch.object(c5p, "detect", side_effect=fake_detect), \
             mock.patch.object(recon, "start_gps", return_value=True), \
             mock.patch.object(recon, "get_gps_data", return_value=None):
            rows, csv_path = recon.run_once(
                session_dir=td,
                auto_bridge=True,
                display_type="CARDPUTER_320",
                scout_helper=helper,
            )
            self.assertEqual(rows, 1)
            self.assertTrue(Path(csv_path).is_file())
            self.assertEqual(events, [
                "lease_enter:CARDPUTER_320",
                "scan:ALL",
                "client_close:quiet=True",
                "lease_exit:owned=True",
            ])


if __name__ == "__main__":
    unittest.main()
