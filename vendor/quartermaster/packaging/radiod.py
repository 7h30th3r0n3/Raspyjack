"""Quartermaster radio helper: the one privileged step Deep scan, direct scans, radio tuning and the node modes need.

systemd starts it on the first connection to /run/quartermaster/radio.sock, as a dynamic user holding only
CAP_NET_ADMIN and CAP_NET_RAW. It takes a fixed set of JSON commands from members of the quartermaster-radio group
and checks every argument. It has no command for the regulatory domain, never touches a radio that is not on USB,
and runs no shell. The only frames it sends are a node's own messages on 2.4 GHz channel 6, built here, while Biscuit
or JCMK node mode runs. Everything a connection changes is put back when that connection closes, and what a crash
left behind is put back at the next start.
"""

import array
import collections
from contextlib import contextmanager
import errno
import fcntl
import grp
import json
import math
import os
import pwd
import re
import select
import signal
import socket
import struct
import subprocess
import sys
import threading
import time

VERSION = 1
SOCKET_PATH = "/run/quartermaster/radio.sock"
GROUP = "quartermaster-radio"
SYS_NET = "/sys/class/net"
SYS_PHY = "/sys/class/ieee80211"
SYS_USB = "/sys/bus/usb/devices"
DEV_USB = "/dev/bus/usb"
PROC_ROUTE = "/proc/net/route"
PROC_IPV6_ROUTE = "/proc/net/ipv6_route"
MAX_MESSAGE = 4096
MAX_CLIENTS = 2
MAX_MONITORS = 6
MAX_SCANS = 4
SCAN_THREADS = 2 * MAX_SCANS
MAX_ID = 2 ** 31 - 1
MAX_PLAN = 64
MAX_SCAN_FREQS = 256
MIN_DWELL, MAX_DWELL, IW_DWELL = 60, 1000, 250
IDLE_EXIT = 60.0
SCAN_TIMEOUT = 20
SCAN_DRAIN_TIMEOUT = 3.0
CHUNK = 60 * 1024
BATCH_BYTES, BATCH_SECONDS = 64 * 1024, 0.02
RCVBUF = 4 * 1024 * 1024
DRIVERS = frozenset({"mt7921u", "mt7925u", "mt76x2u", "mt76x0u", "rtw88_8822bu", "rtw88_8821cu", "ath9k_htc"})
RESET_IDS = frozenset({"0e8d:7961", "0e8d:7925", "0e8d:7612", "0e8d:7610", "0bda:b812", "0bda:c811", "0cf3:9271"})
RESET_GAP, RESET_MAX, RESET_WINDOW = 5.0, 3, 600.0
USBDEVFS_RESET = 0x5514
COMMANDS = {"hello": (), "adapters": (), "monitor_status": (), "scan": ("iface", "freqs"), "tune": ("iface",), "untune": ("iface",),
            "exclusive_start": ("iface", "expected_phy", "expected_ifindex"),
            "exclusive_scan": ("iface", "freqs"), "exclusive_release": ("iface",),
            "exclusive_tune": ("iface", "enabled"),
            "monitor_start": ("iface",), "hop_plan": ("vif", "plan"), "capture": ("vif", "mgmt_only"),
            "monitor_stop": ("vif",), "usb_reset": ("port",), "biscuit_node": ("vif", "device", "tag"),
            "jcmk_node": ("vif", "core"), "jcmk_pair": ("vif", "core")}
REQUIRED = {"scan": ("iface",), "tune": ("iface",), "untune": ("iface",), "monitor_start": ("iface",),
            "exclusive_start": ("iface", "expected_phy", "expected_ifindex"),
            "exclusive_scan": ("iface", "freqs"), "exclusive_release": ("iface",),
            "exclusive_tune": ("iface", "enabled"),
            "hop_plan": ("vif", "plan"), "capture": ("vif",), "monitor_stop": ("vif",), "usb_reset": ("port",),
            "biscuit_node": ("vif", "device"), "jcmk_node": ("vif",), "jcmk_pair": ("vif", "core")}
TOOLS = {"iw": ("/usr/sbin/iw", "/sbin/iw", "/usr/bin/iw"), "ip": ("/usr/sbin/ip", "/sbin/ip", "/usr/bin/ip", "/bin/ip")}
_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,14}")
_VIF = re.compile(r"qmmon[0-9]")
_ANSWERER = re.compile(r"qmack[0-9]")
_MAC = re.compile(r"[0-9a-f]{2}(?::[0-9a-f]{2}){5}")
_PORT = re.compile(r"[1-9][0-9]{0,2}-[1-9][0-9]{0,2}(?:\.[1-9][0-9]{0,2}){0,5}")

FLOCK_OUIS = (
    0x70c94e, 0x3c9180, 0xd8f3bc, 0x803049, 0xb83532, 0x145afc, 0x744ca1, 0x083a88, 0x9c2f9d, 0xc03532,
    0x940853, 0xe4aaea, 0xf46add, 0xe00af6, 0x24b2b9, 0x00f48d, 0xd03957, 0xe8d0fc, 0xe04f43, 0xb81ea4,
    0x700894, 0x588e81, 0xec1bbd, 0x5800e3, 0x9035ea, 0x5c93a2, 0x646e69, 0x14b5cd, 0xb41e52, 0x00037f,
    0x826bf2)

NETLINK_GENERIC, GENL_ID_CTRL = 16, 0x10
CTRL_CMD_GETFAMILY, CTRL_ATTR_FAMILY_ID, CTRL_ATTR_FAMILY_NAME = 3, 1, 2
NL80211_CMD_SET_WIPHY = 2
NL80211_ATTR_IFINDEX, NL80211_ATTR_WIPHY_FREQ = 3, 38
NL80211_ATTR_CHANNEL_WIDTH, NL80211_ATTR_CENTER_FREQ1 = 159, 160
NL80211_CHAN_WIDTH_20_NOHT = 0
NLM_F_REQUEST, NLM_F_ACK, NLMSG_ERROR = 1, 4, 2
SO_ATTACH_FILTER, SO_LOCK_FILTER, SO_RCVBUFFORCE = 26, 44, 33
SOL_PACKET, PACKET_STATISTICS, ETH_P_ALL = 263, 6, 3


class Refused(Exception):
    pass


def _valid_power(value):
    return type(value) in (int, float) and math.isfinite(value) and -100 <= value <= 100


def bpf_program(ouis=FLOCK_OUIS, mgmt_only=False):
    """The fixed classic BPF the capture socket gets, as (code, jt, jf, k) rows.

    X holds the radiotap length. Kept: beacons, probe requests and responses, deauth, disassoc and action frames at
    up to 2048 bytes; other management frames and data frames only when a Flock prefix sends them or, for data,
    is sent to, at header length. Everything else, control frames and protocol versions other than 0 are dropped
    in the kernel."""
    rows, labels = [], {}

    def op(code, k=0, jt=None, jf=None):
        rows.append([code, jt, jf, k])

    def label(name):
        labels[name] = len(rows)

    def addr_check(offset, match):
        op(0x40, offset)
        op(0x74, 8)
        for oui in ouis:
            op(0x15, oui, match, None)

    op(0x30, 3)
    op(0x64, 8)
    op(0x07)
    op(0x30, 2)
    op(0x4c)
    op(0x07)
    op(0x50, 0)
    op(0x45, 0x03, "drop", None)
    op(0x02, 0)
    op(0x54, 0x0c)
    op(0x15, 0x00, None, "notmgmt")
    op(0x60, 0)
    op(0x54, 0xf0)
    for subtype in (0x80, 0x50, 0x40, 0xc0, 0xa0, 0xd0):
        op(0x15, subtype, "full", None)
    addr_check(10, "head24")
    addr_check(16, "head24")
    op(0x06, 0)
    label("notmgmt")
    op(0x15, 0x08, None, "drop")
    if mgmt_only:
        op(0x06, 0)
    else:
        addr_check(10, "head32")
        op(0x50, 4)
        op(0x45, 0x01, "drop", None)
        addr_check(4, "head32")
    label("drop")
    op(0x06, 0)
    label("full")
    op(0x87)
    op(0x04, 2048)
    op(0x16)
    label("head24")
    op(0x87)
    op(0x04, 24)
    op(0x16)
    label("head32")
    op(0x87)
    op(0x04, 32)
    op(0x16)
    program = []
    for at, (code, jt, jf, k) in enumerate(rows):
        jumps = []
        for target in (jt, jf):
            if target is None:
                jumps.append(0)
            else:
                distance = labels[target] - at - 1
                if not 0 <= distance <= 255:
                    raise ValueError("jump too far")
                jumps.append(distance)
        program.append((code, jumps[0], jumps[1], k))
    return program


def _pack_program(program):
    return b"".join(struct.pack("HBBI", *row) for row in program)


def _tool(name):
    for path in TOOLS[name]:
        if os.path.exists(path):
            return path
    return TOOLS[name][0]


def _read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            return handle.read().strip()
    except OSError:
        return ""


def parse_phy(text):
    """{"monitor": bool, "freqs": {MHz: {"dbm": float or None, "no_ir": bool}}} of the enabled channels."""
    freqs, modes, section = {}, set(), None
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("Supported interface modes:"):
            section = "modes"
            continue
        if section == "modes":
            if stripped.startswith("* "):
                modes.add(stripped[2:].strip())
                continue
            section = None
        match = re.match(r"\* (\d+)(?:\.\d+)? MHz \[\d+\](.*)", stripped)
        if match:
            rest = match.group(2)
            if "disabled" in rest:
                continue
            power = re.search(r"\(([0-9.]+) dBm\)", rest)
            freqs[int(match.group(1))] = {"dbm": float(power.group(1)) if power else None,
                                          "no_ir": "no IR" in rest or "passive scanning" in rest}
    return {"monitor": "monitor" in modes, "freqs": freqs}


def parse_dev(text):
    info = {"type": "", "freq": None, "txpower": None, "ifindex": None, "addr": ""}
    for line in text.splitlines():
        words = line.split()
        if not words:
            continue
        if words[0] == "type" and len(words) > 1:
            info["type"] = words[1]
        elif words[0] == "ifindex" and len(words) > 1 and words[1].isdigit():
            info["ifindex"] = int(words[1])
        elif words[0] == "addr" and len(words) > 1:
            info["addr"] = words[1].lower()
        elif words[0] == "channel":
            match = re.search(r"\((\d+) MHz\)", line)
            if match:
                info["freq"] = int(match.group(1))
        elif words[0] == "txpower" and len(words) > 1:
            try:
                info["txpower"] = float(words[1])
            except ValueError:
                pass
    return info


class Nl80211:
    """Channel hops over nl80211, from one socket: no process per hop."""

    def __init__(self):
        self.sock = socket.socket(socket.AF_NETLINK, socket.SOCK_RAW, NETLINK_GENERIC)
        self.sock.bind((0, 0))
        self.sock.settimeout(1.0)
        self.seq = 0
        self.family = self._family()

    @staticmethod
    def _attr(kind, payload):
        size = 4 + len(payload)
        return struct.pack("HH", size, kind) + payload + b"\0" * ((4 - size % 4) % 4)

    def _send(self, kind, cmd, attrs):
        self.seq += 1
        body = struct.pack("BBH", cmd, 1, 0) + b"".join(attrs)
        self.sock.send(struct.pack("IHHII", 16 + len(body), kind, NLM_F_REQUEST | NLM_F_ACK, self.seq, 0) + body)
        return self.seq

    def _family(self):
        seq = self._send(GENL_ID_CTRL, CTRL_CMD_GETFAMILY, [self._attr(CTRL_ATTR_FAMILY_NAME, b"nl80211\0")])
        while True:
            data = self.sock.recv(65536)
            at = 0
            while at + 16 <= len(data):
                length, kind, _, got, _ = struct.unpack_from("IHHII", data, at)
                if got == seq and kind == NLMSG_ERROR:
                    code = struct.unpack_from("i", data, at + 16)[0]
                    if code:
                        raise OSError(-code, "nl80211 not found")
                elif got == seq:
                    pos = at + 20
                    while pos + 4 <= at + length:
                        size, attr = struct.unpack_from("HH", data, pos)
                        if attr == CTRL_ATTR_FAMILY_ID:
                            return struct.unpack_from("H", data, pos + 4)[0]
                        pos += (size + 3) & ~3
                at += (length + 3) & ~3

    def set_freq(self, ifindex, freq):
        u32 = lambda value: struct.pack("I", value)
        seq = self._send(self.family, NL80211_CMD_SET_WIPHY, [
            self._attr(NL80211_ATTR_IFINDEX, u32(ifindex)), self._attr(NL80211_ATTR_WIPHY_FREQ, u32(freq)),
            self._attr(NL80211_ATTR_CHANNEL_WIDTH, u32(NL80211_CHAN_WIDTH_20_NOHT)),
            self._attr(NL80211_ATTR_CENTER_FREQ1, u32(freq))])
        while True:
            data = self.sock.recv(65536)
            _, kind, _, got, _ = struct.unpack_from("IHHII", data, 0)
            if got == seq and kind == NLMSG_ERROR:
                code = struct.unpack_from("i", data, 16)[0]
                if code:
                    raise OSError(-code, os.strerror(-code))
                return

    def close(self):
        self.sock.close()


