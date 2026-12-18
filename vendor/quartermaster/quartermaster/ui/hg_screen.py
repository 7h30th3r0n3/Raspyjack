"""HG board status on the two Waveshare displays."""


from quartermaster.system.language import message as ui_message
from quartermaster.ui.gfx import AMBER, MUTED
from quartermaster.ui.screens.base import ListMixin, Screen


class HGStatus(Screen, ListMixin):
    title = "HG HAT"

    def rows(self, app):
        board = app.diy_hat
        active = board is not None and board.enabled
        pending = app.cfg.get("pi_hat", "none") == "hg"
        rows = ["Active: HG HAT" if active else "Active: None"]
        if pending != active:
            rows.append("Next launch: " + ("HG HAT" if pending else "None"))
        if not active:
            return rows, "Select HG HAT in Settings, then relaunch. See the HG setup guide."
        state = board.status()
        sample = state["reading"]
        if sample:
            rows.extend(["Battery: %d%%" % sample["percent"], "Cell: %.3f V" % sample["voltage"],
                         "Charging: " + (ui_message("Yes") if sample["charging"] else ui_message("No")),
                         "External power: " + (ui_message("Yes") if sample["adapter_present"] else ui_message("No")),
                         "USB: " + sample["usb_mode"]])
        rows.append("RTC: " + (state["rtc"] or "Not configured"))
        fix = app.gps.snapshot()
        rows.append("GPS: " + ("Fix" if fix.get("valid") else "Waiting"))
        rows.append("USB Wi-Fi: %d" % sum(bool(a.get("external")) for a in app.hw.adapters))
        note = state["error"] or ("OTG disconnects HAT GPS and Wi-Fi. Use HUB for wardriving."
                                  if sample and sample["usb_mode"] == "OTG" else
                                  "Shut down Linux before power off.")
        return rows, note

    def square(self, ui, c, app):
        rows, note = self.rows(app)
        self.index = min(self.index, len(rows) - 1)
        ui.listing(c, rows, self.index, note, AMBER if app.diy_hat and app.diy_hat.status()["error"] else MUTED)
        return "Up/down scroll · K2 back"

    def handle(self, key, app):
        if self.move(key, len(self.rows(app)[0]), 3):
            return True
        return super().handle(key, app)
