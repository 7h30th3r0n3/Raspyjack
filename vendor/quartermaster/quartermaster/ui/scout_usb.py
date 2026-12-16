"""CardputerZero only. Read the firmware identity of one detached Scout."""

import threading

from quartermaster.nodes import scout_usb
from quartermaster.ui.gfx import GOLD, GREEN, MUTED, TEXT, W, font
from quartermaster.ui.screens import TOP, ListMixin, Screen, empty_state


def _blocked(app):
    if not app.cardputer or not app.nodes.allow_scout:
        return "CardputerZero only"
    return app.flash_blocked() or ("Wait for flashing to finish" if app.flashing() else "")


class ScoutUSB(Screen, ListMixin):
    title = "SCOUT USB"
    refresh = 0.5
    VISIBLE = 3

    def __init__(self):
        self.index = self.top = 0
        self.ports = []
        self.selected = self.status = self.worker = None
        self.error = ""
        self.cancel = threading.Event()

    def hints(self, app):
        if self.worker:
            return [("Esc", "Cancel")]
        if self.selected or self.error:
            return [("OK", "Ports"), ("Esc", "Back")]
        if self.ports:
            return [("OK", "Select"), ("F/X", "Move"), ("Esc", "Back")]
        return super().hints(app)

    def handle(self, key, app):
        if self.worker:
            return super().handle(key, app)
        if self.selected or self.error:
            if key == "ENTER" and not key.repeat:
                self.selected = self.status = None
                self.error = ""
                return True
            return super().handle(key, app)
        if self.move(key, len(self.ports), self.VISIBLE):
            return True
        if key == "ENTER" and not key.repeat and self.ports:
            target = self.ports[self.index]
            if _blocked(app):
                return True
            if target.version:
                self.selected = target
            else:
                app.confirm("Check %s?" % target.name,
                            "Continue only if this is your detached Scout on USB power alone. "
                            "Read firmware details without flashing.",
                            "Check", lambda: self._start(app, target))
            return True
        return super().handle(key, app)

    def _start(self, app, target):
        if app.screen is not self or self.cancel.is_set() or self.worker or _blocked(app):
            return
        self.selected = target

        def finish(status, error):
            if not self.cancel.is_set():
                self.worker = None
                self.status, self.error = status, error
                app.dirty = True

        def run():
            status, error = None, ""
            try:
                status = scout_usb.check(app.nodes, target, self.cancel.is_set)
            except scout_usb.CheckError as exc:
                error = str(exc)
            except Exception:
                # Serial backends may include private USB descriptors in errors.
                error = "Could not read device details"
            if not self.cancel.is_set():
                app.call_soon(lambda: finish(status, error))

        self.worker = threading.Thread(target=run, name="scout-usb", daemon=True)
        self.worker.start()

    def closed(self, app):
        self.cancel.set()
        if self.worker:
            self.worker.join(0.35)

    def render(self, c, app):
        if self.worker:
            return empty_state(c, "chip", "Checking " + self.selected.name, "Reading firmware details over USB.")
        if self.error:
            return empty_state(c, "chip", "Check incomplete", self.error)
        if self.selected:
            return self._details(c, app)
        blocked = _blocked(app)
        if blocked:
            self.ports = []
            return empty_state(c, "chip", "Check unavailable", blocked)
        previous = self.ports[self.index] if self.ports else None
        self.ports = scout_usb.targets(app.nodes, app.hw.serial_ports)
        if previous in self.ports:
            self.index = self.ports.index(previous)
        self.clamp(len(self.ports), self.VISIBLE)
        if not self.ports:
            return self._no_port(c, app.gps.snapshot())
        c.text((10, TOP + 2), "Select your Scout’s USB port", font("bold", 12), TEXT)
        c.text((10, TOP + 19), "Unsure which port? Unplug other ESP32 boards.", font("ui", 10), MUTED)
        for i in range(self.top, min(len(self.ports), self.top + self.VISIBLE)):
            item = self.ports[i]
            y = TOP + 36 + (i - self.top) * 22
            if i == self.index:
                c.select(y, 21)
            c.text((12, y + 4), item.name, font("mono", 10), TEXT, width=92)
            word = "Quartermaster " + item.version if item.version else "Check firmware"
            c.text((110, y + 4), word, font("bold", 10), GREEN if item.version else GOLD, width=W - 123)
        self.scrollbar(c, len(self.ports), self.VISIBLE, y0=TOP + 36, y1=TOP + 101)
        c.text((10, TOP + 106), "USB power only. Detach before connecting.", font("bold", 10), GOLD)
        c.text((10, TOP + 120), "This check keeps the installed firmware.", font("ui", 9), MUTED)

    @staticmethod
    def _no_port(c, fix):
        # A host fix may come from any receiver. It cannot identify a Scout.
        gps = "Locked" if fix.get("valid") else "No fix"
        c.text((10, TOP + 3), "GPS and C5 use separate links", font("bold", 12), TEXT)
        c.text((10, TOP + 29), "Host GPS", font("ui", 11), MUTED)
        c.text((112, TOP + 29), gps, font("bold", 11), GREEN if fix.get("valid") else MUTED)
        c.text((10, TOP + 48), "Scout C5", font("ui", 11), MUTED)
        c.text((112, TOP + 48), "No available USB port", font("bold", 11), GOLD)
        c.text((10, TOP + 77), "The top connector can supply GPS.", font("ui", 10), TEXT)
        c.text((10, TOP + 92), "For GPIO, choose Top connector in Scout Cap.", font("ui", 10), TEXT)
        c.text((10, TOP + 115), "Power off and detach before connecting USB.", font("bold", 10), GOLD)

    def _details(self, c, app):
        target, status = self.selected, self.status
        if target not in scout_usb.targets(app.nodes, app.hw.serial_ports):
            return empty_state(c, "chip", "USB connection changed", "Return to the port list and select your Scout.")
        c.text((10, TOP + 2), "Pingequa Scout Cap", font("bold", 13), TEXT)
        c.text_right(W - 10, TOP + 4, target.name, font("mono", 10), MUTED)
        if target.version:
            rows = [("Firmware", "Quartermaster Node"), ("Version", target.version), ("Link", "USB node")]
            note = "Read from the existing node connection."
        else:
            rows = [("Firmware", "Pingequa " + status.version), ("Hardware", status.hardware)]
            if status.revision:
                rows.append(("Revision", status.revision))
            if status.uart:
                rows.append(("UART TX", "Quiet at idle" if status.uart == "QUIET_HIZ" else "Active"))
            if status.uptime_ms is not None:
                rows.append(("Uptime", "%d s" % (status.uptime_ms // 1000)))
            if status.free_heap is not None:
                rows.append(("Free memory", "%d KiB" % (status.free_heap // 1024)))
            note = "USB status only. No Quartermaster node link."
        for i, (label, value) in enumerate(rows):
            y = TOP + 25 + i * 15
            c.text((10, y), label, font("ui", 10), MUTED)
            c.text((101, y), value, font("mono", 10), GREEN if i == 0 else TEXT, width=W - 111)
        c.text((10, TOP + 119), note, font("ui", 10), GOLD)
