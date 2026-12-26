"""The live wardrive and the summary shown when it ends."""

import time

from quartermaster.system.language import message as ui_message
from quartermaster.system.language import join_messages
from quartermaster.aircraft import adsb
from quartermaster.logbook import wigle
from quartermaster.logbook.tracker import BLE, BT, WIFI
from quartermaster.lora import mesh, sx1262
from quartermaster.online import uploads
STARTING = ui_message("Bluetooth discovery is starting")   # never sent by the stock scanner; kept for older saved summaries
from quartermaster.ui.gfx import (AMBER, BAND_COLOR, BG, CONTENT_BOTTOM, CYAN, FAINT, GOLD, GREEN, MUTED,
                                  RED, SURFACE, TEXT, W, clock, font, rssi_color)
from quartermaster.ui.screens.base import TOP, Screen, fmt_rssi, plural
from quartermaster.ui.wifi_text import network_title


SECURITY_COLOR = {"OPEN": RED, "WEP": RED, "WPA": AMBER, "OWE": CYAN}


def quiet_usb_estimate(app, load):
    """Only the Cardputer's estimated load advisory can wait. Leave Power guard and hub warnings alone."""
    if not load or not load.get("over") or getattr(app, "square", None):
        return False
    ma = load.get("ma")
    threshold = getattr(app, "cfg", {}).get("usb_warn_ma")
    return (threshold == 1500 and getattr(app.display, "profile", "cardputer") == "cardputer"
            and type(ma) is int and 1000 < ma <= threshold)


def gps_text(fix):
    if fix.get("valid"):
        text = "%.5f, %.5f" % (fix["latitude"], fix["longitude"])
        if fix.get("satellites"):
            text += ui_message("  %d sats") % fix["satellites"]
        return text
    if fix.get("source", "none") == "none":
        return ui_message("No GPS found")
    return ui_message("Searching for a fix")


def radio_name(app):
    """The LoRa cap, or the USB LoRa stick in use by its name."""
    return getattr(app.cap, "label", "LoRa cap")


def gps_help(app):
    if app.square or not getattr(getattr(app, "cap", None), "cardputer", True):
        return ui_message("Plug in a USB GPS or connect a receiver through gpsd.")
    return ui_message("Plug in a USB GPS, the LoRa cap or a Grove GPS.")


def gps_wait(app, s):
    """What the GPS is doing while a wardrive waits for its first usable fix, and what to do about it."""
    fix = s["gps"]
    source = fix.get("source", "none")
    satellites = fix.get("satellites")
    plugged = [port for port in app.hw.gps_ports if port.get("kind") == "usb" and port.get("likely")]
    if app.cfg.get("gps_source") == "off":
        return ui_message("GPS is off in Settings"), ui_message("Turn it on in Settings to log.")
    if source != "none":
        if s["gps_weak"]:
            detail = ui_message("%s: fix too weak (HDOP %.1f)") % (source, fix["hdop"])
        elif fix.get("valid"):
            old = (fix.get("age_seconds") or 0) > wigle.FIX_MAX_AGE
            return ui_message("%s: fix %s") % (source, ui_message("too old") if old else ui_message("not usable yet")), \
                ui_message("Waiting for a current position and time.")
        elif satellites:
            detail = ui_message("%s: %s in view") % (source, plural(satellites, "satellite"))
        else:
            detail = ui_message("%s: searching for satellites") % source
        return detail, ui_message("Give it a clear view of the sky.")
    if plugged:
        return plugged[0]["label"] + ui_message(" found"), ui_message("Waiting for it to send a position.")
    return ui_message("No GPS found"), gps_help(app)