class ScanCompletion:
    """A subscribed scan event socket, ready before a trigger is sent.

    The combined iw scan command can wake for another radio. This listener uses
    the target interface index and never turns a lost event into success.
    """

    def __init__(self, make_socket=socket.socket, clock=time.monotonic):
        self.clock = clock
        self.sock = make_socket(socket.AF_NETLINK, socket.SOCK_RAW, NETLINK_GENERIC)
        try:
            self.sock.bind((0, 0))
            self.sock.settimeout(1.0)
            body = struct.pack("BBH", CTRL_CMD_GETFAMILY, 1, 0) + \
                Nl80211._attr(CTRL_ATTR_FAMILY_NAME, b"nl80211\0")
            self.sock.send(struct.pack("IHHII", 16 + len(body), GENL_ID_CTRL, NLM_F_REQUEST, 1, 0) + body)
            self.family, group = self._family()
            self.sock.setsockopt(270, 1, struct.pack("I", group))  # SOL_NETLINK, NETLINK_ADD_MEMBERSHIP
        except BaseException:
            self.sock.close()
            raise

    @staticmethod
    def messages(data):
        at = 0
        while at < len(data):
            if len(data) - at < 16:
                raise OSError(errno.EPROTO, "short scan event header")
            length, kind, _, seq, _ = struct.unpack_from("IHHII", data, at)
            if length < 16 or length > len(data) - at:
                raise OSError(errno.EPROTO, "invalid scan event length")
            yield kind, seq, data[at + 16:at + length]
            at += (length + 3) & ~3

    @staticmethod
    def attributes(data):
        at = 0
        while at < len(data):
            if len(data) - at < 4:
                raise OSError(errno.EPROTO, "short scan attribute")
            length, kind = struct.unpack_from("HH", data, at)
            if length < 4 or length > len(data) - at:
                raise OSError(errno.EPROTO, "invalid scan attribute length")
            yield kind & 0x3fff, data[at + 4:at + length]
            at += (length + 3) & ~3

    def _receive(self):
        data, _, flags, _ = self.sock.recvmsg(65536)
        if not data or flags & socket.MSG_TRUNC:
            raise OSError(errno.ENOBUFS, "scan events lost")
        return data

    def _family(self):
        until = self.clock() + 2.0
        while self.clock() < until:
            for kind, seq, body in self.messages(self._receive()):
                if seq != 1:
                    continue
                if kind == NLMSG_ERROR:
                    if len(body) < 4:
                        raise OSError(errno.EPROTO, "invalid scan family reply")
                    code = struct.unpack_from("i", body)[0]
                    if code:
                        raise OSError(-code, "scan family unavailable")
                    continue
                if kind != GENL_ID_CTRL or len(body) < 4:
                    continue
                attrs = dict(self.attributes(body[4:]))
                family = attrs.get(CTRL_ATTR_FAMILY_ID, b"")
                if len(family) != 2:
                    raise OSError(errno.EPROTO, "scan family unavailable")
                for _, group in self.attributes(attrs.get(7, b"")):  # CTRL_ATTR_MCAST_GROUPS
                    values = dict(self.attributes(group))
                    if values.get(1, b"").rstrip(b"\0") == b"scan" and len(values.get(2, b"")) == 4:
                        return struct.unpack("H", family)[0], struct.unpack("I", values[2])[0]
        raise OSError(errno.ENOTSUP, "scan multicast group unavailable")

    def discard(self):
        """Discard queued events only while no scan is outstanding, before the next trigger."""
        self.sock.settimeout(0.0)
        try:
            for _ in range(32):
                try:
                    data = self._receive()
                except BlockingIOError:
                    return
                for kind, _, _ in self.messages(data):
                    if kind == 4:  # NLMSG_OVERRUN
                        raise OSError(errno.ENOBUFS, "scan events lost")
            raise OSError(errno.ENOBUFS, "scan event queue did not settle")
        finally:
            self.sock.settimeout(1.0)

    def wait(self, ifindex, seconds):
        until = self.clock() + seconds
        while self.clock() < until:
            self.sock.settimeout(min(1.0, max(0.001, until - self.clock())))
            try:
                data = self._receive()
            except socket.timeout:
                continue
            for kind, _, body in self.messages(data):
                if kind in (NLMSG_ERROR, 4):
                    raise OSError(errno.ENOBUFS, "scan event stream failed")
                if kind != self.family or len(body) < 4 or body[0] not in (34, 35):
                    continue  # NL80211_CMD_NEW_SCAN_RESULTS, NL80211_CMD_SCAN_ABORTED
                index = dict(self.attributes(body[4:])).get(NL80211_ATTR_IFINDEX, b"")
                if len(index) == 4 and struct.unpack("I", index)[0] == ifindex:
                    return body[0] == 34
        raise OSError(errno.ETIMEDOUT, "scan completion timed out")

    def close(self):
        self.sock.close()


class Capture:
    """A receive-only packet socket on one monitor interface. It has no way to send."""

    def __init__(self, vif, program):
        sock = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, 0)
        try:
            code = array.array("B", _pack_program(program))
            fprog = struct.pack("HP", len(program), code.buffer_info()[0])
            sock.setsockopt(socket.SOL_SOCKET, SO_ATTACH_FILTER, fprog)
            sock.setsockopt(socket.SOL_SOCKET, SO_LOCK_FILTER, 1)
            try:
                sock.setsockopt(socket.SOL_SOCKET, SO_RCVBUFFORCE, RCVBUF)
            except OSError:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, RCVBUF)
            sock.bind((vif, ETH_P_ALL))
        except BaseException:
            sock.close()
            raise
        self._sock = sock

    def fileno(self):
        return self._sock.fileno()

    def recv_into(self, buffer):
        return self._sock.recv_into(buffer)

    def stats(self):
        try:
            received, dropped = struct.unpack("II", self._sock.getsockopt(SOL_PACKET, PACKET_STATISTICS, 8))
        except OSError:
            return 0, 0
        return received, dropped

    def close(self):
        self._sock.close()


class System:
    """What the helper reads and runs. Every command is a fixed tool with a list of checked words: never a shell."""

    def __init__(self, sys_net=SYS_NET, route=PROC_ROUTE, runner=subprocess.run, sys_phy=SYS_PHY, sys_usb=SYS_USB,
                 dev_usb=DEV_USB, ipv6_route=PROC_IPV6_ROUTE):
        self.sys_net, self.route, self.runner, self.sys_phy = sys_net, route, runner, sys_phy
        self.sys_usb, self.dev_usb = sys_usb, dev_usb
        self.ipv6_route = ipv6_route
        self._nl = None
        self._nl_lock = threading.Lock()

    def run(self, tool, *words, timeout=10):
        args = [_tool(tool)] + [str(word) for word in words]
        for word in args[1:]:
            if not word or word.startswith("-") or any(c in word for c in "\0\n;|&$`<>\\'\" "):
                raise Refused("bad argument")
        result = self.runner(args, capture_output=True, text=True, errors="replace", timeout=timeout, check=False)
        return result.returncode, result.stdout or "", (result.stderr or "").strip()

    def wireless(self):
        try:
            return sorted(n for n in os.listdir(self.sys_net) if os.path.exists(os.path.join(self.sys_net, n, "phy80211")))
        except OSError:
            return []

    def phy(self, iface):
        return _read(os.path.join(self.sys_net, iface, "phy80211", "name"))

    def ifindex(self, iface):
        try:
            value = int(_read(os.path.join(self.sys_net, iface, "ifindex")))
            return value if value > 0 else None
        except ValueError:
            return None

    def driver(self, iface):
        try:
            return os.path.basename(os.path.realpath(os.path.join(self.sys_net, iface, "device", "driver")))
        except OSError:
            return ""

    def usb(self, iface):
        node = os.path.realpath(os.path.join(self.sys_net, iface, "device"))
        for _ in range(8):
            if os.path.exists(os.path.join(node, "idVendor")):
                return True
            parent = os.path.dirname(node)
            if parent == node:
                break
            node = parent
        return False

    def mac(self, iface):
        return _read(os.path.join(self.sys_net, iface, "address")).lower()

    def exists(self, iface):
        return os.path.exists(os.path.join(self.sys_net, iface))

    def phy_exists(self, phy):
        return os.path.exists(os.path.join(self.sys_phy, phy))

    def default_route(self, iface):
        try:
            with open(self.route, encoding="ascii", errors="replace") as handle:
                for line in handle.readlines()[1:]:
                    words = line.split()
                    if len(words) > 2 and words[0] == iface and words[1] == "00000000":
                        return True
        except OSError:
            pass
        return False

    def connected(self, iface):
        code, out, _ = self.run("iw", "dev", iface, "link")
        return code == 0 and out.lstrip().startswith("Connected")

    def scan_identity(self, iface):
        """Identity and link state of one current interface; errors are not permission to take it."""
        try:
            index = int(_read(os.path.join(self.sys_net, iface, "ifindex")))
            up = bool(int(_read(os.path.join(self.sys_net, iface, "flags")), 0) & 1)
        except ValueError:
            raise Refused("scan interface state unavailable") from None
        phy, mac = self.phy(iface), self.mac(iface)
        if not phy or not mac or index <= 0:
            raise Refused("scan interface identity unavailable")
        return {"phy": phy, "mac": mac, "ifindex": index, "up": up}

    def nm_unmanaged(self, iface):
        """Read only. The ordinary user's lease worker changes NetworkManager ownership."""
        bus = None
        try:
            import dbus
            from dbus.lowlevel import MethodCallMessage, MESSAGE_TYPE_ERROR
            bus = dbus.SystemBus(private=True)
            bus.set_exit_on_disconnect(False)
            def call(path, interface, method, argument):
                message = MethodCallMessage("org.freedesktop.NetworkManager", path, interface, method)
                message.set_auto_start(False)
                message.append(argument, signature="s")
                reply = bus.send_message_with_reply_and_block(message, 2.0)
                if reply.get_type() == MESSAGE_TYPE_ERROR:
                    raise Refused("NetworkManager ownership unavailable")
                return reply.get_args_list()[0]
            path = call("/org/freedesktop/NetworkManager", "org.freedesktop.NetworkManager",
                        "GetDeviceByIpIface", iface)
            state = call(path, "org.freedesktop.DBus.Properties", "GetAll",
                         "org.freedesktop.NetworkManager.Device")
            return (state.get("Interface") == iface and state.get("DeviceType") == 2 and
                    state.get("Managed") == 0 and state.get("State") == 10 and
                    state.get("ActiveConnection") == "/")
        except Exception:
            return False
        finally:
            if bus is not None:
                try:
                    bus.close()
                except Exception:
                    pass

    def scan_safe(self, iface, identity):
        current = self.scan_identity(iface)
        if any(current[k] != identity[k] for k in ("phy", "mac", "ifindex")) or not self.nm_unmanaged(iface):
            raise Refused("exclusive scan ownership changed")
        code, out, _ = self.run("iw", "dev", iface, "link", timeout=2)
        if code or out.strip() != "Not connected.":
            raise Refused("scan adapter is connected or its state is unavailable")
        try:
            with open(self.route, encoding="ascii", errors="strict") as handle:
                for line in handle.readlines()[1:]:
                    words = line.split()
                    if len(words) > 2 and words[0] == iface and words[1] == "00000000":
                        raise Refused("scan adapter has a default route")
            with open(self.ipv6_route, encoding="ascii", errors="strict") as handle:
                for line in handle:
                    words = line.split()
                    if len(words) >= 10 and words[-1] == iface and words[0] == "0" * 32 and words[1] == "00":
                        raise Refused("scan adapter has a default route")
        except (OSError, UnicodeError):
            raise Refused("scan routing state unavailable") from None

    def scan_idle(self, iface, identity):
        """Only kernel ENOENT proves no scan is outstanding. Abort acknowledgement alone does not."""
        until = time.monotonic() + SCAN_DRAIN_TIMEOUT
        while True:
            self.scan_safe(iface, identity)
            code, _, err = self.run("iw", "dev", iface, "scan", "abort", timeout=1)
            # nl80211_abort_scan: unsupported => EOPNOTSUPP; pending scan => 0;
            # no scan_req => ENOENT. Never accept another command failure as idle.
            if code and re.search(r"\(-2\)\s*$", err):
                return
            if code or time.monotonic() >= until:
                raise Refused("exclusive scan release pending")
            time.sleep(0.05)

    def scan_restore_link(self, iface, identity):
        self.scan_safe(iface, identity)
        if not identity["up"]:
            code, _, _ = self.run("ip", "link", "set", iface, "down")
            if code:
                raise Refused("exclusive scan link restore pending")

    def scan_events(self):
        return ScanCompletion()

    def phy_info(self, phy):
        code, out, _ = self.run("iw", "phy", phy, "info")
        return parse_phy(out) if code == 0 else {"monitor": False, "freqs": {}}

    def dev_info(self, iface):
        code, out, _ = self.run("iw", "dev", iface, "info")
        return parse_dev(out) if code == 0 else parse_dev("")

    def power_save(self, iface):
        code, out, _ = self.run("iw", "dev", iface, "get", "power_save")
        if code == 0 and "off" in out.lower():
            return "off"
        return "on" if code == 0 else None

    def scan_power_save(self, iface):
        """A saved restore value needs an explicit driver reply, never a guessed default."""
        code, out, _ = self.run("iw", "dev", iface, "get", "power_save", timeout=2)
        match = re.fullmatch(r"\s*Power save:\s*(on|off)\s*", out, re.IGNORECASE) if code == 0 else None
        return match.group(1).lower() if match else None

    def regdom(self):
        code, out, _ = self.run("iw", "reg", "get")
        match = re.search(r"country ([A-Z0-9]{2}):", out) if code == 0 else None
        return match.group(1) if match else ""

    def set_freq(self, vif, ifindex, freq):
        """True over nl80211, False after falling back to iw (slower, so the dwell must be longer)."""
        try:
            if ifindex is None:
                raise OSError("no interface index")
            with self._nl_lock:
                if self._nl is None:
                    self._nl = Nl80211()
                self._nl.set_freq(ifindex, freq)
            return True
        except OSError:
            code, _, err = self.run("iw", "dev", vif, "set", "freq", freq)
            if code:
                raise Refused("channel change failed: %s" % err[:60])
            return False

    def capture(self, vif, mgmt_only):
        return Capture(vif, bpf_program(mgmt_only=mgmt_only))

    def node_socket(self, vif):
        return NodeSocket(vif, pager_address(bytes.fromhex(self.mac(vif).replace(":", ""))))

    def usb_device(self, port):
        """(vendor:product, bus number, device number, has a network interface) of a USB device, or None."""
        node = os.path.join(self.sys_usb, port)
        usb_id = "%s:%s" % (_read(os.path.join(node, "idVendor")).lower(),
                            _read(os.path.join(node, "idProduct")).lower())
        bus, dev = _read(os.path.join(node, "busnum")), _read(os.path.join(node, "devnum"))
        if not bus.isdigit() or not dev.isdigit():
            return None
        try:
            parts = [p for p in os.listdir(node) if p.startswith(port + ":")]
        except OSError:
            return None
        working = any(os.path.isdir(os.path.join(node, p, sub)) and os.listdir(os.path.join(node, p, sub))
                      for p in parts for sub in ("net", "ieee80211"))
        return usb_id, int(bus), int(dev), working

    def usb_reset(self, bus, dev):
        """USBDEVFS_RESET on the device's own node, which the udev rule lets this helper's group write."""
        fd = os.open(os.path.join(self.dev_usb, "%03d" % bus, "%03d" % dev), os.O_WRONLY | os.O_CLOEXEC)
        try:
            fcntl.ioctl(fd, USBDEVFS_RESET, 0)
        finally:
            os.close(fd)


