"""What the LoRa screen shows: the packets just heard, and the listening it starts when no wardrive runs.

During a wardrive the screen only looks at the wardrive's own listener: it never opens the radio, changes what is
listened to, or writes anything. Outside a wardrive a Session listens on the same settings in turn, for the screen
alone: no file is written and nothing is uploaded. A Session sends only what the user typed to send, once sending
was switched on; the screen of a wardrive never sends.
"""

from collections import deque, namedtuple
from pathlib import Path
import threading
import time

from quartermaster.logbook import wigle
from quartermaster.logbook.gnss import gps_epoch
from quartermaster.lora import mesh

FEED_ROWS = 200
CHAT_ROWS = 100
# How many messages of our own are known again when a relay repeats them: every one the chat can still show.
MINE = CHAT_ROWS
QUEUED, SENT, NOT_SENT = "queued", "sent", "failed"
# What a MeshCore packet is, from bits 2 to 5 of its first byte (MeshCore packet_format.md).
MESHCORE_KINDS = {0: "Request", 1: "Response", 2: "Direct message", 3: "Ack", 4: "Advert", 5: "Channel message",
                  6: "Channel data", 7: "Sign-in request", 8: "Path", 9: "Trace", 10: "Multipart", 11: "Control",
                  15: "Custom"}
SHORT = {"meshtastic": "MT", "meshcore": "MC"}


# One packet of the feed. at is a monotonic time, node and name are "" when the packet does not tell, hops is None
# when it does not say.
Heard = namedtuple("Heard", "at network node name kind rssi snr hops size")


# One public text message. sender is a name, or a node id when no name was heard; to is the node id a Meshtastic
# message on the public channel is meant for, or "". mine marks a message this device sent: its id then names it
# to Feed.status, and it has no signal reading.
Said = namedtuple("Said", "at network sender text to rssi snr hops id mine", defaults=("", False))


def _relayer(protocol, raw, hops, own):
    """Who repeated a message of ours, from a copy of it heard back: a byte or two that tells one relay from the
    next, or None when the copy does not show a relay. The radio cannot hear itself, so any copy is a repeat."""
    if protocol == "meshtastic":
        if len(raw) < 16 or not ((isinstance(hops, int) and hops >= 1) or raw[15] != (own & 0xFF)):
            return None
        return bytes(raw[15:16])
    if not (isinstance(hops, int) and hops >= 1):
        return None
    index = 5 if raw[0] & 3 in (0, 3) else 1
    count, size = raw[index] & 63, 1 + (raw[index] >> 6)
    return bytes(raw[index + 1:index + 1 + count * size][-size:])


def epoch_now(listener):
    """The time to stamp a message with, from the GPS as the packets heard are, or None while no time is known."""
    fix = listener.gps.snapshot()
    if fix.get("utc"):
        stamp = listener.epoch(fix)
    elif listener._offset is not None:
        stamp = listener.now()
    else:
        # Only the chat Session supplies this fallback. A wardrive still uses its GPS clock and fix gate.
        return getattr(listener, "system_time", lambda: None)()
    return int(stamp) if stamp >= wigle.MIN_EPOCH else None


def kind_of(protocol, raw, packet):
    """What a packet is, in a word or two, from what was decoded and the bytes sent in the clear."""
    if packet and packet.get("text"):
        return "Message"
    if protocol == "meshcore":
        return MESHCORE_KINDS.get((raw[0] >> 2) & 15, "Packet") if raw else "Packet"
    if packet is None:
        return "Unreadable"
    if packet.get("via_mqtt"):
        return "From the internet"
    if packet.get("name") or packet.get("short_name"):
        return "Node info"
    if packet.get("position"):
        return "Position"
    return "Packet"


