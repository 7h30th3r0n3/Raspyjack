"""Listen, in Radio: one frequency heard through the speaker with an RTL-SDR stick. Presets for what is usually
worth hearing, tuning with the arrows, a squelch, a level, and recording to a WAV file. It opens the stick, so it
only plays while nothing else has it and no scan is running: a wardrive, Recon and a fox hunt come first."""

import time

from quartermaster.system.language import message as ui_message, join_messages
from quartermaster.ui.status_text import status_message
from quartermaster.sdr import listen, runner
from quartermaster.system import sticks
from quartermaster.ui import stick_screens
from quartermaster.ui.gfx import (AMBER, CONTENT_BOTTOM, FAINT, GOLD, GOLD_INK, GREEN, MUTED, RED, SURFACE_2, TEXT, W,
                                  font)
from quartermaster.ui.screens import TOP, Confirm, ListMixin, Picker, Screen, TextInput, empty_state, plural, \
    size_text, when

LISTEN_STATUSES = (
    ui_message('Starting'),
    ui_message('Tuning'),
    ui_message('Playing'),
    ui_message('Quiet, under the squelch'),
    ui_message('No speaker found. Listen cannot play'),
    ui_message('Listen needs numpy. Reinstall Quartermaster'),
    ui_message('The stick did not let go. Unplug it once if it stays busy'),
    ui_message('The stick was unplugged'),
    ui_message('The stick cannot tune to this frequency'),
    ui_message('The gain could not be set'),
    ui_message('The clock correction could not be set'),
    ui_message('Two sticks are plugged in. Listen chose one itself'),
    ui_message('Very strong signal. A lower gain sounds better'),
    ui_message('Storage is almost full (under 32 MB free)'),
    ui_message('Recording saved in quartermaster/listen'),
    ui_message('Receive only. What you may listen to, record or pass on differs by country.'),
    ui_message('%g dB'),
    ui_message('The stick could not be opened. Check it in Stick'),
    ui_message('Ch %d'),
    ui_message("This stick's tuner is not supported"),
    ui_message('USB has too little memory for the stick'),
    ui_message('The stick stopped sending. Unplug it and plug it in again'),
    ui_message('The radio stopped by itself. Start it again'),
    ui_message('The recording could not be saved'),
    ui_message('The clock is not set yet, so nothing is recorded'),
    ui_message('Nothing was heard, nothing saved'),
    ui_message('The recording was deleted, nothing saved'),
    ui_message('Recording saved, but some sound was lost'),
    ui_message('The radio program reported too many errors'),
    ui_message('The stick opened but sent nothing. Check it in Stick'),
    ui_message('The recording was cut short'),
    ui_message('Listen could not start: %s'),
    ui_message('it failed'),
    ui_message('The recording was cut short: %s'),
    ui_message('The recording could not be saved: %s'),
    ui_message('Recording saved at the longest length allowed'),
    ui_message('Recording saved. Storage is almost full'),
    ui_message('The recording is still being saved'),
    ui_message('Signal'),
    ui_message('Clarity'),
    ui_message('Sound'),
    ui_message('auto'),
    ui_message('FM radio'),
    ui_message('Air emergency'),
    ui_message('FRS and GMRS'),
    ui_message('CB radio'),
    ui_message('10 m ham radio'),
    ui_message('6 m ham radio'),
    ui_message('TV broadcast'),
    ui_message('Air navigation beacons'),
    ui_message('Airband'),
    ui_message('Air emergency channel'),
    ui_message('Weather satellites'),
    ui_message('2 m ham radio'),
    ui_message('Marine VHF'),
    ui_message('Marine channel 16, distress'),
    ui_message('Ship positions (AIS)'),
    ui_message('Weather radio'),
    ui_message('DAB digital radio'),
    ui_message('1.25 m ham radio'),
    ui_message('Military aircraft'),
    ui_message('315 MHz remotes and sensors'),
    ui_message('Emergency services (TETRA)'),
    ui_message('Weather balloons'),
    ui_message('Emergency beacons'),
    ui_message('70 cm ham radio'),
    ui_message('433 MHz remotes and sensors'),
    ui_message('PMR446 walkie-talkies'),
    ui_message('FRS and GMRS walkie-talkies'),
    ui_message('Mobile phones'),
    ui_message('868 MHz remotes and sensors'),
    ui_message('915 MHz remotes and sensors'),
    ui_message('Pagers'),
    ui_message('Aircraft positions (UAT)'),
    ui_message('Air traffic radar'),
    ui_message('Aircraft positions (ADS-B)'),
    ui_message('GPS (L2)'),
    ui_message('23 cm ham radio'),
    ui_message('Inmarsat satellites'),
    ui_message('GPS (L1)'),
    ui_message('Iridium satellites'),
)


