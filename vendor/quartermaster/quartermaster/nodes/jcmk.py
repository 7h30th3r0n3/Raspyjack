"""JCMK node mode: a spare USB adapter with 6 GHz scans 6 GHz for justcallmekoko's ESP32 Dual Band Wardriver, which
logs it all with its own GPS, as his C5 Wardriver Pager node does for a Hak5 Pager.

The radio helper runs the node on a monitor interface it owns. It asks the core on 2.4 GHz channel 6 as an external
6 GHz node, scans 6 GHz while the core answers and sends each network as a record line until the core confirms it.
The core lists it as 6G EXT. As with JCMK's Pager node, the node is paired with one core: the first start lists the
cores that answer and the one picked is kept for later starts. The core must run with ESP-NOW encryption off.
"""

import re
import threading

from quartermaster.nodes.biscuit import OLD_HELPER, NodeLink
from quartermaster.radio import helper_client

PAIRING, SEARCHING, SCANNING, SECURE, UNCONFIRMED = "pairing", "searching", "scanning", "secure", "unconfirmed"
CAPABILITY = "C5P1;ROLE=EXTERNAL;BANDS=6"
_ADDRESS = re.compile(r"[0-9a-f]{2}(?::[0-9a-f]{2}){5}")


def core_address(value):
    """A core's address in the form the helper takes, or "" when it is not one."""
    value = value.strip().lower().replace("-", ":") if isinstance(value, str) else ""
    if not _ADDRESS.fullmatch(value) or int(value[:2], 16) & 1 or value == "00:00:00:00:00:00":
        return ""
    return value


class JcmkLink(NodeLink):
    """JCMK node mode. `core` is the core it joins; "" lists the cores that answer until pair() picks one."""
    LABEL = "JCMK node"
    LIVE = (PAIRING, SEARCHING, SCANNING, SECURE, UNCONFIRMED)

    def __init__(self, connect=helper_client.connect, diy=False):
        super().__init__(connect=connect, diy=diy)
        self.core = ""

    @property
    def first(self):
        return SEARCHING if self.core else PAIRING

    def _begin(self, client, vif):
        try:
            client.request("jcmk_node", vif=vif, **({"core": self.core} if self.core else {}))
        except helper_client.HelperError as exc:
            if "unknown command" in str(exc):
                raise helper_client.HelperError(OLD_HELPER)
            raise

    def _message(self, message):
        if message.get("kind") == "status" and message.get("state") == PAIRING and self.core:
            message = dict(message, state=SEARCHING)
        super()._message(message)

    def cores(self):
        """[(address, dBm or None)] of the cores that answered in the last seconds, in the order they first did."""
        if self.state != PAIRING:
            return []
        out = []
        for item in self.live.get("cores") or ():
            if isinstance(item, list) and len(item) == 2 and core_address(item[0]) and \
                    (item[1] is None or isinstance(item[1], int) and not isinstance(item[1], bool)):
                out.append((item[0], item[1]))
        return out

    def pair(self, core):
        """Join `core` from now on. False when no node is waiting for one."""
        core = core_address(core)
        with self._lock:
            client, vif = self._client, self._vif
            if not core or client is None or vif is None or self.state != PAIRING:
                return False
            self.core, self.state = core, SEARCHING
        threading.Thread(target=self._pair, args=(client, vif, core), daemon=True, name="jcmk-pair").start()
        return True

    def _pair(self, client, vif, core):
        try:
            client.request("jcmk_pair", vif=vif, core=core)
        except helper_client.HelperError as exc:
            self.error = str(exc)[:120]
            client.close()
