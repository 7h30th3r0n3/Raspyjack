"""The fox hunt screen: one device's signal as a heat level, a gauge, a heat scale and the last 30 seconds, and a map
of the trail walked with where it was hottest.

Every level has its own look, from falling snow when it is very cold to a flashing frame when it is right there, so
the heat can be read at a glance while walking. HOLY MOLY! has a close-range bar of its own, so the last few steps
still read hotter or colder.
"""

import math

from quartermaster.system.language import count_message, message as ui_message
from quartermaster.modes import foxhunt
from quartermaster.radio.wifi import band_of
from quartermaster.system import config
from quartermaster.ui.gfx import (ALARM_FILL, AMBER, BG, CONTENT_BOTTOM, CYAN, FAINT, GOLD, HEAT, HEAT_DIM, LINE,
                                  MUTED, SURFACE, SURFACE_2, TEXT, W, bearing, compass, distance_m, font,
                                  human_distance)
from quartermaster.ui.biscuit_screen import helper_status
from quartermaster.ui.status_text import status_message
from quartermaster.ui.recon_screens import category_pill, device_title
from quartermaster.ui.screens import TOP, Details, Screen, fmt_rssi


def hunt_note(value):
    """Translate the hunt engine's fixed notes, never received device names."""
    return status_message(helper_status(value), (
        ui_message('The radios could not be set up. Go back and try again.'),
        ui_message('No Wi-Fi adapter here covers %s GHz.'),
        ui_message('No Wi-Fi adapter found.'),
        ui_message('Its channel is unknown, so no adapter can wait on it.'),
        ui_message('No spare USB adapter can listen on its channel. Scanning instead.'),
    ))


def radio_way(value):
    """Translate a known listening mode while preserving its channel value."""
    return status_message(value, (
        ui_message('Monitor, channel %s'),
        ui_message('Scans channel %s'),
        ui_message('Scans'),
        ui_message('Listens'),
    ))

LEVEL_NAMES = (ui_message("VERY COLD"), ui_message("COLD"), ui_message("WARM"), ui_message("WARMER"),
               ui_message("HOT"), ui_message("VERY HOT"), ui_message("HOLY MOLY!"))

PANEL = (4, 34, W - 4, 106)
GAUGE = (256, 90, 50)
SCALE_Y, SCALE_H = 111, 14
TRACE = (4, 129, W - 4, CONTENT_BOTTOM - 1)
TRACE_SECONDS = 30.0
SOUND = dict(next(choices for key, _, choices, _ in config.SETTINGS if key == "fox_volume"))
SUBTITLE = (ui_message("Far off. Walk and watch the heat."), ui_message("Still far. Try another direction."), ui_message("Getting there."),
            ui_message("Closer. Keep going this way."), ui_message("Close. Slow down and sweep."), ui_message("Very close. Look around you."),
            ui_message("Right on top of it."))
CLOSE_WORDS = ((0.34, ui_message("STEPS AWAY")), (0.67, ui_message("WITHIN REACH")), (1.01, ui_message("RIGHT HERE")))
# The keys that move the whole scale by hand: hotter for a quiet device, colder for a loud one.
SCALE_KEYS = {"+": 1, "=": 1, "-": -1, "_": -1}


def scale_words(trim):
    """What a press of a scale key says: how far the meter now stands from its own scale."""
    moved = round(trim)
    if not moved:
        return ui_message("Meter at its own scale")
    return ui_message("Meter reads %d dB %s") % (abs(moved), ui_message("hotter") if moved > 0 else ui_message("colder"))


MAP =(4, TOP, 206, CONTENT_BOTTOM - 1)
MAP_SPANS = (5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000)