class Hopper(threading.Thread):
    """One per monitor. A new plan starts when the running one has finished its cycle, so no step is cut short."""

    def __init__(self, system, vif, ifindex, plan):
        super().__init__(daemon=True, name="hop-" + vif)
        self.system, self.vif, self.ifindex, self.plan = system, vif, ifindex, plan
        self.pending = None
        self.stopped = threading.Event()
        self.freq, self.switched_at, self.error = 0, 0.0, ""
        self.cycle_ms = None
        self.metrics_lock = threading.Lock()
        self.visits = {}
        self.tune_failures = 0

    def replace(self, plan):
        self.pending = plan

    def run(self):
        while not self.stopped.is_set():
            pending, self.pending = self.pending, None
            if pending is not None:
                self.plan = pending
            began = time.monotonic()
            for freq, dwell in self.plan:
                if self.stopped.is_set():
                    return
                try:
                    fast = self.system.set_freq(self.vif, self.ifindex, freq)
                except Exception as exc:
                    self.error = str(exc)[:80]
                    with self.metrics_lock:
                        self.tune_failures += 1
                    self.stopped.wait(1.0)
                    continue
                self.freq, self.switched_at = freq, time.monotonic()
                with self.metrics_lock:
                    visits = self.visits.get(freq, (0, 0.0))[0]
                    if freq in self.visits or len(self.visits) < 512:
                        self.visits[freq] = (visits + 1, self.switched_at)
                self.stopped.wait((dwell if fast else max(dwell, IW_DWELL)) / 1000.0)
            self.cycle_ms = round(1000 * (time.monotonic() - began))

    def metrics(self):
        now = time.monotonic()
        with self.metrics_lock:
            bands = {}
            for band, lo, hi in (("2.4", 2400, 2500), ("5", 4900, 5925), ("6", 5925, 7126)):
                found = {f: item for f, item in self.visits.items() if lo <= f < hi}
                bands[band] = {"frequencies": sorted(found), "visits": sum(v[0] for v in found.values()),
                               "oldest_seconds": max((max(0.0, now - v[1]) for v in found.values()), default=None)}
            return {"bands": bands, "tune_failures": self.tune_failures}

    def stop(self):
        self.stopped.set()


