"""Node, in the menu: Quartermaster's own ESP32 nodes and their flasher, and the two modes in which Quartermaster is
itself a 6 GHz node, for a Biscuit or for justcallmekoko's Dual Band Wardriver."""


from quartermaster.system.language import message as ui_message
from quartermaster.nodes import biscuit
from quartermaster.ui import icons
from quartermaster.ui.biscuit_screen import BiscuitNode, summary
from quartermaster.ui.gfx import FAINT, GOLD, MUTED, TEXT, W, font
from quartermaster.ui.jcmk_screen import JcmkNode, mode_summary
from quartermaster.ui.screens import TOP, FlashTargets, ListMixin, Screen, plural

ENTRIES = (
    ("nodes", ui_message("My nodes"), "chip", ui_message("ESP32 boards that scan for Quartermaster")),
    ("flash", ui_message("Flash a node"), "bolt", ui_message("Node firmware for an ESP32-C5, C3, C6 or S3")),
    ("biscuit", ui_message("Biscuit node"), "biscuit", ui_message("A 6 GHz node for a Biscuit")),
    ("jcmk", ui_message("JCMK node"), "jcmk", ui_message("A 6 GHz node for a Dual Band Wardriver")),
)
HELP = {
    "nodes": ui_message("Add, name, update or remove nodes, on USB or wireless."),
    "flash": ui_message("Put the node firmware on a board, then add it under My nodes."),
    "biscuit": ui_message("Quartermaster joins a Biscuit as a Pager and scans 6 GHz for it."),
    "jcmk": ui_message("Quartermaster joins a Dual Band Wardriver and scans 6 GHz for it."),
}
ROW = 27
IDLE = "ESP32 · 6 GHz"


def scout_devices(app):
    """UI inventory only; a factory accessory does not enter the node engine's counts."""
    if getattr(app, "cardputer", False) is True:
        from quartermaster.ui.scout_gpio import slot_available
        found, known = app.nodes.found(), app.nodes.known()
        if slot_available(app, found + known):
            return len(found) + len(known) + 1
    return 0


def value(app, key):
    """What an entry says on the right, and its color."""
    if key == "nodes":
        if getattr(app, "cardputer", False) is True:
            from quartermaster.ui.scout_gpio import recovery_view
            automatic = recovery_view(app)
            if automatic and automatic["state"] in ("waiting", "recovering", "failed"):
                return automatic["word"], automatic["color"]
        devices = scout_devices(app)
        if devices:
            return plural(devices, "device"), MUTED
        found = len(app.nodes.found())
        text = plural(len(app.cfg.get("nodes", ())), "node") + (ui_message(", %d new") % found if found else "")
        return text, GOLD if found else MUTED
    if key == "flash":
        return (ui_message("Flashing"), GOLD) if app.flashing() else ("", MUTED)
    if key == "biscuit":
        return summary(app)
    return mode_summary(app)


def tile(app):
    """What the menu says under Node: a node mode that runs or stopped, new nodes, or how many there are."""
    modes = ((app.biscuit, summary(app)), (app.jcmk, mode_summary(app)))
    for link, word in modes:
        if link.running:
            return word
    for link, word in modes:
        if link.state == biscuit.FAILED:
            return word
    devices = scout_devices(app)
    if devices:
        return ("Scout Cap" if devices == 1 else plural(devices, "device")), MUTED
    found = len(app.nodes.found())
    if found:
        return ui_message("%d new") % found, GOLD
    count = len(app.cfg.get("nodes", ()))
    return (plural(count, "node") if count else IDLE), MUTED


def open_entry(app, key):
    if key == "nodes":
        app.open_nodes()
    elif key == "flash":
        app.push(FlashTargets())
    elif key == "biscuit":
        app.push(BiscuitNode())
    else:
        app.push(JcmkNode())


class NodeMenu(Screen, ListMixin):
    title = ui_message("NODE")
    refresh = 0.5

    def __init__(self):
        self.index = self.top = 0

    def hints(self, app):
        scout = [("S", "Scout Cap")] if getattr(app, "cardputer", False) is True else []
        return [("OK", ui_message("Open")), ("F/X", ui_message("Move")), *scout, ("Esc", ui_message("Back"))]

    def handle(self, key, app):
        if key == "S" and not key.repeat and getattr(app, "cardputer", False) is True:
            from quartermaster.ui.scout_gpio import open_scout
            open_scout(app)
            return True
        if self.move(key, len(ENTRIES), len(ENTRIES)):
            return True
        if key == "ENTER" and not key.repeat:
            open_entry(app, ENTRIES[self.index][0])
            return True
        return super().handle(key, app)

    def render(self, c, app):
        size = ROW - 9
        for i, (key, label, icon, line) in enumerate(ENTRIES):
            y = TOP + 1 + i * ROW
            selected = i == self.index
            if selected:
                c.select(y, ROW - 2)
            icons.draw(c, icon, 12, y + (ROW - 2 - size) // 2, size, GOLD if selected else TEXT)
            if key == "nodes" and scout_devices(app):
                line = ui_message("Scout Cap connection and ESP32 nodes")
            text, color = value(app, key)
            face = font("mono", 9)
            right = W - 22 - (c.text_width(text, face) + 8 if text else 0)
            c.text((40, y + 2), label, font("bold", 11), TEXT, width=right - 40)
            c.text((40, y + 15), line, font("ui", 8), MUTED, width=right - 40)
            if text:
                c.text_right(W - 22, y + 8, text, face, GOLD if selected and color == MUTED else color)
            c.text((W - 18, y + 6), "›", font("bold", 11), FAINT)
        y = TOP + 1 + len(ENTRIES) * ROW + 2
        c.line((8, y, W - 8, y))
        key = ENTRIES[self.index][0]
        help_line = ui_message("Check Scout Cap status or manage ESP32 nodes.") if key == "nodes" and scout_devices(app) else HELP[key]
        c.text((10, y + 5), help_line, font("ui", 9), MUTED, width=W - 20)

    def square(self, ui, c, app):
        """On a square HAT: the entries as a list, and under it what the chosen one says."""
        band = ui.row + 2
        ui.rows(c, [label for _, label, _, _ in ENTRIES], self.index, bottom=ui.bottom - band)
        key, _, icon, line = ENTRIES[self.index]
        text, color = value(app, key)
        y = ui.bottom - band
        icons.draw(c, icon, 5, y + 1, ui.row - 4, color if text else MUTED)
        c.text((ui.row + 5, y + 1), text or line, ui.small, color if text else MUTED, width=ui.size - ui.row - 10)
        return ui_message("OK open · K2 back")
