"""Balance a bounded frequency workload without touching a radio or its ownership.

The caller supplies the legal target and fresh capabilities, and applies proposals
only after ownership and coverage handoff succeed. Fixed coverage is an explicit,
short-lived claim from the caller, not proof of reception supplied by this module.
This deterministic greedy estimate is not a guarantee of RF performance or a
globally optimal schedule. Actual scan times remain the driver's decision.
"""

from collections.abc import Mapping
from dataclasses import dataclass
import math
import re
from types import MappingProxyType

from quartermaster.system.radio_choices import frequency_band

MAX_RADIOS = 32
MAX_FREQUENCIES = 512
MAX_FIXED = 32
MAX_FIXED_TTL = 60.0
MAX_COST_MS = 60000.0
CHURN_SLACK = 0.03
_IDENTITY = re.compile(r"[A-Za-z0-9_.:-]{1,128}\Z")
_COLLECTIONS = (list, tuple, set, frozenset)


@dataclass(frozen=True)
class Plan:
    """An immutable proposal; uncovered frequencies must never be silently omitted."""

    assignments: Mapping
    uncovered: tuple
    fixed: tuple
    estimated_ms: Mapping
    reason: str

    @property
    def complete(self):
        return self.reason in ("complete", "empty") and not self.uncovered


@dataclass(frozen=True)
class _Radio:
    identity: str
    frequencies: frozenset
    costs: Mapping
    overhead: float
    kind: str


def _number(value, *, minimum=0.0, maximum=None):
    if type(value) not in (int, float):
        raise ValueError("A finite numeric value is required")
    try:
        value = float(value)
    except (ValueError, OverflowError):
        raise ValueError("A finite numeric value is required") from None
    if not math.isfinite(value) or value < minimum or (maximum is not None and value > maximum):
        raise ValueError("Numeric value is outside the planner bounds")
    return value


def _frequencies(values):
    if not isinstance(values, _COLLECTIONS) or len(values) > MAX_FREQUENCIES:
        raise ValueError("Frequency collection exceeds the planner bounds")
    if any(type(freq) is not int or not frequency_band(freq) for freq in values):
        raise ValueError("Invalid frequency")
    return frozenset(values)


def _records(values, limit):
    if not isinstance(values, (list, tuple)) or len(values) > limit:
        raise ValueError("Record collection exceeds the planner bounds")
    return values


def _radios(values):
    """Invalid or ambiguous participants receive no work, including duplicate IDs."""
    found, seen, duplicates = {}, set(), set()
    for item in _records(values, MAX_RADIOS):
        if not isinstance(item, Mapping):
            continue
        identity = item.get("radio_id")
        if not isinstance(identity, str) or not _IDENTITY.fullmatch(identity):
            continue
        if identity in seen:
            duplicates.add(identity)
        seen.add(identity)
        try:
            freqs = _frequencies(item.get("freqs"))
            kind = item.get("kind", "generic")
            if type(kind) is not str or kind not in ("generic", "usb", "node"):
                raise ValueError("Invalid participant kind")
            channel = _number(item.get("channel_ms", 100.0), minimum=0.1, maximum=MAX_COST_MS)
            overhead = _number(item.get("overhead_ms", 0.0), maximum=MAX_COST_MS)
            estimates = item.get("costs_ms", {})
            if not isinstance(estimates, Mapping) or len(estimates) > MAX_FREQUENCIES:
                raise ValueError("Cost collection exceeds the planner bounds")
            # A cost recorded before a regulatory change may still be present.
            # Validate it, but never resurrect its removed frequency.
            if any(type(freq) is not int or not frequency_band(freq) for freq in estimates):
                raise ValueError("Invalid cost frequency")
            costs = {freq: _number(cost, minimum=0.1, maximum=MAX_COST_MS)
                     for freq, cost in estimates.items()}
        except ValueError:
            continue
        if freqs:
            found[identity] = _Radio(identity, freqs,
                                     MappingProxyType({freq: costs.get(freq, channel) for freq in freqs}), overhead, kind)
    return {identity: found[identity] for identity in sorted(found) if identity not in duplicates}


def _fixed(values, now):
    covered = set()
    for item in _records(values, MAX_FIXED):
        if not isinstance(item, Mapping) or item.get("trusted") is not True:
            continue
        try:
            checked = _number(item.get("checked_at"))
            ttl = _number(item.get("ttl"), minimum=0.001, maximum=MAX_FIXED_TTL)
            frequencies = _frequencies(item.get("freqs"))
        except ValueError:
            continue
        # An expired or future observation cannot justify removing USB work.
        if checked <= now and now - checked < ttl:
            covered.update(frequencies)
    if len(covered) > MAX_FREQUENCIES:
        raise ValueError("Fixed coverage exceeds the planner bounds")
    return covered