class Session:
    """One client connection and everything it changed."""

    def __init__(self, helper, send, uid=0):
        self.helper, self.system, self._send = helper, helper.system, send
        self.uid = uid
        self.tuned = {}
        self.monitors = {}
        self.scanning = set()
        self.exclusives = {}
        self.scan_attempts = {}
        self.scan_threads = 0
        self.closed = False
        self.lock = threading.Lock()
        self.busy = threading.Lock()

    def send(self, kind, payload):
        with self.lock:
            self._send(kind + payload)

    def reply(self, answer):
        """One answer, its chunks sent together so that no other answer comes in between."""
        body = json.dumps(answer, separators=(",", ":")).encode()
        if len(body) <= CHUNK:
            messages = [b"J" + body]
        else:
            text = answer.pop("text", "").encode()
            pieces = [text[i:i + CHUNK] for i in range(0, len(text), CHUNK)]
            messages = [b"J" + json.dumps(dict(answer, chunks=len(pieces)), separators=(",", ":")).encode()]
            messages += [b"C" + piece for piece in pieces]
        with self.lock:
            for message in messages:
                self._send(message)

    def answer(self, raw):
        self.reply(self.handle(raw))

    def answer_quietly(self, raw):
        try:
            self.answer(raw)
        except OSError:
            pass

    def scan_quietly(self, raw):
        try:
            self.answer_quietly(raw)
        finally:
            with self.helper.lock:
                self.scan_threads -= 1

    def handle(self, raw):
        rid = request_id(raw)
        try:
            answer = dict(self.command(parse_request(raw)), ok=True)
        except Refused as exc:
            answer = {"ok": False, "error": str(exc)[:120]}
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            answer = {"ok": False, "error": ("%s: %s" % (type(exc).__name__, exc))[:120]}
        if rid is not None:
            answer["id"] = rid
        return answer

    def command(self, request):
        cmd = request["cmd"]
        args = {k: v for k, v in request.items() if k not in ("cmd", "id")}
        if cmd in ("scan", "exclusive_scan"):
            return getattr(self, "do_" + cmd)(**args)
        with self.busy:
            if self.closed:
                raise Refused("the helper is stopping")
            return getattr(self, "do_" + cmd)(**args)

    def do_hello(self):
        return {"version": VERSION, "caps": sorted(COMMANDS),
                "features": ["scan_freqs", "exclusive_scan_v1", "selected_scan_v1", "exclusive_tuning_v1"],
                "regdom": self.system.regdom()}

    def do_adapters(self):
        found = []
        for iface in self.system.wireless():
            if _VIF.fullmatch(iface) or _ANSWERER.fullmatch(iface):
                continue
            phy = self.system.phy(iface)
            info = self.system.phy_info(phy) if phy else {"monitor": False, "freqs": {}}
            found.append({"interface": iface, "phy": phy, "driver": self.system.driver(iface),
                          "ifindex": self.system.ifindex(iface),
                          "usb": self.system.usb(iface), "connected": self.system.connected(iface),
                          "default_route": self.system.default_route(iface), "monitor": info["monitor"],
                          "freqs": sorted(info["freqs"])})
        return {"adapters": found}

    def do_monitor_status(self):
        """Counters from this connection's monitors. Does not change a plan, interface or radio."""
        found = []
        for vif, entry in self.monitors.items():
            hopper, relay = entry.get("hopper"), entry.get("relay")
            item = hopper.metrics() if hopper is not None else {"bands": {}, "tune_failures": 0}
            item.update(interface=vif, received=relay.received if relay is not None else 0,
                        dropped=relay.dropped if relay is not None else 0,
                        lost_batches=relay.lost_batches if relay is not None else 0)
            found.append(item)
        return {"monitors": found}

    def _external(self, iface):
        iface = check_name(iface)
        if _VIF.fullmatch(iface) or _ANSWERER.fullmatch(iface) or iface not in self.system.wireless():
            raise Refused("not a Wi-Fi adapter")
        if not self.system.usb(iface):
            raise Refused("not a USB adapter")
        return iface

    def do_scan(self, iface, freqs=None):
        iface = self._external(iface)
        return self._scan(iface, freqs)

    def _scan(self, iface, freqs, exclusive=None):
        phy = self.system.phy(iface)
        words = ["dev", iface, "scan"]
        with self.helper.lock:
            if self.closed:
                raise Refused("the helper is stopping")
            owner = self.helper.exclusive.get(phy)
            if (owner is not None and owner is not exclusive) or phy in self.helper.scan_recovery:
                raise Refused("busy: adapter has an exclusive scan owner")
            if (not phy or phy in self.helper.scanning or phy in self.helper.tuning_busy or
                    self.helper.tuning_pending(phy) or
                    len(self.helper.scanning) >= MAX_SCANS or
                    any(e["phy"] == phy for s in self.helper.sessions for e in s.monitors.values())):
                raise Refused("busy: a scan is running")
            if exclusive is not None and exclusive["closing"]:
                raise Refused("exclusive scan is stopping")
            if exclusive is not None and exclusive.get("mutating"):
                raise Refused("busy: exclusive radio tuning is changing")
            self.scanning.add(iface)
            self.helper.scanning.add(phy)
            if exclusive is not None:
                exclusive["done"].clear()
        try:
            if freqs is not None:
                allowed = self.system.phy_info(phy)["freqs"]
                words += ["freq"] + [str(f) for f in check_freqs(freqs, allowed, MAX_SCAN_FREQS)]
            if exclusive is not None:
                self.system.scan_safe(iface, exclusive["identity"])
                events = exclusive["events"]
                events.discard()
                exclusive["settled"] = False
                began = time.monotonic()
                code, out, err = self.system.run("iw", "dev", iface, "scan", "trigger", *words[3:], timeout=3)
                if not code:
                    finished = events.wait(exclusive["identity"]["ifindex"],
                                           max(0.001, SCAN_TIMEOUT - (time.monotonic() - began)))
                    exclusive["settled"] = True
                    if not finished:
                        raise Refused("exclusive scan was aborted")
                    code, out, err = self.system.run("iw", "dev", iface, "scan", "dump", timeout=3)
            else:
                code, out, err = self.system.run("iw", *words, timeout=SCAN_TIMEOUT)
        finally:
            with self.helper.lock:
                self.scanning.discard(iface)
                self.helper.scanning.discard(phy)
                if exclusive is not None:
                    exclusive["done"].set()
            self.helper.retry_closed_tuning(phy)
        if code:
            raise Refused(err.splitlines()[-1][:100] if err else "scan failed")
        return {"text": out}

    def do_exclusive_start(self, iface, expected_phy, expected_ifindex):
        iface = self._external(iface)
        identity = self.system.scan_identity(iface)
        if (not isinstance(expected_phy, str) or not _NAME.fullmatch(expected_phy) or
                type(expected_ifindex) is not int or expected_ifindex <= 0 or
                identity["phy"] != expected_phy or identity["ifindex"] != expected_ifindex):
            raise Refused("exclusive scan adapter identity changed")
        phy = identity["phy"]
        old = self.helper.exclusive.get(phy)
        if old is not None:
            if old["owner"] is self:
                raise Refused("exclusive scan already started")
            if not old["owner"].closed:
                raise Refused("busy: adapter has an exclusive scan owner")
            old["owner"].do_exclusive_release(old["iface"])
        pending = self.helper.scan_recovery.get(phy)
        if pending is not None:
            self.helper.recover_scan(pending)
        identity = self.system.scan_identity(iface)
        if identity["phy"] != expected_phy or identity["ifindex"] != expected_ifindex:
            raise Refused("exclusive scan adapter identity changed")
        with self.helper.lock:
            if (phy in self.helper.exclusive or phy in self.helper.scanning or phy in self.helper.tuning_busy or
                    any(self.system.phy(name) == phy for s in self.helper.sessions for name in s.tuned) or
                    any(e["phy"] == phy for s in self.helper.sessions for e in s.monitors.values())):
                raise Refused("busy: adapter has another radio owner")
            done = threading.Event()
            done.set()
            entry = {"owner": self, "iface": iface, "identity": identity, "done": done, "closing": False,
                     "events": None, "settled": True}
            self.exclusives[iface] = entry
            self.helper.exclusive[phy] = entry
        changed = False
        try:
            self.system.scan_safe(iface, identity)
            if self.system.dev_info(iface)["type"] != "managed":
                raise Refused("exclusive scans require a managed-type interface")
            self.helper.remember(strict=True)
            if not identity["up"]:
                changed = True  # A timeout can still mean that the command took effect.
                code, _, _ = self.system.run("ip", "link", "set", iface, "up")
                if code:
                    raise Refused("could not enable scan interface")
            self.system.scan_idle(iface, identity)
            entry["events"] = self.system.scan_events()
        except BaseException:
            # No direct scan has started. Returning the original state to NM is
            # safe even if this driver cannot prove/abort NM's previous scan.
            try:
                if changed:
                    self.system.scan_restore_link(iface, identity)
            except BaseException:
                entry["closing"] = True
                self.helper.remember()
                raise
            else:
                with self.helper.lock:
                    self.exclusives.pop(iface, None)
                    self.helper.exclusive.pop(phy, None)
                self.helper.remember()
            raise
        finally:
            self.scan_attempts[iface] = identity
        return {"settled": True}

    def do_exclusive_scan(self, iface, freqs):
        iface = self._external(iface)
        if freqs is None:
            raise Refused("exclusive scan frequencies required")
        with self.helper.lock:
            entry = self.exclusives.get(iface)
            if entry is None or entry["events"] is None or \
                    self.helper.exclusive.get(entry["identity"]["phy"]) is not entry:
                raise Refused("exclusive scan ownership required")
        return self._scan(iface, freqs, exclusive=entry)

    def do_exclusive_release(self, iface):
        iface = check_name(iface)
        with self.helper.lock:
            entry = self.exclusives.get(iface)
            if entry is None:
                # This session's start command has completed under self.busy.
                # An unsupported start sent no scan, and a repeated release is
                # harmless. Another session's in-flight start is never covered.
                identity = self.scan_attempts.get(iface)
                if identity is not None:
                    current = self.system.scan_identity(iface)
                    phy = identity["phy"]
                    if (all(current[k] == identity[k] for k in ("phy", "mac", "ifindex")) and
                            phy not in self.helper.exclusive and phy not in self.helper.scanning and
                            phy not in self.helper.scan_recovery):
                        return {"settled": True}
                raise Refused("exclusive scan ownership required")
            entry["closing"] = True
        if not entry["done"].wait(SCAN_TIMEOUT + 1):
            raise Refused("exclusive scan release pending")
        identity = entry["identity"]
        current = self.system.scan_identity(iface)
        if any(current[k] != identity[k] for k in ("phy", "mac", "ifindex")):
            raise Refused("exclusive scan ownership changed")
        if not self.system.nm_unmanaged(iface):
            if not entry["settled"]:
                raise Refused("exclusive scan release pending")
            # The user's ownership override wins. No abort or link change is
            # needed when our own matching completion was already observed.
        else:
            if entry["events"] is not None:
                self.system.scan_idle(iface, identity)
            self.helper.restore_tuning(entry)
            self.system.scan_restore_link(iface, identity)
        if entry.get("tuning") is not None:
            # A user/NM ownership override cannot authorize changes behind its back.
            # Keep recovery durable until the original owner can be restored safely.
            raise Refused("exclusive tuning restoration pending")
        if entry["events"] is not None:
            entry["events"].close()
        with self.helper.lock:
            self.exclusives.pop(iface, None)
            if self.helper.exclusive.get(identity["phy"]) is entry:
                self.helper.exclusive.pop(identity["phy"], None)
        self.helper.remember()
        return {"settled": True}

    def do_exclusive_tune(self, iface, enabled):
        """Optional tuning belongs to the existing lease and only runs between scans."""
        iface = self._external(iface)
        if type(enabled) is not bool:
            raise Refused("exclusive tuning enabled must be boolean")
        with self.helper.lock:
            entry = self.exclusives.get(iface)
            if entry is None or self.helper.exclusive.get(entry["identity"]["phy"]) is not entry or \
                    entry["events"] is None:
                raise Refused("exclusive scan ownership required")
            if self.closed or entry["closing"]:
                raise Refused("exclusive scan is stopping")
            if entry.get("mutating") or entry["identity"]["phy"] in self.helper.scanning or \
                    not entry["done"].is_set() or not entry["settled"]:
                raise Refused("busy: a scan is running")
            entry["mutating"] = True
            entry["done"].clear()
        try:
            identity = entry["identity"]
            self.system.scan_safe(iface, identity)
            if not enabled:
                self.helper.restore_tuning(entry)
                return {"state": "eased"}
            if entry.get("tuning") is not None:
                if entry.get("tuning_result") is None:
                    raise Refused("exclusive tuning restoration pending")
                info = self.system.dev_info(iface)
                if self.system.scan_power_save(iface) != "off" or not _valid_power(info["txpower"]):
                    raise Refused("exclusive tuning state changed")
                self.system.scan_safe(iface, identity)
                return dict(entry["tuning_result"], txpower=info["txpower"])
            if not self.helper.state_path:
                return {"state": "declined"}
            saved = self.system.scan_power_save(iface)
            info = self.system.dev_info(iface)
            freqs = self.system.phy_info(identity["phy"])["freqs"]
            limits = [f["dbm"] for f in freqs.values() if _valid_power(f.get("dbm"))]
            here = freqs.get(info["freq"], {}).get("dbm") if info["freq"] else None
            limit = here if _valid_power(here) else max(limits) if limits else None
            if saved not in ("on", "off") or not _valid_power(info["txpower"]) or limit is None:
                return {"state": "declined"}
            entry["tuning"] = {"power_save": saved}
            try:
                self.helper.remember(strict=True)
            except BaseException:
                entry.pop("tuning", None)
                raise
            try:
                for args in (("power_save", "off"), ("txpower", "auto")):
                    self.system.scan_safe(iface, identity)
                    code, _, _ = self.system.run("iw", "dev", iface, "set", *args, timeout=2)
                    if code:
                        raise Refused("radio tuning command was rejected")
                info = self.system.dev_info(iface)
                if not _valid_power(info["txpower"]):
                    raise Refused("radio tuning readback unavailable")
                if info["txpower"] < limit:
                    self.system.scan_safe(iface, identity)
                    code, _, _ = self.system.run("iw", "dev", iface, "set", "txpower", "limit",
                                                  int(round(limit * 100)), timeout=2)
                    if code:
                        raise Refused("radio tuning command was rejected")
                    info = self.system.dev_info(iface)
                self.system.scan_safe(iface, identity)
                if self.system.scan_power_save(iface) != "off" or not _valid_power(info["txpower"]):
                    raise Refused("radio tuning readback unavailable")
                result = {"state": "applied", "power_save": "off", "txpower": info["txpower"], "limit": limit}
                entry["tuning_result"] = result
                return dict(result)
            except Exception:
                # Any command may have taken effect even when its reply was lost.
                # A safe decline is possible only after verified restoration.
                self.helper.restore_tuning(entry)
                return {"state": "declined"}
        except BaseException:
            if "tuning" in entry:
                with self.helper.lock:
                    entry["closing"] = True
                    entry.pop("tuning_result", None)
            raise
        finally:
            with self.helper.lock:
                entry["mutating"] = False
                entry["done"].set()

    @contextmanager
    def _legacy_tuning(self, iface, restoring=False):
        phy = self.system.phy(iface)
        with self.helper.lock:
            if (phy in self.helper.exclusive or phy in self.helper.scan_recovery or
                    phy in self.helper.scanning or phy in self.helper.tuning_busy or
                    (not restoring and self.helper.tuning_pending(phy, except_session=self))):
                raise Refused("busy: adapter has a scan owner")
            self.helper.tuning_busy.add(phy)
        try:
            yield
        finally:
            with self.helper.lock:
                self.helper.tuning_busy.discard(phy)

    def do_tune(self, iface):
        iface = self._external(iface)
        with self._legacy_tuning(iface):
            return self._tune(iface)

    def _tune(self, iface):
        if iface not in self.tuned:
            self.tuned[iface] = {"power_save": self.system.power_save(iface) or "on",
                                 "identity": {"phy": self.system.phy(iface), "mac": self.system.mac(iface),
                                              "ifindex": self.system.ifindex(iface)}}
            self.helper.remember()
        self.system.run("iw", "dev", iface, "set", "power_save", "off")
        self.system.run("iw", "dev", iface, "set", "txpower", "auto")
        info = self.system.dev_info(iface)
        freqs = self.system.phy_info(self.system.phy(iface))["freqs"]
        limits = [f["dbm"] for f in freqs.values() if f["dbm"] is not None]
        here = freqs.get(info["freq"], {}).get("dbm") if info["freq"] else None
        limit = here if here is not None else (max(limits) if limits else None)
        if limit is not None and (info["txpower"] is None or info["txpower"] < limit):
            self.system.run("iw", "dev", iface, "set", "txpower", "limit", int(round(limit * 100)))
            info = self.system.dev_info(iface)
        return {"power_save": "off", "txpower": info["txpower"], "limit": limit}

    def do_untune(self, iface):
        iface = check_name(iface)
        saved = self.tuned.get(iface)
        if saved is None:
            return {}
        self._untune(iface, saved)
        self.tuned.pop(iface, None)
        self.helper.remember()
        return {}

    def _untune(self, iface, saved):
        if not self.system.exists(iface):
            return
        with self._legacy_tuning(iface, restoring=True):
            for option, value in (("txpower", "auto"), ("power_save", saved.get("power_save", "on"))):
                identity = saved.get("identity")
                if identity is not None and identity != {
                        "phy": self.system.phy(iface), "mac": self.system.mac(iface),
                        "ifindex": self.system.ifindex(iface)}:
                    return  # The old device is gone; its undo must not touch a replacement.
                code, _, _ = self.system.run("iw", "dev", iface, "set", option, value)
                if code:
                    raise Refused("radio tuning restoration pending")

    def do_monitor_start(self, iface):
        iface = self._external(iface)
        phy = self.system.phy(iface)
        if not phy or not self.system.phy_info(phy)["monitor"]:
            raise Refused("no monitor mode")
        if self.system.connected(iface) or self.system.default_route(iface):
            raise Refused("connected to a network")
        with self.helper.lock:
            if (phy in self.helper.exclusive or phy in self.helper.scanning or phy in self.helper.scan_recovery or
                    phy in self.helper.tuning_busy or self.helper.tuning_pending(phy)):
                raise Refused("busy: adapter has a scan owner")
            if self.helper.monitor_count() >= MAX_MONITORS:
                raise Refused("too many monitors")
            taken = {name for s in list(self.helper.sessions) for name in list(s.monitors)}
            vif = next((name for name in ("qmmon%d" % n for n in range(10)) if name not in taken and
                        not self.system.exists(name) and not self.system.exists(answerer_name(name))), None)
            if vif is None:
                raise Refused("no free monitor name")
            entry = {"phy": phy, "name": iface, "mac": self.system.mac(iface), "type": "managed", "vif": vif}
            self.monitors[vif] = entry
        self.helper.remember()
        code, _, err = self.system.run("iw", "dev", iface, "del")
        if code:
            self.monitors.pop(vif, None)
            self.helper.remember()
            raise Refused("could not free the adapter: %s" % err[:60])
        code, _, err = self.system.run("iw", "phy", phy, "interface", "add", vif, "type", "monitor")
        if code == 0:
            code, _, err = self.system.run("ip", "link", "set", vif, "up")
        if code:
            self._monitor_stop(vif)
            raise Refused("monitor mode failed: %s" % err[:60])
        entry["ifindex"] = self.system.dev_info(vif)["ifindex"]
        return {"vif": vif}

    def _owned(self, vif):
        vif = check_name(vif)
        if vif not in self.monitors:
            raise Refused("not this connection's monitor")
        return vif, self.monitors[vif]

    def do_hop_plan(self, vif, plan):
        vif, entry = self._owned(vif)
        node = entry.get("node")
        if node is not None and node.is_alive():
            raise Refused("the monitor is busy")
        allowed = self.system.phy_info(entry["phy"])["freqs"]
        steps = check_plan(plan, allowed)
        hopper = entry.get("hopper")
        if hopper is not None and hopper.is_alive():
            hopper.replace(steps)
        else:
            hopper = entry["hopper"] = Hopper(self.system, vif, entry.get("ifindex"), steps)
            hopper.start()
        return {"steps": len(steps), "cycle_ms": hopper.cycle_ms}

    def do_capture(self, vif, mgmt_only=False):
        vif, entry = self._owned(vif)
        if not isinstance(mgmt_only, bool):
            raise Refused("bad mgmt_only")
        old = entry.pop("relay", None)
        if old is not None:
            old.stop()
        relay = entry["relay"] = Relay(self, self.system.capture(vif, mgmt_only), entry)
        relay.start()
        return {}

    def do_biscuit_node(self, vif, device, tag=False):
        """Biscuit node mode on a monitor this connection owns, with nothing else running on it. It joins the
        Biscuit that answers, as CodeHedge's Pager node does; pairing is done on the Biscuit. `tag` adds
        QUARTERMASTER after the Pager name it reports. Its messages come back as B frames:
        {"kind": "status" | "error", ...}."""
        if device not in BISCUIT_DEVICES:
            raise Refused("bad device")
        if not isinstance(tag, bool):
            raise Refused("bad tag")
        firmware = BISCUIT_FIRMWARE + BISCUIT_TAG if tag else BISCUIT_FIRMWARE
        return self._node(vif, lambda tune, radio, report, channels: BiscuitNode(tune, radio, report, channels,
                                                                                  firmware=firmware))

    def do_jcmk_node(self, vif, core=None):
        """JCMK node mode on a monitor this connection owns: an external 6 GHz node of the Dual Band Wardriver
        `core`, as JCMK's Pager node is. Without a core it lists the cores that answer, for jcmk_pair. Its
        messages come back as B frames, as Biscuit node mode's do."""
        core = None if core is None else check_mac(core)
        return self._node(vif, lambda tune, radio, report, channels: JcmkNode(tune, radio, report, channels, core))

    def do_jcmk_pair(self, vif, core):
        """The core a running JCMK node joins from now on."""
        _, entry = self._owned(vif)
        node = entry.get("node")
        if not isinstance(node, JcmkNode) or not node.is_alive():
            raise Refused("no JCMK node runs on this monitor")
        node.pair(check_mac(core))
        return {}

    def _node(self, vif, make):
        """A node mode on a monitor this connection owns, with nothing else running on it: channel 6 and the 6 GHz
        channels checked, the monitor on channel 6, the second monitor that acknowledges frames to the node, and
        the node's own thread."""
        vif, entry = self._owned(vif)
        for part in ("relay", "hopper", "node"):
            worker = entry.get(part)
            if worker is not None and worker.is_alive():
                raise Refused("the monitor is busy")
        allowed = self.system.phy_info(entry["phy"])["freqs"]
        if BISCUIT_HOME not in allowed:
            raise Refused("channel 6 is not allowed on this radio")
        channels = {(f - 5950) // 5 for f in allowed if 5955 <= f <= 7115 and (f - 5955) % 20 == 0}
        if not channels:
            raise Refused("no 6 GHz channels: this adapter or the Wi-Fi country has none")
        self.system.set_freq(vif, None, BISCUIT_HOME)
        pager = ":".join("%02x" % b for b in pager_address(bytes.fromhex(self.system.mac(vif).replace(":", ""))))
        answers = add_answerer(self.system, entry, pager)
        radio = self.system.node_socket(vif)

        def report(kind, payload):
            try:
                self.send(b"B", json.dumps(dict(payload, kind=kind), separators=(",", ":")).encode())
            except socket.timeout:
                pass
            except OSError:
                node.stop()
        node = entry["node"] = make(lambda freq: self.system.set_freq(vif, None, freq), radio, report, channels)
        node.start()
        return {"channels": len(channels), "answers": answers}

    def do_usb_reset(self, port):
        """Reset a known USB Wi-Fi adapter that is on the bus but has no network interface: what a brownout leaves.
        A working adapter, any other device and the built-in radio are refused, and resets are spaced out."""
        port = check_port(port)
        found = self.system.usb_device(port)
        if found is None:
            raise Refused("no USB device there")
        usb_id, bus, dev, working = found
        if usb_id not in RESET_IDS:
            raise Refused("not a known Wi-Fi adapter")
        if working:
            raise Refused("the adapter is working")
        now = self.helper.clock()
        with self.helper.lock:
            done = [at for at in self.helper.resets.get(port, ()) if now - at < RESET_WINDOW]
            if done and now - done[-1] < RESET_GAP or len(done) >= RESET_MAX:
                raise Refused("reset again later")
            self.helper.resets[port] = done + [now]
        self.system.usb_reset(bus, dev)
        return {}

    def do_monitor_stop(self, vif):
        vif, _ = self._owned(vif)
        self._monitor_stop(vif)
        return {}

    def _monitor_stop(self, vif):
        entry = self.monitors.get(vif)
        if entry is None:
            return
        for part in ("relay", "hopper", "node"):
            worker = entry.pop(part, None)
            if worker is not None:
                worker.stop()
                if part == "node" and worker is not threading.current_thread():
                    worker.join(2)
        undo_monitor(self.system, entry)
        self.monitors.pop(vif, None)
        self.helper.remember()

    def restore(self):
        """Put back everything this connection changed, newest first: monitors, then tuning. A request that is
        running finishes first, and none starts after."""
        with self.busy:
            self.closed = True
            self._restore()

    def _restore(self):
        for iface in list(self.exclusives):
            try:
                self.do_exclusive_release(iface)
            except Exception:
                pass  # Keep the reservation and journal until a later checked drain succeeds.
        for vif in list(self.monitors)[::-1]:
            try:
                self._monitor_stop(vif)
            except Exception:
                self.monitors.pop(vif, None)
        for iface in list(self.tuned)[::-1]:
            try:
                self._untune(iface, self.tuned[iface])
                self.tuned.pop(iface, None)
            except Exception:
                pass
        self.helper.remember()

    def undo_entries(self):
        return ([{"kind": "monitor", **{k: v for k, v in e.items() if k in ("phy", "name", "mac", "vif")}}
                 for e in self.monitors.values()] +
                [{"kind": "tune", "iface": iface, **saved} for iface, saved in self.tuned.items()])


def answerer_name(vif):
    return "qmack" + vif[-1]


def drop_answerer(system, vif, phy):
    answerer = answerer_name(vif)
    if system.exists(answerer) and system.phy(answerer) == phy:
        system.run("ip", "link", "set", answerer, "down")
        system.run("iw", "dev", answerer, "del")


def add_answerer(system, entry, address):
    """A second monitor beside the node's, in active mode with the Pager address. The radio then takes frames sent to
    that address as its own and acknowledges them, as a Pager's radio does, while the node keeps sending, listening and
    changing channel on its own monitor, which must already be up. False if the radio refuses it."""
    vif, phy = entry["vif"], entry["phy"]
    answerer = answerer_name(vif)
    drop_answerer(system, vif, phy)
    if system.exists(answerer):
        return False
    for words in (("iw", "phy", phy, "interface", "add", answerer, "type", "monitor", "flags", "active"),
                  ("ip", "link", "set", answerer, "address", address),
                  ("ip", "link", "set", answerer, "up")):
        if system.run(*words)[0]:
            drop_answerer(system, vif, phy)
            return False
    return True


def undo_monitor(system, entry):
    """The adapter back to one managed interface, on its own phy only: a name another device took is left alone."""
    vif, name, phy = entry["vif"], entry["name"], entry.get("phy")
    drop_answerer(system, vif, phy)
    if system.exists(vif) and system.phy(vif) == phy:
        system.run("ip", "link", "set", vif, "down")
        system.run("iw", "dev", vif, "del")
    if not phy or not system.phy_exists(phy):
        return
    here = next((n for n in system.wireless() if system.phy(n) == phy and not _VIF.fullmatch(n) and
                 not _ANSWERER.fullmatch(n)), None)
    if here is None:
        here = name if not system.exists(name) else next(
            (n for n in ("wlan%d" % i for i in range(16)) if not system.exists(n)), None)
        if here is None:
            return
        system.run("iw", "phy", phy, "interface", "add", here, "type", "managed")
        if not system.exists(here):
            return
    mac = entry.get("mac")
    if mac and _MAC.fullmatch(mac) and system.mac(here) != mac:
        system.run("ip", "link", "set", here, "address", mac)


class Relay(threading.Thread):
    """Frames from the capture socket to the client, in batches: a header, then u16 length + bytes per frame."""

    HEADER = struct.Struct("<IIId")

    def __init__(self, session, capture, entry):
        super().__init__(daemon=True, name="relay-" + entry["vif"])
        self.session, self.capture, self.entry = session, capture, entry
        self.stopped = threading.Event()
        self.received = self.dropped = self.lost_batches = 0

    def run(self):
        buffer = bytearray(65536)
        view = memoryview(buffer)
        batch, started = bytearray(), time.monotonic()
        try:
            while not self.stopped.is_set():
                ready, _, _ = select.select([self.capture], [], [], BATCH_SECONDS)
                size = self.capture.recv_into(buffer) if ready else 0
                now = time.monotonic()
                if batch and (len(batch) + size + 2 > BATCH_BYTES - self.HEADER.size or
                              now - started >= BATCH_SECONDS):
                    self.flush(batch)
                    batch = bytearray()
                if not batch:
                    started = now
                if 0 < size <= BATCH_BYTES - self.HEADER.size - 2:
                    batch += struct.pack("<H", size)
                    batch += view[:size]
        except OSError:
            pass
        finally:
            self.capture.close()

    def flush(self, batch):
        received, dropped = self.capture.stats()
        self.received += received
        self.dropped += dropped
        hopper = self.entry.get("hopper")
        freq, switched = (hopper.freq, hopper.switched_at) if hopper is not None else (0, 0.0)
        try:
            self.session.send(b"F", self.HEADER.pack(self.received, self.dropped, freq, switched) + bytes(batch))
        except socket.timeout:
            self.lost_batches += 1
        except OSError:
            self.stopped.set()

    def stop(self):
        self.stopped.set()


BISCUIT_FIRMWARE = b"Pager:v1.1.0"
BISCUIT_TAG = b" QUARTERMASTER"
BISCUIT_DEVICES = ("cardputer", "pi")
BISCUIT_HOME = 2437
ESPRESSIF = b"\x18\xfe\x34"
HAK5 = b"\x00\x13\x37"
BROADCAST = b"\xff" * 6
ENOW_TEXT = 200
CORE_REQUEST, CORE_REPLY, NODE_HEARTBEAT, NODE_TEXT, ROLE_ASSIGN, OTA_COMMAND, FW_VERSION = 1, 2, 3, 4, 5, 6, 7
STOP_SCAN, STOP_ACK, CONFIG_UPDATE, CONFIG_ACK, CONFIG_REQUEST, ROLE_ACK = 8, 9, 10, 11, 12, 15
WARDRIVE_BATCH, RELEASE = 19, 26
SCAN_ROLE, AP6_RECORD, BATCH_ROOM, SEND_PER_VISIT = 1, 0x04, 242, 12
PSC_6GHZ = tuple(range(5, 230, 16))
ALL_6GHZ = tuple(range(1, 234, 4))
NODE_DWELL, NODE_SCAN, NODE_HOME = 0.11, 0.9, 0.15
REQUEST_GAP, HEARTBEAT_GAP, FIRMWARE_GAP, FIRMWARE_AGAIN = 0.3, 3.0, 2.0, 30.0
RESEND_SECONDS, LOST_SECONDS, ACK_WINDOW, STATUS_GAP = 5.0, 20.0, 0.05, 1.0
NODE_RADIOTAP = struct.pack("<BBHIBxH", 0, 0, 12, 1 << 2 | 1 << 15, 2, 0)
NODE_FILTER = ((0x30, 0, 0, 3), (0x64, 0, 0, 8), (0x07, 0, 0, 0), (0x30, 0, 0, 2), (0x0C, 0, 0, 0),
               (0x07, 0, 0, 0), (0x50, 0, 0, 0), (0x15, 3, 0, 0x80), (0x15, 2, 0, 0x50), (0x15, 1, 0, 0xD0),
               (0x15, 0, 1, 0xD4), (0x06, 0, 0, 4096), (0x06, 0, 0, 0))
AKM_8021X, AKM_PSK, AKM_SAE, AKM_OWE, AKM_SUITE_B = {1, 3, 5}, {2, 4, 6}, {8, 9, 24, 25}, {18}, {11, 12}
JCMK_CAPABILITY = b"C5P1;ROLE=EXTERNAL;BANDS=6"
RECORD_ACK = 6
JCMK_ASK_GAP, JCMK_HEARTBEAT_GAP, JCMK_REFRESH, JCMK_LINK, JCMK_LISTED, JCMK_SECURE = 0.5, 3.0, 8.0, 15.0, 10.0, 15.0
JCMK_SCAN, JCMK_DRAIN, JCMK_ACK_WAIT = 1.5, 0.5, 0.3
JCMK_SENDS, JCMK_AGAIN, JCMK_QUEUE, JCMK_UNCONFIRMED, JCMK_LATE = 3, 30.0, 256, 12, 2.0
JCMK_AUTH = {0x00: b"[OPEN]", 0x01: b"[WEP]", 0x02: b"[WPA_PSK]", 0x0E: b"[WPA_PSK]", 0x03: b"[WPA2_PSK]",
             0x05: b"[WPA2_PSK]", 0x04: b"[WPA3_PSK]", 0x09: b"[WPA3_PSK]", 0x0F: b"[WPA3_PSK]",
             0x06: b"[WPA3_ENTERPRISE]", 0x07: b"[WPA3_ENTERPRISE]", 0x0D: b"[OWE]"}


def pager_address(mac):
    """The node's address with Hak5's prefix, as a Pager's radio has, so the Biscuit app lists it as a Pager."""
    return HAK5 + bytes(mac)[3:6]


def mac_text(mac):
    return ":".join("%02X" % b for b in mac) if mac else None


def jcmk_record(bssid, channel, rssi, code, ssid):
    """One 6 GHz network as JCMK's Pager node sends it, BSSID,SSID,AUTH,CH,RSSI,W6, with nothing in the name that
    would cut the line short or split it."""
    name = bytes(ssid)[:32].rstrip(b"\0")
    for cut in (b",", b"\n", b"\r", b"\0"):
        name = name.replace(cut, b"_")
    return b"%s,%s,%s,%d,%d,W6" % (mac_text(bssid).encode(), name, JCMK_AUTH.get(code, b"[UNDEFINED]"), channel,
                                   max(-128, min(0, int(rssi))))


def biscuit_name(mac, text=b""):
    for word in text.replace(b",", b" ").replace(b";", b" ").replace(b"&", b" ").split():
        key, _, value = word.partition(b"=")
        if key.lower() in (b"name", b"model", b"device", b"dev") and value.strip():
            return value.decode("utf-8", "replace").strip()[:24]
    return "Biscuit " + mac.hex()[-4:].upper()


def enow(kind, counter=0, text=b""):
    text = bytes(text)[:ENOW_TEXT]
    return struct.pack("<4sBIH", b"ENOW", kind, counter & 0xFFFFFFFF, len(text)) + text.ljust(ENOW_TEXT + 1, b"\0")


def read_enow(payload):
    if len(payload) < 11 or payload[:4] != b"ENOW":
        return None
    counter, size = struct.unpack_from("<IH", payload, 5)
    return payload[4], counter, bytes(payload[11:11 + min(size, ENOW_TEXT)])


def espnow_frame(dst, src, seq, payload, nonce=None):
    if not 5 <= len(payload) <= 250:
        raise ValueError("ESP-NOW payloads are 5 to 250 bytes")
    nonce = os.urandom(4) if nonce is None else nonce
    header = struct.pack("<HH6s6s6sH", 0x00D0, 0, dst, src, BROADCAST, (seq & 0xFFF) << 4)
    return header + b"\x7f" + ESPRESSIF + nonce + b"\xdd" + bytes([len(payload) + 5]) + ESPRESSIF + b"\x04\x01" + \
        payload


def read_espnow(frame):
    if len(frame) < 39 or frame[0] & 0xFC != 0xD0:
        return None
    body = frame[24:]
    if body[0] != 0x7F or body[1:4] != ESPRESSIF or body[8] != 0xDD or body[10:13] != ESPRESSIF or body[13] != 4:
        return None
    end = 10 + body[9]
    if end > len(body) or body[9] < 5:
        return None
    return bytes(frame[4:10]), bytes(frame[10:16]), bytes(body[15:end])


def ap6_record(bssid, channel, rssi, code, ssid):
    ssid = bytes(ssid)[:32]
    return bytes([AP6_RECORD]) + bytes(bssid) + struct.pack("<BbBB", channel, max(-128, min(127, int(rssi))), code,
                                                            len(ssid)) + ssid


def wardrive_batches(seq, records):
    out, body, ids, used = [], [], [], 0
    for bssid, raw in records:
        if body and used + len(raw) > BATCH_ROOM:
            out.append((b"ENOW" + bytes((WARDRIVE_BATCH, 2, seq & 0xFF, len(body))) + b"".join(body), ids))
            seq, body, ids, used = seq + 1, [], [], 0
        body.append(raw)
        ids.append(bssid)
        used += len(raw)
    if body:
        out.append((b"ENOW" + bytes((WARDRIVE_BATCH, 2, seq & 0xFF, len(body))) + b"".join(body), ids))
        seq += 1
    return seq & 0xFF, out


def radiotap_head(buf):
    """(header length, frame end, dBm or None, MHz or None) of a radiotap frame, or None."""
    n = len(buf)
    if n < 8 or buf[0] != 0:
        return None
    length = buf[2] | buf[3] << 8
    if length < 8 or length > n:
        return None
    first = present = int.from_bytes(buf[4:8], "little")
    at = 8
    while present & 0x80000000:
        if at + 4 > length:
            return None
        present = int.from_bytes(buf[at:at + 4], "little")
        at += 4
    flags, freq, rssi = 0, None, None
    for bit, size, align in ((0, 8, 8), (1, 1, 1), (2, 1, 1), (3, 4, 2), (4, 2, 1), (5, 1, 1)):
        if not first >> bit & 1:
            continue
        at = (at + align - 1) & ~(align - 1)
        if at + size > length:
            return None
        if bit == 1:
            flags = buf[at]
        elif bit == 3:
            freq = buf[at] | buf[at + 1] << 8
        elif bit == 5:
            rssi = buf[at] - 256 if buf[at] > 127 else buf[at]
        at += size
    if flags & 0x40:
        return None
    end = n - 4 if flags & 0x10 else n
    return (length, end, rssi, freq) if end >= length else None


def _akms(body):
    if len(body) < 8:
        return set()
    at = 6
    count = body[at] | body[at + 1] << 8
    at += 2 + 4 * count
    if len(body) < at + 2:
        return set()
    count = body[at] | body[at + 1] << 8
    at += 2
    return {body[at + 4 * i + 3] for i in range(count) if len(body) >= at + 4 * i + 4 and
            body[at + 4 * i:at + 4 * i + 3] == b"\x00\x0f\xac"}


def six_ghz_network(frame, rssi, freq):
    """(bssid, channel, rssi, security code, ssid bytes) of a 6 GHz beacon or probe response, or None."""
    if len(frame) < 36 or frame[0] not in (0x80, 0x50) or rssi is None or not 5925 <= (freq or 0) <= 7125:
        return None
    privacy = bool((frame[34] | frame[35] << 8) & 0x10)
    ssid, rsn, wpa, wpa_eap, he = b"", None, False, False, None
    at, n = 36, len(frame)
    while at + 2 <= n:
        ie, size = frame[at], frame[at + 1]
        body = frame[at + 2:at + 2 + size]
        if len(body) < size:
            break
        if ie == 0:
            ssid = bytes(body[:32]) if bytes(body[:32]).strip(b"\0") else b""
        elif ie == 48:
            rsn = _akms(bytes(body))
        elif ie == 221 and body[:4] == b"\x00\x50\xf2\x01":
            wpa = True
            wpa_eap = b"\x00\x50\xf2\x01" in bytes(body[4:])[12:]
        elif ie == 255 and size >= 7 and body[0] == 36:
            params = body[1] | body[2] << 8 | body[3] << 16
            o = 7 + (3 if params >> 14 & 1 else 0) + (1 if params >> 15 & 1 else 0)
            if params >> 17 & 1 and size >= o + 5:
                he = body[o]
        at += 2 + size
    channel = he or (freq - 5950) // 5
    if not 1 <= channel <= 233 or (channel - 1) % 4:
        return None
    if rsn is not None:
        if rsn & AKM_OWE:
            code = 0x0D
        elif rsn & AKM_SUITE_B:
            code = 0x07
        elif rsn & AKM_8021X:
            code = 0x0F if rsn & AKM_SAE else 0x06
        elif rsn & AKM_SAE:
            code = 0x09 if rsn & AKM_PSK else 0x04
        else:
            code = 0x05 if wpa else 0x03
    elif wpa:
        code = 0x0E if wpa_eap else 0x02
    else:
        code = 0x01 if privacy else 0x00
    return bytes(frame[16:22]), channel, rssi, code, ssid


class NodeSocket:
    """The node's own packet socket on its monitor interface: it reads beacons, probe responses, action and ACK
    frames, and sends only what the node builds."""

    def __init__(self, vif, mac):
        self.mac = mac
        sock = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(ETH_P_ALL))
        try:
            code = array.array("B", _pack_program(NODE_FILTER))
            sock.setsockopt(socket.SOL_SOCKET, SO_ATTACH_FILTER,
                            struct.pack("HP", len(NODE_FILTER), code.buffer_info()[0]))
            sock.setsockopt(socket.SOL_SOCKET, SO_LOCK_FILTER, 1)
            sock.bind((vif, ETH_P_ALL))
        except BaseException:
            sock.close()
            raise
        self.sock = sock
        self.seq = 0

    def send(self, dst, payload):
        self.seq = (self.seq + 1) & 0xFFF
        try:
            self.sock.send(NODE_RADIOTAP + espnow_frame(dst, self.mac, self.seq, payload))
            return True
        except OSError:
            return False

    def recv(self, timeout):
        ready, _, _ = select.select([self.sock], [], [], max(0.0, timeout))
        out = []
        for _ in range(64 if ready else 0):
            try:
                out.append(self.sock.recv(4096, socket.MSG_DONTWAIT))
            except BlockingIOError:
                break
        return out

    def close(self):
        self.sock.close()


