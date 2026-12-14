"""The D+ and D- pins of the CardputerZero's top port as a USB port, for a USB board fitted there.

A Cap LoRa-1262 uses the same two pins as GPIO lines, so the cap comes first: the pins are only made a USB port once
it is known that no cap is fitted, and they are GPIO again as soon as one is found.
"""

import threading

from quartermaster.lora import sx1262
from quartermaster.system import hardware


class TopUsb:
    def __init__(self, cap, switch=None, *, reserved=False):
        self.cap, self.switch = cap, switch
        self.reserved = reserved
        self.want = False
        self.on = False
        self.fitted = None          # with LoRa switched off nothing looks for the cap, so one look is made here
        self._probe = None
        self._lock = threading.Lock()

    @property
    def held(self):
        """Wanted, and left off because a Cap LoRa-1262 is fitted."""
        return self.want and not self.on and (self.cap.state == sx1262.FOUND or self.fitted is True)

    def set(self, want):
        self.want = bool(want)
        self.sync()

    def sync(self):
        """Called when the setting changes and every time the cap is looked at."""
        if self.reserved or not getattr(self.cap, "cardputer", True):
            return
        with self._lock:
            state = self.cap.state
            if not self.want:
                target = False
            elif state == sx1262.CHECKING:
                return
            elif state == sx1262.FOUND:
                target = False
            elif state == sx1262.OFF and getattr(self.cap, "cardputer", True):
                if self.fitted is None:
                    if self._probe is None:
                        self._probe = threading.Thread(target=self._look, daemon=True, name="top-usb")
                        self._probe.start()
                    return
                target = not self.fitted
            else:
                target = True
            if target != self.on:
                self.on = target
                (self.switch or hardware.set_top_usb)(target)

    def _look(self):
        fitted = False
        try:
            radio = self.cap.radio()
            try:
                radio.open()
                fitted = True
            finally:
                radio.close()
        except Exception:
            fitted = False
        self.fitted = fitted
        self.sync()

    def wait(self, seconds):
        if self._probe is not None:
            self._probe.join(seconds)
