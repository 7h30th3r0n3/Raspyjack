"""Stick, in Radio: which RTL-SDR stick is plugged in, who is using it, a check that says whether it is healthy, and a
measurement of how far off its clock runs. The check and the measurement open the stick, so they only run while
nothing else has it and no scan is running: a wardrive, Recon and a fox hunt come first."""


from quartermaster.system.language import message as ui_message
from quartermaster.ui.status_text import status_message
from quartermaster.aircraft import adsb
from quartermaster.sdr import check, runner
from quartermaster.system import sticks
from quartermaster.ui.gfx import AMBER, GOLD, GREEN, MUTED, RED, TEXT
from quartermaster.ui.screens import Details, Picker

RECEIVER_STATUSES = (
    ui_message('Off in Settings'),
    ui_message('Not plugged in'),
    ui_message('rtl-sdr is missing. Reinstall Quartermaster'),
    ui_message('In use by another program'),
    ui_message('Running'),
    ui_message('Uses the aircraft program that already runs'),
    ui_message('It stopped. Trying again soon.'),
    ui_message('Ready. It listens in the next wardrive.'),
    ui_message('No permission yet. Restart the Cardputer once.'),
    ui_message('Restart the Cardputer once to use it'),
    ui_message('No permission yet. Restart the Pi once.'),
    ui_message('Restart the Pi once to use it'),
    ui_message('Choose a HackRF with a complete USB serial number'),
    ui_message('The selected HackRF is not plugged in or is not in HackRF USB mode'),
    ui_message('Choose one HackRF with a unique USB serial number'),
    ui_message('The HackRF lock directory is not owned and protected'),
    ui_message('hackrf_transfer does not advertise receive output on stdout'),
    ui_message('Use dump1090-fa with UC8 file input and raw stdout support'),
    ui_message('The decoder does not advertise the required stdin and raw stdout contract'),
    ui_message('Use the FlightAware dump1090-fa 2.4 MS/s decoder'),
    ui_message('HackRF gain must use the documented LNA and VGA steps'),
    ui_message('The HackRF lock is not a regular file'),
    ui_message('The SDR tool did not answer its capability check in time'),
    ui_message('Install compatible hackrf and dump1090-fa tools: %s'),
    ui_message('hackrf_transfer lacks the required receive options'),
    ui_message('The decoder could not confirm its version'),
    ui_message('HackRF aircraft receiver'),
    ui_message('This HackRF is already in use. Close its other session first'),
    ui_message('The receiver has not exited; its HackRF reservation is retained'),
    ui_message("The SDR tool's help exceeded its output limit"),
    ui_message('The aircraft receiver pipe failed (%s)'),
    ui_message('The SDR tool could not show its capabilities'),
    ui_message('The aircraft decoder ended (exit %d)'),
    ui_message('HackRF reception ended'),
    ui_message('The selected HackRF was unplugged or left HackRF USB mode'),
    ui_message('HackRF USB permission was denied. Check its udev rules'),
    ui_message('Another program is using this HackRF'),
    ui_message('HackRF reception stopped. Trying again soon'),
    ui_message('Could not start HackRF reception'),
    ui_message('Listening with HackRF (experimental)'),
    ui_message('Install hackrf and dump1090-fa for HackRF aircraft reception'),
    ui_message('HackRF reception ended (exit %d)'),
    ui_message('HackRF reception ended (exit %d); decoder exit %d'),
)


def receiver_words(value):
    return status_message(value, RECEIVER_STATUSES)