class SixGhzNode(threading.Thread):
    """What both node modes share: one monitor that scans 6 GHz and goes to 2.4 GHz channel 6 only to talk to the
    device it reports to."""

    def __init__(self, name, tune, radio, report, channels, clock):
        super().__init__(daemon=True, name=name)
        self.tune_to, self.radio, self.report, self.channels, self.clock = tune, radio, report, channels, clock
        self.stopped = threading.Event()
        self.sweeps = self.tune_failures = 0
        self.channel, self.freq = None, None
        self.plan, self.at = [], 0

    def tune(self, freq):
        if freq == self.freq:
            return True
        try:
            self.tune_to(freq)
        except Exception:
            self.tune_failures += 1
            self.freq = None
            return False
        self.freq = freq
        return True

    def listen(self, seconds, done=None):
        end = self.clock() + seconds
        while not self.stopped.is_set() and not (done is not None and done()):
            left = end - self.clock()
            if left <= 0:
                return
            for raw in self.radio.recv(min(left, 0.05)):
                try:
                    self.frame(raw)
                except (IndexError, struct.error, ValueError):
                    pass

    def sweep(self, seconds, going):
        """6 GHz channel by channel for `seconds` while `going()`: the preferred scanning channels, and every
        channel on each fourth sweep."""
        end = self.clock() + seconds
        while not self.stopped.is_set() and going() and self.clock() < end:
            if self.at >= len(self.plan):
                self.sweeps += 1
                every = [c for c in ALL_6GHZ if c in self.channels]
                psc = [c for c in PSC_6GHZ if c in self.channels] or every
                self.plan, self.at = (every if self.sweeps % 4 == 0 else psc), 0
            channel = self.plan[self.at]
            self.at += 1
            if self.tune(5950 + 5 * channel):
                self.channel = channel
                self.listen(NODE_DWELL)
            else:
                self.listen(0.05)

    def frame(self, raw):
        raise NotImplementedError

    def stop(self):
        self.stopped.set()


