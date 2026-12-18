"""LoRa, in Radio: the mesh nodes the Cap LoRa-1262 hears, the public chat and the packets as they come in.

During a wardrive it shows what the wardrive's own listener hears and changes nothing about it: it never sends
then. Outside one it listens by itself for as long as the screen is open, and keeps nothing. Public chat is read
only while this screen is open, kept in memory, and gone when it closes. Once sending is switched on, S in the chat
sends a public message, and only then: nothing is ever sent by itself.
"""

import time

from quartermaster.system.language import message as ui_message
from quartermaster.ui.status_text import status_message
from quartermaster.lora import mesh, session, sx1262
from quartermaster.ui.gfx import AMBER, CYAN, FAINT, GOLD, GREEN, MUTED, RED, TEXT, VIOLET, W, ago, font
from quartermaster.ui.screens import TOP, Details, ListMixin, Picker, Screen, TextInput, empty_state, plural

LORA_STATUSES = (
    ui_message('Looking for it'),
    ui_message('Not found. Plug it in, then switch on.'),
    ui_message('Parts are missing. Reinstall Quartermaster.'),
    ui_message('No permission yet. Restart once.'),
    ui_message('In use by another app'),
    ui_message('Off in Settings'),
    ui_message('Starting'),
    ui_message('Listening'),
    ui_message('No LoRa band for this country'),
    ui_message('It stopped. Trying again soon.'),
    ui_message('Removed. Listens again once it is back.'),
    ui_message('Sending is off'),
    ui_message('Set your country first'),
    ui_message('Sending is not offered in this country'),
    ui_message("This channel is outside your country's band"),
    ui_message('The airtime limit for this hour is reached'),
    ui_message('MeshCore needs GPS time or an internet-synchronized clock'),
    ui_message('No free moment to send came'),
    ui_message('That network is not listened to now'),
    ui_message('The radio did not finish sending'),
    ui_message('Listening stopped before it went out'),
    ui_message('The radio failed'),
    ui_message('Too many messages are waiting'),
    ui_message('LoRa is not listening'),
    ui_message('Sending is off during a wardrive'),
    ui_message('Sending is not possible now'),
    ui_message('No LoRa identity'),
    ui_message('This channel cannot be sent on'),
    ui_message('The message could not be made'),
    ui_message('Encryption is not available'),
    ui_message('The message is too long'),
    ui_message('Type a message first'),
    ui_message('Too long: %d of %d bytes'),
    ui_message('Give a name first'),
    ui_message('A name cannot have a colon'),
    ui_message('The name is too long'),
    ui_message('Sent'),
    ui_message('Sending'),
    ui_message('Not sent'),
    ui_message('Repeated by %d'),
    ui_message('No repeat heard'),
    ui_message('Low'),
    ui_message('Normal'),
    ui_message('High'),
    ui_message('All in turn'),
    ui_message('Message'),
    ui_message('Unreadable'),
    ui_message('From the internet'),
    ui_message('Node info'),
    ui_message('Position'),
    ui_message('Packet'),
)


def lora_words(value):
    return status_message(value, LORA_STATUSES)

NETWORK_COLOR = {"meshtastic": GREEN, "meshcore": VIOLET}
NETWORK_NAME = {"meshtastic": "Meshtastic", "meshcore": "MeshCore"}
ROLE_WORDS = {"CLIENT": ui_message("Client"), "CLIENT_MUTE": ui_message("Client, mute"), "ROUTER": ui_message("Router"), "ROUTER_CLIENT": ui_message("Router"),
              "REPEATER": ui_message("Repeater"), "TRACKER": ui_message("Tracker"), "SENSOR": ui_message("Sensor"), "TAK": "TAK",
              "CLIENT_HIDDEN": ui_message("Client, hidden"), "LOST_AND_FOUND": ui_message("Lost and found"), "TAK_TRACKER": ui_message("TAK tracker"),
              "ROUTER_LATE": ui_message("Router, late"), "CLIENT_BASE": ui_message("Client, base"), "COMPANION": ui_message("Companion"),
              "ROOM_SERVER": ui_message("Room server")}
