"""Biscuit node mode: a spare USB adapter with 6 GHz scans 6 GHz for a Biscuit, Biscuit Pro or Biscuit Ultra,
which logs it all with its own GPS.

The radio helper runs the node on a monitor interface it owns. It reports to the Biscuit as a Biscuit Pager node
(`Pager:v1.1.0`) and sends what CodeHedge's Pager node sends. As with that node, there is no pairing here: the node
asks on channel 6 until the Biscuit adds it from a node search in the Biscuit manager app. It scans 6 GHz only and
goes to 2.4 GHz channel 6 only to talk to the Biscuit. Closing the helper connection stops the node and puts the
adapter back.
"""

import errno
import threading
import time

from quartermaster.radio import helper_client
from quartermaster.system import faults

OFF, STARTING, SEARCHING, JOINED, SCANNING, SECURE, OLD, STOPPING, FAILED = (
    "off", "starting", "searching", "joined", "scanning", "secure", "old", "stopping", "failed")
FIRMWARE = "Pager:v1.1.0"
TAG = " QUARTERMASTER"
OLD_HELPER = "The radio helper is still the last version. Try again in a minute."
GONE = "The 6 GHz adapter went away. Plug it back in and press OK to start again."
SIX_GHZ = range(5955, 7116)
HOME = 2437
DRIVERS = ("mt7921u", "mt7925u")
ADAPTER_WAIT = 3.0


def pick_adapter(adapters):
    """The USB adapter node mode can use: monitor mode, 6 GHz and channel 6 allowed, not in use for a network."""
    usable = [a for a in adapters if a.get("usb") and a.get("monitor") and not a.get("connected") and
              not a.get("default_route") and a.get("driver") in DRIVERS and HOME in a.get("freqs", ()) and
              any(f in SIX_GHZ for f in a.get("freqs", ()))]
    return min(usable, key=lambda a: a["interface"]) if usable else None


def why_none(adapters):
    """Why pick_adapter found none, in the words the screen shows."""
    six = [a for a in adapters if a.get("usb") and any(f in SIX_GHZ for f in a.get("freqs", ()))]
    if not [a for a in adapters if a.get("usb")]:
        return "Plug in a 6 GHz USB adapter, such as an ALFA AWUS036AXM."
    if not six:
        return ("No 6 GHz channels on the USB adapter. It needs a Wi-Fi 6E chip (MT7921AU or MT7925U) and a country "
                "that allows 6 GHz.")
    six = [a for a in six if a.get("driver") in DRIVERS]
    if not six:
        return "Node mode needs a 6 GHz adapter with an MT7921AU or MT7925U chip."
    six = [a for a in six if a.get("monitor")]
    if not six:
        return "The 6 GHz adapter has no monitor mode."
    if not [a for a in six if HOME in a.get("freqs", ())]:
        return "Node mode talks on 2.4 GHz channel 6, and the 6 GHz adapter does not have it."
    return "The 6 GHz adapter is in use for a network. Disconnect it first."


class NodeLink:
    """A node mode as the screens see it. One thread owns each run from the helper connection to its close."""
    LABEL = "Node"
    LIVE = ()

    def __init__(self, connect=helper_client.connect, diy=False):
        self.connect, self.diy = connect, diy
        self.state, self.error = OFF, ""
        self.live = {}
        self.adapter = ""
        self.started = None
        self._client = None
        self._vif = None
        self._thread = None
        self._wanted = False
        self._lock = threading.Lock()

    @property
    def running(self):
        return self.state not in (OFF, FAILED)

    @property
    def first(self):
        """The state while the helper starts the node."""
        return self.LIVE[0]

    def start(self):
        with self._lock:
            if self.running:
                return False
            self.state, self.error = STARTING, ""
            self.live, self.adapter, self.started = {}, "", time.monotonic()
            self._wanted = True
            self._thread = threading.Thread(target=self._run, daemon=True, name=self.LABEL.lower())
            self._thread.start()
        return True

    def _begin(self, client, vif):
        """Ask the helper to run the node on the monitor."""
        raise NotImplementedError

    def _run(self):
        client = None
        try:
            client, state, detail = self.connect()
            if client is None:
                raise helper_client.HelperError(helper_client.words(state, detail, diy=self.diy))
            self._client = client
            adapters = client.request("adapters")["adapters"]
            end = time.monotonic() + ADAPTER_WAIT
            while pick_adapter(adapters) is None and time.monotonic() < end and not client.closed.wait(0.5):
                adapters = client.request("adapters")["adapters"]
            adapter = pick_adapter(adapters)
            if adapter is None:
                raise helper_client.HelperError(why_none(adapters))
            self.adapter = adapter["interface"]
            vif = client.request("monitor_start", iface=adapter["interface"])["vif"]
            client.biscuit = self._message
            self._begin(client, vif)
            self._vif = vif
            if self._wanted:
                self.state = self.first
            while self._wanted and not client.closed.wait(0.5):
                pass
            if self._wanted:
                self.error = self.error or "The radio helper stopped."
        except helper_client.HelperError as exc:
            self.error = str(exc)[:120] or "Node mode could not start."
        except Exception:
            faults.note(self.LABEL)
            self.error = "Node mode hit a problem. See errors.log."
        finally:
            self._client = self._vif = None
            if client is not None:
                client.close()
            with self._lock:
                self.state = FAILED if self._wanted else OFF
                self._wanted = False

    def _message(self, message):
        kind = message.get("kind")
        if kind == "status":
            self.live = message
            if self._wanted and message.get("state") in self.LIVE:
                self.state = message["state"]
        elif kind == "error":
            error = str(message.get("error", ""))
            gone = any("[Errno %d]" % code in error for code in (errno.ENETDOWN, errno.ENODEV))
            self.error = GONE if gone else error[:120]
            client = self._client
            if client is not None:
                client.close()

    def stop(self, wait=False):
        with self._lock:
            thread = self._thread
            if self.running and self.state != STOPPING:
                self._wanted = False
                self.state = STOPPING
                client = self._client
                if client is not None:
                    client.close()
        if wait and thread is not None and thread is not threading.current_thread():
            thread.join(10)

    def status(self):
        return dict(self.live, state=self.state, error=self.error, adapter=self.adapter,
                    seconds=int(time.monotonic() - self.started) if self.started and self.running else 0)


class BiscuitLink(NodeLink):
    """Biscuit node mode."""
    LABEL = "Biscuit node"
    LIVE = (SEARCHING, JOINED, SCANNING, SECURE, OLD)

    def __init__(self, device="cardputer", connect=helper_client.connect, diy=False):
        super().__init__(connect=connect, diy=diy)
        self.device = device
        self.tag = False

    @property
    def name(self):
        return self.live.get("name") or ""

    @property
    def firmware(self):
        """What the node tells the Biscuit it is: what the helper says it sends, or what it will be asked to send."""
        return self.live.get("firmware") or FIRMWARE + (TAG if self.tag else "")

    def _begin(self, client, vif):
        try:
            client.request("biscuit_node", vif=vif, device=self.device, **({"tag": True} if self.tag else {}))
        except helper_client.HelperError as exc:
            if self.tag and "unexpected argument" in str(exc):
                raise helper_client.HelperError(OLD_HELPER)
            raise
