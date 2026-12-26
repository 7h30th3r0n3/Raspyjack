"""Choose a physical host radio, then an optional scan assignment."""


from quartermaster.system.language import message as ui_message
from quartermaster.system import radio_choices
from quartermaster.ui.gfx import AMBER, FAINT, GOLD, MUTED, TEXT, W, font
from quartermaster.ui.screens.base import TOP, ListMixin, Screen, empty_state
from quartermaster.ui.screens.dialogs import Picker
from quartermaster.ui.status_text import status_message


def assignment_words(value):
    """Translate only fixed assignment labels and validation guidance."""
    return status_message(value, (
        ui_message("Auto"), ui_message("Disabled"), ui_message("Use this radio"),
        ui_message("Use automatic radio allocation"), ui_message("Skip this adapter"),
        ui_message("All supported bands"), ui_message("Scan every supported band"),
        ui_message("Scan only these bands"), ui_message("%s GHz only"),
        ui_message("This radio has no stable identity yet"),
        ui_message("Two radios share this identity. Unplug the duplicate before assigning."),
        ui_message("Choose bands supported by this adapter"),
        ui_message("Choose a supported Bluetooth role"),
        ui_message("Remove an unplugged radio preference first"),
    ))


def locked(app):
    return app.wardriving or app.recon_running


def scan_error_words(value):
    """Translate controlled setup guidance; leave arbitrary driver errors as data."""
    return status_message(value, (
        ui_message("Wi-Fi hardware-blocked; check the radio switch"),
        ui_message("Wi-Fi soft-blocked; enable Wi-Fi in OS settings"),
        ui_message("Wi-Fi off in NetworkManager; enable Wi-Fi in OS settings"),
        ui_message("Wi-Fi interface is down; check OS network settings"),
        ui_message("NetworkManager scan request unavailable"),
        ui_message("NetworkManager rejected Wi-Fi scan: %s"),
        ui_message("NetworkManager rejected Wi-Fi scan (exit %d)"),
        ui_message("Selected bands need the updated radio helper"),
        ui_message("Adapter is connected or routed; selected bands are paused"),
        ui_message("Selected bands have no enabled channels on this adapter"),
        ui_message("Selected bands are unavailable on this adapter"),
        ui_message("Selected band subsets require a disconnected USB adapter"),
        ui_message("Selected bands unavailable; stop and retry"),
        ui_message("Waiting for USB automatic connection protection"),
        ui_message("Popular-channel scan failed (%s; %s)"),
        ui_message("Selected-band scan failed (%s; %s)"),
    ))


def choose_radio(app, radio):
    if locked(app):
        app.toast(ui_message("Stop scanning before changing radio assignments"), AMBER)
        return
    identity = radio.get("radio_id", "")
    if not identity:
        app.toast(ui_message("This radio has no stable identity yet"), AMBER)
        return
    if radio.get("unplugged"):
        choices = [("auto", ui_message("Auto"), ui_message("Remove this saved assignment"))]
    elif identity.startswith("wifi:"):
        # Band labels get the full row width: a repeated description used to
        # truncate different combinations into indistinguishable choices.
        choices = [(value, assignment_words(label),
                    " + ".join(radio_choices.supported_bands(radio)) + " GHz" if value == "all" else
                    assignment_words(detail) if value in ("auto", "off") else "")
                   for value, label, detail in radio_choices.wifi_options(radio)]
    else:
        choices = [("auto", ui_message("Auto"), ui_message("Keep the existing Bluetooth radio setting")),
                   ("selected", ui_message("Use this radio"), ui_message("Use only this host controller; nodes keep their settings")),
                   ("off", ui_message("Disabled"), ui_message("Leave this controller out of host Bluetooth scans"))]

    def save(value):
        if locked(app):
            return app.toast(ui_message("Stop scanning before changing radio assignments"), AMBER)
        try:
            updated = radio_choices.changed(app.cfg, radio, value)
        except ValueError as exc:
            return app.toast(assignment_words(str(exc)), AMBER)
        app.change("radio_assignments", updated)

    name = radio.get("interface") or radio.get("name") or ui_message("Saved radio")
    title = (ui_message("%s Wi-Fi scanning") if identity.startswith("wifi:") else ui_message("%s Bluetooth")) % name
    app.push(Picker(title, choices, radio_choices.choice(app.cfg, radio), save))


class RadioAssignments(Screen, ListMixin):
    title = ui_message("RADIO ASSIGNMENTS")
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
            return radio["label"] + ui_message(" (unplugged)")
        return "%s  %s" % (radio.get("interface") or radio.get("name", ui_message("Radio")), radio.get("label", ""))

    def hints(self, app):
        return [("OK", ui_message("Choose")), ("F/X", ui_message("Move")), ("Esc", ui_message("Back"))]

    def help(self, app, radio):
        if locked(app):
            return ui_message("Stop scanning before changing assignments.")
        if radio.get("unplugged"):
            return ui_message("Saved for this radio. Choose Auto to remove its assignment.")
        if radio.get("identity_ambiguous"):
            return ui_message("Two physical radios share this identity. Unplug the duplicate before assigning.")
        if "interface" in radio:
            return ui_message("Auto keeps automatic allocation. USB band limits require a free adapter. Monitor mode stays separate.")
        return ui_message("Wardrive / Recon: Auto keeps the Bluetooth radio setting. Use this radio selects one controller; nodes stay independent.")

    def render(self, c, app):
        radios = self.radios(app)
        if not radios:
            empty_state(c, "wifi", ui_message("No host radios found"), ui_message("Plug in a Wi-Fi or Bluetooth adapter."))
            return
        self.clamp(len(radios), self.VISIBLE)
        for row, radio in enumerate(radios[self.top:self.top + self.VISIBLE]):
            y = TOP + row * 22
            if self.index == self.top + row:
                c.select(y - 1, 21)
            c.text((11, y), self.title_of(radio), font("ui", 10), TEXT, width=W - 25)
            detail = assignment_words(radio_choices.label(radio_choices.choice(app.cfg, radio)))
            c.text((11, y + 11), detail, font("mono", 8), GOLD)
            c.text_right(W - 14, y + 10, "Wi-Fi" if "interface" in radio else ui_message("Bluetooth")
                         if "name" in radio else ui_message("Saved"), font("ui", 8), FAINT)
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
            ui.paragraph(c, ui_message("No host radios found"), ui.top + 4, AMBER)
            return ui_message("K2 back")
        self.clamp(len(radios), len(radios))
        help_height = (ui.small.size + 3) * 3
        ui.rows(c, [(self.title_of(radio), assignment_words(radio_choices.label(radio_choices.choice(app.cfg, radio))), GOLD)
                    for radio in radios], self.index, bottom=ui.bottom - help_height)
        ui.paragraph(c, self.help(app, radios[self.index]), ui.bottom - help_height + 2,
                     MUTED, end=ui.bottom, face=ui.small)
        return ui_message("OK choose · K2 back")
