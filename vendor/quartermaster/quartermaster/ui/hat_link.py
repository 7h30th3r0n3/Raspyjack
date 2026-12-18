"""RaspyJack-owned Waveshare display and buttons, over a private inherited socket.

The parent already has the LCD configured. Send exactly one native RGB image
per frame and read one byte per logical button press (bit 7 means repeat).
No GPIO, SPI, filesystem socket, network listener or display mirror is needed.
"""

import os
import select
import socket
import threading

from quartermaster.ui.keys import EvdevInput, Key
from quartermaster.ui import orientation


ENV = "QUARTERMASTER_HAT_FD"
BUTTONS = ("UP", "DOWN", "LEFT", "RIGHT", "ENTER", "ESC", "TAB", "HAT_HOME")


class HatLink:
    def __init__(self, profile):
        self.profile = profile
        self.rotation = 0
        self.width = self.height = {"st7735-128": 128, "st7789-240": 240}[profile]
        try:
            fd = int(os.environ.pop(ENV))
            if fd < 3:
                raise ValueError
        except ValueError as exc:
            raise OSError("Invalid HAT connection") from exc
        self.link = socket.socket(fileno=fd)
        try:
            if self.link.family != socket.AF_UNIX or self.link.type != socket.SOCK_STREAM:
                raise OSError("Expected a local HAT connection")
            self.link.getpeername()
            self.link.set_inheritable(False)
            self.link.settimeout(5)
            self.keyboard = EvdevInput()
        except Exception:
            self.link.close()
            raise
        self._last = None
        self._lock = threading.Lock()

    def show(self, img):
        if img.size != (self.width, self.height):
            raise ValueError("Expected a native Waveshare frame")
        frame = orientation.frame(img if img.mode == "RGB" else img.convert("RGB"), self.rotation).tobytes()
        with self._lock:
            if self._last != frame:
                try:
                    self.link.sendall(frame)
                except OSError:
                    # A partial write cannot be retried on a fixed-size stream.
                    self.link.close()
                    raise
                self._last = frame

    def poll(self, timeout):
        ready, _, _ = select.select([self.link, *self.keyboard.devices], [], [], timeout)
        keys = []
        if self.link in ready:
            ready.remove(self.link)
            data = self.link.recv(256)
            if not data:
                raise OSError("RaspyJack closed the display")
            for byte in data:
                index = byte & 127
                if index < len(BUTTONS) and (byte < 128 or index < 4):
                    keys.append(orientation.button(Key(BUTTONS[index], repeat=bool(byte & 128)), self.rotation))
        if ready:
            keys.extend(self.keyboard.poll(0))
        return keys

    def set_rotation(self, angle):
        with self._lock:
            self.rotation = orientation.checked(angle)
            self._last = None

    def flush(self):
        while select.select([self.link], [], [], 0)[0]:
            if not self.link.recv(256):
                raise OSError("RaspyJack closed the display")
        self.keyboard.flush()

    def close(self):
        self.link.close()
        self.keyboard.close()
