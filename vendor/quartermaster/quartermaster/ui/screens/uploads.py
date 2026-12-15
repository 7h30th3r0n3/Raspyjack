"""The upload sites of Logs and the upload keys, typed on the device or pasted from a phone."""

import time

from quartermaster.online import accounts, qr, uploads
from quartermaster.ui import icons
from quartermaster.ui.gfx import (AMBER, CONTENT_BOTTOM, CONTENT_TOP, FAINT, GOLD, GOLD_DIM, GREEN, MUTED, RED,
                                  SURFACE, SURFACE_2, TEXT, W, clock, font)
from quartermaster.ui.screens.base import TOP, WHITE, ListMixin, Screen, empty_state, plural
from quartermaster.ui.screens.dialogs import TextInput


def test_line(app, service):
    """The latest key check for a site as (text, color), or None."""
    state, detail = app.tests.get(service, ("", ""))
    if not state:
        return None
    if not app.square and detail == uploads.CERTIFICATE_DATE:
        return "Certificate date error. Press I to check the clock.", AMBER
    color = {"busy": MUTED, uploads.DONE: GREEN, uploads.AUTH: RED}.get(state, AMBER)
    return detail, color


def headline(status, now, send="Press OK to send"):
    """Where the uploads stand, in one line: (text, color). send says how waiting logs are sent by hand."""
    if status["current"]:
        name, service = status["current"]
        return "Sending %s to %s" % (name[14:29], accounts.SERVICE_NAMES[service]), GOLD
    if not status["keys"]:
        return "Add a key to start uploading", AMBER
    if not status["files"]:
        return "No finished logs yet", MUTED
    if status["waiting"]:
        if any(info.get("clock_check") for info in status["services"].values()):
            return "Check date/time for secure uploads", AMBER
        if status["next_try"]:
            wait = clock(max(0, status["next_try"] - now))[3:]
            return "%s waiting. Next try in %s" % (plural(status["waiting"], "upload"), wait), AMBER
        if not status["auto"] and send:
            return "%s waiting. %s" % (plural(status["waiting"], "upload"), send), AMBER
        return "%s waiting" % plural(status["waiting"], "upload"), AMBER
    refused = sum(info["refused"] for info in status["services"].values())
    if refused:
        return "%s refused. Open the log to see why" % plural(refused, "upload"), RED
    return "Every log has been sent", GREEN


def upload_line(c, app, status, send="Press OK to send"):
    """The line over Logs and over its upload sites: where the uploads stand, and whether they go by themselves."""
    text, color = headline(status, app.uploader.clock(), send)
    c.text((8, TOP - 2), text, font("bold", 10), color, width=W - 100)
    if not app.square and status["waiting"] and not status["current"] and any(
            site.get("clock_check") for site in status["services"].values()):
        c.text_right(W - 8, TOP - 1, "I  Clock", font("bold", 9), GOLD)
    else:
        c.text_right(W - 8, TOP - 1, "Automatic" if status["auto"] else "Manual", font("ui", 9), MUTED)


def open_clock(key, app):
    if key != "I" or app.square:
        return False
    from quartermaster.ui.screens.system_clock import SystemClock
    app.push(SystemClock())
    return True


