"""Recon screens: the live list of flagged devices, device details and a signal finder."""

import time

from quartermaster.system.language import count_message, join_messages, message as ui_message
from quartermaster.alerts import drive_watch, recon, tones
from quartermaster.system import config
from quartermaster.ui import icons
from quartermaster.ui.wifi_text import network_title, radio_details
from quartermaster.ui.recon_text import (category_label, category_name, category_short, confidence_name,
                                          confidence_short, evidence_text, flood_title, recon_error, tone_name)
from quartermaster.ui.gfx import (ALARM_FILL, AMBER, BANNER_TEXT, BG, CONTENT_BOTTOM, CYAN, FAINT, GLASS_FILL, GOLD,
                                  GOLD_INK, GREEN, HACKER, LINE, MUTED, PINK, RED, ROSE, SURFACE, SURFACE_2, TEXT,
                                  VIOLET, W, WATCH_FILL, ago, bearing, clock, compass, distance_m, font,
                                  human_distance, lift, rssi_color)
from quartermaster.ui.screens import (TOP, Details, ListMixin, Screen, TextInput, empty_state, fmt_rssi, gps_text,
                                      entry_kind, supported_alerts)

CATEGORY_COLOR = {
    "flock": RED, "axon": RED, "glasses": AMBER, "skimmer": AMBER, "raven": AMBER, "airtag": PINK, "drone": CYAN,
    "alpr": RED, "camera": AMBER, "samsung_tag": PINK, "google_tag": PINK, "tile": PINK, "ring": AMBER,
    "deauth": AMBER, "eviltwin": AMBER, "ibeacon": MUTED, "hacker": HACKER, "lorawan": GREEN, "mine": GOLD,
    "listener": MUTED, "adult": ROSE, "karr": AMBER,
}
BANNER_FILL = {"flock": (ALARM_FILL, RED), "alpr": (ALARM_FILL, RED), "axon": (ALARM_FILL, RED),
               "mine": (WATCH_FILL, GOLD), "glasses": (GLASS_FILL, VIOLET)}
GRADE_COLOR = {recon.LOW: MUTED, recon.MEDIUM: AMBER, recon.STRONG: RED}
BANNER_H = 26
BANNER_TOP = CONTENT_BOTTOM - BANNER_H - 1
BLINK_SECONDS = 3.0
ADDRESS_KIND = {0: ui_message("public"), 1: ui_message("random"), 2: ui_message("public identity"), 3: ui_message("random identity")}
OPERATOR_KIND = {0: ui_message("take-off point"), 1: ui_message("live operator"), 2: ui_message("fixed point")}


def category_pill(c, x, y, category, width=None):
    label = category_short(category)
    f = font("bold", 7)
    w = width or int(c.text_width(label, f)) + 8
    c.rect((x, y, x + w, y + 11), fill=CATEGORY_COLOR.get(category, MUTED), radius=3)
    c.text_center(x + w / 2, y + 2, c.fit(label, max(0, w - 6), f), f, BG)
    return w


def grade_dots(c, x, y, confidence):
    color = GRADE_COLOR.get(confidence, FAINT)
    for i in range(3):
        c.rect((x + i * 5, y, x + i * 5 + 3, y + 7), fill=color if i < confidence else LINE, radius=1)


def away(here, there):
    return ui_message("%s %s of you") % (human_distance(distance_m(here, there)), compass(bearing(here, there)))


def device_title(device):
    name = device.get("name") or ""
    if device["transport"] == "wifi":
        return network_title(name, device.get("previous_name"), device.get("address"))
    return name or device.get("vendor") or (device.get("category") and category_label(device["category"], device.get("label"))) or device["address"]