STRONG_DBM, FAIR_DBM = -90, -110
VIEWS = ("nodes", "chat", "packets")
VIEW_NAMES = {"nodes": ui_message("Nodes"), "chat": ui_message("Chat"), "packets": ui_message("Packets")}
SEND_NAMES = {"longfast": "Meshtastic LongFast", "longturbo": "Meshtastic LongTurbo", "meshcore": "MeshCore Public"}
SEND_ON = (ui_message("Messages go out by radio on public channels that anyone can read, under a name made for this "
           "device. Nothing is sent by itself, and a wardrive never sends."))
NAME_FIELDS = (("long_name", ui_message("Meshtastic name"), 39), ("short_name", ui_message("Short name"), 4),
               ("meshcore_name", ui_message("MeshCore name"), 31))
SOURCES = (("auto", ui_message("Auto"), ui_message("Cap first, then USB")), ("cap", ui_message("LoRa cap only"), ui_message("Keep USB sticks free")),
           ("usb", ui_message("USB LoRa only"), "MeshStick, MeshToad, Glytch"))


class LoraMenu(Picker):
    """Make messaging and the active hardware discoverable without keyboard shortcuts."""

    def __init__(self, app):
        options = [("chat", ui_message("Messaging"), "Meshtastic / MeshCore"), ("nodes", ui_message("Mesh nodes"), ui_message("Discover nearby nodes")),
                   ("packets", ui_message("Packets"), ui_message("Live receive feed")), ("radio", ui_message("Radio device"), radio_name(app)),
                   ("logs", ui_message("Saved mesh logs"), ui_message("Upload to WDGWars / Wardrift"))]
        super().__init__("LoRa", options, None, lambda choice: self.open(app, choice))

    @staticmethod
    def open(app, choice):
        if choice == "logs":
            from quartermaster.ui.screens.logs import Logs
            return app.push(Logs("mesh"))
        if choice == "radio":
            return LoraMenu.device(app)
        if choice != "chat" or app.wardriving:
            return app.push(LoraScreen(app, view=choice))
        choices = [(key, SEND_NAMES[key], ui_message("Stay on this network")) for key in SEND_NAMES
                   if sx1262.listen(app.cfg.get("country", "US"), key)]
        if not choices:
            return app.toast(ui_message("Set a supported country in Settings first"), AMBER, 5)

        def selected(network):
            app.lora_listen(network)
            app.push(LoraScreen(app, view="chat"))
        current = app.cfg.get("lora_listen")
        return app.push(Picker(ui_message("Message on"), choices, current, selected))

    @staticmethod
    def device(app):
        if app.wardriving:
            return app.toast(ui_message("Stop and save the wardrive before changing its radio"), AMBER, 5)
        choices = [row for row in SOURCES if row[0] != "cap" or app.cap.cardputer]

        def selected(source):
            if app.wardriving:
                return app.toast(ui_message("Save and stop the wardrive before changing its radio"), AMBER, 5)
            live = app.lora
            app.lora_close()
            if live is not None and live._thread is not None and live._thread.is_alive():
                app.lora = live
                return app.toast(ui_message("The radio is still stopping. Try again."), AMBER, 5)
            # A probe also owns its radio. Let it finish before starting another one.
            app.cap.wait(1)
            threads = [getattr(owner, "_thread", None) for owner in (app.cap, app.cap.cap)]
            if any(thread is not None and thread.is_alive() for thread in threads):
                return app.toast(ui_message("The radio is still being checked. Try again."), AMBER, 5)
            app.cap.source = source
            app.cap.refresh()
            app.change("lora_source", source)
            app.cap.start(app.cfg.get("lora", "auto") is not False)
            app.toast(ui_message("LoRa radio: ") + next(row[1] for row in SOURCES if row[0] == source), GOLD, 4)
        return app.push(Picker(ui_message("LoRa radio"), choices, app.cfg.get("lora_source", "auto"), selected))


def signal_color(rssi):
    """LoRa is heard far weaker than Wi-Fi, so its own steps."""
    if rssi is None:
        return FAINT
    return GREEN if rssi >= STRONG_DBM else TEXT if rssi >= FAIR_DBM else MUTED


