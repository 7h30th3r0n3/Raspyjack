"""Explicit managed GPIO connection for the reviewed experimental Scout profile.

The normal application requires an administrator-enabled host profile. Merely
rendering this page never opens a port, changes boot configuration or modifies GPS.
"""

import threading
import time
import math

from quartermaster.system.language import message as ui_message
from quartermaster.nodes.scout_managed import FirmwareProfile, ScoutConnector
from quartermaster.nodes.scout_companion import CompanionProfile, CompanionConnector
from quartermaster.ui import scout_gpio
from quartermaster.ui.gfx import AMBER, GOLD, MUTED, TEXT, W, font
from quartermaster.ui.screens.base import TOP, Screen, empty_state


_RESETS = {
    0: ui_message("Unknown"), 1: ui_message("Power on"), 2: ui_message("External"), 3: ui_message("Software"), 4: ui_message("Panic"),
    5: ui_message("IRQ watchdog"), 6: ui_message("Task watchdog"), 7: ui_message("Watchdog"), 8: ui_message("Wake"),
    9: ui_message("Brownout"), 10: "SDIO", 11: "USB", 12: "JTAG", 13: "eFuse",
    14: ui_message("Power glitch"), 15: ui_message("CPU lockup"),
}
_FAILURES = {
    "clock-timeout": ui_message("UART clock check timed out"), "host-check": ui_message("Host check failed"),
    "write-timeout": ui_message("Serial write timed out"), "write-interrupted": ui_message("Serial write interrupted"),
    "reply-timeout": ui_message("Reply timed out"), "invalid-reply": ui_message("Invalid reply"),
    "reply-interrupted": ui_message("Reply interrupted"),
    "session-limit": ui_message("Session limit reached"),
}
_EXPLICIT_ERRORS = frozenset((
    "Finishing the previous Scout check",
    "This node is already connected on USB",
    "Scout experimental transport is not enabled and accepted",
    "Scout experimental connection is already open",
    "Scout automatic recovery is still finishing",
    "Stop and save the current activity before recovering Scout",
    "Scout experimental identity is incomplete",
    "Scout connection was cancelled",
    "This node is already connected or the node limit is reached",
))


def available(app):
    profile = getattr(app, "_scout_profile", None)
    if not scout_gpio.supported(app):
        return False
    if type(profile) is CompanionProfile:
        return CompanionConnector(cardputer=True, enabled=True, profile=profile).available()
    if profile is None and scout_gpio.companion_ready_to_enable(app):
        return True
    return isinstance(profile, FirmwareProfile) and \
        ScoutConnector(cardputer=True, enabled=True, profile=profile).available()


def busy(app):
    worker = getattr(app, "_scout_link_worker", None)
    return worker is not None and worker.is_alive()


def _cancelled_text(app, *, compact=False):
    text = ui_message("Check cancelled") if compact else ui_message("Scout connection was cancelled")
    if scout_gpio.recovery_required(app):
        detail = ui_message("Recovery required. No automatic retry.") if compact else \
            ui_message("Scout link needs recovery before reconnecting.")
        text = str(text) + " · " + str(detail)
    return text


def _format_error(error):
    if not error:
        return ""
    from quartermaster.ui.screens.nodes import node_status
    return node_status(scout_gpio.scout_error(error))


def _prompt_disable(app):
    if not scout_gpio.companion_can_disable(app) or not hasattr(app, "disable_scout_companion"):
        return False

    def confirm_disable():
        if app.disable_scout_companion() and isinstance(app.screen, (ScoutLink, ScoutLinkStatus)):
            app.pop()

    app.confirm(
        ui_message("Disable Scout Companion?"),
        ui_message("Stop automatic top-connector connection. Restart Quartermaster to restore top-port accessories."),
        ui_message("Disable"),
        confirm_disable,
        danger=True,
    )
    return True