class Uploads(Screen):
    """The upload sites of Logs: the key of each, what it has taken and what it said last."""

    title = "UPLOAD SITES"
    headline = staticmethod(headline)

    def hints(self, app):
        return [("OK", "Upload now"), ("T", "Test keys"), ("K", "Keys"), ("Esc", "Back")]

    def render(self, c, app):
        status = app.upload_status()
        upload_line(c, app, status)
        for i, service in enumerate(uploads.SERVICES):
            info = status["services"][service]
            y = TOP + 14 + i * 38
            c.rect((4, y, W - 4, y + 35), fill=SURFACE, radius=5)
            c.text((10, y + 3), info["name"], font("bold", 11), TEXT)
            refused = info["blocked"] or info["last_state"] == uploads.AUTH
            if not info["configured"]:
                label, fg, bg = "NO KEY", MUTED, SURFACE_2
            elif refused:
                label, fg, bg = "KEY REFUSED", WHITE, (150, 24, 28)
            else:
                label, fg, bg = "KEY SAVED", GOLD, GOLD_DIM
            width = int(c.text_width(label, font("monob", 8))) + 8
            c.pill(W - 10 - width, y + 4, label, font("monob", 8), fg, bg, height=11)
            x = 10
            for count, word, tint in ((info["sent"], "sent", GREEN), (info["waiting"], "waiting", AMBER),
                                      (info["refused"], "refused", RED)):
                x += c.text((x, y + 17), "%d %s" % (count, word), font("mono", 9), tint if count else FAINT) + 10
            line = test_line(app, service)
            if line is None:
                line = (info["last"], MUTED) if info["last"] else \
                    (("Ready", FAINT) if info["configured"] else
                     ("Hold K3 and choose Keys" if app.square else "Press K to add your key", FAINT))
            c.text_right(W - 10, y + 18, c.fit(line[0], W - 30 - x, font("ui", 8)), font("ui", 8), line[1])

    def handle(self, key, app):
        if open_clock(key, app):
            return True
        if key == "ENTER":
            app.upload_now()
        elif key == "T":
            ready = accounts.ready(app.accounts())
            if not ready:
                app.toast("Add a key first: hold K3, then Keys" if app.square else "Add a key first: press K", AMBER)
            for service in ready:
                app.test_key(service)
        elif key == "K":
            app.push(Keys())
        else:
            return super().handle(key, app)
        return True


FIELD_SERVICE = {field: service for service, fields in accounts.SERVICES.items() for field in fields}


class Keys(Screen, ListMixin):
    title = "KEYS"
    VISIBLE = 5

    def __init__(self):
        self.index = self.top = 0

    def hints(self, app):
        if self.index == 0:
            return [("OK", "Open"), ("F/X", "Move"), ("Esc", "Back")]
        if not app.accounts().get(accounts.FIELDS[self.index - 1][0]):
            return [("OK", "Type it"), ("T", "Test"), ("Esc", "Back")]
        return [("OK", "Type it"), ("T", "Test"), ("D", "Remove"), ("Esc", "Back")]

    def render(self, c, app):
        saved = app.accounts()
        for row in range(len(accounts.FIELDS) + 1):
            y = TOP + row * 17
            if row == self.index:
                c.select(y, 15)
            if row == 0:
                icons.draw(c, "phone", 10, y + 2, 12, GOLD)
                c.text((26, y + 2), "Set up from a phone or PC", font("bold", 10), GOLD)
                c.text_right(W - 14, y + 2, "Easiest  ›", font("ui", 9), MUTED)
                continue
            field, label, _ = accounts.FIELDS[row - 1]
            value = saved.get(field, "")
            c.text((11, y + 2), label, font("ui", 10), TEXT)
            c.text_right(W - 14, y + 3, accounts.masked(value) if value else "Not set", font("mono", 9),
                         GREEN if value else FAINT)
        y = TOP + 5 * 17 + 4
        c.line((8, y, W - 8, y))
        if self.index == 0:
            lines = [("Scan a QR code, then paste all your keys in a web page.", MUTED),
                     ("Or pick a key below and type it with the on-screen keyboard." if app.square
                      else "Or pick a key below and type it on the Cardputer.", FAINT)]
        else:
            field, _, where = accounts.FIELDS[self.index - 1]
            lines = [("Find it at " + where, MUTED)]
            line = test_line(app, FIELD_SERVICE[field])
            lines.append(line or ("Hold K3 and choose Test to check that the key works." if app.square
                                  else "Press T to check that the key works.", FAINT))
        for i, (text, color) in enumerate(lines):
            c.text((10, y + 5 + i * 13), text, font("ui", 9), color, width=W - 20)

    def handle(self, key, app):
        if open_clock(key, app):
            return True
        if self.move(key, len(accounts.FIELDS) + 1, self.VISIBLE):
            return True
        if self.index == 0:
            if key == "ENTER":
                app.push(PhoneSetup(app))
                return True
            return super().handle(key, app)
        field, label, where = accounts.FIELDS[self.index - 1]
        service = FIELD_SERVICE[field]
        if key == "ENTER":
            app.push(TextInput(label, lambda value: app.save_key(field, value), hint="Find it at " + where,
                               limit=accounts.MAX_LENGTH, secret=bool(app.square)))
        elif key == "T":
            if accounts.configured(app.accounts(), service):
                app.test_key(service)
            else:
                app.toast("Save the %s key first" % accounts.SERVICE_NAMES[service], AMBER)
        elif key == "D":
            if app.accounts().get(field):
                app.confirm("Remove this key?", "%s is erased from this device." % label, "Remove",
                            lambda: app.save_key(field, ""), danger=True)
        else:
            return super().handle(key, app)
        return True