CHECK_STATUSES = (
    ui_message('Measuring. The first reading takes 15 seconds.'),
    ui_message('%d s'),
    ui_message('%s, %d gains to %g dB'),
    ui_message('Good. No samples lost in %s.'),
    ui_message('The stick runs %+d ppm off.'),
    ui_message('The stick has no tuner this system knows. It may be damaged.'),
    ui_message('The stick could not be opened. Unplug it, plug it in again and check once more.'),
    ui_message('The stick gave no samples. Unplug it, plug it in again and check once more.'),
    ui_message('The stick stopped answering while it was read. Unplug it, plug it in again and check once more.'),
    ui_message('The check ran on another stick, the one with serial %s. Unplug that one first.'),
    ui_message('The rtl-sdr on this system is too old for a Blog V4. It tunes this stick wrong.'),
    ui_message('Samples were lost %d times in %s. Use another USB port or a shorter cable, without a hub.'),
    ui_message('Good. Samples were lost once, right at the start, which is common and harmless.'),
    ui_message('Stopped before the first reading.'),
    ui_message('%+d ppm so far, from %d of %d readings'),
    ui_message('%+d ppm, but samples were lost, so it cannot be trusted.'),
    ui_message('%+d ppm is further off than a working stick runs.'),
    ui_message('%+d ppm after %d readings. Let it run for a minute to be sure.'),
    ui_message('%+d ppm, but it was still moving. Measure again.'),
    ui_message('%+d ppm after %d readings'),
)


def check_words(value):
    return status_message(value, CHECK_STATUSES + RECEIVER_STATUSES)


def tuner_words(result):
    if not result.tuner or not result.gains:
        return result.tuner
    return ui_message("%s, %d gains to %g dB") % (result.tuner, len(result.gains), result.gains[-1])


CHECK, MEASURE = "check", "measure"
COLORS = {check.OK: GREEN, check.WARN: AMBER, check.BAD: RED, "": TEXT}
LETTING_GO = ui_message("One moment. The stick is still being let go")       # the words of sky_ready, for the same wait
NO_STICK = ui_message("No RTL-SDR stick is plugged in")


def plugged(app):
    """The sticks on USB, as the hardware check last saw them."""
    return list(getattr(app.hw, "sdr", None) or [])


def scanning(app):
    """The scan that comes before any tool on the stick, as a sentence starts with it, or "" when none runs."""
    if app.wardriving:
        return ui_message("The wardrive")
    if app.recon_running:
        return ui_message("Recon")
    return ui_message("The fox hunt") if app.fox_running else ""


def why_not(app, after=ui_message("Check the stick after it")):
    """Why no tool may open the stick right now, or "" when one may. after: what to do once the scan is over."""
    if not plugged(app):
        return NO_STICK
    scan = scanning(app)
    if scan:
        return ui_message("%s comes first. %s") % (scan, after)
    if app.sky is not None:
        return ui_message("The aircraft viewer is using the stick")
    if getattr(app.hw, "sky_use", ""):
        return receiver_words(adsb.WORDS[adsb.BUSY])
    return ""


def value(app):
    """What the Stick entry of Radio says on the right, and its color."""
    found = plugged(app)
    if not found:
        return ui_message("No stick"), MUTED
    tool = getattr(app, "sticks", None)
    if tool is not None and tool.holder:
        return (ui_message("Checking"), GREEN) if tool.holder in (CHECK, MEASURE) else (ui_message("Letting go"), AMBER)
    return (ui_message("%d sticks") % len(found), MUTED) if len(found) > 1 else (ui_message("Plugged in"), MUTED)


