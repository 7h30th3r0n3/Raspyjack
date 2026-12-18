"""CardputerZero date checks. GPS provides a comparison only."""

import time

from quartermaster.system.language import message as ui_message
from quartermaster.system.clock_health import fresh_gps_epoch, gps_discrepancy
from quartermaster.ui.gfx import AMBER, GOLD, GREEN, LINE, MUTED, SURFACE, TEXT, W, font
from quartermaster.ui.screens.base import TOP, Screen


def health(state, difference):
    if difference is not None:
        return "Check clock", AMBER
    if state.repairing:
        return "Enabling…", GOLD
    if state.busy and state.checked is None:
        return "Checking…", MUTED
    if state.ntp is False:
        return "Network time off", AMBER
    if state.synced is True:
        return "Synchronized", GREEN
    if state.synced is False:
        return "Unsynchronized", AMBER
    return "Status unknown", MUTED


def clock_label(app):
    return health(app.clock_health.status(), gps_discrepancy(app.gps.snapshot(), time.time()))[0]


def offset_words(seconds):
    magnitude = abs(seconds)
    for scale, unit in ((86400, "d"), (3600, "h"), (60, "min")):
        if magnitude >= scale:
            return "System %d %s %s GPS" % (magnitude // scale, unit, "ahead of" if seconds > 0 else "behind")


def recording(app):
    return app.wardriving or app.recon_running or app.fox_running or app._drive_waits or app.active_log() is not None


def guidance(state, difference, locked):
    if state.repairing:
        return "Asking the OS to enable network time…"
    if state.busy:
        return "Checking network time and synchronization…"
    if state.ntp is not True:
        if locked:
            return "Stop recording before enabling network time."
        if state.result in ("failed", "unavailable"):
            return "Request failed. Use Date & Time in OS settings."
        if state.result == "timeout":
            return "No reply. Press R to check again before retrying."
        if state.result == "requested":
            return "Request sent. Waiting for the OS to confirm."
        return "Connect to the internet, then press OK to enable NTP."
    if difference is not None:
        return "Check both dates against a trusted clock before uploading."
    if state.synced is True:
        return "Check the date, then retry any waiting upload in Logs."
    return "Check the internet connection. Press R to check again."


def utc(epoch):
    return time.strftime("%Y-%m-%d  %H:%M:%S", time.gmtime(epoch)) if epoch is not None else "No fresh GPS time"


class SystemClock(Screen):
    title = "SYSTEM CLOCK"

    def hints(self, app):
        state = app.clock_health.status()
        actions = [] if recording(app) or state.ntp is True or state.busy else [("OK", "Enable NTP")]
        return actions + [("R", "Recheck"), ("Esc", ui_message("Back"))]

    def render(self, c, app):
        state = app.clock_health.status()
        fix, now = app.gps.snapshot(), time.time()
        gps, difference = fresh_gps_epoch(fix), gps_discrepancy(fix, now)
        title, color = health(state, difference)
        c.text((11, TOP), title, font("bold", 12), color)
        if difference is not None:
            c.text_right(W - 11, TOP + 2, offset_words(difference), font("bold", 9), AMBER)
        c.rect((7, TOP + 22, W - 8, TOP + 94), fill=SURFACE, outline=LINE, radius=6)
        rows = (("Device UTC", utc(now)), ("GPS UTC", utc(gps)),
                ("Network time (NTP)", {True: ui_message("On"), False: ui_message("Off")}.get(state.ntp, "Unknown")),
                ("Synchronized", {True: ui_message("Yes"), False: ui_message("No")}.get(state.synced, "Unknown")))
        for index, (label, value) in enumerate(rows):
            y = TOP + 27 + index * 17
            c.text((15, y), label, font("ui", 10), MUTED)
            c.text_right(W - 15, y, value, font("monob", 10), TEXT)
        help_text = guidance(state, difference, recording(app))
        for i, line in enumerate(c.wrap(help_text, W - 22, font("ui", 10))[:2]):
            c.text((11, TOP + 100 + 13 * i), line, font("ui", 10), TEXT)

    def handle(self, key, app):
        if key not in ("ENTER", "R"):
            return super().handle(key, app)
        if key.repeat:
            return True
        service = app.clock_health
        state = service.status(refresh=key == "R")
        if key == "R":
            return True
        if recording(app):
            app.toast("Stop recording to enable network time", AMBER)
        elif state.busy:
            app.toast("Clock check in progress")
        elif state.ntp is True:
            app.toast("Network time is already on")
        else:
            def enable():
                if recording(app):
                    app.toast("Stop recording to enable network time", AMBER)
                elif not service.enable_network_time(confirmed=True):
                    app.toast("Unable to start. Press R to recheck", AMBER)

            app.confirm("Enable network time?", "Allow the OS to keep network time on and adjust the device clock? "
                        "GPS is for comparison only.", "Enable", enable)
        return True
