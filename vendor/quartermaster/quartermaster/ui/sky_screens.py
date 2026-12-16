"""The aircraft viewer: the list of aircraft heard, one aircraft and its route, and the captures saved."""

import math

from quartermaster.aircraft import skyview
from quartermaster.ui.gfx import (AMBER, CONTENT_BOTTOM, CYAN, FAINT, GOLD, GREEN, LINE, MUTED, RED, SURFACE, TEXT, W,
                                  ago, compass, font)
from quartermaster.ui.screens import TOP, Details, ListMixin, Screen, empty_state, plural, size_text, when

UNKNOWN = "Unknown"
STALE_SECONDS = 60.0
CATEGORIES = {"A1": "Light aircraft", "A2": "Small aircraft", "A3": "Large aircraft", "A4": "Large, strong wake",
              "A5": "Heavy aircraft", "A6": "High performance", "A7": "Helicopter", "B1": "Glider",
              "B2": "Balloon or airship", "B3": "Parachutist", "B4": "Ultralight", "B6": "Drone",
              "B7": "Spacecraft", "C1": "Emergency vehicle", "C2": "Service vehicle", "C3": "Obstacle",
              "C4": "Obstacle", "C5": "Obstacle"}
EMERGENCY = {"7500": "hijack", "7600": "radio failure", "7700": "emergency"}


def feet(value):
    return "—" if value is None else "{:,} ft".format(int(round(value)))


def knots(value):
    return "—" if value is None else "%d kt" % round(value)


def far(km, angle=None):
    if km is None:
        return "—"
    text = "%.1f km" % km if km < 10 else "%d km" % round(km)
    return text if angle is None else "%s %s" % (text, compass(angle))


def category(code):
    return "%s (%s)" % (CATEGORIES[code], code) if code in CATEGORIES else code or UNKNOWN


def place(seen, here):
    """(km, bearing) of an aircraft's last position from the user, or (None, None)."""
    if here is None or seen.lat is None:
        return None, None
    return skyview.kilometers(here, seen.lat, seen.lon), skyview.bearing(here, seen.lat, seen.lon)


def detail_rows(seen, here, now, points):
    """Everything known of one aircraft, as (label, value). What was not heard says so. points is how many
    positions were heard, which can be more than the route keeps."""
    def known(value, form="%s"):
        return UNKNOWN if value is None else form % value
    squawk = seen.squawk
    if squawk in EMERGENCY:
        squawk = "%s (%s)" % (squawk, EMERGENCY[squawk])
    heading = known(seen.track, "%.0f°")
    if seen.track is not None:
        heading += " " + compass(seen.track)
    elif seen.mag_heading is not None:
        heading = "%.0f° magnetic" % seen.mag_heading
    rate = seen.rate
    rows = [("ICAO", seen.hex.upper()), ("Callsign", (seen.flight or "").strip() or UNKNOWN),
            ("Squawk", squawk or UNKNOWN), ("Category", category(seen.category)),
            ("Altitude baro", UNKNOWN if seen.alt_baro is None else feet(seen.alt_baro)),
            ("Altitude GNSS", UNKNOWN if seen.alt_geom is None else feet(seen.alt_geom)),
            ("Ground speed", UNKNOWN if seen.gs is None else knots(seen.gs))]
    if seen.tas is not None or seen.ias is not None:
        rows.append(("Airspeed", "%d kt %s" % ((seen.tas, "true") if seen.tas is not None else
                                                 (seen.ias, "indicated"))))
    rows += [("Heading", heading),
             ("Vertical rate", UNKNOWN if rate is None else "Level" if not rate else "%+d ft/min" % rate)]
    if seen.lat is None:
        rows.append(("Position", UNKNOWN))
    else:
        age = now - seen.pos_time
        rows.append(("Position", "%.5f, %.5f" % (seen.lat, seen.lon) +
                     (" (%s ago)" % ago(age) if age > 10 else "")))
        km, angle = place(seen, here)
        rows.append(("From you", far(km, angle) if km is not None else "Unknown: no GPS fix"))
    rows += [("Messages", "{:,}".format(seen.messages) if seen.messages else UNKNOWN),
             ("First heard", ago(now - seen.first) + " ago"), ("Last heard", ago(now - seen.last) + " ago"),
             ("Signal", UNKNOWN if seen.rssi is None else "%.1f dBFS" % seen.rssi),
             ("Route", plural(points, "position") + " heard" if points else "No position heard yet")]
    return rows


def turned(degrees):
    """A difference between two longitudes, the short way round."""
    return (degrees + 180.0) % 360.0 - 180.0


