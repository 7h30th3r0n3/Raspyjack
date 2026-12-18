"""The report on one saved log: a grade for the Wi-Fi heard, the numbers of the drive and what stands out."""

import os
import threading

from quartermaster.system.language import join_messages, message as ui_message
from quartermaster.modes import report
from quartermaster.system import faults
from quartermaster.ui.gfx import (AMBER, BAND_COLOR, CONTENT_BOTTOM, CYAN, FAINT, GOLD, GOLD_INK, GREEN, MUTED,
                                  RED, SURFACE, SURFACE_2, TEXT, W, clock, font, human_distance, rssi_color)
from quartermaster.ui.screens.base import TOP, Details, empty_state, when
from quartermaster.ui.report_text import SECURITY_NAMES, finding_text, verdict_text

PAGES = (ui_message("Overview"), ui_message("Security"), ui_message("Signal"), ui_message("Drive"), ui_message("Findings"))
OVERVIEW, SECURITY, SIGNAL, DRIVE, FINDINGS = range(len(PAGES))
TAB_TOP, TAB_H = TOP - 2, 13
BODY = TAB_TOP + TAB_H + 5
LINE_H = 12
GRADE_COLOR = {"A": GREEN, "B": GREEN, "C": GOLD, "D": AMBER, "F": RED}
CLASS_COLOR = {"OPEN": RED, "WEP": RED, "WPA": AMBER, "WPA2": GOLD, "WPA2/3": GREEN, "WPA3": GREEN, "OWE": CYAN,
               "EAP": GREEN}
LEVEL_COLOR = {report.BAD: RED, report.WARN: AMBER, report.GOOD: GREEN, report.INFO: MUTED}
SIGNAL_NAMES = (ui_message("Over -50"), ui_message("-50 to -60"), ui_message("-60 to -70"), ui_message("-70 to -80"), ui_message("-80 to -90"), ui_message("Under -90"))
SIGNAL_TINT = (-50, -60, -70, -80, -90, -100)
# The last few reports, so that going back to one is instant. Each is a small dictionary of numbers.
KEEP = 4
_kept = {}


def number(value):
    return "{:,}".format(value)


def share(part, whole):
    return "%d%%" % round(100.0 * part / whole) if whole else "0%"


def speed(kmh):
    return "%d km/h" % round(kmh)


def stamp(path):
    """What tells one state of a log from another: a log that changed is read again."""
    found = os.stat(path)
    return str(path), found.st_size, found.st_mtime_ns


