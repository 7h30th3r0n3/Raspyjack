"""JCMK node, under Node in the menu: run as an external 6 GHz node of justcallmekoko's ESP32 Dual Band Wardriver,
as his Pager node does. The first start lists the cores that answer, and the one picked is kept."""


from quartermaster.system.language import message as ui_message
from quartermaster.nodes import biscuit, jcmk
from quartermaster.ui.biscuit_screen import BUSY, OTHER, node_mode_error, summary
from quartermaster.ui.gfx import (AMBER, CONTENT_BOTTOM, CYAN, FAINT, GOLD, GREEN, MUTED, RED, SURFACE, TEXT, W, clock,
                                  font)
from quartermaster.ui.screens import TOP, Screen

WORDS = {
    biscuit.STARTING: (ui_message("Starting"), ui_message("Putting the 6 GHz adapter in node mode."), GOLD),
    jcmk.PAIRING: (ui_message("Pick a core"), ui_message("The cores that answer are listed. Pick yours and press OK."), AMBER),
    jcmk.SEARCHING: (ui_message("Waiting"), ui_message("Set the core to Core mode with ESP-NOW encryption off."), AMBER),
    jcmk.SCANNING: (ui_message("Scanning"), ui_message("Scanning 6 GHz for the core. It lists this node as 6G EXT."), GREEN),
    jcmk.SECURE: (ui_message("Encryption on"), ui_message("Turn ESP-NOW encryption off on the core. Its 6 GHz nodes need it off."), RED),
    jcmk.UNCONFIRMED: (ui_message("Not confirmed"), ui_message("The core confirms nothing. Turn its encryption off, or update it to v2.4.1 or "
                       "newer."), AMBER),
    biscuit.STOPPING: (ui_message("Stopping"), ui_message("Putting the adapter back."), GOLD),
    biscuit.FAILED: (ui_message("Stopped"), ui_message("Node mode stopped."), RED),
    biscuit.OFF: (ui_message("Off"), "", MUTED),
}
LOGO = "jcmk-logo.png"
HELP = (ui_message("Set your Dual Band Wardriver to Core mode with ESP-NOW encryption off and press OK here. Quartermaster "
        "joins it as an external 6 GHz node, as JCMK's Pager node does, and scans 6 GHz only, with a 6 GHz USB "
        "adapter."))
LOOKING = ui_message("Looking for cores on channel 6. Set the Dual Band Wardriver to Core mode with ESP-NOW encryption off.")
WHERE = ui_message("A core shows its own address on its Nodes screen.")
RUNNING = ui_message("Stop the node to pick another core.")
FORGOTTEN = ui_message("The next start lists the cores to pick from.")
GONE = ui_message("That core stopped answering. Pick one again.")
VISIBLE = 4


def mode_summary(app):
    """The word the Node menu shows for JCMK node mode, and its color."""
    return summary(app, app.jcmk, WORDS)


def dbm(value):
    return "%d dBm" % value if value is not None else "—"