class ScoutLink(Screen):
    title = ui_message("SCOUT CAP")
    refresh = .5

    def __init__(self):
        self.worker = None
        self.connector = None
        self.cancel = threading.Event()
        self.error = ""
        self.recovering = False

    def hints(self, app):
        if self.worker:
            return [("Esc", ui_message("Cancel"))]
        recovery = scout_gpio.recovery_required(app)
        disable = [("D", ui_message("Disable"))] if scout_gpio.companion_can_disable(app) and \
            not scout_gpio.recovery_busy(app) else []
        if available(app) and not scout_gpio.blocked(app, recovery=recovery, allow_preempt_auto=True):
            return [("OK", ui_message("Recover C5") if recovery else ui_message("Connect C5")), *disable,
                    ("Esc", ui_message("Back"))]
        return [*disable, *super().hints(app)]

    def handle(self, key, app):
        if key == "ENTER" and not key.repeat:
            self.start(app)
            return True
        if key == "D" and not key.repeat and not self.worker and not scout_gpio.recovery_busy(app):
            if _prompt_disable(app):
                return True
        return super().handle(key, app)

    def start(self, app):
        recovery = scout_gpio.recovery_required(app)
        if app.screen is not self or self.worker or self.cancel.is_set() or \
                not available(app) or scout_gpio.blocked(app, recovery=recovery, allow_preempt_auto=True):
            return
        self.error = ""
        self.recovering = recovery
        enabling = getattr(app, "_scout_profile", None) is None and scout_gpio.companion_ready_to_enable(app)
        prev_auto = app.cancel_scout_auto(disconnect_stale=True) if hasattr(app, "cancel_scout_auto") else None
        active_profile = CompanionProfile(accepted=True, require_obsclock=True) if enabling else app._scout_profile
        connector_type = CompanionConnector if type(active_profile) is CompanionProfile else ScoutConnector
        connector = connector_type(cardputer=True, enabled=True, profile=active_profile,
                                   cancelled=self.cancel.is_set, scan_band=app.cfg.get("scout_scan_band", "5"),
                                   rails=getattr(app.gps, "rails", None), recovery=recovery)
        self.connector = connector

        def finish(node_id, error):
            if self.cancel.is_set():
                latest = getattr(app, "_scout_link_worker", None) is self.worker
                self.worker = None
                if app.running and latest and (not isinstance(app.screen, ScoutLink) or app.screen is self):
                    detail = _cancelled_text(app, compact=True) if not error or error == "Scout connection was cancelled" else \
                        _format_error(error)
                    app.toast(detail, AMBER, 5)
                return
            self.worker = None
            self.error = error
            app._scout_gpio_presence = None
            app._scout_companion_host = None
            app._scout_companion_marker = None
            app.dirty = True
            if node_id:
                if enabling:
                    prev_enabled = app.cfg.get("scout_companion_enabled")
                    app.cfg["scout_companion_enabled"] = True
                    if app.save():
                        app._scout_profile = CompanionProfile(accepted=True, require_obsclock=True)
                        if hasattr(app, "reserve_companion_top"):
                            app.reserve_companion_top()
                        else:
                            app.companion_top_reserved = True
                    else:
                        app.cfg["scout_companion_enabled"] = prev_enabled
                        app.nodes.disconnect_scout()
                        return
                added = True
                if type(getattr(app, "_scout_profile", None)) is CompanionProfile:
                    info = app.nodes.node(node_id)
                    if info.get("connected") and not info.get("configured") and not info.get("error"):
                        from quartermaster.ui.screens.nodes import saved_name
                        added = app.add_node(node_id, saved_name(info))
                # Use the same identity review and add/settings flow as USB nodes.
                app.pop()
                app.open_nodes(node_id)
                if added:
                    app.toast(ui_message("Scout C5 recovered through the top connector") if recovery else
                              ui_message("Scout C5 connected through the top connector"), GOLD, 5)

        def run():
            node_id, error = None, ""
            try:
                if prev_auto is not None and prev_auto.is_alive():
                    prev_auto.join(5.0)
                    if prev_auto.is_alive():
                        raise OSError("Finishing the previous Scout check")
                if getattr(app, "_scout_auto_connected", False) or (
                        hasattr(app.nodes, "scout_top_connected") and app.nodes.scout_top_connected()):
                    app._scout_auto_connected = False
                    app.nodes.disconnect_scout()
                if self.cancel.is_set():
                    error = "Scout connection was cancelled"
                    return
                node_id = app.nodes.connect_scout(connector)
            except Exception as exc:
                explicit = str(exc) if str(exc) in _EXPLICIT_ERRORS else ""
                error = connector.error or explicit or ui_message("Could not connect the Scout C5; GPS is unchanged")
            finally:
                if self.cancel.is_set():
                    app.nodes.disconnect_scout()
                app.call_soon(lambda: finish(node_id, error))

        self.worker = threading.Thread(target=run, name="scout-gpio-connect", daemon=True)
        app._scout_link_worker = self.worker
        app._scout_gpio_workers = scout_gpio.active_checks(app) + [(self.worker, self.cancel)]
        self.worker.start()
        app.dirty = True

    def closed(self, app):
        if self.worker is not None:
            self.cancel.set()
            app.nodes.disconnect_scout()
            self.worker.join(.35)

    def render(self, c, app):
        if not available(app):
            return empty_state(c, "chip", ui_message("Scout connection unavailable"), ui_message("Enable Scout GPIO setup first"))
        c.text((10, TOP + 2), ui_message("Scout Cap · Top connector"), font("bold", 12), TEXT)
        gps, color = scout_gpio.gps_status(app)
        c.text((10, TOP + 28), ui_message("Host GPS"), font("ui", 10), MUTED)
        c.text((95, TOP + 28), gps, font("bold", 10), color)
        c.text((10, TOP + 48), ui_message("C5 link"), font("ui", 10), MUTED)
        interrupted = scout_gpio.recovery_required(app)
        automatic = scout_gpio.recovery_view(app) if not self.worker else None
        progress = self.connector.progress_snapshot() if self.worker and self.connector is not None else {}
        remaining = progress.get("remaining_seconds")
        waiting = self.recovering and progress.get("phase") == "waiting" and remaining != 0
        if automatic:
            word = automatic["word"]
            if automatic["state"] == "waiting" and automatic.get("remaining_seconds"):
                word = str(word) + " %ds" % automatic["remaining_seconds"]
        elif self.worker:
            if waiting:
                word = ui_message("Recovering…")
            elif progress.get("phase") == "preparing":
                word = ui_message("Checking…")
            else:
                word = ui_message("Connecting…")
            if waiting and remaining is not None:
                word = str(word) + " %ds" % remaining
        else:
            word = ui_message("Interrupted") if interrupted else ui_message("Not connected")
        c.text((95, TOP + 48), word, font("bold", 10), automatic["color"] if automatic else AMBER if interrupted else GOLD,
               width=W - 105)
        if automatic:
            detail = automatic["detail"]
        elif self.worker:
            detail = (ui_message("Waiting for the old C5 session to expire. Recovery takes about 32 seconds.")
                      if waiting else ui_message("Verifying the installed node firmware. GPS keeps running."))
        else:
            detail = scout_gpio.blocked(app, recovery=interrupted, allow_preempt_auto=True) or (
                ui_message("Press OK to recover the C5 connection. GPS keeps running.") if interrupted else
                ui_message("Press OK to connect the reviewed node firmware."))
        if self.error and not automatic:
            detail = _format_error(self.error) or detail
        if not automatic and self.error == "Scout connection was cancelled" and interrupted:
            detail = _cancelled_text(app)
        for index, line in enumerate(c.wrap(detail, W - 20, font("ui", 10))[:3]):
            c.text((10, TOP + 73 + index * 13), line, font("ui", 10), AMBER if interrupted or self.error else MUTED)
        companion = type(app._scout_profile) is CompanionProfile or (
            app._scout_profile is None and scout_gpio.companion_ready_to_enable(app))
        footer = ui_message("Pingequa Companion · test profile") if companion else \
            ui_message("Saved node settings are unchanged.") if interrupted else ui_message("Factory firmware needs a separate status check.")
        c.text((10, TOP + 117), footer, font("ui", 9), MUTED)


