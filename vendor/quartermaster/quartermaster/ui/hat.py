"""Display and controls on Waveshare's 1.44-inch and 1.3-inch Raspberry Pi LCD HATs."""

import select
import socket
import threading
from contextlib import ExitStack
from functools import partial

from quartermaster.ui.keys import EvdevInput, Key
from quartermaster.ui import orientation


# BCM numbers. Both HATs have the same joystick and three active-low buttons.
BUTTONS = {6: "UP", 19: "DOWN", 5: "LEFT", 26: "RIGHT", 13: "ENTER",
           21: "ENTER", 20: "ESC", 16: "HAT_HOME"}
STICK = (6, 19, 5, 26)
HELD = 0x80
HOME_PIN = 16
ACTION_HOLD = 0.6


class HatDisplay:
    def __init__(self, profile):
        if profile not in ("st7735-128", "st7789-240"):
            raise ValueError("Unknown Waveshare display profile: %s" % profile)
        self.profile = profile
        self.rotation = 0
        self._last = None
        try:
            import RPi.GPIO as gpio
            from spidev import SpiDev
            from luma.core.interface.serial import spi
            from luma.lcd.device import st7735, st7789

            with ExitStack() as opened:
                self._resources = opened
                gpio.setmode(gpio.BCM)
                # Scope cleanup to the display; the button reader owns different pins.
                opened.callback(gpio.cleanup, [25, 27, 24])
                bus = SpiDev()
                opened.callback(bus.close)
                small = profile == "st7735-128"
                serial = spi(spi=bus, gpio=gpio, port=0, device=0, gpio_DC=25, gpio_RST=27,
                             reset_hold_time=0.1, reset_release_time=0.12,
                             bus_speed_hz=8000000 if small else 32000000)
                controller = st7735 if small else st7789
                side = 128 if small else 240
                options = dict(width=side, height=side, gpio=gpio, gpio_LIGHT=24, active_low=False)
                if small:
                    # With the joystick at the left the ST7735S glass starts at column 1, row 2.
                    options.update(h_offset=1, v_offset=2, bgr=True)

                class Panel(controller):
                    # Luma registers this hook before initialization finishes. Use the same
                    # idempotent cleanup as the launcher, even if the controller fails to start.
                    cleanup = staticmethod(self.close)

                self.panel = Panel(serial, **options)
                opened.callback(self.panel.backlight, False)
                self.width, self.height = self.panel.size
                self._resources = opened.pop_all()
        except Exception as exc:
            raise OSError("Cannot open %s on SPI0 CE0: %s" % (profile, exc)) from exc

    def show(self, img):
        """Send the frame, unless the panel shows it already."""
        if img.size != (self.width, self.height):
            raise ValueError("Expected a native %dx%d frame" % (self.width, self.height))
        frame = img if img.mode == "RGB" else img.convert("RGB")
        data = frame.tobytes()
        if data == self._last:
            return
        self._last = None
        self.panel.display(orientation.frame(frame, self.rotation))
        self._last = data

    def set_rotation(self, angle):
        self.rotation = orientation.checked(angle)
        self._last = None

    def close(self):
        self._resources.close()


class HatInput:
    """Deliver button presses even while a frame is being drawn, alongside USB keyboard events."""

    def __init__(self):
        self.rotation = 0
        try:
            from gpiozero import Button, DigitalInputDevice

            with ExitStack() as opened:
                self.keyboard = EvdevInput()
                opened.callback(self.keyboard.close)
                self._read, self._write = socket.socketpair()
                opened.callback(self._read.close)
                opened.callback(self._write.close)
                self._read.setblocking(False)
                self._write.setblocking(False)
                self._home_lock = threading.Lock()
                self._home_pending = False
                for pin in BUTTONS:
                    if pin == HOME_PIN:
                        button = Button(pin, pull_up=True, bounce_time=0.04, hold_time=ACTION_HOLD, hold_repeat=False)
                        opened.callback(button.close)
                        button.when_activated = self._home_down
                        button.when_held = partial(self._home_finish, True)
                        button.when_deactivated = partial(self._home_finish, False)
                        continue
                    elif pin in STICK:
                        button = Button(pin, pull_up=True, bounce_time=0.04, hold_time=0.4, hold_repeat=True)
                        button.when_held = partial(self._pressed, pin | HELD)
                    else:
                        button = DigitalInputDevice(pin, pull_up=True, bounce_time=0.04)
                    opened.callback(button.close)
                    button.when_activated = partial(self._pressed, pin)
                self._resources = opened.pop_all()
        except Exception as exc:
            raise OSError("Cannot open the Waveshare joystick and buttons: %s" % exc) from exc

    def _home_down(self):
        with self._home_lock:
            self._home_pending = True

    def _home_finish(self, held):
        # gpiozero reports hold and release on separate threads. Send just one.
        with self._home_lock:
            if self._home_pending:
                self._home_pending = False
                self._pressed(HOME_PIN | HELD if held else HOME_PIN)

    def _pressed(self, pin):
        try:
            self._write.send(bytes([pin]))
        except OSError:
            # Input can be discarded when the socket is full or the app is closing.
            pass

    def _read_buttons(self):
        try:
            return self._read.recv(4096)
        except BlockingIOError:
            return b""

    def poll(self, timeout):
        ready, _, _ = select.select([self._read, *self.keyboard.devices], [], [], timeout)
        keys = []
        if self._read in ready:
            ready.remove(self._read)
            keys = [Key("TAB") if pin == (HOME_PIN | HELD) else Key(BUTTONS[pin & ~HELD], repeat=bool(pin & HELD))
                    for pin in self._read_buttons()]
            keys = [orientation.button(key, self.rotation) for key in keys]
        if ready:
            keys.extend(self.keyboard.poll(0))
        return keys

    def set_rotation(self, angle):
        self.rotation = orientation.checked(angle)

    def flush(self):
        with self._home_lock:
            self._home_pending = False
        while self._read_buttons():
            pass
        self.keyboard.flush()

    def close(self):
        self._resources.close()
