import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from contextlib import ExitStack
from unittest.mock import MagicMock, Mock, patch

from evil_lora_tunnel import config, gnss, session


def nmea(sentence):
    raw = sentence.encode("ascii")
    checksum = 0
    for byte in raw:
        checksum ^= byte
    return b"$" + raw + f"*{checksum:02X}\r\n".encode("ascii")


RMC = nmea("GNRMC,123519.00,A,4807.038,N,01131.000,E,0,0,010126,,,A")
NO_FIX = nmea("GNGGA,123519.00,,,,,0,0,,,,,,,")
USB = "/dev/serial/by-id/usb-Example_GPS"


class USBGPSTests(unittest.TestCase):
    def test_existing_config_defaults_and_usb_only_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text('{"mode":"both"}')
            path.chmod(0o600)
            values = config.load(path)
            self.assertEqual((values["gps_device"], values["gps_baud"]), ("", "auto"))
            for port in (gnss.CAP_GPS, USB, "/dev/serial/by-path/platform-port:1.0", "/dev/ttyACM12", "/dev/ttyUSB0"):
                config.set_value("gps_device", port, path)
                self.assertEqual(config.load(path)["gps_device"], port)
            for port in ("/dev/ttyS0", "/dev/input/event3", "/dev/serial/by-id/../x", "/dev/ttyUSB", "ttyUSB0"):
                with self.assertRaises(config.ConfigError):
                    config.set_value("gps_device", port, path)
            for speed in gnss.GPS_BAUD_CHOICES:
                self.assertEqual(config.parse_value("gps_baud", speed), speed)
            with self.assertRaises(config.ConfigError):
                config.set_value("gps_baud", "35001", path)

    def test_stable_port_selection_reconnect_and_radio_aliases(self):
        with tempfile.TemporaryDirectory() as tmp:
            dev = Path(tmp).resolve()
            by_id, by_path = dev / "serial/by-id", dev / "serial/by-path"
            by_id.mkdir(parents=True)
            by_path.mkdir()
            gps, radio = dev / "ttyACM3", dev / "ttyUSB7"
            gps.touch()
            radio.touch()
            stable, radio_link = by_id / "receiver", by_id / "radio"
            try:
                stable.symlink_to(gps)
                radio_link.symlink_to(radio)
                (by_path / "portA").symlink_to(gps)
            except OSError as exc:
                self.skipTest(f"test needs local symlink support: {exc}")
            self.assertEqual(gnss.usb_gps_devices(str(radio_link), dev), [str(stable)])
            self.assertTrue(gnss.same_device(radio_link, radio))
            gps.unlink()
            self.assertEqual(gnss.usb_gps_devices(str(radio), dev), [])
            replacement = dev / "ttyACM9"
            replacement.touch()
            stable.unlink()
            stable.symlink_to(replacement)
            self.assertEqual(gnss.usb_gps_devices(str(radio), dev), [str(stable)])
            self.assertEqual(gnss._usb_target(stable, dev), replacement)
            other = dev / "ttyS0"
            other.touch()
            redirected = by_id / "not-usb"
            redirected.symlink_to(other)
            self.assertIsNone(gnss._usb_target(redirected, dev))

    def test_missing_or_shared_device_never_opens_serial(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(gnss, "uart_available") as available:
            directory = Path(tmp)
            for resolved in (None, Path("/dev/ttyACM1")):
                with patch.object(gnss, "_usb_target", return_value=resolved):
                    gnss.read_direct(threading.Event(), self.fail, directory, USB, "auto", "/dev/ttyACM1")
                available.assert_not_called()
            (directory / gnss.SHARED_GPS).touch()
            with patch.object(gnss, "_usb_target") as target:
                gnss.read_direct(threading.Event(), self.fail, directory, USB, "auto")
                target.assert_not_called()

    def test_auto_baud_partial_reports_and_replug(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            stopped = threading.Event()
            received = []
            port = MagicMock()
            port.in_waiting = 8192
            port.__enter__.return_value = port
            def feed(report):
                received.append(report)
                if report["mode"] == 2:
                    stopped.set()

            # First speed produces no NMEA. The next produces a long damaged
            # line, a no-fix report and a fragmented fix separated by a timeout.
            reads = iter([b"", b"?" * 200, b"broken\n" + NO_FIX + RMC[:12], b"", RMC[12:]])
            port.read.side_effect = lambda size: next(reads)
            serial = Mock()
            serial.Serial.side_effect = [OSError("unplugged"), port]
            modules = {"serial": serial}
            if os.name != "posix":
                modules["fcntl"] = MagicMock()
            with patch.dict(sys.modules, modules), patch.object(gnss, "uart_available", return_value=True), \
                 patch.object(gnss, "_usb_target", side_effect=[Path("/dev/ttyUSB0"), Path("/dev/ttyUSB8")]), \
                 patch.object(gnss.time, "monotonic", side_effect=[0, 5, 10, 11, 11, 11, 12, 12, 12]):
                gnss.read_direct(stopped, feed, directory, USB)
                gnss.read_direct(stopped, feed, directory, USB)
            self.assertTrue(stopped.is_set())
            self.assertEqual([call.args[:2] for call in serial.Serial.call_args_list],
                             [(str(Path("/dev/ttyUSB0")), 9600), (str(Path("/dev/ttyUSB8")), 9600)])
            self.assertEqual(port.baudrate, 115200)
            self.assertTrue(all(call.args == (4096,) for call in port.read.call_args_list))
            self.assertEqual([(r["source"], r["baud"], r["mode"]) for r in received],
                             [("usb", 115200, 1), ("usb", 115200, 2)])

    def test_running_gpsd_precedes_direct_and_empty_daemon_falls_back(self):
        for has_device in (True, False):
            stopped = threading.Event()
            gps = session.GPS(Path("/tmp"), USB, "4800", "/dev/ttyUSB3")
            sock = MagicMock()
            sock.__enter__.return_value = sock
            msg = ({"class": "TPV", "mode": 2, "lat": 0, "lon": 0} if has_device
                   else {"class": "DEVICES", "devices": []})
            def recv(size):
                if has_device:
                    stopped.set()
                return json.dumps(msg).encode() + b"\n"
            sock.recv.side_effect = recv
            with patch.object(session.socket, "create_connection", return_value=sock), \
                 patch.object(session, "read_direct", side_effect=lambda *args: stopped.set()) as direct:
                gps.run(stopped)
            if has_device:
                self.assertEqual(gps.snapshot()["source"], "gpsd")
                direct.assert_not_called()
            else:
                direct.assert_called_once_with(stopped, gps.update, Path("/tmp"), USB, "4800", "/dev/ttyUSB3")

    def test_unresponsive_gpsd_receiver_yields_to_selected_gps(self):
        stopped = threading.Event()
        gps = session.GPS(Path("/tmp"), USB)
        sock = MagicMock()
        sock.__enter__.return_value = sock
        sock.recv.return_value = b'{"class":"DEVICES","devices":[{"class":"DEVICE"}]}\n'
        with patch.object(session.socket, "create_connection", return_value=sock), \
             patch.object(session.time, "monotonic", side_effect=[0, 1, 6]), \
             patch.object(session, "read_direct", side_effect=lambda *args: stopped.set()) as reader:
            gps.run(stopped)
        reader.assert_called_once()

    def test_usb_selection_is_independent_of_capture_backend(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = session.create_session(tmp)
            for backend in ("cap", "lorapipe", "meshstick", "meshtoad"):
                for selected in ("", USB, gnss.CAP_GPS):
                    settings = {"backend": backend, "region": "US", "serial_device": "/dev/ttyUSB3",
                                "gps_device": selected, "gps_baud": "9600"}
                    with self.subTest(backend=backend, gps=selected), \
                         patch.object(session, "GPS", side_effect=StopIteration) as gps, \
                         self.assertRaises(StopIteration):
                        session._collect(directory, settings, threading.Event(), None)
                    gps.assert_called_once_with(directory if selected or backend == "cap" else None, selected,
                                                "9600", "/dev/ttyUSB3" if backend == "lorapipe" else "")

    def test_explicit_cap_uses_fixed_baud_and_reports_nmea_from_its_own_uart(self):
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as patches:
            directory = Path(tmp)
            rail, uart = directory / "brightness", directory / "ttyS0"
            rail.write_text("0")
            uart.touch()
            stopped = threading.Event()
            gps = session.GPS(directory, gnss.CAP_GPS, "4800")
            serial = MagicMock()
            port = serial.Serial.return_value.__enter__.return_value
            port.in_waiting = len(RMC)
            def read(size):
                self.assertEqual(rail.read_text(), "1")
                stopped.set()
                return RMC
            port.read.side_effect = read
            modules = {"serial": serial}
            if os.name != "posix":
                modules["fcntl"] = MagicMock()
            patches.enter_context(patch.dict(sys.modules, modules))
            patches.enter_context(patch.object(gnss, "CAP_POWER", rail))
            patches.enter_context(patch.object(gnss, "UART", uart))
            patches.enter_context(patch.object(gnss, "uart_available", return_value=True))
            patches.enter_context(patch.object(session.socket, "create_connection", side_effect=OSError))
            gps.run(stopped)
            serial.Serial.assert_called_once_with(str(uart), 115200, timeout=0.5, exclusive=True)
            self.assertEqual((gps.snapshot()["source"], gps.snapshot()["status"]), ("cap", "fix"))
            self.assertEqual(rail.read_text(), "0")

    def test_selected_cap_supply_survives_uart_handoff_and_preserves_existing_owners(self):
        with tempfile.TemporaryDirectory() as tmp:
            rail, uart = Path(tmp) / "brightness", Path(tmp) / "ttyS0"
            uart.touch()
            for initial, free_at_exit, expected in (("0", True, "0"), ("0", False, "255"), ("255", True, "255")):
                with self.subTest(initial=initial, free_at_exit=free_at_exit):
                    rail.write_text(initial)
                    stopped = threading.Event()
                    gps = session.GPS(Path(tmp), gnss.CAP_GPS)
                    sock = MagicMock()
                    sock.__enter__.return_value = sock
                    available = Mock(return_value=True)
                    def handoff(*args):
                        self.assertIn(rail.read_text(), ("1", "255"))
                        # CardputerZero's LED class reports full brightness for any positive write.
                        rail.write_text("255")
                    def shared_report(size):
                        self.assertEqual(rail.read_text(), "255")
                        available.return_value = free_at_exit
                        stopped.set()
                        return b'{"class":"TPV","mode":1}\n'
                    sock.recv.side_effect = shared_report
                    with patch.object(gnss, "CAP_POWER", rail), patch.object(gnss, "UART", uart), \
                         patch.object(gnss, "uart_available", available), patch.object(stopped, "wait"), \
                         patch.object(session, "read_direct", side_effect=handoff) as direct, \
                         patch.object(session.socket, "create_connection", side_effect=[OSError(), sock]):
                        gps.run(stopped)
                    direct.assert_called_once()
                    self.assertEqual(gps.snapshot()["source"], "gpsd")
                    self.assertEqual(rail.read_text(), expected)

    def test_cap_rail_is_untouched_for_missing_carrier_busy_uart_or_radio_alias(self):
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            rail, uart = Path(tmp) / "brightness", Path(tmp) / "ttyS0"
            uart.touch()
            stack.enter_context(patch.object(gnss, "CAP_POWER", rail))
            stack.enter_context(patch.object(gnss, "UART", uart))
            busy = stack.enter_context(patch.object(gnss, "uart_available", return_value=False))
            self.assertFalse(gnss.prepare_cap_gps(stack, threading.Event(), ""))
            busy.assert_not_called()
            self.assertFalse(rail.exists())
            rail.write_text("0")
            self.assertFalse(gnss.prepare_cap_gps(stack, threading.Event(), str(uart)))
            busy.assert_not_called()
            self.assertFalse(gnss.prepare_cap_gps(stack, threading.Event(), ""))
            busy.assert_called_once_with(uart)
            self.assertEqual(rail.read_text(), "0")

    @unittest.skipUnless(sys.platform == "linux", "needs Linux PTY, pyserial and flock")
    def test_selected_usb_pty_closes_before_paired_capture(self):
        try:
            import serial
        except ImportError:
            self.skipTest("pyserial required")
        master, slave = os.openpty()
        self.addCleanup(os.close, master)
        tty = Path(os.ttyname(slave))
        os.close(slave)
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            stopped, fixed = threading.Event(), threading.Event()
            gps = session.GPS()
            def update(report):
                gps.update(report)
                fixed.set()
            # The fixture owns this PTY. A normal CI user cannot enumerate the
            # file descriptors of unrelated processes to check tty ownership.
            with patch.object(gnss, "_usb_target", return_value=tty), \
                 patch.object(gnss, "uart_available", return_value=True):
                thread = threading.Thread(target=gnss.read_direct, args=(stopped, update, directory, USB, "4800"))
                thread.start()
                try:
                    deadline = time.monotonic() + 5
                    while not fixed.is_set() and time.monotonic() < deadline:
                        os.write(master, RMC)
                        fixed.wait(0.1)
                    self.assertTrue(fixed.is_set())
                    self.assertEqual((gps.snapshot()["source"], gps.snapshot()["baud"]), ("usb", 4800))
                    gnss.share_gps(directory)
                    with serial.Serial(str(tty), 4800, timeout=0.1, exclusive=True) as reclaimed:
                        self.assertTrue(reclaimed.is_open)
                finally:
                    stopped.set()
                    thread.join(2)
                self.assertFalse(thread.is_alive())
