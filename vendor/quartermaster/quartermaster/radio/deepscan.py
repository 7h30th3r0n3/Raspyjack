"""Deep scan: spare USB adapters listen in monitor mode while a wardrive or Recon runs.

All USB is an optional mode that uses every eligible USB radio up to the measured CPU limit, including the only
tri-band radio. It shares the listening channels between them and keeps the internal and connected radios managed.

Which adapter listens is decided so that no band loses its managed scans: every band of the listening adapter must
still be swept by another adapter, and 6 GHz by another 6 GHz adapter. The built-in radio, an adapter on a network
and the only 6 GHz adapter always keep scanning normally.

With All adapters listen, every USB adapter beyond the few that keep each band in managed sweeps listens, each on its
own share of the channels, as many as the frame reader can keep up with. An adapter that drops out hands its channels
to the others at once and listens again once it is back.

The listen pattern follows flock-you (11, 6 and 1 at 250 ms, downwards, as Flock cameras hop upwards every 125 ms)
and SquachWatch (the other 2.4 GHz channels by how busy they are, and a slice of the busy 5 GHz channels).
"""

import os
import queue
import threading
import time

from quartermaster.radio import channel_priority, helper_client, planner
from quartermaster.system import faults

DRIVERS = frozenset({"mt7921u", "mt7925u", "mt76x2u", "mt76x0u", "rtw88_8822bu", "rtw88_8821cu", "ath9k_htc"})
FLOCK_CHANNELS = (11, 6, 1)
FLOCK_DWELL, FILL_DWELL, FILL_BUDGET = 250, 110, 900
SLICE5_MS, LOOK5_BUSY, LOOK5_QUIET = 1500, 250, 150
SLOW_SWITCH_MS, SLOW_DWELL = 40, 150
SWITCH_MS = 30
CPU_LIMIT = 25.0
FORWARD_QUEUE = 64
LISTEN_CAP = 6
START_CAP = 3
CAPTURE_BUDGET = 18.0
OVERHEAD = 1.5
PSC6 = tuple(range(5, 234, 16))
LOOK6 = 150
POPULAR_DWELL, POPULAR_EXTRA_MS, MONITOR_CYCLE_MS = 250, 600, 12000
STAGGER = 1.5
CALM = 6
MOVED_FOR = 30.0
CALM_MOST = 48
RETRY_JOIN = 60.0
MAX_STEPS = 64
REASONS = {
    "builtin": "Built-in: always scans normally",
    "only6": "Only 6 GHz radio: scans normally",
    "no_monitor": "No monitor mode in this driver",
    "connected": "Connected to a network: left alone",
    "band": "Needed to keep its bands scanned",
    "other": "Another adapter listens",
    "chosen": "Not the adapter picked in Settings",
    "keeper": "Keeps its bands in normal scans",
    "cap": "Listen limit for this CPU reached",
    "held": "Paused to save USB power",
    "refused": "Could not listen: tried again soon",
}


def _is_alfa(adapter):
    """By the name the adapter gives itself; the label is shared by every adapter with the same chip id."""
    text = str(adapter.get("product") or adapter.get("label") or "").lower()
    return "alfa" in text or "awus036ax" in text.replace(" ", "")


def assign(adapters, nodes=(), helper=None, choice="auto"):
    """Roles for the adapters of a wardrive: {"monitor": adapter or None, "roles": {interface: "monitor" | "managed"},
    "reasons": {interface: why it is not the monitor}, "unavailable": why there is no monitor, or ""}.

    helper: the radio helper's `adapters` answer, which says which adapter is connected or carries the default route.
    nodes: the bands ("wifi24", "wifi5") of the nodes in use; they cover 2.4 and 5 GHz but never 6 GHz."""
    live = {a.get("interface"): a for a in helper or ()}
    roles = {a["interface"]: "managed" for a in adapters}
    reasons = {}
    node_bands = set()
    for band in nodes:
        node_bands.add({"wifi24": "2.4", "wifi5": "5"}.get(band, band))
    node_bands &= {"2.4", "5"}
    candidates = []
    for a in adapters:
        name = a["interface"]
        state = live.get(name, {})
        if not a.get("external"):
            reasons[name] = REASONS["builtin"]
        elif a.get("scan_choice"):
            reasons[name] = "Assigned bands use normal scans"
        elif not a.get("monitor") or a.get("driver") not in DRIVERS or state.get("monitor") is False:
            reasons[name] = REASONS["no_monitor"]
        elif state.get("connected") or state.get("default_route"):
            reasons[name] = REASONS["connected"]
        elif not _covered(a, adapters, node_bands):
            reasons[name] = REASONS["only6"] if "6" in a.get("bands", ()) and not any(
                o is not a and "6" in o.get("bands", ()) for o in adapters) else REASONS["band"]
        else:
            candidates.append(a)
    picked = None
    if choice not in (None, "", "auto"):
        picked = next((a for a in candidates if a["interface"] == choice), None)
        if picked is None:
            why = reasons.get(choice) or ("Not plugged in" if choice not in roles else REASONS["band"])
            return {"monitor": None, "roles": roles, "reasons": reasons,
                    "unavailable": "%s: %s" % (choice, why)}
    elif candidates:
        picked = sorted(candidates, key=lambda a: ("6" in a.get("bands", ()), _is_alfa(a),
                                                   adapters.index(a)))[0]
    if picked is None:
        if not any(a.get("external") for a in adapters):
            why = "Needs a USB Wi-Fi adapter with monitor mode"
        elif len([a for a in adapters if a.get("external")]) == 1:
            only = next(a for a in adapters if a.get("external"))
            why = reasons.get(only["interface"]) or "Needs a second USB adapter"
            if why == REASONS["only6"] or why == REASONS["band"]:
                why = "Needs a second USB adapter; %s keeps 6 GHz" % only.get("label", only["interface"])
        else:
            why = "No spare adapter can listen without losing a band"
        return {"monitor": None, "roles": roles, "reasons": reasons, "unavailable": why}
    roles[picked["interface"]] = "monitor"
    for a in candidates:
        if a is not picked:
            reasons[a["interface"]] = REASONS["other"]
    return {"monitor": picked, "roles": roles, "reasons": reasons, "unavailable": ""}


def _covered(adapter, adapters, node_bands):
    others = [o for o in adapters if o is not adapter and o.get("bands")]
    for band in adapter.get("bands", ()):
        managed = any(band in o.get("bands", ()) for o in others)
        if band == "6":
            if not managed:
                return False
        elif not managed and band not in node_bands:
            return False
    return True


def keeps_six(adapters, roles):
    """Whether some managed adapter still sweeps 6 GHz, when any adapter can."""
    if not any("6" in a.get("bands", ()) for a in adapters):
        return True
    return any("6" in a.get("bands", ()) and roles.get(a["interface"]) == "managed" for a in adapters)


def _can_listen(adapter, state, any_driver=False):
    return bool((not adapter.get("scan_choice") or any_driver) and not adapter.get("scan_error") and
                adapter.get("external") and adapter.get("monitor") and
                (any_driver or adapter.get("driver") in DRIVERS) and
                state.get("monitor") is not False)


def all_listen(cfg, adapters, helper=None):
    """Whether automatic balancing applies. All USB stays ready with zero radios so hotplug can start listening.
    The older Auto policy needs at least two eligible USB radios."""
    if not cfg.get("deep_scan") or cfg.get("deep_scan_all", "auto") not in ("auto", "usb"):
        return False
    if cfg.get("deep_scan_adapter", "auto") not in (None, "", "auto"):
        return False
    # Stay ready even with no USB radios at startup, so the first hotplug can join.
    if cfg.get("deep_scan_all") == "usb":
        return True
    live = {a.get("interface"): a for a in helper or ()}
    return sum(1 for a in adapters if _can_listen(a, live.get(a["interface"], {}))) >= 2


