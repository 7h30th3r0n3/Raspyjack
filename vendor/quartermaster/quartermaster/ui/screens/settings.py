"""Settings and the ignore list."""

import time

from quartermaster.system.language import message as ui_message
from quartermaster import __version__
from quartermaster.aircraft import hackrf
from quartermaster.alerts import recon
from quartermaster.online import accounts
from quartermaster.system import config, hardware
from quartermaster.ui.gfx import (AMBER, CONTENT_BOTTOM, FAINT, GOLD, LINE, MUTED, TEXT, W, font)
from quartermaster.ui.channel_priority import mode_help
from quartermaster.ui.screens.about import About, Updates
from quartermaster.ui.screens.base import TOP, ListMixin, Screen, empty_state, plural
from quartermaster.ui.screens.dialogs import Picker, TextInput
from quartermaster.ui.screens.uploads import Keys


def supported_alerts(app, names):
    return [name for name in names if name != "lorawan"] if app.square else names


class Settings(Screen, ListMixin):
    title = ui_message("SETTINGS")
    VISIBLE = 7
    WHILE_SCANNING = {key for section, entries in config.SECTIONS
                      if section in ("SCANNING", "DEEP SCAN", "LOGGING", "GPS")
                      for key, _, _, _ in entries} - {"ignore", "top_board_status"} | {"pi_hat", "scout_scan_band"}
    WHILE_RECON = {key for section, entries in config.SECTIONS if section == "DEEP SCAN"
                   for key, _, _, _ in entries} | {"pi_hat", "scout_scan_band", "radio_assignments", "wifi_channel_priority"}
    HELPER_EVERY = 5.0
    DEBUG_OVERRIDES = {"deep_scan_all": ui_message("All USB (debug)"), "deep_scan_adapter": ui_message("Auto (debug)"),
                       "deep_scan_plan": ui_message("All bands (debug)")}
    MONITOR_HELP = {False: ui_message("Normal scans; restore USB interfaces at stop."),
                    True: ui_message("Use your saved monitor adapter and listen pattern."),
                    "debug": ui_message("Each eligible USB sweeps all enabled bands. More CPU/power.")}
    PI_HELP = {"gps_source": ui_message("Auto finds a USB receiver or uses gpsd."),
               "country": ui_message("Nodes use the Wi-Fi channels allowed in this country."),
               "check_updates": ui_message("Checks GitHub for a newer DIY package."),
               "auto_upload": ui_message("Automatic sends finished logs whenever the Pi is online."),
               "alert_place": ui_message("Where alerts appear. Hold K3 for alert controls."),
               "power_guard": ui_message("Starts USB radios one by one and eases extra ones when power runs short, so the GPS "
                              "keeps going."),
               "adsb": ui_message("Auto listens when the selected receiver is plugged in. Aircraft go to WDGWars and Wardrift only."),
               "deep_scan": ui_message("Off: normal scans. On: saved monitor settings. Debug: each USB sweeps all bands; more CPU/power."),
               "deep_scan_all": ui_message("With USB monitor mode On, All USB listens with capable USB radios. "
                                "Auto keeps normal scans too."),
               "direct_scan": ui_message("USB adapters scan through the radio helper, not NetworkManager: fresher results."),
               "radio_tuning": ui_message("Power save off and full legal transmit power on USB adapters, put back after."),
               "drive_alerts": ui_message("Warns you about the devices you pick while you wardrive."),
               "drive_alert_again": ui_message("When a moving device may alert again. Fixed cameras alert once.")}

    def __init__(self, diy=False, *, updates=True, waveshare=False, cardputer=False):
        self.index, self.top = 1, 0
        self._helper = None
        self.items = []
        for section, entries in config.SECTIONS:
            if section == "WAVESHARE DIY" and not waveshare:
                continue
            self.items.append((None, section, None, ""))
            if not diy:
                for entry in entries:
                    self.items.append(entry)
                    if cardputer is True and entry[0] == "top_board_status":
                        self.items.append(("scout_status", ui_message("Scout Cap status"), None,
                                           ui_message("Check Scout factory firmware through the top connector or detached USB.")))
                        self.items.append(config.SCOUT_SCAN_SETTING)
                continue
            for key, label, choices, help_line in entries:
                if key in ("lora", "gps_power", "top_port", "top_usb", "top_board", "top_board_status", "top_module",
                           "usb_warn_ma", "system_clock") or \
                        (key == "check_updates" and not updates):
                    continue
                if key == "gps_source":
                    choices = [(value, name) for value, name in choices if value != "/dev/ttyS0"]
                self.items.append((key, label, choices, self.PI_HELP.get(key, help_line)))

    def hints(self, app):
        if self.items[self.index][2] is None:
            return [("OK", ui_message("Open")), ("F/X", ui_message("Move")), ("Esc", ui_message("Back"))]
        return [("OK", ui_message("Change")), ("Z/C", ui_message("Step")), ("F/X", ui_message("Move")), ("Esc", ui_message("Back"))]

    @staticmethod
    def value(app, key):
        if getattr(app, "companion_top_reserved", False) and key in ("top_usb", "top_board", "top_module"):
            return ui_message("Paused")
        if app.cfg.get("deep_scan") == "debug" and key in Settings.DEBUG_OVERRIDES:
            return Settings.DEBUG_OVERRIDES[key]
        if key == "adsb_hackrf_serial":
            serial = app.cfg.get(key, "")
            return "…" + serial[-8:] if serial else ui_message("Only connected HackRF")
        if key == "system_clock":
            from quartermaster.ui.screens.system_clock import clock_label
            return clock_label(app)
        if key in ("top_board_status", "scout_status", "radio_assignments"):
            return ui_message("Open")
        if key == "top_board":
            name = config.shown(key, app.cfg.get(key, "standard"))
            return name + (" *" if app.cfg.get(key, "standard") != app.top_board.selected else "")
        if key == "gps_power" and app.top_board.gps_enabled:
            return ui_message("Top board")
        if key == "top_module":
            if app.cfg.get("top_board") == "palpack":
                return ui_message("USB scanner")
            name = config.shown(key, app.cfg.get(key, "none"))
            return name + (" *" if app.cfg.get(key, "none") != app.top_board.module else "")
        if app.top_board.active and (key in ("top_usb", "top_port") or
                                     (key == "gps_source" and app.cfg.get(key) == "/dev/ttyS0" and
                                      not app.top_board.gps_enabled)):
            return ui_message("Paused")
        if app.top_board.gps_enabled and key == "gps_source" and app.cfg.get(key) == "/dev/ttyS0":
            return ui_message("PALPack GPIO")
        if key == "hg_status":
            return ui_message("Open")
        if key == "pi_hat":
            name = config.shown(key, app.cfg.get(key, "none"))
            active = "hg" if app.diy_hat is not None and app.diy_hat.enabled else "none"
            return name + (" *" if app.cfg.get(key, "none") != active else "")
        if key == "ignore":
            return plural(len(app.cfg.get("ignore", ())), "name")
        if key == "recon_categories":
            return ui_message("%d of %d") % (len(app.cfg.get(key, ())), len(recon.CATEGORIES))
        if key == "drive_alert_types":
            from quartermaster.alerts.drive_watch import TYPES
            names = supported_alerts(app, TYPES)
            return ui_message("%d of %d") % (sum(name in app.cfg.get(key, ()) for name in names), len(names))
        if key == "gps_source" and app.square and app.cfg.get(key) == "/dev/ttyS0":
            return "/dev/ttyS0"
        if key == "drive_alert_skip":
            return plural(len(app.cfg.get(key, ())), "device")
        if key == "drive_watch":
            count = len(app.cfg.get(key, ()))
            return "%d %s" % (count, "entry" if count == 1 else "entries")
        if key == "check_updates":
            return "v" + __version__
        if key == "keys":
            return ui_message("%d of 3 set") % len(accounts.ready(app.accounts()))
        if key in ("about", "diagnostics"):
            return ""
        if key == "my_sounds":
            from quartermaster.alerts import tones
            return plural(len(tones.my_tones()), "sound") if tones.my_tones() else ui_message("None")
        if key == "home_wifi":
            service = app.home_wifi()
            service.refresh()
            status = service.view.get("status") or {}
            return (status.get("ssid") or ui_message("Joined")) if status.get("state") == "connected" else ui_message("Not joined")
        return config.shown(key, app.cfg.get(key))

    def helper_words(self, app, key):
        """What the radio helper's state means for a Deep scan setting, when it is not ready; "" otherwise."""
        if key not in config.HELPER_SETTINGS or not app.cfg.get(key):
            return ""
        now = time.monotonic()
        if self._helper is None or now - self._helper[0] >= self.HELPER_EVERY:
            from quartermaster.radio import helper_client
            self._helper = (now,) + helper_client.state(app.cfg, diy=bool(app.square))
        state, words = self._helper[1], self._helper[2]
        return "" if state in ("ready", "off") else words

    def skip_headers(self, direction):
        for _ in range(len(self.items)):
            if self.items[self.index][0] is not None:
                return
            self.index = (self.index + direction) % len(self.items)

    def locked(self, app, key):
        """The mode that holds this setting until it stops, or ""."""
        if key == "wifi_channel_priority":
            if app._drive_waits or getattr(app.drive, "state", "") == "stopping":
                return ui_message("the wardrive")
            if getattr(app.recon, "state", "") == "stopping":
                return ui_message("Recon")
        if key in ("adsb_source", "adsb_hackrf_serial") and app.sky is not None:
            return ui_message("the aircraft viewer")
        if app.wardriving and key in self.WHILE_SCANNING:
            return ui_message("the wardrive")
        return ui_message("Recon") if app.recon_running and key in self.WHILE_RECON else ""

    def render(self, c, app):
        self.skip_headers(1)
        self.clamp(len(self.items), self.VISIBLE)
        for row, (key, label, choices, _) in enumerate(self.items[self.top:self.top + self.VISIBLE]):
            y = TOP + row * 15
            if key is None:
                c.text((11, y + 3), label, font("bold", 7), GOLD)
                c.line((16 + c.text_width(label, font("bold", 7)), y + 7, W - 12, y + 7), fill=LINE)
                continue
            selected = self.top + row == self.index
            if selected:
                c.select(y - 1, 14)
            value = self.value(app, key)
            value_width = min(128, c.text_width(value, font("mono", 9)))
            c.ui_text((11, y), label, font("ui", 10), FAINT if self.locked(app, key) else TEXT,
                      width=W - 42 - value_width)
            c.text_right(W - 22, y + 1, c.fit(value, 128, font("mono", 9)), font("mono", 9),
                         GOLD if selected else MUTED)
            c.text((W - 18, y - 1), "›", font("bold", 11), FAINT)
        self.scrollbar(c, len(self.items), self.VISIBLE, y1=TOP + self.VISIBLE * 15 - 2)
        key, _, _, help_text = self.items[self.index]
        helper = self.helper_words(app, key)
        if self.locked(app, key):
            help_text, color = ui_message("Stop %s to change this setting.") % self.locked(app, key), AMBER
        elif helper:
            help_text, color = ui_message("Helper: ") + helper, AMBER
        elif key == "wifi_channel_priority" and any(
                app.cfg.get(option) for option in ("deep_scan", "direct_scan", "radio_tuning")):
            help_text, color = ui_message("Monitor, Direct scans or Radio tuning is enabled"), AMBER
        elif key == "wifi_channel_priority":
            help_text, color = mode_help(app.cfg.get(key)), MUTED
        else:
            color = MUTED
        for i, line in enumerate(c.wrap(help_text, W - 20, font("ui", 9))[:2]):
            c.text((10, TOP + self.VISIBLE * 15 + 3 + i * 11), line, font("ui", 9), color)

    def handle(self, key, app):
        if key == "L" and not key.repeat:
            self.choose_language(app)
            return True
        if self.move(key, len(self.items), self.VISIBLE):
            self.skip_headers(-1 if key.name == "UP" else 1)
            self.clamp(len(self.items), self.VISIBLE)
            return True
        name, label, choices, _ = self.items[self.index]
        if name == "gps_source" and app.top_board.gps_enabled:
            choices = [(value, ui_message("PALPack GPIO") if value == "/dev/ttyS0" else text) for value, text in choices]
        if key.name not in ("ENTER", "LEFT", "RIGHT", "SPACE"):
            return super().handle(key, app)
        if key.repeat:
            return True
        if app.cfg.get("deep_scan") == "debug" and name in self.DEBUG_OVERRIDES:
            app.toast(ui_message("Choose USB monitor On or Off to use saved settings"), AMBER, 5)
            return True
        if name == "language":
            self.choose_language(app)
        elif name == "radio_assignments":
            from quartermaster.ui.screens.radio_assignments import RadioAssignments
            app.push(RadioAssignments())
        elif name == "system_clock":
            from quartermaster.ui.screens.system_clock import SystemClock
            app.push(SystemClock())
        elif name == "scout_status":
            if getattr(app, "cardputer", False) is True:
                from quartermaster.ui.scout_gpio import open_scout
                open_scout(app)
        elif name == "top_board_status":
            from quartermaster.ui.screens.topboard import TopBoardStatus
            app.push(TopBoardStatus())
        elif name == "hg_status":
            from quartermaster.ui.hg_screen import HGStatus
            app.push(HGStatus())
        elif name == "ignore":
            app.push(IgnoreList())
        elif name == "recon_categories":
            from quartermaster.ui.recon_screens import Categories
            app.push(Categories())
        elif name == "drive_alert_types":
            from quartermaster.ui.recon_screens import AlertTypes
            app.push(AlertTypes(app))
        elif name == "drive_watch":
            from quartermaster.ui.recon_screens import MyAlerts
            app.push(MyAlerts())
        elif name == "drive_alert_skip":
            from quartermaster.ui.recon_screens import SkipList
            app.push(SkipList())
        elif name == "check_updates":
            app.push(Updates())
            app.check_updates()
        elif name == "keys":
            app.push(Keys())
        elif name == "home_wifi":
            from quartermaster.ui.screens.homewifi import HomeWifi
            app.push(HomeWifi())
        elif name == "my_sounds":
            from quartermaster.ui.screens.sounds import MySounds
            app.push(MySounds())
        elif name == "about":
            app.push(About())
        elif name == "diagnostics":
            from quartermaster.ui.screens.performance import Diagnostics
            app.push(Diagnostics())
        elif name == "adsb_hackrf_serial" and not self.locked(app, name):
            choices = [("", ui_message("Only connected HackRF"), ui_message("Requires exactly one HackRF"))]
            choices += [(item["serial"], ui_message("HackRF …") + item["serial"][-8:], item["label"])
                        for item in hackrf.devices()]
            selected = app.cfg.get(name, "")
            if selected and selected not in {row[0] for row in choices}:
                choices.append((selected, "…" + selected[-8:] + ui_message(" (unplugged)"), ui_message("Saved receiver")))
            app.push(Picker(label, choices, selected, lambda value: app.change(name, value)))
        elif name == "deep_scan_adapter" and not self.locked(app, name):
            choices = [("auto", ui_message("Auto"), ui_message("Picks a spare adapter"))]
            for adapter in hardware.wifi_adapters():
                if adapter.get("external"):
                    choices.append((adapter["interface"], adapter["interface"], adapter.get("label", "")))
            app.push(Picker(label, choices, app.cfg.get(name), lambda value: app.change(name, value)))
        elif self.locked(app, name):
            app.toast(ui_message("Stop %s to change this") % self.locked(app, name), AMBER)
        elif key == "ENTER" and len(choices) > 2:
            descriptions = self.MONITOR_HELP if name == "deep_scan" else {}
            app.push(Picker(label, [(value, text, descriptions.get(value, "")) for value, text in choices], app.cfg.get(name),
                            lambda value: app.change(name, value)))
        else:
            values = [value for value, _ in choices]
            index = values.index(app.cfg[name]) if app.cfg.get(name) in values else 0
            app.change(name, values[(index + (-1 if key == "LEFT" else 1)) % len(values)])
        return True

    @staticmethod
    def choose_language(app):
        from quartermaster.system import language
        # English stays visible even when the selected translation is unfamiliar.
        title = "Language"
        options = [(code, native, "" if code == "en" else ui_message("Translation preview"))
                   for code, native in language.choices()]
        app.push(Picker(title, options, app.cfg.get("language", "en"),
                        lambda value: app.change("language", value), native_languages=True))


