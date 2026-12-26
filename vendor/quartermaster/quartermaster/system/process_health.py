"""Bounded Linux process measurements, without identifiers or periodic disk writes."""

from pathlib import Path
import math
import threading
import time

SAMPLE_SECONDS = 5.0
STATUS = Path("/proc/self/status")


def measure():
    """Read this process only. Optional diagnostics must not stop a recording."""
    try:
        import resource
        with STATUS.open("r", encoding="ascii") as source:
            text = source.read(65537)
        if len(text) > 65536:
            return {}
        values = {}
        names = {"VmRSS": "rss_bytes", "VmHWM": "peak_rss_bytes", "VmSwap": "swap_bytes"}
        for line in text.splitlines():
            key, _, value = line.partition(":")
            if key not in names:
                continue
            parts = value.split()
            if len(parts) != 2 or parts[1] != "kB" or not parts[0].isascii() or not parts[0].isdecimal():
                return {}
            values[names[key]] = int(parts[0]) * 1024
        if set(values) != set(names.values()):
            return {}
        usage = resource.getrusage(resource.RUSAGE_SELF)
        cpu = usage.ru_utime + usage.ru_stime
        if not math.isfinite(cpu) or cpu < 0 or usage.ru_majflt < 0:
            return {}
        values.update(cpu_seconds=cpu, major_faults=usage.ru_majflt)
        return values
    except (ImportError, OSError, ValueError, AttributeError):
        return {}


class ProcessHealth:
    """At most one proc read per interval; retain one snapshot, never a history."""

    def __init__(self, clock=time.monotonic, reader=measure):
        self.clock, self.reader = clock, reader
        self.lock = threading.Lock()
        self.next_sample = float("-inf")
        self.first = None
        self.latest = {}
        self.finished = False
        self.snapshot()

    def snapshot(self, *, finish=False):
        with self.lock:
            now = self.clock()
            if not self.finished and (finish or now >= self.next_sample):
                self.next_sample = now + SAMPLE_SECONDS
                try:
                    sample = self.reader()
                except (OSError, ValueError):
                    sample = {}
                if sample:
                    if self.first is None:
                        self.first = dict(sample)
                    self.latest = dict(sample, samples=self.latest.get("samples", 0) + 1,
                                       peak_sampled_swap_bytes=max(sample["swap_bytes"],
                                                                  self.latest.get("peak_sampled_swap_bytes", 0)),
                                       cpu_seconds=max(0.0, sample["cpu_seconds"] - self.first["cpu_seconds"]),
                                       major_faults=max(0, sample["major_faults"] - self.first["major_faults"]))
                if finish:
                    self.finished = True
            return dict(self.latest)