def assign_all(adapters, helper=None, cap=LISTEN_CAP, held=(), listening=(), stay=(), usb=False):
    """Roles with All adapters listen: the fewest USB adapters that keep every band any adapter has in managed
    sweeps (6 GHz by a 6 GHz radio), and up to `cap` of the others listening. The built-in radio, an adapter on a
    network, one without monitor mode and the adapters in `held` or `stay` stay managed. The adapters in `held` are
    paused and sweep nothing, so their bands must be kept by others; those in `stay` sweep as usual. Adapters already
    in `listening` keep listening rather than trade places with an equal one.

    With usb=True, kernel monitor capability is sufficient and no managed keeper is reserved.
    {"monitor": first listener or None, "monitors": [...], "roles", "reasons", "unavailable"}."""
    live = {a.get("interface"): a for a in helper or ()}
    listening = set(listening)
    roles = {a["interface"]: "managed" for a in adapters}
    reasons, candidates = {}, []
    for a in adapters:
        name, state = a["interface"], live.get(a["interface"], {})
        if not a.get("external"):
            reasons[name] = REASONS["builtin"]
        elif a.get("scan_choice") and not usb:
            reasons[name] = "Assigned bands use normal scans"
        elif a.get("debug_error"):
            reasons[name] = a["debug_error"]
        elif not _can_listen(a, state, any_driver=usb):
            reasons[name] = REASONS["no_monitor"]
        elif state.get("connected") or state.get("default_route"):
            reasons[name] = REASONS["connected"]
        elif name in held:
            reasons[name] = REASONS["held"]
        elif name in stay:
            reasons[name] = REASONS["refused"]
        else:
            candidates.append(a)
    need, have = set(), set()
    for a in adapters:
        need.update(a.get("bands") or ())
        if a not in candidates and a["interface"] not in held:
            have.update(a.get("bands") or ())
    pool = list(candidates)
    while not usb and need - have and pool:
        missing = need - have
        best = sorted(pool, key=lambda a: (-len(missing & set(a.get("bands") or ())), a["interface"] in listening,
                                           "6" not in (a.get("bands") or ()), not _is_alfa(a),
                                           -len(a.get("bands") or ()), adapters.index(a)))[0]
        if not missing & set(best.get("bands") or ()):
            break
        pool.remove(best)
        have.update(best.get("bands") or ())
        reasons[best["interface"]] = REASONS["keeper"]
    pool.sort(key=lambda a: (a["interface"] not in listening, "6" in (a.get("bands") or ()), _is_alfa(a),
                             adapters.index(a)))
    chosen, over = pool[:max(0, cap)], pool[max(0, cap):]
    for a in over:
        reasons[a["interface"]] = REASONS["cap"]
    for a in chosen:
        roles[a["interface"]] = "monitor"
    if not chosen:
        single = assign(adapters, (), helper)
        why = single["unavailable"] or "No spare adapter can listen without losing a band"
        return {"monitor": None, "monitors": [], "roles": roles, "reasons": reasons, "unavailable": why}
    return {"monitor": chosen[0], "monitors": chosen, "roles": roles, "reasons": reasons, "unavailable": ""}


