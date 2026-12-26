"""Correlated native wireless ownership receipts, separate from observation order.

The token is request correlation, not authentication. Admission and transport
protection remain the existing hub/leaf protocol's responsibility. A receipt
confirms an applied plan and a bounded Wi-Fi lease, not RF reception.
"""

from dataclasses import dataclass
import math
import re
import secrets

LEASE_MS = 10000
REQUEST_SECONDS = 4.0
REFRESH_SECONDS = 3.0
HUB_SECONDS = 8.0
MAX_LINKS = 32
MAX_PENDING = 8
REQUESTS_PER_SECOND = 4.0
REQUEST_BURST = 4.0
HEX8 = re.compile(r"[0-9a-fA-F]{8}\Z")
HEX16 = re.compile(r"[0-9a-fA-F]{16}\Z")


def number(value, maximum=0xffffffff):
    if type(value) is not str or not value.isascii() or not value.isdecimal() or len(value) > 10:
        return None
    result = int(value)
    return result if result <= maximum else None


def receipt(fields):
    if len(fields) != 15 or fields[:2] != ["Q", "1"] or not HEX16.fullmatch(fields[2]) or \
            not HEX8.fullmatch(fields[3]) or not HEX8.fullmatch(fields[4]):
        return None
    values = [number(fields[index]) for index in (5, 6, 7, 8, 11, 12, 13, 14)]
    if any(value is None for value in values):
        return None
    version, ghz2, ghz5, ble, run, allowed, remaining, uptime = values
    if ghz2 & ~0x7fff or ghz5 & ~0x1fffffff or (ghz2 & 1 and ghz2 != 1) or \
            (ghz5 & 1 and ghz5 != 1) or ble > 1 or run > 1 or allowed > 1 or \
            remaining > LEASE_MS or fields[10] not in ("usb", "hub", "air") or \
            not re.fullmatch(r"[A-Z]{2}|01", fields[9]) or int(fields[3], 16) == 0:
        return None
    return {"token": fields[2].lower(), "boot": fields[3].lower(), "epoch": fields[4].lower(),
            "plan": version, "ghz2": ghz2, "ghz5": ghz5, "ble": ble, "country": fields[9],
            "role": fields[10], "running": bool(run), "allowed": bool(allowed),
            "remaining": remaining, "uptime": uptime}


def signature(plan):
    return (plan.version, plan.ghz2, plan.ghz5, int(plan.ble), plan.country)


def proof_signature(proof):
    return tuple(proof[key] for key in ("plan", "ghz2", "ghz5", "ble", "country"))


def identity(link):
    hello, verified = link.hello or {}, link.identity or {}
    return (hello.get("protocol"), hello.get("id"), hello.get("board"), hello.get("firmware"),
            tuple(hello.get("capabilities", ())), verified.get("factory"), verified.get("legacy"))


@dataclass(frozen=True)
class Request:
    token: str
    sent: float
    generation: int
    epoch: str
    hub: object
    hub_boot: str | None
    boot: str | None
    plan: tuple | None
    deadline: int
    identity: tuple