def entry_kind(entry):
    """What an entry of a list of names and addresses is."""
    return ui_message("address") if config.is_mac(entry) else ui_message("pattern") if "*" in entry or "?" in entry else ui_message("name")


class IgnoreList(Screen, ListMixin):
    title = ui_message("IGNORED NETWORKS")
    short_title = ui_message("IGNORED")
    VISIBLE = 7
    EMPTY = (ui_message("Nothing is ignored"), ui_message("To add a Wi-Fi name or MAC address, such as your home network or phone hotspot, "
             "hold K3 and choose Add. It still shows on screen but is never logged or uploaded."))

    def square(self, ui, c, app):
        """On a square HAT: the entries as a list, with what the list does under it. The 1.44 inch HAT leaves out
        what kind each entry is, so that an address fits whole."""
        entries = app.cfg.get("ignore", [])
        if not entries:
            ui.empty_state(c, *self.EMPTY)
            return ui_message("K2 back")
        self.clamp(len(entries), self.VISIBLE)
        ui.listing(c, [(entry, entry_kind(entry) if ui.large else "", MUTED) for entry in entries], self.index,
                   ui_message("Never logged or uploaded."))
        return ui_message("K3 actions · K2 back")

    def __init__(self):
        self.index = self.top = 0

    def hints(self, app):
        if not app.cfg.get("ignore", []):
            return [("A", ui_message("Add")), ("Esc", ui_message("Back"))]
        return [("A", ui_message("Add")), ("D", ui_message("Remove")), ("Esc", ui_message("Back"))]

    def render(self, c, app):
        entries = app.cfg.get("ignore", [])
        if not entries:
            empty_state(c, "wifi", ui_message("Nothing is ignored"),
                        ui_message("To add a Wi-Fi name or MAC address, such as your home network or phone hotspot, hold K3 "
                        "and choose Add. It still shows on screen but is never logged or uploaded.") if app.square else
                        ui_message("Press A to add a Wi-Fi name or MAC address, such as your home network or phone hotspot. "
                        "It still shows on screen but is never logged or uploaded."))
            return
        self.clamp(len(entries), self.VISIBLE)
        for row, entry in enumerate(entries[self.top:self.top + self.VISIBLE]):
            y = TOP + row * 16
            if self.top + row == self.index:
                c.select(y, 15)
            c.text((11, y + 2), entry, font("ui", 10), TEXT, width=W - 110)
            c.text_right(W - 14, y + 3, ui_message("address") if config.is_mac(entry) else ui_message("name"), font("mono", 9), MUTED)
        self.scrollbar(c, len(entries), self.VISIBLE)
        c.text((10, CONTENT_BOTTOM - 13), ui_message("Never logged or uploaded. Paste a long list from the phone setup page."),
               font("ui", 8), FAINT, width=W - 20)

    def handle(self, key, app):
        entries = list(app.cfg.get("ignore", []))
        self.clamp(len(entries), self.VISIBLE)
        if self.move(key, len(entries), self.VISIBLE):
            return True
        if key == "A":
            if len(entries) >= config.MAX_IGNORED:
                app.toast(ui_message("The list is full (%d entries)") % config.MAX_IGNORED, AMBER)
            else:
                app.push(TextInput(ui_message("Wi-Fi name or MAC address"), lambda value: app.ignore(value),
                                   hint=ui_message("Exactly as it is shown, capitals included."), limit=64))
        elif key == "D" and entries:
            entry = entries[self.index]
            app.confirm(ui_message("Stop ignoring it?"), ui_message("%s will be logged again.") % entry, ui_message("Remove"),
                        lambda: app.change("ignore", [item for item in entries if item != entry]))
        else:
            return super().handle(key, app)
        return True
