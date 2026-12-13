"""An internet-synchronized clock for chat on radios without GPS. No changes to the system clock."""

import subprocess
import threading
import time

from quartermaster.logbook.wigle import MIN_EPOCH


class MessageClock:
    """Cache the OS's synchronization status; never wait for a subprocess on the UI or radio thread."""

    def __init__(self, query=None, clock=time.time, monotonic=time.monotonic):
        self.query = query or self._query
        self.clock, self.monotonic = clock, monotonic
        self._lock = threading.Lock()
        self._worker = None
        self._checked = None
        self._ready = False

    @staticmethod
    def _query():
        try:
            result = subprocess.run(["timedatectl", "show", "--property=NTPSynchronized", "--value"],
                                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                    timeout=1, check=False, text=True)
            return result.returncode == 0 and result.stdout.strip() == "yes"
        except (OSError, subprocess.TimeoutExpired):
            return False

    def now(self):
        with self._lock:
            age = None if self._checked is None else self.monotonic() - self._checked
            if (age is None or age >= 30) and (self._worker is None or not self._worker.is_alive()):
                self._worker = threading.Thread(target=self._check, daemon=True, name="lora-clock")
                self._worker.start()
            ready = self._ready and age is not None and 0 <= age < 60
        stamp = self.clock()
        return int(stamp) if ready and stamp >= MIN_EPOCH else None

    def _check(self):
        try:
            ready = self.query() is True
        except Exception:
            ready = False
        with self._lock:
            self._ready, self._checked = ready, self.monotonic()


MESSAGE_CLOCK = MessageClock()