class BiscuitNode(SixGhzNode):
    """A Biscuit Pager node on one monitor interface: it reports as a Pager node, scans 6 GHz and nothing else,
    and goes to channel 6 only to talk to the Biscuit."""

    def __init__(self, tune, radio, report, channels, clock=time.monotonic, firmware=BISCUIT_FIRMWARE):
        super().__init__("biscuit-node", tune, radio, report, channels, clock)
        self.firmware = firmware
        self.core, self.ap6, self.role, self.name = None, False, 0, ""
        self.state = "searching"
        self.hb = self.seq = self.sent = self.tx_errors = self.acks = 0
        self.outbox, self.sent_ids, self.heard, self.pending, self.last_sent, self.seen = [], set(), set(), {}, {}, {}
        self.last_unicast, self.last_ack, self.last_heard = -1e9, None, None
        self.firmware_tries = 0
        self.next = {"request": 0.0, "firmware": 0.0, "heartbeat": 0.0, "status": 0.0}

    def send(self, dst, payload):
        if self.freq != BISCUIT_HOME:
            return False
        if self.radio.send(dst, payload):
            if dst != BROADCAST:
                self.last_unicast = self.clock()
            return True
        self.tx_errors += 1
        return False

    def frame(self, raw):
        head = radiotap_head(raw)
        if head is None:
            return
        length, end, rssi, freq = head
        fr = raw[length:end]
        if len(fr) >= 10 and fr[0] == 0xD4:
            if fr[4:10] == self.radio.mac and self.clock() - self.last_unicast < ACK_WINDOW:
                self.acks += 1
            return
        if fr[:1] in (b"\x80", b"\x50"):
            if self.state == "scanning":
                found = six_ghz_network(fr, rssi, freq)
                if found is not None:
                    self.sighting(*found)
            return
        got = read_espnow(fr)
        if got is None:
            return
        dst, src, payload = got
        if src == self.radio.mac or dst not in (self.radio.mac, BROADCAST):
            return
        now, key = self.clock(), (src, (fr[22] | fr[23] << 8) >> 4)
        if now - self.seen.get(key, -9.0) < 2.0:
            return
        self.seen[key] = now
        if len(self.seen) > 512:
            self.seen = {k: v for k, v in self.seen.items() if now - v < 2.0}
        message = read_enow(payload)
        if message is not None:
            self.handle(src, *message)

    def sighting(self, bssid, channel, rssi, code, ssid):
        self.heard.add(bssid)
        last = self.last_sent.get(bssid)
        if last is not None and self.clock() - last[0] < RESEND_SECONDS:
            return
        held = self.pending.get(bssid)
        if held is None or rssi > held[1]:
            self.pending[bssid] = (channel, rssi, code, ssid)

    def handle(self, src, kind, counter, text):
        now = self.clock()
        if kind == CORE_REPLY:
            if b"wdbatch=" not in text and b"nodecfg=" not in text:
                return
            if self.core is not None:
                if src == self.core:
                    self.firmware_tries, self.next["firmware"] = 0, now
                return
            if b"encrypt=1" in text:
                self.state = "secure"
                return
            self.core, self.ap6, self.role = src, b"ap6=1" in text, 0
            self.name = biscuit_name(src, text)
            self.state = "joined" if self.ap6 else "old"
            self.last_heard, self.last_ack = now, None
            self.firmware_tries = 0
            self.next.update(firmware=now, heartbeat=now)
            return
        if self.core is None or src != self.core:
            return
        self.last_heard = now
        if kind == ROLE_ASSIGN:
            if len(text) == 5:
                self.role, token = text[0], text[1:5]
            else:
                self.role, token = (text[0] if text else counter & 0xFF), b""
            self.send(self.core, enow(ROLE_ACK, self.role, token))
            self.firmware_tries, self.next["firmware"] = 0, now
            if self.ap6:
                self.state = "scanning" if self.role == SCAN_ROLE else "joined"
        elif kind == CONFIG_UPDATE:
            self.send(self.core, enow(CONFIG_ACK))
        elif kind == STOP_SCAN:
            self.role = 0
            self.outbox.clear()
            self.pending.clear()
            if self.ap6:
                self.state = "joined"
            self.send(self.core, enow(STOP_ACK))
        elif kind == RELEASE:
            self.lost()

    def lost(self):
        self.core, self.role, self.ap6, self.last_ack = None, 0, False, None
        self.outbox.clear()
        self.state = "searching"

    def home(self, seconds):
        if not self.tune(BISCUIT_HOME):
            self.listen(seconds)
            return
        now = self.clock()
        if self.core is not None and self.last_ack is not None and now - self.last_ack > LOST_SECONDS:
            self.lost()
        if self.core is None:
            if now >= self.next["request"]:
                self.send(BROADCAST, enow(CORE_REQUEST, 0, b"bsc=1"))
                self.next["request"] = now + REQUEST_GAP
        else:
            self.check_in(now)
        acks = self.acks
        self.listen(seconds)
        if self.acks > acks:
            self.last_ack = self.clock()

    def check_in(self, now):
        if now >= self.next["firmware"]:
            self.send(self.core, enow(FW_VERSION, 0, self.firmware))
            self.firmware_tries += 1
            self.next["firmware"] = now + (FIRMWARE_GAP if self.firmware_tries < 3 else FIRMWARE_AGAIN)
        if now >= self.next["heartbeat"]:
            self.send(self.core, enow(NODE_HEARTBEAT, self.hb))
            self.hb += 1
            self.next["heartbeat"] = now + HEARTBEAT_GAP
        for _ in range(min(len(self.outbox), SEND_PER_VISIT)):
            payload, ids = self.outbox[0]
            if not self.send(self.core, payload):
                break
            self.outbox.pop(0)
            self.sent += len(ids)
            self.sent_ids.update(ids)
            self.stopped.wait(0.008)

    def scan(self):
        self.sweep(NODE_SCAN, lambda: self.state == "scanning")
        now = self.clock()
        records = []
        for bssid, (channel, rssi, code, ssid) in self.pending.items():
            records.append((bssid, ap6_record(bssid, channel, rssi, code, ssid)))
            self.last_sent[bssid] = (now, rssi)
        self.pending.clear()
        if len(self.last_sent) > 4096:
            self.last_sent = {k: v for k, v in self.last_sent.items() if now - v[0] < RESEND_SECONDS}
        self.seq, packed = wardrive_batches(self.seq, records)
        self.outbox.extend(packed)
        del self.outbox[:-200]

    def status(self, final=False):
        return {"state": self.state, "biscuit": mac_text(self.core),
                "name": self.name, "ap6": self.ap6, "role": self.role, "heard": len(self.heard), "sent": len(self.sent_ids),
                "updates": self.sent, "queued": sum(len(ids) for _, ids in self.outbox), "acks": self.acks,
                "tx_errors": self.tx_errors, "channel": self.channel if self.state == "scanning" else None,
                "sweeps": self.sweeps,
                "heard_ago": round(self.clock() - self.last_heard, 1) if self.last_heard is not None else None,
                "tune_failures": self.tune_failures, "firmware": self.firmware.decode("ascii"), "final": final}

    def run(self):
        try:
            while not self.stopped.is_set():
                if self.state == "scanning":
                    self.scan()
                    self.home(NODE_HOME)
                else:
                    self.home(0.25)
                if self.clock() >= self.next["status"]:
                    self.report("status", self.status())
                    self.next["status"] = self.clock() + STATUS_GAP
            self.report("status", self.status(final=True))
        except Exception as exc:
            self.report("error", {"error": ("%s: %s" % (type(exc).__name__, exc))[:120]})
        finally:
            self.radio.close()


