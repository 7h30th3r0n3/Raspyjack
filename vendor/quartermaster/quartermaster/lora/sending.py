"""Sending a public message from the LoRa screen: who may, how strongly, how often, and how it is followed up.

Sending is off until the user switches it on. A message goes out only from the LoRa screen's own listening, never
from a wardrive, only where the country's rules are known, never stronger than they allow, and never for more time
on air in an hour than they allow. Before the first message on a Meshtastic channel, and again after a few hours,
one note tells the other nodes the name this one goes by, as every Meshtastic node does.

Nothing here touches the radio: frames are handed to the listener, which sends them between two packets heard.
"""

from collections import deque
import threading
import time

from quartermaster.lora import session, sx1262
from quartermaster.system import faults

# Region: (most dBm at the radio, most seconds on air in an hour). Where a region is missing, nothing is sent: its
# rules ask for listening before talking, or its band is out of the cap's reach. Europe's own limit is a tenth of
# the time on its one channel; half of that is kept, as its meshes ask.
RULES = {"US": (22, 360.0), "EU_868": (22, 180.0), "ANZ": (22, 360.0), "NZ": (22, 360.0), "BR_902": (22, 360.0)}
POWERS = ((10, "Low", "10 dBm"), (17, "Normal", "17 dBm"), (22, "High", "22 dBm"))
DEFAULT_DBM = 17
ANNOUNCE_SECONDS = 3 * 3600.0
QUIET_SECONDS = 30.0
CHOICES = {"longfast": ("meshtastic", "LongFast"), "longturbo": ("meshtastic", "LongTurbo"),
           "meshcore": ("meshcore", "Public")}
WORDS = {"off": "Sending is off", "country": "Set your country first", "region": "Sending is not offered in this "
         "country", "band": "This channel is outside your country's band", "budget": "The airtime limit for this "
         "hour is reached", "time": "MeshCore needs GPS time or an internet-synchronized clock", "expired": "No free moment to send came",
         "no turn": "That network is not listened to now", "timeout": "The radio did not finish sending",
         "stopped": "Listening stopped before it went out", "radio": "The radio failed", "full": "Too many messages "
         "are waiting", "quiet": "LoRa is not listening", "drive": "Sending is off during a wardrive",
         "permit": "Sending is not possible now"}