def shown_name(viewer, code):
    seen = viewer.find(code)
    return seen.name if seen is not None else code.upper()


def route_geometry(box, parts, here):
    """Fit only the received ground track, north up with equal distance scales on both axes.

    A distant receiver must not shrink the track into a dot. The receiver is drawn only when it falls inside
    the fitted view. Longitudes unwrap in time order so crossing the date line stays a short path, also for
    high-latitude histories spanning more than 180 degrees of longitude.
    This local equirectangular projection is a track diagram, not a navigation chart.
    """
    x0, y0, x1, y1 = box
    points = [point for part in parts for point in part]
    middle = (sum(p[1] for p in points) / len(points), points[0][2]) if points else (0.0, 0.0)
    east = 111.32 * math.cos(math.radians(middle[0]))
    spots = []
    longitude = middle[1]
    for point in points:
        longitude += turned(point[2] - longitude)
        spots.append(((longitude - middle[1]) * east, (point[1] - middle[0]) * 110.57))
    west, south = (min(p[i] for p in spots) for i in (0, 1)) if spots else (0.0, 0.0)
    eastmost, north = (max(p[i] for p in spots) for i in (0, 1)) if spots else (0.0, 0.0)
    left, top, right, bottom = x0 + 10, y0 + 18, x1 - 10, y1 - 18
    width, height = max(1, right - left), max(1, bottom - top)
    km_pixel = max((eastmost - west) / width, (north - south) / height, 0.5 / min(width, height))
    cx, cy = (left + right) / 2, (top + bottom) / 2
    mx, my = (west + eastmost) / 2, (south + north) / 2

    def project(x, y):
        return cx + (x - mx) / km_pixel, cy - (y - my) / km_pixel

    segments, offset = [], 0
    for part in parts:
        if part:
            segments.append([project(x, y) for x, y in spots[offset:offset + len(part)]])
        offset += len(part)
    receiver = None
    if here is not None and points:
        center_lon = middle[1] + (mx / east if abs(east) > 1e-12 else 0)
        receiver_lon = center_lon + turned(here[1] - center_lon)
        receiver = project((receiver_lon - middle[1]) * east, (here[0] - middle[0]) * 110.57)
    visible = receiver is not None and left <= receiver[0] <= right and top <= receiver[1] <= bottom
    target = km_pixel * min(50, width * 0.35)
    power = 10 ** math.floor(math.log10(target))
    scale_km = max(step * power for step in (1, 2, 5) if step * power <= target)
    return {"segments": segments, "receiver": receiver if visible else None, "scale_km": scale_km,
            "scale_pixels": scale_km / km_pixel, "plot": (left, top, right, bottom)}


def track_marker(c, x, y, heading, color, size=5):
    """A direction marker only for a known true ground track; a diamond otherwise."""
    x, y = round(x), round(y)
    if heading is None:
        c.draw.polygon(((x, y - size), (x + size, y), (x, y + size), (x - size, y)), fill=color)
        return
    angle = math.radians(heading)
    tip = (x + size * math.sin(angle), y - size * math.cos(angle))
    back = (x - size * 0.65 * math.sin(angle), y + size * 0.65 * math.cos(angle))
    wing = (size * 0.7 * math.cos(angle), size * 0.7 * math.sin(angle))
    points = (tip, (back[0] + wing[0], back[1] + wing[1]), (x, y),
              (back[0] - wing[0], back[1] - wing[1]))
    c.draw.polygon([(round(px), round(py)) for px, py in points], fill=color)


def draw_route(c, box, parts, here, face, heading=None, stale=False):
    """A fitted ground-track diagram with explicit north, scale, first fix and last known fix.

    Separate reception segments remain separate lines. No line is extrapolated beyond a received position.
    The at-most-240-point viewer history bounds this once-per-second drawing work.
    """
    layout = route_geometry(box, parts, here)
    x0, y0, x1, y1 = box
    c.rect(box, fill=SURFACE, outline=LINE, radius=3)
    c.put((x0 + 7, y0 + 3), "N ↑", face, MUTED)
    c.text_right(x1 - 6, y0 + 3, "Auto fit", face, FAINT)
    # Draw whole display pixels: older Pillow truncates some fractional shapes while newer versions round.
    segments = [[(round(x), round(y)) for x, y in part] for part in layout["segments"]]
    for part in segments:
        if len(part) > 1:
            c.draw.line(part, fill=GOLD, width=1)
        else:
            c.draw.point(part[0], fill=GOLD)
    if layout["receiver"] is not None:
        x, y = (round(value) for value in layout["receiver"])
        c.line((x - 3, y, x + 3, y), fill=GREEN)
        c.line((x, y - 3, x, y + 3), fill=GREEN)
    if segments:
        x, y = segments[0][0]
        c.draw.ellipse((x - 3, y - 3, x + 3, y + 3), fill=SURFACE, outline=MUTED)
        x, y = segments[-1][-1]
        track_marker(c, x, y, heading, AMBER if stale else CYAN)
    sx, sy = x0 + 7, y1 - 6
    end = sx + round(layout["scale_pixels"])
    c.line((sx, sy - 3, sx, sy, end, sy, end, sy - 3), fill=MUTED)
    scale = layout["scale_km"]
    words = "%g km" % scale if scale >= 1 else "%g m" % (scale * 1000)
    c.put((end + 4, y1 - face.size - 4), words, face, MUTED)
    return layout