class JcmkNode(SixGhzNode):
    """An external 6 GHz node of justcallmekoko's ESP32 Dual Band Wardriver in Core mode, as his Pager node is. It
    asks its core on channel 6 with the external 6 GHz capability, scans 6 GHz while the core answers, and sends each
    network as a record line until the core confirms it. Without a core it lists the cores that answer a broadcast
    ask, and waits for pair()."""

    def __init__(self, tune, radio, report, channels, core=None, clock=time.monotonic):
        super().__init__("jcmk-node", tune, radio, report, channels, clock)
        self.core = self.wanted = core
        self.cores, self.queue, self.last_sent, self.late = {}, collections.OrderedDict(), {}, {}
        self.heard, self.sent = set(), set()
        self.counter = int.from_bytes(os.urandom(4), "little")
        self.hb = self.records = self.updates = self.dropped = self.unanswered = self.tx_errors = 0
        self.replied = self.encrypted = self.waiting = None
        self.state = "pairing" if core is None else "searching"
        self.next = {"ask": 0.0, "heartbeat": 0.0, "status": 0.0}

    def pair(self, core):
        self.wanted = core

    def linked(self, now):
        return self.core is not None and self.replied is not None and now - self.replied < JCMK_LINK

    def send(self, dst, payload):
        if self.freq != BISCUIT_HOME:
            return False
        if self.radio.send(dst, payload):
            return True
        self.tx_errors += 1
        return False

    def frame(self, raw):
        head = radiotap_head(raw)
        if head is None:
            return
        length, end, rssi, freq = head
        fr = raw[length:end]
        if fr[:1] in (b"\x80", b"\x50"):
            found = six_ghz_network(fr, rssi, freq)
            if found is not None:
                self.sighting(*found)
            return
        if len(fr) >= 24 and fr[0] == 0xD0 and fr[1] & 0x40:
            if self.core is not None and fr[10:16] == self.core and not fr[4] & 1:
                self.encrypted = self.clock()
            return
        got = read_espnow(fr)
        if got is None:
            return
        dst, src, payload = got
        if src == self.radio.mac or dst not in (self.radio.mac, BROADCAST):
            return
        message = read_enow(payload)
        if message is not None:
            self.handle(src, rssi, *message)

    def handle(self, src, rssi, kind, counter, text):
        now = self.clock()
        if kind == CORE_REPLY:
            if self.core is None:
                self.cores[src] = (rssi, now)
            elif src == self.core:
                self.replied = now
        elif kind == RECORD_ACK and self.core is not None and src == self.core:
            self.replied = now
            if not text.startswith(b"W6"):
                return
            if self.waiting is not None and counter == self.waiting[0]:
                self.delivered(self.waiting[1])
                self.encrypted = self.waiting = None
            elif counter in self.late:
                bssid, fate, _ = self.late.pop(counter)
                self.unanswered, self.encrypted = 0, None
                if fate == "again" and self.queue.pop(bssid, None) is None:
                    return
                if fate == "dropped":
                    self.dropped -= 1
                if fate != "sent":
                    self.delivered(bssid)

    def sighting(self, bssid, channel, rssi, code, ssid):
        self.heard.add(bssid)
        if self.waiting is not None and self.waiting[1] == bssid:
            return
        held = self.queue.get(bssid)
        if held is not None:
            if rssi > held[1]:
                self.queue[bssid] = (jcmk_record(bssid, channel, rssi, code, ssid), rssi, held[2])
            return
        if self.clock() - self.last_sent.get(bssid, -1e9) < JCMK_AGAIN:
            return
        self.queue[bssid] = (jcmk_record(bssid, channel, rssi, code, ssid), rssi, 0)
        while len(self.queue) > JCMK_QUEUE:
            self.queue.popitem(last=False)
            self.dropped += 1

    def home(self):
        if not self.tune(BISCUIT_HOME):
            self.listen(0.25)
            return
        if self.wanted != self.core:
            self.core, self.replied, self.encrypted, self.unanswered = self.wanted, None, None, 0
            self.next["ask"] = 0.0
        now = self.clock()
        linked = self.linked(now)
        if (not linked or now - self.replied >= JCMK_REFRESH) and now >= self.next["ask"]:
            self.send(BROADCAST if self.core is None else self.core, enow(CORE_REQUEST, 0, JCMK_CAPABILITY))
            self.next["ask"] = now + (JCMK_HEARTBEAT_GAP if self.secure(now) else JCMK_ASK_GAP)
        if not linked:
            self.channel = None
            self.listen(0.25)
            return
        if now >= self.next["heartbeat"]:
            self.send(self.core, enow(NODE_HEARTBEAT, self.hb, JCMK_CAPABILITY))
            self.hb += 1
            self.next["heartbeat"] = now + JCMK_HEARTBEAT_GAP
        self.drain()
        self.listen(NODE_HOME)

    def delivered(self, bssid):
        self.last_sent[bssid] = self.clock()
        self.sent.add(bssid)
        self.updates += 1

    def drain(self):
        """Records to the core for up to JCMK_DRAIN seconds, oldest first. Each waits for the core to confirm it; one
        that is not confirmed goes back in the queue, up to JCMK_SENDS sends, and the rest wait for the next visit.
        A core that has confirmed nothing for JCMK_UNCONFIRMED records, as firmware without Pager support does, gets
        them without the wait, except the first of each visit, which still checks. An encrypted core drops what is
        sent in the clear, so it gets none. A confirmation that comes after the wait still counts for JCMK_LATE
        seconds."""
        if self.secure(self.clock()):
            return
        now = self.clock()
        self.late = {counter: held for counter, held in self.late.items() if now - held[2] < JCMK_LATE}
        end = now + JCMK_DRAIN
        check = True
        while self.queue and not self.stopped.is_set() and self.clock() < end:
            bssid, (line, rssi, tries) = self.queue.popitem(last=False)
            self.counter = (self.counter + 1) & 0xFFFFFFFF or 1
            if not self.send(self.core, enow(NODE_TEXT, self.counter, line)):
                self.queue[bssid] = (line, rssi, tries)
                self.queue.move_to_end(bssid, last=False)
                break
            self.records += 1
            if not check:
                self.delivered(bssid)
                self.stopped.wait(0.008)
                continue
            self.waiting = (self.counter, bssid)
            self.listen(JCMK_ACK_WAIT, lambda: self.waiting is None)
            confirmed, self.waiting = self.waiting is None, None
            if confirmed:
                self.unanswered = 0
                continue
            self.unanswered += 1
            if self.unanswered >= JCMK_UNCONFIRMED:
                self.late[self.counter] = (bssid, "sent", self.clock())
                self.delivered(bssid)
                check = False
                continue
            if tries + 1 >= JCMK_SENDS:
                self.late[self.counter] = (bssid, "dropped", self.clock())
                self.dropped += 1
                self.last_sent[bssid] = self.clock()
            else:
                self.late[self.counter] = (bssid, "again", self.clock())
                self.queue[bssid] = (line, rssi, tries + 1)
            break
        if len(self.last_sent) > 8192:
            now = self.clock()
            self.last_sent = {k: v for k, v in self.last_sent.items() if now - v < JCMK_AGAIN}

    def secure(self, now):
        """True for a while after the core sent a protected frame to one of its nodes: it has encryption on. It
        answers this node's asks in the clear and confirms nothing while it does, so without nodes of its own it
        looks like a core that cannot confirm."""
        return self.encrypted is not None and now - self.encrypted < JCMK_SECURE

    def current(self, now):
        if self.core is None:
            return "pairing"
        if self.secure(now):
            return "secure"
        if not self.linked(now):
            return "searching"
        return "unconfirmed" if self.unanswered >= JCMK_UNCONFIRMED else "scanning"

    def status(self, final=False):
        now = self.clock()
        self.cores = {mac: seen for mac, seen in self.cores.items() if now - seen[1] < JCMK_LISTED}
        return {"state": self.state, "core": mac_text(self.core),
                "cores": [[mac_text(mac), rssi] for mac, (rssi, _) in list(self.cores.items())[:8]],
                "heard": len(self.heard), "sent": len(self.sent), "updates": self.updates,
                "records": self.records, "queued": len(self.queue), "dropped": self.dropped,
                "tx_errors": self.tx_errors, "channel": self.channel, "sweeps": self.sweeps,
                "heard_ago": round(now - self.replied, 1) if self.replied is not None else None,
                "tune_failures": self.tune_failures, "final": final}

    def run(self):
        try:
            while not self.stopped.is_set():
                if self.wanted == self.core and self.linked(self.clock()):
                    self.sweep(JCMK_SCAN, lambda: True)
                self.home()
                self.state = self.current(self.clock())
                if self.clock() >= self.next["status"]:
                    self.report("status", self.status())
                    self.next["status"] = self.clock() + STATUS_GAP
            self.report("status", self.status(final=True))
        except Exception as exc:
            self.report("error", {"error": ("%s: %s" % (type(exc).__name__, exc))[:120]})
        finally:
            self.radio.close()