class JcmkNode(Screen):
    title = ui_message("JCMK NODE")
    refresh = 0.5

    def __init__(self):
        self.chosen = None

    def hints(self, app):
        link = app.jcmk
        if link.state == jcmk.PAIRING:
            if link.cores():
                return [("OK", ui_message("Pair")), ("F/X", ui_message("Pick")), ("S", ui_message("Stop node")), ("Esc", ui_message("Back"))]
            return [("S", ui_message("Stop node")), ("Esc", ui_message("Back"))]
        if link.running:
            return [("OK", ui_message("Stop node")), ("Esc", ui_message("Back"))]
        if app.cfg.get("jcmk_core"):
            return [("OK", ui_message("Start node")), ("P", ui_message("New core")), ("Esc", ui_message("Back"))]
        return [("OK", ui_message("Start node")), ("Esc", ui_message("Back"))]

    def ready(self, app):
        link = app.jcmk
        link.diy = bool(app.square)
        link.core = jcmk.core_address(app.cfg.get("jcmk_core", ""))
        if app.biscuit.running:
            app.toast(OTHER % "Biscuit", AMBER, 4)
            return False
        if app.wardriving or app.recon_running:
            app.toast(BUSY % (ui_message("the wardrive") if app.wardriving else ui_message("Recon")), AMBER, 4)
            return False
        return True

    def picked(self, cores):
        """The core the cursor is on. It stays on the same core while others come and go."""
        addresses = [address for address, _ in cores]
        if self.chosen not in addresses:
            self.chosen = addresses[0] if addresses else None
        return self.chosen

    def handle(self, key, app):
        link = app.jcmk
        if key.name in ("ENTER", "S", "P") and key.repeat:
            return True
        if link.state == jcmk.PAIRING:
            cores = link.cores()
            if key.name in ("UP", "DOWN"):
                if cores:
                    addresses = [address for address, _ in cores]
                    at = addresses.index(self.picked(cores)) + (1 if key == "DOWN" else -1)
                    self.chosen = addresses[at % len(addresses)]
                return True
            if key == "ENTER":
                shown = self.chosen
                self.picked(cores)
                if shown is None:
                    app.toast(ui_message("No core has answered yet."), AMBER, 3)
                elif shown != self.chosen:
                    app.toast(GONE, AMBER, 3)
                elif link.pair(shown):
                    app.change("jcmk_core", jcmk.core_address(shown))
                    app.toast(ui_message("Paired with core ") + shown, GREEN, 3)
                return True
        if key == "S" and link.running:
            link.stop()
            return True
        if key == "ENTER":
            if link.running:
                link.stop()
            elif self.ready(app):
                link.start()
            return True
        if key == "P":
            if link.running:
                app.toast(RUNNING, AMBER, 4)
            elif app.cfg.get("jcmk_core"):
                app.change("jcmk_core", "")
                app.toast(FORGOTTEN, seconds=4)
            return True
        return super().handle(key, app)

    def paragraph(self, c, text, y, color, size=10, x=10, width=W - 20, lines=4):
        face = font("ui", size)
        for line in c.wrap(text, width, face)[:lines]:
            c.text((x, y), line, face, color)
            y += size + 3
        return y

    def render(self, c, app):
        link = app.jcmk
        s = link.status()
        if link.state == jcmk.PAIRING:
            self.render_pairing(c, app, link.cores())
        elif link.running:
            self.render_node(c, app, s)
        else:
            self.render_off(c, app, s)

    def render_off(self, c, app, s):
        link = app.jcmk
        y = TOP + 2
        c.paste(c.art(LOGO, (48, 48)), (W - 56, y))
        c.text((10, y), ui_message("JCMK Node"), font("display", 17), GOLD)
        y += 26
        if s["error"] and link.state == biscuit.FAILED:
            y = self.paragraph(c, node_mode_error(s["error"]), y, RED, 9, width=W - 76, lines=3) + 3
        foot = CONTENT_BOTTOM - 13
        self.paragraph(c, HELP, y, TEXT, 10, width=W - 76, lines=max(1, (foot - y) // 13))
        core = app.cfg.get("jcmk_core")
        key = "K3" if app.square else "P"
        text = ui_message("Core %s  ·  %s picks another") % (core.upper(), key) if core else \
            ui_message("The first start lists the cores to pick from")
        c.text((10, foot), text, font("ui", 9), MUTED, width=W - 20)

    def render_pairing(self, c, app, cores):
        word, detail, color = WORDS[jcmk.PAIRING]
        c.paste(c.art(LOGO, (24, 24)), (W - 30, TOP + 2))
        c.text((10, TOP + 2), word, font("display", 15), color, width=W - 46)
        if not cores:
            self.chosen = None
            self.paragraph(c, LOOKING, TOP + 26, TEXT, 10, width=W - 20, lines=4)
            return
        y = self.paragraph(c, detail, TOP + 24, MUTED, 9, lines=1) + 2
        chosen = self.picked(cores)
        at = [address for address, _ in cores].index(chosen)
        first = max(0, min(at - VISIBLE + 1, len(cores) - VISIBLE))
        for address, level in cores[first:first + VISIBLE]:
            if address == chosen:
                c.select(y, 15)
            c.text((11, y + 2), ui_message("Core ") + address, font("mono", 10), TEXT if address == chosen else MUTED)
            c.text_right(W - 14, y + 3, dbm(level), font("mono", 9), GOLD if address == chosen else MUTED)
            y += 17
        c.text((10, CONTENT_BOTTOM - 13), WHERE + (ui_message("  ·  %d answered") % len(cores) if len(cores) > VISIBLE else ""),
               font("ui", 9), FAINT, width=W - 20)

    def render_node(self, c, app, s):
        word, detail, color = WORDS.get(s["state"], WORDS[biscuit.FAILED])
        tiles = [(ui_message("6 GHz heard"), s.get("heard", 0), GOLD), (ui_message("Sent"), s.get("sent", 0), GREEN),
                 (ui_message("Updates"), s.get("updates", 0), CYAN), (ui_message("Waiting"), s.get("queued", 0), MUTED)]
        tw, th = 76, (CONTENT_BOTTOM - TOP - 8) // 2
        for i, (label, value, tint) in enumerate(tiles):
            x, y = 6 + i % 2 * (tw + 4), TOP + 2 + i // 2 * (th + 4)
            c.rect((x, y, x + tw, y + th), fill=SURFACE, radius=4)
            c.rect((x, y, x + 2, y + th), fill=tint, radius=1)
            c.text((x + 7, y + 3), label, font("ui", 8), MUTED)
            text = format(value or 0, ",")
            size = 17 if len(text) <= 6 else 15 if len(text) <= 7 else 12
            c.text((x + 7, y + 16), text, font("display", size), tint, width=tw - 10)
        x0 = 170
        c.paste(c.art(LOGO, (24, 24)), (W - 30, TOP + 2))
        c.text((x0, TOP + 2), word, font("display", 15), color, width=W - x0 - 36)
        y = self.paragraph(c, detail, TOP + 24, TEXT, 9, x=x0, width=W - x0 - 6, lines=3)
        core = app.jcmk.core
        lines = [ui_message("Core ") + core.upper() if core else ui_message("No core yet")]
        if s.get("adapter"):
            lines.append(ui_message("Adapter ") + s["adapter"])
        if s.get("channel"):
            lines.append(ui_message("6 GHz channel %d") % s["channel"])
        lines.append(ui_message("On for ") + clock(s.get("seconds", 0)))
        for line in lines:
            if y + 10 > CONTENT_BOTTOM:
                break
            c.text((x0, y + 1), line, font("ui", 8), MUTED, width=W - x0 - 6)
            y += 11

    def square(self, ui, c, app):
        """The layout for a square HAT, as the Biscuit node's: one column, and what does not fit whole is left out.
        While it waits for a core to be picked, the cores that answer are a list."""
        link = app.jcmk
        s = link.status()
        y = ui.top + 3
        side = max(16, ui.bold.size + 6)
        c.paste(c.art(LOGO, (side, side)), (ui.size - side - 3, y - 1))

        def whole(text, y, color, gap=2, face=ui.small):
            lines = c.wrap(text, ui.size - 10, face)
            if y + gap + len(lines) * (face.size + 3) > ui.bottom:
                return y
            return ui.paragraph(c, text, y + gap, color, face=face)

        if link.state == jcmk.PAIRING:
            cores = link.cores()
            y = ui.paragraph(c, WORDS[jcmk.PAIRING][0], y, AMBER, face=ui.bold)
            if not cores:
                self.chosen = None
                whole(LOOKING, y, TEXT, 3)
                return ui_message("K3 actions · K2 back")
            addresses = [address for address, _ in cores]
            ui.rows(c, addresses, addresses.index(self.picked(cores)), start=y + 3)
            return ui_message("OK pair · K3 actions")
        if link.running:
            word, detail, color = WORDS.get(s["state"], WORDS[biscuit.FAILED])
            scanning = s["state"] == jcmk.SCANNING
            y = ui.paragraph(c, word, y, color, face=ui.bold)
            if link.core:
                y = whole(ui_message("Core ") + link.core.upper(), y, TEXT, 0)
            if not scanning:
                y = whole(detail, y, MUTED)
            counts = [(label, s.get(key) or 0) for label, key in ((ui_message("6 GHz heard"), "heard"), (ui_message("Sent"), "sent"),
                                                                  (ui_message("Waiting"), "queued"))]
            if (scanning or any(count for _, count in counts)) and \
                    y + len(counts) * (ui.body.size + 4) <= ui.bottom:
                for label, count in counts:
                    y = ui.paragraph(c, "%s  %s" % (label, format(count, ",")), y + 1, TEXT)
            if s.get("channel"):
                y = whole(ui_message("6 GHz channel %d") % s["channel"], y, MUTED, 1)
            if scanning:
                whole(detail, y, MUTED)
            return ui_message("OK stop · K2 back")
        y = ui.paragraph(c, ui_message("JCMK Node"), y, GOLD, face=ui.bold)
        if s["error"] and link.state == biscuit.FAILED:
            y = ui.paragraph(c, node_mode_error(s["error"]), y + 2, RED, face=ui.small)
        y = whole(ui_message("Set the Dual Band Wardriver to Core mode with ESP-NOW encryption off, then press OK. Needs a "
                  "6 GHz USB adapter."), y, TEXT, 3)
        core = app.cfg.get("jcmk_core")
        whole(ui_message("Core ") + core.upper() if core else ui_message("The first start lists the cores to pick from."), y, MUTED)
        return ui_message("OK start · K3 actions")
