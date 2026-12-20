"""GPS placement for observations with a verified monotonic time interval.

Ordinary radio records retain their existing placement path. An uncertain or
uncovered Scout interval never falls back to the receiver's arrival position.
"""

from bisect import bisect_left, bisect_right
from collections import deque
import math
import threading

from quartermaster.logbook import wigle
from quartermaster.logbook.tracker import distance_m


OLDEST = "observation_oldest_monotonic"
LATEST = "observation_latest_monotonic"
HISTORY_SECONDS = 40.0
MAX_GAP = 1.5
AIR_RANGE_M = 50.0


def timed(record):
    return any(key in record for key in (OLDEST, LATEST, "observation_uncertainty_ms"))


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def observation_time(record, now):
    """Midpoint of a verified, bounded observation interval on the host's monotonic clock."""
    if record.get("position_unknown") or not finite(now):
        return None
    oldest, latest, uncertainty = record.get(OLDEST), record.get(LATEST), record.get("observation_uncertainty_ms")
    if not all(finite(value) for value in (oldest, latest, uncertainty)) or \
            oldest > latest or oldest < now - HISTORY_SECONDS or latest > now + .001 or \
            not 0 <= uncertainty <= 1000 or abs((latest - oldest) * 1000 - uncertainty) > 2:
        return None
    return (oldest + latest) / 2


def coordinates(fix):
    lat, lon = fix.get("latitude"), fix.get("longitude")
    return (lat, lon) if finite(lat) and finite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180 else None


class TimedPositions:
    """Bounded GPS history indexed by fix time on the same monotonic host clock."""

    def __init__(self):
        self._fixes = deque(maxlen=440)
        self._lock = threading.Lock()

    def clear(self):
        with self._lock:
            self._fixes.clear()

    def observe(self, fix, now, epoch):
        if not isinstance(fix, dict) or not finite(now) or not finite(epoch) or coordinates(fix) is None:
            return
        age = fix.get("age_seconds")
        age = 0.0 if age is None else age
        if not finite(age) or age < 0 or age > wigle.FIX_MAX_AGE:
            return
        if not wigle.usable(fix, epoch):
            return
        when = now - age
        # GPS UTC names the fix, while a host-clock fallback names arrival.
        stamp = epoch if fix.get("utc") else epoch - age
        with self._lock:
            last = self._fixes[-1] if self._fixes else None
            if last is not None:
                elapsed, utc_elapsed = when - last[0], stamp - last[1]
                if elapsed < -1 or abs(utc_elapsed - elapsed) > 2:
                    self._fixes.clear()
                    last = None
                elif elapsed < .09:
                    return
            self._fixes.append((when, stamp, dict(fix)))
            while self._fixes and when - self._fixes[0][0] > HISTORY_SECONDS:
                self._fixes.popleft()

    def place(self, record, now):
        middle = observation_time(record, now)
        if middle is None:
            return None, None
        oldest, latest = record[OLDEST], record[LATEST]
        with self._lock:
            samples = tuple(self._fixes)
        if not samples:
            return None, None
        times = [sample[0] for sample in samples]

        def nearest(when):
            at = bisect_left(times, when)
            candidates = range(max(0, at - 1), min(len(samples), at + 1))
            index = min(candidates, key=lambda i: (abs(times[i] - when), i))
            return index, abs(times[index] - when)

        edges = [nearest(when) for when in (oldest, middle, latest)]
        if max(gap for _, gap in edges) > MAX_GAP:
            return None, None
        selected = edges[1][0]
        stamp, fix = samples[selected][1:]
        at = coordinates(fix)
        left = max(0, bisect_left(times, oldest) - 1)
        right = min(len(samples), bisect_right(times, latest) + 1)
        nearby = samples[left:right]
        speed = max((sample[2].get("speed", 0) for sample in nearby
                     if finite(sample[2].get("speed", 0)) and sample[2].get("speed", 0) >= 0), default=0)
        for before, after in zip(nearby, nearby[1:]):
            elapsed = after[0] - before[0]
            if elapsed > 0:
                speed = max(speed, distance_m(coordinates(before[2]), coordinates(after[2])) / elapsed)
        spread = max((distance_m(at, coordinates(sample[2])) for sample in nearby), default=0)
        spread += speed * (max(gap for _, gap in edges) + latest - oldest)
        if record.get("air"):
            spread += AIR_RANGE_M
        accuracy = wigle.accuracy_m(fix)
        if accuracy not in (None, "") and (not finite(accuracy) or accuracy < 0):
            return None, None
        placed = dict(fix)
        if finite(accuracy) and accuracy >= 0:
            placed["accuracy"] = round(accuracy + spread, 1)
        return stamp + middle - samples[selected][0], placed