def scale_boxes(c, x0=6, x1=W - 6, gap=2):
    """The heat scale's segments as (left, right), each as wide as its name plus an equal share of the rest."""
    f = font("bold", 7)
    widths = [c.text_width(name, f) for name in LEVEL_NAMES]
    spare = (x1 - x0 - gap * (len(widths) - 1) - sum(widths)) / len(widths)
    boxes, x = [], x0
    for width in widths:
        boxes.append((round(x), round(x + width + spare)))
        x += width + spare + gap
    return boxes


def snowflake(c, x, y, size, color):
    for i in range(3):
        angle = math.pi / 3 * i + math.pi / 6
        dx, dy = size * math.cos(angle), size * math.sin(angle)
        c.line((x - dx, y - dy, x + dx, y + dy), fill=color)


def sun(c, x, y, radius, rays, color, phase):
    c.draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=color)
    for i in range(rays):
        angle = 2 * math.pi * i / rays + phase * 0.6
        reach = radius + 3 + 2 * (0.5 + 0.5 * math.sin(phase * 4 + i))
        c.line((x + (radius + 2) * math.cos(angle), y + (radius + 2) * math.sin(angle),
                x + reach * math.cos(angle), y + reach * math.sin(angle)), fill=color, width=2)


def flame(c, x, base, height, width, outer, inner):
    c.draw.polygon([(x - width, base), (x - width * 0.6, base - height * 0.55), (x, base - height),
                    (x + width * 0.6, base - height * 0.55), (x + width, base)], fill=outer)
    c.draw.polygon([(x - width * 0.45, base), (x, base - height * 0.55), (x + width * 0.45, base)], fill=inner)


