"""The LoRa radio Quartermaster uses: the Cap LoRa-1262, or a USB LoRa stick when no cap is found.

It stands where the cap stood before, with the same state, found, start, look_again, wait and radio, so the wardrive,
the LoRa screen and the Hardware screen use either one alike. One radio is used at a time and the cap comes first:
with a cap fitted nothing changes, and a stick is never even opened. radio() is asked again each time a listener
opens its radio, so when one is pulled out during a wardrive, the listener goes on with the other once it is there.

A USB device that did not answer as a LoRa radio is not opened again until it is plugged in again, and a second stick
behind it is used in its place. While no radio answers, a listener tries the cap and the stick in turn, starting with
the one that answered last. A cap that misses one answer is opened again first: only two misses in a row hand the
turn to a stick, and a cap that answers again is found again.
What the screens say is about the radio that answered last while one listens.

Sticks are used on the CardputerZero only, as the cap is: a DIY Pi has no LoRa settings, screens or mesh files.
"""

import threading
import time

from quartermaster.lora import sx1262, usbstick

SCAN_SECONDS = 2.0
CAP_SETTLE_SECONDS = 15.0       # a cap that dies sooner than this after it opened has not really come back


class Lora:
    _OWN = frozenset(("cap", "_find", "_radio_class", "clock", "stick", "stick_state", "_wanted", "_failed",
                      "_answered", "_cap_turn", "_cap_misses", "_cap_since", "_cap_counted", "_opened", "_last_stick", "_deferred", "_scanned", "_looked", "_thread", "_lock", "usb_supported", "source"))

    def __init__(self, cap, find=None, radio_class=None, clock=time.monotonic, *, usb_supported=None):
        self.cap = cap
        self.usb_supported = bool(usb_supported)
        self.source = "auto"
        self._find = find or usbstick.find
        self._radio_class = radio_class or usbstick.UsbRadio
        self.clock = clock
        self.stick = None
        self.stick_state = sx1262.ABSENT
        self._wanted = True
        self._failed = set()        # sticks that did not answer as a LoRa radio, until they are plugged in again
        self._answered = set()      # sticks that answered once, so a later miss is never taken for "not a radio"
        self._cap_turn = False      # the cap is handed out next: it answered last, or the stick just failed to open
        self._cap_misses = 0        # the cap's failed opens in a row: one alone never gives it up for a stick
        self._cap_since = None      # when the cap last opened
        self._cap_counted = False   # the cap's going since it last opened is counted as a miss
        self._opened = None         # which radio answered last while something listens: "cap", "stick" or None
        self._last_stick = None     # the stick that answered last while something listens, even once pulled out
        self._deferred = False      # the stick waited for the cap's first look
        self._scanned = None
        self._looked = None
        self._thread = None
        self._lock = threading.Lock()
        self._scan()

    def __getattr__(self, name):
        # Anything else is the cap's, as before.
        if name == "cap":
            raise AttributeError(name)
        return getattr(self.cap, name)

    def __setattr__(self, name, value):
        if name in self._OWN or isinstance(getattr(type(self), name, None), property):
            object.__setattr__(self, name, value)
        else:
            setattr(self.cap, name, value)

    def _usable(self, stick):
        return stick is not None and stick[:3] not in self._failed

    def _scan(self, force=True):
        """The stick plugged in now, from sysfs, read at most every SCAN_SECONDS unless forced. The first one that has
        not failed is the one used. Another stick, or the same one plugged in again, is looked at afresh."""
        if not self.cardputer and not self.usb_supported:
            self.stick = None
            return None
        now = self.clock()
        if force or self._scanned is None or now - self._scanned >= SCAN_SECONDS:
            self._scanned = now
            try:
                sticks = self._find()
            except Exception:
                sticks = []
            present = {stick[:3] for stick in sticks}
            self._failed &= present
            self._answered &= present
            usable = [stick for stick in sticks if stick[:3] not in self._failed]
            before, stick = self.stick, (usable or sticks or [None])[0]
            if (before and before[:3]) != (stick and stick[:3]):
                if self.stick_state != sx1262.OFF:
                    self.stick_state = sx1262.ABSENT
                self._looked = None
            self.stick = stick
        return self.stick

    @property
    def kind(self):
        """'stick' when a stick is the radio in use or to be used, else 'cap'. The cap's own state, whatever it is,
        comes first unless it is plainly not there; a stick that did not answer is as good as not there."""
        if self.source != "auto":
            return "stick" if self.source == "usb" else "cap"
        if self.cap.state in (sx1262.FOUND, sx1262.CHECKING, sx1262.OFF):
            return "cap"
        if self._opened == "stick":
            return "stick"      # it listened last: pulled out, it is still the radio the listener waits for
        if not self._usable(self.stick) or self._opened == "cap":
            return "cap"
        return "stick"      # the cap cannot listen, whatever the reason, and a stick may

    @property
    def stick_failed(self):
        """A USB device is plugged in that did not answer as a LoRa radio, and no other stick is there."""
        return self.stick is not None and not self._usable(self.stick)

    def wants_look(self):
        """Whether a look for a radio plugged in later can find something: the cap is not there, or the stick in
        use was not found."""
        if self.source == "usb":
            return self._wanted and self.stick_state == sx1262.ABSENT
        return self._wanted and (self.cap.state == sx1262.ABSENT or
                                 (self.kind == "stick" and self.stick_state == sx1262.ABSENT))

    @property
    def label(self):
        if self.kind == "stick":
            return usbstick.label(self.stick or self._last_stick)
        return "LoRa cap" if self.cardputer else "USB LoRa"

    @property
    def cardputer(self):
        """Whether a LoRa radio can be here: on a CardputerZero, the cap or a stick."""
        return bool(getattr(self.cap, "cardputer", True))

    @cardputer.setter
    def cardputer(self, value):
        self.cap.cardputer = value

    @property
    def state(self):
        return self.stick_state if self.kind == "stick" else self.cap.state

    @state.setter
    def state(self, value):
        if self.kind == "stick":
            self.stick_state = value
        else:
            self.cap.state = value

    @property
    def found(self):
        return self.state == sx1262.FOUND

    def start(self, wanted=True):
        self._wanted = wanted
        self.cap.start(wanted)
        if not wanted:
            self.stick_state = sx1262.OFF
            return
        if self.stick_state == sx1262.OFF:
            self.stick_state = sx1262.ABSENT
        # While the cap is looked for, or once it is found, the stick is left alone: it is looked at only once the
        # cap turns out not to be there, by look_again.
        stick = self._scan()
        self._deferred = stick is not None and self.cap.state == sx1262.CHECKING
        if self.source != "cap" and stick is not None and (self.source == "usb" or
                                                         self.cap.state not in (sx1262.FOUND, sx1262.CHECKING)):
            self._look_stick(at_start=True)

    def _look_stick(self, at_start=False):
        stick = self.stick
        if not self._usable(stick):
            return False
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return False
            if not at_start and self._looked is not None and \
                    self.clock() - self._looked < sx1262.LOOK_AGAIN_SECONDS:
                return False
            self._looked = self.clock()
            if at_start and self.kind == "stick":
                # A stick plugged in later stays ABSENT while it is looked at, as the cap does, so that it is
                # announced once it is found.
                self.stick_state = sx1262.CHECKING
            self._thread = threading.Thread(target=self.look_stick, args=(stick,), daemon=True, name="lora-stick")
            self._thread.start()
        return True

    def look_stick(self, stick):
        """Open the stick and let it go again. The answer is given only once it is let go."""
        radio, result, not_lora = self._radio_class(stick), sx1262.ABSENT, False
        try:
            radio.open()
            result = sx1262.FOUND
        except usbstick.NotLora:
            not_lora = True
        except sx1262.RadioError as exc:
            result = str(exc) if str(exc) in sx1262.WORDS else sx1262.ABSENT
        except Exception:
            result = sx1262.ABSENT
        finally:
            try:
                radio.close()
            except Exception:
                pass
        if result == sx1262.FOUND:
            self._answered.add(stick[:3])
        elif not_lora and stick[:3] not in self._answered:
            # It did not answer as a LoRa radio. It is not opened again until it is plugged in again.
            self._failed.add(stick[:3])
        self._looked = self.clock()
        current = self.stick
        if self._wanted and current is not None and current[:3] == stick[:3]:
            self.stick_state = result

    def look_again(self):
        """A cap or stick plugged in after the start is found within a few seconds. Only what was not found is looked
        for again, and only while nothing listens: the callers make sure of that, as for the cap."""
        if not self._wanted:
            return False
        if self.source != "usb" and self.cap.look_again():
            return True
        if self.source == "cap":
            return False
        if self._scan(force=False) is None:
            return False
        if self.stick_state == sx1262.ABSENT and self.kind == "stick":
            # The first look at a stick that waited for the cap's own first look is part of the start.
            deferred, self._deferred = self._deferred, False
            return self._look_stick(at_start=deferred)
        return False

    def refresh(self):
        """Notice a stick pulled out or swapped while nothing listens, so the screens say so. Only sysfs is read.
        Nothing listens, so no radio is the one that answered last any more."""
        self._opened, self._last_stick, self._cap_turn, self._cap_misses = None, None, False, 0
        self._cap_since, self._cap_counted = None, False
        if self.cap.state in (sx1262.FOUND, sx1262.OFF):
            self._deferred = False      # the cap's first look is over: a later look at a stick is not the start's
        self._scan(force=False)

    def wait(self, seconds):
        deadline = time.monotonic() + seconds
        getattr(self.cap, "wait", lambda seconds: None)(seconds)
        thread = self._thread
        if thread is not None:
            thread.join(max(0.0, deadline - time.monotonic()))

    def radio(self):
        """A new radio for a listener to open: the cap when it was found, or when there is no stick that may still
        answer, otherwise the stick. After a stick failed to open, the cap is tried next, then the stick again."""
        if self.source == "cap":
            return self._watched(self.cap.radio(), None)
        if self.source == "usb":
            stick = self._scan()
            return self._watched(self._radio_class(stick), stick) if self._usable(stick) else _AbsentRadio()
        if self.cap.found:
            return self._watched(self.cap.radio(), None)
        stick = self._scan()
        if (self._opened == "cap" and self.cap.state == sx1262.ABSENT and self._usable(stick) and
                not self._cap_counted):
            # The cap opened last and has gone again. One that listened for a while starts again from no misses,
            # as a cap pulled off does. One that died straight after it opened has missed, so a cap that opens and
            # dies, again and again, does not keep a good stick waiting.
            self._cap_counted = True
            if self._cap_since is not None and self.clock() - self._cap_since >= CAP_SETTLE_SECONDS:
                self._cap_misses = 0
            else:
                self._cap_misses += 1
            if self._cap_misses >= 2:
                self._cap_turn = False
        if not self.cardputer and self.usb_supported:
            # A USB-only host must never fall back to Cardputer GPIO/SPI, including
            # between an unplug and the listener's next recovery attempt.
            return self._watched(self._radio_class(stick), stick) if self._usable(stick) else _AbsentRadio()
        if not self._usable(stick) or self._cap_turn:
            return self._watched(self.cap.radio(), None)
        return self._watched(self._radio_class(stick), stick)

    def _watched(self, radio, stick):
        """The radio a listener opens, telling this what came of opening it: which one answered, and which one is
        handed out next if it did not."""
        opener = getattr(radio, "_open_untold", None) or radio.open
        radio._open_untold = opener

        def open_and_tell(*args, **kwargs):
            try:
                opened = opener(*args, **kwargs)
            except Exception as exc:
                word = str(exc) if isinstance(exc, sx1262.RadioError) and str(exc) in sx1262.WORDS else sx1262.ABSENT
                if stick is None:
                    # One miss can be a hiccup on the bus: the cap is opened again first. Only a second miss in a
                    # row hands the turn to a stick.
                    self._cap_misses += 1
                    self._cap_turn = self._cap_misses < 2 and (self._opened == "cap" or
                                                               self.cap.state == sx1262.FOUND)
                    if (word == sx1262.ABSENT and self._cap_misses >= 2 and self.cap.state == sx1262.FOUND and
                            self._usable(self._scan(force=False))):
                        # The cap is gone though nothing noticed while nothing listened: the stick is next. Sysfs
                        # is read again, for a stick plugged in during the wardrive.
                        self.cap.state = sx1262.ABSENT
                    if word != sx1262.ABSENT and self._opened == "stick":
                        # The stick listened last and is what the listener waits for: the cap's own reason
                        # changes nothing for it, so it goes on looking at the pace of a radio pulled out.
                        raise sx1262.RadioError(sx1262.ABSENT) from None
                    raise
                self._cap_turn = True
                if isinstance(exc, usbstick.NotLora) and stick[:3] not in self._answered:
                    self._failed.add(stick[:3])
                if word != sx1262.ABSENT and self._opened == "cap":
                    # The cap answered last and is what the listener waits for: a stick it cannot have changes
                    # nothing for it, so it goes on looking for the cap as often as before.
                    if self.stick is not None and self.stick[:3] == stick[:3]:
                        self.stick_state = word
                    raise sx1262.RadioError(sx1262.ABSENT) from None
                if (word != sx1262.ABSENT and self._opened == "stick" and self._last_stick is not None and
                        self._last_stick.port == stick.port):
                    # The stick that listened last, plugged in again, may say "no permission" until udev has
                    # caught up: it is looked for again soon, and the screens say why meanwhile.
                    if self.stick is not None and self.stick[:3] == stick[:3]:
                        self.stick_state = word
                    raise sx1262.RadioError(sx1262.ABSENT) from None
                raise
            if stick is None:
                # Its misses are forgotten only once it has listened for a while: see radio().
                self._cap_since = self.clock()
                self._opened, self._cap_turn, self._cap_counted = "cap", True, False
                if self.cap.state not in (sx1262.FOUND, sx1262.OFF, sx1262.CHECKING):
                    # It answered: whatever took it for gone was wrong, or it is back.
                    self.cap.state = sx1262.FOUND
            else:
                self._answered.add(stick[:3])
                self._opened, self._last_stick, self._cap_turn, self._cap_misses = "stick", stick, False, 0
                if self._wanted and self.stick is not None and self.stick[:3] == stick[:3]:
                    self.stick_state = sx1262.FOUND
            return opened
        radio.open = open_and_tell
        return radio


class _AbsentRadio:
    def open(self, *args, **kwargs):
        raise sx1262.RadioError(sx1262.ABSENT)

    def close(self):
        pass
