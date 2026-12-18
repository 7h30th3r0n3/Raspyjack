"""Settings > Home Wi-Fi: join a network with the built-in Wi-Fi so logs can upload."""


from quartermaster.system.language import message as ui_message
from quartermaster.online import homewifi
from quartermaster.ui.gfx import AMBER, CONTENT_BOTTOM, FAINT, GOLD, GREEN, MUTED, RED, TEXT, W, font
from quartermaster.ui.screens.base import TOP, ListMixin, Screen
from quartermaster.ui.screens.dialogs import TextInput

HIDDEN = "hidden"


def rows(view):
    """What the list shows: the networks heard, strongest first, then saved ones not heard now, then a row to add a
    hidden network. Each row: (kind, ssid, network or None, saved or None)."""
    saved = {}
    for row in view.get("saved") or []:
        # A network Quartermaster saved comes before one saved elsewhere for the same name.
        if row["ssid"] not in saved or row["ours"]:
            saved[row["ssid"]] = row
    listed = []
    for network in view.get("networks") or []:
        listed.append(("heard", network["ssid"], network, saved.get(network["ssid"])))
    heard = {row[1] for row in listed}
    for ssid, row in sorted(saved.items(), key=lambda item: item[0].lower()):
        if ssid not in heard:
            listed.append(("saved", ssid, None, row))
    listed.append((HIDDEN, "Add a hidden network", None, None))
    return listed


def status_line(view, busy=""):
    """The line about the built-in Wi-Fi, and its color."""
    if busy:
        return busy, GOLD
    status = view.get("status")
    if status is None:
        return "Looking at the built-in Wi-Fi…", MUTED
    state = status["state"]
    if state == "connected":
        where = status["ssid"] or "a network"
        return ("Joined %s, %s" % (where, status["address"]) if status["address"] else "Joined %s" % where), GREEN
    if state == "joining":
        return "Joining %s…" % (status["ssid"] or "a network"), GOLD
    if state == "off":
        return "The built-in Wi-Fi is off.", AMBER
    if state == "none":
        return "No built-in Wi-Fi found.", AMBER
    return "Not joined to a network.", MUTED


def row_words(kind, network, saved, status):
    """The words on the right of a row, and their color."""
    joined = status and status["state"] == "connected" and network and status["ssid"] == network["ssid"]
    if joined:
        return ui_message("Joined"), GREEN
    if kind == HIDDEN:
        return "", MUTED
    if network is None:
        return "Saved", MUTED
    if network["security"] not in homewifi.SUPPORTED:
        return homewifi.SECURITY_WORDS[network["security"]], FAINT
    words = "%d%% %s" % (network["signal"], homewifi.SECURITY_WORDS[network["security"]])
    return ("Saved " + words if saved else words), GOLD if saved else MUTED


