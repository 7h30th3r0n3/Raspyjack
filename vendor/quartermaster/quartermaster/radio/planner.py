"""Build ordinary node channel plans using estimated per-channel scan time.

These plans are the node-only fallback and the starting point for staged handoffs. The global host coordinator
uses exact shares across eligible USB adapters and verified native nodes in every channel-priority mode,
including Auto; SharedChannels applies its accepted overrides without changing Bluetooth work. Unsupported
wireless protocols keep ordinary reporting and remain independent. Country channels use the ESP-IDF 5.5
ESP32-C5 table, intersected with each node's verified capabilities and saved band choices before allocation.

A wireless node scans with the same times on each channel, but after every 0.6 s or so of scanning it goes back to
the hub's channel to hand over what it heard, which takes up to 150 ms. Its channels take it longer, so the split
counts its time as AIR_SLOWER times the time on the channels and gives it a smaller share. A node that reaches the
hub through another node waits for that node too, so it counts as AIR_RELAYED times as slow.

Nodes that scan only 2.4 GHz (ESP32-C3, C6 and S3) take the 2.4 GHz channels, so that the ESP32-C5s are free for the
many 5 GHz channels. A C5 only takes 2.4 GHz channels too when that finishes the sweep sooner. Nodes of the C5 Dual Band
Wardriver and the Piglet ("block" nodes) scan one run of their own channel list, which has no 104 and 108, so they
are given one run and never those two channels.
"""

from collections import namedtuple

ACTIVE_MIN, ACTIVE_MAX, PASSIVE = 30, 80, 110
TIMES = (ACTIVE_MIN, ACTIVE_MAX, PASSIVE)
GHZ5 = (36, 40, 44, 48, 52, 56, 60, 64, 100, 104, 108, 112, 116, 120, 124, 128, 132, 136, 140, 144,
        149, 153, 157, 161, 165, 169, 173, 177)
BUSY = (1, 6, 11)
BUSY_FROM = 3
AIR_SLOWER = 1.15
AIR_RELAYED = 1.35
BLOCK_SKIPS = (104, 108)

_CE = (13, ((36, 64), (100, 140), (149, 173)))
_RULES = {
    "01": (11, ((36, 64),)),
    "AU": (13, ((36, 64), (100, 116), (132, 144), (149, 165), (173, 173))),
    "BR": (13, ((36, 64), (100, 140), (149, 165))),
    "CA": (13, ((36, 64), (100, 144), (149, 165), (173, 177))),
    "CN": (13, ((36, 64), (149, 165))),
    "GB": (13, ((36, 64), (100, 144), (149, 165))),
    "HK": (13, ((36, 64), (100, 144), (149, 165))),
    "IN": (13, ((36, 64), (100, 140), (149, 173))),
    "JP": (13, ((36, 64), (100, 144))),
    "KR": (13, ((36, 64), (100, 140), (149, 165))),
    "MX": (13, ((36, 64), (100, 144), (149, 165))),
    "NZ": (13, ((36, 64), (100, 144), (149, 173))),
    "TW": (13, ((36, 64), (100, 144), (149, 165))),
    "US": (11, ((36, 64), (100, 144), (149, 165), (173, 177))),
}
_RULES.update(dict.fromkeys(("AT", "BE", "BG", "CH", "CY", "CZ", "DE", "DK", "EE", "ES", "FI", "FR", "GR", "HR", "HU",
                             "IE", "IS", "IT", "LI", "LT", "LU", "LV", "MT", "NL", "NO", "PL", "PT", "RO", "SE", "SI",
                             "SK"), _CE))
COUNTRIES = tuple(sorted(_RULES))

Plan = namedtuple("Plan", "version country ghz2 ghz5 active_min active_max passive ble")


def channels(country):
    """(band, channel) of every channel a node scans in the country, 2.4 GHz first. Never channel 14."""
    top, ranges = _RULES.get(country, _RULES["01"])
    ghz5 = [("5", ch) for ch in GHZ5 if any(low <= ch <= high for low, high in ranges)]
    return [("2.4", ch) for ch in range(1, top + 1)] + ghz5


