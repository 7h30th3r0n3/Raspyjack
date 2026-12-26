"""Radio, in the menu: what the radios beside Wi-Fi and Bluetooth can do. An RTL-SDR stick shows aircraft and
plays a frequency through the speaker, the Cap LoRa-1262 shows the mesh nodes around, and Stick says how the stick
itself is doing."""


from quartermaster.system.language import message as ui_message
from quartermaster.aircraft import adsb
from quartermaster.ui import icons, listen_screens, lora_screens, stick_screens
from quartermaster.ui.gfx import AMBER, FAINT, GOLD, GREEN, MUTED, TEXT, W, font
from quartermaster.ui.screens import TOP, ListMixin, Screen, sky_ready

ENTRIES = (
    ("aircraft", ui_message("Aircraft"), "plane", ui_message("Aircraft in range, heard with an RTL-SDR stick")),
    ("lora", "LoRa", "mesh", ui_message("Messaging, nodes and packets with a cap or USB radio")),
    ("listen", ui_message("Listen"), "speaker", ui_message("A frequency, heard through the speaker")),
    ("stick", ui_message("Stick"), "chip", ui_message("The RTL-SDR stick itself, and a check of it")),
    ("spectrum", ui_message("Spectrum"), "tower", ui_message("A short band check with RTL-SDR or HackRF")),
    ("hackrf", "HackRF", "chip", ui_message("Host tools only. No receiver is opened.")),
)
HELP = {
    "aircraft": ui_message("Every aircraft heard, its details and route, and captures."),
    "lora": ui_message("Meshtastic and MeshCore nodes, chat and packets, live."),
    "listen": ui_message("Receive only. What you may listen to differs by country."),
    "stick": ui_message("Which stick it is, who uses it, a health check and its clock."),
    "spectrum": ui_message("Receive only. Stops for collection; no raw recording."),
    "hackrf": ui_message("Host tools only. No receiver is opened."),
}
ROW = 27


def entries(app):
    """The entries this device can use. The LoRa cap only fits the Cardputer."""
    fits = getattr(app.cap, "cardputer", not app.square) or getattr(app.cap, "usb_supported", False)
    found = tuple(entry for entry in ENTRIES if entry[0] != "lora" or fits)
    if getattr(app, "cfg", {}).get("adsb_source") == "hackrf":
        return tuple((*entry[:3], ui_message("Aircraft with the selected HackRF (experimental)"))
                     if entry[0] == "aircraft" else entry for entry in found)
    return found


def heard(app):
    """How many aircraft the running wardrive hears, or None when it does not listen for them."""
    live = app.drive.aircraft if app.wardriving else None
    if live is None:
        return None
    status = live.status()
    return status["aircraft"] if status["state"] in (adsb.RUNNING, adsb.SYSTEM) else None


def stick(app):
    """What the RTL-SDR stick is doing, for the aircraft entry: (text, color)."""
    count = heard(app)
    if count is not None:
        return ui_message("%d heard") % count, GREEN
    if app.sky is not None:
        if app.cfg.get("adsb_source") == "hackrf" and app.sky.status()["state"] != adsb.RUNNING:
            return ui_message("Unavailable"), AMBER
        return ui_message("Listening"), GREEN
    plugged = bool(getattr(app.hw, "hackrfs" if app.cfg.get("adsb_source") == "hackrf" else "sdr", []))
    if app.wardriving:
        live = app.drive.aircraft
        if live is None:
            return (ui_message("Off in this wardrive"), MUTED) if plugged else (ui_message("No stick"), MUTED)
        state = live.status()["state"]
        if state == adsb.NO_DONGLE:
            return ui_message("No stick"), MUTED
        return (ui_message("Restarting"), AMBER) if state == adsb.FAILED else (ui_message("Unavailable"), AMBER)
    if sky_ready(app)[0]:
        return ui_message("Ready"), GOLD
    return (ui_message("Unavailable"), AMBER) if plugged else (ui_message("No stick"), MUTED)