class PhoneSetup(Screen):
    title = "PHONE SETUP"
    refresh = 0.5

    def __init__(self, app):
        self.server = None
        self.error = ""
        self.addresses = []
        self.checked = 0.0
        self.code = (None, None)
        self.check(app)

    def hints(self, app):
        return [("Esc", "Close the page")]

    def check(self, app):
        self.checked = time.monotonic()
        self.addresses = app.hw.addresses()
        if self.addresses and self.server is None and not self.error:
            try:
                self.server = app.setup_server().start()
            except OSError as exc:
                self.error = "The setup page could not start: %s" % (exc.strerror or exc)

    def render(self, c, app):
        if time.monotonic() - self.checked > 3:
            self.check(app)
        if self.error:
            return empty_state(c, "phone", "Setup page unavailable", self.error)
        if self.server is None or not self.addresses:
            return empty_state(c, "phone", "Not on a network",
                               "Join a network first in Settings > Home Wi-Fi. This screen updates by itself. You "
                               "can also type keys with the on-screen keyboard." if app.square else
                               "Join Wi-Fi first in Settings > Home Wi-Fi. This screen updates by itself. You can "
                               "also type keys on the Cardputer.")
        url = "http://%s:%d" % (self.addresses[0], self.server.port)
        link = "%s/#%s" % (url, self.server.pin)
        if self.code[0] != link:
            try:
                self.code = (link, qr.image(link, scale=4, border=2))
            except ValueError:
                self.code = (link, None)
        picture = self.code[1]
        x = 8
        if picture is not None:
            c.paste(picture, (4, CONTENT_TOP + (CONTENT_BOTTOM - CONTENT_TOP - picture.height) // 2 + 1))
            x = 4 + picture.width + 8
        c.text((x, TOP), "Scan with your phone", font("bold", 11), GOLD)
        c.text((x, TOP + 16), "or open this in a browser:", font("ui", 9), MUTED)
        c.text((x, TOP + 29), url, font("bold", 10), TEXT, width=W - x - 4)
        c.text((x, TOP + 48), "PIN", font("ui", 9), MUTED)
        c.text((x, TOP + 58), "%s %s" % (self.server.pin[:3], self.server.pin[3:]), font("display", 24), GOLD)
        if self.server.locked:
            status, color = "Too many wrong PINs. Reopen this screen.", RED
        elif self.server.saves:
            status, color = "Saved from the page ✓", GREEN
        elif self.server.visits:
            status, color = "Page opened", GREEN
        else:
            status, color = "Waiting for your phone…", MUTED
        c.text((x, TOP + 91), status, font("ui", 9), color, width=W - x - 4)
        same = "Use the same network as the Pi." if app.square else "Use the same Wi-Fi as the Cardputer."
        for i, line in enumerate(c.wrap(same + " The page closes when you leave this screen.", W - x - 6,
                                        font("ui", 8))[:3]):
            c.text((x, TOP + 105 + i * 10), line, font("ui", 8), FAINT)

    def closed(self, app):
        if self.server is not None:
            self.server.stop()
            self.server = None
