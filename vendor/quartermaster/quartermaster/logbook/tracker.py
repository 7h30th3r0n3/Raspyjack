"""One record per device, with the strongest and weakest place it was heard.

The strongest sighting is the closest pass and the weakest is the farthest edge
of the device's range. The tracker also decides which sightings earn a WiGLE
row, and remembers which extremes still have to be written to the log.
"""

import bisect
import heapq
import math
import threading
import weakref

WIFI, BLE, BT = "WIFI", "BLE", "BT"
FLOOR_RSSI = -92
EDGE_ACCURACY = 25.0
_UNKNOWN = float("inf")
RECENT_CACHE_QUERIES = 8
RECENT_CACHE_ROWS = 64


def distance_m(a, b):
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371000 * math.asin(math.sqrt(min(1.0, h)))


def _accuracy(value):
    if value in ("", None):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


class Ends:
    """The strongest sighting of a device, and the weakest one that may stand for the far edge of its range.

    A weak sighting counts only from FLOOR_RSSI up and with a position good to EDGE_ACCURACY meters. One whose
    accuracy is unknown counts only while the strongest sighting's accuracy is unknown as well. Between equal
    signals the smaller accuracy wins, then the earlier sighting. Points are (rssi, ., ., time, ., accuracy).
    """

    __slots__ = ("best", "edge", "blind")

    def __init__(self):
        self.best = self.edge = self.blind = None

    @staticmethod
    def _rank(point, sign):
        accuracy = _accuracy(point[5])
        return sign * point[0], _UNKNOWN if accuracy is None else accuracy, point[3]

    def _before(self, point, other, sign):
        """Whether point ranks before other. Most sightings differ in signal, which settles it at once."""
        if other is None or point[0] != other[0]:
            return other is None or sign * point[0] < sign * other[0]
        return self._rank(point, sign) < self._rank(other, sign)

    def add(self, point):
        """Take a sighting in. Returns 1 when it is the new strongest, 2 when it is the new usable weakest, 3 for
        both, 4 when it only waits as the weakest of unknown accuracy, and 0 when it changes nothing."""
        changed = 0
        if self._before(point, self.best, -1):
            self.best, changed = point, 1
        if point[0] < FLOOR_RSSI:
            return changed
        accuracy = _accuracy(point[5])
        if accuracy is None:
            if self._before(point, self.blind, 1):
                self.blind = point
                changed |= 2 if _accuracy(self.best[5]) is None else 4
        elif accuracy <= EDGE_ACCURACY and self._before(point, self.edge, 1):
            self.edge = point
            changed |= 2
        return changed

    def usable(self, point):
        """Whether a point may stand for the far edge."""
        return point is self.edge or point is self.blind and _accuracy(self.best[5]) is None

    def chosen(self):
        """The strongest sighting, then the weakest if it is another one and may be used."""
        if self.best is None:
            return []
        blind = self.blind if _accuracy(self.best[5]) is None else None
        weak = [point for point in (self.edge, blind) if point is not None]
        edge = min(weak, key=lambda point: self._rank(point, 1)) if weak else self.best
        return [self.best] if edge is self.best else [self.best, edge]


class Device:
    __slots__ = ("kind", "mac", "name", "previous_name", "security", "capabilities", "channel", "frequency", "band", "first_seen",
                 "last_seen", "sightings", "rssi", "best", "worst", "logged_best", "logged_worst", "logged_at",
                 "logged_pos", "rows", "extra", "ignored", "order", "ends", "part", "part_index", "sent", "fresh",
                 "unlocated_best", "unlocated_worst", "local_at", "local_best", "local_worst", "__weakref__")

    def __init__(self, kind, mac, now, order=0):
        self.kind, self.mac, self.order = kind, mac, order
        self.name = self.security = self.capabilities = self.band = ""
        self.previous_name = ""            # display hint only; never an observed SSID or upload name
        self.channel = self.frequency = None
        self.first_seen = self.last_seen = now
        self.sightings = 0
        self.rssi = None
        self.best = self.worst = None      # (rssi, lat, lon, epoch, altitude, accuracy)
        self.logged_best = self.logged_worst = None
        self.logged_at = None
        self.logged_pos = None
        self.rows = 0
        self.extra = None
        self.ignored = False
        self.ends = self.part = None       # with extremes: Ends of every sighting, and of those in the open log
        self.part_index = None             # its entry in Tracker._parted; reused only within the open part
        self.sent = ()                     # the points of ends that are logged
        self.fresh = False                 # ends has changed since its chosen points were last all handed out
        self.unlocated_best = self.unlocated_worst = None
        self.local_at = self.local_best = self.local_worst = None