def route_legend(c, x, y, face, receiver=False):
    """The same marker key on CardputerZero and both native square layouts."""
    c.draw.ellipse((x, y + 2, x + 6, y + 8), outline=MUTED)
    c.put((x + 10, y), "Start", face, MUTED)
    x += c.text_width("Start", face) + 20
    track_marker(c, x + 3, y + 5, None, CYAN, 3)
    c.put((x + 10, y), "Latest", face, TEXT)
    if receiver:
        x += c.text_width("Latest", face) + 20
        c.line((x, y + 5, x + 6, y + 5), fill=GREEN)
        c.line((x + 3, y + 2, x + 3, y + 8), fill=GREEN)
        c.put((x + 10, y), "You", face, GREEN)


def state_words(status):
    """(title, detail) for a viewer that shows no aircraft."""
    if status["listening"]:
        return "Listening for aircraft", ("Aircraft show up here as the stick hears them. The antenna needs a "
                                          "view of the sky.")
    return "Not listening", status["detail"] or "The radio is starting."


class AircraftList(Screen, ListMixin):
    title = "AIRCRAFT"
    VISIBLE = 7
    refresh = 1.0
    ORDERS = {"near": "nearest first", "latest": "latest first"}

    def __init__(self, app):
        self.index = self.top = 0
        self.order, self.chosen, self._said = "near", None, ""
        self.viewer = app.sky_open()

    def hints(self, app):
        recording = self.viewer.capture is not None
        save = ("S", ("End capture" if recording else "Save capture") if app.square else
                ("End" if recording else "Capture"))
        upload = ("U", "Upload logs" if app.square else "Uploads")
        if self.chosen is None:
            return [save, ("L", "Captures"), upload, ("Esc", "Back")]
        sorting = [("Tab", "Sort")] if app.square else []  # Cardputer labels Tab in the list header.
        return [("OK", "Details"), save] + sorting + [("L", "Captures"), upload, ("Esc", "Back")]

    def rows(self, app):
        """The aircraft in view, with the one chosen kept under the cursor as the list changes order."""
        rows = self.viewer.planes(self.order, self.viewer.here())
        codes = [row[0].hex for row in rows]
        if self.chosen in codes:
            self.index = codes.index(self.chosen)
        self.clamp(len(rows), self.VISIBLE)
        self.chosen = codes[self.index] if codes else None
        return rows

    def notice(self, app):
        """Say once why a capture ended by itself."""
        note = self.viewer.note
        if note and note != self._said:
            app.toast(note, AMBER, 5)
        self._said = note

    def render(self, c, app):
        self.notice(app)
        status, rows = self.viewer.status(), self.rows(app)
        capture = status["capture"]
        if not rows:
            empty_state(c, "wifi", *state_words(status))
        if capture:
            words = "REC  %s · %s" % (plural(capture["points"], "position"), plural(capture["frames"], "frame"))
            c.text_right(W - 10, TOP - 1, c.fit(words, 140, font("bold", 7)), font("bold", 7), RED)
        elif rows:
            c.text_right(W - 10, TOP - 1, c.fit(status["detail"], 140, font("bold", 7)), font("bold", 7),
                         FAINT if status["listening"] else AMBER)
        if not rows:
            return
        c.text((11, TOP - 1), "%d aircraft · %s · Tab sort" % (len(rows), self.ORDERS[self.order]),
               font("bold", 7), FAINT, width=155)
        now = self.viewer.mono()
        for line, (seen, km, angle) in enumerate(rows[self.top:self.top + self.VISIBLE]):
            y = TOP + 10 + line * 17
            if self.top + line == self.index:
                c.select(y, 15)
            age = now - seen.last
            color = TEXT if age <= STALE_SECONDS else FAINT
            c.text((11, y + 2), seen.name, font("mono", 10), color if seen.flight else CYAN if color == TEXT else FAINT)
            c.text_right(132, y + 3, "—" if seen.altitude is None else "%dft" % seen.altitude, font("mono", 9),
                         MUTED if color == TEXT else FAINT)
            c.text_right(178, y + 3, "—" if seen.gs is None else "%dkt" % round(seen.gs), font("mono", 9),
                         MUTED if color == TEXT else FAINT)
            c.text_right(262, y + 3, far(km, angle), font("mono", 9), GOLD if km is not None else FAINT)
            c.text_right(W - 12, y + 3, ago(age), font("mono", 9), MUTED if color == TEXT else FAINT)
        self.scrollbar(c, len(rows), self.VISIBLE, y0=TOP + 10)

    def toggle_capture(self, app):
        viewer = self.viewer
        if viewer.capture is None:
            why = viewer.capture_start()
            if why:
                return app.toast(why, RED, 5)
            return app.toast("Capture started. It saves until you end it or go back.", GREEN, 5)
        name = viewer.capture_finish()
        app.toast("Capture saved in quartermaster/aircraft" if name else
                  viewer.note or "Nothing was heard, so nothing was saved", GREEN if name else AMBER, 5)
        self._said = viewer.note

    def handle(self, key, app):
        rows = self.rows(app)
        if self.move(key, len(rows), self.VISIBLE):
            self.chosen = rows[self.index][0].hex
            return True
        if key == "ENTER":
            if rows:
                app.push(AircraftDetail(self.viewer, rows[self.index][0].hex))
        elif key == "S" and not key.repeat:
            self.toggle_capture(app)
        elif key.name == "TAB":
            if not key.repeat:
                self.order = "latest" if self.order == "near" else "near"
        elif key == "L":
            app.push(Captures(self.viewer))
        elif key == "U":
            from quartermaster.ui.screens.logs import Logs
            app.push(Logs("aircraft"))
        else:
            return super().handle(key, app)
        return True

    def closed(self, app):
        app.sky_close()