def check_port(value):
    if not isinstance(value, str) or not _PORT.fullmatch(value):
        raise Refused("bad USB port")
    return value


def check_name(value):
    if not isinstance(value, str) or not _NAME.fullmatch(value):
        raise Refused("bad interface name")
    return value


def check_mac(value):
    """A unicast address as six bytes."""
    if not isinstance(value, str) or not _MAC.fullmatch(value) or int(value[:2], 16) & 1 or \
            value == "00:00:00:00:00:00":
        raise Refused("bad address")
    return bytes.fromhex(value.replace(":", ""))


def _int(value):
    if isinstance(value, bool) or not isinstance(value, int):
        raise Refused("not a number")
    return value


def check_freqs(freqs, allowed, limit=MAX_PLAN):
    if not isinstance(freqs, list) or not 0 < len(freqs) <= limit:
        raise Refused("bad frequency list")
    out = []
    for freq in freqs:
        if _int(freq) not in allowed:
            raise Refused("frequency %s not allowed on this radio" % freq)
        out.append(freq)
    return out


def check_plan(plan, allowed):
    if not isinstance(plan, list) or not 0 < len(plan) <= MAX_PLAN:
        raise Refused("bad hop plan")
    steps = []
    for step in plan:
        if not isinstance(step, list) or len(step) != 3:
            raise Refused("bad hop step")
        freq, width, dwell = (_int(v) for v in step)
        if freq not in allowed:
            raise Refused("frequency %d not allowed on this radio" % freq)
        if width != 20:
            raise Refused("only 20 MHz")
        if not MIN_DWELL <= dwell <= MAX_DWELL:
            raise Refused("dwell must be %d to %d ms" % (MIN_DWELL, MAX_DWELL))
        steps.append((freq, dwell))
    return steps


def parse_request(raw):
    if len(raw) > MAX_MESSAGE:
        raise Refused("message too long")
    try:
        request = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise Refused("not JSON")
    if not isinstance(request, dict) or not isinstance(request.get("cmd"), str) or request["cmd"] not in COMMANDS:
        raise Refused("unknown command")
    allowed = set(COMMANDS[request["cmd"]]) | {"cmd", "id"}
    if set(request) - allowed:
        raise Refused("unexpected argument")
    if "id" in request and request_id(raw) is None:
        raise Refused("bad id")
    if any(key not in request for key in REQUIRED.get(request["cmd"], ())):
        raise Refused("missing argument")
    return request


def request_id(raw):
    """The id a request carries, which its answer echoes, or None."""
    if len(raw) > MAX_MESSAGE:
        return None
    try:
        request = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    rid = request.get("id") if isinstance(request, dict) else None
    if isinstance(rid, bool) or not isinstance(rid, int) or not 0 < rid <= MAX_ID:
        return None
    return rid


def is_scan(raw):
    try:
        return parse_request(raw)["cmd"] in ("scan", "exclusive_scan")
    except Refused:
        return False


def peer_allowed(uid, gid, members=None):
    """Only a regular user in the quartermaster-radio group, besides the socket's own 0660 mode."""
    if uid < 1000 or uid >= 60000:
        return False
    try:
        target = grp.getgrnam(GROUP).gr_gid
        if members is None:
            members = os.getgrouplist(pwd.getpwuid(uid).pw_name, gid)
    except (KeyError, OSError):
        return False
    return target in members


class Helper:
    def __init__(self, system=None, state_path=None):
        self.system = system or System()
        self.state_path = state_path
        self.sessions = []
        self.resets = {}
        self.scanning = set()
        self.tuning_busy = set()
        self.exclusive = {}
        self.scan_recovery = {}
        self.clock = time.monotonic
        self.lock = threading.RLock()
        self.last_client = time.monotonic()

    def resetting(self):
        """Whether a USB reset is recent enough to count against its port's limit: the helper stays up until none
        is, so the limit holds even with no client."""
        now = self.clock()
        with self.lock:
            return any(now - at < RESET_WINDOW for done in self.resets.values() for at in done)

    def monitor_count(self):
        return sum(len(s.monitors) for s in self.sessions)

    def open_session(self, send, uid=0):
        with self.lock:
            pending = [s for s in self.sessions if s.closed]
        for session in pending:
            self.close_session(session)
        with self.lock:
            if sum(not s.closed for s in self.sessions) >= MAX_CLIENTS:
                return None
            session = Session(self, send, uid)
            self.sessions.append(session)
            return session

    def close_session(self, session):
        try:
            session.restore()
        finally:
            with self.lock:
                if session in self.sessions and not session.tuned:
                    self.sessions.remove(session)
                self.last_client = time.monotonic()
            self.remember()

    def tuning_pending(self, phy, except_session=None):
        """Closed clients retain their undo obligation without taking a live client slot."""
        return any(s is not except_session and s.closed and any(
            saved.get("identity", {}).get("phy", self.system.phy(iface)) == phy
            for iface, saved in s.tuned.items()) for s in self.sessions)

    def retry_closed_tuning(self, phy):
        # A completed scan permits one retry, not a background retry loop. Never
        # hold the helper lock across commands or another session's busy lock.
        with self.lock:
            pending = [s for s in self.sessions if s.closed and any(
                saved.get("identity", {}).get("phy", self.system.phy(iface)) == phy
                for iface, saved in s.tuned.items())]
        for session in pending:
            try:
                self.close_session(session)
            except Exception:
                pass  # Its journal and reservation remain available for a later retry.

    def remember(self, strict=False):
        if not self.state_path:
            return
        with self.lock:
            entries = [e for s in self.sessions for e in s.undo_entries()]
            entries += [{"kind": "exclusive", "iface": e["iface"], **e["identity"],
                         **({"tuning": dict(e["tuning"])} if "tuning" in e else {})}
                        for e in self.exclusive.values()]
            entries += list(self.scan_recovery.values())
            tmp = self.state_path + ".tmp"
            try:
                with open(tmp, "w", encoding="utf-8") as handle:
                    json.dump(entries, handle)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(tmp, self.state_path)
            except OSError:
                if strict:
                    raise Refused("exclusive scan recovery journal unavailable") from None

    def restore_tuning(self, entry):
        """Undo only this identity's tuning, before giving its link back to NM.

        Transmit power returns to the existing tuning feature's automatic policy;
        iw does not expose enough information to reconstruct a former fixed policy.
        """
        if "tuning" not in entry:
            return
        saved = entry["tuning"]
        entry.pop("tuning_result", None)
        if not isinstance(saved, dict) or set(saved) != {"power_save"} or saved["power_save"] not in ("on", "off"):
            raise Refused("exclusive tuning recovery state invalid")
        identity = entry.get("identity", entry)
        iface = entry["iface"]
        for args in (("txpower", "auto"), ("power_save", saved["power_save"])):
            self.system.scan_safe(iface, identity)
            code, _, _ = self.system.run("iw", "dev", iface, "set", *args, timeout=2)
            if code:
                raise Refused("exclusive tuning restoration pending")
        self.system.scan_safe(iface, identity)
        if self.system.scan_power_save(iface) != saved["power_save"] or \
                not _valid_power(self.system.dev_info(iface)["txpower"]):
            raise Refused("exclusive tuning restoration pending")
        entry.pop("tuning")
        try:
            self.remember(strict=True)
        except BaseException:
            entry["tuning"] = saved
            raise

    def recover_scan(self, entry):
        iface = entry["iface"]
        identity = {k: entry[k] for k in ("phy", "mac", "ifindex", "up")}
        self.system.scan_safe(iface, identity)
        if not self.system.scan_identity(iface)["up"]:
            code, _, _ = self.system.run("ip", "link", "set", iface, "up")
            if code:
                raise Refused("exclusive scan recovery pending")
        self.system.scan_idle(iface, identity)
        self.restore_tuning(entry)
        self.system.scan_restore_link(iface, identity)
        self.scan_recovery.pop(identity["phy"], None)
        self.remember(strict=True)

    def recover(self):
        """Put back what an earlier run left when it was killed."""
        if not self.state_path:
            return
        try:
            with open(self.state_path, encoding="utf-8") as handle:
                entries = json.load(handle)
        except (OSError, ValueError):
            return
        legacy = []
        for entry in entries if isinstance(entries, list) else ():
            try:
                if not isinstance(entry, dict):
                    continue
                if (entry.get("kind") == "exclusive" and _NAME.fullmatch(str(entry.get("iface"))) and
                        _NAME.fullmatch(str(entry.get("phy"))) and isinstance(entry.get("mac"), str) and
                        type(entry.get("ifindex")) is int and entry["ifindex"] > 0 and type(entry.get("up")) is bool):
                    self.scan_recovery[entry["phy"]] = entry
                elif entry.get("kind") == "monitor" and _VIF.fullmatch(str(entry.get("vif"))) and \
                        _NAME.fullmatch(str(entry.get("name"))) and _NAME.fullmatch(str(entry.get("phy"))):
                    undo_monitor(self.system, entry)
                elif entry.get("kind") == "tune" and _NAME.fullmatch(str(entry.get("iface"))) and \
                        entry.get("power_save") in ("on", "off") and self.system.exists(entry["iface"]):
                    identity = entry.get("identity")
                    if identity is not None and (not isinstance(identity, dict) or
                            set(identity) != {"phy", "mac", "ifindex"} or
                            not _NAME.fullmatch(str(identity.get("phy"))) or
                            not _MAC.fullmatch(str(identity.get("mac"))) or
                            (identity.get("ifindex") is not None and
                             (type(identity["ifindex"]) is not int or identity["ifindex"] <= 0))):
                        continue
                    session = Session(self, lambda _: None)
                    session.closed = True
                    session.tuned[entry["iface"]] = {k: entry[k] for k in ("power_save", "identity") if k in entry}
                    self.sessions.append(session)
                    legacy.append(session)
            except Exception:
                pass
        # Load every obligation before the first cleanup rewrites the journal.
        for session in legacy:
            self.close_session(session)
        for entry in list(self.scan_recovery.values()):
            try:
                self.recover_scan(entry)
            except Exception:
                pass
        self.remember()

    def restore_all(self):
        for session in list(self.sessions):
            self.close_session(session)

    def serve_connection(self, conn):
        try:
            creds = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
            _, uid, gid = struct.unpack("3i", creds)
        except OSError:
            conn.close()
            return
        if not peer_allowed(uid, gid):
            _quiet_send(conn, b"J" + b'{"ok":false,"error":"not in the quartermaster-radio group"}')
            conn.close()
            return
        conn.settimeout(5.0)
        session = self.open_session(conn.send, uid)
        if session is None:
            _quiet_send(conn, b"J" + b'{"ok":false,"error":"busy"}')
            conn.close()
            return
        try:
            while True:
                try:
                    ready, _, _ = select.select([conn], [], [], 1.0)
                    if not ready:
                        continue
                    raw = conn.recv(MAX_MESSAGE + 1)
                except socket.timeout:
                    continue
                if not raw:
                    break
                if is_scan(raw):
                    with self.lock:
                        room = session.scan_threads < SCAN_THREADS
                        session.scan_threads += room
                    if room:
                        threading.Thread(target=session.scan_quietly, args=(raw,), daemon=True, name="scan").start()
                    else:
                        answer, rid = {"ok": False, "error": "busy: a scan is running"}, request_id(raw)
                        session.reply(answer if rid is None else dict(answer, id=rid))
                else:
                    session.answer(raw)
        except OSError:
            pass
        finally:
            self.close_session(session)
            conn.close()

    def serve(self, listener, own=__file__):
        listener.settimeout(1.0)
        threads = []
        installed = _stamp(own)
        while True:
            threads = [t for t in threads if t.is_alive()]
            if not threads and not self.resetting() and (time.monotonic() - self.last_client > IDLE_EXIT or
                                                          _stamp(own) != installed):
                return
            try:
                conn, _ = listener.accept()
            except socket.timeout:
                continue
            self.last_client = time.monotonic()
            thread = threading.Thread(target=self.serve_connection, args=(conn,), daemon=True)
            thread.start()
            threads.append(thread)


def _stamp(path):
    try:
        st = os.stat(path)
    except OSError:
        return None
    return st.st_ino, st.st_mtime_ns, st.st_size


def _quiet_send(conn, data):
    try:
        conn.send(data)
    except OSError:
        pass


def _listener():
    if os.environ.get("LISTEN_PID") == str(os.getpid()) and os.environ.get("LISTEN_FDS") == "1":
        return socket.socket(fileno=3)
    path = os.environ.get("QM_RADIO_SOCKET", SOCKET_PATH)
    try:
        os.unlink(path)
    except OSError:
        pass
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    sock.bind(path)
    os.chmod(path, 0o660)
    sock.listen(MAX_CLIENTS)
    return sock


def main():
    runtime = os.environ.get("RUNTIME_DIRECTORY", "").split(":")[0]
    helper = Helper(state_path=os.path.join(runtime, "state.json") if runtime else None)
    helper.recover()

    def finish(*_):
        sys.exit(0)
    signal.signal(signal.SIGTERM, finish)
    signal.signal(signal.SIGINT, finish)
    try:
        helper.serve(_listener())
    finally:
        helper.restore_all()


if __name__ == "__main__":
    main()