class FoxHunt(Screen):
    title = ui_message("FOX HUNT")
    refresh = 0.12

    def __init__(self, target):
        self.target = target
        self.resume = False
        self.here = None
        self.moves = 0

    def hints(self, app):
        volume = app.cfg.get("fox_volume", "medium")
        return [("V", ui_message("Sound ") + SOUND.get(volume, ui_message("Medium"))), ("R", ui_message("Reset peak")), ("M", ui_message("Map")), ("D", ui_message("Radios")),
                ("Esc", ui_message("Back"))]

    def render(self, c, app):
        hunt = app.fox
        if hunt is None:
            return
        reading = hunt.snapshot()
        if reading.get("moves", 0) > self.moves:
            self.moves = reading["moves"]
            app.toast(ui_message("It changed its address. Still following it."))
        fix = app.gps.snapshot()
        self.here = (fix["latitude"], fix["longitude"]) if fix.get("valid") else None
        phase = reading["now"]
        state, level = reading["state"], reading["level"]
        hot = level if state in (foxhunt.LIVE, foxhunt.COASTING) and level is not None else None
        if hot == foxhunt.HOLY and state == foxhunt.LIVE and int(phase * 4) % 2 == 0:
            c.rect((0, TOP - 3, W, CONTENT_BOTTOM), fill=ALARM_FILL)
        self.header(c)
        self.panel(c, reading, hot, phase)
        self.gauge(c, reading, hot)
        self.scale(c, reading, hot)
        self.trace(c, reading, hunt)
        if hot == foxhunt.HOLY and state == foxhunt.LIVE:
            edge = HEAT[6] if int(phase * 4) % 2 == 0 else HEAT[5]
            c.rect((0, TOP - 3, W - 1, CONTENT_BOTTOM), outline=edge, width=2)

    def header(self, c):
        target, x, y = self.target, 6, TOP - 1
        if target.get("category"):
            x += category_pill(c, x, y + 1, target["category"]) + 4
        wifi = target["transport"] == "wifi"
        c.text((x, y + 1), "W" if wifi else "B", font("monob", 9), GOLD if wifi else CYAN)
        x += 10
        if wifi and target.get("channel"):
            band = band_of(target.get("frequency"))
            where = ui_message("ch %s%s") % (target["channel"], "  ·  %s GHz" % band if band else "")
        elif wifi:
            where = "Wi-Fi"
        else:
            where = ui_message("Bluetooth")
        right = font("mono", 8)
        c.text_right(W - 6, y + 2, where, right, MUTED)
        room = W - 12 - x - int(c.text_width(where, right))
        c.text((x, y), device_title({"transport": target["transport"], "name": target.get("name"),
                                     "vendor": target.get("vendor"), "category": target.get("category"),
                                     "label": target.get("label"), "address": target["address"]}),
               font("bold", 10), TEXT, width=room)

    def panel(self, c, reading, hot, phase):
        x0, y0, x1, y1 = PANEL
        state = reading["state"]
        c.rect(PANEL, fill=SURFACE, radius=6)
        if hot is not None:
            self.weather(c, hot, phase, state == foxhunt.LIVE)
        word, color, lines = self.words(reading, hot)
        size = 24 if c.text_width(word, font("display", 24)) <= 180 else 20
        shake = (1 if int(phase * 12) % 2 else -1) if hot == foxhunt.HOLY and state == foxhunt.LIVE else 0
        c.text((x0 + 8 + shake, y0 + 3), word, font("display", size), color)
        y = y0 + 31
        rssi = reading["smoothed"] if hot is not None else None
        if rssi is not None:
            big = font("monob", 15)
            c.text((x0 + 8, y - 2), fmt_rssi(rssi), big, TEXT)
            x = x0 + 12 + c.text_width(fmt_rssi(rssi), big)
            c.text((x, y + 4), "dBm", font("bold", 9), MUTED)
            self.trend(c, x + 26, y, reading["trend"])
        else:
            y -= 12
        room = 2 if rssi is not None else 3
        if hot == foxhunt.HOLY and state == foxhunt.LIVE:
            self.close_range(c, x0 + 8, y + 20, reading["within"])
            lines, room, y = lines[1:], room - 1, y + 12
        for i, (line, tint) in enumerate(lines[:room]):
            c.text((x0 + 8, y + 19 + i * 12), line, font("ui", 9), tint, width=186)

    @staticmethod
    def close_range(c, x, y, within):
        """How close inside HOLY MOLY!: a bar that keeps filling from a few steps away to touching it."""
        width, height = 92, 8
        c.rect((x, y, x + width, y + height), fill=HEAT_DIM[6], radius=3)
        filled = round(width * max(0.0, min(1.0, within)))
        if filled >= 4:
            c.rect((x, y, x + filled, y + height), fill=HEAT[6], radius=3)
        for i in range(1, 6):
            c.line((x + width * i / 6, y + 1, x + width * i / 6, y + height - 1), fill=SURFACE)
        said = next(word for edge, word in CLOSE_WORDS if within < edge)
        c.text((x + width + 6, y - 1), said, font("bold", 9), HEAT[6])

    def words(self, reading, hot):
        """The big word, its color and the lines under it."""
        state = reading["state"]
        notes = [(hunt_note(note), FAINT) for note in reading.get("notes", ())]
        if state == foxhunt.STARTING:
            return ui_message("TUNING IN"), MUTED, [(ui_message("Setting up the radios for this device."), MUTED)] + notes
        if state == foxhunt.LISTENING:
            return ui_message("LISTENING"), MUTED, [(ui_message("Waiting to hear it. Hold still a moment."), MUTED)] + notes
        if state == foxhunt.LOST and reading.get("searching"):
            found = reading.get("lookalikes", 0)
            line = (ui_message("%d lookalikes. Waiting for a clear match.") % found if found > 1 else
                    ui_message("Listening for it under a new address."))
            return ui_message("SEARCHING"), AMBER, [(ui_message("It went quiet. It may have a new address."), AMBER),
                                        (line, MUTED)] + notes
        if state == foxhunt.LOST:
            lines = [(ui_message("Not heard for %d s. Keep moving.") % reading["age"], AMBER)]
            if self.target["transport"] == "ble" and self.target.get("address_type") in (1, 3):
                lines.append((ui_message("If it changed address, the hunt looks for it."), MUTED))
            return ui_message("SIGNAL LOST"), AMBER, lines + notes
        peak = ui_message("Peak %s dBm") % fmt_rssi(reading["peak"])
        fix = self.here
        spot = reading.get("hot_spot")
        where = spot[:2] if spot else reading.get("peak_fix")
        if where and fix:
            meters = distance_m(fix, where)
            if meters >= 5:
                peak += ui_message("  ·  hottest %s %s") % (human_distance(meters), compass(bearing(fix, where)))
        if state == foxhunt.COASTING:
            return LEVEL_NAMES[hot], HEAT[hot], [(ui_message("Last heard %d s ago") % reading["age"], AMBER), (peak, MUTED)]
        return LEVEL_NAMES[hot], HEAT[hot], [(SUBTITLE[hot], TEXT), (peak, MUTED)]

    @staticmethod
    def trend(c, x, y, trend):
        f = font("bold", 9)
        if trend > 0:
            c.draw.polygon([(x, y + 11), (x + 8, y + 11), (x + 4, y + 3)], fill=HEAT[4])
            c.text((x + 11, y + 3), ui_message("WARMER"), f, HEAT[4])
        elif trend < 0:
            c.draw.polygon([(x, y + 3), (x + 8, y + 3), (x + 4, y + 11)], fill=HEAT[1])
            c.text((x + 11, y + 3), ui_message("COLDER"), f, HEAT[1])
        else:
            c.rect((x, y + 6, x + 8, y + 8), fill=MUTED)
            c.text((x + 11, y + 3), ui_message("STEADY"), f, MUTED)

    @staticmethod
    def weather(c, hot, phase, live):
        """The look of each level, drawn behind the words: snow when cold, sun when warm, heat haze, then flames."""
        x0, y0, x1, y1 = PANEL
        if hot <= 1:
            flakes = ((150, 0.0, 6), (176, 0.45, 5), (128, 0.7, 4), (192, 0.2, 4), (104, 0.9, 5), (60, 0.3, 4),
                      (24, 0.6, 5)) if hot == 0 else ((164, 0.1, 5), (186, 0.6, 4), (96, 0.35, 4))
            for i, (x, start, size) in enumerate(flakes):
                fall = (start + phase * (0.12 if hot == 0 else 0.07)) % 1.0
                y = y0 + 6 + fall * (y1 - y0 - 12)
                snowflake(c, x + 3 * math.sin(phase + i), y, size, HEAT_DIM[hot])
        elif hot <= 3:
            sun(c, 176, y0 + 15, 5 if hot == 2 else 7, 8 if hot == 2 else 12, HEAT[hot], phase)
        elif hot == 4:
            for i, x in enumerate((206, 222, 296, 310)):
                points = [(x + 3 * math.sin(phase * 5 + v / 6.0 + i), y1 - 4 - v) for v in range(0, 44, 4)]
                c.line(points, fill=HEAT_DIM[4], width=2)
        else:
            flicker = [0.75 + 0.25 * math.sin(phase * 9 + i * 1.7) for i in range(6)]
            for i, x in enumerate((206, 224, 288, 306)):
                flame(c, x, y1 - 1, 16 * flicker[i], 6, HEAT[5] if hot == 5 else HEAT[6], HEAT[4])
            if hot == foxhunt.HOLY:
                cx, cy = x0 + 76, y0 + 15
                for i in range(12):
                    angle = 2 * math.pi * i / 12 + phase
                    c.line((cx + 34 * math.cos(angle), cy + 9 * math.sin(angle),
                            cx + 80 * math.cos(angle), cy + 14 * math.sin(angle)), fill=HEAT_DIM[6], width=2)
            elif live and int(phase * 3) % 2 == 0:
                c.rect(PANEL, outline=HEAT[5], radius=6)

    @staticmethod
    def gauge(c, reading, hot):
        cx, cy, r = GAUGE
        box = (cx - r, cy - r, cx + r, cy + r)
        count = len(LEVEL_NAMES)
        span = 180.0 / count
        for i in range(count):
            lit = hot is not None and i <= hot
            c.draw.arc(box, 180 + i * span + 1.5, 180 + (i + 1) * span - 1.5, fill=HEAT[i] if lit else HEAT_DIM[i],
                       width=9)
        for i in range(count + 1):
            angle = math.radians(180 + i * span)
            c.line((cx + (r + 2) * math.cos(angle), cy + (r + 2) * math.sin(angle),
                    cx + (r + 5) * math.cos(angle), cy + (r + 5) * math.sin(angle)), fill=LINE)
        where = 0.0 if hot is None else (hot + reading["within"]) / count
        angle = math.radians(180 + 180 * max(0.0, min(1.0, where)))
        tip = (cx + (r - 13) * math.cos(angle), cy + (r - 13) * math.sin(angle))
        color = HEAT[hot] if hot is not None else FAINT
        c.line((cx, cy, tip[0], tip[1]), fill=color, width=3)
        c.draw.ellipse((cx - 5, cy - 5, cx + 5, cy + 5), fill=SURFACE_2, outline=color, width=2)
        if hot is not None:
            c.text_center(cx, cy + 6, "%d%%" % round(100 * where), font("monob", 9), TEXT)

    @staticmethod
    def scale(c, reading, hot):
        f = font("bold", 7)
        boxes = scale_boxes(c)
        for i, (left, right) in enumerate(boxes):
            lit = hot is not None and i <= hot
            c.rect((left, SCALE_Y, right, SCALE_Y + SCALE_H), fill=HEAT[i] if lit else HEAT_DIM[i], radius=3)
            if i == hot:
                c.rect((left, SCALE_Y, right, SCALE_Y + SCALE_H), outline=TEXT, radius=3)
            c.text_center((left + right) / 2, SCALE_Y + 4, LEVEL_NAMES[i], f, BG if lit else HEAT[i])
        if hot is not None:
            left, right = boxes[hot]
            x = left + (right - left) * reading["within"]
            c.draw.polygon([(x - 3, SCALE_Y - 4), (x + 3, SCALE_Y - 4), (x, SCALE_Y - 1)], fill=TEXT)

    @staticmethod
    def trace(c, reading, hunt):
        x0, y0, x1, y1 = TRACE
        c.rect(TRACE, fill=SURFACE, radius=4)
        steps = reading["steps"]
        low, high = steps[0] - 12.0, reading.get("span", (0.0, steps[-1] + 8.0))[1]

        def y_of(value):
            return y1 - 2 - (y1 - y0 - 4) * max(0.0, min(1.0, (value - low) / (high - low)))
        for step in steps:
            y = y_of(step)
            if y < y0 + 11:
                continue
            for x in range(x0 + 4, x1 - 2, 6):
                c.line((x, y, x + 2, y), fill=LINE)
        now = reading["now"]
        points = [(t, v) for t, v in reading["history"] if now - t <= TRACE_SECONDS]
        for (t0, v0), (t1, v1) in zip(points, points[1:]):
            xa = x0 + 2 + (x1 - x0 - 4) * (1 - (now - t0) / TRACE_SECONDS)
            xb = x0 + 2 + (x1 - x0 - 4) * (1 - (now - t1) / TRACE_SECONDS)
            c.line((xa, y_of(v0), xb, y_of(v1)), fill=HEAT[foxhunt.level_for(v1, steps)], width=2)
        c.text((x0 + 5, y0 + 2), ui_message("LAST 30 s"), font("bold", 6), FAINT)
        sources = reading["sources"]
        lead = next((s for s in sources if s["lead"]), None)
        if lead is not None:
            said = "%s  %.1f/s" % (lead["name"], lead["rate"])
            others = len(sources) - 1
            if others > 0:
                said += "  +%d" % others
            if reading.get("trim"):
                said = ui_message("scale %+d dB  %s") % (round(reading["trim"]), said)
        else:
            said = count_message(len(hunt.radios()), "%d radio listening", "%d radios listening")
        c.text_right(x1 - 5, y0 + 2, c.fit(said, 220, font("mono", 7)), font("mono", 7), MUTED)

    def handle(self, key, app):
        if key in ("ESC", "BACKSPACE"):
            self.resume = True
            app.pop()
        elif key == "V":
            order = list(SOUND)
            current = app.cfg.get("fox_volume", "medium")
            chosen = order[(order.index(current) + 1) % len(order)] if current in order else order[0]
            app.change("fox_volume", chosen)
            if app.fox is not None:
                app.fox.set_volume(chosen)
            app.toast(ui_message("Fox hunt sound: %s") % SOUND[chosen])
        elif key == "R":
            if app.fox is not None:
                app.fox.tracker.reset_peak()
            app.toast(ui_message("Peak reset"))
        elif key in SCALE_KEYS:
            if app.fox is not None:
                app.toast(scale_words(app.fox.tracker.nudge(SCALE_KEYS[key])))
        elif key == "D":
            app.push(FoxRadios())
        elif key == "M":
            app.push(FoxMap(self.target))
        else:
            return super().handle(key, app)
        return True

    def closed(self, app):
        app.end_fox(resume=self.resume)