def hops_words(hops):
    return "—" if hops is None else ui_message("direct") if hops == 0 else plural(hops, "hop")


def shown_name(node):
    return node.name or node.short_name or ("!" + node.id if node.network == "meshtastic" else node.id[:8])


def radio_name(app):
    """What the LoRa radio in use is called: the LoRa cap, or the stick by its name."""
    return getattr(app.cap, "label", ui_message("LoRa cap"))


def why_quiet(app):
    """Why nothing listens right now, as (title, detail), or None when something does or soon will."""
    cap, on = app.cap, app.cfg.get("lora", "auto")
    country = app.cfg.get("country", "US")
    if on is False:
        return ui_message("LoRa is off"), ui_message("Turn on LoRa mesh nodes in Settings to listen.")
    stick = getattr(cap, "kind", "cap") == "stick"
    if cap.state == sx1262.CHECKING:
        return ui_message("Looking for the %s") % (ui_message("stick") if stick else ui_message("cap")), ui_message("This takes a few seconds.")
    if not cap.found and not (on is True and cap.state == sx1262.ABSENT):
        # On, unlike Auto, never looks for the cap again: there the listening itself finds out, as in a wardrive.
        if getattr(cap, "stick_failed", False) and cap.state == sx1262.ABSENT:
            return ui_message("The stick did not answer"), ui_message("It is not a LoRa stick Quartermaster knows. Plug it in again.")
        if cap.state in (sx1262.ABSENT, sx1262.OFF):
            if not getattr(cap, "cardputer", True):
                return ui_message("No USB LoRa radio"), ui_message("Connect a supported MeshStick or MeshToad USB radio.")
            if getattr(cap, "source", "auto") == "usb":
                return ui_message("No USB LoRa radio"), ui_message("Plug in a MeshStick, MeshToad or Glytch Mod. Auto also allows the cap.")
            return ui_message("No LoRa cap"), ui_message("Fit the Cap LoRa-1262 or choose Auto to use a USB LoRa stick.")
        return ui_message("The %s cannot listen") % (ui_message("stick") if stick else ui_message("cap")), \
            lora_words(mesh.WORDS.get(cap.state, mesh.WORDS[mesh.FAILED]))
    if not sx1262.plan(country):
        return ui_message("No LoRa band"), lora_words(mesh.WORDS[mesh.NO_BAND]) + "."
    if app.wardriving:
        return (ui_message("Starting"), ui_message("The wardrive starts listening in a moment.")) if app.drive.mesh is None else None
    if not app.cfg.get("country_set"):
        return ui_message("Set your country"), ui_message("LoRa uses a different band in each region. Set your country in Settings.")
    return None


def value(app):
    """What the Radio list says beside LoRa: (text, color)."""
    if app.cfg.get("lora", "auto") is False:
        return ui_message("Off"), MUTED
    live = app.drive.mesh if app.wardriving else app.lora
    if live is not None:
        status = live.status()
        if status["state"] == mesh.LISTENING:
            return (ui_message("%d heard") % status["nodes"], GREEN) if app.wardriving else (ui_message("Listening"), GREEN)
        if status["state"] == mesh.STARTING:
            return ui_message("Starting"), MUTED
        return (ui_message("No band"), MUTED) if status["state"] == mesh.NO_BAND else (ui_message("Restarting"), AMBER)
    state = app.cap.state
    if state == sx1262.FOUND:
        if not sx1262.plan(app.cfg.get("country", "US")):
            return ui_message("No band"), MUTED
        return (ui_message("Starting"), MUTED) if app.wardriving else (ui_message("Ready"), GOLD)
    if state == sx1262.CHECKING:
        return ui_message("Checking"), MUTED
    if getattr(app.cap, "source", "auto") == "usb" and state in (sx1262.ABSENT, sx1262.OFF):
        return ui_message("No USB radio"), MUTED
    missing = ui_message("No cap") if getattr(app.cap, "cardputer", True) else ui_message("No USB radio")
    return (missing, MUTED) if state in (sx1262.ABSENT, sx1262.OFF) else (ui_message("Unavailable"), AMBER)