def listen_words(value):
    return status_message(value, LISTEN_STATUSES + stick_screens.RECEIVER_STATUSES)

def volume_words(value):
    return {"low": ui_message("Low"), "medium": ui_message("Medium"), "high": ui_message("High")}.get(value, value)


AFTER = ui_message("Listen after it")
COLORS = {"good": GOLD, "warn": AMBER, "bad": RED}
RANGE = ui_message("Not a frequency a stick can tune (24 to 1766 MHz)")
NOT_STARTED = ui_message("The radio could not be started. Press OK to try again")
FOLDER = "listen"


def why_not(app):
    """Why Listen may not open the stick right now, or "" when it may."""
    return listen_words(listen.available()) or stick_screens.why_not(app, AFTER)


def value(app):
    """What the Listen entry of Radio says on the right, and its color."""
    if not stick_screens.plugged(app):
        return ui_message("No stick"), MUTED
    tool = getattr(app, "sticks", None)
    if tool is not None and tool.holder:
        # Listen only plays while its own screen is open, so whatever has the stick here is on its way out.
        return ui_message("Letting go"), AMBER
    return (ui_message("Unavailable"), AMBER) if why_not(app) else (ui_message("Ready"), GOLD)


def open_listen(app):
    """Open Listen. The first time, the rule that goes with listening is shown and has to be accepted."""
    missing = listen_words(listen.available())
    if missing:
        return app.toast(missing, AMBER, 5)
    if app.cfg.get("listen_told") is True:
        return app.push(ListenScreen(app))

    def accepted():
        app.change("listen_told", True)
        app.push(ListenScreen(app))
    return app.push(Confirm(ui_message("Listen"), ui_message("Listen never transmits. ") + listen_words(listen.RULE), ui_message("Continue"), accepted, default=1))