def nice_span(meters):
    """A round length for the map's scale bar, about a quarter of what the map shows."""
    return next((span for span in MAP_SPANS if span >= meters / 4), MAP_SPANS[-1])


class FoxMap(Screen):
    """The trail walked in this hunt, north up, each point colored by the heat heard there, with the hottest spot
    and where you are. Without a compass this is the way to the device: walk, and the map shows which side is hot."""

    title = ui_message("FOX HUNT MAP")
    refresh = 0.5

    def __init__(self, target):
        self.target = target

    def hints(self, app):
        return [("R", ui_message("Reset trail")), ("Esc", ui_message("Back"))]

    def render(self, c, app):
        hunt = app.fox
        if hunt is None:
            return
        reading = hunt.snapshot()
        fix = app.gps.snapshot()
        here = (fix["latitude"], fix["longitude"]) if fix.get("valid") else None
        x0, y0, x1, y1 = MAP
        c.rect(MAP, fill=SURFACE, radius=5)
        trail, spot, steps = reading["trail"], reading.get("hot_spot"), reading["steps"]
        if here is None and not trail:
            c.text_center((x0 + x1) / 2, (y0 + y1) / 2 - 12, ui_message("Waiting for a GPS fix"), font("bold", 11), AMBER)
            c.text_center((x0 + x1) / 2, (y0 + y1) / 2 + 4, ui_message("The trail starts once the GPS has one."),
                          font("ui", 9), MUTED)
        else:
            self.plot(c, trail, spot, here, steps)
        self.side(c, reading, spot, here)

    @staticmethod
    def plot(c, trail, spot, here, steps):
        x0, y0, x1, y1 = MAP
        places = [p[:2] for p in trail] + ([here] if here else []) + ([spot[:2]] if spot else [])
        lat0 = sum(p[0] for p in places) / len(places)
        lon0 = sum(p[1] for p in places) / len(places)
        squash = math.cos(math.radians(lat0))

        def meters(place):
            return (place[1] - lon0) * 111320.0 * squash, (place[0] - lat0) * 110540.0
        points = [meters(p) for p in places]
        reach = max([20.0] + [max(abs(x), abs(y)) for x, y in points]) * 1.15
        middle = ((x0 + x1) / 2, (y0 + y1) / 2)
        scale = min(x1 - x0 - 16, y1 - y0 - 16) / 2 / reach

        def xy(place):
            x, y = meters(place)
            return middle[0] + x * scale, middle[1] - y * scale
        for ring in (0.5, 1.0):
            r = reach * scale * ring
            c.draw.ellipse((middle[0] - r, middle[1] - r, middle[0] + r, middle[1] + r), outline=LINE)
        drawn = [(xy(p[:2]), foxhunt.level_for(p[2], steps)) for p in trail]
        for (a, _), (b, level) in zip(drawn, drawn[1:]):
            c.line((a[0], a[1], b[0], b[1]), fill=HEAT_DIM[level], width=2)
        for (x, y), level in drawn:
            c.draw.ellipse((x - 2, y - 2, x + 2, y + 2), fill=HEAT[level])
        if spot and here and distance_m(here, spot[:2]) >= 5:
            (ax, ay), (bx, by) = xy(here), xy(spot[:2])
            length = math.hypot(bx - ax, by - ay)
            for i in range(0, int(length), 6):
                start, end = i / length, min(1.0, (i + 3) / length)
                c.line((ax + (bx - ax) * start, ay + (by - ay) * start, ax + (bx - ax) * end, ay + (by - ay) * end),
                       fill=HEAT[6])
        if spot:
            x, y = xy(spot[:2])
            c.draw.ellipse((x - 7, y - 7, x + 7, y + 7), outline=HEAT[6], width=2)
            for i in range(8):
                angle = math.pi / 4 * i
                c.line((x + 9 * math.cos(angle), y + 9 * math.sin(angle), x + 12 * math.cos(angle),
                        y + 12 * math.sin(angle)), fill=HEAT[6])
        if here:
            x, y = xy(here)
            c.draw.ellipse((x - 5, y - 5, x + 5, y + 5), outline=CYAN, width=2)
            c.draw.ellipse((x - 2, y - 2, x + 2, y + 2), fill=TEXT)
        nx, ny = x1 - 12, y0 + 6
        c.draw.polygon([(nx, ny), (nx - 4, ny + 9), (nx + 4, ny + 9)], fill=GOLD)
        c.text_center(nx, ny + 10, "N", font("bold", 7), GOLD)
        span = nice_span(2 * reach)
        length = span * scale
        bx, by = x0 + 8, y1 - 8
        c.line((bx, by, bx + length, by), fill=MUTED, width=2)
        c.line((bx, by - 3, bx, by + 1), fill=MUTED)
        c.line((bx + length, by - 3, bx + length, by + 1), fill=MUTED)
        c.text((bx + length + 4, by - 6), human_distance(span), font("mono", 7), MUTED)

    def side(self, c, reading, spot, here):
        x, y = MAP[2] + 8, TOP
        state, level = reading["state"], reading["level"]
        live = state in (foxhunt.LIVE, foxhunt.COASTING) and level is not None
        c.text((x, y), LEVEL_NAMES[level] if live else ui_message("NOT HEARD"), font("display", 12),
               HEAT[level] if live else AMBER, width=W - x - 4)
        if live and reading["smoothed"] is not None:
            c.text((x, y + 17), "%s dBm" % fmt_rssi(reading["smoothed"]), font("monob", 11), TEXT)
        y += 38
        c.text((x, y), ui_message("HOTTEST SPOT"), font("bold", 7), FAINT)
        if spot and here:
            meters = distance_m(here, spot[:2])
            way = ui_message("Here") if meters < 5 else "%s %s" % (human_distance(meters), compass(bearing(here, spot[:2])))
            c.text((x, y + 10), way, font("monob", 13), HEAT[6])
            c.text((x, y + 28), ui_message("%s dBm there") % fmt_rssi(spot[2]), font("ui", 9), MUTED)
        elif spot:
            c.text((x, y + 10), "%s dBm" % fmt_rssi(spot[2]), font("monob", 13), HEAT[6])
            c.text((x, y + 28), ui_message("Waiting for a GPS fix"), font("ui", 9), AMBER)
        else:
            c.text((x, y + 12), ui_message("Walk to start"), font("ui", 9), MUTED)
            c.text((x, y + 24), ui_message("the trail."), font("ui", 9), MUTED)
        trail = reading["trail"]
        walked = sum(distance_m(a[:2], b[:2]) for a, b in zip(trail, trail[1:]))
        c.text((x, CONTENT_BOTTOM - 13), ui_message("Trail %s") % human_distance(walked), font("mono", 8), FAINT)

    def handle(self, key, app):
        if key == "R":
            if app.fox is not None:
                app.fox.tracker.reset_peak()
            app.toast(ui_message("Trail reset"))
            return True
        return super().handle(key, app)