class AircraftDetail(Details):
    VISIBLE = 10
    refresh = 1.0

    def __init__(self, viewer, code):
        self.viewer, self.code = viewer, code
        super().__init__("")

    title = property(lambda self: "AIRCRAFT " + shown_name(self.viewer, self.code), lambda self, value: None)

    def hints(self, app):
        return [("OK", "Route"), ("F/X", "Scroll"), ("Esc", "Back")]

    def rows(self, app):
        seen = self.viewer.find(self.code)
        if seen is None:
            return [("", "This aircraft is no longer in the list.", AMBER)]
        return detail_rows(seen, self.viewer.here(), self.viewer.mono(), seen.heard)

    def handle(self, key, app):
        if key in ("ENTER", "R"):
            app.push(AircraftRoute(self.viewer, self.code))
            return True
        return super().handle(key, app)


class AircraftRoute(Screen):
    refresh = 1.0
    VISIBLE = 4

    def __init__(self, viewer, code):
        self.viewer, self.code = viewer, code
        self.top = 0

    title = property(lambda self: "TRACK " + shown_name(self.viewer, self.code))

    def hints(self, app):
        return [("F/X", "Points"), ("Esc", "Back")]

    def recent(self, here):
        """The positions heard, newest first, as (age in seconds, altitude, km from the user or None)."""
        now = self.viewer.mono()
        return [(now - p[0], p[3], skyview.kilometers(here, p[1], p[2]) if here is not None else None)
                for p in reversed(self.viewer.track(self.code))]

    def render(self, c, app):
        seen, here = self.viewer.find(self.code), self.viewer.here()
        parts = self.viewer.parts(self.code)
        points = [point for part in parts for point in part]
        age = max(0, self.viewer.mono() - points[-1][0]) if points else None
        stale = age is not None and age > STALE_SECONDS
        layout = draw_route(c, (4, TOP - 2, 168, CONTENT_BOTTOM - 2), parts, here, font("mono", 8),
                            seen.track if seen is not None else None, stale)
        x = 176
        if not points:
            c.text((x, TOP + 10), "No position heard yet.", font("ui", 10), MUTED, width=W - x - 6)
            c.text((x, TOP + 44), "Track needs decoded aircraft positions.", font("ui", 9), FAINT, width=W - x - 6)
            return
        c.text((x, TOP), "Last fix %s ago" % ago(age), font("bold", 9), AMBER if stale else CYAN)
        c.text((x, TOP + 13), "%s · %s" % (feet(points[-1][3]), knots(seen.gs if seen else None)),
               font("mono", 8), TEXT, width=W - x - 6)
        km, angle = place(seen, here) if seen else (None, None)
        c.text((x, TOP + 25), ("From you: " + far(km, angle)) if here is not None else "No receiver GPS fix",
               font("ui", 8), MUTED if here is not None else AMBER, width=W - x - 6)
        route_legend(c, x, TOP + 39, font("ui", 8))
        c.text((x, TOP + 51), "Gaps = no position", font("ui", 8), FAINT)
        c.text((x, TOP + 62), "Receiver off map" if here is not None and layout["receiver"] is None else
               "+ You" if layout["receiver"] is not None else "Track centered", font("ui", 8),
               GREEN if layout["receiver"] is not None else FAINT)
        rows = self.recent(here)
        self.top = max(0, min(self.top, max(0, len(rows) - self.VISIBLE)))
        c.text((x, TOP + 75), plural(len(rows), "position") + " · newest first", font("bold", 7), FAINT)
        for line, (age, alt, km) in enumerate(rows[self.top:self.top + self.VISIBLE]):
            y = TOP + 86 + line * 10
            c.text((x, y), ago(age), font("mono", 8), MUTED)
            c.text_right(x + 88, y, "—" if alt is None else "%dft" % alt, font("mono", 8), TEXT)
            c.text_right(W - 7, y, far(km), font("mono", 8), GOLD if km is not None else FAINT)

    def handle(self, key, app):
        step = {"UP": -1, "DOWN": 1, "PAGEUP": -self.VISIBLE, "PAGEDOWN": self.VISIBLE}.get(key.name)
        if step is not None:
            self.top = max(0, self.top + step)
            return True
        return super().handle(key, app)


