"""Biscuit node, under Node in the menu: run as the 6 GHz node of a Biscuit, Biscuit Pro or Biscuit Ultra, added from
a node search on the Biscuit."""

from quartermaster.nodes import biscuit
from quartermaster.ui.gfx import (AMBER, CONTENT_BOTTOM, CYAN, FAINT, GOLD, GREEN, MUTED, RED, SURFACE, TEXT, W, clock,
                                  font)
from quartermaster.ui.screens import TOP, Screen

WORDS = {
    biscuit.STARTING: ("Starting", "Putting the 6 GHz adapter in node mode.", GOLD),
    biscuit.SEARCHING: ("Waiting", "Search for nodes in the Biscuit manager app and add this one. It shows as a "
                        "Pager.", AMBER),
    biscuit.JOINED: ("Joined", "Start a wardrive on the Biscuit to scan 6 GHz for it.", GOLD),
    biscuit.SCANNING: ("Scanning", "Scanning 6 GHz for the Biscuit.", GREEN),
    biscuit.SECURE: ("Secure mode", "Set the Biscuit to Extended node mode.", RED),
    biscuit.OLD: ("Old firmware", "This Biscuit takes no 6 GHz nodes. Update it to v1.7.0 or newer.", AMBER),
    biscuit.STOPPING: ("Stopping", "Putting the adapter back.", GOLD),
    biscuit.FAILED: ("Stopped", "Node mode stopped.", RED),
    biscuit.OFF: ("Off", "", MUTED),
}
LOGO = "biscuitshop-logo.png"
BUSY = "Stop %s first: node mode scans 6 GHz only."
OTHER = "Stop the %s node first: one node mode at a time."
HELP = ("Set your Biscuit, Biscuit Pro or Biscuit Ultra to Extended node mode and press OK here. Then search for "
        "nodes in the Biscuit manager app and add this one. It shows on the Biscuit as a Pager and scans 6 GHz only, "
        "with a 6 GHz USB adapter.")
NAMES = ("pager", "quartermaster")
RUNNING = "Stop the node to change its name."


def summary(app, link=None, words=WORDS):
    """The word the Node menu shows for a node mode, and its color."""
    link = app.biscuit if link is None else link
    if link.running:
        word, _, color = words.get(link.state, words[biscuit.FAILED])
        return word, color
    return ("Stopped", AMBER) if link.state == biscuit.FAILED else ("Off", MUTED)


def reports_as(app):
    """What the node tells the Biscuit it is: what the helper sends while it runs, and what the setting asks for
    before that."""
    if app.biscuit.running:
        return app.biscuit.firmware
    return biscuit.FIRMWARE + (biscuit.TAG if app.cfg.get("biscuit_name") == "quartermaster" else "")


class BiscuitNode(Screen):
    title = "BISCUIT NODE"
    refresh = 0.5

    def hints(self, app):
        if app.biscuit.running:
            return [("OK", "Stop node"), ("Esc", "Back")]
        return [("OK", "Start node"), ("N", "Name"), ("Esc", "Back")]

    def ready(self, app):
        link = app.biscuit
        link.device, link.diy = ("pi" if app.square else "cardputer"), bool(app.square)
        link.tag = app.cfg.get("biscuit_name") == "quartermaster"
        if app.jcmk.running:
            app.toast(OTHER % "JCMK", AMBER, 4)
            return False
        if app.wardriving or app.recon_running:
            app.toast(BUSY % ("the wardrive" if app.wardriving else "Recon"), AMBER, 4)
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
                app.toast("Reports as " + reports_as(app), seconds=4)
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
            counts = [(label, s.get(key) or 0) for label, key in (("6 GHz heard", "heard"), ("Sent", "sent"),
                                                                  ("Waiting", "queued"))]
            if (scanning or any(count for _, count in counts)) and \
                    y + len(counts) * (ui.body.size + 4) <= ui.bottom:
                for label, count in counts:
                    y = ui.paragraph(c, "%s  %s" % (label, format(count, ",")), y + 1, TEXT)
            if s.get("channel"):
                y = whole("6 GHz channel %d" % s["channel"], y, MUTED, 1)
            if scanning:
                whole(detail, y, MUTED)
            return "OK stop · K2 back"
        y = ui.paragraph(c, "Biscuit Node", y, GOLD, face=ui.bold)
        if s["error"] and link.state == biscuit.FAILED:
            y = ui.paragraph(c, s["error"], y + 2, RED, face=ui.small)
        y = whole("Set the Biscuit to Extended node mode, press OK, then add this node from a search on the "
                  "Biscuit. Needs a 6 GHz USB adapter.", y, TEXT, 3)
        whole("Reports as " + reports_as(app), y, MUTED)
        return "OK start · K3 actions"

    def render_off(self, c, app, s):
        link = app.biscuit
        y = TOP + 2
        c.paste(c.art(LOGO, (48, 48)), (W - 56, y))
        c.text((10, y), "Biscuit Node", font("display", 17), GOLD)
        y += 26
        if s["error"] and link.state == biscuit.FAILED:
            y = self.paragraph(c, s["error"], y, RED, 9, width=W - 76, lines=3) + 3
        foot = CONTENT_BOTTOM - 13
        self.paragraph(c, HELP, y, TEXT, 10, width=W - 76, lines=max(1, (foot - y) // 13))
        key = "K3" if app.square else "N"
        change = "takes it off" if app.cfg.get("biscuit_name") == "quartermaster" else "adds QUARTERMASTER"
        c.text((10, foot), "Reports as %s  ·  %s %s" % (reports_as(app), key, change), font("ui", 9), MUTED,
               width=W - 20)

    def render_node(self, c, app, s):
        word, detail, color = WORDS.get(s["state"], WORDS[biscuit.FAILED])
        tiles = [("6 GHz heard", s.get("heard", 0), GOLD), ("Sent", s.get("sent", 0), GREEN),
                 ("Updates", s.get("updates", 0), CYAN), ("Waiting", s.get("queued", 0), MUTED)]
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
        lines = [app.biscuit.name or "No Biscuit yet"]
        if s.get("adapter"):
            lines.append("Adapter " + s["adapter"])
        if s.get("channel"):
            lines.append("6 GHz channel %d" % s["channel"])
        said = c.wrap("Reports as " + reports_as(app), W - x0 - 6, font("ui", 8))
        lines += said + ["On for " + clock(s.get("seconds", 0))]
        for line in lines:
            if y + 10 > CONTENT_BOTTOM:
                break
            c.text((x0, y + 1), line, font("ui", 8), FAINT if line in said else MUTED, width=W - x0 - 6)
            y += 11