class Recon(Screen, ListMixin):
    title = ui_message("RECON")
    refresh = 0.5
    VISIBLE = 6
    SORTS = ("threat", "signal", "recent")

    def __init__(self):
        self.index = self.top = 0
        self.show_all = False
        self.sort = 0
        self.listed = False
        self.chosen, self.devices = None, []

    def hints(self, app):
        if app.recon_running:
            listed = ([("OK", ui_message("Details"))] + ([] if app.square else [("H", ui_message("Fox hunt"))])) if self.listed else []
            return [("Space", ui_message("Stop"))] + listed + \
                [("A", ui_message("Flagged") if self.show_all else ui_message("All")), ("S", (ui_message("Threat"), ui_message("Signal"), ui_message("Recent"))[self.sort]), ("Esc", ui_message("Menu"))]
        return [("Space", ui_message("Start")), ("T", ui_message("Watch list")), ("Esc", ui_message("Menu"))]

    def render(self, c, app):
        app.recon.unseen_alerts = 0
        if app.recon_running:
            self.live(c, app)
        else:
            self.chosen, self.devices = None, []
            self.ready(c, app)

    def ready_rows(self, app, *, compact=False):
        cfg, r = app.cfg, app.recon
        watching = [k for k in recon.CATEGORIES if k in cfg.get("recon_categories", recon.CATEGORIES)]
        fix = app.gps.snapshot()
        radios = len(app.hw.adapters)
        display = confidence_name(r.display_min())
        alert = confidence_name(r.alert_min())
        sound = cfg.get("recon_sound", True)
        gps_color = GREEN if fix.get("valid") else AMBER
        if compact:
            radio_text = ui_message("%d Wi-Fi + Bluetooth") % radios if radios else ui_message("Bluetooth only")
            gps = gps_text(fix) if not fix.get("valid") else ui_message("Fix")
            if fix.get("valid") and fix.get("satellites"):
                gps += " · " + count_message(fix["satellites"], "%d satellite", "%d satellites")
            return [(ui_message("Radios"), radio_text, TEXT),
                    (ui_message("Watching"), ui_message("%d of %d types") % (len(watching), len(recon.CATEGORIES)), TEXT),
                    (ui_message("Show min."), display, TEXT),
                    (ui_message("Alert min."), alert + "\n" + (ui_message("Sound on") if sound else ui_message("Sound off")), TEXT),
                    ("GPS", gps, gps_color),
                    (ui_message("Log"), ui_message("Flagged devices\nquartermaster/recon"), MUTED)]
        return [(ui_message("Radios"), ui_message("%s + Bluetooth") % count_message(radios, "%d Wi-Fi adapter", "%d Wi-Fi adapters") if radios else ui_message("Bluetooth only"), TEXT),
                (ui_message("Watching"), ui_message("%d of %d kinds, %d Wardrive only") % (
                    len(watching), len(recon.CATEGORIES),
                    len(supported_alerts(app, drive_watch.KINDS)) - len(recon.CATEGORIES)),
                 TEXT),
                (ui_message("Show"), ui_message("%s and stronger") % display.lower(), TEXT),
                (ui_message("Alert"), ui_message("%s and stronger%s") % (alert.lower(), ui_message(", with sound") if sound else ""), TEXT),
                ("GPS", gps_text(fix), gps_color),
                (ui_message("Log"), ui_message("Flagged devices, in quartermaster/recon"), MUTED)]

    def ready(self, c, app):
        y = TOP
        c.rect((4, y, W - 4, CONTENT_BOTTOM - 30), fill=SURFACE, radius=6)
        icons.draw(c, "eye", W - 46, y + 8, 32, LINE)
        for i, (label, value, color) in enumerate(self.ready_rows(app)):
            c.ui_text((12, y + 6 + i * 13), label, font("ui", 9), MUTED, width=52)
            c.ui_text((70, y + 6 + i * 13), value, font("mono", 9), color, width=W - 126 if i < 3 else W - 84)
        by = CONTENT_BOTTOM - 25
        c.rect((4, by, W - 4, CONTENT_BOTTOM - 3), fill=GOLD, radius=6)
        c.text_center(W // 2, by + 5, ui_message("K3  ·  START RECON") if app.square else ui_message("SPACE  ·  START RECON"),
                      font("display", 11), GOLD_INK)

    def live(self, c, app):
        r = app.recon
        summary = r.summary()
        y = TOP - 1
        tiles = [(ui_message("FLAGGED"), summary["flagged"], AMBER if summary["flagged"] else TEXT),
                 (ui_message("STRONG"), summary["strong"], RED if summary["strong"] else TEXT),
                 (ui_message("WI-FI"), summary["wifi"], TEXT), (ui_message("BLUETOOTH"), summary["ble"], TEXT)]
        width = (W - 8 - 9) / 4
        for i, (label, value, color) in enumerate(tiles):
            x = 4 + i * (width + 3)
            c.rect((x, y, x + width, y + 27), fill=SURFACE, radius=5)
            c.ui_text((x + 7, y + 3), label, font("bold", 7), MUTED, width=width - 14)
            c.text((x + 7, y + 11), str(value), font("display", 13), color)
            end = c.ink((x + 7, y + 11), str(value), font("display", 13))[1]
        elapsed = clock(r.elapsed())
        if end + 2 > c.ink((W - 10, y + 15), elapsed, font("mono", 8), "ra")[0]:
            elapsed = elapsed.rsplit(":", 1)[0]
        c.text_right(W - 10, y + 15, elapsed, font("mono", 8), FAINT)
        y += 31
        errors = sorted(set(r.errors.values()))
        if errors:
            c.text((8, y), recon_error(errors[0]), font("ui", 8), AMBER, width=W - 16)
            y += 11
        devices = self.devices = r.device_list(self.show_all, self.SORTS[self.sort])
        self.listed = bool(devices)
        if not devices:
            c.text_center(W // 2, y + 16, ui_message("Nothing flagged nearby") if not self.show_all else ui_message("No devices heard yet"),
                          font("bold", 11), TEXT)
            c.text_center(W // 2, y + 32, ui_message("Listening on Wi-Fi and Bluetooth. Flagged devices appear here."),
                          font("ui", 8), MUTED)
            if summary["wifi"] or summary["ble"]:
                heard = summary["wifi"] + summary["ble"]
                said = count_message(heard, "Hold K3 and choose All to list the %d device heard.",
                                     "Hold K3 and choose All to list all %d devices heard.") if app.square else \
                    count_message(heard, "Press A to list the %d device heard.",
                                  "Press A to list all %d devices heard.")
                c.text_center(W // 2, y + 45, said, font("ui", 8), FAINT)
            return
        visible = self.VISIBLE = max(1, (CONTENT_BOTTOM - y) // 16)
        self.keep(devices, visible)
        now = r.clock()
        for row, device in enumerate(devices[self.top:self.top + visible]):
            yy = y + row * 16
            stale = now - device["last_seen"] > 60
            if self.top + row == self.index:
                c.select(yy, 15)
            x = 9
            if device.get("category"):
                x += category_pill(c, x, yy + 2, device["category"], width=46) + 4
            else:
                c.text((x, yy + 3), "—", font("mono", 8), FAINT)
                x += 50
            wifi = device["transport"] == "wifi"
            c.text((x, yy + 3), "W" if wifi else "B", font("monob", 8), GOLD if wifi else CYAN)
            x += 10
            title = ui_message("FOLLOWING  %s") % device_title(device) if device.get("follow") else device_title(device)
            historical = wifi and not device.get("name") and bool(device.get("previous_name"))
            c.text((x, yy + 2), title, font("ui", 10),
                   RED if device.get("follow") else FAINT if stale else MUTED if historical else TEXT,
                   width=W - x - 98)
            if device.get("category"):
                grade_dots(c, W - 96, yy + 4, device.get("confidence", 0))
            c.signal_bars(W - 76, yy + 3, None if stale else device.get("rssi"))
            c.text_right(W - 34, yy + 3, fmt_rssi(device.get("rssi")), font("mono", 9),
                         FAINT if stale else rssi_color(device.get("rssi")))
            c.text_right(W - 12, yy + 3, ago(now - device["last_seen"]), font("mono", 8), MUTED)
        self.scrollbar(c, len(devices), visible, y0=y)

    def handheld(self, ui, c, app):
        app.recon.unseen_alerts = 0
        if app.recon_running:
            return self.handheld_live(ui, c, app)
        self.chosen, self.devices, self.listed = None, [], False
        y = ui.top + 10
        button = ui.bottom - 34
        c.rect((5, ui.top + 5, ui.size - 6, button - 5), fill=SURFACE, radius=5)
        value_x = 76
        for label, value, color in self.ready_rows(app, compact=True):
            c.text((11, y), label, ui.small, MUTED)
            for line in c.wrap(value, ui.size - value_x - 11, ui.small):
                c.text((value_x, y), line, ui.small, color)
                y += ui.small.size + 2
            y += 4
        c.rect((5, button, ui.size - 6, ui.bottom - 5), fill=GOLD, radius=5)
        c.text_center(ui.size // 2, button + 4, ui_message("A  Start Recon"), ui.bold, GOLD_INK)
        return ui_message("B back · X watch list")

    def handheld_live(self, ui, c, app):
        r = app.recon
        summary = r.summary()
        y = ui.top + 5
        tiles = ((ui_message("Flagged"), "flagged", AMBER), (ui_message("Strong"), "strong", RED),
                 ("Wi-Fi", "wifi", GOLD), (ui_message("Bluetooth"), "ble", CYAN))
        width = (ui.size - 21) // 4
        label_face, number_face = font("ui", 10), font("display", 18)
        for i, (label, key, color) in enumerate(tiles):
            x = 5 + i * (width + 4)
            c.rect((x, y, x + width, y + 36), fill=SURFACE, radius=4)
            c.text((x + 3, y + 2), label, label_face, MUTED, width=width - 6)
            c.text((x + 3, y + 13), str(summary[key]), number_face, color if summary[key] else TEXT, width=width - 6)
        y += 41
        elapsed = clock(r.elapsed())
        c.text_right(ui.size - 6, y, elapsed, ui.small, MUTED)
        order = (ui_message("Threat"), ui_message("Signal"), ui_message("Recent"))[self.sort]
        c.text((6, y), (ui_message("All devices") if self.show_all else ui_message("Flagged only")) + " · " + order, ui.small, GOLD,
               width=ui.size - c.text_width(elapsed, ui.small) - 18)
        y += 19
        if r.errors:
            for line in c.wrap(recon_error(sorted(set(r.errors.values()))[0]), ui.size - 12, ui.small)[:2]:
                c.text((6, y), line, ui.small, AMBER)
                y += ui.small.size + 2
            y += 3
        devices = self.devices = r.device_list(self.show_all, self.SORTS[self.sort])
        self.listed = bool(devices)
        if not devices:
            title = ui_message("No devices heard yet") if self.show_all else ui_message("Nothing flagged nearby")
            y = ui.paragraph(c, title, y + 7, face=ui.bold)
            if not self.show_all and (summary["wifi"] or summary["ble"]):
                ui.paragraph(c, ui_message("Press X to show all devices."), y + 5, MUTED, face=ui.small)
            else:
                ui.paragraph(c, ui_message("Listening on Wi-Fi and Bluetooth."), y + 5, MUTED, face=ui.small)
            return ui_message("B back · X actions")

        row = 31
        list_top = y
        self.VISIBLE = max(1, (ui.bottom - y) // row)
        self.keep(devices, self.VISIBLE)
        now = r.clock()
        meta = font("ui", 11)
        for i, device in enumerate(devices[self.top:self.top + self.VISIBLE], self.top):
            age = now - device["last_seen"]
            if i == self.index:
                c.select(y, row - 2, x0=4, x1=ui.size - 6)
            rssi = device.get("rssi")
            signal = fmt_rssi(rssi) + (" dBm" if rssi is not None else "")
            historical = device["transport"] == "wifi" and not device.get("name") and bool(device.get("previous_name"))
            c.text((9, y), device_title(device), ui.body, FAINT if age > 60 else MUTED if historical else TEXT,
                   width=ui.size - c.text_width(signal, ui.small) - 24)
            c.text_right(ui.size - 9, y + 2, signal, ui.small, FAINT if age > 60 else rssi_color(rssi))
            transport = "Wi-Fi" if device["transport"] == "wifi" else ui_message("Bluetooth")
            category = device.get("category")
            words, tint = transport, MUTED
            if device.get("follow"):
                words, tint = words + ui_message(" · Following"), RED
            elif category:
                confidence = confidence_short(device.get("confidence", recon.LOW))
                words += ui_message(" · %s · %s") % (category_short(category), confidence)
                tint = CATEGORY_COLOR.get(category, MUTED)
            elif device["transport"] == "wifi" and not device.get("name"):
                words = radio_details(device.get("band"), device.get("channel"), device.get("security"),
                                      device.get("rssi"))
            last = ago(age)
            c.text((9, y + 16), words, meta, tint, width=ui.size - c.text_width(last, meta) - 24)
            c.text_right(ui.size - 9, y + 16, last, meta, MUTED)
            y += row
        self.scrollbar(c, len(devices), self.VISIBLE, x=ui.size - 4, y0=list_top, y1=ui.bottom - 2)
        return ui_message("A details · B back · X actions")

    def keep(self, devices, visible):
        """The cursor stays on the device it was on as the list changes order."""
        if self.chosen is not None:
            self.index = next((i for i, d in enumerate(devices) if (d["transport"], d["address"]) == self.chosen),
                              self.index)
        self.clamp(len(devices), visible)
        self.chosen = (devices[self.index]["transport"], devices[self.index]["address"]) if devices else None

    def handle(self, key, app):
        running = app.recon_running
        devices = self.devices if running else []
        if key == "SPACE" or key == "ENTER" and not running:
            app.toggle_recon()
        elif running and self.move(key, len(devices), self.VISIBLE):
            self.chosen = (devices[self.index]["transport"], devices[self.index]["address"])
        elif key == "ENTER" and devices:
            device = devices[min(self.index, len(devices) - 1)]
            app.push(ReconDetail(device["transport"], device["address"]))
        elif key == "H" and devices:
            device = devices[min(self.index, len(devices) - 1)]
            hunt(app, device["transport"], device["address"])
        elif key == "A" and running:
            self.show_all = not self.show_all
            self.relist(app)
        elif key == "S" and running:
            self.sort = (self.sort + 1) % len(self.SORTS)
            self.relist(app)
        elif key == "T" and not running:
            app.push(Categories())
        else:
            return super().handle(key, app)
        return True

    def relist(self, app):
        self.index = self.top = 0
        self.chosen = None
        self.devices = app.recon.device_list(self.show_all, self.SORTS[self.sort])


class ReconDetail(Details):
    def __init__(self, transport, address):
        super().__init__(ui_message("DEVICE"))
        self.key = (transport, address)

    def hints(self, app):
        if app.square:
            return [("OK", ui_message("Find it")), ("F/X", ui_message("Scroll")), ("Esc", ui_message("Back"))]
        return [("OK", ui_message("Fox hunt")), ("T", ui_message("Find")), ("F/X", ui_message("Scroll")), ("Esc", ui_message("Back"))]

    def rows(self, app):
        device = app.recon.device(*self.key)
        if device is None:
            return [("", ui_message("This device is no longer in the live list."), MUTED)]
        now = app.recon.clock()
        rows = []
        if device.get("category"):
            rows.append((ui_message("Kind"), category_label(device["category"]),
                         CATEGORY_COLOR.get(device["category"], TEXT)))
            rows.append((ui_message("Evidence"), confidence_name(device["confidence"]),
                         GRADE_COLOR.get(device["confidence"], TEXT)))
            if device.get("evidence"):
                rows.append(("", evidence_text(device["evidence"]), MUTED))
            if device.get("vendor"):
                rows.append((ui_message("Vendor"), device["vendor"]))
        else:
            rows.append((ui_message("Kind"), ui_message("Not flagged"), MUTED))
        if device.get("follow"):
            rows.append((ui_message("Following"), ui_message("Heard at several places you have been, over ten minutes or more"), RED))
        if device["transport"] == "wifi":
            rows.append((ui_message("Name"), device.get("name") or ui_message("(hidden)")))
            if not device.get("name"):
                if device.get("previous_name"):
                    rows += [("", ui_message("Previously seen as: %s") % device["previous_name"], MUTED),
                             ("", ui_message("Remembered name; not confirmed now."), MUTED)]
                else:
                    rows.append(("", ui_message("No network name is available for this access point."), MUTED))
            rows += [("BSSID", device["address"]),
                     (ui_message("Band"), "%s GHz" % (device.get("band") or "?")),
                     (ui_message("Channel"), "%s  ·  %s MHz" % (device.get("channel") or "?",
                                                               device.get("frequency") or "?")),
                     (ui_message("Security"), device.get("security") or "?")]
        else:
            rows += [(ui_message("Name"), device.get("name") or "—"),
                     (ui_message("Address"), ui_message("%s (%s)") % (device["address"], ADDRESS_KIND.get(device.get("address_type"), "?")))]
            if device.get("address_type") in (1, 3):
                rows.append(("", ui_message("Random addresses change, so this device may appear again as a new row."), FAINT))
        signal = (fmt_rssi(device.get("rssi")), fmt_rssi(device.get("best_rssi")))
        rows.append((ui_message("Signal"), ui_message("%s dBm now, best %s dBm") % signal, rssi_color(device.get("rssi"))))
        heard = (count_message(device["count"], "%d time", "%d times"),
                 ago(now - device["last_seen"]), ago(now - device["first_seen"]))
        rows.append((ui_message("Heard"), ui_message("%s, last %s ago, first %s ago") % heard))
        if device.get("best_fix"):
            rows.append((ui_message("Strongest at"), "%.5f, %.5f" % device["best_fix"]))
        beacon = device.get("beacon")
        if beacon:
            u = beacon["uuid"]
            ids = (beacon["major"], beacon["minor"], beacon["measured_power"])
            rows += [("UUID", "%s-%s-%s-%s-%s" % (u[:8], u[8:12], u[12:16], u[16:20], u[20:])),
                     (ui_message("Major/minor"), ui_message("%d / %d  ·  %d dBm at 1 m") % ids)]
        rid = device.get("remote_id")
        if rid:
            rows += self.drone_rows(app, rid)
        rows.append(("", ui_message("A match is broadcast evidence, not proof of recording, intent or ownership."), FAINT))
        return rows

    @staticmethod
    def drone_rows(app, rid):
        rows = []
        fix = app.gps.snapshot()
        here = (fix["latitude"], fix["longitude"]) if fix.get("valid") else None
        if rid.get("has_id"):
            rows.append((ui_message("Drone ID"), rid["id"], CYAN))
        if rid.get("has_location"):
            there = (rid["latitude"], rid["longitude"])
            rows.append((ui_message("Aircraft"), ui_message("%.5f, %.5f (self-reported)") % there, CYAN))
            if here:
                rows.append(("", away(here, there), CYAN))
            extra = []
            if rid.get("has_altitude"):
                extra.append(ui_message("altitude %.0f m") % rid["altitude_m"])
            if rid.get("has_speed"):
                extra.append("%.1f m/s" % rid["speed_mps"])
            if extra:
                rows.append(("", join_messages(", ", extra), MUTED))
        if rid.get("has_operator"):
            there = (rid["operator_latitude"], rid["operator_longitude"])
            kind = OPERATOR_KIND.get(rid.get("operator_location_type"), ui_message("operator"))
            rows.append((ui_message("Operator"), ui_message("%.5f, %.5f (%s)") % (there[0], there[1], kind), AMBER))
            if here:
                rows.append(("", away(here, there), AMBER))
        return rows

    def handle(self, key, app):
        if key == "ENTER" and not app.square:
            hunt(app, *self.key)
            return True
        if key in ("ENTER", "T"):
            app.push(Finder(*self.key))
            return True
        return super().handle(key, app)


def hunt(app, transport, address):
    """Fox hunt a device of Recon's live list. The square screens of the DIY build keep the signal finder for now."""
    if app.square:
        return app.push(Finder(transport, address))
    device = app.recon.device(transport, address)
    if device is None:
        return app.toast(ui_message("That device is no longer in the list"), AMBER)
    app.start_fox(device)


class Finder(Screen):
    """A large signal meter for walking towards a device."""

    title = ui_message("FIND")
    refresh = 0.25

    def __init__(self, transport, address):
        self.key = (transport, address)
        self.peak = None

    def hints(self, app):
        return [("R", ui_message("Reset peak")), ("Esc", ui_message("Back"))]

    def render(self, c, app):
        device = app.recon.device(*self.key)
        if device is None:
            empty_state(c, "eye", ui_message("Device lost"), ui_message("It has not been heard for a while."))
            return
        now, rssi, history, (trend, tint), estimate = self.reading(app, device)
        y = TOP
        x = 8
        if device.get("category"):
            x += category_pill(c, 8, y + 1, device["category"]) + 6
        c.text((x, y), device_title(device), font("bold", 11), TEXT, width=W - x - 8)
        y += 18
        big = font("display", 40)
        color = rssi_color(rssi) if rssi is not None else FAINT
        c.text((10, y), fmt_rssi(rssi), big, color)
        c.text((14 + c.text_width(fmt_rssi(rssi), big), y + 26), "dBm", font("bold", 10), MUTED)
        c.text_right(W - 10, y + 4, trend, font("display", 14), tint)
        c.text_right(W - 10, y + 24, ui_message("peak %s dBm") % fmt_rssi(self.peak), font("mono", 9), MUTED)
        if estimate is not None:
            c.text_right(W - 10, y + 36, ui_message("≈ %s (rough)") % human_distance(estimate), font("mono", 9), FAINT)
        y += 54
        level = 0 if rssi is None else max(0.0, min(1.0, (rssi + 110) / 70))
        c.progress((10, y, W - 10, y + 10), level, fg=color if rssi is not None else LINE)
        y += 16
        height = CONTENT_BOTTOM - y - 2
        c.rect((10, y, W - 10, y + height), fill=SURFACE, radius=4)
        self.trace(c, (10, y, W - 10, y + height), history, now)
        c.text((14, y + 2), ui_message("LAST 30 s"), font("bold", 7), FAINT)

    def reading(self, app, device):
        """The signal now, the last 30 s of it, whether it gets stronger as (word, color), and a rough distance from
        a beacon's own power, or None. Keeps the peak."""
        now = app.recon.clock()
        history = [(t, v) for t, v in device["rssi_history"] if v is not None and now - t < 30]
        rssi = device.get("rssi") if now - device["last_seen"] < 15 else None
        if rssi is not None and (self.peak is None or rssi > self.peak):
            self.peak = rssi
        trend, tint = "—", MUTED
        if len(history) >= 4:
            half = len(history) // 2
            old = sum(v for _, v in history[:half]) / half
            new = sum(v for _, v in history[half:]) / (len(history) - half)
            if new - old > 2:
                trend, tint = ui_message("WARMER"), GREEN
            elif old - new > 2:
                trend, tint = ui_message("COLDER"), AMBER
            else:
                trend = ui_message("STEADY")
        beacon = device.get("beacon")
        estimate = recon.distance_from_rssi(rssi, beacon["measured_power"]) if beacon else None
        return now, rssi, history, (trend, tint), estimate

    @staticmethod
    def trace(c, box, history, now):
        """The last 30 s of signal as a line across the box, newest at the right."""
        x0, y0, x1, y1 = box
        for (t0, v0), (t1, v1) in zip(history, history[1:]):
            xa = x0 + 2 + (x1 - x0 - 4) * (1 - (now - t0) / 30.0)
            xb = x0 + 2 + (x1 - x0 - 4) * (1 - (now - t1) / 30.0)
            ya = y1 - 2 - (y1 - y0 - 4) * max(0, min(1, (v0 + 110) / 70))
            yb = y1 - 2 - (y1 - y0 - 4) * max(0, min(1, (v1 + 110) / 70))
            c.line((xa, ya, xb, yb), fill=GOLD, width=2)

    def handle(self, key, app):
        if key == "R":
            self.peak = None
            return True
        return super().handle(key, app)


class Categories(Screen, ListMixin):
    title = ui_message("WATCH LIST")
    VISIBLE = 8

    def __init__(self):
        self.index = self.top = 0

    def square(self, ui, c, app):
        """On a square HAT: each kind with On or Off."""
        enabled = set(app.cfg.get("recon_categories", recon.CATEGORIES))
        names = supported_alerts(app, drive_watch.KINDS)
        self.clamp(len(names), self.VISIBLE)
        entries = []
        for name in names:
            if name not in recon.CATEGORIES:
                entries.append((category_name(name), ui_message("Wardrive only"), FAINT))
            else:
                entries.append((category_name(name), ui_message("On") if name in enabled else ui_message("Off"),
                                GOLD if name in enabled else FAINT))
        ui.listing(c, entries, self.index, ui_message("What Recon lists and alerts about."))
        return ui_message("OK on/off · K3 actions")

    def hints(self, app):
        return [("OK", ui_message("On / off")), ("A", ui_message("All on")), ("Esc", ui_message("Back"))]

    def render(self, c, app):
        enabled = set(app.cfg.get("recon_categories", recon.CATEGORIES))
        names = supported_alerts(app, drive_watch.KINDS)
        self.clamp(len(names), self.VISIBLE)
        for row, name in enumerate(names[self.top:self.top + self.VISIBLE]):
            y = TOP + row * 16
            if self.top + row == self.index:
                c.select(y, 15)
            category_pill(c, 10, y + 2, name, width=56)
            if name not in recon.CATEGORIES:
                c.text((72, y + 2), category_name(name), font("ui", 10), FAINT, width=150)
                c.text_right(W - 12, y + 3, ui_message("Wardrive only"), font("ui", 8), FAINT)
                continue
            on = name in enabled
            c.text((72, y + 2), category_name(name), font("ui", 10), TEXT if on else FAINT, width=180)
            c.rect((W - 44, y + 3, W - 18, y + 12), fill=GOLD if on else SURFACE_2, radius=5)
            c.draw.ellipse((W - 30 if on else W - 43, y + 4, W - 21 if on else W - 34, y + 11),
                           fill=GOLD_INK if on else MUTED)
        self.scrollbar(c, len(names), self.VISIBLE)

    def handheld(self, ui, c, app):
        names = supported_alerts(app, drive_watch.KINDS)
        enabled = set(app.cfg.get("recon_categories", recon.CATEGORIES))
        self.VISIBLE = (ui.bottom - ui.top - 2) // ui.row
        self.clamp(len(names), self.VISIBLE)
        entries = []
        for name in names:
            state = ui_message("Wardrive only") if name not in recon.CATEGORIES else ui_message("On") if name in enabled else ui_message("Off")
            entries.append((category_name(name), state, GOLD if state == "On" else MUTED))
        ui.rows(c, entries, self.index)
        footer = ui_message("B back · X actions")
        return ui_message("A toggle · ") + footer if names and names[self.index] in recon.CATEGORIES else footer

    def handle(self, key, app):
        names = supported_alerts(app, drive_watch.KINDS)
        if self.move(key, len(names), self.VISIBLE):
            return True
        enabled = app.cfg.get("recon_categories", recon.CATEGORIES)
        if key in ("ENTER", "SPACE") and names:
            chosen = names[self.index]
            if chosen in recon.CATEGORIES:
                app.change("recon_categories", [k for k in recon.CATEGORIES if (k in enabled) != (k == chosen)])
        elif key == "A":
            app.change("recon_categories", list(recon.CATEGORIES))
        else:
            return super().handle(key, app)
        return True


def fresh_alert(app):
    """The newest Recon alert while it is still worth showing."""
    r = app.recon
    if r.state != "running" or not r.alerts or not r.unseen_alerts:
        return None
    alert = r.alerts[0]
    return alert if r.clock() - alert["time"] <= 10 and alert is not app.recon_hidden else None


def banner_y(app, screen):
    """Where alert banners go: just above the key hints, or at the top. On the Wardrive screen the top one sits
    under the counters, so they stay in view."""
    from quartermaster.ui.screens import Wardrive
    if app.cfg.get("alert_place", "bottom") != "top":
        return BANNER_TOP
    return Wardrive.BANNER_Y if isinstance(screen, Wardrive) else TOP - 2


def banner_box(c, y, fill, edge, age):
    """The frame of an alert banner. Its icon blinks once a second for the first seconds only."""
    c.rect((4, y, W - 4, y + BANNER_H), fill=fill, outline=edge, radius=6)
    lit = age >= BLINK_SECONDS or int(age * 2) % 2 == 0
    icons.draw(c, "alert", 10, y + 4, 18, edge if lit else lift(fill))


def banner_text(c, y, title, detail, right, edge, note):
    small = font("mono", 8)
    room = W - 46 - (int(c.text_width(note, small)) + 8 if note else 0)
    c.text((34, y + 2), title, font("bold", 10), TEXT, width=W - 110)
    c.text((34, y + 14), detail, font("ui", 8), BANNER_TEXT, width=room)
    if right:
        c.text_right(W - 12, y + 2, right, font("monob", 9), edge)
    if note:
        c.text_right(W - 12, y + 14, note, small, MUTED)


def alert_banner(c, app, screen=None):
    """A fresh Recon alert, shown over every screen except Recon itself. Del hides it."""
    r = app.recon
    alert = fresh_alert(app)
    if alert is None:
        return False
    strong = alert["confidence"] >= recon.STRONG or alert.get("follow")
    fill, edge = (ALARM_FILL, RED) if strong else (WATCH_FILL, AMBER)
    y = banner_y(app, screen)
    banner_box(c, y, fill, edge, r.clock() - alert["time"])
    detail = ui_message("%s  ·  %s") % (alert.get("name") or alert["address"], confidence_name(alert["confidence"]))
    more = r.unseen_alerts - 1
    title = (ui_message("FOLLOWING?  ") if alert.get("follow") else "") + category_label(alert["category"], alert["label"]) + ("  +%d" % more if more > 0 else "")
    banner_text(c, y, title, detail, "%s dBm" % fmt_rssi(alert.get("rssi")), edge, ui_message("Del hide"))
    return True


def tone_of(app, kind):
    return drive_watch.tone_for(app.cfg, kind)


class AlertTypes(Screen, ListMixin):
    """Which kinds of device alert during a wardrive, and the tone of each."""

    title = ui_message("ALERT ME ABOUT")
    VISIBLE = 8

    def __init__(self, app=None):
        self.index = self.top = 0
        player = getattr(app, "player", None)
        self._cardputer = getattr(player, "cardputer", False)
        prepare = getattr(player, "prepare", None)
        if not self._cardputer or not callable(prepare) or not app.cfg.get("drive_alert_tones", True):
            return
        volume = app.cfg.get("drive_alert_volume", "medium")
        if volume == "off":
            return
        # Prepare built-ins on the player's background thread without playing or changing a selection.
        wanted = ["siren", "yelp"]
        for name in supported_alerts(app, drive_watch.TYPES)[:self.VISIBLE]:
            tone = tone_of(app, name)
            if tone in tones.ORDER and tone != "silent":
                wanted.insert(0, tone)
                break
        prepare([(tone, volume) for tone in dict.fromkeys(wanted)])

    def square(self, ui, c, app):
        """On a square HAT: each kind with On or Off, and the chosen one's tone under the list."""
        enabled = set(app.cfg.get("drive_alert_types", drive_watch.DEFAULT_TYPES))
        muted = set(app.cfg.get("drive_alert_mute", ()))
        names = supported_alerts(app, drive_watch.TYPES)
        self.clamp(len(names), self.VISIBLE)
        entries = [(category_name(name), ui_message("On") if name in enabled else ui_message("Off"), GOLD if name in enabled else FAINT)
                   for name in names]
        chosen = names[self.index]
        tone = ui_message("Tone off") if chosen in muted else ui_message("Tone: %s") % tone_name(tone_of(app, chosen))
        if not app.cfg.get("drive_alert_tones", True):
            tone += ui_message(" (alert tones are off)")
        ui.listing(c, entries, self.index, tone + ui_message(". Left or right changes it."), MUTED)
        return ui_message("OK on/off · ↔ tone")

    def hints(self, app):
        return [("OK", ui_message("On / off")), ("Z/C", ui_message("Tone")), ("T", ui_message("Mute")), ("P", ui_message("Play")), ("D", ui_message("Defaults")), ("Esc", ui_message("Back"))]

    def render(self, c, app):
        enabled = set(app.cfg.get("drive_alert_types", drive_watch.DEFAULT_TYPES))
        muted = set(app.cfg.get("drive_alert_mute", ()))
        sounding = app.cfg.get("drive_alert_tones", True)
        names = supported_alerts(app, drive_watch.TYPES)
        self.clamp(len(names), self.VISIBLE)
        for row, name in enumerate(names[self.top:self.top + self.VISIBLE]):
            y = TOP + row * 16
            selected = self.top + row == self.index
            if selected:
                c.select(y, 15)
            on = name in enabled
            category_pill(c, 10, y + 2, name, width=56)
            c.text((72, y + 2), category_name(name), font("ui", 10), TEXT if on else FAINT, width=112)
            tone = ui_message("Tone off") if name in muted else tone_name(tone_of(app, name))
            quiet = not on or not sounding or name in muted
            c.text_right(W - 50, y + 3, c.fit(tone, 82, font("mono", 8)), font("mono", 8),
                         FAINT if quiet else GOLD if selected else MUTED)
            c.rect((W - 44, y + 3, W - 18, y + 12), fill=GOLD if on else SURFACE_2, radius=5)
            c.draw.ellipse((W - 30 if on else W - 43, y + 4, W - 21 if on else W - 34, y + 11),
                           fill=GOLD_INK if on else MUTED)
        self.scrollbar(c, len(names), self.VISIBLE)

    def handle(self, key, app):
        names = supported_alerts(app, drive_watch.TYPES)
        if self.move(key, len(names), self.VISIBLE):
            return True
        chosen = names[self.index]
        enabled = app.cfg.get("drive_alert_types", drive_watch.DEFAULT_TYPES)
        if key in ("ENTER", "SPACE"):
            app.change("drive_alert_types", [k for k in drive_watch.TYPES if (k in enabled) != (k == chosen)])
        elif key.name in ("LEFT", "RIGHT"):
            if key.repeat:
                return True
            order = tones.choices()
            current = tone_of(app, chosen)
            step = -1 if key.name == "LEFT" else 1
            tone = order[(order.index(current) + step) % len(order)] if current in order else order[0]
            # The Cardputer can start playing while the new assignment is saved to disk.
            if self._cardputer:
                app.preview(tone)
            app.change("drive_alert_sounds", dict(app.cfg.get("drive_alert_sounds", {}), **{chosen: tone}))
            if not self._cardputer:
                app.preview(tone)
        elif key == "T":
            muted = app.cfg.get("drive_alert_mute", [])
            app.change("drive_alert_mute", [k for k in drive_watch.TYPES if (k in muted) != (k == chosen)])
        elif key == "P":
            app.preview(tone_of(app, chosen))
        elif key == "D":
            app.confirm(ui_message("Restore the defaults?"), ui_message("Flock cameras, Axon body cams, Meta glasses and My alerts alert, "
                        "each with its own tone. Everything else is saved without an alert."), ui_message("Restore"),
                        app.alert_defaults)
        else:
            return super().handle(key, app)
        return True


class MyAlerts(Screen, ListMixin):
    title = ui_message("MY ALERTS")
    VISIBLE = 7
    EMPTY = (ui_message("Nothing on your list"), ui_message("To add a Wi-Fi or Bluetooth name or address, hold K3 and choose Add. veh "
             "matches every name that starts with veh, and * or ? match any text. A match always alerts."))

    def square(self, ui, c, app):
        """On a square HAT: the entries as a list, with what the list does under it. The 1.44 inch HAT leaves out
        what kind each entry is, so that an address fits whole."""
        entries = app.cfg.get("drive_watch", [])
        if not entries:
            ui.empty_state(c, *self.EMPTY)
            return ui_message("K2 back")
        self.clamp(len(entries), self.VISIBLE)
        ui.listing(c, [(entry, entry_kind(entry) if ui.large else "", MUTED) for entry in entries], self.index,
                   ui_message("Alerts in every wardrive, whatever kind of device it is."))
        return ui_message("K3 actions · K2 back")

    def __init__(self):
        self.index = self.top = 0

    def hints(self, app):
        if not app.cfg.get("drive_watch", []):
            return [("A", ui_message("Add")), ("Esc", ui_message("Back"))]
        return [("A", ui_message("Add")), ("D", ui_message("Remove")), ("Esc", ui_message("Back"))]

    def render(self, c, app):
        entries = app.cfg.get("drive_watch", [])
        if not entries:
            empty_state(c, "alert", ui_message("Nothing on your list"),
                        ui_message("To add a Wi-Fi or Bluetooth name or address, hold K3 and choose Add. veh matches every name "
                        "that starts with veh, and * or ? match any text. A match always alerts.") if app.square else
                        ui_message("Press A to add a Wi-Fi or Bluetooth name or address. veh matches every name that starts "
                        "with veh, and * or ? match any text. A match always alerts."))
            return
        self.clamp(len(entries), self.VISIBLE)
        for row, entry in enumerate(entries[self.top:self.top + self.VISIBLE]):
            y = TOP + row * 16
            if self.top + row == self.index:
                c.select(y, 15)
            c.text((11, y + 2), entry, font("ui", 10), TEXT, width=W - 110)
            kind = entry_kind(entry).lower()
            c.text_right(W - 14, y + 3, kind, font("mono", 9), MUTED)
        self.scrollbar(c, len(entries), self.VISIBLE)
        c.text((10, CONTENT_BOTTOM - 13), ui_message("Alerts in every wardrive, whatever kind of device it is."),
               font("ui", 8), FAINT, width=W - 20)

    def handle(self, key, app):
        entries = list(app.cfg.get("drive_watch", []))
        self.clamp(len(entries), self.VISIBLE)
        if self.move(key, len(entries), self.VISIBLE):
            return True
        if key == "A":
            if len(entries) >= config.MAX_WATCH:
                app.toast(ui_message("The list is full (%d entries)") % config.MAX_WATCH, AMBER)
            else:
                app.push(TextInput(ui_message("Name, pattern or address"), app.watch_add,
                                   hint=ui_message("Such as veh* or a MAC address. Capitals do not matter."),
                                   limit=config.WATCH_LENGTH))
        elif key == "D" and entries:
            entry = entries[self.index]
            app.confirm(ui_message("Remove it?"), ui_message("%s will not alert by itself any more.") % entry, ui_message("Remove"),
                        lambda: app.change("drive_watch", [item for item in entries if item != entry]))
        else:
            return super().handle(key, app)
        return True


class SkipList(Screen, ListMixin):
    title = ui_message("NO ALERTS FOR")
    VISIBLE = 7
    EMPTY = (ui_message("Nothing is silenced"), ui_message("To stop alerts for a device, open its alert from the wardrive alert list, hold "
             "K3 and choose No alerts. It is still logged."))

    def square(self, ui, c, app):
        """On a square HAT: the entries as a list, with what the list does under it. The 1.44 inch HAT leaves out
        what kind each entry is, so that an address fits whole."""
        entries = app.cfg.get("drive_alert_skip", [])
        if not entries:
            ui.empty_state(c, *self.EMPTY)
            return ui_message("K2 back")
        self.clamp(len(entries), self.VISIBLE)
        ui.listing(c, [(entry, entry_kind(entry) if ui.large else "", MUTED) for entry in entries], self.index,
                   ui_message("Still logged and uploaded. They just make no alert."))
        return ui_message("K3 actions · K2 back")

    def __init__(self):
        self.index = self.top = 0

    def hints(self, app):
        if not app.cfg.get("drive_alert_skip", []):
            return [("Esc", ui_message("Back"))]
        return [("D", ui_message("Remove")), ("Esc", ui_message("Back"))]

    def render(self, c, app):
        entries = app.cfg.get("drive_alert_skip", [])
        if not entries:
            empty_state(c, "alert", ui_message("Nothing is silenced"),
                        ui_message("To stop alerts for a device, open its alert from the wardrive alert list, hold K3 and "
                        "choose No alerts. It is still logged.") if app.square else
                        ui_message("Open an alert from the wardrive alert list and press N to stop alerts for that device. "
                        "It is still logged."))
            return
        self.clamp(len(entries), self.VISIBLE)
        for row, entry in enumerate(entries[self.top:self.top + self.VISIBLE]):
            y = TOP + row * 16
            if self.top + row == self.index:
                c.select(y, 15)
            c.text((11, y + 2), entry, font("ui", 10), TEXT, width=W - 110)
            c.text_right(W - 14, y + 3, ui_message("address") if config.is_mac(entry) else ui_message("name"), font("mono", 9), MUTED)
        self.scrollbar(c, len(entries), self.VISIBLE)
        c.text((10, CONTENT_BOTTOM - 13), ui_message("Still logged and uploaded. They just make no alert."),
               font("ui", 8), FAINT, width=W - 20)

    def handle(self, key, app):
        entries = list(app.cfg.get("drive_alert_skip", []))
        self.clamp(len(entries), self.VISIBLE)
        if self.move(key, len(entries), self.VISIBLE):
            return True
        if key == "D" and entries:
            entry = entries[self.index]
            app.confirm(ui_message("Remove it?"), ui_message("%s can alert again.") % entry, ui_message("Remove"),
                        lambda: app.change("drive_alert_skip", [item for item in entries if item != entry]))
        else:
            return super().handle(key, app)
        return True


def drive_alert(app):
    """The wardrive banner to show now, or None."""
    drive = app.drive
    watch = drive.watch if drive is not None and app.wardriving else None
    return watch.banner() if watch is not None else None


def drive_alert_banner(c, app, screen=None):
    """The wardrive banner, over every screen. OK still stops the wardrive; Del hides it and Q makes alerts quiet
    for 10 minutes."""
    view = drive_alert(app)
    if view is None:
        return False
    shown = view["alert"]
    fill, edge = BANNER_FILL.get(view["category"], (WATCH_FILL, AMBER))
    y = banner_y(app, screen)
    banner_box(c, y, fill, edge, view["age"] if view["category"] == "axon" else BLINK_SECONDS)
    fold = view["fold"]
    if view.get("summary"):
        title = count_message(fold, "%d new alert", "%d new alerts")
        detail = join_messages(", ", (category_name(kind, kind) for kind in view["kinds"]))
    elif shown.get("flood"):
        title, detail = flood_title(shown), evidence_text(shown["evidence"])
    else:
        title = category_label(shown["category"], shown["label"]) + ("  ×%d" % fold if fold > 1 else "")
        detail = ui_message("%s  ·  %s") % (flood_title(shown) or shown.get("address") or "—",
                                confidence_name(shown["confidence"]))
        if shown.get("owner"):
            detail += "  ·  " + shown["owner"]
    rssi = view.get("rssi")
    banner_text(c, y, title, detail, "%s dBm" % fmt_rssi(rssi) if rssi is not None else "", edge,
                ui_message("Del hide · Q quiet"))
    return True


def quiet_text(watch):
    """"9m" while alerts are quiet, or ""."""
    left = watch.quiet_left() if watch is not None else 0
    return "%dm" % max(1, -(-int(left) // 60)) if left > 0 else ""


def toggle_quiet(app):
    watch = app.drive.watch if app.drive is not None and app.wardriving else None
    if watch is None:
        return False
    if watch.quiet():
        app.toast(ui_message("Quiet for 10 min. Alerts are still listed."))
    else:
        app.toast(ui_message("Alert tones and banners are back"))
    return True


class DriveAlerts(Screen, ListMixin):
    """The alerts of the wardrive running now, newest first. Read only."""

    title = ui_message("DRIVE ALERTS")
    VISIBLE = 7

    def __init__(self):
        self.index = self.top = 0
        self.chosen = None

    @staticmethod
    def alerts(app):
        watch = app.drive.watch if app.drive is not None else None
        return watch.alert_list() if watch is not None else []

    def hints(self, app):
        watch = app.drive.watch if app.drive is not None else None
        quiet = quiet_text(watch)
        return ([("OK", ui_message("Details"))] if self.alerts(app) else []) + \
            [("Q", ui_message("End quiet (%s)") % quiet if quiet else ui_message("Quiet 10 min")), ("Esc", ui_message("Back"))]

    def render(self, c, app):
        alerts = self.alerts(app)
        if not alerts:
            empty_state(c, "alert", ui_message("No alerts yet"), ui_message("Alerts of this wardrive are listed here, newest first."))
            return
        self.keep(alerts)
        for row, shown in enumerate(alerts[self.top:self.top + self.VISIBLE]):
            y = TOP + row * 16
            if self.top + row == self.index:
                c.select(y, 15)
            c.text((9, y + 3), time.strftime("%H:%M", time.localtime(shown["time"])), font("mono", 8), MUTED)
            category_pill(c, 40, y + 2, shown["category"], width=50)
            title = flood_title(shown) or shown.get("address") or "—"
            c.text((96, y + 2), title, font("ui", 10), AMBER if shown.get("flood") else TEXT, width=W - 210)
            if not shown.get("flood"):
                grade_dots(c, W - 108, y + 4, shown["confidence"])
                if shown.get("count", 1) > 1:
                    c.text_right(W - 58, y + 3, "×%d" % shown["count"], font("mono", 8), MUTED)
                c.text_right(W - 14, y + 3, "%s dBm" % fmt_rssi(shown.get("rssi")), font("mono", 8),
                             rssi_color(shown.get("rssi")))
        self.scrollbar(c, len(alerts), self.VISIBLE)

    def keep(self, alerts):
        """The cursor stays on the alert it was on as new alerts come in above it."""
        if self.chosen is not None:
            self.index = next((i for i, shown in enumerate(alerts) if shown is self.chosen), self.index)
        self.clamp(len(alerts), self.VISIBLE)
        self.chosen = alerts[self.index] if alerts else None

    def handle(self, key, app):
        alerts = self.alerts(app)
        self.keep(alerts)
        if self.move(key, len(alerts), self.VISIBLE):
            self.chosen = alerts[self.index]
            return True
        if key == "ENTER" and alerts:
            app.push(DriveAlertDetail(alerts[min(self.index, len(alerts) - 1)]))
            return True
        if key == "Q" and toggle_quiet(app):
            return True
        return super().handle(key, app)


class DriveAlertDetail(Details):
    def __init__(self, shown):
        super().__init__(ui_message("ALERT"))
        self.shown = shown

    def silenceable(self):
        return not self.shown.get("flood") and self.shown.get("incident") not in ("burst", "deauth")

    def hints(self, app):
        hints = super().hints(app)
        return [("N", ui_message("No alerts"))] + hints if self.silenceable() else hints

    def handle(self, key, app):
        if key == "N" and self.silenceable():
            app.silence_alert(self.shown)
            return True
        return super().handle(key, app)

    def rows(self, app):
        shown = self.shown
        rows = [(ui_message("Kind"), category_label(shown["category"], shown["label"]), CATEGORY_COLOR.get(shown["category"], TEXT))]
        if not shown.get("flood"):
            rows.append((ui_message("Evidence"), confidence_name(shown["confidence"]),
                         GRADE_COLOR.get(shown["confidence"], TEXT)))
        if shown.get("evidence"):
            rows.append(("", shown["evidence"] if shown.get("source") == "dragon" else evidence_text(shown["evidence"]), MUTED))
        if shown.get("vendor"):
            rows.append((ui_message("Vendor"), shown["vendor"]))
        if shown.get("name"):
            rows.append((ui_message("Name"), flood_title(shown)))
        if shown.get("category") == "lorawan" and str(shown.get("address", "")).startswith("02:4C:57:"):
            rows.append(("NetID", shown["address"][9:].replace(":", "")))
        elif shown.get("address"):
            rows.append((ui_message("Address"), shown["address"]))
        if shown.get("owner"):
            rows.append((ui_message("Owner"), shown["owner"], PINK))
        if shown.get("rssi") is not None:
            rows.append((ui_message("Signal"), ui_message("best %s dBm") % fmt_rssi(shown["rssi"]), rssi_color(shown["rssi"])))
        rows.append((ui_message("Heard"), ui_message("%s, %s") % (count_message(shown.get("count", 1), "%d time", "%d times"),
                                          time.strftime("%H:%M:%S", time.localtime(shown["time"])))))
        if len(shown.get("via", ())) > 1:
            rows.append((ui_message("Heard by"), " + ".join(shown["via"])))
        receiver = shown.get("receiver")
        if receiver:
            rows.append((ui_message("You were at"), "%.5f, %.5f" % (receiver["latitude"], receiver["longitude"])))
        if shown.get("source") == "dragon":
            rows.append((ui_message("From"), ui_message("Dragon Detector on USB")))
        if shown.get("remote_id"):
            rows += ReconDetail.drone_rows(app, shown["remote_id"])
        rows.append(("", ui_message("A match is broadcast evidence, not proof of recording, intent or ownership."), FAINT))
        return rows