def sent_words(feed, said, now):
    """What stands beside a message of our own: (words, whether it is a problem)."""
    from quartermaster.lora import sending
    if feed is None:
        words, trouble = sending.state_words(None, now - said.at)
        return lora_words(words), trouble
    # "No repeat heard" is counted from when it went on air, not from when it was typed: it may have waited.
    # The state is read first: one that goes on air between the two looks is then still "Sending" this once.
    status = feed.status(said.id)
    since = feed.sent_at(said.id)
    words, trouble = sending.state_words(status, now - (since if since is not None else said.at))
    return lora_words(words), trouble


class LoraScreen(Screen, ListMixin):
    title = "LORA"
    VISIBLE = 7
    refresh = 1.0

    def __init__(self, app, view="nodes"):
        self.index = self.top = 0
        self.view, self.chosen = view, None
        self._rows = []
        app.lora_open()

    def hints(self, app):
        other = [("Tab", VIEW_NAMES[VIEWS[(VIEWS.index(self.view) + 1) % len(VIEWS)]])]
        other.append(("U", ui_message("Upload logs") if app.square else ui_message("Uploads")))
        if not app.wardriving and app.lora is not None:
            other.append(("L", ui_message("Listen")))
            if self.view == "nodes":
                other.append(("W", ui_message("Drive")))
            elif self.view == "chat":
                other.append(("S", ui_message("Send")))
        if self.view == "nodes" and self._rows:
            return [("OK", ui_message("Details"))] + other + [("Esc", ui_message("Back"))]
        if self.view == "chat" and self._rows:
            return [("OK", ui_message("Read"))] + other + [("Esc", ui_message("Back"))]
        return other + [("Esc", ui_message("Back"))]

    @staticmethod
    def listen(app):
        """Choose what to listen to: one network all the time, or each in turn."""
        if app.wardriving:
            return app.toast(ui_message("A wardrive listens to each network in turn."))
        if app.lora is None:
            return None
        country = app.cfg.get("country", "US")
        choices = []
        for value, text in sx1262.LISTEN:
            found = sx1262.listen(country, value)
            if found and (value != "all" or len(found) > 1):
                choices.append((value, lora_words(text), ui_message("%d s each") % sx1262.DWELL_SECONDS if value == "all" else
                                "%.3f MHz" % (found[0].frequency_hz / 1e6)))
        current = app.cfg.get("lora_listen", "all")
        return app.push(Picker(ui_message("Listen to"), choices, current if any(c[0] == current for c in choices) else "all",
                               app.lora_listen))

    @staticmethod
    def drive(app):
        """Start a LoRa wardrive: mesh nodes alone are logged, and no other radio is started for it."""
        if app.wardriving:
            return None
        quiet = why_quiet(app)
        if quiet:
            return app.toast(quiet[0], AMBER, 5)
        if app.lora is not None and app.lora.state in (mesh.FAILED, mesh.REMOVED, mesh.NO_BAND):
            return app.toast(ui_message("The %s is not listening") % radio_name(app), AMBER, 5)
        return app.confirm(ui_message("Start a LoRa wardrive?"), ui_message("Only mesh nodes are logged. Wi-Fi and Bluetooth are not "
                           "scanned on this drive. Your settings stay as they are."), ui_message("Start"),
                           lambda: app.start_wardrive(lora_only=True), default=1)

    @staticmethod
    def send(app):
        """Send a public message: ask first to switch sending on, then on which network, then for the words."""
        if app.wardriving:
            return app.toast(ui_message("Sending is off during a wardrive"), AMBER, 4)
        if app.lora is None:
            return None
        if app.cfg.get("lora_tx") is not True:
            from quartermaster.lora import sending
            if sending.rule(app.cfg.get("country")) is None or not app.cfg.get("country_set"):
                # Nothing is switched on and no name is made where nothing could be sent.
                return app.toast(lora_words(sending.WORDS["region" if app.cfg.get("country_set") else "country"]), AMBER, 5)
            return app.confirm(ui_message("Turn on LoRa sending?"), SEND_ON, ui_message("Turn on"), lambda: LoraScreen.send_on(app))
        return LoraScreen.send_where(app)

    @staticmethod
    def send_on(app):
        # The name is made before the switch goes on: where it cannot be saved, sending stays off.
        try:
            app.lora_sending().ensure()
        except OSError:
            return app.toast(ui_message("The LoRa name could not be read or saved"), RED, 5)
        app.change("lora_tx", True)
        return LoraScreen.send_where(app)

    @staticmethod
    def send_off(app):
        app.change("lora_tx", False)
        return app.toast(ui_message("LoRa sending is off"), GOLD, 4)

    @staticmethod
    def send_where(app):
        from quartermaster.lora import sending
        sender, live = app.lora_sending(), app.lora
        if live is None:
            return None
        off = [("off", ui_message("Sending"), ui_message("On"))]

        def chosen(choice):
            if choice == "off":
                return LoraScreen.send_off(app)
            return LoraScreen.setup(app) if choice == "setup" else LoraScreen.compose(app, choice)
        if sending.rule(app.cfg.get("country")) is None or not app.cfg.get("country_set"):
            # Sending was switched on in another country. Nothing can go out here, so no name is made or
            # replaced: only the names there are, and the switch to turn sending off, are offered.
            app.toast(lora_words(sending.WORDS["region" if app.cfg.get("country_set") else "country"]), AMBER, 5)
            options = [("setup", ui_message("Names and power"), "%d dBm" % sending.power(app.cfg))] if sender.load() else off
            return app.push(Picker(ui_message("Send a message"), options, None, chosen))
        try:
            sender.ensure()
        except OSError:
            # Without a name nothing is sent, but the switch can still be turned off.
            app.toast(ui_message("The LoRa name could not be read or saved"), RED, 5)
            return app.push(Picker(ui_message("Send a message"), off, None, chosen))
        app.lora_arm()      # the node just made is this device's own from here on
        if sender.replaced:
            sender.replaced = False
            app.toast(ui_message("A new LoRa name and node number were made"), AMBER, 5)
        options = [(choice, SEND_NAMES[choice], ui_message("as %s") % sender.name_on(choice)) for choice in SEND_NAMES
                   if sending.profile_for(app.cfg, choice) in live.plan]
        options.append(("setup", ui_message("Names and power"), "%d dBm" % sending.power(app.cfg)))
        current = app.lora_send_choice if any(o[0] == app.lora_send_choice for o in options) else options[0][0]
        return app.push(Picker(ui_message("Send a message"), options, current, chosen))

    @staticmethod
    def compose(app, choice):
        from quartermaster.lora import meshsend, sending
        sender = app.lora_sending()
        reason = sender.why_not(app.lora, choice)
        if reason:
            return app.toast(lora_words(sending.WORDS[reason]), AMBER, 5)
        app.lora_send_choice = choice

        def ask(initial=""):
            used, limit = sender.budget()
            return app.push(TextInput(SEND_NAMES[choice], submit, initial=initial, limit=sender.room(choice),
                                      ok=ui_message("Send"), hint=ui_message("Public: anyone can read it. Sent as %s. On air this hour: "
                                      "%d of %d s.") % (sender.name_on(choice), round(used), limit)))

        def submit(text):
            try:
                sender.send(app.lora, choice, text)
            except meshsend.SendError as exc:
                # What was typed is not lost with the try: it is offered again.
                if text.strip():
                    ask(text)
                app.toast(lora_words(str(exc)), AMBER, 5)
            except OSError:
                ask(text)
                app.toast(ui_message("The LoRa name could not be read or saved"), RED, 5)
        return ask()

    @staticmethod
    def setup(app):
        """The names this Cardputer sends under, how strongly it sends, and the switch to stop sending."""
        from quartermaster.lora import sending
        sender = app.lora_sending()
        identity = sender.identity
        names = {"long_name": identity["meshtastic"]["long_name"], "short_name": identity["meshtastic"]["short_name"],
                 "meshcore_name": identity["meshcore"]["name"]}
        options = [(field, label, names[field]) for field, label, _ in NAME_FIELDS]
        options.append(("power", ui_message("Power"), next("%s, %s" % (lora_words(word), dbm) for value, word, dbm in sending.POWERS
                                               if value == sending.power(app.cfg))))
        options.append(("off", ui_message("Sending"), ui_message("On")))

        def chosen(what):
            if what == "off":
                return LoraScreen.send_off(app)
            if what == "power":
                return app.push(Picker(ui_message("Power"), [(value, lora_words(word), dbm) for value, word, dbm in sending.POWERS],
                                       sending.power(app.cfg), lambda value: app.change("lora_tx_dbm", value)))
            limit = next(size for field, _, size in NAME_FIELDS if field == what)

            def named(value):
                try:
                    sender.rename(what, value)
                except ValueError as exc:
                    app.toast(lora_words(str(exc)), AMBER, 5)
                except OSError:
                    app.toast(ui_message("The LoRa name could not be read or saved"), RED, 5)
            return app.push(TextInput(next(label for field, label, _ in NAME_FIELDS if field == what), named,
                                      initial=names[what], limit=limit,
                                      hint=ui_message("Everyone on the mesh sees this name. Do not use your own.")))
        return app.push(Picker(ui_message("Names and power"), options, None, chosen))

    def source(self, app):
        """The listener to show: the wardrive's own, or the one this screen keeps while no wardrive runs."""
        return app.lora_open()

    def rows(self, app, live):
        if live is None:
            rows = []
        elif self.view == "nodes":
            rows = session.nodes(live)
            keys = [(node.network, node.id) for node in rows]
            if self.chosen in keys:
                self.index = keys.index(self.chosen)
        elif self.view == "chat":
            rows = app.lora_feed.said()
        else:
            rows = app.lora_feed.rows()
        self.clamp(len(rows), self.VISIBLE)
        if self.view == "nodes":
            self.chosen = (rows[self.index].network, rows[self.index].id) if rows else None
        self._rows = rows
        return rows

    def header(self, c, app, live, rows):
        status = live.status()
        listening = status["state"] == mesh.LISTENING
        words = lora_words(status["detail"] or mesh.WORDS.get(status["state"], ""))
        c.text_right(W - 10, TOP - 1, words, font("bold", 7), FAINT if listening else AMBER)
        if self.view == "nodes":
            left = ui_message("%s · %s") % (plural(len(live.mesh), "node"), plural(status["packets"], "packet"))
        elif self.view == "chat":
            left = ui_message("%s · newest first") % plural(app.lora_feed.messages + app.lora_feed.mine, "public message")
        else:
            left = ui_message("%s · newest first") % plural(app.lora_feed.total, "packet")
        c.text((11, TOP - 1), left, font("bold", 7), FAINT, width=W - 30 - c.text_width(words, font("bold", 7)))

    def render(self, c, app):
        live = self.source(app)
        quiet = why_quiet(app) if live is None else None
        rows = self.rows(app, live)
        if live is None:
            title, detail = quiet or (ui_message("Starting"), ui_message("LoRa starts listening in a moment."))
            return empty_state(c, "tower", title, detail)
        if not rows:
            status = live.status()
            if status["state"] not in (mesh.LISTENING, mesh.STARTING):
                return empty_state(c, "tower", ui_message("Not listening"),
                                   lora_words(mesh.WORDS.get(status["reason"] or status["state"], mesh.WORDS[mesh.FAILED])))
            if app.wardriving and app.drive.waiting:
                return empty_state(c, "tower", ui_message("Waiting for the GPS fix"),
                                   ui_message("Mesh nodes are counted once the wardrive has its fix."))
            self.header(c, app, live, rows)
            if self.view == "chat":
                return empty_state(c, "tower", ui_message("No messages yet"), ui_message("Public Meshtastic and MeshCore messages show "
                                   "here while this screen is open. Private channels stay private.") +
                                   ("" if app.wardriving else ui_message(" S sends one.")))
            turns = len(getattr(live, "plan", ())) > 1
            return empty_state(c, "tower", ui_message("Listening"), ui_message("Nothing heard yet. Mesh nodes show here as they talk. ") +
                               (ui_message("It listens to each network in turn.") if turns else ui_message("It listens to one network.")))
        self.header(c, app, live, rows)
        feed = app.lora_feed
        draw = {"nodes": self.node_row, "chat": lambda c, y, said, now: self.chat_row(c, y, said, now, feed)}.get(
            self.view, self.packet_row)
        now = live.now() if self.view == "nodes" else app.lora_feed.clock()
        for line, row in enumerate(rows[self.top:self.top + self.VISIBLE]):
            y = TOP + 10 + line * 17
            if self.top + line == self.index:
                c.select(y, 15)
            draw(c, y, row, now)
        self.scrollbar(c, len(rows), self.VISIBLE, y0=TOP + 10)

    @staticmethod
    def node_row(c, y, node, now):
        c.tag(10, y + 2, session.SHORT.get(node.network, "?"), NETWORK_COLOR.get(node.network, MUTED))
        c.text((34, y + 2), shown_name(node), font("mono", 10), TEXT if node.name or node.short_name else CYAN,
               width=128)
        best = node.best
        c.text_right(214, y + 3, hops_words(best[2]) if best else "—", font("mono", 9), MUTED)
        c.text_right(268, y + 3, "%d dBm" % round(best[0]) if best else "—", font("mono", 9),
                     signal_color(best[0] if best else None))
        c.text_right(W - 12, y + 3, ago(now - node.last), font("mono", 9), MUTED)

    @staticmethod
    def packet_row(c, y, heard, now):
        c.tag(10, y + 2, session.SHORT.get(heard.network, "?"), NETWORK_COLOR.get(heard.network, MUTED))
        who = heard.name or (("!" + heard.node if heard.network == "meshtastic" else heard.node[:8])
                             if heard.node else "")
        c.text((34, y + 2), lora_words(heard.kind), font("mono", 10), TEXT, width=104)
        c.text((142, y + 3), who, font("mono", 9), MUTED, width=76)
        c.text_right(268, y + 3, "%d dBm" % round(heard.rssi), font("mono", 9), signal_color(heard.rssi))
        c.text_right(W - 12, y + 3, ago(now - heard.at), font("mono", 9), MUTED)

    @staticmethod
    def chat_row(c, y, said, now, feed=None):
        c.tag(10, y + 2, session.SHORT.get(said.network, "?"), NETWORK_COLOR.get(said.network, MUTED))
        if not said.mine:
            used = c.text((34, y + 2), said.sender, font("mono", 10), CYAN, width=84)
            c.text((40 + used, y + 2), said.text, font("ui", 10), TEXT, width=W - 46 - used - 44)
            c.text_right(W - 12, y + 3, ago(now - said.at), font("mono", 9), MUTED)
            return
        # A message of our own: how it stands is said where the others say how long ago they came.
        words, trouble = sent_words(feed, said, now)
        state = c.text_width(words, font("mono", 9))
        used = c.text((34, y + 2), ui_message("You"), font("mono", 10), GOLD, width=84)
        c.text((40 + used, y + 2), said.text, font("ui", 10), TEXT, width=W - 46 - used - state - 12)
        c.text_right(W - 12, y + 3, words, font("mono", 9), AMBER if trouble else MUTED)

    def handle(self, key, app):
        live = self.source(app)
        rows = self.rows(app, live)
        if self.move(key, len(rows), self.VISIBLE):
            if self.view == "nodes":
                self.chosen = (rows[self.index].network, rows[self.index].id)
            return True
        if key == "ENTER":
            if rows and self.view == "nodes" and not key.repeat:
                app.push(NodeDetail(*self.chosen))
            elif rows and self.view == "chat" and not key.repeat:
                app.push(MessageDetail(rows[self.index]))
            elif self.view == "chat" and not key.repeat:
                self.send(app)
        elif key.name == "TAB":
            if not key.repeat:
                self.view = VIEWS[(VIEWS.index(self.view) + 1) % len(VIEWS)]
                self.index = self.top = 0
        elif key == "U":
            from quartermaster.ui.screens.logs import Logs
            app.push(Logs("mesh"))
        elif key == "L":
            if not key.repeat:
                self.listen(app)
        elif key == "W":
            if not key.repeat:
                self.drive(app)
        elif key == "S" and self.view == "chat":
            if not key.repeat:
                self.send(app)
        else:
            return super().handle(key, app)
        return True

    def closed(self, app):
        app.lora_close()