class WirelessCoordination:
    """Manager-lock-owned, bounded state; send() queues only, never serial I/O."""

    def __init__(self, manager):
        self.manager = manager
        self.epoch = secrets.token_hex(4)
        if self.epoch == "00000000":
            self.epoch = "00000001"
        self.pending, self.proofs, self.last, self.known = {}, {}, {}, {}
        self.hub = None
        self.budget, self.budget_at = REQUEST_BURST, manager.clock()

    @staticmethod
    def capable(link):
        hello, identity = link.hello or {}, link.identity or {}
        return not link.closed and link.ready and hello.get("protocol") == "1" and \
            "coord1" in hello.get("capabilities", ()) and "block" not in hello.get("capabilities", ()) and \
            identity.get("factory") == link.node_id

    def reset(self, revoke=False):
        if revoke:
            for link, proof in tuple(self.known.items()):
                if link.AIR and not link.closed:
                    link.send("COORD", secrets.token_hex(8), proof["boot"], self.epoch, "0", "0")
        for link in set(self.known) | set(self.pending) | set(self.proofs):
            if link.AIR and hasattr(link, "_shared_participant"):
                del link._shared_participant
        self.epoch = secrets.token_hex(4)
        if self.epoch == "00000000":
            self.epoch = "00000001"
        self.pending.clear()
        self.proofs.clear()
        self.last.clear()
        self.known.clear()
        self.hub = None

    def invalidate(self, link):
        self.pending.pop(link, None)
        self.proofs.pop(link, None)
        self.known.pop(link, None)
        self.last.pop(link, None)
        if hasattr(link, "_shared_participant"):
            del link._shared_participant
        if link is self.hub:
            for leaf in tuple(self.known):
                self.invalidate(leaf)

    def _hub_proof(self, now):
        row = self.proofs.get(self.manager.hub_link)
        if row and row["role"] == "hub" and row["running"] and \
                self.capable(self.manager.hub_link) and row["identity"] == identity(self.manager.hub_link) and \
                row["generation"] == self.manager.recording_generation and 0 <= now - row["at"] <= HUB_SECONDS:
            return row
        return None

    def recognized(self, link):
        proof = self.known.get(link)
        return bool(link.AIR and self.capable(link) and link.hub is self.manager.hub_link and
                    self._hub_proof(self.manager.clock()) and proof and proof["role"] == "air" and
                    proof["identity"] == identity(link))

    def context(self, link):
        hub, leaf = self.proofs.get(self.manager.hub_link) or {}, self.known.get(link) or {}
        return (id(link.hub), hub.get("boot"), leaf.get("boot"), self.epoch)

    def tick(self):
        manager, now = self.manager, self.manager.clock()
        if manager.owner is None or manager.sinks is None or manager._stop.is_set() or \
                not math.isfinite(now):
            return
        hub = manager.hub_link
        if hub is not self.hub:
            self.reset()
            self.hub = hub
        live = {hub, *manager.air.values()}
        for link in set(self.known) | set(self.pending) | set(self.proofs) | set(self.last):
            if link not in live or link.closed:
                self.invalidate(link)
        if hub is None or not manager.hub_ok or not self.capable(hub):
            return
        self.budget = min(REQUEST_BURST, self.budget + max(0.0, now - self.budget_at) * REQUESTS_PER_SECOND)
        self.budget_at = now
        for link, request in tuple(self.pending.items()):
            if now - request.sent > REQUEST_SECONDS:
                self.pending.pop(link, None)
        self._request(hub, None, now)
        if not self._hub_proof(now):
            return
        members = manager._air_members(now)[:MAX_LINKS]
        members.sort(key=lambda node_id: (self.last.get(manager.air.get(node_id), -1e30), node_id))
        for node_id in members:
            link, plan = manager.air.get(node_id), manager.plans.get(node_id)
            if link is not None and plan is not None and self.capable(link):
                self._request(link, plan, now)

    def _request(self, link, plan, now):
        manager = self.manager
        if self.budget < 1.0 or len(self.pending) >= MAX_PENDING:
            return
        pending = self.pending.get(link)
        if pending is not None and 0 <= now - pending.sent <= REQUEST_SECONDS:
            return
        self.pending.pop(link, None)
        if now - self.last.get(link, -1e30) < 0.5:
            return
        expected = signature(plan) if plan is not None else None
        old = self.proofs.get(link)
        changed = plan is not None and (old is None or proof_signature(old) != expected)
        if not changed and now - self.last.get(link, -1e30) < REFRESH_SECONDS:
            return
        known = self.known.get(link)
        # No inferred leaf time without a recent correlated response. Probe
        # again after silence instead of replaying a possibly expired lease.
        if known is None or known["identity"] != identity(link) or not 0 <= now - known["at"] < HUB_SECONDS:
            boot, epoch, version, deadline, expected = None, "00000000", 0, 0, None
        elif plan is None:
            boot, epoch, version, deadline = known["boot"], "00000000", 0, 0
        else:
            boot, epoch, version = known["boot"], self.epoch, plan.version
            # Elapsed host time after receipt is a conservative lower bound
            # on elapsed leaf uptime. Do not add the unknown return latency.
            elapsed = int((now - known["at"]) * 1000)
            deadline = (known["uptime"] + elapsed + LEASE_MS) & 0xffffffff
        token = secrets.token_hex(8)
        hub_proof = self._hub_proof(now)
        request = Request(token, now, manager.recording_generation, epoch, manager.hub_link,
                          hub_proof["boot"] if hub_proof else None, boot, expected, deadline, identity(link))
        if link.send("COORD", token, boot or "00000000", epoch, str(version), str(deadline)):
            self.pending[link], self.last[link] = request, now
            self.budget -= 1.0

    def received(self, link, fields, now, generation):
        manager = self.manager
        proof, request = receipt(fields), self.pending.get(link)
        if proof is None or request is None or proof["token"] != request.token or \
                generation != manager.recording_generation or request.generation != generation or \
                manager.owner is None or manager.sinks is None or manager._stop.is_set() or \
                not 0 <= now - request.sent <= REQUEST_SECONDS or request.hub is not manager.hub_link or \
                request.identity != identity(link) or \
                not self.capable(link) or (link.AIR and manager._link(link.node_id) is not link):
            return False
        self.pending.pop(link, None)
        hub = self._hub_proof(now)
        if link.AIR and (link.hub is not manager.hub_link or hub is None or hub["boot"] != request.hub_boot):
            return False
        old = self.known.get(link)
        if old and old["boot"] != proof["boot"]:
            self.invalidate(link)
        if request.boot is not None and proof["boot"] != request.boot:
            return False
        proof = dict(proof, at=now, generation=generation, identity=request.identity)
        if not link.AIR and (proof["role"] != "hub" or not proof["running"]):
            self.invalidate(link)
        elif link.AIR and proof["role"] != "air":
            self.invalidate(link)
        self.known[link] = proof
        if request.plan is None:
            if not link.AIR and link is manager.hub_link and proof["role"] == "hub":
                self.proofs[link] = proof
            return True
        if proof_signature(proof) != request.plan or proof["epoch"] != self.epoch or \
                proof["role"] != "air" or not proof["running"] or not proof["allowed"]:
            self.proofs.pop(link, None)
            return False
        # Subtract the complete request RTT: never credit transport/queue time
        # as remaining lease time. The node uses an absolute uptime deadline.
        proof["until"] = now + proof["remaining"] / 1000.0 - (now - request.sent)
        self.proofs[link] = proof
        return proof["until"] > now

    def status(self, link, plan):
        now, manager = self.manager.clock(), self.manager
        proof = self.proofs.get(link)
        current = bool(self.recognized(link) and proof and proof["generation"] == manager.recording_generation and
                       proof["epoch"] == self.epoch and proof_signature(proof) == signature(plan))
        operational = bool(current and proof["until"] > now and 0 <= now - proof["at"] <= HUB_SECONDS)
        return {"acknowledged": operational, "operational_claim": operational,
                "status_at": proof["at"] if current else None,
                "max_age_seconds": max(0.0, min(HUB_SECONDS, proof["until"] - proof["at"])) if current else HUB_SECONDS,
                "status_valid": bool(current), "reported_state": "run" if operational else ""}