def value(app, key):
    """What an entry says on the right, and its color."""
    if key in ("spectrum", "hackrf"):
        return ui_message("On demand"), MUTED
    if key == "stick":
        return stick_screens.value(app)
    if key == "listen":
        return listen_screens.value(app)
    return lora_screens.value(app) if key == "lora" else stick(app)


def tile(app):
    """What the menu says under Radio, in the words of the aircraft entry."""
    count = heard(app)
    if count is not None:
        return ui_message("%d aircraft") % count, GREEN
    text, color = stick(app)
    return {"Ready": (ui_message("SDR ready"), MUTED), "No stick": (ui_message("No SDR"), MUTED), "Off in this wardrive": (ui_message("SDR off"), MUTED),
            "Restarting": (ui_message("SDR restarting"), AMBER), "Unavailable": (ui_message("SDR unavailable"), AMBER)}.get(text, (text, color))


def open_entry(app, key):
    if key == "hackrf":
        from quartermaster.ui.hackrf_screens import HackRFCheck
        return app.push(HackRFCheck())
    if key == "spectrum":
        from quartermaster.ui.spectrum_screens import Spectrum
        return app.push(Spectrum())
    if key == "lora":
        return app.push(lora_screens.LoraMenu(app))
    if key == "stick":
        return app.push(stick_screens.StickScreen(app))
    if key == "listen":
        return listen_screens.open_listen(app)
    ready, why = sky_ready(app)
    if not ready:
        return app.toast(stick_screens.receiver_words(why), AMBER, 4)
    from quartermaster.ui.sky_screens import AircraftList
    app.push(AircraftList(app))


class RadioMenu(Screen, ListMixin):
    title = ui_message("RADIO")
    refresh = 1.0

    def __init__(self):
        self.index = self.top = 0

    def hints(self, app):
        return [("OK", ui_message("Open")), ("Esc", ui_message("Back"))]

    def handle(self, key, app):
        shown = entries(app)
        if self.move(key, len(shown), 4):
            return True
        if key == "ENTER" and not key.repeat:
            open_entry(app, shown[self.index][0])
            return True
        return super().handle(key, app)

    def render(self, c, app):
        size, shown = ROW - 9, entries(app)
        self.clamp(len(shown), 4)
        for i, (key, label, icon, line) in enumerate(shown[self.top:self.top + 4]):
            y = TOP + 1 + i * ROW
            selected = self.top + i == self.index
            if selected:
                c.select(y, ROW - 2)
            icons.draw(c, icon, 12, y + (ROW - 2 - size) // 2, size, GOLD if selected else TEXT)
            text, color = value(app, key)
            face = font("mono", 9)
            right = W - 22 - (c.text_width(text, face) + 8 if text else 0)
            c.text((40, y + 2), label, font("bold", 11), TEXT, width=right - 40)
            c.text((40, y + 15), line, font("ui", 8), MUTED, width=right - 40)
            if text:
                c.text_right(W - 22, y + 8, text, face, GOLD if selected and color == MUTED else color)
            c.text((W - 18, y + 6), "›", font("bold", 11), FAINT)
        y = TOP + 1 + min(4, len(shown)) * ROW + 2
        c.line((8, y, W - 8, y))
        c.text((10, y + 5), HELP[shown[self.index][0]], font("ui", 9), MUTED, width=W - 20)
        self.scrollbar(c, len(shown), 4, y1=y - 2)

    def square(self, ui, c, app):
        """On a square HAT: the entries as a list, and under it what the chosen one says."""
        band, shown = ui.row + 2, entries(app)
        self.clamp(len(shown), len(shown))
        ui.rows(c, [label for _, label, _, _ in shown], self.index, bottom=ui.bottom - band)
        key, _, icon, line = shown[self.index]
        text, color = value(app, key)
        y = ui.bottom - band
        icons.draw(c, icon, 5, y + 1, ui.row - 4, color if text else MUTED)
        c.text((ui.row + 5, y + 1), text or line, ui.small, color if text else MUTED, width=ui.size - ui.row - 10)
        return ui_message("OK open · K2 back")