class NodeDetail(Details):
    VISIBLE = 10
    refresh = 1.0

    def __init__(self, network, node_id):
        self.key = (network, node_id)
        super().__init__(ui_message("MESH NODE"))

    def rows(self, app):
        live = app.lora_open()
        node = live.mesh.nodes.get(self.key) if live is not None else None
        if node is None:
            return [("", ui_message("This node is no longer in the list."), AMBER)]
        rows = [(ui_message("Network"), NETWORK_NAME.get(node.network, node.network), NETWORK_COLOR.get(node.network, TEXT)),
                (ui_message("Name"), node.name or ui_message("Not heard yet"), TEXT if node.name else MUTED)]
        if node.short_name:
            rows.append((ui_message("Short name"), node.short_name))
        rows.append(("ID", "!" + node.id if node.network == "meshtastic" else node.id))
        if node.role:
            rows.append((ui_message("Kind"), ROLE_WORDS.get(node.role, node.role.replace("_", " ").capitalize())))
        best = node.best
        if best is not None:
            rows.append((ui_message("Signal"), "%d dBm · SNR %.1f dB" % (round(best[0]), best[1]), signal_color(best[0])))
            rows.append((ui_message("Reached you"), ui_message("Directly") if best[2] == 0 else ui_message("Hops not told") if best[2] is None
                         else ui_message("Through %s") % plural(best[2], "node")))
        rows.append((ui_message("Heard"), ui_message("%s · last %s ago") % (plural(node.heard, "time"), ago(live.now() - node.last))))
        rows.append((ui_message("First heard"), time.strftime("%H:%M:%S", time.localtime(node.first))))
        if node.own is not None:
            rows.append((ui_message("Says it is at"), "%.5f, %.5f" % (node.own[0], node.own[1])))
        if node.near is not None:
            rows.append((ui_message("Heard best at"), "%.5f, %.5f" % (node.near[3], node.near[4])))
        return rows