class ScoutLinkStatus(Screen):
    title = ui_message("SCOUT GPIO LINK")
    refresh = .5

    def __init__(self, node_id):
        self.node_id = node_id

    def hints(self, app):
        if scout_gpio.companion_can_disable(app) and not scout_gpio.recovery_busy(app):
            return [("D", ui_message("Disable")), ("Esc", ui_message("Back"))]
        return super().hints(app)

    def handle(self, key, app):
        if key == "D" and not key.repeat and not scout_gpio.recovery_busy(app):
            if _prompt_disable(app):
                return True
        return super().handle(key, app)

    def render(self, c, app):
        if not scout_gpio.supported(app):
            return empty_state(c, "chip", ui_message("Scout link unavailable"), ui_message("CardputerZero only"))
        node = app.nodes.node(self.node_id)
        status = node.get("transport_status") or {}
        sampled = status.get("sampled_at")
        interrupted = scout_gpio.recovery_required(app, node)
        automatic = scout_gpio.recovery_view(app, node)
        current = (not interrupted and node.get("connected") and type(sampled) in (int, float) and
                   math.isfinite(sampled) and 0 <= time.monotonic() - sampled <= 5)
        current = current and not (automatic and automatic["state"] in ("waiting", "recovering", "failed", "cancelled"))
        heading = automatic["word"] if automatic else ui_message("Connection interrupted") if interrupted else ui_message("Top connector · ") + (ui_message("Live") if current else ui_message("Waiting for status"))
        if automatic and automatic["state"] == "waiting" and automatic.get("remaining_seconds"):
            heading = str(heading) + " %ds" % automatic["remaining_seconds"]
        c.text((10, TOP + 1), heading, font("bold", 11), automatic["color"] if automatic else AMBER if interrupted else GOLD if current else MUTED,
               width=W - 20)
        reason = status.get("reset_reason")
        if current and type(reason) is int:
            c.text_right(W - 12, TOP + 2, ui_message("Last boot · ") + _RESETS.get(reason, ui_message("Unknown")), font("ui", 9), MUTED)
        rows = ((ui_message("Pending replies"), status.get("queued")),
                (ui_message("Queue retries · power cycle"), status.get("capacity_refusals")),
                (ui_message("Abandoned · power cycle"), status.get("abandoned")),
                (ui_message("Invalid · power cycle"), status.get("invalid")),
                (ui_message("Unplaced · this connection"), status.get("unplaced")),
                (ui_message("Rejected · this connection"), status.get("rejected")))
        companion = node.get("transport") == "scout-gpio-sync2w-v1"
        if companion:
            rows = ((ui_message("Pending replies"), status.get("queued")),
                    (ui_message("Received records"), status.get("received")),
                    (ui_message("Data frames"), status.get("uplink_data_frames")),
                    (ui_message("CRC retries"), status.get("uplink_crc_retries")),
                    (ui_message("Unplaced · this connection"), status.get("unplaced")),
                    (ui_message("Rejected · this connection"), status.get("rejected")))
        for index, (label, value) in enumerate(rows):
            y = TOP + 22 + index * 14
            c.text((10, y), label, font("ui", 10), MUTED)
            c.text_right(W - 12, y, "—" if value is None else "{:,}".format(value), font("mono", 10), TEXT)
        c.text((10, TOP + 106), automatic["detail"] if automatic else ui_message("Recovery required. No automatic retry.") if interrupted else
               ui_message("Unplaced records have no verified GPS time.") if companion else
               ui_message("Queue retries are not a lost-record count."), font("ui", 9), AMBER if interrupted else MUTED, width=W - 20)
        failure = _FAILURES.get(status.get("failure_reason")) if interrupted else None
        c.text((10, TOP + 119), ui_message("Last fault · ") + failure if failure else
               ui_message("Counters show the last verified status.") if interrupted and sampled is not None else
               ui_message("No cached status is available.") if interrupted else
               ui_message("Counters show the last verified status.") if companion else
               ui_message("Unplaced records have no verified GPS time."), font("ui", 9), MUTED)
