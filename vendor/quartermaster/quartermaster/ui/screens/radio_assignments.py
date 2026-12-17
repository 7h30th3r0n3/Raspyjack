"""Choose a physical host radio, then an optional scan assignment."""

from quartermaster.system import radio_choices
from quartermaster.ui.gfx import AMBER, FAINT, GOLD, MUTED, TEXT, W, font
from quartermaster.ui.screens.base import TOP, ListMixin, Screen, empty_state
from quartermaster.ui.screens.dialogs import Picker


def locked(app):
    return app.wardriving or app.recon_running


def choose_radio(app, radio):
    if locked(app):
        app.toast("Stop scanning before changing radio assignments", AMBER)
        return
    identity = radio.get("radio_id", "")
    if not identity:
        app.toast("This radio has no stable identity yet", AMBER)
        return
    if radio.get("unplugged"):
        choices = [("auto", "Auto", "Remove this saved assignment")]
    elif identity.startswith("wifi:"):
        choices = radio_choices.wifi_options(radio)
    else:
        choices = [("auto", "Auto", "Keep the existing Bluetooth radio setting"),
                   ("selected", "Use this radio", "Use only this host controller; nodes keep their settings"),
                   ("off", "Disabled", "Leave this controller out of host Bluetooth scans")]

    def save(value):
        if locked(app):
            return app.toast("Stop scanning before changing radio assignments", AMBER)
        try:
            updated = radio_choices.changed(app.cfg, radio, value)
        except ValueError as exc:
            return app.toast(str(exc), AMBER)
        app.change("radio_assignments", updated)

    name = radio.get("interface") or radio.get("name") or "Saved radio"
    title = name + (" Wi-Fi bands" if identity.startswith("wifi:") else " Bluetooth")
    app.push(Picker(title, choices, radio_choices.choice(app.cfg, radio), save))


class RadioAssignments(Screen, ListMixin):
    title = "RADIO ASSIGNMENTS"
    VISIBLE = 4

    def __init__(self):
        self.index = self.top = 0

    @staticmethod
    def radios(app):
        radios = list(app.hw.adapters) + list(app.hw.bluetooth)
        present = {radio.get("radio_id") for radio in radios}
        for identity, item in radio_choices.entries(app.cfg.get("radio_assignments")).items():
            if identity not in present:
                radios.append({"radio_id": identity, "label": item["label"] or "Saved radio", "unplugged": True})
        return radios

    @staticmethod
    def title_of(radio):
        if radio.get("unplugged"):
            return radio["label"] + " (unplugged)"
        return "%s  %s" % (radio.get("interface") or radio.get("name", "Radio"), radio.get("label", ""))

    def hints(self, app):
        return [("OK", "Choose"), ("F/X", "Move"), ("Esc", "Back")]

    def help(self, app, radio):
        if locked(app):
            return "Stop scanning before changing assignments."
        if radio.get("unplugged"):
            return "Saved for this radio. Choose Auto to remove its assignment."
        if radio.get("identity_ambiguous"):
            return "Two physical radios share this identity. Unplug the duplicate before assigning."
        if "interface" in radio:
            if app.cfg.get("deep_scan") == "debug" and radio.get("external"):
                return "USB debug pauses saved band limits only while this radio monitors. Disabled and connected radios stay protected."
            if not radio.get("external") and len(radio.get("bands", ())) > 1:
                return "Built-in radio uses all supported bands. Choose a USB radio for narrower bands in wardrive and Recon."
            return "Auto keeps current behavior. Band choices limit USB monitor and normal scans. Only enabled bands are offered."
        return "Wardrive / Recon: Auto keeps the Bluetooth radio setting. Use this radio selects one controller; nodes stay independent."

    def render(self, c, app):
        radios = self.radios(app)
        if not radios:
            empty_state(c, "wifi", "No host radios found", "Plug in a Wi-Fi or Bluetooth adapter.")
            return
        self.clamp(len(radios), self.VISIBLE)
        for row, radio in enumerate(radios[self.top:self.top + self.VISIBLE]):
            y = TOP + row * 22
            if self.index == self.top + row:
                c.select(y - 1, 21)
            c.text((11, y), self.title_of(radio), font("ui", 10), TEXT, width=W - 25)
            detail = radio_choices.label(radio_choices.choice(app.cfg, radio))
            c.text((11, y + 11), detail, font("mono", 8), GOLD)
            c.text_right(W - 14, y + 10, "Wi-Fi" if "interface" in radio else "Bluetooth"
                         if "name" in radio else "Saved", font("ui", 8), FAINT)
        self.scrollbar(c, len(radios), self.VISIBLE, y1=TOP + self.VISIBLE * 22)
        for row, line in enumerate(c.wrap(self.help(app, radios[self.index]), W - 20, font("ui", 9))[:3]):
            c.text((10, TOP + self.VISIBLE * 22 + 3 + row * 10), line, font("ui", 9), MUTED)

    def handle(self, key, app):
        radios = self.radios(app)
        self.clamp(len(radios), self.VISIBLE)
        if self.move(key, len(radios), self.VISIBLE):
            return True
        if key.name in ("ENTER", "SPACE") and not key.repeat and radios:
            choose_radio(app, radios[self.index])
            return True
        return super().handle(key, app)

    def square(self, ui, c, app):
        radios = self.radios(app)
        if not radios:
            ui.paragraph(c, "No host radios found", ui.top + 4, AMBER)
            return "K2 back"
        self.clamp(len(radios), len(radios))
        help_height = (ui.small.size + 3) * 3
        ui.rows(c, [(self.title_of(radio), radio_choices.label(radio_choices.choice(app.cfg, radio)), GOLD)
                    for radio in radios], self.index, bottom=ui.bottom - help_height)
        ui.paragraph(c, self.help(app, radios[self.index]), ui.bottom - help_height + 2,
                     MUTED, end=ui.bottom, face=ui.small)
        return "OK choose · K2 back"
