"""Logs: every wardrive log, its upload state on each site, and its contents."""

import calendar
import re
import time

from quartermaster.aircraft import adsb
from quartermaster.logbook import wigle
from quartermaster.lora import mesh
from quartermaster.online import accounts, uploads
from quartermaster.ui.gfx import (AMBER, BG, CYAN, FAINT, GOLD, GREEN, LINE, MUTED, RED,
                                  TEXT, W, font)
from quartermaster.ui.screens.base import TOP, WHITE, Details, ListMixin, Screen, empty_state, plural, size_text, when
from quartermaster.ui.screens.report import LogReport
from quartermaster.ui.screens.uploads import Uploads, open_clock, upload_line


STAMP = re.compile(r"quartermaster_(\d{8})-(\d{6})")


SITE_SHORT = {"wigle": "WiGLE", "wdgwars": "WDG", "wardrift": "DRIFT"}


def log_epoch(name):
    match = STAMP.match(name)
    if not match:
        return None
    try:
        return calendar.timegm(time.strptime(match.group(1) + match.group(2), "%Y%m%d%H%M%S"))
    except ValueError:
        return None


def line_count(path, headers):
    try:
        with open(path, "rb") as source:
            return max(0, sum(1 for _ in source) - headers)
    except OSError:
        return None


def upload_mark(c, x, y, mark):
    """One dot per site: green sent, amber waiting, red refused, hollow when no key is saved."""
    box = (x - 4, y, x + 4, y + 8)
    if mark == "done":
        c.draw.ellipse(box, fill=GREEN)
    elif mark == "rejected":
        c.draw.ellipse(box, fill=RED)
    elif mark == "waiting":
        c.draw.ellipse(box, outline=AMBER, width=2)
    elif mark == "none":
        c.line((x - 3, y + 4, x + 3, y + 4), fill=FAINT)
    else:
        c.draw.ellipse(box, outline=LINE, width=1)


class Logs(Screen, ListMixin):
    """Every log with where it went, under one line on how the uploads stand. S opens the upload sites."""

    title = "LOGS"
    VISIBLE = 6
    refresh = 2.0
    COLUMNS = (222, 256, 290)
    LIST_TOP = TOP + 24

    def __init__(self):
        self.index = self.top = 0

    def hints(self, app):
        if not app.log_files():
            return [("S", "Sites"), ("Esc", "Back")]
        return [("OK", "Details"), ("U", "Upload now"), ("S", "Sites"), ("F/X", "Move"), ("Esc", "Back")]

    def render(self, c, app):
        files = app.log_files()
        status = app.upload_status()
        # The wait for the next try counts down by the second. Nothing else here changes that fast.
        self.refresh = 1.0 if status["next_try"] and not status["current"] else 2.0
        if not files:
            empty_state(c, "folder", "No wardrives saved yet",
                        "Start a wardrive from the menu. Each one is saved as a WiGLE file in quartermaster/logs.")
            return
        upload_line(c, app, status, "" if app.square else "Press U to send")
        c.line((8, TOP + 11, W - 8, TOP + 11))
        c.text((11, TOP + 14), plural(len(files), "log"), font("bold", 7), FAINT)
        for x, service in zip(self.COLUMNS, uploads.SERVICES):
            c.text_center(x, TOP + 14, SITE_SHORT[service], font("bold", 7), FAINT)
        self.clamp(len(files), self.VISIBLE)
        saved = app.accounts()
        for row, entry in enumerate(files[self.top:self.top + self.VISIBLE]):
            y = self.LIST_TOP + row * 17
            if self.top + row == self.index:
                c.select(y, 15)
            c.text((11, y + 2), when(entry["epoch"]), font("mono", 10), TEXT)
            if entry["active"]:
                c.pill(116, y + 2, "REC", font("monob", 8), WHITE, (150, 24, 28), height=11)
                continue
            if entry.get("aircraft"):
                c.pill(116, y + 2, "AIR", font("monob", 8), BG, GOLD, height=11)
            elif entry.get("mesh"):
                c.pill(116, y + 2, "MESH", font("monob", 8), BG, CYAN, height=11)
            c.text_right(196, y + 3, size_text(entry["size"]), font("mono", 9), MUTED)
            marks = app.uploader.marks(entry["name"], saved)
            for x, service in zip(self.COLUMNS, uploads.SERVICES):
                upload_mark(c, x, y + 4, marks[service])
        self.scrollbar(c, len(files), self.VISIBLE, y0=self.LIST_TOP)

    def handle(self, key, app):
        if open_clock(key, app):
            return True
        files = app.log_files()
        self.clamp(len(files), self.VISIBLE)
        if self.move(key, len(files), self.VISIBLE):
            return True
        if key == "ENTER" and files:
            app.push(LogDetail(files[self.index]))
        elif key == "U" and files:
            app.upload_now()
        elif key == "S":
            app.push(Uploads())
        else:
            return super().handle(key, app)
        return True