class Tracker:
    def __init__(self, relog_seconds=30.0, relog_meters=25.0, rssi_step=4, accuracy=None, extremes=False):
        self.extremes = extremes
        self.kept = 0                      # rows the open part of the log keeps, with extremes
        self._parted = []                  # live devices; evicted entries become weak references in place
        self._gone = {}
        self._fresh = {}                   # devices whose ends changed since take_extremes last looked
        self.relog_seconds = relog_seconds
        self.relog_meters = relog_meters
        self.rssi_step = rssi_step
        self.accuracy = accuracy or (lambda fix: None)
        self.devices = {}                  # kept in order of last sighting, oldest first
        self._recent_cache = {}            # display queries, invalidated by every sighting or removal
        self._recent_generation = 0
        self._recent_rows = {kind: [] for kind in (WIFI, BLE, BT)}
        self._recent_members = {}          # at most RECENT_CACHE_ROWS candidates per known kind
        self._recent_dirty = set()         # backwards timestamps or removal may require a refill
        self.made = 0
        self.lock = threading.Lock()
        self.counts = {WIFI: 0, BLE: 0, BT: 0}
        self._held = {}                    # devices of each kind in self.devices
        self.bands = {"2.4": 0, "5": 0, "6": 0}
        self.security = {}
        self.sightings = 0

    def observe(self, kind, mac, rssi, now, fix=None, *, time_span=False, **fields):
        """Record one sighting and return (device, is_new, reason).

        reason says why the sighting earns a log row: "new", "stronger", "weaker" or "moved".
        It is None when the sighting adds nothing, or when there is no usable fix. With extremes, there is no
        "moved", and "weaker" means weaker than any logged sighting that may stand for the far edge.
        With time_span, retain the earliest/latest timestamps when local reports arrive out of order."""
        key = (kind, mac)
        with self.lock:
            self._recent_cache.clear()
            self._recent_generation += 1
            device = self.devices.pop(key, None)
            new = device is None
            if new:
                device = Device(kind, mac, now, self.made)
                device.part = self._gone.pop(key, None)
                if device.part is not None:
                    device.part_index = len(self._parted)
                    self._parted.append(device)
                self.made += 1
                self.counts[kind] = self.counts.get(kind, 0) + 1
                self._held[kind] = self._held.get(kind, 0) + 1
                band = fields.get("band")
                if kind == WIFI and band in self.bands:
                    self.bands[band] += 1
                if kind == WIFI:
                    label = fields.get("security") or "OPEN"
                    self.security[label] = self.security.get(label, 0) + 1
            self.devices[key] = device
            if time_span:
                device.first_seen = min(device.first_seen, now)
                device.last_seen = max(device.last_seen, now)
            else:
                device.last_seen = now
            self._remember_recent(device)
            device.sightings += 1
            self.sightings += 1
            device.rssi = rssi
            for name in ("security", "capabilities", "channel", "frequency", "band", "extra"):
                value = fields.get(name)
                if value not in (None, ""):
                    setattr(device, name, value)
            if fields.get("name"):
                device.name = fields["name"]
                device.previous_name = ""
            elif not device.name:
                device.previous_name = fields.get("previous_name", "")
            if fields.get("ignored"):
                device.ignored = True
            if device.ignored or not fix or not fix.get("valid") or rssi is None:
                return device, new, None
            point = (rssi, fix["latitude"], fix["longitude"], now, fix.get("altMSL", fix.get("altHAE")),
                     self.accuracy(fix))
            reason = None
            if device.best is None:
                device.best = device.worst = point
                reason = "new"
                if self.extremes:
                    device.ends = Ends()
                    self._edge(device, point)
            else:
                if rssi > device.best[0]:
                    device.best = point
                elif rssi < device.worst[0]:
                    device.worst = point
                if self.extremes:
                    reason = self._edge(device, point)
                elif rssi - device.logged_best >= self.rssi_step:
                    reason = "stronger"
                elif device.logged_worst - rssi >= self.rssi_step:
                    reason = "weaker"
                elif (now - device.logged_at >= self.relog_seconds
                      and distance_m(device.logged_pos, point[1:3]) >= self.relog_meters):
                    reason = "moved"
            if reason:
                device.logged_at, device.logged_pos = now, point[1:3]
                self._logged(device, point)
            return device, new, reason

    def _edge(self, device, point):
        """With extremes: take a sighting into the device's ends, and say whether it moves one by rssi_step."""
        changed = device.ends.add(point)
        if not changed:
            return None
        device.fresh = True
        self._fresh[(device.kind, device.mac)] = device
        if changed & 1 and (device.logged_best is None or point[0] - device.logged_best >= self.rssi_step):
            return "stronger"
        if changed & 2 and (device.logged_worst is None or device.logged_worst - point[0] >= self.rssi_step):
            return "weaker"
        return None

    def _logged(self, device, point):
        device.logged_best = point[0] if device.logged_best is None else max(device.logged_best, point[0])
        if self.extremes:
            self._sent(device, point)
            if not device.ends.usable(point):
                return
        else:
            device.rows += 1
        device.logged_worst = point[0] if device.logged_worst is None else min(device.logged_worst, point[0])

    def _sent(self, device, point):
        part = device.part
        if part is None:
            part = device.part = Ends()
            device.part_index = len(self._parted)
            self._parted.append(device)
        before = len(part.chosen())
        part.add(point)
        self.kept += len(part.chosen()) - before
        ends = device.ends
        device.sent = tuple(p for p in device.sent + (point,) if p is ends.best or p is ends.edge or p is ends.blind)

    def _done(self, device):
        if self.extremes:
            return not device.fresh or all(point in device.sent for point in device.ends.chosen())
        return device.best[0] <= device.logged_best and device.worst[0] >= device.logged_worst

    def find(self, kind, mac):
        """The device a log row names, whose address may be written in another case."""
        return self.devices.get((kind, mac.upper())) or self.devices.get((kind, mac))

    def log_rows(self, device):
        """Rows the device has in the log, or will have once the open part is finished."""
        part = device.part
        return device.rows + (len(part.chosen()) if part is not None else 0)

    def reset_part(self):
        """The open part of the log has ended. Returns the rows it was to keep."""
        with self.lock:
            for reference in self._parted:
                device = reference() if isinstance(reference, weakref.ReferenceType) else reference
                if device is not None:
                    device.part = None
                    device.part_index = None
            kept, self._parted, self._gone, self.kept = self.kept, [], {}, 0
            return kept

    def add_rows(self, counts):
        """A part of the log is finished, and holds counts[(type, mac)] rows of each device."""
        with self.lock:
            for (kind, mac), rows in counts.items():
                device = self.find(kind, mac)
                if device is not None:
                    device.rows += rows

    def new_part(self, counts):
        """The open part of the log is finished, and holds counts[(type, mac)] rows of each device."""
        self.reset_part()
        self.add_rows(counts)

    def take_extremes(self, idle_before=None):
        """Strongest and weakest sightings that no log row carries yet.

        Each is returned once, as (device, point), and counts as logged from then on.
        With idle_before, only devices not heard since that time are considered."""
        out = []
        with self.lock:
            for device in list(self._fresh.values()) if self.extremes else self.devices.values():
                if device.ignored and self.extremes:
                    del self._fresh[(device.kind, device.mac)]
                if device.best is None or device.ignored:
                    continue
                if idle_before is not None and device.last_seen > idle_before:
                    continue
                if self.extremes:
                    for point in device.ends.chosen():
                        if point not in device.sent:
                            out.append((device, point))
                            self._logged(device, point)
                    device.fresh = False
                    del self._fresh[(device.kind, device.mac)]
                    continue
                if device.best[0] > device.logged_best:
                    out.append((device, device.best))
                    self._logged(device, device.best)
                if device.worst[0] < device.logged_worst:
                    out.append((device, device.worst))
                    self._logged(device, device.worst)
        out.sort(key=lambda item: item[1][3])
        return out

    def _invalidate_recent(self, kind):
        for row in self._recent_rows[kind]:
            self._recent_members.pop(row[1], None)
        self._recent_rows[kind] = []
        self._recent_dirty.add(kind)

    def _remember_recent(self, device):
        """Keep small live lists bounded even while unrelated observations invalidate frame caches."""
        kind = device.kind
        if kind not in self._recent_rows or kind in self._recent_dirty:
            return
        rows = self._recent_rows[kind]
        stamp = -device.last_seen
        old = self._recent_members.get(device.order)
        if old is not None:
            if old[0] == stamp:
                return
            if stamp > old[0] and self._held[kind] > len(rows):
                # Moving an indexed device backwards can expose a previously
                # excluded candidate. Refill from a snapshot on the next query.
                self._invalidate_recent(kind)
                return
            rows.remove(old)
            del self._recent_members[device.order]
        # Discovery order is unique, so tuple comparisons never reach Device.
        # Normal forward observations belong at the front without a search.
        row = (stamp, device.order, device)
        if not rows or row < rows[0]:
            rows.insert(0, row)
        elif len(rows) < RECENT_CACHE_ROWS or row < rows[-1]:
            bisect.insort(rows, row)
        else:
            return
        self._recent_members[device.order] = row
        if len(rows) > RECENT_CACHE_ROWS:
            self._recent_members.pop(rows.pop()[1], None)

    def recent(self, limit=50, kinds=None):
        """The devices heard last, newest first, and those heard in the same moment in the order they were found.

        After hours of driving there are far too many devices to walk them all for every frame."""
        found = []
        if limit <= 0:
            return found
        kinds = None if kinds is None else frozenset(kinds)
        key = (limit, kinds) if limit <= RECENT_CACHE_ROWS else None
        with self.lock:
            cached = self._recent_cache.get(key) if key is not None else None
            if cached is not None:
                return list(cached)
            generation = self._recent_generation
            selected = frozenset(self._held) if kinds is None else kinds
            indexed = key is not None and selected <= self._recent_rows.keys()
            if indexed:
                rebuild = {kind: [] for kind in selected & self._recent_dirty}
                if rebuild:
                    for device in self.devices.values():
                        if device.kind in rebuild:
                            rebuild[device.kind].append((-device.last_seen, device.order, device))
                rows = [row for kind in selected for row in self._recent_rows[kind]]
            else:
                there = len(self.devices) if kinds is None else sum(self._held.get(kind, 0) for kind in kinds)
                for device in reversed(self.devices.values()) if there else ():
                    if len(found) >= limit and device.last_seen != found[-1].last_seen:
                        break
                    if kinds is None or device.kind in kinds:
                        found.append(device)
                        if len(found) >= there:
                            break
        if indexed:
            rebuild = {kind: heapq.nsmallest(RECENT_CACHE_ROWS, candidates) for kind, candidates in rebuild.items()}
            rows.extend(row for candidates in rebuild.values() for row in candidates)
            found = [row[2] for row in heapq.nsmallest(limit, rows)]
        else:
            found.sort(key=lambda d: (-d.last_seen, d.order))
            found = found[:limit]
        if key is not None:
            with self.lock:
                # Sorting a large timestamp group must not delay observations.
                # A concurrent sighting makes this result unsafe to cache.
                if generation == self._recent_generation:
                    if indexed:
                        for kind, candidates in rebuild.items():
                            self._recent_rows[kind] = candidates
                            self._recent_members.update((row[1], row) for row in candidates)
                            self._recent_dirty.discard(kind)
                    if len(self._recent_cache) >= RECENT_CACHE_QUERIES:
                        self._recent_cache.pop(next(iter(self._recent_cache)))
                    self._recent_cache[key] = tuple(found)
        return found

    def found(self):
        """Every device, in the order it was first heard."""
        with self.lock:
            return sorted(self.devices.values(), key=lambda d: d.order)

    def forget(self, limit, idle_before):
        """On a very long drive, free memory: past `limit` devices, drop the ones unheard for longest.

        Only devices unheard since idle_before with nothing left to log go. They are returned, and one
        heard again later simply counts as new.
        """
        gone = []
        with self.lock:
            spare = len(self.devices) - limit
            if spare <= 0:
                return gone
            for key, device in self.devices.items():
                if len(gone) >= spare + limit // 5 or device.last_seen > idle_before:
                    break
                if device.best is None or device.ignored or self._done(device):
                    gone.append(key)
            keys, gone = gone, [self.devices.pop(key) for key in gone]
            if gone:
                self._recent_cache.clear()
                self._recent_generation += 1
            for device in gone:
                self._held[device.kind] -= 1
                if device.part_index is not None:
                    # Keep rotation's reset behavior for callers still holding a
                    # summary record, without retaining its full data ourselves.
                    # Reappearing addresses receive a distinct Device and index.
                    self._parted[device.part_index] = weakref.ref(device)
            for kind in {device.kind for device in gone} & self._recent_rows.keys():
                rows = self._recent_rows[kind]
                kept = [row for row in rows if (kind, row[2].mac) in self.devices]
                if len(kept) != len(rows):
                    for row in rows:
                        self._recent_members.pop(row[1], None)
                    self._recent_rows[kind] = kept
                    self._recent_members.update((row[1], row) for row in kept)
                    if self._held[kind] > len(kept):
                        self._invalidate_recent(kind)
            self._gone.update((key, device.part) for key, device in zip(keys, gone) if device.part is not None)
            for key in [key for key in self._fresh if key not in self.devices]:
                del self._fresh[key]
        return gone

    def summary(self):
        with self.lock:
            return {"wifi": self.counts.get(WIFI, 0), "ble": self.counts.get(BLE, 0) + self.counts.get(BT, 0),
                    "total": len(self.devices), "bands": dict(self.bands), "security": dict(self.security),
                    "sightings": self.sightings}
