"""Explicit managed GPIO connection for the reviewed experimental Scout profile.

The normal application requires an administrator-enabled host profile. Merely
rendering this page never opens a port, changes boot configuration or modifies GPS.
"""

import threading
import time

from quartermaster.nodes.scout_managed import FirmwareProfile, ScoutConnector
from quartermaster.ui import scout_gpio
from quartermaster.ui.gfx import AMBER, GOLD, MUTED, TEXT, W, font
from quartermaster.ui.screens.base import TOP, Screen, empty_state


_RESETS = {
    0: "Unknown", 1: "Power on", 2: "External", 3: "Software", 4: "Panic",
    5: "IRQ watchdog", 6: "Task watchdog", 7: "Watchdog", 8: "Wake",
    9: "Brownout", 10: "SDIO", 11: "USB", 12: "JTAG", 13: "eFuse",
    14: "Power glitch", 15: "CPU lockup",
}
_FAILURES = {
    "clock-timeout": "UART clock check timed out", "host-check": "Host check failed",
    "write-timeout": "Serial write timed out", "write-interrupted": "Serial write interrupted",
    "reply-timeout": "Reply timed out", "invalid-reply": "Invalid reply",
    "reply-interrupted": "Reply interrupted",
    "session-limit": "Session limit reached",
}


def available(app):
    profile = getattr(app, "_scout_profile", None)
    return scout_gpio.supported(app) and isinstance(profile, FirmwareProfile) and \
        ScoutConnector(cardputer=True, enabled=True, profile=profile).available()


def busy(app):
    worker = getattr(app, "_scout_link_worker", None)
    return worker is not None and worker.is_alive()


class ScoutLink(Screen):
    title = "SCOUT CAP"
    refresh = .5

    def __init__(self):
        self.worker = None
        self.cancel = threading.Event()
        self.error = ""
        self.recovering = False

    def hints(self, app):
        if self.worker:
            return [("Esc", "Cancel")]
        recovery = scout_gpio.recovery_required(app)
        if available(app) and not scout_gpio.blocked(app, recovery=recovery):
            return [("OK", "Recover C5" if recovery else "Connect C5"), ("Esc", "Back")]
        return super().hints(app)

    def handle(self, key, app):
        if key == "ENTER" and not key.repeat:
            self.start(app)
            return True
        return super().handle(key, app)

    def start(self, app):
        recovery = scout_gpio.recovery_required(app)
        if app.screen is not self or self.worker or self.cancel.is_set() or \
                not available(app) or scout_gpio.blocked(app, recovery=recovery):
            return
        self.error = ""
        self.recovering = recovery
        connector = ScoutConnector(cardputer=True, enabled=True, profile=app._scout_profile,
                                   cancelled=self.cancel.is_set, scan_band=app.cfg.get("scout_scan_band", "5"),
                                   rails=getattr(app.gps, "rails", None), recovery=recovery)

        def finish(node_id, error):
            if self.cancel.is_set():
                return
            self.worker = None
            self.error = error
            app._scout_gpio_presence = None
            app.dirty = True
            if node_id:
                # Use the same identity review and add/settings flow as USB nodes.
                app.pop()
                app.open_nodes(node_id)
                app.toast("Scout C5 recovered through the top connector" if recovery else
                          "Scout C5 connected through the top connector", GOLD, 5)

        def run():
            node_id, error = None, ""
            try:
                node_id = app.nodes.connect_scout(connector)
            except Exception:
                error = connector.error or "Could not connect the Scout C5; GPS is unchanged"
            finally:
                if self.cancel.is_set():
                    app.nodes.disconnect_scout()
                else:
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
            return empty_state(c, "chip", "Scout connection unavailable", "Enable Scout GPIO setup first")
        c.text((10, TOP + 2), "Scout Cap · Top connector", font("bold", 12), TEXT)
        gps, color = scout_gpio.gps_status(app)
        c.text((10, TOP + 28), "Host GPS", font("ui", 10), MUTED)
        c.text((95, TOP + 28), gps, font("bold", 10), color)
        c.text((10, TOP + 48), "C5 link", font("ui", 10), MUTED)
        interrupted = scout_gpio.recovery_required(app)
        word = ("Recovering…" if self.recovering else "Connecting…") if self.worker else \
            "Interrupted" if interrupted else "Not connected"
        c.text((95, TOP + 48), word, font("bold", 10), AMBER if interrupted else GOLD)
        if self.worker:
            detail = ("Waiting for the old C5 session to expire. Recovery takes about 32 seconds."
                      if self.recovering else "Verifying the installed node firmware. GPS keeps running.")
        else:
            detail = scout_gpio.blocked(app, recovery=interrupted) or (
                "Press OK to recover the C5 connection. GPS keeps running." if interrupted else
                "Press OK to connect the reviewed node firmware.")
        detail = self.error or detail
        for index, line in enumerate(c.wrap(detail, W - 20, font("ui", 10))[:3]):
            c.text((10, TOP + 73 + index * 13), line, font("ui", 10), AMBER if interrupted or self.error else MUTED)
        footer = "Saved node settings are unchanged." if interrupted else "Factory firmware needs a separate status check."
        c.text((10, TOP + 117), footer, font("ui", 9), MUTED)


class ScoutLinkStatus(Screen):
    title = "SCOUT GPIO LINK"
    refresh = .5

    def __init__(self, node_id):
        self.node_id = node_id

    def render(self, c, app):
        if not scout_gpio.supported(app):
            return empty_state(c, "chip", "Scout link unavailable", "CardputerZero only")
        node = app.nodes.node(self.node_id)
        status = node.get("transport_status") or {}
        sampled = status.get("sampled_at")
        interrupted = scout_gpio.recovery_required(app, node)
        current = not interrupted and node.get("connected") and sampled is not None and 0 <= time.monotonic() - sampled <= 5
        heading = "Connection interrupted" if interrupted else "Top connector · " + ("Live" if current else "Waiting for status")
        c.text((10, TOP + 1), heading, font("bold", 11), AMBER if interrupted else GOLD if current else MUTED)
        reason = status.get("reset_reason")
        if current and type(reason) is int:
            c.text_right(W - 12, TOP + 2, "Last boot · " + _RESETS.get(reason, "Unknown"), font("ui", 9), MUTED)
        rows = (("Pending replies", status.get("queued")),
                ("Queue retries · power cycle", status.get("capacity_refusals")),
                ("Abandoned · power cycle", status.get("abandoned")),
                ("Invalid · power cycle", status.get("invalid")),
                ("Unplaced · this connection", status.get("unplaced")),
                ("Rejected · this connection", status.get("rejected")))
        for index, (label, value) in enumerate(rows):
            y = TOP + 22 + index * 14
            c.text((10, y), label, font("ui", 10), MUTED)
            c.text_right(W - 12, y, "—" if value is None else "{:,}".format(value), font("mono", 10), TEXT)
        c.text((10, TOP + 106), "Recovery required. No automatic retry." if interrupted else
               "Queue retries are not a lost-record count.", font("ui", 9), AMBER if interrupted else MUTED)
        failure = _FAILURES.get(status.get("failure_reason")) if interrupted else None
        c.text((10, TOP + 119), "Last fault · " + failure if failure else
               "Counters show the last verified status." if interrupted and sampled is not None else
               "No cached status is available." if interrupted else
               "Unplaced records have no verified GPS time.", font("ui", 9), MUTED)
