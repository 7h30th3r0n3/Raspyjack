"""A short, explicit spectrum check. Recording and existing receiver sessions take priority."""

from quartermaster.aircraft import hackrf
from quartermaster.sdr import runner, spectrum
from quartermaster.ui import stick_screens
from quartermaster.ui.gfx import AMBER, GOLD, MUTED
from quartermaster.ui.screens import Details, Picker


class Spectrum(Details):
    refresh = 0.5

    def __init__(self):
        super().__init__("SPECTRUM")
        self.device = None
        self.band = "fm"
        self.job = None
        self._parsed = None
        self._peaks = []

    def hints(self, app):
        return [("OK", "Actions"), ("F/X", "Scroll"), ("Esc", "Back")]

    def actions(self, app):
        if self.job is not None and not self.job.over:
            return app.push(Picker("Spectrum", [("stop", "Stop scan", "")], None,
                                   lambda _: app.stick_tool().stop()))
        return app.push(Picker("Spectrum", [("scan", "Scan once", "Receive only, up to 8 s"),
                                            ("device", "Receiver", self.device["label"] if self.device else "Choose"),
                                            ("band", "Band", self.band)], None,
                               lambda key: self.choose(app, key)))

    def choose(self, app, key):
        if key == "scan":
            return self.begin(app)
        if key == "band":
            return app.push(Picker("Frequency band", [(key, name, "%d-%d MHz" % (low, high))
                                                      for key, name, low, high in spectrum.BANDS], self.band,
                                   lambda value: self.select("band", value)))
        found = spectrum.receivers()
        if not found:
            return app.toast("Connect an RTL-SDR or put the PortaPack in HackRF mode", AMBER, 5)
        return app.push(Picker("Receiver", [(n, item["label"], item["port"]) for n, item in enumerate(found)],
                               None, lambda n: self.select("device", found[n])))

    def select(self, key, value):
        setattr(self, key, value)
        self.job, self._parsed, self._peaks = None, None, []

    def begin(self, app):
        if stick_screens.scanning(app):
            return app.toast("Save and stop collection before a spectrum check", AMBER, 5)
        if app.sky is not None or app.lora is not None or getattr(app.hw, "sky_use", ""):
            return app.toast("Close the active radio session first", AMBER, 5)
        found = spectrum.receivers()
        if self.device is None:
            if len(found) != 1:
                return self.choose(app, "device")
            self.device = found[0]
        # Enumeration can change after unplugging. Use the current device's index, never a cached one.
        device = next((item for item in found if (item["port"], item["serial"], item["kind"]) ==
                       (self.device["port"], self.device["serial"], self.device["kind"])), None)
        if device is None:
            return app.toast("That receiver was unplugged. Choose it again.", AMBER, 5)
        rtl = [item for item in found if item["kind"] == "rtl"]
        serial = device.get("serial", "")
        if device["kind"] == "rtl" and len(rtl) > 1 and (not serial or
                sum(item["serial"] == serial for item in rtl) > 1 or
                (serial.isdecimal() and int(serial) < len(rtl))):
            return app.toast("Use one RTL-SDR or assign unique, unambiguous serial numbers", AMBER, 5)
        tool = app.stick_tool()
        name = "hackrf_sweep" if device["kind"] == "hackrf" else "rtl_power"
        binary = tool.find(name)
        if not binary:
            return app.toast("Install hackrf tools for HackRF support" if name == "hackrf_sweep" else
                             "Install rtl-sdr tools for this check", AMBER, 5)
        try:
            argv = spectrum.command(binary, device, self.band, app.cfg.get("sdr_ppm", 0))
        except ValueError as exc:
            return app.toast(str(exc), AMBER, 5)
        lease = None
        try:
            if device["kind"] == "hackrf":
                lease = hackrf.acquire(device["serial"])
        except (OSError, hackrf.Unavailable, ValueError) as exc:
            return app.toast(str(exc), AMBER, 5)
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
            return app.toast("Another SDR tool is still using the receiver", AMBER, 4)
        self.job, self._parsed, self._peaks = job, None, []
        self.device, self._scan_band = device, self.band

    def rows(self, app):
        job = self.job
        if job is not None and self._parsed != job.out:
            self._parsed = job.out
            self._peaks = spectrum.peaks(job.out, self._scan_band)
        rows = [("Receiver", self.device["label"] if self.device else "Choose in Actions"),
                ("Band", next(row[1] for row in spectrum.BANDS if row[0] == self.band)),
                ("", "Receive only. Collection takes priority.", MUTED)]
        if job is None:
            rows += [("", "OK: choose a receiver, a band, then Scan once."),
                     ("HackRF", "Use HackRF USB mode on a PortaPack H4M / H4M Pro."),
                     ("", "A powered hub may be needed alongside other USB radios.", MUTED)]
        else:
            state = "Scanning" if not job.over else "Stopped" if job.state == runner.STOPPED else "Complete"
            if job.over and (job.state == runner.FAILED or job.flooded):
                state = "Incomplete"
            if job.over and not self._peaks:
                state = "No samples"
            rows.append(("Status", state, GOLD if self._peaks else AMBER))
            if job.over and not self._peaks:
                rows.append(("", "Check USB mode, permissions, host tools and USB power. No measurement was made."))
            rows.append(("", "Relative dB; strongest bins, not device identities.", MUTED))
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