class FoxRadios(Details):
    """Which radios listen in the hunt, how, and how often they hear the device."""

    def __init__(self):
        super().__init__(ui_message("FOX HUNT RADIOS"))

    def handle(self, key, app):
        """R and the scale keys do here what they do on the meter, since this page is where they are explained."""
        hunt = app.fox
        if hunt is not None and key == "R" and not key.repeat:
            hunt.tracker.reset_peak()
            app.toast(ui_message("Peak reset"))
            return True
        if hunt is not None and key in SCALE_KEYS:
            app.toast(scale_words(hunt.tracker.nudge(SCALE_KEYS[key])))
            return True
        return super().handle(key, app)

    def rows(self, app):
        hunt = app.fox
        if hunt is None:
            return [("", ui_message("The hunt has ended."), MUTED)]
        rows = []
        reading = hunt.snapshot()
        sources = {s["name"]: s for s in reading.get("sources", ())}
        gains = {name: s.get("gain", 0.0) for name, s in sources.items()}
        for name, way, rate, error in hunt.radios():
            heard = ui_message("%.1f readings/s") % rate if rate else ui_message("not heard yet")
            if not rate and sources.get(name, {}).get("count"):
                heard = ui_message("last heard %d s ago") % round(sources[name].get("age", 0.0))
            if round(gains.get(name, 0.0)):
                heard += ui_message(", read %+d dB") % round(gains[name])
            rows.append(("", name, AMBER if error else TEXT))
            rows.append(("", radio_way(way) + ", " + heard, MUTED))
            if error:
                rows.append(("", error, AMBER))
        if not rows:
            rows.append(("", ui_message("No radio is listening yet."), MUTED))
        for note in reading.get("notes", ()):
            rows.append(("", hunt_note(note), FAINT))
        rows.append(("", ui_message("The radio that hears it most often steers the meter. The others take over if it goes "
                         "quiet."), FAINT))
        steps = reading.get("steps")
        if steps:
            kind = "Wi-Fi" if hunt.target["transport"] == "wifi" else ui_message("Bluetooth")
            how = ui_message("from the power it says it sends") if reading.get("calibrated") else ui_message("usual for %s") % kind
            lift, trim = reading.get("lift", 0.0), reading.get("trim", 0.0)
            moved = lift >= 0.5 or bool(trim)
            rows.append(("", ui_message("HOLY MOLY! from %s dBm, %s. Each level under it is 8 dB.")
                         % (fmt_rssi(steps[-1] - lift + trim), how), FAINT))
            if lift >= 0.5:
                rows.append(("", ui_message("Raised %d dB to stay near the strongest signal heard. R sets it back.")
                             % round(lift), FAINT))
            if trim:
                rows.append(("", ui_message("Moved %d dB %s by hand.") % (abs(round(trim)), ui_message("hotter") if trim > 0 else ui_message("colder")),
                             FAINT))
            if moved:
                rows.append(("", ui_message("So HOLY MOLY! is from %s dBm now.") % fmt_rssi(steps[-1]), FAINT))
        rows.append(("", ui_message("+ and - move the scale: + for a quiet device, - for a loud one."), FAINT))
        return rows