def length(seconds):
    seconds = int(seconds)
    return "%02d:%02d" % (seconds // 60, seconds % 60)


class ListenScreen(Screen):
    title = ui_message("LISTEN")
    refresh = 0.15

    def __init__(self, app):
        cfg = app.cfg
        self.country = cfg.get("country") or ""
        self.squelch = cfg.get("listen_squelch", 0)
        self.gain = cfg.get("listen_gain", -1)
        self.volume = cfg.get("listen_volume", "medium")
        self.band = listen.band(cfg.get("listen_band", ""), self.country)
        self.hz, self.mode, self.size = cfg.get("listen_hz", 0), cfg.get("listen_mode", listen.WFM), \
            cfg.get("listen_step", 0)
        if not self.hz:
            self.preset(listen.band("fm", self.country) or listen.bands(self.country)[0])
        elif self.band is not None and not self.band.low <= self.hz <= self.band.high:
            self.band = None
        self.size = self.size or (self.band.step if self.band else 0) or listen.default_step(self.mode, self.country)
        self.saved = self.settings()
        self.job = self.session = None
        self.gone = self.stopping = False
        self.failed = ""
        self.seen = 0
        self.begin(app, quiet=True)

    # What is listened to
    def settings(self):
        return {"listen_hz": self.hz, "listen_mode": self.mode, "listen_band": self.band.key if self.band else "",
                "listen_step": self.size, "listen_squelch": self.squelch, "listen_gain": self.gain,
                "listen_volume": self.volume}

    def preset(self, band):
        self.band, self.hz, self.mode = band, band.start, band.mode
        self.size = band.step or listen.default_step(band.mode, self.country)

    def want(self, app):
        ppm = app.cfg.get("sdr_ppm", 0)
        return listen.Want(self.hz, self.mode, self.gain, ppm if type(ppm) is int else 0, 0)

    def running(self):
        """The radio has the stick, playing or on its way out."""
        return self.job is not None and not self.job.over

    def playing(self):
        """The radio has the stick and was not asked to stop."""
        return self.running() and not self.stopping

    def retune(self, app):
        """Hand what is wanted now to the radio. The screen shows it at once; the stick follows in a moment."""
        self.failed = ""
        if self.playing():
            self.session.tune(self.want(app))

    # Starting and stopping
    def begin(self, app, quiet=False):
        self.failed = ""
        why = why_not(app)
        if why:
            return None if quiet else app.toast(why, AMBER, 4)
        tool = app.stick_tool()
        found = stick_screens.plugged(app)
        port = found[0]["port"]
        known = None
        try:
            known = sticks.found().get(port)
        except OSError:
            pass
        session = listen.Session(
            self.want(app), self.squelch, self.volume, folder=app.root / FOLDER,
            plugged=lambda: any(item["port"] == port for item in stick_screens.plugged(app)),
            serial=known.serial if known is not None else "", pi=bool(app.square))
        job = runner.Stream(listen.NAME, session.body, cancel=lambda: bool(stick_screens.scanning(app)))
        job.on_end = lambda: app.call_soon(lambda: self.ended(app, job))
        busy = tool.start(job)
        if busy and not tool.holder:
            busy = tool.start(job)      # it was let go between the two looks: once more, and never again and again
        if busy:
            if not tool.holder:
                # Nothing has the stick and it still cannot be handed over: there is nothing to wait for.
                self.failed = NOT_STARTED
                if not quiet:
                    app.toast(NOT_STARTED, AMBER, 4)
            elif not quiet:
                app.toast(stick_screens.LETTING_GO, AMBER, 3)
            else:
                # The stick is still being let go, by the Listen that was just left. Start after it.
                tool.stop(lambda: app.call_soon(lambda: None if self.gone or self.job is not None
                                                else self.begin(app, quiet=True)))
            return None
        self.job, self.session, self.seen, self.stopping = job, session, 0, False
        return None

    def stop(self, app):
        if self.running():
            self.stopping = True
            app.stick_tool().stop()

    def ended(self, app, job):
        """On the screen thread, once the radio let go of the stick."""
        if job is not self.job or self.gone:
            return
        self.tell(app)
        self.job, self.stopping = None, False
        self.failed = job.error
        scan = stick_screens.scanning(app)
        if scan and not job.error:
            app.toast(ui_message("%s comes first. Listen stopped") % scan, AMBER, 4)

    def tell(self, app):
        """Show what the radio told since the last look, once."""
        session = self.session
        if session is not None and session.told[0] != self.seen:
            self.seen, words, kind = session.told
            if words:
                app.toast(listen_words(words), COLORS.get(kind, AMBER), 4)

    def closed(self, app):
        self.gone = True
        self.stop(app)
        now = self.settings()
        if now != self.saved:
            # Saved once, on the way out: an arrow held down must not write the settings file for every step.
            app.cfg.update(now)
            app.change("listen_hz", self.hz)

    # Keys
    def hints(self, app):
        if self.playing():
            return [("Z/C", ui_message("Tune")), ("F/X", ui_message("Squelch")), ("R", ui_message("Rec")), ("O", ui_message("More")), ("Esc", ui_message("Back"))]
        return [("OK", ui_message("Listen")), ("P", ui_message("Presets")), ("O", ui_message("More")), ("Esc", ui_message("Back"))]

    def handle(self, key, app):
        name = key.name
        if name in ("LEFT", "RIGHT"):
            self.hz = listen.step(self.hz, self.size, 1 if name == "RIGHT" else -1, self.band)
            self.retune(app)
            return True
        if name in ("UP", "DOWN"):
            if self.mode == listen.WFM:
                if not key.repeat:
                    app.toast(ui_message("FM radio has no squelch"), MUTED, 3)
                return True
            self.squelch = max(0, min(listen.SQUELCH_MAX, self.squelch + (1 if name == "UP" else -1)))
            if self.session is not None:
                self.session.squelch = self.squelch
            return True
        if key.repeat:
            return name not in ("ESC", "BACKSPACE") or super().handle(key, app)
        if name == "ENTER":
            return self.act(app, "toggle")
        action = {"P": "presets", "M": "mode", "S": "step", "G": "gain", "V": "volume", "R": "record",
                  "L": "recordings", "O": "more"}.get(name)
        if action:
            return self.act(app, action)
        if key.char and (key.char.isdigit() or key.char == "."):
            return self.type(app, key.char)
        return super().handle(key, app)

    def act(self, app, action):
        if action in ("toggle", "stop", "listen"):
            # A list names what it does when it is opened; what plays may have changed by the time one is chosen.
            if self.running() and self.stopping:
                app.toast(stick_screens.LETTING_GO, AMBER, 3)
            elif self.running():
                if action != "listen":
                    self.stop(app)
            elif action != "stop":
                self.begin(app)
        elif action == "presets":
            options = [(band.key, listen_words(band.name), self.range(band)) for band in listen.bands(self.country)]
            app.push(Picker(ui_message("Presets"), options, self.band.key if self.band else None, lambda key: self.chose(app, key)))
        elif action == "type":
            self.type(app, "")
        elif action == "mode":
            self.mode = listen.MODES[(listen.MODES.index(self.mode) + 1) % len(listen.MODES)]
            self.retune(app)
            app.toast({listen.AM: ui_message("AM, as aircraft speak"), listen.NFM: ui_message("FM, as two-way radios speak"),
                       listen.WFM: ui_message("FM radio, as broadcast")}[self.mode], GOLD, 3)
        elif action == "step":
            if self.band is not None and self.band.channels:
                app.toast(ui_message("This preset goes by channels"), MUTED, 3)
            else:
                options = [(size, listen.STEP_WORDS[size], "") for size in listen.STEPS]
                app.push(Picker(ui_message("Step"), options, self.size, lambda size: setattr(self, "size", size)))
        elif action == "gain":
            options = [(gain, ui_message("Automatic") if gain < 0 else "%g dB" % (gain / 10.0),
                        ui_message("The tuner chooses") if gain < 0 else "") for gain in listen.GAINS]
            app.push(Picker(ui_message("Gain"), options, self.gain, lambda gain: self.set_gain(app, gain)))
        elif action == "volume":
            steps = list(listen.VOLUMES)
            self.volume = steps[(steps.index(self.volume) + 1) % len(steps)] if self.volume in steps else "medium"
            if self.session is not None:
                self.session.volume = self.volume
            app.toast(ui_message("Volume %s") % volume_words(self.volume).lower(), GOLD, 2)
        elif action in ("record", "record_on", "record_off"):
            if not self.playing():
                app.toast(ui_message("Nothing is playing to record"), MUTED, 3)
            else:
                self.session.record(action == "record_on" or (action == "record" and not self.session.recording))
        elif action == "recordings":
            app.push(Recordings(app.root / FOLDER,
                                lambda: self.session.recording_path if self.session is not None else None))
        elif action == "more":
            self.more(app)
        return True

    def more(self, app):
        """Every command in one list, for a device without the letter keys."""
        recording = self.playing() and self.session.recording
        options = [("stop", ui_message("Stop"), "") if self.playing() else ("listen", ui_message("Listen"), ""),
                   ("presets", ui_message("Presets"), listen_words(self.band.name) if self.band else ""),
                   ("type", ui_message("Type a frequency"), ""),
                   ("mode", ui_message("Mode"), listen_words(listen.MODE_WORDS[self.mode])),
                   ("step", ui_message("Step"), listen.STEP_WORDS.get(self.size, "")),
                   ("gain", ui_message("Gain"), listen_words(listen.gain_words(self.gain))),
                   ("volume", ui_message("Volume"), volume_words(self.volume)),
                   ("record_off", ui_message("Stop recording"), "") if recording else ("record_on", ui_message("Record"), ""),
                   ("recordings", ui_message("Recordings"), "")]
        app.push(Picker(ui_message("Listen"), options, None, lambda action: self.act(app, action)))

    @staticmethod
    def range(band):
        if len(band.channels) == 1:
            return "%s MHz" % listen.mhz_text(band.channels[0])
        if band.channels:
            return plural(len(band.channels), "channel")
        return ui_message("%g to %g MHz") % (band.low / 1e6, band.high / 1e6)

    def chose(self, app, key):
        band = listen.band(key, self.country)
        if band is not None:
            self.preset(band)
            self.retune(app)

    def set_gain(self, app, gain):
        self.gain = gain
        self.retune(app)

    def type(self, app, first):
        def typed(text):
            hz = listen.parse_mhz(text)
            if hz is None:
                app.toast(RANGE, AMBER, 4)
                return app.push(TextInput(ui_message("Frequency in MHz"), typed, initial=text[:10], limit=10, ok=ui_message("Tune")))
            self.hz = hz
            # A typed frequency takes the preset it lies in, so that the arrows step the way that preset does. A
            # preset of one channel is left out: the arrows would have nowhere to go.
            known = listen.bands(self.country)
            fits = [band for band in known if not band.channels and band.low <= hz <= band.high] or \
                   [band for band in known if len(band.channels) > 1 and hz in band.channels]
            if fits:
                self.band, self.mode = fits[0], fits[0].mode
                self.size = fits[0].step or listen.default_step(self.mode, self.country)
            else:
                self.band, self.mode = None, listen.guess(hz, self.country)
                self.size = listen.default_step(self.mode, self.country)
            return self.retune(app)
        app.push(TextInput(ui_message("Frequency in MHz"), typed, initial=first, limit=10, ok=ui_message("Tune")))
        return True

    # The screen
    def state(self, app, view):
        """What Listen is doing, in words, and their color."""
        if self.playing():
            if view.hz != self.hz or view.mode != self.mode:
                return listen_words(listen.STATE_WORDS[listen.TUNING]), GOLD
            if view.state == listen.PLAYING:
                return listen_words(listen.STATE_WORDS[view.state]), GREEN
            return listen_words(listen.STATE_WORDS.get(view.state, ui_message("Starting"))), MUTED if view.state == listen.QUIET else GOLD
        if self.running():
            return stick_screens.LETTING_GO, AMBER
        if self.failed:
            return listen_words(self.failed), RED
        why = why_not(app)
        if why:
            return why, AMBER
        tool = getattr(app, "sticks", None)
        if tool is not None and tool.holder:
            return stick_screens.LETTING_GO, AMBER
        return ui_message("Stopped"), MUTED

    def render(self, c, app):
        self.tell(app)
        running = self.playing()
        view = self.session.view if running else None
        live = view is not None and view.hz == self.hz and view.mode == self.mode
        # Top line: what band this is, and how it is listened to.
        name = listen_words(listen.title(self.hz, self.country, self.band))
        c.text((8, TOP - 1), name or ui_message("Free tuning"), font("bold", 10), GOLD if name else MUTED, width=W - 120)
        how = listen.MODE_TAGS[self.mode]
        if not (self.band is not None and self.band.channels):
            how += "  " + listen.STEP_WORDS.get(self.size, "")
        c.text_right(W - 8, TOP, how, font("mono", 8), MUTED)
        # The frequency, large.
        face = font("display", 24)
        number = listen.mhz_text(self.hz)
        width = c.text((8, TOP + 12), number, face, TEXT)
        c.text((14 + width, TOP + 26), "MHz", font("bold", 9), MUTED)
        mark = listen_words(listen.channel(self.hz, self.band, self.size))
        if mark:
            small = font("bold", 10)
            c.pill(W - 16 - int(c.text_width(mark, small)), TOP + 19, mark, small, GOLD_INK, GOLD)
        # A note from the radio, when it has one.
        note = listen_words(view.note) if live else ""
        if note:
            c.text((8, TOP + 44), note, font("ui", 9), AMBER, width=W - 16)
        # The level, with the squelch marked on it.
        caption = listen_words(listen.Chain.CAPTIONS[self.mode])
        level = view.level if live and view.state in (listen.PLAYING, listen.QUIET) else 0.0
        opened = live and view.open
        y, x0, x1 = TOP + 60, 62, W - 40
        c.text((8, y - 2), caption, font("ui", 9), MUTED)
        c.progress((x0, y, x1, y + 8), level, GREEN if opened else FAINT, SURFACE_2)
        if self.squelch and self.mode != listen.WFM:
            x = x0 + int((x1 - x0) * self.squelch / 10.0)
            c.line((x, y - 2, x, y + 10), fill=GOLD)
        c.text_right(W - 8, y - 2, "%d" % round(level * 100), font("mono", 9), TEXT if opened else MUTED)
        # The settings in one line.
        ppm = app.cfg.get("sdr_ppm", 0)
        parts = [ui_message("Squelch %s") % (ui_message("none") if self.mode == listen.WFM else self.squelch or ui_message("off")),
                 ui_message("Gain %s") % (listen_words(view.gain) if live and view.gain else listen_words(listen.gain_words(self.gain))),
                 ui_message("Volume %s") % volume_words(self.volume).lower()]
        if ppm:
            parts.append("%+d ppm" % ppm)
        c.text((8, TOP + 75), join_messages("   ", parts), font("mono", 8), MUTED, width=W - 16)
        # What it is doing.
        words, color = self.state(app, view)
        for i, line in enumerate(c.wrap(words, W - 16, font("ui", 9))[:2]):
            c.text((8, TOP + 88 + i * 11), line, font("ui", 9), color)
        if running and (self.session.recording or view.rec is not None):
            if int(time.monotonic() * 2) % 2 == 0:
                c.rect((W - 104, TOP + 91, W - 98, TOP + 97), fill=RED, radius=3)
            c.text_right(W - 8, TOP + 88, ui_message("Recording %s") % length(view.rec or 0), font("mono", 9), RED)

    def square(self, ui, c, app):
        """On a square HAT: the same, one under the other, in what fits its width."""
        self.tell(app)
        running = self.playing()
        view = self.session.view if running else None
        live = view is not None and view.hz == self.hz and view.mode == self.mode
        level = view.level if live and view.state in (listen.PLAYING, listen.QUIET) else 0.0
        opened = live and view.open
        line = ui.small.size + 3
        name = listen_words(listen.title(self.hz, self.country, self.band))
        y = ui.top + 2
        c.text((5, y), name or ui_message("Free tuning"), ui.small, GOLD if name else MUTED, width=ui.size - 10)
        y = ui.paragraph(c, listen.mhz_text(self.hz) + " MHz", y + line, TEXT, face=ui.bold)
        mark = listen_words(listen.channel(self.hz, self.band, self.size))
        if running and (self.session.recording or view.rec is not None):
            right, tint = ui_message("Rec ") + length(view.rec or 0), RED
        else:
            right, tint = "%d" % round(level * 100), TEXT if opened else MUTED
        c.text_right(ui.size - 5, y, right, ui.small, tint)
        c.text((5, y), listen.MODE_TAGS[self.mode] + ("  " + mark if mark else ""), ui.small, MUTED,
               width=ui.size - 14 - int(c.text_width(right, ui.small)))
        y += line + 1
        bar = 8 if ui.large else 5
        c.progress((5, y, ui.size - 5, y + bar), level, GREEN if opened else FAINT, SURFACE_2)
        if self.squelch and self.mode != listen.WFM:
            x = 5 + int((ui.size - 10) * self.squelch / 10.0)
            c.line((x, y - 2, x, y + bar + 2), fill=GOLD)
        words, color = self.state(app, view)
        y = ui.paragraph(c, words, y + bar + 4, color, face=ui.small)
        note = listen_words(view.note) if live else ""
        if note and y + line <= ui.bottom:
            ui.paragraph(c, note, y, AMBER, face=ui.small)
        return ui_message("OK stop · K3 actions") if running else ui_message("OK listen · K3 actions")


class Recordings(Screen, ListMixin):
    title = ui_message("RECORDINGS")
    VISIBLE = 6
    refresh = 2.0

    def __init__(self, folder, live=None):
        self.index = self.top = 0
        self.folder = folder
        # live(): the file that is being recorded to right now, or None. It is shown as such and never deleted.
        self.live = live or (lambda: None)

    def hints(self, app):
        if not self.entries():
            return [("Esc", ui_message("Back"))]
        return [("D", ui_message("Delete")), ("F/X", ui_message("Move")), ("Esc", ui_message("Back"))]

    def entries(self):
        return listen.recordings(self.folder)

    def render(self, c, app):
        entries = self.entries()
        if not entries:
            empty_state(c, "folder", ui_message("No recordings saved yet"),
                        ui_message("Record one while listening. It is kept in quartermaster/listen."))
            return
        self.clamp(len(entries), self.VISIBLE)
        live = self.live()
        c.text((11, TOP - 1), plural(len(entries), "recording"), font("bold", 7), FAINT)
        for line, entry in enumerate(entries[self.top:self.top + self.VISIBLE]):
            y = TOP + 10 + line * 17
            if self.top + line == self.index:
                c.select(y, 15)
            c.text((11, y + 2), when(entry["epoch"]), font("mono", 10), TEXT)
            c.text((124, y + 3), "%s %s" % (entry["mhz"], entry["mode"]), font("mono", 9), MUTED)
            if entry["path"] == live:
                c.text_right(W - 12, y + 3, ui_message("Recording"), font("mono", 9), RED)
                continue
            c.text_right(W - 12, y + 3, "%s  %s" % (length(entry["seconds"]), size_text(entry["size"])),
                         font("mono", 9), MUTED)
        self.scrollbar(c, len(entries), self.VISIBLE, y0=TOP + 10)
        c.text((11, CONTENT_BOTTOM - 14), ui_message("File: %s") % ("quartermaster/listen/" + entries[self.index]["name"]),
               font("ui", 8), FAINT, width=W - 22)

    def delete(self, app, entry):
        gone = listen.delete(entry)
        app.dirty = True
        app.toast(ui_message("Recording deleted") if gone else ui_message("The recording could not be deleted"), GOLD if gone else RED)

    def handle(self, key, app):
        entries = self.entries()
        self.clamp(len(entries), self.VISIBLE)
        if self.move(key, len(entries), self.VISIBLE):
            return True
        if key == "D" and entries and not key.repeat:
            entry = entries[self.index]
            if entry["path"] == self.live():
                app.toast(ui_message("Stop the recording first"), MUTED, 3)
                return True
            app.confirm(ui_message("Delete this recording?"), ui_message("%s is removed from the device.") % when(entry["epoch"]), ui_message("Delete"),
                        lambda: self.delete(app, entry), danger=True)
            return True
        return super().handle(key, app)
