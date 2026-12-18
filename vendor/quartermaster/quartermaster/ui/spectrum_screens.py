"""A short, explicit spectrum check. Recording and existing receiver sessions take priority."""


from quartermaster.system.language import message as ui_message
from quartermaster.ui.status_text import status_message
from quartermaster.aircraft import hackrf
from quartermaster.sdr import runner, spectrum
from quartermaster.ui import stick_screens
from quartermaster.ui.gfx import AMBER, GOLD, MUTED
from quartermaster.ui.screens import Details, Picker


SPECTRUM_STATUSES = (
    ui_message('FM broadcast'),
    ui_message('The HackRF serial number is unavailable'),
)


def spectrum_words(value):
    return status_message(value, SPECTRUM_STATUSES + stick_screens.RECEIVER_STATUSES)

class Spectrum(Details):
    refresh = 0.5

    def __init__(self):
        super().__init__(ui_message("SPECTRUM"))
        self.device = None
        self.band = "fm"
        self.job = None
        self._parsed = None
        self._peaks = []

    def hints(self, app):
        return [("OK", ui_message("Actions")), ("F/X", ui_message("Scroll")), ("Esc", ui_message("Back"))]

    def actions(self, app):
        if self.job is not None and not self.job.over:
            return app.push(Picker(ui_message("Spectrum"), [("stop", ui_message("Stop scan"), "")], None,
                                   lambda _: app.stick_tool().stop()))
        return app.push(Picker(ui_message("Spectrum"), [("scan", ui_message("Scan once"), ui_message("Receive only, up to 8 s")),
                                            ("device", ui_message("Receiver"), self.device["label"] if self.device else ui_message("Choose")),
                                            ("band", ui_message("Band"), self.band)], None,
                               lambda key: self.choose(app, key)))

    def choose(self, app, key):
        if key == "scan":
            return self.begin(app)
        if key == "band":
            return app.push(Picker(ui_message("Frequency band"), [(key, spectrum_words(name), "%d-%d MHz" % (low, high))
                                                      for key, name, low, high in spectrum.BANDS], self.band,
                                   lambda value: self.select("band", value)))
        found = spectrum.receivers()
        if not found:
            return app.toast(ui_message("Connect an RTL-SDR or put the PortaPack in HackRF mode"), AMBER, 5)
        return app.push(Picker(ui_message("Receiver"), [(n, item["label"], item["port"]) for n, item in enumerate(found)],
                               None, lambda n: self.select("device", found[n])))

    def select(self, key, value):
        setattr(self, key, value)
        self.job, self._parsed, self._peaks = None, None, []

    def begin(self, app):
        if stick_screens.scanning(app):
            return app.toast(ui_message("Save and stop collection before a spectrum check"), AMBER, 5)
        if app.sky is not None or app.lora is not None or getattr(app.hw, "sky_use", ""):
            return app.toast(ui_message("Close the active radio session first"), AMBER, 5)
        found = spectrum.receivers()
        if self.device is None:
            if len(found) != 1:
                return self.choose(app, "device")
            self.device = found[0]
        # Enumeration can change after unplugging. Use the current device's index, never a cached one.
        device = next((item for item in found if (item["port"], item["serial"], item["kind"]) ==
                       (self.device["port"], self.device["serial"], self.device["kind"])), None)
        if device is None:
            return app.toast(ui_message("That receiver was unplugged. Choose it again."), AMBER, 5)
        rtl = [item for item in found if item["kind"] == "rtl"]
        serial = device.get("serial", "")
        if device["kind"] == "rtl" and len(rtl) > 1 and (not serial or
                sum(item["serial"] == serial for item in rtl) > 1 or
                (serial.isdecimal() and int(serial) < len(rtl))):
            return app.toast(ui_message("Use one RTL-SDR or assign unique, unambiguous serial numbers"), AMBER, 5)
        tool = app.stick_tool()
        name = "hackrf_sweep" if device["kind"] == "hackrf" else "rtl_power"
        binary = tool.find(name)
        if not binary:
            return app.toast(ui_message("Install hackrf tools for HackRF support") if name == "hackrf_sweep" else
                             ui_message("Install rtl-sdr tools for this check"), AMBER, 5)
        try:
            argv = spectrum.command(binary, device, self.band, app.cfg.get("sdr_ppm", 0))
        except ValueError as exc:
            return app.toast(spectrum_words(str(exc)), AMBER, 5)
        lease = None
        try:
            if device["kind"] == "hackrf":
                lease = hackrf.acquire(device["serial"])
        except (OSError, hackrf.Unavailable, ValueError) as exc:
            return app.toast(spectrum_words(str(exc)), AMBER, 5)
        job = runner.Job("spectrum", argv, spectrum.SECONDS, on_end=lease.close if lease is not None else None,
                         cancel=lambda: bool(stick_screens.scanning(app)))
        try:
            busy = tool.start(job)
        except BaseException:
            if lease is not None:
                lease.close()
            raise
        if busy:
            if lease is not None:
                lease.close()
            return app.toast(ui_message("Another SDR tool is still using the receiver"), AMBER, 4)
        self.job, self._parsed, self._peaks = job, None, []
        self.device, self._scan_band = device, self.band

    def rows(self, app):
        job = self.job
        if job is not None and self._parsed != job.out:
            self._parsed = job.out
            self._peaks = spectrum.peaks(job.out, self._scan_band)
        rows = [(ui_message("Receiver"), self.device["label"] if self.device else ui_message("Choose in Actions")),
                (ui_message("Band"), spectrum_words(next(row[1] for row in spectrum.BANDS if row[0] == self.band))),
                ("", ui_message("Receive only. Collection takes priority."), MUTED)]
        if job is None:
            rows += [("", ui_message("OK: choose a receiver, a band, then Scan once.")),
                     ("HackRF", ui_message("Use HackRF USB mode on a PortaPack H4M / H4M Pro.")),
                     ("", ui_message("A powered hub may be needed alongside other USB radios."), MUTED)]
        else:
            state = ui_message("Scanning") if not job.over else ui_message("Stopped") if job.state == runner.STOPPED else ui_message("Complete")
            if job.over and (job.state == runner.FAILED or job.flooded):
                state = ui_message("Incomplete")
            if job.over and not self._peaks:
                state = ui_message("No samples")
            rows.append((ui_message("Status"), state, GOLD if self._peaks else AMBER))
            if job.over and not self._peaks:
                rows.append(("", ui_message("Check USB mode, permissions, host tools and USB power. No measurement was made.")))
            rows.append(("", ui_message("Relative dB; strongest bins, not device identities."), MUTED))
            rows.extend(("%.3f MHz" % (hz / 1e6), "%.1f dB" % db) for hz, db in self._peaks)
        return rows

    def handle(self, key, app):
        if key == "ENTER" and not key.repeat:
            self.actions(app)
            return True
        return super().handle(key, app)

    def closed(self, app):
        if self.job is not None and not self.job.over:
            app.stick_tool().stop()
