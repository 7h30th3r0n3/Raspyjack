"""Find the closest GPS fix without walking the entire history for each network in a sweep."""

from bisect import bisect_left


class FixIndex:
    """Immutable index for one incoming batch. Ties keep the first fix in the original history."""

    def __init__(self, history):
        first = {}
        for order, (epoch, fix) in enumerate(history):
            first.setdefault(epoch, (order, fix))
        self.times = sorted(first)
        self.fixes = [first[epoch] for epoch in self.times]

    def nearest(self, when):
        if not self.times:
            return None
        at = bisect_left(self.times, when)
        choices = range(max(0, at - 1), min(len(self.times), at + 1))
        index = min(choices, key=lambda i: (abs(self.times[i] - when), self.fixes[i][0]))
        return abs(self.times[index] - when), self.fixes[index][1]