def listen_cap(stats, listeners):
    """How many adapters may listen, from what the frame reader measured: its Python cost per frame and the frames a
    second of each listener, with the helper's relay on top, kept within CAPTURE_BUDGET of one core. None before
    there is a measurement."""
    parse_us, fps = stats.get("parse_us"), stats.get("frames_per_s")
    if not listeners or not isinstance(parse_us, (int, float)) or not isinstance(fps, (int, float)) or fps <= 0:
        return None
    each = fps / listeners * parse_us * OVERHEAD / 1e4
    if each <= 0:
        return LISTEN_CAP
    return max(1, min(LISTEN_CAP, int(CAPTURE_BUDGET // each)))


def freq_of(band, channel):
    if band == "6":
        return 5935 if channel == 2 else 5950 + 5 * channel
    return (2484 if channel == 14 else 2407 + 5 * channel) if band == "2.4" else 5000 + 5 * channel


def band_channel(freq):
    freq = int(freq)
    if freq < 3000:
        return "2.4", (14 if freq == 2484 else (freq - 2407) // 5)
    if freq > 5925:
        return "6", (2 if freq == 5935 else (freq - 5950) // 5)
    return "5", (freq - 5000) // 5


class HopPlan:
    """The monitor's listen pattern, rebuilt each cycle from how busy each channel was."""

    def __init__(self, country="US", mode="balanced", allowed=None):
        self.mode, self.country = mode, country
        found = planner.channels(country)
        allowed = set(allowed) if allowed else None
        ok = lambda band, ch: allowed is None or freq_of(band, ch) in allowed
        self.ghz2 = [ch for band, ch in found if band == "2.4" and ok(band, ch)]
        self.ghz5 = [ch for band, ch in found if band == "5" and ok(band, ch)]
        self.flock = [ch for ch in FLOCK_CHANNELS if ch in self.ghz2]
        self.fill = [ch for ch in self.ghz2 if ch not in self.flock]
        self.min_dwell = FILL_DWELL
        self.rates2, self.rates5, self.rates6 = {}, {}, {}
        self.quiet_next = 0

    def slower(self):
        self.min_dwell = max(self.min_dwell, SLOW_DWELL)

    def heard(self, per_freq):
        """Frames a second per frequency in the last stretch, folded in as SquachWatch does (3/4 old, 1/4 new). A
        channel missing from the stretch was silent, so it cools down too."""
        fresh = {}
        for freq, rate in per_freq.items():
            fresh[band_channel(freq)] = rate
        for band, table in (("2.4", self.rates2), ("5", self.rates5), ("6", self.rates6)):
            for ch in set(table) | {c for b, c in fresh if b == band}:
                table[ch] = (table.get(ch, 0.0) * 3 + fresh.get((band, ch), 0.0)) / 4
                if band != "2.4" and table[ch] < 0.25:
                    table[ch] = 0.0

    def _fill(self, dwell=None):
        if dwell is not None:
            return [(freq_of("2.4", ch), max(dwell, self.min_dwell)) for ch in self.fill]
        top = max([self.rates2.get(ch, 0.0) for ch in self.fill] or [0.0])
        shares = {ch: 2 if not top else (4 if self.rates2.get(ch, 0.0) * 4 >= top else
                                         2 if self.rates2.get(ch, 0.0) else 1) for ch in self.fill}
        total = sum(shares.values()) or 1
        return [(freq_of("2.4", ch), max(self.min_dwell, FILL_BUDGET * shares[ch] // total)) for ch in self.fill]

    def _slice5(self):
        out, budget = [], SLICE5_MS
        busy = sorted((ch for ch in self.ghz5 if self.rates5.get(ch)), key=lambda ch: -self.rates5[ch])
        for ch in busy:
            if budget < LOOK5_BUSY:
                break
            out.append((freq_of("5", ch), LOOK5_BUSY))
            budget -= LOOK5_BUSY
        quiet = [ch for ch in self.ghz5 if not self.rates5.get(ch)]
        taken = 0
        while quiet and taken < 2 and budget >= LOOK5_QUIET:
            ch = quiet[self.quiet_next % len(quiet)]
            self.quiet_next += 1
            out.append((freq_of("5", ch), max(LOOK5_QUIET, self.min_dwell)))
            budget -= LOOK5_QUIET
            taken += 1
        return out

    def build(self):
        """[(MHz, dwell ms)] for the helper's hop_plan."""
        flock = [(freq_of("2.4", ch), FLOCK_DWELL) for ch in self.flock]
        if self.mode == "flock":
            return flock * 4 + self._fill(FILL_DWELL)
        return flock + self._fill() + self._slice5()

    @staticmethod
    def cycle_seconds(plan):
        """How long the helper takes for one round of the plan: the dwells plus each channel change."""
        return sum(dwell + SWITCH_MS for _, dwell in plan) / 1000.0


class SplitPlan(HopPlan):
    """The listen patterns of several monitor adapters at once: each channel goes to one of them, so together they
    cover every channel they can tune. One adapter takes the Flock channels 11, 6 and 1; the other channels go to the
    adapter with the least to do, the busiest and slowest first. The 6 GHz preferred scanning channels go to 6 GHz
    adapters only when `six` says a 6 GHz radio still sweeps normally.

    radios: [(vif, bands, allowed MHz or None)]."""

    def __init__(self, country="US", mode="balanced", radios=(), six=False):
        super().__init__(country, mode)
        self.radios = [(vif, tuple(bands or ()), set(allowed) if allowed else None) for vif, bands, allowed in radios]
        self.six = six

    @classmethod
    def taking(cls, plan, radios, six):
        """A split plan that keeps what an earlier plan learned about how busy each channel is."""
        split = cls(plan.country, plan.mode, radios, six)
        split.rates2, split.rates5, split.rates6 = plan.rates2, plan.rates5, plan.rates6
        split.min_dwell, split.quiet_next = plan.min_dwell, plan.quiet_next
        return split

    @staticmethod
    def _can(radio, band, ch):
        _, bands, allowed = radio
        return band in bands and (allowed is None or freq_of(band, ch) in allowed)

    def _items(self):
        items = [(f, d) for f, d in self._fill()]
        for ch in self.ghz5:
            items.append((freq_of("5", ch), LOOK5_BUSY if self.rates5.get(ch) else max(LOOK5_QUIET, self.min_dwell)))
        if self.six:
            for ch in PSC6:
                items.append((freq_of("6", ch), LOOK6 if self.rates6.get(ch) else max(LOOK5_QUIET, self.min_dwell)))
        return items

    def build_all(self):
        """{vif: [(MHz, dwell ms)]}, each channel on one adapter only."""
        out = {vif: [] for vif, _, _ in self.radios}
        load = dict.fromkeys(out, 0)
        if not self.radios:
            return out
        order = {vif: i for i, (vif, _, _) in enumerate(self.radios)}
        flock = [r for r in self.radios if self.flock and all(self._can(r, "2.4", ch) for ch in self.flock)]
        items = self._items()
        if flock:
            keeper = min(flock, key=lambda r: (len(r[1]), order[r[0]]))
            steps = [(freq_of("2.4", ch), FLOCK_DWELL) for ch in self.flock]
            out[keeper[0]] = steps * (4 if self.mode == "flock" else 1)
            load[keeper[0]] = sum(d + SWITCH_MS for _, d in out[keeper[0]])
        else:
            items += [(freq_of("2.4", ch), FLOCK_DWELL) for ch in self.flock]
        for freq, dwell in sorted(items, key=lambda item: (-item[1], item[0])):
            band, ch = band_channel(freq)
            able = [r for r in self.radios if self._can(r, band, ch) and len(out[r[0]]) < MAX_STEPS]
            if not able:
                continue
            vif = min(able, key=lambda r: (load[r[0]], len(r[1]), order[r[0]]))[0]
            out[vif].append((freq, dwell))
            load[vif] += dwell + SWITCH_MS
        flock_freqs = {freq_of("2.4", ch) for ch in self.flock}
        for vif, steps in out.items():
            head = [s for s in steps if s[0] in flock_freqs and s[1] == FLOCK_DWELL]
            rest = sorted((s for s in steps if s not in head), key=lambda s: s[0])
            out[vif] = (head + rest)[:MAX_STEPS]
        return out


class FullBandPlan(HopPlan):
    """Share every enabled Wi-Fi frequency across USB listeners, with bounded plans and fair overflow.

    Frequencies come from the helper's kernel report. A missing report schedules nothing. Each round gives
    previously omitted frequencies priority, so one radio's 64-step limit never permanently removes a channel.
    Scarce frequencies go first when ages match, leaving flexible radios available for the remaining work.
    """

    def __init__(self, country="US", radios=(), *, independent=False):
        super().__init__(country, "balanced")
        self.radios = [(vif, tuple(bands or ()), set(allowed or ())) for vif, bands, allowed in radios]
        self.visited = {}
        self.round = 0
        self.independent = independent
        self.visited_by_radio = {}

    def build_all(self, preferred=(), weighted_radios=()):
        if self.independent:
            # A diagnostic sweep lets each antenna visit its whole list, rather than sharing that list.
            out, kept = {}, {}
            for radio in self.radios:
                vif = radio[0]
                one = FullBandPlan(self.country, [radio])
                one.round, one.min_dwell = self.round, self.min_dwell
                one.visited = dict(self.visited_by_radio.get(vif, {}))
                out.update(one.build_all())
                kept[vif] = one.visited
            self.visited_by_radio = kept
            self.round += 1
            return out
        out = {vif: [] for vif, _, _ in self.radios}
        load = dict.fromkeys(out, 0)
        able = {}
        for vif, bands, allowed in self.radios:
            for freq in allowed:
                if not (2412 <= freq <= 2484 or 4900 <= freq < 5925 or 5925 <= freq <= 7125):
                    continue
                if band_channel(freq)[0] in bands:
                    able.setdefault(freq, []).append(vif)
        self.visited = {freq: age for freq, age in self.visited.items() if freq in able}
        # Rotate equal-capability assignments so both antennas hear each channel on successive rounds.
        order = {vif: (i - self.round) % len(self.radios) for i, (vif, _, _) in enumerate(self.radios)}
        for freq in sorted(able, key=lambda f: (self.visited.get(f, -1), len(able[f]), f)):
            choices = [vif for vif in able[freq] if len(out[vif]) < MAX_STEPS]
            if not choices:
                continue
            vif = min(choices, key=lambda v: (load[v], order[v]))
            dwell = max(LOOK6, self.min_dwell)
            out[vif].append((freq, dwell))
            load[vif] += dwell + SWITCH_MS
            self.visited[freq] = self.round
        self.round += 1
        preferred, weighted_radios = set(preferred), set(weighted_radios)
        for vif, steps in out.items():
            if vif not in weighted_radios:
                continue
            extra = min(POPULAR_EXTRA_MS, max(0, MONITOR_CYCLE_MS - sum(d + SWITCH_MS for _, d in steps)))
            candidates = [index for index, (freq, dwell) in enumerate(steps)
                          if freq in preferred and dwell < POPULAR_DWELL]
            if not candidates:
                continue
            offset = (self.round - 1) % len(candidates)
            for index in candidates[offset:] + candidates[:offset]:
                freq, dwell = steps[index]
                added = min(extra, POPULAR_DWELL - dwell)
                steps[index] = freq, dwell + added
                extra -= added
        return out


def wanted(cfg):
    return helper_client.wanted(cfg)


def _node_bands(nodes):
    return {{"wifi24": "2.4", "wifi5": "5"}.get(n, n) for n in nodes} & {"2.4", "5"}


def _process_cpu(pid, proc="/proc"):
    """Seconds of CPU a process has used, or 0 when it cannot be read."""
    if not pid:
        return 0.0
    try:
        with open(os.path.join(proc, str(pid), "stat"), encoding="ascii", errors="replace") as handle:
            fields = handle.read().rsplit(")", 1)[1].split()
        return (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK")
    except (OSError, IndexError, ValueError):
        return 0.0


class DeepScan:
    """The radio helper session of one wardrive or Recon: the monitors, direct scans and tuning, all put back at stop.

    Nothing here runs unless one of the three settings is on."""

    def __init__(self, cfg, connect=helper_client.connect, process=None, clock=time.monotonic):
        self.debug = cfg.get("deep_scan") == "debug"
        self.debug_report = None
        self.debug_report_at = 0.0
        self.cfg = dict(cfg, deep_scan=True, deep_scan_all="usb", deep_scan_adapter="auto") if self.debug else cfg
        cfg = self.cfg
        self._connect = connect
        self._process = process
        self.clock = clock
        self.client = None
        self.state, self.detail = "off", ""
        self.roles = {"monitor": None, "monitors": [], "roles": {}, "reasons": {}, "unavailable": ""}
        self.listeners = {}
        self.steps = {}
        self.all_mode = False
        self.usb_mode = cfg.get("deep_scan_all") == "usb" and cfg.get("deep_scan_adapter", "auto") in (None, "", "auto")
        self.cap = START_CAP
        self.ceiling = LISTEN_CAP
        self._calm, self._calm_need = 0, CALM
        self.paused = set()
        self.held = set()
        self.joining = {}
        self._moved = {}
        self.refused = {}
        self.dropped = self.joined = 0
        self.timers = True
        self.tuned = []
        self.tuning = {}
        self.tuning_owner = None
        self.eased = set()
        self.stats = {}
        self.counts = {"flock": 0, "deauth": 0, "networks": 0}
        self.error = ""
        self.level = 0
        self.plan = None
        self.sinks = {}
        self.helper_adapters = []
        self._asked = set()
        self._adapter_ids = {}
        self.node_bands = set()
        self._plan_at, self._cycle = 0.0, 3.0
        self._inbox = self._outbox = self._worker = None
        self._feeder = None
        self._forward = queue.Queue(maxsize=FORWARD_QUEUE)
        self.forward_dropped = 0
        self._stop = threading.Event()
        self._lock = threading.RLock()
        self._threads = []
        self._cpu = {}
        self._cpu_at = None
        self._helper_pid = None
        self._last_adapters = []
        self.coverage = []
        self._metrics_at = None
        self._coverage_at = None
        self._metrics_supported = True
        self._channel_history = None
        self._dwell_listener = None
        self._dwell_slow = set()

    def configure_channel_history(self, logs, *, active=lambda path: False):
        """Prepare optional history without reading logs on an activity or scan callback."""
        if (self._channel_history is None and not self._stop.is_set() and self.cfg.get("deep_scan") and
                self.usb_mode and not self.debug and self.cfg.get("wifi_channel_priority") in ("popular", "coordinated")):
            self._channel_history = channel_priority.History(logs, active=active)

    def _monitor_preferences(self):
        if self._channel_history is None or self._stop.is_set():
            return (), ()
        self._channel_history.start()
        profile = self._channel_history.snapshot()
        if profile is None:
            return (), ()
        permitted = {freq for entry in self.listeners.values() for freq in entry["freqs"] or ()}
        learned = {freq for freq, score in profile.scores if score > 0}
        preferred = tuple(freq for freq in profile.preferred(permitted) if freq in learned)
        candidates = set(self.listeners) - self._dwell_slow
        if self.cfg.get("wifi_channel_priority") == "coordinated":
            if len(self.listeners) < 2 or not candidates:
                return (), ()
            if self._dwell_listener not in candidates:
                self._dwell_listener = min(candidates)
            candidates = {self._dwell_listener}
        return preferred, candidates

    @property
    def vif(self):
        return next(iter(self.listeners), None)

    @property
    def monitor(self):
        for vif, entry in list(self.listeners.items()):
            return dict(entry["adapter"], interface=vif, role="monitor", original=entry["original"])
        return None

    def open(self):
        if self.tuning_owner is not None:
            # The individual managed scan leases own their helper sessions.
            # Opening an idle legacy session consumes capacity and creates an
            # unnecessary second lifetime for the same saved preference.
            return False
        if not wanted(self.cfg):
            return False
        self.client, self.state, self.detail = self._connect()
        if self.client is not None and hasattr(self.client, "peer_pid"):
            self._helper_pid = self.client.peer_pid()
        return self.client is not None

    def plan_roles(self, adapters, nodes=()):
        """The adapters that keep scanning normally. The monitors, if any, are left out of them."""
        if self.client is None or not self.cfg.get("deep_scan"):
            return list(adapters)
        try:
            helper = self.client.request("adapters")["adapters"]
        except helper_client.HelperError as exc:
            self.error = str(exc)[:80]
            return list(adapters)
        self.helper_adapters = helper
        self._adapter_ids = {a["interface"]: self._adapter_id(a) for a in adapters}
        self.node_bands = _node_bands(nodes)
        planned = self._debug_adapters(adapters)
        self._last_adapters = list(planned)
        self.all_mode = all_listen(self.cfg, planned, helper)
        if self.all_mode:
            self.roles = assign_all(planned, helper, self.cap, usb=self.usb_mode)
        else:
            self.roles = assign(planned, nodes, helper, self.cfg.get("deep_scan_adapter", "auto"))
            self.roles["monitors"] = [self.roles["monitor"]] if self.roles["monitor"] is not None else []
        if not self.roles["monitors"] or (not self.usb_mode and not keeps_six(adapters, self.roles["roles"])):
            self.roles.update(monitor=None, monitors=[])
            if self.debug:
                self.roles["unavailable"] = "No eligible USB monitors. Check Hardware and Wi-Fi adapters."
            return list(adapters)
        listening = {a["interface"] for a in self.roles["monitors"]}
        return [a for a in adapters if a["interface"] not in listening]

    def _debug_adapters(self, adapters):
        """Override band limits only for disconnected USB monitors with a fresh kernel capability report."""
        if not self.debug:
            return adapters
        live = {a.get("interface"): a for a in self.helper_adapters}
        out = []
        for adapter in adapters:
            state = live.get(adapter["interface"], {})
            if not (adapter.get("external") and adapter.get("monitor")) or state.get("monitor") is False or \
                    state.get("connected") or state.get("default_route"):
                out.append(adapter)
                continue
            frequencies = [f for f in state.get("freqs") or () if type(f) is int and
                           (2412 <= f <= 2484 or 4900 <= f <= 7125)]
            if state.get("monitor") is not True or not frequencies:
                out.append(dict(adapter, debug_error="No enabled monitor channels reported for USB debug"))
                continue
            selected = {band_channel(f)[0] for f in frequencies}
            monitored = {k: v for k, v in adapter.items() if k not in
                         ("scan_choice", "scan_bands", "scan_freqs", "scan_error", "scan_helper_error")}
            monitored.update(bands=[b for b in ("2.4", "5", "6") if b in selected], monitor_debug=True)
            out.append(monitored)
        return out

    def managed(self, adapters):
        """The adapters that scan normally now: not listening, not about to listen and not paused."""
        busy = {e["original"] for e in self.listeners.values()} | set(self.listeners) | set(self.joining) | \
            self.paused
        return [a for a in adapters if a["interface"] not in busy and a.get("type") != "803"]

    def start(self, wifi_sink, frame_sink=None, deauth_sink=None, clash_sink=None):
        """Put the chosen adapters in monitor mode and start listening. False when none could, and then they must go
        back to managed scans; `managed` says which adapters scan normally either way."""
        monitors = list(self.roles.get("monitors") or ())
        if not monitors and self.roles.get("monitor") is not None:
            monitors = [self.roles["monitor"]]
        self.sinks = {"networks": wifi_sink, "frame": frame_sink, "deauth": deauth_sink, "clash": clash_sink}
        if self.client is None or not monitors:
            return False
        failed = None
        with self._lock:
            for adapter in monitors:
                try:
                    vif = self.client.request("monitor_start", iface=adapter["interface"])["vif"]
                except (helper_client.HelperError, OSError) as exc:
                    failed = exc
                    self.refused[adapter["interface"]] = self.clock() + RETRY_JOIN
                    continue
                self._add(vif, adapter)
            try:
                if not self.listeners:
                    raise helper_client.HelperError(str(failed))
                for vif in self._send_plan():
                    self._drop(vif, "", replan=False)
                if not self.listeners:
                    raise helper_client.HelperError(self.error or "hop plan refused")
                self._start_worker()
                self.client.frames = self._receive
                for vif in list(self.listeners):
                    try:
                        self._capture(vif)
                    except (helper_client.HelperError, OSError) as exc:
                        failed = exc
                        self._drop(vif, "", replan=False)
                if not self.listeners:
                    raise helper_client.HelperError(str(failed))
            except (helper_client.HelperError, OSError) as exc:
                self.error = "Monitor failed: %s. Scanning normally." % str(exc)[:60]
                self._stop_monitor()
                self.roles = dict(self.roles, monitor=None, monitors=[])
                return False
            if len(self.listeners) < len(monitors):
                self._replan()
        dispatch = threading.Thread(target=self._dispatch, daemon=True, name="deepscan")
        self._threads.append(dispatch)
        dispatch.start()
        self._total_cpu(0.0)
        return True

    def _add(self, vif, adapter):
        freqs = next((h.get("freqs") for h in self.helper_adapters
                      if h.get("interface") == adapter["interface"]), None)
        if adapter.get("scan_choice"):
            # Explicit assignments never broaden when a helper report is missing or stale.
            selected = set(adapter.get("scan_bands") or ())
            requested = adapter.get("scan_freqs")
            freqs = [f for f in freqs or () if band_channel(f)[0] in selected and
                     (requested is None or f in requested)]
        self.listeners[vif] = {"adapter": adapter, "original": adapter["interface"], "freqs": freqs}
        self._make_plan()

    def _six_kept(self):
        """Whether a 6 GHz radio still sweeps normally, so the monitors may also listen on 6 GHz."""
        busy = {e["original"] for e in self.listeners.values()} | set(self.joining) | self.paused | self.held
        managed = [a for a in self._last_adapters if a["interface"] not in busy]
        return any("6" in (a.get("bands") or ()) for a in managed)

    def _make_plan(self):
        """The plan for the monitors there are now, keeping what the last plan learned."""
        old = self.plan
        country, mode = self.cfg.get("country", "US"), self.cfg.get("deep_scan_plan", "balanced")
        if not self.listeners:
            self.plan = None
            return
        if self.usb_mode:
            radios = [(vif, e["adapter"].get("bands") or (), e["freqs"]) for vif, e in self.listeners.items()]
            plan = FullBandPlan(country, radios, independent=self.debug)
            if isinstance(old, FullBandPlan):
                plan.visited, plan.round = dict(old.visited), old.round
                plan.visited_by_radio = {vif: dict(visits) for vif, visits in old.visited_by_radio.items()}
        elif len(self.listeners) == 1:
            plan = HopPlan(country, mode, self.listeners[self.vif]["freqs"])
        else:
            radios = [(vif, e["adapter"].get("bands") or (), e["freqs"]) for vif, e in self.listeners.items()]
            plan = SplitPlan(country, mode, radios, self.usb_mode or self._six_kept())
        if old is not None:
            plan.rates2, plan.rates5, plan.rates6 = old.rates2, old.rates5, old.rates6
            plan.min_dwell, plan.quiet_next = old.min_dwell, old.quiet_next
            if not self.usb_mode:
                plan.mode = old.mode
        self.plan = plan

    def _send_plan(self):
        """Each monitor's steps to the helper. Returns the monitors whose plan was refused."""
        if self.plan is None:
            return []
        if isinstance(self.plan, FullBandPlan):
            preferred, weighted = self._monitor_preferences()
            plans = self.plan.build_all(preferred, weighted)
        elif isinstance(self.plan, SplitPlan):
            plans = self.plan.build_all()
        else:
            plans = {self.vif: self.plan.build()}
        failed, cycles = [], []
        for vif, built in plans.items():
            steps = [[freq, 20, dwell] for freq, dwell in built][:MAX_STEPS]
            if not steps:
                if isinstance(self.plan, FullBandPlan):
                    self.error = "No enabled listening channels. Scanning normally."
                    failed.append(vif)
                continue
            try:
                reply = self.client.request("hop_plan", vif=vif, plan=steps)
            except helper_client.HelperError as exc:
                self.error = str(exc)[:80]
                failed.append(vif)
                continue
            self.steps[vif] = steps
            measured = reply.get("cycle_ms") if isinstance(reply, dict) else None
            if isinstance(measured, (int, float)) and measured > MONITOR_CYCLE_MS:
                self._dwell_slow.add(vif)
            cycles.append(max(HopPlan.cycle_seconds([(f, d) for f, _, d in steps]),
                              measured / 1000.0 if isinstance(measured, (int, float)) else 0.0))
        self._plan_at = time.monotonic()
        if cycles:
            self._cycle = max(cycles)
        return failed

    def _capture(self, vif):
        if self.level >= 1:
            self.client.request("capture", vif=vif, mgmt_only=True)
        else:
            self.client.request("capture", vif=vif)

    def _start_worker(self):
        if self._worker is not None:
            return
        if self._process is not None:
            self._inbox, self._outbox, self._worker = self._process(self.vif, self.cfg.get("rssi_step", 4))
        else:
            from quartermaster.radio import monitor
            import multiprocessing
            context = multiprocessing.get_context("spawn")
            reader, self._inbox = context.Pipe(duplex=False)
            self._outbox, writer = context.Pipe(duplex=False)
            self._worker = context.Process(target=monitor.run, args=(reader, writer, self.vif, self.cfg.get("rssi_step", 4)),
                                           daemon=True, name="deepscan-worker")
            self._worker.start()
            reader.close()
            writer.close()
        # The feeder owns every write, including shutdown. Start it even if capture later fails, so a worker
        # created during an unsuccessful start can still exit normally.
        feeder = self._feeder = threading.Thread(target=self._pump, daemon=True, name="deepscan-feed")
        self._threads.append(feeder)
        feeder.start()

    def _receive(self, body):
        try:
            self._forward.put_nowait(bytes(body))
        except queue.Full:
            self.forward_dropped += 1

    def _pump(self):
        try:
            while True:
                body = b""
                if not self._stop.is_set():
                    try:
                        body = self._forward.get(timeout=0.5)
                    except queue.Empty:
                        continue
                    if self._stop.is_set():
                        body = b""
                try:
                    self._inbox.send_bytes(body)
                except (OSError, ValueError):
                    return
                if not body:
                    return
                self._cpu["pump"] = time.thread_time()
        finally:
            # Closing a Connection from another thread can invalidate its handle between partial writes.
            # The writer owns closure too, including when terminating the child releases a blocked send.
            if hasattr(self._inbox, "close"):
                self._inbox.close()

    def _dispatch(self):
        while not self._stop.is_set():
            try:
                if not self._outbox.poll(0.5):
                    self._upkeep()
                    continue
                kind, payload = self._outbox.recv()
            except (EOFError, OSError, ValueError):
                if not self._stop.is_set():
                    self.error = "Deep scan reader stopped. Scanning normally."
                return
            try:
                self._handle(kind, payload)
            except Exception:
                faults.note("Deep scan")
            self._upkeep()
            self._cpu["dispatch"] = time.thread_time()

    def _handle(self, kind, payload):
        if kind == "stats":
            payload = dict(payload, worker_cpu=payload.get("cpu"), cpu=self._total_cpu(payload.get("cpu")))
            self.stats = payload
            released = self._limit(payload) if self.all_mode else False
            self._degrade(payload, released)
            if self.plan is not None:
                self.plan.heard(payload.get("channels", {}))
            return
        if kind == "frame" and payload.get("rule") not in ("drone", "client", "pwnagotchi"):
            self.counts["flock"] += 1
        elif kind == "deauth":
            self.counts["deauth"] += 1
        elif kind == "networks":
            self.counts["networks"] += len(payload)
        sink = self.sinks.get(kind)
        if sink is None:
            return
        if kind == "networks":
            sink(payload, self.monitor)
        else:
            sink(payload)

    def _limit(self, found):
        """With All adapters listen: as many monitors as the measured cost per frame allows, and never more than the
        whole CPU cost allowed last time it ran high. True when one was let go."""
        cap = listen_cap(found, len(self.listeners))
        if cap is None:
            return False
        self.cap = min(cap, self.ceiling)
        if len(self.listeners) <= max(1, self.cap) or not self._lock.acquire(blocking=False):
            return False
        try:
            while len(self.listeners) > max(1, self.cap):
                self._release_last("Busy CPU: %s scans normally again" % self._last_name())
        finally:
            self._lock.release()
        return True

    def _settle(self, cpu):
        """After the whole CPU cost ran high, one more adapter may listen only once it has stayed low long enough,
        and low enough to take one more; each time it runs high again, it waits twice as long."""
        count = len(self.listeners)
        if self.ceiling >= LISTEN_CAP or not count or cpu * (count + 1) / count > CPU_LIMIT * 0.8:
            self._calm = 0
            return
        self._calm += 1
        if self._calm >= self._calm_need and self.ceiling <= count:
            self.ceiling += 1
            self._calm = 0

    def _last_name(self):
        vif = next(reversed(self.listeners), None)
        return self.listeners[vif]["original"] if vif is not None else ""

    def _total_cpu(self, worker):
        """The share of one core Deep scan costs: the frame reader, the helper, and its threads in this process."""
        now = time.monotonic()
        spent = sum(self._cpu.values()) + getattr(self.client, "cpu", 0.0) + _process_cpu(self._helper_pid)
        last, self._cpu_at = self._cpu_at, (now, spent)
        if last is None or now <= last[0]:
            return worker
        return round((worker or 0.0) + 100.0 * max(0.0, spent - last[1]) / (now - last[0]), 1)

    def _helper_gone(self):
        closed = getattr(self.client, "closed", None)
        return isinstance(closed, threading.Event) and closed.is_set()

    def _upkeep(self):
        self._measure()
        if self.listeners and self._helper_gone():
            self.release("The radio helper stopped. Scanning normally.")
            return
        if self.plan is None or self.client is None or not self.listeners or self.plan.mode != "balanced":
            return
        if time.monotonic() - self._plan_at >= max(3.0, self._cycle):
            if not self._lock.acquire(blocking=False):
                return
            try:
                for vif in self._send_plan():
                    if len(self.listeners) > 1:
                        self._drop(vif, self.error)
            finally:
                self._lock.release()

    def _measure(self):
        """Low-rate counters from the helper, including quiet channels and failed tunes. Older helpers may omit it."""
        if not self._metrics_supported or self.client is None or not self.listeners:
            return
        now = self.clock()
        if self._metrics_at is not None and now - self._metrics_at < 10.0:
            return
        if not self._lock.acquire(blocking=False):
            return
        try:
            self._metrics_at = now
            try:
                found = self.client.request("monitor_status", timeout=1.0)
            except helper_client.HelperError as exc:
                # A busy helper can miss one deadline and recover. Only an explicit protocol refusal means
                # this command is unavailable for the rest of the connection.
                if str(exc) == "unknown command":
                    self._metrics_supported = False
                return
            if isinstance(found, dict) and isinstance(found.get("monitors"), list):
                self.coverage = found["monitors"][:LISTEN_CAP]
                self._coverage_at = now
        finally:
            self._lock.release()

    def _degrade(self, found, released=False):
        gap = found.get("switch_gap_ms")
        if gap is not None and gap > SLOW_SWITCH_MS and self.plan is not None:
            self.plan.slower()
        cpu = found.get("cpu") or 0
        if cpu <= CPU_LIMIT:
            if self.all_mode:
                self._settle(cpu)
            return
        if len(self.listeners) > 1 or released:
            self._calm = 0
            if released:
                self.ceiling = min(self.ceiling, max(1, len(self.listeners)))
            elif self._lock.acquire(blocking=False):
                try:
                    self._release_last("Busy CPU: %s scans normally again" % self._last_name())
                    self.ceiling = max(1, len(self.listeners))
                finally:
                    self._lock.release()
            self.cap = min(self.cap, self.ceiling)
            self._calm_need = min(CALM_MOST, self._calm_need * 2)
            return
        self.level += 1
        try:
            if self.level == 1:
                for vif in list(self.listeners):
                    self.client.request("capture", vif=vif, mgmt_only=True)
            elif self.level == 2:
                self._forward.put_nowait(b"S")
            elif self.level >= 3 and isinstance(self.plan, FullBandPlan):
                self.cap = 0
                self.release("Busy CPU: full-channel monitor stopped. Scanning normally.")
            elif self.level == 3 and self.plan is not None:
                self.plan.mode = "flock"
                self._send_plan()
            elif self.level >= 4:
                self.cap = 0
                self.release("Busy CPU: Deep scan stopped. Scanning normally.")
        except (helper_client.HelperError, queue.Full):
            pass

    def delegate_tuning(self, owner):
        """The coordinated session owns tuning from startup through recovery."""
        if owner is not None and not owner.incompatible:
            self.tuning_owner = owner

    def tuned_names(self):
        if self.tuning_owner is not None:
            return [name for name, state in self.tuning_owner.tuning_status().items()
                    if state.get("state") == "applied"]
        return list(self.tuned)

    def reset_port(self, port):
        """Retain Power guard's existing checked reset without a second tuning owner."""
        if self._stop.is_set():
            return False
        client, temporary = self.client, False
        if client is None:
            if self.tuning_owner is None:
                return None
            client, state, _ = self._connect()
            if client is None:
                # Capacity/transport errors are temporary; Power guard must
                # not permanently mark this physical port unsupported.
                return None if state in ("missing", "no_group") else False
            temporary = True
        try:
            if self._stop.is_set():
                return False
            client.request("usb_reset", port=port)
        except helper_client.HelperError as exc:
            return None if "unknown command" in str(exc) else False
        finally:
            if temporary:
                client.close()
        return True

    def tune(self, adapters):
        if self.tuning_owner is not None:
            return
        if self.client is None or not self.cfg.get("radio_tuning"):
            return
        for a in adapters:
            name = a.get("interface")
            if not a.get("external") or name in self.listeners or name in self.eased:
                continue
            try:
                self.tuning[name] = self.client.request("tune", iface=name)
                if name not in self.tuned:
                    self.tuned.append(name)
            except helper_client.HelperError as exc:
                self.tuning[name] = {"error": str(exc)[:60]}

    def ease(self, name):
        """Undo Radio tuning on one adapter while it stays plugged in, as USB power runs short."""
        if self.tuning_owner is not None:
            return self.tuning_owner.ease_tuning(name)
        if self.client is None or name not in self.tuned:
            return False
        try:
            self.client.request("untune", iface=name)
        except helper_client.HelperError:
            return False
        self.tuned.remove(name)
        self.eased.add(name)
        self.tuning[name] = {"eased": True}
        return True

    def forget(self, name):
        """An eased adapter left, or another took its name: whatever has that name now is tuned as usual."""
        if name in self.eased:
            self.eased.discard(name)
            self.tuning.pop(name, None)

    def shed(self, why="USB power ran short: an adapter stopped listening"):
        """One listening adapter stops, and stays paused while it is plugged in, as USB power or the USB port runs
        short. The first monitor, which hears the Flock channels, stays. Returns its name, or None."""
        with self._lock:
            if len(self.listeners) < 2:
                return None
            name = self._last_name()
            self._release_last(why)
            self.paused.add(name)
            return name

    def watched(self):
        """(adapter, monitor interface) of each listening adapter, for Power guard to keep in view."""
        return [(e["adapter"], vif) for vif, e in list(self.listeners.items())]

    def moving(self):
        """Adapters Deep scan itself is moving between listening and normal scans, which are briefly in neither, so
        Power guard does not take that for an adapter that went away and came back."""
        return set(self.joining) | set(self._moved)

    def scanners(self, adapters):
        """The adapters as the Wi-Fi fleet should get them: with the helper for direct scans when that is on."""
        if self.client is None:
            detail = helper_client.words(self.state, self.detail)
            return [dict(a, scan_helper_error=detail) if a.get("scan_freqs") is not None else a for a in adapters]
        return [dict(a, helper=self.client) if a.get("external") and
                (self.cfg.get("direct_scan") or a.get("scan_freqs") is not None) else a for a in adapters]

    def follow(self, adapters, present=None, nodes=None, held=()):
        """Adapters plugged in or pulled out during the drive: the monitors stay out of the managed scans, a new
        adapter gets tuned like the others. present: every Wi-Fi interface there is now; nodes: the bands of the
        nodes in use now; held: adapters Power guard paused.

        One monitor: when it went away, or its helper stopped, it is let go, so its adapter scans again once it is
        back. With All adapters listen: a monitor that dropped out hands its channels to the others at once, and an
        adapter that may listen does so STAGGER seconds after it shows up, also when it comes back."""
        if nodes is not None:
            self.node_bands = _node_bands(nodes)
        names = {a["interface"] for a in (adapters if present is None else present)}
        now = self.clock()
        with self._lock:
            self.held = set(held)
            gone = [vif for vif in self.listeners if vif not in names]
            self._moved = {name: at for name, at in self._moved.items()
                           if name not in names and now - at < MOVED_FOR}
            if not self.all_mode:
                if self.listeners and (gone or self._helper_gone()):
                    self.release("The monitor adapter went away. Scanning normally.", moved=not gone)
            elif self.listeners and self._helper_gone():
                self.release("The radio helper stopped. Scanning normally.")
            else:
                for vif in gone:
                    self.dropped += 1
                    self._drop(vif, "%s dropped out: its channels went to the other adapters" %
                               self.listeners[vif]["original"], replan=False, moved=False)
                if gone and self.listeners:
                    self._replan()
            self.paused = {name for name in self.paused if name in names}
            self.refused = {name: until for name, until in self.refused.items() if name in names and until > now}
            managed = [a for a in adapters if a["interface"] not in self.listeners and a.get("type") != "803"]
            self._last_adapters = managed + [e["adapter"] for e in self.listeners.values()]
            if not self.all_mode:
                chosen = self.roles.get("monitor")
                if self.vif is not None and chosen is not None and \
                        not _covered(chosen, managed + [chosen], self.node_bands):
                    self.release("Monitor handed back: another adapter left, so it scans its bands again.")
            elif self.client is not None and not self._helper_gone():
                self._balance(managed, set(held), now)
            managed = self.managed(managed)
        self.tune([a for a in managed if a["interface"] not in self.tuning])
        return self.scanners(managed)

    @staticmethod
    def _adapter_id(adapter):
        return (adapter.get("phy") or adapter.get("mac"), adapter.get("usb_id"), adapter.get("driver"))

    def _learn(self, adapters):
        """Refresh capabilities after unplugging or replacing a radio, even when Linux reuses its name.

        Listening radios remain in `adapters` under their original names. A radio intentionally moving back to
        managed mode may briefly be absent; retain its report until that transition ends."""
        seen = {a["interface"]: self._adapter_id(a) for a in adapters}
        changed = {name for name, identity in seen.items() if self._adapter_ids.get(name) != identity}
        gone = set(self._adapter_ids) - set(seen) - set(self._moved)
        stale = changed | gone
        if stale:
            self.helper_adapters = [h for h in self.helper_adapters if h.get("interface") not in stale]
            self._asked.difference_update(stale)
            for name in stale:
                self._adapter_ids.pop(name, None)
                self.joining.pop(name, None)
                self.refused.pop(name, None)
        self._adapter_ids.update(seen)
        known = {h.get("interface") for h in self.helper_adapters} | self._asked
        new = set(seen) - known
        if not new:
            return
        try:
            found = self.client.request("adapters")["adapters"]
        except (helper_client.HelperError, OSError, KeyError, TypeError):
            return
        self._asked |= new
        fresh = {h.get("interface") for h in found}
        self.helper_adapters = [h for h in self.helper_adapters if h.get("interface") not in fresh] + list(found)

    def _balance(self, managed, held, now):
        listening = {e["original"]: vif for vif, e in self.listeners.items()}
        pool = managed + [e["adapter"] for e in self.listeners.values()]
        self._learn(pool)
        pool = self._debug_adapters(pool)
        roles = assign_all(pool, self.helper_adapters, self.cap, held | self.paused, set(listening),
                           set(self.refused), usb=self.usb_mode)
        want = {a["interface"] for a in roles["monitors"]}
        handed = False
        for original, vif in listening.items():
            if original not in want:
                why = "Monitor handed back: %s scans its bands again." % original
                if roles["reasons"].get(original) == REASONS["cap"]:
                    why = "%s scans normally again: listen limit for this CPU." % original
                self._drop(vif, why, replan=False)
                handed = True
        if handed and self.listeners:
            self._replan()
        self.joining = {name: item for name, item in self.joining.items() if name in want}
        for adapter in roles["monitors"]:
            name = adapter["interface"]
            if name in listening:
                continue
            if name not in self.joining:
                self.joining[name] = (adapter, now)
                if self.timers:
                    timer = threading.Timer(STAGGER, self._join_due, args=(name,))
                    timer.daemon = True
                    timer.start()
            elif now - self.joining[name][1] >= STAGGER:
                self._join(name)
        adapters = [e["adapter"] for e in self.listeners.values()]
        self.roles = dict(roles, monitor=adapters[0] if adapters else None, monitors=adapters)

    def _join_due(self, name):
        with self._lock:
            pending = self.joining.get(name)
            if pending is not None and self.clock() - pending[1] >= STAGGER and not self._stop.is_set():
                self._join(name)

    def _join(self, name):
        adapter, _ = self.joining.pop(name)
        self._moved[name] = self.clock()
        if self.client is None or self._stop.is_set() or len(self.listeners) >= self.cap:
            return
        try:
            vif = self.client.request("monitor_start", iface=name)["vif"]
        except (helper_client.HelperError, OSError) as exc:
            self.refused[name] = self.clock() + RETRY_JOIN
            self.error = "%s could not listen: %s" % (name, str(exc)[:50])
            return
        self._add(vif, adapter)
        try:
            if vif in self._send_plan():
                raise helper_client.HelperError(self.error)
            if self._worker is None:
                self._start_worker()
                dispatch = threading.Thread(target=self._dispatch, daemon=True, name="deepscan")
                self._threads.append(dispatch)
                dispatch.start()
            self.client.frames = self._receive
            self._capture(vif)
        except (helper_client.HelperError, OSError) as exc:
            self.refused[name] = self.clock() + RETRY_JOIN
            self._drop(vif, "%s could not listen: %s" % (name, str(exc)[:50]))
            return
        self._moved.pop(name, None)
        self.joined += 1

    def _replan(self):
        self._make_plan()
        for vif in self._send_plan():
            if len(self.listeners) > 1:
                self._drop(vif, self.error, replan=False)

    def _drop(self, vif, why, replan=True, moved=True):
        """One monitor back to managed: the helper puts its adapter back, or forgets it when it went away."""
        entry = self.listeners.pop(vif, None)
        self.steps.pop(vif, None)
        if entry is None:
            return
        if moved:
            self._moved[entry["original"]] = self.clock()
        if why:
            self.error = why
        if self.client is not None:
            try:
                self.client.request("monitor_stop", vif=vif)
            except helper_client.HelperError:
                pass
        if not self.listeners:
            if self.client is not None:
                self.client.frames = None
            self.plan = None
            self.roles = dict(self.roles, monitor=None, monitors=[])
        elif replan:
            self._replan()

    def _release_last(self, why):
        vif = next(reversed(self.listeners), None)
        if vif is not None:
            self._drop(vif, why)

    def radio_status(self):
        stats, out = self.stats, []
        for vif, entry in list(self.listeners.items()):
            adapter = entry["adapter"]
            out.append({"interface": vif, "method": "monitor", "sweeps": 0, "sweep_seconds": None,
                        "error": self.error if vif == self.vif else "", "label": adapter.get("label", ""),
                        "bands": [], "frames_per_s": stats.get("frames_per_s") if vif == self.vif else None,
                        "flock": self.counts["flock"] if vif == self.vif else 0, "original": entry["original"],
                        "channels": len({step[0] for step in self.steps.get(vif, ())})})
        return out

    def release(self, why, moved=True):
        """Hand every monitor adapter back to normal scans; the next look at the adapters picks them up."""
        self.error = why
        if moved:
            at = self.clock()
            for entry in list(self.listeners.values()):
                self._moved[entry["original"]] = at
        self._stop_monitor()
        self.plan = None
        self.roles = dict(self.roles, monitor=None, monitors=[])

    def _stop_monitor(self):
        with self._lock:
            if self.client is not None and self.listeners:
                self.client.frames = None
            for vif in list(self.listeners)[::-1]:
                if self.client is not None:
                    try:
                        self.client.request("monitor_stop", vif=vif)
                    except helper_client.HelperError:
                        pass
                self.listeners.pop(vif, None)
                self.steps.pop(vif, None)

    def stop(self):
        """Put everything back: monitors to managed, tuning undone, then close. The helper also does this by itself
        when the connection closes, so a crash leaves nothing behind."""
        if self.debug and self.debug_report is None:
            try:
                from quartermaster.system import performance
                self.debug_report = performance.monitor_snapshot(self.status())
                self.debug_report_at = time.monotonic()
            except Exception:
                faults.note("Saving USB monitor debug measurements")
        self._stop.set()
        if self._channel_history is not None:
            self._channel_history.close()
        self._stop_monitor()
        self.joining = {}
        for name in self.tuned[::-1]:
            try:
                self.client.request("untune", iface=name)
            except (helper_client.HelperError, AttributeError):
                pass
        self.tuned = []
        # Never send from this thread: both pipes may be full once dispatch stops draining the child's output.
        # The feeder attempts the sentinel; if it cannot, the bounded join still reaches terminate below.
        worker_started = self._worker is not None and getattr(self._worker, "pid", True) is not None and \
            (not isinstance(self._worker, threading.Thread) or self._worker.ident is not None)
        if worker_started and hasattr(self._worker, "join"):
            self._worker.join(timeout=3)
            if self._worker.is_alive():
                self._worker.terminate()
                self._worker.join(timeout=1)
        for thread in self._threads:
            if thread is not threading.current_thread() and thread.ident is not None:
                thread.join(timeout=3)
        # A feeder that has not returned yet still owns its connection and will close it in its finally block.
        # Only a connection created without a feeder may be closed here.
        feeder_started = self._feeder is not None and self._feeder.ident is not None
        for end in (self._inbox if not feeder_started else None, self._outbox):
            if end is not None and hasattr(end, "close"):
                end.close()
        if self.client is not None:
            self.client.close()
            self.client = None

    def status(self):
        listeners = [{"interface": vif, "original": e["original"], "label": e["adapter"].get("label", ""),
                      "bands": list(e["adapter"].get("bands") or ()),
                      "debug": self.debug,
                      "enabled_frequencies": sorted(set(e["freqs"] or ())) if self.debug else [],
                      "planned_frequencies": sorted({step[0] for step in self.steps.get(vif, ())}) if self.debug else [],
                      "channels": len({step[0] for step in self.steps.get(vif, ())})}
                     for vif, e in list(self.listeners.items())]
        return {"state": self.state, "detail": self.detail, "monitor": self.monitor, "vif": self.vif,
                "reasons": dict(self.roles.get("reasons", {})), "unavailable": self.roles.get("unavailable", ""),
                "stats": dict(self.stats), "counts": dict(self.counts), "error": self.error, "debug": self.debug,
                "tuning": (self.tuning_owner.tuning_status() if self.tuning_owner is not None else dict(self.tuning)),
                "plan": self.cfg.get("deep_scan_plan", "balanced"),
                "dwell_policy": "independent-popular" if self._channel_history is not None else "unchanged",
                "dwell_weighted_channels": sum(dwell > LOOK6 for steps in self.steps.values() for _, _, dwell in steps)
                    if isinstance(self.plan, FullBandPlan) else 0,
                "dwell_cycle_budget_ms": MONITOR_CYCLE_MS if self._channel_history is not None else 0,
                "level": self.level, "all": self.all_mode, "listeners": listeners, "cap": self.cap,
                "paused": sorted(self.paused), "joining": sorted(self.joining), "dropped": self.dropped,
                "joined": self.joined, "queue_dropped": self.forward_dropped, "coverage": list(self.coverage),
                "coverage_age": max(0.0, self.clock() - self._coverage_at) if self._coverage_at is not None else None}