class LogReport(Details):
    """Five pages on the Cardputer. A square screen shows the same as one list, which rows() gives."""

    refresh = 1.0

    def __init__(self, entry):
        super().__init__(ui_message("REPORT"))
        self.entry = entry
        self.page = 0
        self.report = self.lines = self.worker = None
        self.failed = ""
        self.gone = False

    def hints(self, app):
        if self.report is None:
            return [("Esc", ui_message("Back"))]
        if self.page == FINDINGS:
            return [("Z/C", ui_message("Page")), ("F/X", ui_message("Scroll")), ("Esc", ui_message("Back"))]
        return [("Z/C", ui_message("Page")), ("Esc", ui_message("Back"))]

    def closed(self, app):
        self.gone = True

    # Reading the log, away from the screen thread
    def notice(self, app):
        """(title, detail) to show in place of the report, or None once it is there. Starts the read when it can."""
        if self.report is not None:
            return None
        if self.failed:
            return ui_message("This log could not be read"), self.failed
        path = self.entry["path"]
        if path == app.active_log():
            return ui_message("Still recording"), ui_message("The report is ready after the wardrive stops.")
        if self.worker is None:
            if app.wardriving or app.recon_running:
                # Reading a log takes the processor for a few seconds, and the scan comes first.
                return ui_message("The scan comes first"), (ui_message("The report is read when no %s is running, so that nothing slows it.")
                                                % (ui_message("wardrive") if app.wardriving else ui_message("Recon")))
            try:
                key = stamp(path)
            except OSError as exc:
                self.failed = exc.strerror or str(exc)
                return ui_message("This log could not be read"), self.failed
            if key in _kept:
                self.show(_kept[key])
                return None
            self.worker = threading.Thread(target=self.read, args=(app, path, key), daemon=True, name="log-report")
            self.worker.start()
        return ui_message("Reading the log…"), ui_message("Counting what was found on this drive.")

    def read(self, app, path, key):
        try:
            os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), 10)
        except (AttributeError, OSError):
            pass
        found, failed = None, ""
        try:
            found = report.analyze(path, cancelled=lambda: self.gone or app.wardriving or app.recon_running)
        except report.Cancelled:
            pass
        except OSError as exc:
            failed = exc.strerror or str(exc)
        except Exception:
            faults.note("Wardrive report")
            failed = ui_message("Something in it is not as expected. See the error log in Settings.")
        app.call_soon(lambda: self.done(key, found, failed))

    def done(self, key, found, failed):
        """On the screen thread, when the read ended."""
        self.worker, self.failed = None, failed
        if found is not None:
            while len(_kept) >= KEEP:
                del _kept[next(iter(_kept))]
            _kept[key] = found
            self.show(found)

    def show(self, found):
        self.report, self.lines, self.top = found, [(level, finding_text(text)) for level, text in report.findings(found)], 0

    # One list, for a square screen
    def rows(self, app):
        note = self.notice(app)
        if note:
            return [("", note[0], GOLD if self.worker else AMBER), ("", note[1], MUTED)]
        r, rows = self.report, []
        if r["grade"]:
            letter, verdict = r["grade"]
            rows += [(ui_message("Grade"), ui_message("%s, %d of 100") % (letter, r["score"]), GRADE_COLOR[letter]),
                     ("", verdict_text(verdict), GRADE_COLOR[letter])]
        rows += [("Wi-Fi", number(r["wifi"]), GOLD), (ui_message("Bluetooth"), number(r["bluetooth"]), CYAN)]
        rows += [(name, value) for name, value in self.drive(r)]
        for label in report.SECURITY_ORDER:
            count = r["security"][label]
            if count:
                rows.append((SECURITY_NAMES[label], "%s (%s)" % (number(count), share(count, r["wifi"])),
                             CLASS_COLOR[label]))
        rows += [(name, number(r[key])) for name, key in ((ui_message("WPS on"), "wps"), (ui_message("TKIP only"), "tkip"),
                                                          (ui_message("Hidden"), "hidden")) if r[key]]
        for band in report.BANDS:
            if r["bands"][band]:
                channels = ", ".join(str(channel) for channel, _ in r["channels"][band])
                rows.append((band + " GHz", ui_message("%s%s") % (number(r["bands"][band]),
                                                      ui_message(", mostly channel %s") % channels if channels else ""),
                             BAND_COLOR[band]))
        if r["wifi"]:
            rows.append(("", ui_message("Best signal of each network, dBm:"), MUTED))
            rows += [(name, number(count)) for name, count in zip(SIGNAL_NAMES, r["signal"]) if count]
        rows += [("", text, LEVEL_COLOR[level]) for level, text in self.lines]
        return rows

    @staticmethod
    def drive(r):
        """The drive in (name, value) pairs, leaving out what a short or still log cannot say."""
        rows = [(ui_message("Started"), when(r["started"]))] if r["started"] else []
        rows.append((ui_message("Time"), clock(r["duration"])))
        if r["distance_m"] >= 1:
            rows += [(ui_message("Distance"), human_distance(r["distance_m"])), (ui_message("Average speed"), speed(r["avg_kmh"]))]
            if r["top_kmh"]:
                rows.append((ui_message("Top speed"), speed(r["top_kmh"])))
        if r["per_km"] is not None:
            rows.append((ui_message("Found per km"), "%d" % round(r["per_km"])))
        if r["per_minute"] is not None:
            rows.append((ui_message("Found per minute"), "%.1f" % r["per_minute"]))
        rows.append((ui_message("Rows in the log"), number(r["rows"])))
        if r["skipped"]:
            rows.append((ui_message("Damaged rows"), number(r["skipped"])))
        return rows

    # Five pages, on the Cardputer
    def render(self, c, app):
        note = self.notice(app)
        if note:
            return empty_state(c, "folder", note[0], note[1])
        width = (W - 8) // len(PAGES)
        for i, name in enumerate(PAGES):
            x = 4 + i * width
            if i == self.page:
                c.rect((x + 1, TAB_TOP, x + width - 2, TAB_TOP + TAB_H), fill=GOLD, radius=4)
            c.put((x + width / 2, TAB_TOP + TAB_H / 2 + 0.5), c.fit(name, width - 6, font("bold", 9)), font("bold", 9),
                  GOLD_INK if i == self.page else MUTED, "mm")
        (self.overview, self.security, self.signal, self.journey, self.findings)[self.page](c, self.report)

    def overview(self, c, r):
        c.rect((4, BODY, 103, BODY + 85), fill=SURFACE, radius=6)
        c.ui_text((10, BODY + 4), ui_message("WI-FI SECURITY"), font("bold", 7), FAINT, width=87)
        if r["grade"]:
            letter, verdict = r["grade"]
            color = GRADE_COLOR[letter]
            c.put((53.5, BODY + 42), letter, font("display", 40), color, "mm")
            c.text_center(53, BODY + 62, ui_message("%d of 100") % r["score"], font("bold", 10), TEXT)
            c.progress((12, BODY + 77, 95, BODY + 80), r["score"] / 100.0, fg=color, bg=SURFACE_2)
        else:
            verdict, color = ui_message("No Wi-Fi networks in this log."), MUTED
            c.put((53.5, BODY + 42), "—", font("display", 40), FAINT, "mm")
            c.text_center(53, BODY + 62, ui_message("No Wi-Fi"), font("bold", 10), MUTED)
        tiles = ((ui_message("WI-FI"), number(r["wifi"]), GOLD), (ui_message("BLUETOOTH"), number(r["bluetooth"]), CYAN),
                 (ui_message("DISTANCE"), human_distance(r["distance_m"]) if r["distance_m"] >= 1 else "—", TEXT),
                 (ui_message("TIME"), clock(r["duration"]), TEXT))
        for i, (name, value, tint) in enumerate(tiles):
            x, y = 107 + (i % 2) * 106, BODY + (i // 2) * 44
            c.rect((x, y, x + 102, y + 41), fill=SURFACE, radius=6)
            c.ui_text((x + 7, y + 4), name, font("bold", 7), FAINT, width=88)
            face = next((font("display", size) for size in (19, 16, 13)
                         if c.text_width(value, font("display", size)) <= 88), font("display", 13))
            c.put((x + 7, y + 35), value, face, tint, "ls")
        c.rect((4, BODY + 89, W - 5, CONTENT_BOTTOM - 2), fill=SURFACE, radius=6)
        lines = c.wrap(verdict_text(verdict), W - 26, font("ui", 9))[:2]
        y = BODY + 89 + (CONTENT_BOTTOM - 2 - BODY - 89 - 11 * len(lines)) // 2
        for i, line in enumerate(lines):
            c.text((12, y + i * 11), line, font("ui", 9), color)

    def security(self, c, r):
        most = max(r["security"].values()) or 1
        for i, label in enumerate(report.SECURITY_ORDER):
            count, y = r["security"][label], BODY + i * 13
            c.ui_text((8, y), SECURITY_NAMES[label], font("ui", 9), TEXT if count else FAINT, width=86)
            c.progress((98, y + 4, 232, y + 8), count / most, fg=CLASS_COLOR[label], bg=SURFACE_2)
            c.text_right(274, y, number(count), font("mono", 9), TEXT if count else FAINT)
            c.text_right(W - 8, y, share(count, r["wifi"]), font("mono", 9), MUTED if count else FAINT)
        marks = join_messages(" · ", (ui_message("%s %s") % (name, number(r[key])) for name, key in (
            (ui_message("WPS on"), "wps"), (ui_message("TKIP only"), "tkip"), (ui_message("Hidden"), "hidden"))))
        c.text((8, BODY + 105), marks, font("ui", 8), MUTED, width=W - 16)

    def signal(self, c, r):
        c.text((8, BODY - 1), ui_message("BANDS"), font("bold", 7), FAINT)
        most = max(r["bands"][band] for band in report.BANDS) or 1
        for i, band in enumerate(report.BANDS):
            count, y = r["bands"][band], BODY + 10 + i * 34
            c.text((8, y), band + " GHz", font("bold", 10), BAND_COLOR[band] if count else FAINT)
            c.text_right(150, y + 1, number(count), font("mono", 9), TEXT if count else FAINT)
            c.progress((8, y + 15, 150, y + 19), count / most, fg=BAND_COLOR[band], bg=SURFACE_2)
            channels = ", ".join(str(channel) for channel, _ in r["channels"][band])
            c.text((8, y + 21), ui_message("Mostly channel ") + channels if channels else ui_message("None heard"), font("ui", 8), FAINT,
                   width=142)
        c.line((159, BODY, 159, CONTENT_BOTTOM - 3))
        c.text((168, BODY - 1), ui_message("BEST SIGNAL OF EACH NETWORK, dBm"), font("bold", 7), FAINT, width=W - 176)
        most = max(r["signal"]) or 1
        for i, (name, count) in enumerate(zip(SIGNAL_NAMES, r["signal"])):
            y = BODY + 11 + i * 17
            c.ui_text((168, y), name, font("mono", 9), MUTED if count else FAINT, width=59)
            c.progress((232, y + 4, 280, y + 8), count / most, fg=rssi_color(SIGNAL_TINT[i]), bg=SURFACE_2)
            c.text_right(W - 8, y, number(count), font("mono", 9), TEXT if count else FAINT)

    def journey(self, c, r):
        rows = self.drive(r)
        step = min(16, (CONTENT_BOTTOM - 2 - BODY) // len(rows))
        c.rect((4, BODY, W - 5, BODY + step * len(rows)), fill=SURFACE, radius=6)
        for i, (name, value) in enumerate(rows):
            y = BODY + i * step
            if i:
                c.line((10, y, W - 11, y))
            c.ui_text((12, y + (step - 11) // 2), name, font("ui", 9), MUTED,
                      width=W - 32 - c.text_width(value, font("bold", 10)))
            c.text_right(W - 12, y + (step - 12) // 2, value, font("bold", 10), TEXT)

    def wrapped(self, c):
        """The findings as lines: (text, color, whether the line starts a finding)."""
        lines = []
        for level, text in self.lines:
            parts = c.wrap(text, W - 34, font("ui", 9))
            lines += [(part, LEVEL_COLOR[level], i == 0) for i, part in enumerate(parts)]
        return lines

    def findings(self, c, r):
        lines = self.wrapped(c)
        if not lines:
            return empty_state(c, "folder", ui_message("Nothing stands out"), ui_message("This log is too small to say more about."))
        visible = (CONTENT_BOTTOM - 2 - BODY) // LINE_H
        self.top = max(0, min(self.top, len(lines) - visible))
        for i, (text, color, first) in enumerate(lines[self.top:self.top + visible]):
            y = BODY + i * LINE_H
            if first:
                c.rect((9, y + 4, 13, y + 8), fill=color, radius=2)
            c.text((20, y), text, font("ui", 9), TEXT if color is MUTED else color)
        self.index = self.top
        self.scrollbar(c, len(lines), visible, y0=BODY)

    def handle(self, key, app):
        if not app.square and self.report is not None and key.name in ("LEFT", "RIGHT", "TAB"):
            self.page = (self.page + (-1 if key == "LEFT" else 1)) % len(PAGES)
            self.top = 0
            return True
        return super().handle(key, app)
