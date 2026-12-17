"""CardputerZero Scout status pages. Checks run only after an explicit action."""

from dataclasses import dataclass
import re
import threading
import time

from quartermaster.nodes import scout_gpio
from quartermaster.ui.gfx import AMBER, GOLD, GREEN, MUTED, TEXT, W, font
from quartermaster.ui.screens.base import TOP, ListMixin, Screen, empty_state


def supported(app):
    return getattr(app, "cardputer", False) is True and getattr(app.nodes, "allow_scout", False) is True


@dataclass(frozen=True)
class LastCheck:
    status: object
    error: str
    checked_at: float


def scout_nodes(app, managed=None):
    """Known local identities only; a name or generic C5 chip never proves Scout."""
    if not supported(app):
        return []
    managed = app.nodes.found() + app.nodes.known() if managed is None else managed
    profile = getattr(app, "_scout_profile", None)
    identity = getattr(profile, "expected_factory_id", None) if getattr(profile, "accepted", False) is True else None
    return [node for node in managed if not node.get("wireless") and
            (node.get("board") == "scout-c5" or identity is not None and node.get("id") == identity)]


def slot_available(app, managed=None):
    """Use the saved Scout row after identification; never merge saved identities."""
    if not supported(app):
        return False
    known = scout_nodes(app, managed)
    profile = getattr(app, "_scout_profile", None)
    expected = getattr(profile, "expected_factory_id", None) if getattr(profile, "accepted", False) is True else None
    if expected is not None:
        known = [node for node in known if node.get("id") == expected]
    if known:
        return False
    return prepared(app)


def prepared(app):
    """Passive, cached host setup check; it never proves that a cap is seated."""
    if not supported(app):
        return False
    now = time.monotonic()
    cached = getattr(app, "_scout_gpio_presence", None)
    if cached is None or now - cached[0] >= 2.0 or now < cached[0]:
        try:
            present = scout_gpio.configured(cardputer=app.cardputer) is True
        except Exception:
            present = False
        cached = app._scout_gpio_presence = (now, present)
    return cached[1]


def saved_gpio_available(app, node):
    """Keep the explicit top-connector action on an identified saved row."""
    from quartermaster.nodes.esp32 import IDENTITY_REVIEW, IDENTITY_SAVE_FAILED, IDENTITY_SAVING
    from quartermaster.ui.scout_link import available
    if not scout_nodes(app, [node]) or not node.get("configured") or node.get("connected") or \
            node.get("updating") or node.get("error") in (IDENTITY_REVIEW, IDENTITY_SAVE_FAILED, IDENTITY_SAVING):
        return False
    expected = getattr(getattr(app, "_scout_profile", None), "expected_factory_id", None)
    return (not available(app) or expected is None or node.get("id") == expected) and prepared(app)


def reconnect_available(app, node):
    """Offer an explicit action only; disconnected status remains unchanged."""
    from quartermaster.ui.scout_link import available
    return available(app) and saved_gpio_available(app, node)


def recovery_required(app, node=None):
    """Read the existing quarantine mark without changing or probing the link."""
    from quartermaster.nodes.scout_managed import RECOVERY_MARK
    from quartermaster.system import hardware
    if not supported(app) or hardware.port_mark(scout_gpio.PORT) != RECOVERY_MARK:
        return False
    if node is None:
        return True
    if node.get("wireless"):
        return False
    transport = node.get("transport", "").startswith("scout-gpio-")
    if node.get("connected") and not transport:
        return False
    profile = getattr(app, "_scout_profile", None)
    expected = getattr(profile, "expected_factory_id", None) if getattr(profile, "accepted", False) is True else None
    return node.get("id") == expected if expected is not None else transport


def last_check_word(app):
    from quartermaster.ui.scout_link import available
    if recovery_required(app):
        return "Interrupted", AMBER
    if available(app):
        return "Connect C5", GOLD
    if scan_snapshot(app).get("scanning") is True:
        return "Scanning", GREEN
    checked = getattr(app, "_scout_gpio_last_check", None)
    if checked is not None and checked.status is not None:
        return "Last verified", MUTED
    if checked is not None and checked.error:
        return "Check again", AMBER
    return "Check", GOLD


def scan_snapshot(app):
    """Only report the source's current state, never promote an identity check."""
    source = getattr(app, "scout", None)
    if not supported(app) or source is None:
        return {}
    try:
        value = source.status()
        return value if isinstance(value, dict) else {}
    except Exception:
        return {}


def band_label(app):
    return {"2.4": "2.4 GHz", "5": "5 GHz", "all": "2.4 + 5 GHz"}.get(
        app.cfg.get("scout_scan_band", "5"), "5 GHz")


def active_band_label(status):
    bands = set(status.get("active_bands", ()))
    return "2.4 + 5 GHz" if bands == {"2.4", "5"} else \
        "2.4 GHz" if bands == {"2.4"} else "5 GHz" if bands == {"5"} else "Bands pending"