class Wardrive(Screen):
    title = ui_message("WARDRIVE")
    refresh = 0.25
    NEXT = {"all": "wifi", "wifi": "ble", "ble": "all"}
    LABEL = {"all": ui_message("All"), "wifi": "Wi-Fi", "ble": ui_message("Bluetooth")}
    KINDS = {"all": None, "wifi": (WIFI,), "ble": (BLE, BT)}
    BANNER_Y = TOP + 59

    def __init__(self, app):
        self.filter = app.cfg.get("live_list", "all")
        # A LoRa wardrive: mesh nodes alone, so the screen counts and lists those.
        self.lora_only = bool(getattr(app.drive, "lora_only", False))
        self._nodes, self._nodes_at = [], None
        if self.lora_only:
            self.title = ui_message("LORA WARDRIVE")

    def hints(self, app):
        if app.drive is not None and app.drive.waiting:
            hints = [("OK", ui_message("Stop")), ("Esc", ui_message("Menu"))]
        elif self.lora_only:
            hints = [("OK", ui_message("Stop + save")), ("Esc", ui_message("Menu"))]
        else:
            hints = [("OK", ui_message("Stop + save")), ("Tab", self.LABEL[self.filter]), ("Esc", ui_message("Menu"))]
        if app.drive is not None and app.drive.watch is not None:
            hints.insert(2, ("A", ui_message("Alerts")))
            if app.drive.watch.quiet_left() > 0:
                hints.insert(3, ("Q", ui_message("End quiet")))
        return hints

    @staticmethod
    def waiting(c, app, s, y):
        """The drive has not had a usable fix yet: the timer, the counters and the log start with the first one."""
        c.rect((4, y, W - 4, y + 43), fill=SURFACE, radius=5)
        c.rect((4, y, 7, y + 43), fill=AMBER, radius=1)
        on = int(time.monotonic() * 2) % 2 == 0
        c.draw.ellipse((14, y + 7, 22, y + 15), fill=AMBER if on else SURFACE, outline=AMBER)
        c.text((28, y + 2), ui_message("Waiting for GPS fix"), font("display", 16), AMBER, width=W - 40)
        detail, hint = gps_wait(app, s)
        c.text((14, y + 21), detail, font("ui", 10), TEXT, width=W - 26)
        c.text((14, y + 32), hint, font("ui", 8), MUTED, width=W - 26)

    @staticmethod
    def warning(app, s):
        fix = s["gps"]
        if s["error"]:
            return s["error"], RED
        waiting = s.get("waiting_for_fix")
        if s.get("log_without_fix", "off") != "off" and not s.get("gps_usable", fix.get("valid")):
            return ui_message("No usable GPS fix. Keeping local records only."), AMBER
        if not waiting and not fix.get("valid"):
            if fix.get("source", "none") == "none":
                return ui_message("No GPS found. Logging pauses until one has a fix."), AMBER
            return ui_message("GPS fix lost. Logging pauses until it is back."), AMBER
        if not waiting and s["gps_weak"]:
            return ui_message("GPS fix is too weak. Logging waits for a better one."), AMBER
        if s.get("lora_only"):
            if s.get("lora") is None:
                return ui_message("Waiting for the %s. Nothing is logged yet.") % radio_name(app), AMBER
            if s["lora"].get("state") == mesh.REMOVED:
                return ui_message("%s removed. Logging pauses until it is back.") % radio_name(app), AMBER
        errors = ["%s: %s" % (a["interface"], a["error"]) for a in s["adapters"] if a.get("error")]
        if errors:
            return errors[0], AMBER
        if app.hw.stalled and not s.get("lora_only"):
            return ui_message("%s is not starting. See Hardware.") % app.hw.stalled[0]["label"], AMBER
        parked = (s.get("power") or {}).get("parked")
        if parked:
            return ui_message("%s paused to save USB power. Use a powered hub.") % parked[0], AMBER
        if s["ble_error"] and s["ble_error"] != STARTING:     # a scan starting again is not a problem to show
            return s["ble_error"], AMBER
        if not app.square and (s.get("lora") or {}).get("state") == mesh.FAILED:
            return ui_message("The %s stopped listening. See Hardware.") % radio_name(app), AMBER
        if not app.square and s.get("lora") is not None and not app.cfg.get("country_set"):
            return ui_message("LoRa uses the %s band. Set your country in Settings.") % sx1262.region_name(
                app.cfg.get("country", "US")), AMBER
        return None

    @staticmethod
    def notices(app, s):
        """Say once what the power guard did, and that alerts have no speaker to play on."""
        if app.recording_alerts.notice or app._battery_notice:
            return  # Wait until the notice can actually be seen.
        drive, watch = app.drive, s.get("watch")
        guard, notice = drive.guard, (s.get("power") or {}).get("notice")
        if notice and guard is not None and guard.said != notice["id"]:
            guard.said = notice["id"]
            if notice.get("kind") != "over" or not quiet_usb_estimate(app, s["power"].get("load")):
                app.toast(notice["text"], AMBER, 6)
        if watch and watch["speaker"] is False and not drive.watch.speaker_said and time.monotonic() >= app.toast_until:
            drive.watch.speaker_said = True
            app.toast(ui_message("No speaker found: alerts show on screen only"), AMBER, 5)

    def render(self, c, app):
        drive = app.drive
        if drive is None:
            return
        s = drive.status()
        if s.get("lora_only"):
            return self.render_lora(c, app, s)
        waiting = s["waiting_for_fix"]
        y = TOP - 1
        x = 4
        if waiting:
            self.waiting(c, app, s, y)
        else:
            # The status line puts GPS and Wi-Fi problems first, so a stopped Bluetooth scan shows on its own counter.
            stopped = s.get("ble_error") and s["ble_error"] != STARTING
            # Nodes scan Bluetooth on their own radios, so they can keep the count moving while this one is stopped.
            off = ui_message("BT: NODES ONLY") if s.get("ble_nodes") else ui_message("BLUETOOTH OFF")
            ble = (off, s["ble"], AMBER) if stopped else (ui_message("BLUETOOTH"), s["ble"], CYAN)
            counters = ((ui_message("WI-FI"), s["wifi"], GOLD), ble, (ui_message("LOGGED"), s["rows"], GREEN))
            for i, (label, value, color) in enumerate(counters):
                cx = 4 + i * 105
                c.rect((cx, y, cx + 101, y + 43), fill=SURFACE, radius=5)
                c.text((cx + 6, y + 2), label, font("ui", 8), MUTED)
                text = "{:,}".format(value)
                size = 30 if len(text) <= 5 else 24 if len(text) <= 6 else 19
                c.put((cx + 6, y + 41), text, font("display", size), color, "ls")
        y += 46
        node_text, small = ui_message("Nodes %d") % s.get("active_nodes", 0), font("ui", 8)
        node_left = W - 4 - c.text_width(node_text, small)
        c.text_right(W - 4, y + 1, node_text, small, CYAN if s.get("active_nodes") else MUTED)
        row_right = node_left - 8
        band_texts = [(band, ui_message("%s GHz %d") % (band, s["bands"].get(band, 0)))
                      for band in (() if waiting else ("2.4", "5", "6"))]
        # Keep all three counts intact even after a long drive. Optional badges
        # use the room left over; the active node counter always has its place.
        for size in (8, 7, 6):
            band_font = font("monob", size)
            if x + sum(int(c.text_width(text, band_font)) + 12 for _, text in band_texts) <= row_right:
                break
        for band, text in band_texts:
            x += c.pill(x, y, text, band_font, BG, BAND_COLOR[band],
                        height=11) + 4

        def badge(text, color):
            nonlocal x
            f = font("monob", 8)
            if x + int(c.text_width(text, f)) + 12 <= row_right:
                x += c.pill(x, y, text, f, BG, color, height=11) + 4

        watch = s.get("watch")
        from quartermaster.ui.recon_screens import BANNER_H, BANNER_TOP, banner_y, drive_alert, quiet_text
        quiet = quiet_text(drive.watch)
        badges = []
        if quiet:
            badges.append(("Q " + quiet, MUTED))
        elif watch and watch["alerts"]:
            badges.append(("!%d" % watch["alerts"], RED if watch["urgent"] else AMBER))
        deep = s.get("deep")
        if deep and deep.get("monitor"):
            flock = (deep.get("counts") or {}).get("flock", 0)
            many = len(deep.get("listeners") or ())
            badges.append(("DEEP" + ("x%d" % many if many > 1 else "") + (" F%d" % flock if flock else ""), GOLD))
        self.notices(app, s)
        extra = []
        if s.get("aircraft") is not None:
            extra.append((ui_message("%d aircraft") % s["aircraft"],
                          (s.get("adsb") or {}).get("state") in (adsb.RUNNING, adsb.SYSTEM)))
        if s.get("mesh") is not None:
            extra.append((ui_message("%d mesh") % s["mesh"], (s.get("lora") or {}).get("state") == mesh.LISTENING))
        nodes = sum(1 for a in s["adapters"] if a.get("method") in ("node", "scout"))
        radios = [plural(count, word) for count, word in ((len(s["adapters"]) - nodes, "radio"), (nodes, "node"))
                  if count]
        radios = join_messages(" + ", radios) or ui_message("0 radios")
        needed = sum(int(c.text_width(text, small)) + 8 for text, _ in extra)
        badges_width = sum(int(c.text_width(text, font("monob", 8))) + 12 for text, _ in badges)
        if x + badges_width + int(c.text_width(radios, small)) + needed + 2 > row_right:
            # Keep aircraft, mesh, alert and Deep scan status visible when the
            # band totals are large; they share a second compact row.
            y += 14
            x, row_right = 4, W - 4
        for text, color in badges:
            badge(text, color)
        if row_right - int(c.text_width(radios, small)) - needed < x + 2:
            radios = plural(len(s["adapters"]), "radio")
        if row_right - int(c.text_width(radios, small)) >= x + 2:
            c.text_right(row_right, y + 1, radios, small, MUTED)
        right = row_right - 8 - int(c.text_width(radios, small))
        for text, fine in extra:
            if right - c.text_width(text, small) < x + 2:
                break
            c.text_right(right, y + 1, text, small, MUTED if fine else AMBER)
            right -= int(c.text_width(text, small)) + 8
        y += 14
        bottom = CONTENT_BOTTOM
        if app.screen is self and drive_alert(app) is not None:
            if banner_y(app, self) == BANNER_TOP:
                bottom = BANNER_TOP - 2
            else:
                y = self.BANNER_Y + BANNER_H + 3
        warning = self.warning(app, s)
        if warning:
            text, f = warning[0], font("ui", 9)
            if app.hw.stalled and c.text_width(text, f) > W - 10:
                label = app.hw.stalled[0]["label"]
                text = text.replace(label, label.split(" (")[0], 1)
            c.text((5, y - 1), text, f, warning[1], width=W - 10)
            y += 12
        if waiting:
            c.text_center(W // 2, y + 4, ui_message("Radios are warming up. Nothing is counted yet."), font("ui", 9), MUTED)
            c.text_center(W // 2, y + 17, ui_message("The timer, the counters and the log start at the fix."), font("ui", 9),
                          MUTED)
            return
        devices = drive.tracker.recent(max(0, (bottom - y) // 13), self.KINDS[self.filter])
        for device in devices:
            wifi = device.kind == WIFI
            c.tag(4, y + 1, (device.band or "?") if wifi else "BT", BAND_COLOR.get(device.band, GOLD) if wifi else CYAN,
                  21)
            name = network_title(device.name, getattr(device, "previous_name", ""), device.mac) if wifi else \
                device.name or device.mac
            c.text((29, y), name, font("ui", 10), FAINT if device.ignored else TEXT if device.name else MUTED,
                   width=150)
            if device.ignored:
                c.text((184, y + 1), ui_message("IGNORED"), font("monob", 8), FAINT)
            elif wifi:
                c.text((184, y + 1), device.security, font("monob", 8), SECURITY_COLOR.get(device.security, MUTED))
                c.text_right(248, y + 1, "ch%s" % (device.channel or "?"), font("mono", 8), MUTED)
            c.text_right(W - 24, y + 1, fmt_rssi(device.rssi) if device.rssi is not None else "", font("mono", 8),
                         rssi_color(device.rssi))
            c.signal_bars(W - 20, y + 1, device.rssi, rssi_color(device.rssi))
            y += 13
        if not devices:
            c.text_center(W // 2, y + 14, ui_message("Listening…"), font("ui", 11), MUTED)

    def render_lora(self, c, app, s):
        """A LoRa wardrive: the mesh nodes and packets heard, and the nodes latest first."""
        from quartermaster.lora import session
        from quartermaster.ui import lora_screens
        from quartermaster.ui.recon_screens import BANNER_H, BANNER_TOP, banner_y, drive_alert, quiet_text
        drive = app.drive
        live, lora, waiting = drive.mesh, s.get("lora") or {}, s["waiting_for_fix"]
        listening = live is not None and lora.get("state") == mesh.LISTENING
        y, x = TOP - 1, 4
        if waiting:
            self.waiting(c, app, s, y)
        else:
            for i, (label, value, color) in enumerate(((ui_message("MESH NODES"), s.get("mesh") or 0, GREEN),
                                                       (ui_message("PACKETS"), lora.get("packets", 0), CYAN))):
                cx = 4 + i * 158
                c.rect((cx, y, cx + 154, y + 43), fill=SURFACE, radius=5)
                c.text((cx + 6, y + 2), label, font("ui", 8), MUTED)
                text = "{:,}".format(value)
                size = 30 if len(text) <= 7 else 24
                c.put((cx + 6, y + 41), text, font("display", size), color, "ls")
        y += 46
        watch = s.get("watch")
        quiet = quiet_text(drive.watch)
        if quiet:
            x += c.pill(x, y, "Q " + quiet, font("monob", 8), BG, MUTED, height=11) + 4
        elif watch and watch["alerts"]:
            x += c.pill(x, y, "!%d" % watch["alerts"], font("monob", 8), BG, RED if watch["urgent"] else AMBER,
                        height=11) + 4
        self.notices(app, s)
        detail, small = lora.get("detail", ""), font("ui", 8)
        if detail and W - 4 - int(c.text_width(detail, small)) >= x + 2:
            c.text_right(W - 4, y + 1, detail, small, MUTED if lora.get("state") == mesh.LISTENING else AMBER)
        y += 14
        bottom = CONTENT_BOTTOM
        if app.screen is self and drive_alert(app) is not None:
            if banner_y(app, self) == BANNER_TOP:
                bottom = BANNER_TOP - 2
            else:
                y = self.BANNER_Y + BANNER_H + 3
        warning = self.warning(app, s)
        if warning:
            c.text((5, y - 1), warning[0], font("ui", 9), warning[1], width=W - 10)
            y += 12
        if waiting:
            if listening:
                c.text_center(W // 2, y + 4, ui_message("The %s is listening. Nothing is counted yet.") % radio_name(app),
                              font("ui", 9), MUTED)
                y += 13
            c.text_center(W // 2, y + 4, ui_message("The timer, the counters and the log start at the fix."), font("ui", 9),
                          MUTED)
            return
        if live is None:
            return
        now = time.monotonic()
        if self._nodes_at is None or now - self._nodes_at >= 1.0:      # sorted once a second, not on every frame
            self._nodes, self._nodes_at = session.nodes(live, 12), now
        shown = self._nodes[:max(0, (bottom - y) // 17)]
        for node in shown:
            lora_screens.LoraScreen.node_row(c, y, node, live.now())
            y += 17
        if not self._nodes and listening:
            c.text_center(W // 2, y + 14, ui_message("Listening…"), font("ui", 11), MUTED)

    def handle(self, key, app):
        if key in ("ENTER", "S"):
            app.ask_stop_wardrive()
        elif self.lora_only and key.name in ("TAB", "LEFT", "RIGHT"):
            pass                                            # one list: nothing to switch between
        elif key == "A" and app.drive is not None and app.drive.watch is not None:
            from quartermaster.ui.recon_screens import DriveAlerts
            app.push(DriveAlerts())
        elif key == "Q" and not key.repeat and app.drive is not None and app.drive.watch is not None:
            from quartermaster.ui.recon_screens import toggle_quiet
            toggle_quiet(app)
        elif key.name in ("TAB", "LEFT", "RIGHT"):
            if not key.repeat:
                self.filter = self.NEXT[self.filter]
        else:
            return super().handle(key, app)
        return True


class Summary(Screen):
    def __init__(self, status):
        self.s = status
        saved = status["log"] or status.get("aircraft_log") or status.get("mesh_log") or status.get("local_log")
        self.title = ui_message("WARDRIVE SAVED") if saved and not status["failed"] else ui_message("WARDRIVE ENDED")

    def hints(self, app):
        again = ui_message("New LoRa drive") if self.s.get("lora_only") else ui_message("New wardrive")
        send = [("U", ui_message("Upload now"))] if not self.s.get("local_log") or self.s["log"] or \
            self.s.get("aircraft_log") or self.s.get("mesh_log") else []
        return [("Esc", ui_message("Menu")), ("L", ui_message("Logs"))] + send + [("W", again)]

    @property
    def saved(self):
        """The log the wardrive saved, or ""."""
        s = self.s
        return s["log"] or s.get("aircraft_log") or s.get("mesh_log") or s.get("local_log") or ""

    def rows(self):
        """What the wardrive found and where it is saved, as (label, value)."""
        s = self.s
        files = s.get("files", 0)
        saved = self.saved
        if s.get("lora_only"):
            nothing = ui_message("Nothing") if s["failed"] else ui_message("Nothing: GPS never had a fix") if s.get("waiting_for_fix") \
                else ui_message("Nothing: no mesh node was heard")
            return [(ui_message("Mesh nodes"), "{:,}".format(s.get("mesh") or 0)),
                    (ui_message("Packets heard"), "{:,}".format((s.get("lora") or {}).get("packets", 0))),
                    (ui_message("Time"), ui_message("No fix") if s.get("waiting_for_fix") else clock(s["elapsed"])),
                    (ui_message("Saved as"), saved.rsplit("/", 1)[-1][14:29] if saved else nothing)]
        rows = [(ui_message("Wi-Fi networks"), "{:,}".format(s["wifi"])), (ui_message("Bluetooth devices"), "{:,}".format(s["ble"])),
                ("2.4 / 5 / 6 GHz", "%d / %d / %d" % tuple(s["bands"].get(b, 0) for b in ("2.4", "5", "6"))),
                (ui_message("WiGLE / local rows"), "{:,} / {:,}".format(s["rows"], s["local_rows"])) if s.get("local_rows") else
                (ui_message("WiGLE rows"), "{:,}".format(s["rows"])),
                (ui_message("Time"), ui_message("No fix") if s.get("waiting_for_fix") else clock(s["elapsed"])),
                (ui_message("Saved as"), (saved.rsplit("/", 1)[-1][14:29] + (ui_message("  +%d more") % (files - 1) if files > 1 else ""))
                 if saved else ui_message("Nothing") if s["failed"] else ui_message("Nothing: GPS never had a fix"))]
        sky, heard = s.get("aircraft"), s.get("mesh")
        if sky is not None and heard is not None:
            rows.insert(2, (ui_message("Aircraft / mesh nodes"), "{:,} / {:,}".format(sky, heard)))
        elif sky is not None or heard is not None:
            rows.insert(2, (ui_message("Aircraft") if heard is None else ui_message("Mesh nodes"), "{:,}".format(sky if heard is None
                                                                                         else heard)))
        return rows

    def render(self, c, app):
        s = self.s
        saved = self.saved
        rows = self.rows()
        step = 17 if len(rows) <= 6 else 15
        if s["failed"]:
            c.text((8, TOP - 1), s["failed"], font("ui", 9), RED, width=W - 16)
        for i, (label, value) in enumerate(rows):
            y = TOP + (12 if s["failed"] else 0) + i * step
            c.text((8, y), label, font("ui", 10), MUTED)
            c.text_right(W - 8, y, value, font("bold", 10), TEXT if label != "Saved as" or saved else AMBER)
            c.line((8, y + 14, W - 8, y + 14))
        if s["failed"]:
            return
        text, color = self.sentence(app)
        c.text((8, TOP + 106), text, font("ui", 9), color, width=W - 16)

    def sentence(self, app):
        """Where the saved log goes next, as (text, color)."""
        s = self.s
        saved = self.saved
        status = app.upload_status()
        sites = [info["name"] for service, info in status["services"].items()
                 if info["configured"] and service in uploads.sites(saved)]
        if s.get("local_log") and not (s["log"] or s.get("aircraft_log") or s.get("mesh_log")):
            text, color = ui_message("Local recording saved. Unlocated data is never uploaded."), AMBER
        elif s.get("waiting_for_fix"):
            text, color = ui_message("Start again once the GPS has a fix."), AMBER
        elif not saved and s.get("lora_only"):
            text, color = ui_message("No mesh node was heard, so nothing was saved."), MUTED
        elif not saved:
            text, color = ui_message("A GPS fix is needed before rows can be logged."), MUTED
        elif not sites:
            text, color = (ui_message("Add your upload keys under Settings > Keys.") if app.square
                           else ui_message("Press K to add your upload keys.")), AMBER
        elif not status["auto"]:
            text, color = (ui_message("Automatic uploads are off. Hold K3 and choose Upload now.") if app.square
                           else ui_message("Automatic uploads are off. Press U to send it.")), MUTED
        else:
            text, color = ui_message("Uploading to %s.") % ", ".join(sites), GREEN
        return text, color

    def handle(self, key, app):
        if key == "L":
            app.open("Logs")
        elif key == "U":
            app.upload_now()
        elif key == "K":
            app.open("Keys")
        elif key == "W":
            app.start_wardrive(lora_only=bool(self.s.get("lora_only")))
        elif key in ("ESC", "BACKSPACE", "ENTER"):
            app.home()
        else:
            return False
        return True