class Feed:
    """The last packets heard, newest last. A listener's tap fills it on the radio thread; the screen reads a copy."""

    def __init__(self, size=FEED_ROWS, clock=time.monotonic):
        self.clock = clock
        self._rows = deque(maxlen=size)
        self._said = deque(maxlen=CHAT_ROWS)
        self._seen = deque(maxlen=CHAT_ROWS * 2)        # a message relayed by several nodes is one message
        self._lock = threading.Lock()
        self.total = self.messages = 0
        # What this device sent: the id a relay's copy will carry -> the row's own id, and how each row stands.
        # own is the Meshtastic node number it sends as, 0 when none.
        self._mine, self._status = {}, {}
        self.own = 0
        self.mine = 0           # how many of the messages listed are this device's own

    def sent(self, said):
        """List a message this device is sending. said.id names it from now on."""
        with self._lock:
            self._said.append(said)
            self.mine += 1
            self._status[said.id] = [QUEUED, "", set(), None]
            while len(self._status) > MINE:
                del self._status[next(iter(self._status))]

    def track(self, heard_as, token):
        """A relay's copy of the message token will be decoded with the id heard_as."""
        with self._lock:
            self._mine[heard_as] = token
            while len(self._mine) > MINE:
                del self._mine[next(iter(self._mine))]

    def mark(self, token, state, detail=""):
        with self._lock:
            status = self._status.get(token)
            if status is not None:
                status[0], status[1] = state, detail
                if state == SENT and status[3] is None:
                    status[3] = self.clock()

    def sent_at(self, token):
        """When a message of ours went on air, by this feed's clock, or None while it has not."""
        with self._lock:
            status = self._status.get(token)
            return status[3] if status is not None else None

    def status(self, token):
        """How a message of ours stands, as (state, detail, relays heard), or None when it is not known any more."""
        with self._lock:
            status = self._status.get(token)
            return (status[0], status[1], len(status[2])) if status is not None else None

    def __call__(self, listener, raw, rssi, snr, packet):
        profile = listener.profile
        protocol = profile.protocol if profile is not None else ""
        node = name = ""
        hops = None
        if packet:
            node, hops = str(packet.get("node") or ""), packet.get("hops")
            name = str(packet.get("name") or packet.get("short_name") or "")
            if not name and node:
                known = listener.mesh.nodes.get((protocol, node))
                if known is not None:
                    name = known.name or known.short_name
            name = name or str(packet.get("sender") or "")
        row = Heard(self.clock(), protocol, node, name, kind_of(protocol, raw, packet), rssi, snr,
                    hops if isinstance(hops, int) else None, len(raw))
        said = None
        if packet and packet.get("text"):
            sender = name or str(packet.get("sender") or "") or ("!" + node if node else "Unknown")
            said = Said(row.at, protocol, sender, str(packet["text"]), str(packet.get("to") or ""), rssi, snr,
                        row.hops)
        with self._lock:
            self._rows.append(row)
            self.total += 1
            token = self._mine.get(packet.get("id")) if said is not None and self._mine else None
            if token is not None:
                # A copy of our own message is a relay heard, never a message come in.
                relayer, status = _relayer(protocol, raw, row.hops, self.own), self._status.get(token)
                if relayer is not None and status is not None:
                    status[2].add(relayer)
                said = None
            if said is not None and packet.get("id") not in self._seen:
                self._seen.append(packet.get("id"))
                self._said.append(said)
                self.messages += 1

    def rows(self):
        """Newest first."""
        with self._lock:
            return list(self._rows)[::-1]

    def said(self):
        """The public messages heard, newest first."""
        with self._lock:
            return list(self._said)[::-1]

    def clear(self):
        """The chat goes with the screen. What was sent is still known again, so a late repeat of it is not shown
        as a message from someone else."""
        with self._lock:
            self._rows.clear()
            self._said.clear()
            self._seen.clear()
            self.total = self.messages = self.mine = 0


def nodes(listener, limit=500):
    """The nodes a listener has heard, latest first, for the screen. It takes no lock the radio thread holds while it
    saves: the list is copied in one step and each node is read as it stands."""
    found = list(listener.mesh.nodes.values())
    found.sort(key=lambda node: node.last, reverse=True)
    return found[:limit]


class Session(mesh.Listener):
    """Listening for the LoRa screen while no wardrive runs. It keeps what it hears in memory only."""

    def __init__(self, gps, radio, plan, **options):
        # The Cardputer has no clock of its own, so the time comes from the GPS once it has one, as in a wardrive.
        options.setdefault("epoch", lambda fix: gps_epoch(fix, self.clock()))
        super().__init__(Path("."), gps, radio, plan, **options)

    def prepare(self, epoch):
        self.started = epoch

    def _retime(self, delta):
        with self._lock:
            if abs(delta) >= mesh.RETIME_SECONDS:
                self.mesh.shift(delta)

    def _save(self):
        pass

    def finish(self):
        return None

    def checkpoint(self):
        pass

    def begin(self):
        self.system_time()  # Begin a bounded, asynchronous clock check while the radio opens.
        self.start(gps_epoch(self.gps.snapshot(), self.clock()))
        return self

    @staticmethod
    def system_time():
        from quartermaster.lora.clock import MESSAGE_CLOCK
        return MESSAGE_CLOCK.now()
