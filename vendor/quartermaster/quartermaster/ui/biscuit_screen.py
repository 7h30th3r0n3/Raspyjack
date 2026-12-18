"""Biscuit node, under Node in the menu: run as the 6 GHz node of a Biscuit, Biscuit Pro or Biscuit Ultra, added from
a node search on the Biscuit."""


from quartermaster.system.language import message as ui_message
from quartermaster.nodes import biscuit
from quartermaster.ui.gfx import (AMBER, CONTENT_BOTTOM, CYAN, FAINT, GOLD, GREEN, MUTED, RED, SURFACE, TEXT, W, clock,
                                  font)
from quartermaster.ui.status_text import status_message
from quartermaster.ui.screens import TOP, Screen


def helper_status(value):
    """Translate application helper status only; substitutions remain diagnostic data."""
    return status_message(value, (
        ui_message('Radio helper not installed. Update Quartermaster in the AppStore.'),
        ui_message('Restart the Cardputer once so the new permission applies.'),
        ui_message('Deep scan is off in Settings.'),
        ui_message('Radio helper ready'),
        ui_message('Radio helper not found. Reinstall the Pi package from GitHub.'),
        ui_message('Restart the Pi once so the new permission applies.'),
        ui_message('Radio helper failed: %s'),
    ))


def node_mode_error(value):
    """Translate known node-mode guidance at the display boundary."""
    return status_message(helper_status(value), (
        ui_message('The radio helper is still the last version. Try again in a minute.'),
        ui_message('The 6 GHz adapter went away. Plug it back in and press OK to start again.'),
        ui_message('The 6 GHz adapter is in use for a network. Disconnect it first.'),
        ui_message('Plug in a 6 GHz USB adapter, such as an ALFA AWUS036AXM.'),
        ui_message('No 6 GHz channels on the USB adapter. It needs a Wi-Fi 6E chip (MT7921AU or MT7925U) and a country that allows 6 GHz.'),
        ui_message('Node mode needs a 6 GHz adapter with an MT7921AU or MT7925U chip.'),
        ui_message('The 6 GHz adapter has no monitor mode.'),
        ui_message('Node mode talks on 2.4 GHz channel 6, and the 6 GHz adapter does not have it.'),
    ))


WORDS = {
    biscuit.STARTING: (ui_message("Starting"), ui_message("Putting the 6 GHz adapter in node mode."), GOLD),
    biscuit.SEARCHING: (ui_message("Waiting"), ui_message("Search for nodes in the Biscuit manager app and add this one. It shows as a "
                        "Pager."), AMBER),
    biscuit.JOINED: (ui_message("Joined"), ui_message("Start a wardrive on the Biscuit to scan 6 GHz for it."), GOLD),
    biscuit.SCANNING: (ui_message("Scanning"), ui_message("Scanning 6 GHz for the Biscuit."), GREEN),
    biscuit.SECURE: (ui_message("Secure mode"), ui_message("Set the Biscuit to Extended node mode."), RED),
    biscuit.OLD: (ui_message("Old firmware"), ui_message("This Biscuit takes no 6 GHz nodes. Update it to v1.7.0 or newer."), AMBER),
    biscuit.STOPPING: (ui_message("Stopping"), ui_message("Putting the adapter back."), GOLD),
    biscuit.FAILED: (ui_message("Stopped"), ui_message("Node mode stopped."), RED),
    biscuit.OFF: (ui_message("Off"), "", MUTED),
}
LOGO = "biscuitshop-logo.png"
BUSY = ui_message("Stop %s first: node mode scans 6 GHz only.")
OTHER = ui_message("Stop the %s node first: one node mode at a time.")
HELP = (ui_message("Set your Biscuit, Biscuit Pro or Biscuit Ultra to Extended node mode and press OK here. Then search for "
        "nodes in the Biscuit manager app and add this one. It shows on the Biscuit as a Pager and scans 6 GHz only, "
        "with a 6 GHz USB adapter."))
NAMES = ("pager", "quartermaster")
RUNNING = ui_message("Stop the node to change its name.")


def summary(app, link=None, words=WORDS):
    """The word the Node menu shows for a node mode, and its color."""
    link = app.biscuit if link is None else link
    if link.running:
        word, _, color = words.get(link.state, words[biscuit.FAILED])
        return word, color
    return (ui_message("Stopped"), AMBER) if link.state == biscuit.FAILED else (ui_message("Off"), MUTED)


def reports_as(app):
    """What the node tells the Biscuit it is: what the helper sends while it runs, and what the setting asks for
    before that."""
    if app.biscuit.running:
        return app.biscuit.firmware
    return biscuit.FIRMWARE + (biscuit.TAG if app.cfg.get("biscuit_name") == "quartermaster" else "")