class Captures(Screen, ListMixin):
    title = "LOCAL CAPTURES"
    VISIBLE = 6
    refresh = 2.0

    def __init__(self, viewer):
        self.index = self.top = 0
        self.viewer = viewer

    def hints(self, app):
        if not self.entries():
            return [("U", "Upload logs"), ("Esc", "Back")]
        return [("U", "Upload logs"), ("D", "Delete"), ("F/X", "Move"), ("Esc", "Back")]

    def entries(self):
        return skyview.captures(self.viewer.folder)

    @staticmethod
    def kinds(entry):
        return " + ".join(name for name, there in (("track", entry["track"]), ("frames", entry["frames"])) if there)

    def render(self, c, app):
        entries = self.entries()
        if not entries:
            empty_state(c, "folder", "No captures saved yet",
                        "These are local track/frame files. U opens saved wardrive aircraft logs for upload.")
            return
        self.clamp(len(entries), self.VISIBLE)
        c.text((11, TOP - 1), plural(len(entries), "capture"), font("bold", 7), FAINT)
        c.text_right(W - 11, TOP - 1, "Local files · U for wardrive uploads", font("bold", 7), MUTED)
        for line, entry in enumerate(entries[self.top:self.top + self.VISIBLE]):
            y = TOP + 10 + line * 17
            if self.top + line == self.index:
                c.select(y, 15)
            c.text((11, y + 2), when(entry["epoch"]), font("mono", 10), TEXT)
            c.text((124, y + 3), self.kinds(entry), font("mono", 9), MUTED)
            c.text_right(W - 12, y + 3, size_text(entry["size"]), font("mono", 9), MUTED)
        self.scrollbar(c, len(entries), self.VISIBLE, y0=TOP + 10)
        c.text((11, CONTENT_BOTTOM - 14), "Files: quartermaster/aircraft/" + entries[self.index]["stem"] + ".*",
               font("ui", 8), FAINT, width=W - 22)

    def delete(self, app, entry):
        gone = skyview.delete(entry)
        app.dirty = True
        app.toast("Capture deleted" if gone else "The capture could not be deleted", GOLD if gone else RED)

    def handle(self, key, app):
        if key == "U":
            from quartermaster.ui.screens.logs import Logs
            app.push(Logs("aircraft"))
            return True
        entries = self.entries()
        self.clamp(len(entries), self.VISIBLE)
        if self.move(key, len(entries), self.VISIBLE):
            return True
        if key == "D" and entries and not key.repeat:
            entry = entries[self.index]
            app.confirm("Delete this capture?", "%s is removed from the device." % when(entry["epoch"]), "Delete",
                        lambda: self.delete(app, entry), danger=True)
            return True
        return super().handle(key, app)

