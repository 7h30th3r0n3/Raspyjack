"""An explicit, cancellable host check for HackRF One / Pro and HRF mode."""

import threading

from quartermaster.sdr import hackrf_check
from quartermaster.system import faults
from quartermaster.system.language import message as ui_message
from quartermaster.ui import stick_screens
from quartermaster.ui.gfx import AMBER, GREEN, MUTED
from quartermaster.ui.screens import Details


class HackRFCheck(Details):
    refresh = 0.5

    def __init__(self):
        super().__init__("HackRF")
        self.result = None
        self.worker = None
        self.error = ""
        self.cancel = threading.Event()

    def hints(self, app):
        return [("OK", ui_message("Check again") if self.result else ui_message("Check")),
                ("F/X", ui_message("Scroll")), ("Esc", ui_message("Back"))]

    def begin(self, app):
        if self.worker is not None or self.cancel.is_set():
            return
        if stick_screens.scanning(app) or app.sky is not None:
            return app.toast(ui_message("Close the active radio session first"), AMBER, 4)
        serial = app.cfg.get("adsb_hackrf_serial", "")
        self.error = ""
        self.result = None

        def finish(result, error):
            if not self.cancel.is_set():
                self.result, self.error, self.worker = result, error, None
                app.dirty = True

        def run():
            result, error = None, ""
            try:
                result = hackrf_check.inspect(serial, cancelled=self.cancel.is_set)
            except Exception:
                faults.note("Checking HackRF host tools")
                error = ui_message("Host check failed")
            if not self.cancel.is_set():
                app.call_soon(lambda: finish(result, error))

        try:
            worker = threading.Thread(target=run, daemon=True, name="hackrf-check")
            self.worker = worker
            worker.start()
        except RuntimeError:
            self.worker = None
            self.error = ui_message("Host check failed")

    def rows(self, app):
        rows = [("", ui_message("Host tools only. No receiver is opened."), MUTED)]
        if self.worker is not None:
            return rows + [(ui_message("Status"), ui_message("Checking…"))]
        if self.error:
            return rows + [(ui_message("Status"), self.error, AMBER)]
        if self.result is None:
            return rows + [(ui_message("Status"), ui_message("Not checked yet")),
                           ("HackRF", ui_message("Use HackRF USB mode on a PortaPack H4M / H4M Pro."))]
        result = self.result
        rows += [(ui_message("Status"), ui_message("Host checks passed; reception not tested.") if result["ready"] else
                  ui_message("Check incomplete"), GREEN if result["ready"] else AMBER)]
        for check in result["checks"]:
            name = {"Receiver": ui_message("Receiver"), "USB": "USB", "Status": ui_message("Status"),
                    "Software": ui_message("Software")}[check["name"]]
            detail = {"OK": ui_message("OK"), "Quartermaster reservation available": ui_message("Quartermaster reservation available"),
                      "Not checked": ui_message("Not checked"), "Check cancelled": ui_message("Check cancelled"),
                      "Check unavailable": ui_message("Check unavailable"), "Host check failed": ui_message("Host check failed")}
            rows.append((name, detail.get(check["detail"], stick_screens.receiver_words(check["detail"])),
                         GREEN if check["ok"] else AMBER))
        if result["device"] is not None:
            rows.append((ui_message("Serial"), result["device"]["serial"]))
        rows += [(ui_message("Spectrum"), ui_message("Installed") if result["spectrum"] else ui_message("Not installed")),
                 ("", ui_message("Check USB mode, permissions, host tools and USB power. No measurement was made."), MUTED)]
        return rows

    def handle(self, key, app):
        if key == "ENTER" and not key.repeat:
            self.begin(app)
            return True
        return super().handle(key, app)

    def closed(self, app):
        self.cancel.set()
