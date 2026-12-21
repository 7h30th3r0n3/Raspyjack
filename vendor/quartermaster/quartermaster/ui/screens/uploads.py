"""The upload sites of Logs and the upload keys, typed on the device or pasted from a phone."""

import time

from quartermaster.system.language import message as ui_message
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
        return ui_message("Certificate date error. Press I to check the clock."), AMBER
    color = {"busy": MUTED, uploads.DONE: GREEN, uploads.AUTH: RED}.get(state, AMBER)
    return detail, color


def headline(status, now, send=ui_message("Press OK to send")):
    """Where the uploads stand, in one line: (text, color). send says how waiting logs are sent by hand."""
    if status["current"]:
        name, service = status["current"]
        if status.get("current_action") == "poll":
            return ui_message("Checking upload progress at %s") % accounts.SERVICE_NAMES[service], GOLD
        return ui_message("Sending %s to %s") % (name[14:29], accounts.SERVICE_NAMES[service]), GOLD
    if status.get("queue_error"):
        return ui_message("Upload queue could not be saved. Check storage."), AMBER
    if not status["keys"]:
        return ui_message("Add a key to start uploading"), AMBER
    if not status["files"]:
        return ui_message("No finished logs yet"), MUTED
    if status["waiting"]:
        if any(info.get("clock_check") for info in status["services"].values()):
            return ui_message("Check date/time for secure uploads"), AMBER
        if status["next_try"]:
            wait = clock(max(0, status["next_try"] - now))[3:]
            return ui_message("%s waiting. Next try in %s") % (plural(status["waiting"], "upload"), wait), AMBER
        if not status["auto"] and send:
            return ui_message("%s waiting. %s") % (plural(status["waiting"], "upload"), send), AMBER
        return ui_message("%s waiting") % plural(status["waiting"], "upload"), AMBER
    refused = sum(info["refused"] for info in status["services"].values())
    if refused:
        return ui_message("%s refused. Open the log to see why") % plural(refused, "upload"), RED
    return ui_message("Every log has been sent"), GREEN


def upload_line(c, app, status, send=ui_message("Press OK to send")):
    """The line over Logs and over its upload sites: where the uploads stand, and whether they go by themselves."""
    text, color = headline(status, app.uploader.clock(), send)
    c.text((8, TOP - 2), text, font("bold", 10), color, width=W - 100)
    if not app.square and status["waiting"] and not status["current"] and any(
            site.get("clock_check") for site in status["services"].values()):
        c.text_right(W - 8, TOP - 1, ui_message("I  Clock"), font("bold", 9), GOLD)
    else:
        c.text_right(W - 8, TOP - 1, ui_message("Automatic") if status["auto"] else ui_message("Manual"), font("ui", 9), MUTED)


def open_clock(key, app):
    if key != "I" or app.square:
        return False
    from quartermaster.ui.screens.system_clock import SystemClock
    app.push(SystemClock())
    return True