def _previous(value):
    if value is None:
        return {}
    if isinstance(value, Plan):
        value = value.assignments
    if not isinstance(value, Mapping) or len(value) > MAX_RADIOS:
        raise ValueError("Previous plan exceeds the planner bounds")
    owners, ambiguous = {}, set()
    for identity, freqs in value.items():
        if not isinstance(identity, str) or not _IDENTITY.fullmatch(identity):
            continue
        for freq in _frequencies(freqs):
            if freq in owners:
                ambiguous.add(freq)
            owners[freq] = identity
    return {freq: owner for freq, owner in owners.items() if freq not in ambiguous}


def allocate(radios, *, required=None, fixed=(), previous=None, popular=(), now=0.0):
    """Return exact frequency shares and any work no eligible participant can do.

    Radios contain ``radio_id``, enabled ``freqs``, optional positive per-channel
    ``channel_ms`` (default 100), ``costs_ms`` overrides and ``overhead_ms`` paid
    once for a nonempty sweep. ``kind`` is ``usb``, ``node`` or the compatible
    default ``generic``. Identity, not discovery order, breaks ties.

    ``popular`` is a bounded set of frequencies supplied by the caller's
    popularity policy. A popular frequency belongs to a capable USB worker
    whenever one is eligible, regardless of node cost or its previous share.
    Without a capable USB worker, any capable participant may own it. Explicit
    fresh fixed coverage takes precedence; the host coordinator does not use
    independent internal scans as fixed coverage. This is ownership preference, not a faster
    dwell time or a claim that every popular channel is heard continuously.

    Production callers should pass ``required`` explicitly so a failed or
    missing participant cannot make its exclusive frequencies disappear. With
    None, the target is the union of the valid radios' capabilities. The target
    is never enlarged by fixed reports, popular frequencies or previous plans.
    Preserve that target when hardware disappears; revise it explicitly when
    the legal or user-enabled policy changes. An incomplete plan still assigns
    every reachable frequency and reports the remainder in ``uncovered``.

    Fixed reports contain ``freqs``, ``trusted: True``, ``checked_at`` and ``ttl``
    in the same monotonic-clock domain as ``now``. They expire at the TTL and
    cannot be future-dated. The caller must establish actual fresh coverage;
    this function cannot turn a reported capability into that evidence.

    Invalid radios and fixed reports are excluded. Malformed or oversized
    workload containers raise ValueError so the caller can keep ordinary
    scanning. Empty shares mean idle participants, never an unrestricted scan.
    """
    now = _number(now)
    popular = _frequencies(popular)
    workers = _radios(radios)
    target = (_frequencies(required) if required is not None else
              frozenset(freq for radio in workers.values() for freq in radio.frequencies))
    if len(target) > MAX_FREQUENCIES:
        raise ValueError("Required coverage exceeds the planner bounds")
    covered = target.intersection(_fixed(fixed, now))
    old = _previous(previous)
    assigned = {identity: [] for identity in workers}
    loads = dict.fromkeys(workers, 0.0)
    capable = {freq: tuple(identity for identity, radio in workers.items() if freq in radio.frequencies)
               for freq in target - covered}
    for freq in popular.intersection(capable):
        preferred = tuple(identity for identity in capable[freq] if workers[identity].kind == "usb")
        if preferred:
            capable[freq] = preferred
    uncovered = tuple(sorted(freq for freq, identities in capable.items() if not identities))
    # Assign scarce channels before flexible ones, then expensive work first.
    # It avoids giving a tri-band radio flexible work before its sole 6 GHz job.
    order = sorted((freq for freq in capable if capable[freq]), key=lambda freq: (
        len(capable[freq]), -max(workers[i].costs[freq] for i in capable[freq]), freq))
    for freq in order:
        projected = {identity: loads[identity] + workers[identity].costs[freq] +
                     (workers[identity].overhead if not assigned[identity] else 0.0)
                     for identity in capable[freq]}
        chosen = min(projected, key=lambda identity: (projected[identity], identity))
        prior = old.get(freq)
        if prior in projected and projected[prior] <= projected[chosen] * (1 + CHURN_SLACK):
            chosen = prior
        assigned[chosen].append(freq)
        loads[chosen] = projected[chosen]
    return Plan(MappingProxyType({identity: tuple(sorted(freqs)) for identity, freqs in assigned.items()}),
                uncovered, tuple(sorted(covered)), MappingProxyType(loads),
                "uncovered" if uncovered else "complete" if target else "empty")
