"""Hardware: every radio, GPS and node, with what each is doing and why one is not working."""

import os
import re

from quartermaster.system.language import message as ui_message
from quartermaster.system.language import count_message, join_messages
from quartermaster.aircraft import adsb, hackrf
from quartermaster.lora import mesh, sx1262
from quartermaster.nodes.esp32 import NOT_PLUGGED
from quartermaster.system import hardware, powerguard, radio_choices, wifi_health
from quartermaster.ui.gfx import (AMBER, BAND_COLOR, BG, CONTENT_BOTTOM, CYAN, FAINT, GOLD, GREEN, LINE,
                                  MUTED, SURFACE, TEXT, W, font)
from quartermaster.ui.screens.base import TOP, Screen, plural
from quartermaster.ui.screens.nodes import board_name, channels_text, default_name, link_text, old_firmware
from quartermaster.ui.screens.wardrive import gps_help, gps_text, quiet_usb_estimate


class Hardware(Screen):
    title = ui_message("HARDWARE")
    VISIBLE = 5

    def __init__(self):
        # top remains the selected card for the one-card DIY display and its controls.
        self.top = 0
        self.offset = 0

    def selectable_radio(self, app):
        """Choose the focused physical host radio; activity guards live in the picker."""
        cards = self.cards(app)
        card = cards[min(self.top, len(cards) - 1)] if cards else {}
        radio = card.get("radio")
        return radio

    def hints(self, app):
        hints = [("OK", ui_message("Choose"))] if self.selectable_radio(app) is not None else []
        if sky_ready(app)[0]:
            hints.append(("A", ui_message("Aircraft")))
        return hints + [("F/X", ui_message("Scroll")), ("Esc", ui_message("Back"))]

    def cards(self, app):
        scanning, status = {}, app.drive.status() if app.wardriving else None
        if status is not None:
            scanning = {a["interface"]: a for a in status["adapters"]}
        cards = []
        for item in app.hw.stalled:
            title, detail = hardware.stall_words(item)
            cards.append({"tag": "!", "color": AMBER, "title": title, "edge": AMBER, "detail": detail,
                          "detail_color": AMBER})
        deep = status.get("deep") if status is not None else None
        if status is None and app.recon_running:
            scanning = {a["interface"]: a for a in app.recon.radio_status()}
            if app.recon.deep is not None:
                deep = app.recon.deep.status()
        source = app.drive if status is not None else app.recon if app.recon_running else None
        get_priority = getattr(source, "_channel_priority_status", None)
        priority = get_priority() if callable(get_priority) else {}
        priority = priority if isinstance(priority, dict) else {}
        monitor = (deep or {}).get("monitor")
        guard = (status or {}).get("power") or {}
        parked = set(guard.get("parked") or ()) | set((deep or {}).get("paused") or ())
        listeners = {item["interface"]: item for item in (deep or {}).get("listeners") or ()}
        originals = {item["original"] for item in listeners.values()}
        if monitor is not None:
            originals.add(monitor.get("original"))
        joining = set((deep or {}).get("joining") or ())
        for adapter in app.hw.adapters:
            live = scanning.get(adapter["interface"])
            if monitor is not None and adapter["interface"] == monitor.get("interface"):
                cards.append(self.monitor_card(monitor, deep, live))
                continue
            if adapter["interface"] in listeners:
                cards.append(self.listen_card(listeners[adapter["interface"]]))
                continue
            if adapter["interface"] in originals:
                continue
            card = {"tag": "USB" if adapter["external"] else "INT", "color": GOLD if adapter["external"] else MUTED,
                    "title": "%s  %s" % (adapter["interface"], adapter["label"]), "bands": adapter["bands"],
                    "right": adapter["band_label"], "radio": adapter}
            if adapter["interface"] in parked:
                card.update(detail=ui_message("Paused to save USB power"), detail_color=AMBER, right="")
            elif adapter["interface"] in (status or {}).get("wifi_recovery_blocked", ()):
                card.update(detail=ui_message("Recovery") + ": " + ui_message("Waiting"),
                            detail_color=AMBER, bands=(), right="")
            elif adapter["interface"] in joining:
                card.update(detail=ui_message("Starts listening in a moment"), right="")
            elif live and live.get("error"):
                from quartermaster.ui.screens.radio_assignments import scan_error_words
                card.update(bands=(), detail=scan_error_words(live["error"]), detail_color=AMBER, right="")
            elif wifi_health.words(adapter.get("wifi_health", {})):
                # Inventory can observe a new block while the worker is still
                # finishing its previous scan. Old success is not current health.
                from quartermaster.ui.screens.radio_assignments import scan_error_words
                card.update(bands=(), detail=scan_error_words(wifi_health.words(adapter["wifi_health"])),
                            detail_color=AMBER, right="")
            elif live:
                card["right"] = count_message(live.get("sweeps") or 0, "%d scan return", "%d scan returns")
                if live.get("active_policy") in ("auto-highband", "selected-bands", "popular-full", "popular-priority",
                                                 "popular-pending", "shared-idle", "shared-pending", "shared-waiting"):
                    card["bands"] = live.get("active_bands", ())
                if live.get("active_policy") == "shared-idle":
                    card.update(detail=ui_message("No channels assigned"), bands=(), right="")
                elif live.get("active_policy") in ("shared-pending", "shared-waiting"):
                    from quartermaster.ui.channel_priority import phase_words
                    progress = phase_words(priority) if priority.get("policy") == "shared" and priority.get("phase") in (
                        "preparing", "expanding", "settling", "recovering", "restoring") else ui_message("Applying channel shares")
                    card.update(detail=progress, bands=(), right="")
                elif live.get("scan_outcome") == "aborted":
                    card.update(detail=ui_message("Last scan aborted; any results kept"), detail_color=AMBER,
                                bands=(), right="")
                elif live.get("scan_outcome") == "deadline":
                    card.update(detail=ui_message("Last scan wait expired; any results kept"), detail_color=AMBER,
                                bands=(), right="")
            elif not adapter["bands"]:
                card.update(detail=ui_message("No usable bands reported"), detail_color=AMBER, right="")
            if deep is not None and not card.get("detail"):
                card.update(self.deep_words(adapter, deep, monitor))
            assigned = radio_choices.choice(app.cfg, adapter)
            if assigned != "auto":
                if assigned == "off":
                    card["bands"] = ()
                    if not card.get("detail"):
                        card.update(detail=ui_message("Disabled for wardrive and Recon"), right="")
                else:
                    # Requested bands are not evidence of an active scan. Pending,
                    # failed and recovery states retain their own explanations.
                    active = live and not card.get("detail")
                    card["bands"] = (live.get("active_bands", live.get("bands", ()) if assigned == "all" else ())
                                     if active else ())
                    if not card.get("detail") and not card["bands"]:
                        from quartermaster.ui.screens.radio_assignments import assignment_words
                        card.update(detail=ui_message("Requested: %s") % assignment_words(radio_choices.label(assigned)),
                                    right=ui_message("Waiting") if status is not None or app.recon_running else "")
            if not card.get("detail") and assigned != "off":
                from quartermaster.ui.wifi_availability import hint
                unavailable = hint(adapter)
                if unavailable:
                    card.update(detail=unavailable, detail_color=AMBER, availability_hint=True)
            cards.append(card)
        if app.cfg.get("wifi_channel_priority", "auto") in ("auto", "popular", "coordinated", "shared"):
            from quartermaster.ui.channel_priority import hardware_detail, phase_words, recovery_badge, shared_ready, state_words
            interface = priority.get("interface", "")
            interface = interface if isinstance(interface, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,15}", interface) else ""
            active = shared_ready(priority) if priority.get("policy") == "shared" else priority.get("state") == "active"
            explained = active or bool(priority.get("failure_phase")) or priority.get("policy") in ("coordinated", "shared") or \
                priority.get("reason") == "Preparing popular channels; ordinary scans continue"
            cards.append({"tag": "WIFI", "color": GOLD, "title": ui_message("Channel priority") +
                          (" · " + interface if interface else ""),
                          "right": recovery_badge(priority) or (phase_words(priority) if active and not (
                              priority.get("policy") == "shared" and priority.get("independent_participant_count")) else ""),
                          "detail": hardware_detail(priority) if source and explained else state_words(priority.get("state")) if source else
                                    ui_message("Starts with the next wardrive or Recon."),
                          "detail_color": GOLD if active else AMBER if source else MUTED})
        shown = {a["interface"] for a in app.hw.adapters}
        if deep is not None and monitor is not None and monitor.get("interface") not in shown:
            cards.append(self.monitor_card(monitor, deep, scanning.get(monitor.get("interface"))))
        for name, item in listeners.items():
            if name not in shown and (monitor is None or name != monitor.get("interface")):
                cards.append(self.listen_card(item))
        card = self.deep_card(app, deep)
        if card is not None:
            cards.append(card)
        cards.extend(self.power_cards(app, guard))
        from quartermaster.ui.scout_gpio import hardware_card
        scout = hardware_card(app)
        if scout is not None:
            cards.append(scout)
        known = app.nodes.known()
        blocks = getattr(app.hw, "gh0st_bt_blocks", None)
        if not app.hw.adapters and not any(node["connected"] for node in known):
            cards.append({"tag": "WIFI", "color": AMBER, "title": ui_message("No Wi-Fi adapter found"),
                          "detail": ui_message("Plug in a USB Wi-Fi adapter any time.") if blocks is not None else
                                    ui_message("Bluetooth still scans. Plug in a USB adapter any time.")})
        cards.extend(self.node_card(node) for node in known)
        for node in app.nodes.found():
            cards.append({"tag": "NEW", "color": GOLD, "title": ui_message("New node found  ") + default_name(node),
                          "detail": ui_message("Add it under Node > My nodes.")})
        for card in (self.aircraft_card(app, status), self.lora_card(app, status)):
            if card is not None:
                cards.append(card)
        fix = app.gps.snapshot()
        source = fix.get("source", "none")
        plugged = [port for port in app.hw.gps_ports if port.get("kind") == "usb" and port.get("likely")]
        if app.cfg.get("gps_source") == "off":
            title, detail = ui_message("GPS is off in Settings"), ui_message("Rows cannot be logged without a position.")
        elif source != "none":
            title, detail = source, gps_text(fix) if fix.get("valid") else ui_message("No fix yet. It needs a view of the sky.")
        elif plugged:
            title, detail = plugged[0]["label"] + ui_message(" found"), ui_message("Waiting for it to send a position.")
        else:
            title, detail = ui_message("No GPS found"), gps_help(app)
        cards.append({"tag": "GPS", "color": GREEN if fix.get("valid") else AMBER, "title": title, "detail": detail,
                      "right": ui_message("HDOP %.1f") % fix["hdop"] if fix.get("valid") and isinstance(
                          fix.get("hdop"), (int, float)) else ""})
        bt_choices = radio_choices.bluetooth_options(app.cfg)
        bt_eligible = radio_choices.bluetooth_names(app.hw.bluetooth, app.cfg.get("ble_source", "auto"), bt_choices)
        for radio in app.hw.bluetooth or [None]:
            if blocks is not None:
                cfg = dict(app.cfg, ble_source="auto") if bt_choices else app.cfg
                cards.append(self.gh0st_bluetooth_card(radio, cfg, blocks))
            elif radio is None:
                cards.append({"tag": "BT", "color": AMBER, "title": ui_message("No Bluetooth adapter found"),
                              "detail": ui_message("Bluetooth devices cannot be logged.")})
            else:
                cards.append({"tag": "BT", "color": CYAN, "title": "%s  %s" % (radio["name"], radio["label"]),
                              "detail": ui_message("Bluetooth scanning is enabled") if app.cfg.get("ble", True)
                              else ui_message("Bluetooth scan is off in Settings")})
            if radio is not None:
                cards[-1]["radio"] = radio
                assigned = radio_choices.choice(app.cfg, radio)
                if bt_choices and app.cfg.get("ble", True) and radio["name"] not in (blocks or {}):
                    if assigned == "off":
                        cards[-1].update(detail=ui_message("Disabled for wardrive and Recon"), color=MUTED)
                    elif radio["name"] not in bt_eligible:
                        cards[-1].update(detail=ui_message("Not selected in Radio assignments"), color=MUTED)
                    elif assigned == "selected":
                        cards[-1]["detail"] = ui_message("Selected for wardrive and Recon")
        return cards

    @staticmethod
    def gh0st_bluetooth_card(radio, cfg, blocks):
        """Distinguish the app preference from Gh0st OS radio blocks without changing either."""
        if radio is None:
            return {"tag": "BT", "title": ui_message("No Bluetooth adapter found"), "color": AMBER,
                    "detail": ui_message("Check Gh0st OS > Settings > Bluetooth")}
        name, external = radio["name"], radio["external"]
        source = cfg.get("ble_source", "auto")
        card = {"tag": "BT", "title": "%s  %s" % (name, radio["label"]), "color": MUTED}
        if not cfg.get("ble", True):
            card["detail"] = ui_message("Bluetooth scan is off in Quartermaster")
        elif source == "external" and not external:
            card["detail"] = ui_message("Not selected. Bluetooth radio is USB only")
        elif source == "internal" and external:
            card["detail"] = ui_message("Not selected. Bluetooth radio is Built-in only")
        elif name in blocks:
            detail = (ui_message("Bluetooth blocked by hardware") if blocks[name] == "hard"
                      else ui_message("Off in Gh0st OS. Check Settings > Bluetooth"))
            card.update(color=AMBER, detail_color=AMBER, detail=detail)
        else:
            card.update(color=CYAN, detail=ui_message("Enabled in Quartermaster settings"))
        return card

    @staticmethod
    def power_cards(app, guard):
        """The USB power estimate, and what Power guard eased in this wardrive."""
        cards = []
        if guard.get("line"):
            cards.append({"tag": "USB", "color": MUTED, "title": guard["line"],
                          "detail": ui_message("Estimate. Listening adapters draw less.")})
        load = guard.get("load") or getattr(app.hw, "power", None)
        rows = powerguard.load_cards(load, diy=bool(getattr(app, "square", None)))
        if rows and quiet_usb_estimate(app, load):
            # The first row is the total estimate. Keep each hub's separate warning below it.
            rows[0] = (ui_message("Estimated USB load {:,} mA").format(load["ma"]),
                       ui_message("Above the 1,000 mA guide. Warning above 1,500 mA."), False)
        for title, detail, problem in rows:
            card = {"tag": "PWR", "color": AMBER if problem else MUTED, "title": title, "detail": detail}
            if problem:
                card.update(edge=AMBER, detail_color=AMBER)
            cards.append(card)
        if guard.get("troubles"):
            if guard.get("parked"):
                title = ui_message("USB power ran short: %s paused") % plural(len(guard["parked"]), "adapter")
            elif guard.get("eased"):
                title = ui_message("USB power ran short: adapters eased")
            else:
                title = ui_message("USB power ran short")
            reason = guard.get("reason") or ""
            detail = reason if guard.get("eased") else (ui_message("%s. Use a powered USB hub.") % reason if reason else
                                                        ui_message("Use a powered USB hub."))
            cards.append({"tag": "PWR", "color": AMBER, "edge": AMBER, "title": title, "detail": detail,
                          "detail_color": AMBER})
        if guard.get("usb_limit"):
            cards.append({"tag": "USB", "color": AMBER, "edge": AMBER, "title": ui_message("USB port at its limit"),
                          "detail": ui_message("%s. Extra adapters eased.") % (guard.get("limit_reason") or ui_message("USB errors")),
                          "detail_color": AMBER})
        for state in (guard.get("revive") or {}).values():
            if state.get("needs_power"):
                cards.append({"tag": "!", "color": AMBER, "edge": AMBER, "title": ui_message("%s needs power") % state["label"],
                              "detail": ui_message("Reset %d times, still off. Use a powered USB hub.") % state["tries"],
                              "detail_color": AMBER})
            elif state.get("tries"):
                cards.append({"tag": "!", "color": AMBER, "title": state["label"],
                              "detail": ui_message("Dropped out. USB reset %d of %d.") % (state["tries"], powerguard.RESET_TRIES),
                              "detail_color": AMBER})
        return cards

    @staticmethod
    def listen_card(item):
        """A second or further adapter listening with All adapters listen."""
        return {"tag": "MON", "color": GOLD, "title": "%s  %s" % (item["interface"], item.get("label", "")),
                "detail": (ui_message("Debug full sweep: ") if item.get("debug") else ui_message("Listens on its own ")) +
                          plural(item.get("channels") or 0, "channel"),
                "right": item.get("original", "")}

    @staticmethod
    def monitor_card(monitor, deep, live):
        stats = deep.get("stats") or {}
        heard = ui_message("ch 11·6·1 + 2.4 GHz") if deep.get("plan") == "flock" else ui_message("ch 11·6·1 + 2.4 + 5 GHz busy")
        listeners = deep.get("listeners") or ()
        mine = next((item for item in listeners if item["interface"] == monitor.get("interface")), None)
        if len(listeners) > 1 and mine is not None:
            heard = ui_message("ch 11·6·1 + %d more, %d listen") % (max(0, mine["channels"] - 3), len(listeners))
        parts = [ui_message("Deep scan: ") + heard]
        if deep.get("debug"):
            bands = " + ".join(monitor.get("bands") or ())
            parts = [ui_message("Debug: %s GHz; %s planned") % (bands, (mine or {}).get("channels", 0))]
        if stats.get("frames_per_s") is not None:
            parts.append(ui_message("{:,} fr/s").format(int(stats["frames_per_s"])))
            parts.append(ui_message("%.1f%% dropped") % (stats.get("dropped_share") or 0.0))
        counts = deep.get("counts") or {}
        right = ui_message("%d Flock") % counts.get("flock", 0)
        if deep.get("level", 0) >= 3 and not deep.get("debug"):
            parts = [ui_message("Busy CPU: Flock channels only")]
        card = {"tag": "MON", "color": GOLD, "title": "%s  %s" % (monitor.get("interface"), monitor.get("label", "")),
                "detail": join_messages("  ·  ", parts), "right": right}
        if live and live.get("error"):
            card.update(detail=live["error"], detail_color=AMBER)
        return card

    @staticmethod
    def deep_words(adapter, deep, monitor):
        """Why an adapter scans normally while Deep scan is on, and the tuning line."""
        words = {}
        reason = (deep.get("reasons") or {}).get(adapter["interface"])
        if monitor is not None and "6" in adapter.get("bands", ()):
            words = {"detail": ui_message("Keeps 6 GHz")}
        elif reason:
            problem = reason.startswith((ui_message("No monitor"), ui_message("Connected"), ui_message("Only 6")))
            words = {"detail": reason, "detail_color": AMBER if problem else FAINT}
        tuning = (deep.get("tuning") or {}).get(adapter["interface"])
        if tuning and tuning.get("eased"):
            words = {"detail": (words["detail"] + "  ·  " if words.get("detail") else "") +
                     ui_message("Tuning undone to save USB power"), "detail_color": AMBER}
        elif tuning and tuning.get("state") in ("pending", "unsupported", "declined"):
            words = {"detail": ui_message("Radio tuning") + ": " +
                     (ui_message("Waiting") if tuning["state"] == "pending" else ui_message("Unavailable")),
                     "detail_color": AMBER}
        elif tuning and not tuning.get("error"):
            tx = tuning.get("txpower")
            limit = tuning.get("limit")
            line = ui_message("Power save off · tx %s dBm%s") % ("%g" % tx if tx is not None else "?",
                                                     ui_message(" (limit %g)") % limit if limit is not None else "")
            if adapter.get("autosuspend") in ("on", "auto"):
                line += ui_message(" · autosuspend %s") % ("off" if adapter["autosuspend"] == "on" else "on")
            words = {"detail": (words["detail"] + "  ·  " if words.get("detail") else "") + line,
                     "detail_color": words.get("detail_color", MUTED)}
        return words

    @staticmethod
    def deep_card(app, deep):
        """Deep scan's own line: why it does not listen, or the helper's state."""
        from quartermaster.radio import helper_client
        if not app.cfg.get("deep_scan"):
            return None
        title = ui_message("USB monitor debug") if app.cfg.get("deep_scan") == "debug" else ui_message("Deep scan")
        diy = bool(getattr(app, "square", None))
        if deep is None:
            if not os.path.exists(helper_client.SOCKET):
                return {"tag": "DEEP", "color": AMBER, "edge": AMBER, "title": title,
                        "detail": helper_client.words("missing", diy=diy), "detail_color": AMBER}
            return {"tag": "DEEP", "color": MUTED, "title": title,
                    "detail": ui_message("Starts with the next wardrive or Recon.")}
        if deep.get("state") != "ready":
            return {"tag": "DEEP", "color": AMBER, "edge": AMBER, "title": title,
                    "detail": helper_client.words(deep.get("state"), deep.get("detail", ""), diy=diy),
                    "detail_color": AMBER}
        if deep.get("error"):
            return {"tag": "DEEP", "color": AMBER, "edge": AMBER, "title": title, "detail": deep["error"],
                    "detail_color": AMBER}
        if deep.get("unavailable"):
            return {"tag": "DEEP", "color": AMBER, "title": title + ui_message(" unavailable"), "detail": deep["unavailable"],
                    "detail_color": AMBER}
        if deep.get("debug"):
            return {"tag": ui_message("DEBUG"), "color": AMBER, "title": ui_message("USB monitor debug active"),
                    "detail": ui_message("Each radio sweeps all enabled bands. See Diagnostics for visited channels.")}
        return None

    @staticmethod
    def aircraft_card(app, status):
        """The RTL-SDR stick, when aircraft are on in Settings or one is plugged in. On Auto, while one is plugged
        in or the wardrive listens with it."""
        selected_hackrf = app.cfg.get("adsb_source") == "hackrf"
        plugged = getattr(app.hw, "hackrfs" if selected_hackrf else "sdr", [])
        on = app.cfg.get("adsb", "auto")
        live = status.get("adsb") if status is not None else None
        if not selected_hackrf and not plugged and (on is False or on == "auto" and live is None):
            return None
        card = {"tag": "SDR", "color": GOLD, "title": ui_message("Aircraft (HackRF experimental)") if selected_hackrf else
                ui_message("Radio for aircraft (RTL-SDR)")}
        detail = ""
        if on is False:
            state = adsb.OFF
        elif live is not None:
            state = live["state"]
            detail = live.get("detail", "") if selected_hackrf else ""
        elif selected_hackrf:
            ready, detail = hackrf_ready(app)
            state = adsb.READY if ready else adsb.NO_TOOLS if plugged else adsb.NO_DONGLE
            if ready:
                detail = ui_message("Ready: 1090 MHz, 2.4 MS/s. Extra CPU and USB load.")
        elif not plugged:
            state = adsb.NO_DONGLE
        elif getattr(app.hw, "sky_use", "") == adsb.SYSTEM:
            state = adsb.SYSTEM
        elif not getattr(app.hw, "decoder", ""):
            state = adsb.NO_TOOLS
        else:
            state = getattr(app.hw, "sky_use", "") or adsb.READY
        card["detail"] = detail or (adsb.PI_WORDS if app.square else adsb.WORDS)[state]
        view = (ui_message("K3: Aircraft") if app.square else ui_message("A: viewer")) if sky_ready(app)[0] else ""
        if state in (adsb.RUNNING, adsb.SYSTEM):
            count = ui_message("%d aircraft") % live["aircraft"] if live is not None else ""
            card.update(detail_color=GREEN, right=join_messages(" · ", (part for part in (count, view) if part)))
        elif state == adsb.OFF:
            card.update(color=FAINT, detail_color=FAINT, right=view)
        elif state != adsb.READY:
            card.update(color=AMBER, edge=AMBER, detail_color=AMBER)
        else:
            card["right"] = view
        return card

    @staticmethod
    def lora_card(app, status):
        """The Cap LoRa-1262: on On always, on Off and Auto once it was found."""
        if app.square:
            return None
        cap, on = app.cap, app.cfg.get("lora", "auto")
        live = status.get("lora") if status is not None else None
        if live is None and not cap.found and on is not True:
            return None
        country = app.cfg.get("country", "US")
        title = ui_message("%s for mesh nodes") % cap.label if getattr(cap, "kind", "cap") == "stick" else \
            ui_message("Cap LoRa-1262 for mesh nodes")
        card = {"tag": "LORA", "color": GOLD, "title": title,
                "right": sx1262.region_name(country)}
        if on is False:
            return dict(card, color=FAINT, detail=mesh.WORDS[sx1262.OFF], detail_color=FAINT, right="")
        if live is not None and live["state"] == mesh.LISTENING:
            return dict(card, detail=live["detail"], detail_color=GREEN, right=plural(live["packets"], "packet"))
        if live is not None:
            state = live["reason"] or live["state"]
        elif not sx1262.plan(country):
            state = mesh.NO_BAND
        elif cap.found and not app.cfg.get("country_set"):
            return dict(card, detail=ui_message("Set your country in Settings."), detail_color=AMBER)
        elif cap.found:
            return dict(card, detail=ui_message("Ready. It listens in the next wardrive."))
        else:
            state = cap.state
        card.update(detail=mesh.WORDS.get(state, mesh.WORDS[mesh.FAILED]), right="")
        if state != sx1262.CHECKING:
            card.update(color=AMBER, edge=AMBER, detail_color=AMBER)
        return card

    @staticmethod
    def node_card(node):
        if node["wireless"] and not node["port"]:
            return Hardware.wireless_card(node)
        title = node["name"]
        label = board_name(node) if node["connected"] or node.get("board") else ""
        if label and not re.search(r"(?<!\w)" + re.escape(label) + r"(?!\w)", title, re.IGNORECASE):
            title += "  " + label
        saved_offline = node.get("configured") and not node["connected"]
        card = {"tag": "NODE", "color": GOLD, "title": title}
        if saved_offline:
            card["right"] = ui_message("Saved")
        if node["hub"] and node["connected"] and not node["error"] and not node["updating"]:
            count = plural(node["wireless_nodes"], ui_message("wireless node"))
            card.update(tag="HUB", detail=ui_message("Hub for %s. It does not scan.") % count, right=ui_message("firmware ") + node["firmware"])
            return card
        if node["updating"]:
            card.update(detail=ui_message("Being updated"), detail_color=GOLD)
        elif not node["connected"] and node.get("transport", "").startswith("scout-gpio-"):
            interrupted = bool(node["error"] and node["error"] != NOT_PLUGGED)
            color = AMBER if interrupted else FAINT
            card.update(color=color, detail=ui_message("Connection interrupted") if interrupted else
                        ui_message("Disconnected"), detail_color=color)
        elif not node["connected"]:
            card.update(color=FAINT, detail=ui_message("Disconnected") if saved_offline else
                        ui_message("Not plugged in"), detail_color=FAINT)
        elif node["error"]:
            card.update(color=AMBER, edge=AMBER, detail=node["error"], detail_color=AMBER)
        elif node["in_use"]:
            card.update(bands=node["plan_bands"], detail=channels_text(node), right=plural(node["sweeps"], "sweep"))
        elif old_firmware(node):
            card.update(detail=ui_message("Old firmware. Update it under Node > My nodes."), detail_color=AMBER)
        else:
            card.update(detail=ui_message("Ready. It scans in the next wardrive or Recon."), right=ui_message("firmware ") + node["firmware"])
        return card

    @staticmethod
    def wireless_card(node):
        card = {"tag": "NODE", "color": GOLD, "title": ui_message("%s  wireless") % node["name"],
                "right": "" if node["error"] else link_text(node)}
        if not node["connected"]:
            card.update(color=FAINT, detail=node["error"], detail_color=FAINT)
        elif node["error"]:
            card.update(color=AMBER, edge=AMBER, detail=node["error"], detail_color=AMBER)
        elif node["in_use"]:
            card.update(bands=node["plan_bands"], detail=channels_text(node))
        else:
            card.update(detail=ui_message("Ready. It scans in the next wardrive or Recon."))
        return card

    def render(self, c, app):
        cards = self.cards(app)
        self.top = max(0, min(self.top, len(cards) - 1))
        self.offset = max(0, min(self.offset, max(0, len(cards) - self.VISIBLE)))
        if self.top < self.offset:
            self.offset = self.top
        elif self.top >= self.offset + self.VISIBLE:
            self.offset = self.top - self.VISIBLE + 1
        for i, card in enumerate(cards[self.offset:self.offset + self.VISIBLE]):
            y = TOP - 2 + i * 27
            c.rect((4, y, W - 9, y + 25), fill=SURFACE,
                   outline=GOLD if self.offset + i == self.top else card.get("edge"), radius=5)
            c.tag(8, y + 2, card["tag"], card["color"], 25)
            title = card["title"]
            if c.text_width(title, font("bold", 10)) > W - 52:
                title = re.sub(r" \([^)]*\)", "", title, count=1)
            c.text((37, y + 1), title, font("bold", 10), TEXT, width=W - 52)
            right = card.get("right") or ""
            if right:
                c.text_right(W - 14, y + 14, right, font("ui", 8), MUTED)
            x = 37
            for band in card.get("bands", ()):
                x += c.pill(x, y + 15, band + " GHz", font("monob", 8), BG, BAND_COLOR[band], height=8) + 3
            if card.get("detail"):
                room = W - 20 - x - (int(c.text_width(right, font("ui", 8))) + 6 if right else 0)
                c.text((x, y + 14), card["detail"], font("ui", 8), card.get("detail_color", MUTED), width=room)
        if len(cards) > self.VISIBLE:
            span = CONTENT_BOTTOM - 2 - TOP
            height = max(8, span * self.VISIBLE // len(cards))
            c.rect((W - 4, TOP, W - 3, CONTENT_BOTTOM - 2), fill=LINE)
            y = TOP + (span - height) * self.offset // (len(cards) - self.VISIBLE)
            c.rect((W - 5, y, W - 2, y + height), fill=MUTED, radius=1)

    def handle(self, key, app):
        if key.name in ("UP", "DOWN"):
            self.top = max(0, min(len(self.cards(app)) - 1, self.top + (1 if key == "DOWN" else -1)))
            return True
        if key.name in ("ENTER", "SPACE") and not key.repeat:
            radio = self.selectable_radio(app)
            if radio is not None:
                from quartermaster.ui.screens.radio_assignments import choose_radio
                choose_radio(app, radio)
            return True
        if key == "A" and not key.repeat:
            ready, why = sky_ready(app)
            if ready:
                from quartermaster.ui.sky_screens import AircraftList
                app.push(AircraftList(app))
            else:
                app.toast(why, AMBER, 4)
            return True
        return super().handle(key, app)


def hackrf_ready(app):
    """USB identity and installed tools only; the receiver probes capabilities on its worker thread."""
    try:
        hackrf.select_device(getattr(app.hw, "hackrfs", []), app.cfg.get("adsb_hackrf_serial", ""))
    except (hackrf.Unavailable, ValueError) as exc:
        return False, str(exc)
    if not getattr(app.hw, "hackrf_tools", None):
        return False, ui_message("Install hackrf and compatible dump1090-fa tools; put PortaPack in HRF mode")
    if getattr(getattr(app, "sticks", None), "holder", ""):
        return False, ui_message("Close the active SDR tool first")
    return True, ""


def sky_ready(app):
    """Whether the aircraft viewer can show anything now, and why not: an RTL-SDR stick must be plugged in and
    rtl_adsb installed. During a wardrive the viewer reads what the wardrive hears, so the wardrive must listen."""
    if app.wardriving:
        live = app.drive.aircraft
        if live is None:
            return False, ui_message("This wardrive does not listen for aircraft")
        status = live.status()
        state = status["state"]
        detail = status.get("detail") if app.cfg.get("adsb_source") == "hackrf" else ""
        return state in (adsb.RUNNING, adsb.SYSTEM), detail or \
            (adsb.PI_WORDS if app.square else adsb.WORDS).get(state, "")
    if app.cfg.get("adsb_source") == "hackrf":
        return hackrf_ready(app)
    use = getattr(app.hw, "sky_use", "")
    if use == adsb.SYSTEM:
        return True, ""
    if not getattr(app.hw, "sdr", []):
        return False, ui_message("No RTL-SDR stick is plugged in")
    if use == adsb.BUSY:
        return False, adsb.WORDS[adsb.BUSY]
    if getattr(getattr(app, "sticks", None), "holder", ""):
        # A check of the stick ends with its screen, and the stick rests for a moment before the next reader.
        return False, ui_message("One moment. The stick is still being let go")
    if "rtl_adsb" not in os.path.basename(getattr(app.hw, "decoder", "") or ""):
        return False, adsb.WORDS[adsb.NO_TOOLS]
    return True, ""