class StickScreen(Details):
    refresh = 0.5

    def __init__(self, app):
        super().__init__(ui_message("STICK"))
        self.pick = 0
        self.facts, self._ports = {}, None
        self.checks, self.clocks = {}, {}
        self.job = self.kind = self.port = None
        self.gone = self.had = False
        self._parsed = (None, None)

    # What is plugged in
    def stick(self, app):
        """The stick this screen is about: (place in the list, what the hardware check says, what USB says)."""
        found = plugged(app)
        ports = tuple(item["port"] for item in found)
        if ports != self._ports:
            self.look(ports)
        if not found:
            return None, None, None
        self.pick = max(0, min(self.pick, len(found) - 1))
        return self.pick, found[self.pick], self.facts.get(found[self.pick]["port"])

    def look(self, ports):
        """Read what USB says about the sticks, and forget what was found out about a stick that is gone."""
        try:
            self.facts = sticks.found()
        except OSError:
            self.facts = {}
        self._ports = ports
        for kept in (self.checks, self.clocks):
            for port in [port for port in kept if port not in ports]:
                del kept[port]

    # The check and the measurement
    def running(self):
        return self.job is not None and not self.job.over

    def result(self):
        """What the running tool has told so far. Read again only when it said more."""
        job = self.job
        key = (id(job), len(job.out), len(job.said))
        if self._parsed[0] != key:
            self._parsed = (key, check.parse(job.out, job.said))
        return self._parsed[1]

    def begin(self, app, kind):
        why = why_not(app)
        if why:
            return app.toast(why, AMBER, 4)
        tool = app.stick_tool()
        binary = tool.find(check.BINARY)
        if not binary:
            return app.toast(receiver_words(adsb.WORDS[adsb.NO_TOOLS]), AMBER, 4)
        index, item, _ = self.stick(app)
        job = runner.Job(kind, check.command(binary, index, kind == MEASURE),
                         check.MEASURE_SECONDS if kind == MEASURE else check.CHECK_SECONDS,
                         cancel=lambda: bool(scanning(app)))
        job.on_end = lambda: app.call_soon(lambda: self.ended(app, job))
        if tool.start(job):
            return app.toast(LETTING_GO, AMBER, 3)
        self.job, self.kind, self.port = job, kind, item["port"]
        self.had = item["port"] in self.facts
        return None

    def ended(self, app, job):
        """On the screen thread, once the tool let go of the stick."""
        if job is not self.job or self.gone:
            return
        port, kind = self.port, self.kind
        self.job = self.kind = self.port = None
        ports = tuple(item["port"] for item in plugged(app))
        self.look(ports)
        known = self.facts.get(port)
        if port not in ports:
            return          # pulled out: there is no stick left to say anything about
        if job.state == runner.FAILED:
            found = (check.BAD, ui_message("The check could not be started: %s") % (job.error or ui_message("no reason given")), "")
            clock = found[:2] + (None,)
        elif self.had and port not in self.facts:
            found = (check.BAD, ui_message("The stick was unplugged before the check ended."), "")
            clock = found[:2] + (None,)
        else:
            result = check.parse(job.out, job.said)
            words = adsb.PI_WORDS if app.square else adsb.WORDS
            found = check.verdict(result, job.ran(job.ended), v4=sticks.v4(known),
                                  serial=known.serial if known is not None else None, words=words)
            found += (tuner_words(result),)
            clock = check.measured(result, False, words, serial=known.serial if known is not None else None)
            if known is not None and result.serial and result.serial != known.serial:
                found = found[:2] + ("",)       # the tuner of another stick is not this one's
            if job.state == runner.STOPPED and check.unsaid(result):
                # Ended before rtl_test had opened the stick: that says nothing about the stick.
                found = ("", ui_message("Stopped before it finished."), found[2])
                clock = ("", ui_message("Stopped before the first reading."), None)
            elif job.state == runner.STOPPED and kind == CHECK and found[0] == check.OK:
                found = ("", ui_message("Stopped before it finished."), found[2])
        if kind == CHECK:
            self.checks[port] = found
        else:
            self.clocks[port] = clock
            if found[2] and port not in self.checks:
                self.checks[port] = ("", ui_message("Not checked yet"), found[2])

    def correction(self, app):
        """Choose the correction the tools tune with: none, the one in use, or the one just measured."""
        _, item, _ = self.stick(app)
        now = app.cfg.get("sdr_ppm", 0)
        fresh = self.clocks.get(item["port"], (None, None, None))[2] if item else None
        options = [(0, ui_message("No correction"), "0 ppm")]
        if now:
            options.append((now, "%+d ppm" % now, ui_message("In use now")))
        if fresh is not None and fresh not in (0, now):
            options.append((fresh, "%+d ppm" % fresh, ui_message("Measured just now")))

        def chosen(ppm):
            app.change("sdr_ppm", ppm)
            app.toast(ui_message("Correction: %+d ppm") % ppm if ppm else ui_message("No correction"), GOLD, 3)
        app.push(Picker(ui_message("Correction"), options, now, chosen))

    # The screen
    def hints(self, app):
        found = plugged(app)
        hints = []
        if self.running():
            hints.append(("T" if self.kind == CHECK else "M", ui_message("Stop")))
        elif found and not why_not(app):
            hints += [("T", ui_message("Check")), ("M", ui_message("Measure"))]
        if not self.running():
            hints.append(("S", ui_message("Correct")))
            if len(found) > 1:
                # With this many keys the footer has no room left for the scroll keys, which work all the same.
                return hints + [("Z/C", ui_message("Stick")), ("Esc", ui_message("Back"))]
        return hints + [("F/X", ui_message("Scroll")), ("Esc", ui_message("Back"))]

    def handle(self, key, app):
        if key.repeat and key.name in ("T", "M", "S", "LEFT", "RIGHT"):
            return True
        if key.name in ("T", "M"):
            kind = CHECK if key.name == "T" else MEASURE
            if self.running():
                if kind == self.kind:
                    app.stick_tool().stop()
            else:
                self.begin(app, kind)
            return True
        if key.name == "S" and not self.running():
            self.correction(app)
            return True
        if key.name in ("LEFT", "RIGHT") and not self.running() and len(plugged(app)) > 1:
            self.pick = (self.pick + (1 if key.name == "RIGHT" else -1)) % len(plugged(app))
            self.top = 0
            return True
        return super().handle(key, app)

    def closed(self, app):
        self.gone = True
        if self.running():
            app.stick_tool().stop()

    def state(self, app):
        """Who has the stick: (words, color)."""
        if self.running():
            seconds = int(self.job.ran(app.stick_tool().clock()))
            return (ui_message("Checking, %d s") if self.kind == CHECK else ui_message("Measuring, %d s")) % seconds, GREEN
        tool = getattr(app, "sticks", None)
        if tool is not None and tool.holder:
            return ui_message("Letting go"), AMBER
        if app.wardriving:
            return (ui_message("The wardrive listens with it"), GREEN) if app.drive.aircraft is not None else \
                (ui_message("Not used in this wardrive"), MUTED)
        if app.sky is not None:
            return ui_message("The aircraft viewer listens with it"), GREEN
        if getattr(app.hw, "sky_use", ""):
            return receiver_words(adsb.WORDS[adsb.BUSY]), AMBER
        return ui_message("Free"), GOLD

    def rows(self, app):
        index, item, known = self.stick(app)
        ppm = app.cfg.get("sdr_ppm", 0)
        saved = (ui_message("Correction"), "%+d ppm" % ppm if ppm else ui_message("None"), TEXT if ppm else MUTED)
        if item is None:
            return [(ui_message("Stick"), ui_message("Not plugged in"), MUTED),
                    ("", ui_message("Plug an RTL-SDR stick into USB. It shows here within a few seconds."), MUTED), saved]
        many = len(plugged(app))
        name = sticks.model(known) if known is not None else item.get("label") or "RTL-SDR"
        rows = [(ui_message("Stick"), ui_message("%s (%d of %d)") % (name, index + 1, many) if many > 1 else name)]
        if known is not None:
            rows.append((ui_message("Serial"), known.serial or ui_message("None"), TEXT if known.serial else MUTED))
        rows.append(("USB", ui_message("Port %s, %s") % (item["port"], item["usb_id"]), MUTED))
        if sticks.tv_driver(known):
            rows.append((ui_message("Driver"), ui_message("The TV driver has it and steps aside for a tool"), MUTED))
        rows.append((ui_message("In use"),) + self.state(app))
        port = item["port"]
        found, clock = self.checks.get(port), self.clocks.get(port)
        if self.running() and self.port == port:
            result = self.result()
            if self.kind == CHECK:
                found = ("", ui_message("Reading samples"), tuner_words(result))
            else:
                clock = check.measured(result, True)
                if port not in self.checks and tuner_words(result):
                    found = ("", ui_message("Not checked yet"), tuner_words(result))
        if found is None:
            rows.append((ui_message("Check"), ui_message("Not checked yet"), MUTED))
        else:
            rows.append((ui_message("Check"), check_words(found[1]), COLORS.get(found[0], TEXT) if found[1] != "Not checked yet" else MUTED))
            if found[2]:
                rows.append((ui_message("Tuner"), found[2]))
        if clock is None:
            rows.append((ui_message("Clock"), ui_message("Not measured yet"), MUTED))
        else:
            rows.append((ui_message("Clock"), check_words(clock[1]), COLORS.get(clock[0], TEXT)))
        rows.append(saved)
        return rows