class Ledger:
    """The seconds on air of the last hour. Time is taken when a frame is queued and set right when it has gone."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self._entries = deque()
        self._lock = threading.Lock()

    def _prune(self):
        horizon = self.clock() - 3600.0
        while self._entries and self._entries[0][0] < horizon:
            self._entries.popleft()

    def used(self):
        with self._lock:
            self._prune()
            return sum(entry[1] for entry in self._entries)

    def reserve(self, seconds, limit):
        """An entry for a frame about to be queued, or None when the hour has no room for it."""
        with self._lock:
            self._prune()
            if sum(entry[1] for entry in self._entries) + seconds > limit:
                return None
            entry = [self.clock(), seconds]
            self._entries.append(entry)
            return entry

    def settle(self, entry, seconds):
        with self._lock:
            entry[1] = max(0.0, seconds)


def rule(country):
    return RULES.get(sx1262.COUNTRY_REGION.get(country))


def power(cfg):
    asked = cfg.get("lora_tx_dbm", DEFAULT_DBM)
    return asked if asked in [dbm for dbm, _, _ in POWERS] else DEFAULT_DBM


def allowed(cfg, profile):
    """Whether a frame may go out on a setting under the settings as they stand: (dBm, "") or (None, why not)."""
    if cfg.get("lora_tx") is not True or cfg.get("lora", "auto") is False:
        return None, "off"
    if not cfg.get("country_set"):
        return None, "country"
    region = sx1262.COUNTRY_REGION.get(cfg.get("country"))
    limits = RULES.get(region)
    if limits is None or profile.protocol not in ("meshtastic", "meshcore"):
        return None, "region"
    low, high = sx1262.REGIONS[region]
    half, mhz = profile.bandwidth_hz / 2e6, profile.frequency_hz / 1e6
    if mhz - half < low - 1e-6 or mhz + half > high + 1e-6 or not profile.fits():
        return None, "band"
    return min(limits[0], power(cfg)), ""


def profile_for(cfg, choice):
    """The setting a choice of CHOICES is sent on in the country set, or None where it has none."""
    found = sx1262.listen(cfg.get("country", "US"), choice)
    return found[0] if found else None


class Sender:
    """What the LoRa screen sends through. settings() gives the settings as they stand right now."""

    def __init__(self, settings, feed, path=None, clock=time.monotonic):
        self.settings, self.feed, self.path, self.clock = settings, feed, path, clock
        self.ledger = Ledger(clock)
        self.identity = None
        self.replaced = False           # a damaged identity file was set aside: the screen says so once
        self.announced = {}             # Meshtastic channel -> when its name note last went on air
        self._telling = {}              # Meshtastic channel -> the names a note that waits to go was made with
        self._names = 0                 # counts the renames
        self._recent = deque(maxlen=64)
        self._count = 0
        self._lock = threading.Lock()

    def load(self):
        """The identity if there is one. Reads one small file, once."""
        if self.identity is None:
            from quartermaster.lora import identity
            self.identity = identity.load(self.path)
        return self.identity

    def ensure(self):
        """The identity, made now when there is none."""
        if self.load() is None:
            from quartermaster.lora import identity
            self.identity, self.replaced = identity.create(self.path)
        self.feed.own = self.node
        return self.identity

    def rename(self, field, value):
        from quartermaster.lora import identity
        self.identity = identity.rename(self.ensure(), field, value, self.path)
        with self._lock:
            self._names += 1
            self.announced.clear()      # the next message tells the new name first
            self._telling.clear()
        return self.identity

    @property
    def node(self):
        return int(self.identity["meshtastic"]["node"], 16) if self.identity else 0

    def own(self):
        from quartermaster.lora import identity
        return identity.own(self.load())

    def permit(self, item):
        """Asked by the listener, on its thread, just before a frame would go."""
        return allowed(self.settings(), item.profile)

    def budget(self):
        """(seconds on air used this hour, seconds allowed), the second 0 where nothing may be sent."""
        limits = rule(self.settings().get("country"))
        return self.ledger.used(), limits[1] if limits else 0.0

    def name_on(self, choice):
        identity = self.identity or {}
        if CHOICES[choice][0] == "meshcore":
            return (identity.get("meshcore") or {}).get("name", "")
        return (identity.get("meshtastic") or {}).get("long_name", "")

    def room(self, choice):
        """How many bytes of text one message on a choice takes."""
        from quartermaster.lora import meshsend
        if CHOICES[choice][0] == "meshcore":
            return meshsend.meshcore_room(self.name_on(choice) or "x" * meshsend.MESHCORE_NAME_MAX)
        return meshsend.MESHTASTIC_TEXT_MAX

    def why_not(self, listener, choice):
        """Why a message cannot be sent on a choice right now, as a word of WORDS, or "" when it can."""
        cfg = self.settings()
        if listener is None or listener.radio is None or listener.state != session.mesh.LISTENING:
            return "quiet"
        profile = profile_for(cfg, choice)
        if profile is None:
            return "band"
        reason = allowed(cfg, profile)[1]
        if reason:
            return reason
        if profile not in listener.plan:
            return "no turn"
        if CHOICES[choice][0] == "meshcore" and session.epoch_now(listener) is None:
            return "time"
        return ""

    def send(self, listener, choice, text):
        """Queue a message typed on the screen. Returns the row listed for it. Raises SendError, with words for the
        screen, when it cannot be sent as it is. Called on the screen's thread: all it does is check and hand over."""
        from quartermaster.lora import meshsend
        reason = self.why_not(listener, choice)
        if reason:
            raise meshsend.SendError(WORDS[reason])
        body = meshsend.clean(text)
        if not body:
            raise meshsend.SendError("Type a message first")
        size, room = len(body.encode("utf-8")), self.room(choice)
        if size > room:
            raise meshsend.SendError("Too long: %d of %d bytes" % (size, room))
        self.ensure()
        # From the first frame on, a relay's copy of what this device sent is not a node heard.
        listener.own = self.own()
        with self._lock:
            self._count += 1
            token = "mine-%d" % self._count
        network = CHOICES[choice][0]
        said = session.Said(self.feed.clock(), network, self.name_on(choice), body, "", None, None, None, token, True)
        self.feed.sent(said)
        threading.Thread(target=self._work, args=(listener, choice, body, token), daemon=True,
                         name="lora-send").start()
        return said

    def _work(self, listener, choice, body, token):
        try:
            reason = self._hand_over(listener, choice, body, token)
        except Exception as exc:
            from quartermaster.lora import meshsend
            if not isinstance(exc, meshsend.SendError):
                faults.note("LoRa send")
            reason = "permit"
        if reason:
            self.feed.mark(token, session.NOT_SENT, reason)

    def _queue(self, listener, profile, dbm, limit, frames):
        """Queue (frame, after) pairs that belong together, all or none: the hour must have room for all of them
        and so must the listener. after(status, detail) is told how its frame ended. Returns "" or why not."""
        entries = []
        for frame, _ in frames:
            entry = self.ledger.reserve(sx1262.airtime(profile, len(frame)), limit)
            if entry is None:
                for held in entries:
                    self.ledger.settle(held, 0.0)
                return "budget"
            entries.append(entry)

        def answer(entry, after):
            def done(status, detail, seconds):
                # On the radio thread: it only sets what the screen reads.
                self.ledger.settle(entry, seconds)
                if after is not None:
                    after(status, detail)
            return done
        reason = listener.queue([(frame, answer(entry, after)) for (frame, after), entry in zip(frames, entries)],
                                profile, dbm)
        if reason:
            for entry in entries:
                self.ledger.settle(entry, 0.0)
        return reason

    def _hand_over(self, listener, choice, body, token):
        from quartermaster.lora import meshsend
        cfg = self.settings()
        profile = profile_for(cfg, choice)
        dbm, reason = allowed(cfg, profile) if profile is not None else (None, "band")
        if dbm is None:
            return reason
        limit = rule(cfg.get("country"))[1]
        identity = self.identity

        def mark(status, detail):
            self.feed.mark(token, session.SENT if status == "sent" else session.NOT_SENT, detail)
        if CHOICES[choice][0] == "meshcore":
            stamp = session.epoch_now(listener)
            if stamp is None:
                return "time"
            frame = meshsend.meshcore_public_text(identity["meshcore"]["name"], body, stamp)
            self.feed.track(meshsend.meshcore_id(frame), token)
            return self._queue(listener, profile, dbm, limit, [(frame, mark)])
        channel, node = CHOICES[choice][1], self.node
        packet_id = self._packet_id()
        frames = [(meshsend.meshtastic_text(node, packet_id, body, channel), mark)]
        # The note with this node's names goes right before the message, never without it: both are queued or
        # neither is. It counts as told only once it has gone on air.
        with self._lock:
            told, names = self.announced.get(channel), self._names
            tell = channel not in self._telling and (told is None or self.clock() - told >= ANNOUNCE_SECONDS)
            if tell:
                self._telling[channel] = names

        def noted(status, detail):
            with self._lock:
                if self._telling.get(channel) == names:
                    del self._telling[channel]
                    if status == "sent":
                        self.announced[channel] = self.clock()
        reason = "permit"
        try:
            if tell:
                note = meshsend.meshtastic_nodeinfo(node, self._packet_id(), identity["meshtastic"]["long_name"],
                                                    identity["meshtastic"]["short_name"], channel)
                frames.insert(0, (note, noted))
            self.feed.track(meshsend.meshtastic_id(node, packet_id), token)
            reason = self._queue(listener, profile, dbm, limit, frames)
        finally:
            if tell and reason:
                noted("failed", reason)
        return reason

    def _packet_id(self):
        from quartermaster.lora import meshsend
        with self._lock:
            packet_id = meshsend.new_packet_id(self._recent)
            self._recent.append(packet_id)
            return packet_id


def state_words(status, age):
    """What the chat says beside a message of ours: (words, whether it is a problem)."""
    if status is None:
        return "Sent", False
    state, detail, relays = status
    if state == session.QUEUED:
        return "Sending", False
    if state == session.NOT_SENT:
        return "Not sent", True
    if relays:
        return ("Repeated by %d" % relays), False
    return ("Sent" if age < QUIET_SECONDS else "No repeat heard"), False