def scan_word(app):
    status = scan_snapshot(app)
    if status.get("scanning") is True:
        return "Scanning", GREEN
    if status.get("state") == "ready":
        return "Ready", GOLD
    return "Unavailable", AMBER


def hardware_card(app):
    """A prepared GPIO slot is not proof that a scanner is physically connected."""
    if not slot_available(app):
        return None
    status = scan_snapshot(app)
    word, color = scan_word(app)
    checked = getattr(app, "_scout_gpio_last_check", None)
    identified = checked is not None and checked.status is not None
    active = status.get("scanning") is True
    detail = ("%s · %d observations" % (active_band_label(status), status.get("received", 0)) if active else
              "%s selected · Scan link unavailable" % band_label(app) if identified else
              "%s selected · Check the C5 in My nodes" % band_label(app))
    return {"tag": "SCOUT", "color": color, "title": "Scout Cap · ESP32-C5",
            "right": word if active else "Not scanning", "detail": detail,
            "bands": tuple(status.get("active_bands", ())) if active else ()}


def active_checks(app):
    """Keep a cancelled check reachable until its bounded UART cleanup has finished."""
    active = [(worker, cancel) for worker, cancel in getattr(app, "_scout_gpio_workers", ())
              if worker.is_alive()]
    app._scout_gpio_workers = active
    return active


def cancel_and_wait(app, timeout=8.0):
    """Wait across all retained checks before application shutdown releases hardware."""
    workers = active_checks(app)
    for _, cancel in workers:
        cancel.set()
    deadline = time.monotonic() + timeout
    for worker, _ in workers:
        worker.join(max(0.0, deadline - time.monotonic()))
    return not active_checks(app)


def open_scout(app):
    """One entry point: focus the configured GPIO slot, or offer the USB status page."""
    if not supported(app):
        return
    managed = scout_nodes(app)
    if managed or slot_available(app):
        from quartermaster.ui.screens.nodes import Nodes
        app.open_nodes()
        # A first-use country picker can sit above the Nodes page.
        for screen in reversed(app.stack):
            if isinstance(screen, Nodes):
                screen.choose_scout(app)
                break
    else:
        app.push(ScoutMenu())


def open_gpio(app):
    from quartermaster.ui.scout_link import ScoutLink, available
    app.push(ScoutLink() if available(app) else ScoutGPIO())


def blocked(app, own_worker=None, *, recovery=False):
    if not supported(app):
        return "CardputerZero only"
    if any(worker is not own_worker for worker, _ in active_checks(app)):
        return "Finishing the previous Scout check"
    from quartermaster.nodes.scout_managed import RECOVERY_MARK
    from quartermaster.system import hardware
    if hardware.port_mark(scout_gpio.PORT) == RECOVERY_MARK and not recovery:
        return "Scout link needs recovery before reconnecting."
    return app.flash_blocked() or ("Wait for flashing to finish" if app.flashing() else "")


def gps_status(app):
    """Use the existing receiver's snapshot; do not open, configure or restart it."""
    fix = app.gps.snapshot()
    if app.cfg.get("gps_source") == "off":
        return "Off in Settings", MUTED
    if fix.get("valid"):
        return "Locked", GREEN
    return ("Acquiring", GOLD) if fix.get("source", "none") != "none" else ("Not detected", MUTED)


class ScoutMenu(Screen, ListMixin):
    title = "SCOUT CAP"
    ENTRIES = (("gpio", "Top connector", "Check factory firmware while the cap is seated."),
               ("usb", "USB connection", "Check a detached Scout on USB power alone."))

    def __init__(self):
        self.index = self.top = 0

    def hints(self, app):
        if not supported(app):
            return super().hints(app)
        return [("OK", "Open"), ("F/X", "Move"), ("Esc", "Back")]

    def handle(self, key, app):
        if not supported(app):
            return super().handle(key, app)
        if self.move(key, len(self.ENTRIES), len(self.ENTRIES)):
            return True
        if key == "ENTER" and not key.repeat:
            if self.ENTRIES[self.index][0] == "gpio":
                open_gpio(app)
            else:
                from quartermaster.ui.scout_usb import ScoutUSB
                app.push(ScoutUSB())
            return True
        return super().handle(key, app)

    def render(self, c, app):
        if not supported(app):
            return empty_state(c, "chip", "Scout check unavailable", "CardputerZero only")
        c.text((10, TOP + 2), "Choose the Scout connection", font("bold", 12), TEXT)
        for index, (_, title, description) in enumerate(self.ENTRIES):
            y = TOP + 28 + index * 36
            if self.index == index:
                c.select(y - 2, 33)
            c.text((12, y), title, font("bold", 12), TEXT)
            c.text((12, y + 17), description, font("ui", 9), MUTED, width=W - 24)
        c.text((10, TOP + 112), "Status checks keep the installed firmware.", font("ui", 10), MUTED)


