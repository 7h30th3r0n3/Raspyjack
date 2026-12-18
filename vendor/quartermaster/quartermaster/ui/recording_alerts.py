"""Storage and GPS notices for the current recording, independent of the Drive Alerts list."""

import os
import time

from quartermaster.alerts import tones
from quartermaster.logbook import wigle
from quartermaster.logbook.gnss import gps_epoch
from quartermaster.system import faults
from quartermaster.system.language import message as ui_message
from quartermaster.ui.gfx import ALARM_FILL, AMBER, GREEN, RED, SURFACE, TEXT, font

MIB = 1024 * 1024
LOW_SPACE, SPACE_CLEAR = 128 * MIB, 160 * MIB
LOST_SECONDS, RESTORED_SECONDS = 15, 3
ERRORS = {
    "readonly": (ui_message("READ-ONLY STORAGE"), ui_message("New records may not be saved.")),
    "full": (ui_message("STORAGE FULL"), ui_message("New records may not be saved.")),
    "failed": (ui_message("LOG WRITE FAILED"), ui_message("The log may be incomplete.")),
}


def storage_status(folder):
    """Run on the hardware thread. Use the space available to an ordinary user on the log filesystem."""
    try:
        fs = os.statvfs(folder)
    except OSError:
        return None
    return fs.f_bavail * fs.f_frsize, bool(fs.f_flag & os.ST_RDONLY)


class RecordingAlerts:
    def __init__(self):
        self.notice = None
        self.until = 0
        self.fault = ""
        self.low = self.readonly = False
        self.gps_ok = True
        self.changed_at = None
        self.next_check = 0

    def _show(self, app, tone, title, detail, color, seconds):
        self.notice = (tone, title, detail, color)
        self.until = time.monotonic() + seconds
        app.dirty = True
        gps = tone.startswith("gps_")
        sound = app.cfg.get("gps_alert_sounds", False) if gps else app.cfg.get("storage_alert_sounds", True)
        if not sound:
            return
        critical = tone == "write_error"
        try:
            app.player.play(tone, "high" if critical else "medium",
                            priority=tones.WRITE_PRIORITY if critical else tones.NOTICE_PRIORITY)
        except Exception:
            faults.note("Playing a recording warning")

    def check_write(self, app):
        """Check every UI tick and once at close, even if a later write already succeeded."""
        fault = getattr(app.drive, "write_fault", "")
        if fault and fault != self.fault:
            self.fault = fault
            if fault != "readonly" or not self.readonly:
                self._show(app, "write_error", *ERRORS[fault], RED, 12)

    def update(self, app):
        now = time.monotonic()
        if self.notice and now >= self.until:
            self.notice = None
            app.dirty = True
        if not app.wardriving or app._battery_notice or app._closing is not None:
            return
        self.check_write(app)
        if now < self.next_check:
            return
        self.next_check = now + 1
        storage = getattr(app.hw, "storage", None)
        if storage is not None:
            free, readonly = storage
            if readonly and not self.readonly and self.fault != "readonly":
                self._show(app, "write_error", *ERRORS["readonly"], RED, 12)
            self.readonly = readonly
            if free >= SPACE_CLEAR:
                self.low = False
            elif free < LOW_SPACE and not self.low and not readonly and not self.fault:
                self.low = True
                detail = ui_message("%d MiB free.") % (free // MIB) if free >= MIB else ui_message("Less than 1 MiB free.")
                self._show(app, "space", ui_message("LOW STORAGE"), detail, AMBER, 8)

        # Initial acquisition is not a loss. Match the writer's age, clock and accuracy requirements.
        if app.drive.waiting:
            return
        fix = app.gps.snapshot()
        usable = wigle.usable(fix, gps_epoch(fix, app.drive.clock()), app.drive.cfg.get("gps_max_hdop") or None)
        if usable == self.gps_ok:
            self.changed_at = None
        elif self.changed_at is None:
            self.changed_at = now
        elif now - self.changed_at >= (RESTORED_SECONDS if usable else LOST_SECONDS):
            # Never let a GPS change replace a storage warning or a more urgent sound.
            if self.notice and self.notice[0] in ("space", "write_error"):
                return
            self.gps_ok = usable
            self.changed_at = None
            if usable:
                self._show(app, "gps_restored", ui_message("GPS FIX RESTORED"), ui_message("Location available."), GREEN, 4)
            else:
                self._show(app, "gps_lost", ui_message("GPS FIX LOST"), ui_message("Logging paused."), AMBER, 7)

    def draw(self, c, top):
        """Keep keys and the footer available. The small HAT wraps the second line."""
        _, title, detail, color = self.notice
        width = c.image.width
        small = width == 128
        heading = font("bold", 10 if small else 13)
        body = font("ui", 9 if small else 11)
        lines = c.wrap(detail, width - 16, body)
        y = top + 2
        height = heading.size + 12 + len(lines) * (body.size + 3)
        c.rect((2, y, width - 3, y + height), fill=ALARM_FILL if color == RED else SURFACE,
               outline=color, radius=5, width=2)
        c.text((width // 2, y + 4), title, heading, color, width=width - 16, anchor="ma")
        for i, line in enumerate(lines):
            c.text_center(width // 2, y + 8 + heading.size + i * (body.size + 3), line, body, TEXT)
