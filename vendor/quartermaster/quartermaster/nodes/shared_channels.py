"""Activity-scoped node plan receipts and staged, optional channel shares.

Receipts confirm operational ownership, not reception on every channel. The
ordinary planner remains the fallback when a temporary override lease expires.
"""

from dataclasses import dataclass
import math

from quartermaster.nodes import companion_channels
from quartermaster.radio import planner
from quartermaster.system.config import MAX_TOTAL

STATUS_SECONDS = 10.0
LEASE_SECONDS = 20.0
BOARDS = frozenset(("c5", "c5-8mb", "stamp-c5", "scout-c5", "c3", "c6", "s3"))


def frequency(item):
    band, channel = item
    return 2407 + 5 * channel if band == "2.4" else 5000 + 5 * channel


@dataclass(eq=False)
class ShareTicket:
    owner: object
    recording_generation: int
    context: tuple
    deadline: float
    generation: int = 0
    phase: str = ""
    targets: dict | None = None
    expanded: dict | None = None


class SharedChannels:
    """Called under the manager lock. Never performs serial I/O."""

    def __init__(self, manager):
        self.manager, self.ticket = manager, None
        self.revision = self._counter = 0
        self._sources, self._source_counter = {}, 0

    def _links(self):
        manager, found = self.manager, {}
        configured = {entry["id"] for entry in manager.configured}
        self._sources = {key: value for key, value in self._sources.items() if key in configured}
        candidates = dict(manager.air)
        candidates.update(manager.links)  # A physical link wins over an old relayed route.
        for node_id, link in candidates.items():
            entry, hello, identity = manager._entry(node_id), link.hello or {}, link.identity or {}
            caps = set(hello.get("capabilities", ()))
            wireless = link.AIR and entry and entry.get("wireless") and manager._wireless_coord.recognized(link)
            if not entry or entry.get("hub") or (entry.get("wireless") and not wireless) or \
                    link.closed or not link.ready or (link.AIR and not wireless) or \
                    hello.get("protocol") != "1" or hello.get("board") not in BOARDS or \
                    identity.get("factory") != node_id or "block" in caps or \
                    not ({"wifi24", "wifi5"} & caps) or node_id in manager.identity_errors or \
                    not manager.supported(node_id):
                continue
            if not getattr(link, "_shared_participant", None):
                self._counter += 1
                link._shared_participant = "node-%d" % self._counter
            if node_id not in self._sources and len(self._sources) < MAX_TOTAL:
                self._source_counter += 1
                self._sources[node_id] = "node-source-%d" % self._source_counter
            found[link._shared_participant] = link
        return found

    def _context(self):
        manager = self.manager
        nodes = tuple(sorted((key, link.node_id, tuple(manager.scan_capabilities(link.node_id)),
                              bool(manager._entry(link.node_id).get("ble")),
                              manager._entry(link.node_id).get("wifi_band", "auto"),
                              link.hello.get("board"), link.hello.get("firmware"),
                              link.identity.get("factory"), link.identity.get("legacy"),
                              companion_channels.scope(link, manager.country),
                              manager._wireless_coord.context(link) if link.AIR else ())
                             for key, link in self._links().items()))
        return manager.country, manager.bands, manager.ble, nodes

    def valid(self, ticket):
        manager = self.manager
        context = self._context() if ticket is not None and ticket is self.ticket else None
        # A newly arrived node does not invalidate the old receivers' leases.
        # Its identity is bound when a new generation is staged. Existing
        # participants must remain byte-for-byte equal; removal or replacement
        # cannot be disguised as an addition.
        context_matches = context is not None and context[:3] == ticket.context[:3] and \
            set(ticket.context[3]).issubset(context[3])
        return ticket is not None and ticket is self.ticket and manager.owner is ticket.owner and \
            manager.sinks is not None and manager.recording_generation == ticket.recording_generation and \
            not manager._stop.is_set() and context_matches and \
            manager.clock() <= ticket.deadline

    def expire(self):
        if self.ticket is not None and not self.valid(self.ticket):
            self.ticket = None
            self.revision += 1
            return True
        return False

    def clear(self):
        if self.ticket is not None:
            self.ticket = None
            self.revision += 1

    def legal(self, link):
        manager = self.manager
        caps = manager.scan_capabilities(link.node_id)
        bands = {band for band, cap in (("2.4", "wifi24"), ("5", "wifi5")) if cap in caps}
        if manager.bands is not None:
            bands &= set(manager.bands)
        scope = companion_channels.scope(link, manager.country)
        return {frequency(item): item for item in planner.channels(manager.country)
                if item[0] in bands and (scope is None or item in scope)}

    def snapshot(self, owner):
        manager = self.manager
        if owner is not manager.owner or owner is None or manager.sinks is None:
            return ()
        now, rows = manager.clock(), []
        ticket = self.ticket if self.valid(self.ticket) else None
        for participant_id, link in sorted(self._links().items()):
            plan, status = manager.plans.get(link.node_id), link.status or {}
            if plan is None:
                continue
            current = tuple(sorted(frequency(item) for item in planner.share_of(plan)))
            legal = tuple(sorted(self.legal(link)))
            stamp = getattr(link, "_status_evidence", None)
            timestamp = stamp[0] if stamp is not None else None
            fresh = stamp is not None and stamp[2] == manager.recording_generation and \
                type(timestamp) in (int, float) and math.isfinite(timestamp) and 0 <= now - timestamp <= STATUS_SECONDS
            valid_status = all(type(status.get(key)) is int and 0 <= status[key] <= 0xffffffff
                               for key in ("uptime_ms", "sweeps", "sweep_ms", "networks", "devices",
                                           "dropped", "plan", "heap"))
            receipts = getattr(link, "_control_evidence", {})
            acknowledged = True
            plan_ack_gap, start_confirmed = False, False
            for command in ("PLAN", "START"):
                ack = receipts.get(command)
                requested = getattr(link, "_shared_requests", {}).get(command)
                matched = bool(ack and requested and ack[0] is True and
                               ack[4] == manager.recording_generation == requested[1] and
                               ack[2] >= requested[2] and
                               (command != "PLAN" or ack[1] == str(plan.version) == str(requested[0])) and
                               stamp is not None)
                ordered = bool(matched and timestamp >= ack[2] and
                               ((stamp[1] - ack[3]) & 0xffffffff) < 0x80000000)
                acknowledged &= ordered
                if command == "START":
                    start_confirmed = ordered
                else:
                    # Host-only evidence for a duplicate PLAN acknowledgement
                    # arriving after an already-qualified running STATUS. The
                    # coordinator may retain its earlier receipt, not this row.
                    plan_ack_gap = bool(matched and requested[2] <= timestamp < ack[2] <= now and
                                        0 < ((ack[3] - stamp[1]) & 0xffffffff) < 0x80000000)
            running = bool(fresh and valid_status and status.get("state") == "run" and
                           status.get("plan") == plan.version and not manager._error(link.node_id) and
                           set(current) <= set(legal))
            stopped = receipts.get("STOP")
            stopped_after_status = bool(stopped and stopped[0] is True and stamp is not None and
                                        ((stamp[1] - stopped[3]) & 0xffffffff) >= 0x80000000)
            operational = running and acknowledged and not stopped_after_status
            scoped = ticket is not None and participant_id in (ticket.targets or {})
            # This saved-source key only replaces its previous legal/user
            # target scope after reconnect. Ownership evidence must still use
            # the connection-specific participant_id and fresh plan receipts.
            row = {"participant_id": participant_id, "source_id": self._sources.get(link.node_id),
                         "recording_generation": manager.recording_generation,
                         "legal_frequencies": legal, "frequencies": current, "plan_version": plan.version,
                         "acknowledged": bool(acknowledged), "status_at": timestamp,
                         "max_age_seconds": STATUS_SECONDS, "operational_claim": operational,
                         "reported_state": status.get("state") if status.get("state") in ("idle", "run") else "",
                         "status_valid": valid_status,
                         "plan_refused": manager.refused.get(link.node_id) == plan.version,
                         "share_generation": ticket.generation if scoped else None,
                         "share_phase": ticket.phase if scoped else "",
                         "committed_ack_gap": bool(scoped and ticket.phase == "committed" and not link.AIR and
                                                   running and start_confirmed and plan_ack_gap and
                                                   not stopped_after_status),
                         "transport_kind": "wireless" if link.AIR else "local"}
            if link.AIR:
                row.update(manager._wireless_coord.status(link, plan))
                row["operational_claim"] &= not manager._error(link.node_id) and set(current) <= set(legal)
            rows.append(row)
        return tuple(rows)

    def independent_count(self, owner):
        manager = self.manager
        if owner is None or owner is not manager.owner or manager.sinks is None:
            return 0
        participating = {link.node_id for link in self._links().values()}
        now, count = manager.clock(), 0
        for node_id in manager._members():
            if node_id in participating:
                continue
            link, plan = manager._link(node_id), manager.plans.get(node_id)
            if link is None or link.closed or plan is None or not planner.share_of(plan):
                continue
            status, stamp = link.status or {}, getattr(link, "_status_evidence", None)
            if stamp is not None and stamp[2] == manager.recording_generation and \
                    type(stamp[0]) in (int, float) and math.isfinite(stamp[0]) and \
                    0 <= now - stamp[0] <= STATUS_SECONDS and status.get("state") == "run" and \
                    status.get("plan") == plan.version and not manager._error(node_id):
                count += 1
        return min(32, count)

    def begin(self, owner):
        manager = self.manager
        self.expire()
        if owner is None or manager.owner is not owner or manager.sinks is None or manager._stop.is_set() or \
                self.ticket is not None:
            return None
        self.ticket = ShareTicket(owner, manager.recording_generation, self._context(),
                                  manager.clock() + LEASE_SECONDS)
        return self.ticket

    def renew(self, ticket):
        if not self.valid(ticket):
            return False
        ticket.deadline = self.manager.clock() + LEASE_SECONDS
        return True

    def stage(self, ticket, shares, generation):
        if not self.valid(ticket) or type(generation) is not int or generation <= 0 or \
                type(shares) is not dict or not 1 <= len(shares) <= 32:
            return False
        links, targets = self._links(), {}
        for key, values in shares.items():
            if key not in links or type(values) not in (tuple, list) or len(values) > 512 or \
                    any(type(value) is not int for value in values):
                return False
            target = frozenset(values)
            if not target <= self.legal(links[key]).keys():
                return False
            targets[key] = target
        claimed = set()
        for target in targets.values():
            if claimed & target:
                return False
            claimed |= target
        if generation <= ticket.generation:
            return generation == ticket.generation and targets == ticket.targets and self.renew(ticket)
        # A disappearing participant must be an explicit empty target, so its
        # channels remain owned until replacement receipts permit reduction.
        if ticket.targets and not ticket.targets.keys() <= targets.keys():
            return False
        expanded = {}
        for key, target in targets.items():
            plan = self.manager.plans.get(links[key].node_id)
            current = frozenset(frequency(item) for item in planner.share_of(plan)) if plan else frozenset()
            expanded[key] = current | target
        ticket.targets, ticket.expanded = targets, expanded
        ticket.context = self._context()
        ticket.generation, ticket.phase = generation, "expanded"
        ticket.deadline = self.manager.clock() + LEASE_SECONDS
        self.revision += 1
        return True

    def commit(self, ticket, generation, replacement_frequencies):
        if not self.valid(ticket) or type(generation) is not int or generation != ticket.generation or \
                ticket.targets is None or type(replacement_frequencies) not in (tuple, list, set, frozenset) or \
                len(replacement_frequencies) > 512 or any(type(value) is not int for value in replacement_frequencies):
            return False
        if ticket.phase == "committed":
            return self.renew(ticket)
        rows = {row["participant_id"]: row for row in self.snapshot(ticket.owner)}
        removed, retained = set(), set()
        for key, target in ticket.targets.items():
            row = rows.get(key)
            if row is None or not row["operational_claim"] or row["share_generation"] != generation or \
                    row["share_phase"] != "expanded" or frozenset(row["frequencies"]) != ticket.expanded[key]:
                return False
            removed |= ticket.expanded[key] - target
            retained |= target
        if not (removed - retained) <= set(replacement_frequencies):
            return False
        ticket.phase = "committed"
        ticket.deadline = self.manager.clock() + LEASE_SECONDS
        self.revision += 1
        return True

    def apply(self, plans, version):
        ticket = self.ticket
        if not self.valid(ticket) or ticket.targets is None:
            return plans
        links = self._links()
        shares = ticket.targets if ticket.phase == "committed" else ticket.expanded
        for key, frequencies in shares.items():
            link = links[key]
            plan = plans.get(link.node_id)
            if plan is None:
                continue
            allowed = self.legal(link)
            ghz2, ghz5 = planner.bitmaps(allowed[value] for value in frequencies)
            changed = plan._replace(version=version, ghz2=ghz2, ghz5=ghz5)
            old = self.manager.plans.get(link.node_id)
            plans[link.node_id] = old if old is not None and old._replace(version=version) == changed else changed
        return plans