def passive(band, channel):
    """The node listens without asking on DFS channels and on 12 to 14 and 169 to 177."""
    if band == "2.4":
        return channel >= 12
    return 52 <= channel <= 144 or channel >= 169


def cost(band, channel, times=TIMES):
    return times[2] if passive(band, channel) else times[1]


def bitmaps(share):
    """ESP-IDF channel bitmaps of a share. A band without channels is skipped (bit 0)."""
    ghz2 = ghz5 = 0
    for band, channel in share:
        if band == "2.4":
            ghz2 |= 1 << channel
        else:
            ghz5 |= 1 << (GHZ5.index(channel) + 1)
    return ghz2 or 1, ghz5 or 1


def share_of(plan):
    """The (band, channel) a plan scans."""
    found = [("2.4", ch) for ch in range(1, 15) if not plan.ghz2 & 1 and plan.ghz2 >> ch & 1]
    return found + [("5", ch) for i, ch in enumerate(GHZ5) if not plan.ghz5 & 1 and plan.ghz5 >> (i + 1) & 1]


def sweep_ms(share, times=TIMES):
    return sum(cost(band, ch, times) for band, ch in share)


def _items(country, count, bands=None):
    items = [item for item in channels(country) if bands is None or item[0] in bands]
    if count >= BUSY_FROM:
        items += [("2.4", ch) for ch in BUSY if ("2.4", ch) in items]
    return items


def _cut(items, count, times, weights):
    """Cut the channels, in order, into `count` runs, run k for a node `weights[k]` times as slow: the slowest run as
    quick as can be, then fewest runs that cross from one band into the other."""
    costs = [cost(band, ch, times) for band, ch in items]
    total = len(items)
    sums = [0]
    for value in costs:
        sums.append(sums[-1] + value)

    def crosses(i, j):
        return int(items[i][0] != items[j - 1][0])

    best = {(0, 0): (0, 0, None)}
    for k in range(1, count + 1):
        for j in range(k, total - (count - k) + 1):
            choice = None
            for i in range(k - 1, j):
                before = best.get((k - 1, i))
                if before is None:
                    continue
                score = (max(before[0], (sums[j] - sums[i]) * weights[k - 1]), before[1] + crosses(i, j), i)
                if choice is None or score[:2] < choice[:2]:
                    choice = score
            if choice is not None:
                best[(k, j)] = choice
    cuts, j = [], total
    for k in range(count, 0, -1):
        i = best[(k, j)][2]
        cuts.append(items[i:j])
        j = i
    return cuts[::-1]


def _spread(items, nodes, times, weight):
    """Nodes that cannot scan every band: the slowest channels first, each to the least busy node that can take it."""
    shares = {node_id: [] for node_id, _ in nodes}
    loads = dict.fromkeys(shares, 0)
    bands = {node_id: {b for b, cap in (("2.4", "wifi24"), ("5", "wifi5")) if cap in caps} for node_id, caps in nodes}
    for band, ch in sorted(items, key=lambda item: (-cost(item[0], item[1], times), item)):
        able = [node_id for node_id, _ in nodes if band in bands[node_id] and (band, ch) not in shares[node_id]]
        if able:
            node_id = min(able, key=lambda n: (loads[n], len({b for b, _ in shares[n]} | {band}), n))
            shares[node_id].append((band, ch))
            loads[node_id] += cost(band, ch, times) * weight[node_id]
    return shares


def _load(share, weight, times):
    return sweep_ms(share, times) * weight


def _cut_group(items, group, times, weight):
    if not group:
        return {}
    cuts = _cut(items, min(len(group), len(items)), times, [weight[n] for n in group]) if items else []
    return {node_id: list(cuts[i]) if i < len(cuts) else [] for i, node_id in enumerate(group)}


