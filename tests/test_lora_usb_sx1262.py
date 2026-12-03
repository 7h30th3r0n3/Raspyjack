"""Exercise both USB board profiles at the CH341 bulk endpoint boundary."""

import errno
from pathlib import Path
import sys
import tempfile
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from evil_lora_tunnel import RadioError, usb_sx1262 as radio
from evil_lora_tunnel.profiles import select_profiles


def reverse(data):
    return bytes(int(format(byte, "08b")[::-1], 2) for byte in data)


class Bridge:
    """Recognize USB packets, and emulate only the radio registers that the RX driver uses."""

    def __init__(self):
        self.port_numbers = (1, 2)
        self.writes = []
        self.transactions = []
        self.selected = False
        self.command = bytearray()
        self.reply = b""
        self.registers = {}
        self.irq = 0
        self.packet = b""
        self.is_kernel_driver_active = Mock(return_value=False)
        self.endpoints = [SimpleNamespace(bEndpointAddress=n, bmAttributes=2, wMaxPacketSize=32)
                          for n in (0x02, 0x82)]

    def get_active_configuration(self):
        return {(0, 0): self.endpoints}

    def write(self, endpoint, data, timeout):
        assert endpoint == 0x02
        self.writes.append(bytes(data))
        if data[0] == 0xAB:
            assert data[2:] == bytes([0x40 | 0x2F, 0x20])
            selected = not bool(data[1] & 1)
            if self.selected and not selected:
                command = bytes(self.command)
                self.transactions.append(command)
                if command[0] == 0x0D:
                    self.registers[int.from_bytes(command[1:3], "big")] = command[3:]
                if command[0] == 0x02:
                    self.irq &= ~int.from_bytes(command[1:3], "big")
                self.command.clear()
            self.selected = selected
        elif data == b"\xa0":
            self.reply = bytes((0x40 if self.irq else 0, 0, 0, 0, 0, 0))
        elif data[0] == 0xA8:
            assert self.selected and 2 <= len(data) <= 32
            response = bytearray()
            for byte in reverse(data[1:]):
                self.command.append(byte)
                index = len(self.command) - 1
                opcode = self.command[0]
                value = 0
                if opcode == 0x11 and index == 2:
                    value = 1
                elif opcode == 0x1D and index >= 4:
                    address = int.from_bytes(self.command[1:3], "big")
                    value = self.registers.get(address, b"\0" * index)[index - 4]
                elif opcode == 0x12 and index >= 2:
                    value = self.irq.to_bytes(2, "big")[index - 2]
                elif opcode == 0x13 and index >= 2:
                    value = (len(self.packet), 37)[index - 2]
                elif opcode == 0x1E and index >= 3:
                    assert self.command[1] == 37
                    value = self.packet[index - 3]
                elif opcode == 0x14 and index >= 2:
                    value = (187, 241, 163)[index - 2]
                response.append(value)
            self.reply = reverse(response)
        else:
            raise AssertionError(f"Unexpected USB write {data!r}")
        return len(data)

    def read(self, endpoint, count, timeout):
        assert endpoint == 0x82
        if not self.reply:
            raise TimeoutError()
        data, self.reply = self.reply, b""
        assert len(data) == count
        return data


class UsbReceiverTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.sysfs = Path(tmp.name)
        self.patch(patch.object(radio, "_SYS_USB", self.sysfs))
        self.patch(patch.object(radio.time, "sleep"))
        self.device = Bridge()
        usb = ModuleType("usb")
        usb.core = SimpleNamespace(find=Mock(return_value=self.device), USBError=OSError,
                                   USBTimeoutError=TimeoutError, NoBackendError=ImportError)
        usb.util = Mock()
        self.usb = usb
        self.patch(patch.dict(sys.modules, {"usb": usb, "usb.core": usb.core, "usb.util": usb.util}))
        self.profile, self.other = select_profiles("US", "both")
        self.port = "1-1.2"
        self.plug(self.port)

    def patch(self, change):
        change.start()
        self.addCleanup(change.stop)

    def plug(self, name, product="", vid="1a86", pid="5512"):
        node = self.sysfs / name
        node.mkdir()
        for field, value in dict(idVendor=vid, idProduct=pid, busnum="1", devnum="9", product=product).items():
            (node / field).write_text(value)

    def test_metadata_only_discovery_and_explicit_selection(self):
        self.plug("1-1.3", "MESHSTICK 1262")
        self.plug("1-1.4", pid="7523")  # USB serial
        self.plug("1-1.2:1.0".replace(":", "_"))  # interface-like node
        self.assertEqual(radio.list_bridges(), [self.port, "1-1.3"])
        self.assertEqual(radio.bridge_label("1-1.3"), "1-1.3  MESHSTICK 1262")
        (self.sysfs / self.port / "product").write_text("USB EPP/I2C... CH341A")
        self.assertEqual(radio.bridge_label(self.port), self.port)
        (self.sysfs / self.port / "product").write_text("MeshToad\n" + "X" * 60 + "\x1b")
        label = radio.bridge_label(self.port)
        self.assertTrue(label.isprintable())
        self.assertEqual(len(label), len(self.port) + 2 + 48)
        for port, board in (("", "meshtoad"), ("../1-1.2", "meshtoad"), ("1-1.4", "meshtoad"),
                            (self.port, "unknown"), ("1-1.3", "meshtoad")):
            with self.subTest(port=port, board=board), self.assertRaises(RadioError):
                radio.UsbRadio(self.profile, port, board).open()
        (self.sysfs / self.port / "product").write_text("MeshStick LR1121")
        with self.assertRaisesRegex(RadioError, "unsupported radio"):
            radio.UsbRadio(self.profile, self.port, "meshstick").open()
        self.usb.core.find.assert_not_called()

    def test_raw_receive_and_clean_shutdown_for_each_board(self):
        for board in radio.USB_PROFILES:
            with self.subTest(board=board):
                self.device = Bridge()
                self.usb.core.find.return_value = self.device
                with radio.UsbRadio(self.profile, self.port, board) as receiver:
                    self.usb.core.find.assert_called_with(idVendor=0x1A86, idProduct=0x5512, bus=1, address=9)
                    self.assertIn(b"\x97\x02\0\x01\x40", self.device.transactions)
                    self.assertIn(b"\x9d\x01", self.device.transactions)
                    self.assertTrue(self.device.writes[-1][1] & 2)  # RXEN high throughout RX.
                    receiver.tune(self.other)
                    self.assertIsNone(receiver.receive(0))
                    self.device.packet = bytes(range(255))
                    self.device.irq = 0x42  # RX_DONE plus bad CRC
                    packet = receiver.receive(0)
                    self.assertEqual(bytes.fromhex(packet["raw_hex"]), self.device.packet)
                    self.assertEqual((packet["rssi_dbm"], packet["snr_db"], packet["crc_ok"]), (-93.5, -3.75, False))
                    self.assertEqual(packet["profile"], self.other.to_dict())
                    self.assertEqual(receiver.diagnostics["crc_errors"], 1)
                    for tx_opcode in (0x83, 0xD1, 0xD2):
                        with self.assertRaises(RadioError):
                            receiver._command(tx_opcode)
                self.assertEqual(self.device.transactions[-1], b"\x80\x00")
                self.assertEqual(self.device.writes[-1], b"\xab\xad\x6f\x20")
                self.usb.util.release_interface.assert_called_with(self.device, 0)
                self.usb.util.dispose_resources.assert_called_with(self.device)

    def test_busy_kernel_or_userspace_interface_never_receives_commands(self):
        for kernel in (True, False):
            self.device.is_kernel_driver_active.return_value = kernel
            self.usb.util.claim_interface.reset_mock()
            self.usb.util.claim_interface.side_effect = OSError(errno.EBUSY, "occupied")
            with self.subTest(kernel=kernel), self.assertRaisesRegex(RadioError, "owned|busy"):
                radio.UsbRadio(self.profile, self.port, "meshtoad").open()
            self.assertEqual(self.usb.util.claim_interface.called, not kernel)
            self.assertEqual(self.device.writes, [])
            self.usb.util.release_interface.assert_not_called()
            self.usb.util.dispose_resources.assert_called_with(self.device)

    def test_replug_wrong_topology_or_unexpected_endpoints(self):
        self.device.port_numbers = (1, 7)
        with self.assertRaisesRegex(RadioError, "moved"):
            radio.UsbRadio(self.profile, self.port, "meshstick").open()
        self.device.port_numbers = (1, 2)
        self.device.endpoints.pop()
        with self.assertRaisesRegex(RadioError, "endpoints"):
            radio.UsbRadio(self.profile, self.port, "meshstick").open()
        self.usb.util.claim_interface.assert_not_called()
        self.assertEqual(self.device.writes, [])

    def test_disconnect_unwinds_interface_and_rejects_partial_packet(self):
        receiver = radio.UsbRadio(self.profile, self.port, "meshstick")
        receiver.open()
        self.device.read = Mock(side_effect=OSError(errno.ENODEV, "unplugged"))
        with self.assertRaisesRegex(RadioError, "read failed"):
            receiver.receive(0)
        with self.assertRaisesRegex(RadioError, "read failed"):
            receiver.close()
        receiver.close()
        self.usb.util.release_interface.assert_called_once_with(self.device, 0)
        self.usb.util.dispose_resources.assert_called_once_with(self.device)

    def test_device_replaced_during_claim_receives_no_gpio_or_spi(self):
        self.usb.util.claim_interface.side_effect = lambda *_: (self.sysfs / self.port / "devnum").write_text("10")
        with self.assertRaisesRegex(RadioError, "changed"):
            radio.UsbRadio(self.profile, self.port, "meshstick").open()
        self.assertEqual(self.device.writes, [])
        self.usb.util.release_interface.assert_called_once_with(self.device, 0)
        self.usb.util.dispose_resources.assert_called_once_with(self.device)

    def test_short_usb_write_or_reply_is_rejected(self):
        dummy = Mock()
        bridge = radio._CH341(dummy)
        dummy.write.return_value = 1
        with self.assertRaisesRegex(RadioError, "Short CH341 USB write"):
            bridge.outputs(bridge.IDLE)
        dummy.write.side_effect = lambda ep, data, **kw: len(data)
        dummy.read.return_value = b"\0"
        with self.assertRaisesRegex(RadioError, "Short CH341 USB reply"):
            bridge.active(4)