class Uploads(Screen):
    """The upload sites of Logs: the key of each, what it has taken and what it said last."""

    title = ui_message("UPLOAD SITES")
    headline = staticmethod(headline)

    def hints(self, app):
        return [("OK", ui_message("Upload all saved")), ("T", ui_message("Test keys")), ("K", ui_message("Keys")), ("Esc", ui_message("Back"))]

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
                label, fg, bg = ui_message("NO KEY"), MUTED, SURFACE_2
            elif refused:
                label, fg, bg = ui_message("KEY REFUSED"), WHITE, (150, 24, 28)
            else:
                label, fg, bg = ui_message("KEY SAVED"), GOLD, GOLD_DIM
            width = int(c.text_width(label, font("monob", 8))) + 8
            c.pill(W - 10 - width, y + 4, label, font("monob", 8), fg, bg, height=11)
            x = 10
            for count, word, tint in ((info["sent"], ui_message("Sent").lower(), GREEN),
                                      (info["waiting"], None, AMBER),
                                      (info["refused"], ui_message("Refused").lower(), RED)):
                text = ui_message("%d waiting") % count if word is None else "%d %s" % (count, word)
                x += c.text((x, y + 17), text, font("mono", 9), tint if count else FAINT) + 10
            line = test_line(app, service)
            if line is None:
                line = (info["last"], MUTED) if info["last"] else \
                    ((ui_message("Ready"), FAINT) if info["configured"] else
                     (ui_message("Hold K3 and choose Keys") if app.square else ui_message("Press K to add your key"), FAINT))
            c.text_right(W - 10, y + 18, c.fit(line[0], W - 30 - x, font("ui", 8)), font("ui", 8), line[1])

    def handle(self, key, app):
        if open_clock(key, app):
            return True
        if key == "ENTER":
            app.upload_now()
        elif key == "T":
            ready = accounts.ready(app.accounts())
            if not ready:
                app.toast(ui_message("Add a key first: hold K3, then Keys") if app.square else ui_message("Add a key first: press K"), AMBER)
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
            return [("OK", ui_message("Open")), ("F/X", ui_message("Move")), ("Esc", ui_message("Back"))]
        if not app.accounts().get(accounts.FIELDS[self.index - 1][0]):
            return [("OK", ui_message("Type it")), ("T", ui_message("Test")), ("Esc", ui_message("Back"))]
        return [("OK", ui_message("Type it")), ("T", ui_message("Test")), ("D", ui_message("Remove")), ("Esc", ui_message("Back"))]

    def render(self, c, app):
        saved = app.accounts()
        for row in range(len(accounts.FIELDS) + 1):
            y = TOP + row * 17
            if row == self.index:
                c.select(y, 15)
            if row == 0:
                icons.draw(c, "phone", 10, y + 2, 12, GOLD)
                c.text((26, y + 2), ui_message("Set up from a phone or PC"), font("bold", 10), GOLD)
                c.text_right(W - 14, y + 2, ui_message("Easiest  ›"), font("ui", 9), MUTED)
                continue
            field, label, _ = accounts.FIELDS[row - 1]
            value = saved.get(field, "")
            c.text((11, y + 2), label, font("ui", 10), TEXT)
            c.text_right(W - 14, y + 3, accounts.masked(value) if value else ui_message("Not set"), font("mono", 9),
                         GREEN if value else FAINT)
        y = TOP + 5 * 17 + 4
        c.line((8, y, W - 8, y))
        if self.index == 0:
            lines = [(ui_message("Scan a QR code, then paste all your keys in a web page."), MUTED),
                     (ui_message("Or pick a key below and type it with the on-screen keyboard.") if app.square
                      else ui_message("Or pick a key below and type it on the Cardputer."), FAINT)]
        else:
            field, _, where = accounts.FIELDS[self.index - 1]
            lines = [(ui_message("Find it at ") + where, MUTED)]
            line = test_line(app, FIELD_SERVICE[field])
            lines.append(line or (ui_message("Hold K3 and choose Test to check that the key works.") if app.square
                                  else ui_message("Press T to check that the key works."), FAINT))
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
            app.push(TextInput(label, lambda value: app.save_key(field, value), hint=ui_message("Find it at ") + where,
                               limit=accounts.MAX_LENGTH, secret=bool(app.square)))
        elif key == "T":
            if accounts.configured(app.accounts(), service):
                app.test_key(service)
            else:
                app.toast(ui_message("Save the %s key first") % accounts.SERVICE_NAMES[service], AMBER)
        elif key == "D":
            if app.accounts().get(field):
                app.confirm(ui_message("Remove this key?"), ui_message("%s is erased from this device.") % label, ui_message("Remove"),
                            lambda: app.save_key(field, ""), danger=True)
        else:
            return super().handle(key, app)
        return True


class PhoneSetup(Screen):
    title = ui_message("PHONE SETUP")
    refresh = 0.5

    def __init__(self, app):
        self.server = None
        self.error = ""
        self.addresses = []
        self.checked = 0.0
        self.code = (None, None)
        self.check(app)

    def hints(self, app):
        return [("Esc", ui_message("Close the page"))]

    def check(self, app):
        self.checked = time.monotonic()
        self.addresses = app.hw.addresses()
        if self.addresses and self.server is None and not self.error:
            try:
                self.server = app.setup_server().start()
            except OSError as exc:
                self.error = ui_message("The setup page could not start: %s") % (exc.strerror or exc)

    def render(self, c, app):
        if time.monotonic() - self.checked > 3:
            self.check(app)
        if self.error:
            return empty_state(c, "phone", ui_message("Setup page unavailable"), self.error)
        if self.server is None or not self.addresses:
            return empty_state(c, "phone", ui_message("Not on a network"),
                               ui_message("Join a network first in Settings > Home Wi-Fi. This screen updates by itself. You "
                               "can also type keys with the on-screen keyboard.") if app.square else
                               ui_message("Join Wi-Fi first in Settings > Home Wi-Fi. This screen updates by itself. You can "
                               "also type keys on the Cardputer."))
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
        c.text((x, TOP), ui_message("Scan with your phone"), font("bold", 11), GOLD)
        c.text((x, TOP + 16), ui_message("or open this in a browser:"), font("ui", 9), MUTED)
        c.text((x, TOP + 29), url, font("bold", 10), TEXT, width=W - x - 4)
        c.text((x, TOP + 48), "PIN", font("ui", 9), MUTED)
        c.text((x, TOP + 58), "%s %s" % (self.server.pin[:3], self.server.pin[3:]), font("display", 24), GOLD)
        if self.server.locked:
            status, color = ui_message("Too many wrong PINs. Reopen this screen."), RED
        elif self.server.saves:
            status, color = ui_message("Saved from the page ✓"), GREEN
        elif self.server.visits:
            status, color = ui_message("Page opened"), GREEN
        else:
            status, color = ui_message("Waiting for your phone…"), MUTED
        c.text((x, TOP + 91), status, font("ui", 9), color, width=W - x - 4)
        same = ui_message("Use the same network as the Pi.") if app.square else ui_message("Use the same Wi-Fi as the Cardputer.")
        for i, line in enumerate(c.wrap(same + ui_message(" The page closes when you leave this screen."), W - x - 6,
                                        font("ui", 8))[:3]):
            c.text((x, TOP + 105 + i * 10), line, font("ui", 8), FAINT)

    def closed(self, app):
        if self.server is not None:
            self.server.stop()
            self.server = None