def _bands_split(items, nodes, times, weight, busy):
    """Nodes of 2.4 GHz only next to dual band nodes: the 2.4 GHz channels to the first, and the fewest of them to the
    dual band nodes that finishes the sweep soonest."""
    caps = dict(nodes)
    block = {n for n, c in nodes if "block" in c}
    ghz24 = [n for n, c in nodes if "wifi24" in c and "wifi5" not in c]
    dual = [n for n, c in nodes if {"wifi24", "wifi5"} <= c]
    low = [item for item in items if item[0] == "2.4"]
    high = [item for item in items if item[0] == "5"]
    skipped = [item for item in high if item[1] in BLOCK_SKIPS] if block & set(dual) else []
    high = [item for item in high if item not in skipped]
    best = None
    for k in range(len(low) + 1 if ghz24 and dual else 1):
        if not dual:
            shares = _cut_group(low, ghz24, times, weight)
        elif not ghz24:
            shares = _cut_group(low + high, dual, times, weight)
        else:
            shares = _cut_group(low[:len(low) - k], ghz24, times, weight)
            shares.update(_cut_group(low[len(low) - k:] + high, dual, times, weight))
        score = (max((_load(shares[n], weight[n], times) for n in shares), default=0), k)
        if best is None or score < best[0]:
            best = (score, shares)
    shares = best[1] if best else {}
    for node_id, _ in nodes:
        shares.setdefault(node_id, [])
    free = [n for n in dual if n not in block] + [n for n, c in nodes if "wifi5" in c and n not in dual and
                                                  n not in block]
    for item in skipped:
        if free:
            taker = min(free, key=lambda n: (_load(shares[n], weight[n], times), n))
            shares[taker].append(item)
    for item in busy:
        able = [n for n, c in nodes if "wifi24" in c and n not in block and item not in shares[n]]
        if able:
            taker = min(able, key=lambda n: (n not in ghz24, _load(shares[n], weight[n], times), n))
            shares[taker].append(item)
    for node_id, c in caps.items():
        if not ({"wifi24", "wifi5"} & c):
            shares[node_id] = []
    return shares


def _restricted_blocks(items, nodes, times, weight, busy):
    """Keep block-node runs intact when some C5s scan only 5 GHz.

    Order the nodes by band support, then find the fastest contiguous partition that each can scan. Empty runs
    let a node wait when the global band setting excludes its band. Only non-block nodes take extra channels.
    """
    able = [(n, c) for n, c in nodes if {"wifi24", "wifi5"} & c]
    ordered = sorted(able, key=lambda item: (0 if "wifi5" not in item[1] else
                                           2 if "wifi24" not in item[1] else 1, item[0]))
    bands = {n: {b for b, cap in (("2.4", "wifi24"), ("5", "wifi5")) if cap in c} for n, c in able}
    items = [item for item in items if any(item[0] in bands[n] for n, _ in able)]
    skipped = [item for item in items if item[0] == "5" and item[1] in BLOCK_SKIPS]
    items = [item for item in items if item not in skipped]
    sums = [0]
    for band, ch in items:
        sums.append(sums[-1] + cost(band, ch, times))
    best = {(0, 0): (0, 0, None)}
    for k, (node_id, _) in enumerate(ordered, 1):
        invalid = [0]
        for band, _ in items:
            invalid.append(invalid[-1] + (band not in bands[node_id]))
        for j in range(len(items) + 1):
            choice = None
            for i in range(j + 1):
                before = best.get((k - 1, i))
                if before is None or invalid[j] != invalid[i]:
                    continue
                cross = int(i < j and items[i][0] != items[j - 1][0])
                score = (max(before[0], (sums[j] - sums[i]) * weight[node_id]), before[1] + cross, i)
                if choice is None or score[:2] < choice[:2]:
                    choice = score
            if choice is not None:
                best[(k, j)] = choice
    shares = {n: [] for n, _ in nodes}
    j = len(items)
    for k in range(len(ordered), 0, -1):
        i = best[(k, j)][2]
        shares[ordered[k - 1][0]] = items[i:j]
        j = i
    free = [n for n, c in nodes if "wifi5" in c and "block" not in c]
    for item in skipped:
        if free:
            taker = min(free, key=lambda n: (_load(shares[n], weight[n], times), n))
            shares[taker].append(item)
    for item in busy:
        free = [n for n, c in nodes if "wifi24" in c and "block" not in c and item not in shares[n]]
        if free:
            taker = min(free, key=lambda n: ("5" in bands[n], _load(shares[n], weight[n], times), n))
            shares[taker].append(item)
    return shares