class MessageDetail(Details):
    """One public message, whole."""

    VISIBLE = 10
    refresh = 1.0

    def __init__(self, said):
        self.said = said
        super().__init__(ui_message("MESSAGE"))

    def rows(self, app):
        said = self.said
        if said.mine:
            from quartermaster.lora import sending
            status = app.lora_feed.status(said.id)
            words, trouble = sent_words(app.lora_feed, said, app.lora_feed.clock())
            rows = [(ui_message("From"), ui_message("You, as %s") % said.sender, GOLD),
                    (ui_message("On"), ui_message("%s, public") % NETWORK_NAME.get(said.network, said.network),
                     NETWORK_COLOR.get(said.network, TEXT)),
                    (ui_message("Status"), words, AMBER if trouble else TEXT)]
            if trouble and status is not None and status[1]:
                rows.append((ui_message("Why"), lora_words(sending.WORDS.get(status[1], ui_message("It could not be sent")))))
            elif status is not None and status[0] == session.SENT and not status[2]:
                rows.append(("", ui_message("A repeat is only heard while a relay is in reach and this network is listened "
                             "to. No repeat does not mean it was not received."), MUTED))
            rows.append((ui_message("Typed"), ui_message("%s ago") % ago(app.lora_feed.clock() - said.at)))
            rows.append(("", said.text))
            return rows
        rows = [(ui_message("From"), said.sender, CYAN),
                (ui_message("On"), ui_message("%s, public") % NETWORK_NAME.get(said.network, said.network),
                 NETWORK_COLOR.get(said.network, TEXT))]
        if said.to:
            rows.append((ui_message("To"), "!" + said.to))
        rows.append((ui_message("Heard"), ui_message("%s ago · %d dBm · %s") % (ago(app.lora_feed.clock() - said.at), round(said.rssi),
                                                        hops_words(said.hops))))
        rows.append(("", said.text))
        return rows