class ScoutGPIO(Screen):
    title = "SCOUT CAP"
    refresh = 0.5

    def __init__(self, *, checker=None, clock=time.monotonic):
        self.checker = checker
        self.clock = clock
        self.status = self.worker = None
        self.error = ""
        self.checked_at = None
        self.restored = False
        self.cancel = threading.Event()

    def _restore(self, app):
        if self.restored:
            return
        self.restored = True
        checked = getattr(app, "_scout_gpio_last_check", None)
        if checked is not None and self.status is None and not self.error and self.checked_at is None:
            self.status, self.error, self.checked_at = checked.status, checked.error, checked.checked_at

    def hints(self, app):
        self._restore(app)
        if self.worker:
            return [("Esc", "Cancel")]
        if blocked(app):
            return super().hints(app)
        return [("OK", "Check again" if self.checked_at is not None else "Check"),
                ("B", "Bands"), ("Esc", "Back")]

    def handle(self, key, app):
        if key == "B" and not key.repeat and supported(app) and not self.worker:
            if app.wardriving or app.recon_running or app.flashing():
                app.toast("Stop scanning and flashing before changing Scout bands", AMBER, 5)
                return True
            from quartermaster.system.config import SCOUT_SCAN_SETTING
            from quartermaster.ui.screens.dialogs import Picker
            app.push(Picker("SCOUT SCAN BANDS", [(value, label, "") for value, label in SCOUT_SCAN_SETTING[2]],
                            app.cfg.get("scout_scan_band", "5"),
                            lambda value: app.change("scout_scan_band", value)))
            return True
        if key == "ENTER" and not key.repeat and not self.worker:
            self._start(app)
            return True
        return super().handle(key, app)

    def _start(self, app):
        if app.screen is not self or self.worker or self.cancel.is_set() or blocked(app):
            return
        self._restore(app)
        self.status, self.error, self.checked_at = None, "", None

        def finish(status, error):
            if not self.cancel.is_set():
                self.worker = None
                self.status, self.error = status, error
                self.checked_at = self.clock()
                app._scout_gpio_last_check = LastCheck(status, error, self.checked_at)
                app._scout_gpio_presence = None
                app.dirty = True

        def run():
            status, error = None, ""
            try:
                candidate = (self.checker or scout_gpio.check)(cardputer=app.cardputer, cancelled=self.cancel.is_set)
                # A partial exchange must never be presented as a verified link.
                if (getattr(candidate, "quiet_confirmed", False) is not True or
                        not isinstance(getattr(candidate, "version", None), str) or
                        re.fullmatch(r"[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}", candidate.version) is None):
                    raise ValueError("Incomplete status")
                status = candidate
            except scout_gpio.CheckError as exc:
                error = str(exc)
            except Exception:
                error = "Could not complete the Scout check"
            if not self.cancel.is_set():
                app.call_soon(lambda: finish(status, error))

        self.worker = threading.Thread(target=run, name="scout-gpio-status", daemon=True)
        app._scout_gpio_workers = active_checks(app) + [(self.worker, self.cancel)]
        self.worker.start()
        app.dirty = True

    def closed(self, app):
        self.cancel.set()
        if self.worker:
            self.worker.join(0.35)

    def render(self, c, app):
        if not supported(app):
            return empty_state(c, "chip", "Scout check unavailable", "CardputerZero only")
        self._restore(app)
        c.text((10, TOP + 2), "Scout Cap · ESP32-C5 · Top connector", font("bold", 12), TEXT)
        if self.worker:
            link, color = "Checking…", GOLD
        elif self.error:
            link, color = "Not verified", AMBER
        elif self.status is not None:
            link, color = "Verified at last check", MUTED
        else:
            link, color = "Not checked", MUTED
        gps, gps_color = gps_status(app)
        firmware = "Pingequa " + self.status.version if self.status is not None else "—"
        scan, scan_color = scan_word(app)
        live = scan_snapshot(app)
        scan_bands = active_band_label(live) if live.get("scanning") is True else band_label(app)
        rows = (("C5 link", link, color), ("Firmware", firmware, TEXT), ("Host GPS", gps, gps_color),
                ("Local scan", scan_bands + " · " + scan, scan_color))
        for index, (label, value, color) in enumerate(rows):
            y = TOP + 24 + index * 17
            c.text((10, y), label, font("ui", 10), MUTED)
            c.text((89, y), value, font("bold", 10), color, width=W - 99)
        reason = blocked(app, self.worker)
        if self.worker:
            detail = "Reading factory status. GPS keeps running."
        elif reason:
            detail = reason
        elif self.error:
            detail = self.error
        elif self.checked_at is not None:
            age = max(0, int(self.clock() - self.checked_at))
            detail = "Last checked %d s ago. Press OK to check again." % age
        else:
            detail = "Press OK to check the seated Scout."
        for index, line in enumerate(c.wrap(detail, W - 20, font("ui", 10))[:2]):
            c.text((10, TOP + 92 + index * 12), line, font("ui", 9), AMBER if self.error or reason else MUTED)
        c.text((10, TOP + 117), "Factory firmware: hub unavailable.", font("ui", 9), GOLD)