class HomeWifi(Screen, ListMixin):
    title = "HOME WI-FI"
    VISIBLE = 6
    refresh = 1.0

    def __init__(self):
        self.index = self.top = 0
        self.offered = set()

    @staticmethod
    def service(app):
        return app.home_wifi()

    def hints(self, app):
        listed = rows(self.service(app).view)
        self.clamp(len(listed), self.VISIBLE)
        kind, _, _, saved = listed[self.index]
        hints = [("OK", ui_message("Add") if kind == HIDDEN else "Join")]
        if saved is not None and saved["ours"]:
            hints.append(("D", "Forget"))
        return hints + [("F/X", ui_message("Move")), ("Esc", ui_message("Back"))]

    def why_not(self, app):
        """Why nothing can be joined now, or ""."""
        service = self.service(app)
        if app.wardriving:
            return "Stop the wardrive first. Joining a network never runs during one."
        if service.busy:
            return service.busy
        status = service.view.get("status")
        if status is not None and status["state"] in ("none", "off"):
            return status_line(service.view)[0]
        if service.view.get("allowed") is False:
            return ("Quartermaster may not change Wi-Fi here. Log in to the Pi and run sudo nmtui." if app.square else
                    "Quartermaster may not change Wi-Fi here. Join it in the CardputerZero settings.")
        return ""

    def take_result(self, app):
        """A join or forget that just finished: say how it went, and offer to keep the home network out of logs."""
        result = self.service(app).take_result()
        if result is None:
            return
        ok, words = result
        app.toast(words, GREEN if ok else RED, seconds=4.0)
        ssid = words[len("Joined "):] if ok and words.startswith("Joined ") else ""
        if ssid and ssid not in app.cfg.get("ignore", []) and ssid not in self.offered:
            self.offered.add(ssid)
            app.confirm("Keep it out of your logs?", "%s still shows on screen but is never logged or uploaded." % ssid,
                        "Ignore it", lambda: app.ignore(ssid))

    def render(self, c, app):
        service = self.service(app)
        service.refresh()
        self.take_result(app)
        view = service.view
        listed = rows(view)
        self.clamp(len(listed), self.VISIBLE)
        line, color = status_line(view, service.busy)
        c.text((10, TOP), line, font("ui", 9), color, width=W - 20)
        status = view.get("status")
        for row, (kind, ssid, network, saved) in enumerate(listed[self.top:self.top + self.VISIBLE]):
            y = TOP + 14 + row * 15
            if self.top + row == self.index:
                c.select(y - 1, 14)
            words, tint = row_words(kind, network, saved, status)
            c.text((11, y), ssid, font("ui", 10), GOLD if kind == HIDDEN else TEXT, width=W - 120)
            if words:
                c.text_right(W - 14, y + 1, words, font("mono", 9), tint)
        self.scrollbar(c, len(listed), self.VISIBLE, y1=TOP + 14 + self.VISIBLE * 15 - 2)
        note = self.why_not(app)
        c.text((10, CONTENT_BOTTOM - 13), note or "Uses the built-in Wi-Fi only. Saved networks join by themselves.",
               font("ui", 8), AMBER if note and not service.busy else FAINT, width=W - 20)

    def handle(self, key, app):
        service = self.service(app)
        listed = rows(service.view)
        self.clamp(len(listed), self.VISIBLE)
        if self.move(key, len(listed), self.VISIBLE):
            return True
        if key.name not in ("ENTER", "D") or key.repeat:
            return super().handle(key, app)
        kind, ssid, network, saved = listed[self.index]
        refusal = self.why_not(app)
        if refusal:
            app.toast("Stop the wardrive first" if app.wardriving else
                      refusal if len(refusal) < 48 else "Not now: see the line below", AMBER)
            return True
        if key == "D":
            if saved is not None and saved["ours"]:
                app.confirm("Forget %s?" % ssid, "Quartermaster will not join it again.", "Forget",
                            lambda: service.forget(saved), danger=True)
            elif saved is not None:
                app.toast("Set up outside Quartermaster: change it there", AMBER)
            return True
        if kind == HIDDEN:
            app.push(TextInput("Network name", lambda name: self.ask_password(app, name.strip(), None, hidden=True),
                               hint="Exactly as it is, capitals included.", limit=32, strip=False))
        elif saved is not None:
            # Saved with its password already: joined as it is. One saved here with a password that changed since
            # is forgotten with D and joined again.
            service.join_saved(saved)
        elif network["security"] not in homewifi.SUPPORTED:
            app.toast("%s networks cannot be joined here" % homewifi.SECURITY_WORDS[network["security"]], AMBER)
        else:
            self.ask_password(app, ssid, network["security"])
        return True

    @staticmethod
    def ask_password(app, ssid, security, hidden=False):
        if not ssid:
            return
        service = app.home_wifi()
        if security is not None and security not in homewifi.NEEDS_PASSWORD:
            service.join(ssid, security, hidden=hidden)
            return

        def submit(password):
            kind = security
            if kind is None:
                kind = homewifi.PERSONAL if password else homewifi.OPEN
            problem = homewifi.password_problem(kind, password)
            if problem:
                app.toast(problem, RED, seconds=4.0)
                return
            service.join(ssid, kind, password, hidden=hidden)
        hint = "Leave it empty for an open network." if hidden else "Capitals count."
        app.push(TextInput("Password for %s" % ssid, submit, hint=hint, limit=64, secret=True, strip=False,
                           peek=True, ok="Join"))

    def square(self, ui, c, app):
        """On a square HAT: the networks as a list, with what the chosen one is under it."""
        service = self.service(app)
        service.refresh()
        self.take_result(app)
        view = service.view
        listed = rows(view)
        self.clamp(len(listed), self.VISIBLE)
        status = view.get("status")
        entries = []
        for kind, ssid, network, saved in listed:
            words, tint = row_words(kind, network, saved, status)
            if not ui.large and words not in ("Joined", "Saved"):
                words, tint = (("%d%%" % network["signal"]) if network else "", tint)
            entries.append((ssid, words, tint))
        line, color = status_line(view, service.busy)
        note = self.why_not(app)
        text, tint = (note, AMBER) if note and not service.busy else (line, color)
        lines = min(2, len(c.wrap(text, ui.size - 10, ui.small)))
        band = lines * (ui.small.size + 3) + 4
        ui.rows(c, entries, self.index, bottom=ui.bottom - band)
        ui.paragraph(c, text, ui.bottom - band + 3, tint, face=ui.small)
        kind = listed[self.index][0]
        return "OK %s · K3 actions" % ("add" if kind == HIDDEN else "join")