def split(country, nodes, times=TIMES, bands=None, slow=(), relayed=()):
    """{node id: [(band, channel)]} for nodes given as (node id, capabilities), on the bands kept (None: all). The
    nodes in `slow` are wireless nodes, those in `relayed` reach the hub through another node.

    Every channel goes to one node, except that with three nodes or more 1, 6 and 11 go to two different nodes."""
    nodes = sorted((node_id, frozenset(caps)) for node_id, caps in nodes)
    if not nodes:
        return {}
    weight = {node_id: AIR_RELAYED if node_id in relayed else AIR_SLOWER if node_id in slow else 1.0
              for node_id, _ in nodes}
    able = [(n, c) for n, c in nodes if {"wifi24", "wifi5"} & c]
    blocks = any("block" in caps for _, caps in nodes)
    mixed = blocks or \
        (any("wifi24" in c and "wifi5" not in c for _, c in able) and any({"wifi24", "wifi5"} <= c for _, c in able))
    if mixed and (blocks or all("wifi24" in c for _, c in able)):
        base = [item for item in channels(country) if bands is None or item[0] in bands]
        busy = [("2.4", ch) for ch in BUSY if ("2.4", ch) in base] if len(nodes) >= BUSY_FROM else []
        splitter = _restricted_blocks if any("wifi24" not in c for _, c in able) else _bands_split
        shares = splitter(base, nodes, times, weight, busy)
        return {node_id: sorted(share, key=lambda item: (item[0] != "2.4", item[1]))
                for node_id, share in shares.items()}
    items = _items(country, len(nodes), bands)
    if any(not {"wifi24", "wifi5"} <= caps for _, caps in nodes):
        shares = _spread(items, nodes, times, weight)
    else:
        cuts = _cut(items, min(len(nodes), len(items)), times, [weight[node_id] for node_id, _ in nodes]) \
            if items else []
        shares = {node_id: list(cuts[i]) if i < len(cuts) else [] for i, (node_id, _) in enumerate(nodes)}
        for node_id in shares:
            for item in set(shares[node_id]):
                while shares[node_id].count(item) > 1:
                    shares[node_id].remove(item)
                    others = [n for n in shares if item not in shares[n]]
                    taker = min(others, key=lambda n: (sweep_ms(shares[n], times) * weight[n], "2.4" not in
                                                       {b for b, _ in shares[n]}, n))
                    shares[taker].append(item)
    return {node_id: sorted(share, key=lambda item: (item[0] != "2.4", item[1])) for node_id, share in shares.items()}


def make(country, nodes, previous=None, version=1, times=TIMES, bands=None, slow=(), relayed=()):
    """The plan of each node, given as (node id, capabilities, Bluetooth wanted), on the bands kept (None: all). The
    nodes in `slow` are wireless nodes, those in `relayed` reach the hub through another node.

    A node whose share, times and Bluetooth are what it already has keeps its plan and version; the others get
    `version`."""
    country = country if country in _RULES else "01"
    previous = previous or {}
    shares = split(country, [(node_id, caps) for node_id, caps, _ in nodes], times, bands, slow, relayed)
    plans = {}
    for node_id, caps, ble in nodes:
        ghz2, ghz5 = bitmaps(shares[node_id])
        plan = Plan(version, country, ghz2, ghz5, times[0], times[1], times[2], bool(ble) and "ble" in caps)
        old = previous.get(node_id)
        plans[node_id] = old if old is not None and old._replace(version=version) == plan else plan
    return plans


def arguments(plan):
    """The fields of the #PLAN command."""
    return (str(plan.version), plan.country, "%04x" % plan.ghz2, "%x" % plan.ghz5, str(plan.active_min),
            str(plan.active_max), str(plan.passive), "1" if plan.ble else "0")