class LogDetail(Details):
    def __init__(self, entry):
        super().__init__("LOG")
        self.entry = entry
        self.counts = None

    @property
    def wardrive(self):
        """Whether this is the log of a wardrive, which has a report, and not what was heard of aircraft or LoRa."""
        return not (self.entry.get("aircraft") or self.entry.get("mesh"))

    def hints(self, app):
        report = [("R", "Report")] if self.wardrive else []
        return report + [("U", "Upload again"), ("D", "Delete"), ("Esc", "Back")]

    def rows(self, app):
        entry = self.entry
        path, aircraft, heard = entry["path"], entry.get("aircraft"), entry.get("mesh")
        if self.counts is None and aircraft:
            self.counts = (None, line_count(adsb.summary_path(path), 1))
        elif self.counts is None and heard:
            self.counts = (None, line_count(mesh.summary_path(path), 1))
        elif self.counts is None:
            self.counts = (wigle.data_rows(path),
                           line_count(path.with_name(path.name.replace(".wigle.csv", ".summary.csv")), 1))
        rows = [("Recorded", when(entry["epoch"])), ("File", entry["name"]), ("Size", size_text(entry["size"]))]
        if self.counts[0] is not None:
            rows.append(("Rows", "{:,}".format(self.counts[0])))
        if self.counts[1] is not None:
            rows.append(("Aircraft" if aircraft else "Mesh nodes" if heard else "Devices",
                         "{:,}".format(self.counts[1])))
        if path == app.active_log():
            rows.append(("", "Still recording. It is sent after the wardrive stops.", AMBER))
            return rows
        marks = app.uploader.marks(entry["name"], app.accounts())
        for service in uploads.SERVICES:
            record = app.uploader.ledger.entry(entry["name"], service)
            name = accounts.SERVICE_NAMES[service]
            if marks[service] == "done":
                rows.append((name, record.get("detail") or "Sent", GREEN))
            elif marks[service] == "rejected":
                rows.append((name, record.get("detail") or "Refused", RED))
            elif marks[service] == "waiting":
                rows.append((name, record.get("detail") or "Waiting to be sent", AMBER))
            elif marks[service] == "none":
                rows.append((name, record.get("detail") or "Not for %s" % name, FAINT))
            else:
                rows.append((name, "No key saved", FAINT))
        if aircraft:
            rows.append(("", "Aircraft go to WDGWars and Wardrift only.", FAINT))
        elif heard:
            rows.append(("", "Mesh nodes go to WDGWars and Wardrift only.", FAINT))
        else:
            rows.append(("", "Download it from Settings > Keys > Phone setup.", FAINT))
        return rows

    def handle(self, key, app):
        if key == "R" and self.wardrive:
            if self.entry["path"] == app.active_log():
                app.toast("Still recording. The report is ready after the wardrive stops.", AMBER)
            else:
                app.push(LogReport(self.entry))
        elif key == "U":
            ready = accounts.ready(app.accounts())
            marks = app.uploader.marks(self.entry["name"], app.accounts()).values()
            if ready and self.entry["path"] == app.active_log():
                app.toast("Still recording. It is sent after the wardrive stops.", AMBER)
            elif ready and "waiting" not in marks and "rejected" not in marks:
                app.toast("Nothing to send for this log", AMBER)
            else:
                app.upload_now(self.entry["name"])
        elif key == "D":
            if self.entry["path"] == app.active_log():
                app.toast("Stop the wardrive before deleting its log", AMBER)
            else:
                app.confirm("Delete this log?", "The file is removed from this device. Sites that already have "
                            "it keep their copy.", "Delete", lambda: app.delete_log(self.entry), danger=True)
        else:
            return super().handle(key, app)
        return True
