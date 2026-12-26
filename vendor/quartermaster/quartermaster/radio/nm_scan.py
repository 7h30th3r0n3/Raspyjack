"""An ordinary NetworkManager scan request over one scanner's private bus.

RequestScan({}) is the unrestricted request used by nmcli without SSID options.
This module neither chooses channels nor changes connections or device settings.
The caller still waits for kernel scan events and reads the complete iw cache.
"""

import re
import time


NM = "org.freedesktop.NetworkManager"
ROOT = "/org/freedesktop/NetworkManager"
WIRELESS = NM + ".Device.Wireless"
BUS = "org.freedesktop.DBus"
BUS_PATH = "/org/freedesktop/DBus"
TIMEOUT = 2.0
RETRY = 30.0
HEALTH_RETRY = 5.0
OWNER = re.compile(r":[0-9]+\.[0-9]+\Z")
DEVICE = re.compile(r"/org/freedesktop/NetworkManager/Devices/[0-9]+\Z")
NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,14}\Z")
UNSUPPORTED = {BUS + ".Error.UnknownMethod", BUS + ".Error.UnknownInterface"}
UNCERTAIN = {BUS + ".Error.NoReply", BUS + ".Error.Timeout", BUS + ".Error.Disconnected"}
STALE = {BUS + ".Error.ServiceUnknown", BUS + ".Error.NameHasNoOwner", BUS + ".Error.UnknownObject"}


def system_bus():
    import dbus
    bus = dbus.SystemBus(private=True)
    bus.set_exit_on_disconnect(False)
    return bus


def message(owner, path, interface, method, signature="", *args):
    from dbus.lowlevel import MethodCallMessage
    call = MethodCallMessage(owner, path, interface, method)
    call.set_auto_start(False)
    if hasattr(call, "set_allow_interactive_authorization"):
        call.set_allow_interactive_authorization(False)
    call.append(*args, signature=signature)
    return call


class Requester:
    """Used by one adapter worker, never shared between radios.

    False means no scan request could have been accepted, so nmcli may be used.
    True includes an uncertain reply: a timeout must not send a second request.
    In that case the scanner's existing event/deadline/retry logic takes over.
    """

    def __init__(self, interface, *, bus_factory=None, make_message=None, clock=time.monotonic):
        self.interface, self.clock = interface, clock
        self.bus_factory = bus_factory or system_bus
        self.make_message = make_message or message
        self.bus = self.owner = self.path = None
        self.retry_at = 0.0
        self.closed = False
        self.last_error = ""
        self._health_at, self._wireless_disabled = None, None

    def _call(self, call):
        # dbus-python's low-level binding accepts this timeout positionally.
        # Each scanner owns its connection, so a slow adapter never locks another.
        return self.bus.send_message_with_reply_and_block(call, TIMEOUT)

    def _value(self, owner, path, interface, method, signature="", *args):
        reply = self._call(self.make_message(owner, path, interface, method, signature, *args))
        if reply.get_type() == 3:  # D-Bus ERROR
            raise RuntimeError("NetworkManager scan setup unavailable")
        values = reply.get_args_list()
        if len(values) != 1:
            raise ValueError("Invalid NetworkManager scan setup reply")
        return values[0]

    def _disconnect(self):
        bus, self.bus = self.bus, None
        self.owner = self.path = None
        if bus is not None:
            try:
                bus.close()
            except Exception:
                pass

    def _rejected(self, error):
        if error in UNSUPPORTED:
            self._disconnect()
            self.retry_at = self.clock() + RETRY
            return False
        if error in STALE:
            self.owner = self.path = None
        if error not in UNCERTAIN:
            suffix = str(error or "Rejected").rsplit(".", 1)[-1]
            suffix = suffix if re.fullmatch(r"[A-Za-z0-9_]{1,40}", suffix) else "Rejected"
            self.last_error = "NetworkManager rejected Wi-Fi scan: " + suffix
        return True

    def request(self):
        self.last_error = ""
        if self.closed or not NAME.fullmatch(self.interface) or self.clock() < self.retry_at:
            return False
        # Everything in this block is read-only. Failure here can safely use the
        # existing command-line path, because RequestScan has not been sent.
        try:
            if self.bus is not None and not self.bus.get_is_connected():
                self._disconnect()
            if self.bus is None:
                self.bus = self.bus_factory()
            if self.owner is None:
                self.owner = self._value(BUS, BUS_PATH, BUS, "GetNameOwner", "s", NM)
                if not isinstance(self.owner, str) or not OWNER.fullmatch(self.owner):
                    raise ValueError("Invalid NetworkManager owner")
                self.path = self._value(self.owner, ROOT, NM, "GetDeviceByIpIface", "s", self.interface)
                if not isinstance(self.path, str) or not DEVICE.fullmatch(self.path):
                    raise ValueError("Invalid NetworkManager device")
            call = self.make_message(self.owner, self.path, WIRELESS, "RequestScan", "a{sv}", {})
        except Exception:
            self._disconnect()
            self.retry_at = self.clock() + RETRY
            return False
        try:
            reply = self._call(call)
            if reply.get_type() == 3:
                return self._rejected(reply.get_error_name())
            return True
        except Exception as exc:
            # Some dbus-python versions raise D-Bus errors instead of returning
            # their ERROR message. Only explicit rejection permits a fallback.
            name = getattr(exc, "get_dbus_name", lambda: None)()
            if name and name not in UNCERTAIN:
                return self._rejected(name)
            # Sending may have succeeded even though its reply was lost. Close
            # this connection and resolve fresh names on the next scheduled ask.
            self._disconnect()
            return True

    def wireless_disabled(self):
        """Read global NM policy only on an error path, at most once per five seconds."""
        now = self.clock()
        if self.closed or (self._health_at is not None and now - self._health_at < HEALTH_RETRY):
            return self._wireless_disabled
        self._health_at, self._wireless_disabled = now, None
        try:
            if self.bus is not None and not self.bus.get_is_connected():
                self._disconnect()
            if self.bus is None:
                self.bus = self.bus_factory()
            owner = self.owner or self._value(BUS, BUS_PATH, BUS, "GetNameOwner", "s", NM)
            if not isinstance(owner, str) or not OWNER.fullmatch(owner):
                return None
            enabled = self._value(owner, ROOT, BUS + ".Properties", "Get", "ss", NM, "WirelessEnabled")
            if isinstance(enabled, (bool, int)) and enabled in (0, 1):
                self._wireless_disabled = not bool(enabled)
        except Exception:
            pass
        return self._wireless_disabled

    def close(self):
        self.closed = True
        self._disconnect()