class BiscuitNode(Screen):
    title = ui_message("BISCUIT NODE")
    refresh = 0.5

    def hints(self, app):
        if app.biscuit.running:
            return [("OK", ui_message("Stop node")), ("Esc", ui_message("Back"))]
        return [("OK", ui_message("Start node")), ("N", ui_message("Name")), ("Esc", ui_message("Back"))]

    def ready(self, app):
        link = app.biscuit
        link.device, link.diy = ("pi" if app.square else "cardputer"), bool(app.square)
        link.tag = app.cfg.get("biscuit_name") == "quartermaster"
        if app.jcmk.running:
            app.toast(OTHER % "JCMK", AMBER, 4)
            return False
        if app.wardriving or app.recon_running:
            app.toast(BUSY % (ui_message("the wardrive") if app.wardriving else ui_message("Recon")), AMBER, 4)
            return False
        return True

    def handle(self, key, app):
        link = app.biscuit
        if key == "ENTER" and not key.repeat:
            if link.running:
                link.stop()
            elif self.ready(app):
                link.start()
            return True
        if key == "N" and not key.repeat:
            if link.running:
                app.toast(RUNNING, AMBER, 4)
            else:
                app.change("biscuit_name", NAMES[app.cfg.get("biscuit_name") != "quartermaster"])
                app.toast(ui_message("Reports as ") + reports_as(app), seconds=4)
            return True
        return super().handle(key, app)

    def paragraph(self, c, text, y, color, size=10, x=10, width=W - 20, lines=4):
        face = font("ui", size)
        for line in c.wrap(text, width, face)[:lines]:
            c.text((x, y), line, face, color)
            y += size + 3
        return y

    def render(self, c, app):
        link = app.biscuit
        s = link.status()
        if link.running:
            self.render_node(c, app, s)
        else:
            self.render_off(c, app, s)

    def square(self, ui, c, app):
        """The layout for a square HAT: one column, the words wrapped to the screen. What does not fit whole is
        left out, so that no sentence stops halfway. While the node waits for the Biscuit, what to do comes before
        the counts."""
        link = app.biscuit
        s = link.status()
        y = ui.top + 3
        side = max(16, ui.bold.size + 6)
        c.paste(c.art(LOGO, (side, side)), (ui.size - side - 3, y - 1))

        def whole(text, y, color, gap=2, face=ui.small):
            lines = c.wrap(text, ui.size - 10, face)
            if y + gap + len(lines) * (face.size + 3) > ui.bottom:
                return y
            return ui.paragraph(c, text, y + gap, color, face=face)

        if link.running:
            word, detail, color = WORDS.get(s["state"], WORDS[biscuit.FAILED])
            scanning = s["state"] == biscuit.SCANNING
            y = ui.paragraph(c, word, y, color, face=ui.bold)
            if link.name:
                y = whole(link.name, y, TEXT, 0)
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
        y = ui.paragraph(c, ui_message("Biscuit Node"), y, GOLD, face=ui.bold)
        if s["error"] and link.state == biscuit.FAILED:
            y = ui.paragraph(c, node_mode_error(s["error"]), y + 2, RED, face=ui.small)
        y = whole(ui_message("Set the Biscuit to Extended node mode, press OK, then add this node from a search on the "
                  "Biscuit. Needs a 6 GHz USB adapter."), y, TEXT, 3)
        whole(ui_message("Reports as ") + reports_as(app), y, MUTED)
        return ui_message("OK start · K3 actions")

    def render_off(self, c, app, s):
        link = app.biscuit
        y = TOP + 2
        c.paste(c.art(LOGO, (48, 48)), (W - 56, y))
        c.text((10, y), ui_message("Biscuit Node"), font("display", 17), GOLD)
        y += 26
        if s["error"] and link.state == biscuit.FAILED:
            y = self.paragraph(c, node_mode_error(s["error"]), y, RED, 9, width=W - 76, lines=3) + 3
        foot = CONTENT_BOTTOM - 13
        self.paragraph(c, HELP, y, TEXT, 10, width=W - 76, lines=max(1, (foot - y) // 13))
        key = "K3" if app.square else "N"
        change = ui_message("takes it off") if app.cfg.get("biscuit_name") == "quartermaster" else ui_message("adds QUARTERMASTER")
        c.text((10, foot), ui_message("Reports as %s  ·  %s %s") % (reports_as(app), key, change), font("ui", 9), MUTED,
               width=W - 20)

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
        lines = [app.biscuit.name or ui_message("No Biscuit yet")]
        if s.get("adapter"):
            lines.append(ui_message("Adapter ") + s["adapter"])
        if s.get("channel"):
            lines.append(ui_message("6 GHz channel %d") % s["channel"])
        said = c.wrap(ui_message("Reports as ") + reports_as(app), W - x0 - 6, font("ui", 8))
        lines += said + [ui_message("On for ") + clock(s.get("seconds", 0))]
        for line in lines:
            if y + 10 > CONTENT_BOTTOM:
                break
            c.text((x0, y + 1), line, font("ui", 8), FAINT if line in said else MUTED, width=W - x0 - 6)
            y += 11
