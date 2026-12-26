"""CardputerZero Scout status pages. Checks run only after an explicit action."""


from dataclasses import dataclass
import math
import re
import threading
import time

from quartermaster.system.language import message as ui_message
from quartermaster.nodes import scout_gpio
from quartermaster.ui.gfx import AMBER, GOLD, GREEN, MUTED, TEXT, W, font
from quartermaster.ui.screens.base import TOP, ListMixin, Screen, empty_state
from quartermaster.ui.status_text import status_message


def scout_error(value):
    """Display fixed Scout guidance while retaining raw diagnostic identity."""
    return status_message(value, (
        ui_message('Scout GPIO link is not configured.'),
        ui_message('Check Cap and Grove power in Settings.'),
        ui_message('GPIO clock check failed. Leave the GPS setup unchanged.'),
        ui_message('Could not verify factory firmware over GPIO.'),
        ui_message('GPIO connection changed. Try again.'),
        ui_message('Returning the Scout to idle was not confirmed.'),
        ui_message('Check cancelled'),
        ui_message('Scout connection was cancelled'),
        ui_message('Check unavailable'),
        ui_message('Port in use'),
        ui_message('USB device changed'),
        ui_message('Port busy. Try again shortly.'),
        ui_message('Serial support unavailable'),
        ui_message('Check the USB connection'),
        ui_message('Could not verify the Scout Cap firmware. Check its USB connection and try again.'),
        ui_message('C5 recovery failed. Save and quit, then switch the Cardputer fully off before reseating.'),
        ui_message('Scout experimental connection failed; existing radios are unchanged'),
    ))


def supported(app):
    return getattr(app, "cardputer", False) is True and getattr(app.nodes, "allow_scout", False) is True


def recovery_snapshot(app, node=None):
    """Read only the manager's bounded recovery state; never inspect a live port."""
    getter = getattr(app.nodes, "scout_recovery_status", None)
    if not supported(app) or not callable(getter) or node is not None and node.get("wireless"):
        return {}
    try:
        value = getter(node_id=node.get("id")) if node is not None else getter()
    except Exception:
        return {}
    if not isinstance(value, dict) or value.get("state") not in (
            "idle", "waiting", "recovering", "connected", "failed", "cancelled"):
        return {}
    result = {"state": value["state"]}
    if value.get("phase") in ("backoff", "lease"):
        result["phase"] = value["phase"]
    remaining = value.get("remaining_seconds")
    if type(remaining) in (int, float) and math.isfinite(remaining) and 0 <= remaining <= 120:
        result["remaining_seconds"] = math.ceil(remaining)
    for key in ("attempts", "max_attempts"):
        count = value.get(key)
        if type(count) is int and 0 <= count <= 100:
            result[key] = count
    return result


def recovery_busy(app):
    return recovery_snapshot(app).get("state") in ("waiting", "recovering")


def recovery_view(app, node=None):
    """Present progress separately from connected state and fresh status evidence."""
    status = recovery_snapshot(app, node)
    state = status.get("state", "idle")
    if state == "idle":
        return None
    color = GOLD
    if state == "waiting":
        lease = status.get("phase") == "lease"
        word = ui_message("Waiting for lease") if lease else ui_message("Waiting")
        detail = ui_message("Waiting for the old C5 session to expire. Recovery takes about 32 seconds.") if lease else \
            ui_message("Scout recovery is automatic. GPS and other radios are unchanged.")
    elif state == "recovering":
        word = ui_message("Reconnecting…")
        detail = ui_message("Scout recovery is automatic. GPS and other radios are unchanged.")
    elif state == "failed":
        word, color = ui_message("Recover manually"), AMBER
        detail = ui_message("Save the drive before using Recover C5.")
    elif state == "cancelled":
        word, color = ui_message("Interrupted"), AMBER
        detail = ui_message("Automatic recovery stopped.")
    else:
        candidates = [node] if node is not None else scout_nodes(app)
        fresh = False
        for candidate in candidates:
            if recovery_snapshot(app, candidate).get("state") != "connected":
                continue
            sampled = (candidate.get("transport_status") or {}).get("sampled_at")
            if (candidate.get("connected") and not recovery_required(app, candidate) and
                    type(sampled) in (int, float) and math.isfinite(sampled) and
                    0 <= time.monotonic() - sampled <= 5):
                fresh = True
                break
        word = ui_message("Resumed") if fresh else ui_message("Waiting for status")
        color = GREEN if fresh else MUTED
        detail = ui_message("Scout connection restored.") if fresh else \
            ui_message("Verifying the installed node firmware. GPS keeps running.")
    return dict(status, word=word, color=color, detail=detail)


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


def _flow_configured(app):
    """Cached passive check for the separate FLOW2 host setup."""
    now = time.monotonic()
    cached = getattr(app, "_scout_gpio_presence", None)
    if cached is None or now - cached[0] >= 2.0 or now < cached[0]:
        try:
            present = scout_gpio.configured(cardputer=app.cardputer) is True
        except Exception:
            present = False
        cached = app._scout_gpio_presence = (now, present)
    return cached[1]


def companion_host_status(app):
    """Cached, read-only check whether the host has released BCM7 for SYNC-2W.

    Never opens GPIO, modifies boot config, or overrides an approved profile.
    """
    if not supported(app):
        return False, ""
    from quartermaster.nodes.scout_companion import CompanionProfile
    profile = getattr(app, "_scout_profile", None)
    if type(profile) is CompanionProfile:
        return profile.valid(), ""
    if profile is not None or _flow_configured(app):
        return False, ""
    now = time.monotonic()
    cached = getattr(app, "_scout_companion_host", None)
    if cached is None or now - cached[0] >= 10.0 or now < cached[0]:
        from quartermaster.nodes import scout_companion_profile
        try:
            ready, reason = scout_companion_profile.host_ready(cardputer=True)
        except Exception:
            ready, reason = False, ""
        cached = app._scout_companion_host = (now, ready is True, reason if isinstance(reason, str) else "")
    return cached[1], cached[2]


def companion_ready_to_enable(app):
    """True when BCM7 is released on CardputerZero, no top_board owns the header, and Companion is not yet enabled."""
    if getattr(getattr(app, "top_board", None), "active", False) or \
            app.cfg.get("top_board", "standard") != "standard":
        return False
    return supported(app) and getattr(app, "_scout_profile", None) is None and companion_host_status(app)[0] is True


def _companion_marker_present(app):
    """Cached, read-only check whether an administrator marker owns Companion approval."""
    now = time.monotonic()
    cached = getattr(app, "_scout_companion_marker", None)
    if cached is None or now - cached[0] >= 10.0 or now < cached[0]:
        from quartermaster.nodes import scout_companion_profile
        try:
            present = scout_companion_profile.read() is not None
        except Exception:
            present = False
        cached = app._scout_companion_marker = (now, present)
    return cached[1]


def companion_can_disable(app):
    """True only when Companion was enabled via handheld settings without a root marker."""
    if not supported(app) or app.cfg.get("scout_companion_enabled") is not True:
        return False
    from quartermaster.nodes.scout_companion import CompanionProfile
    if type(getattr(app, "_scout_profile", None)) is not CompanionProfile:
        return False
    return not _companion_marker_present(app)


def companion_setup_reason(app):
    """Read-only host pin setup diagnostic for unmigrated CardputerZero hosts."""
    if not supported(app) or getattr(app, "_scout_profile", None) is not None or _flow_configured(app):
        return ""
    ready, reason = companion_host_status(app)
    if ready or not reason or reason in ("CardputerZero only", "CardputerZero model not verified",
                                         "FLOW2 profile is configured"):
        return ""
    return reason


def prepared(app):
    """Passive, cached host setup check; it never proves that a cap is seated."""
    if not supported(app):
        return False
    from quartermaster.nodes.scout_companion import CompanionProfile
    profile = getattr(app, "_scout_profile", None)
    if type(profile) is CompanionProfile:
        # Approval is not presence. The explicit connection rechecks the live
        # GPIO ownership before opening; drawing the menu never touches GPIO.
        return profile.valid()
    if _flow_configured(app):
        return True
    return profile is None and companion_ready_to_enable(app)


def saved_gpio_available(app, node):
    """Keep the explicit top-connector action on an identified saved row."""
    from quartermaster.nodes.esp32 import IDENTITY_REVIEW, IDENTITY_SAVE_FAILED, IDENTITY_SAVING
    from quartermaster.ui.scout_link import available
    if not scout_nodes(app, [node]) or not node.get("configured") or node.get("connected") or \
            node.get("updating") or node.get("error") in (IDENTITY_REVIEW, IDENTITY_SAVE_FAILED, IDENTITY_SAVING):
        return False
    if hasattr(app.nodes, "scout_top_connected") and app.nodes.scout_top_connected():
        return False
    expected = getattr(getattr(app, "_scout_profile", None), "expected_factory_id", None)
    return (not available(app) or expected is None or node.get("id") == expected) and prepared(app)


def reconnect_available(app, node):
    """Offer an explicit action only; disconnected status remains unchanged."""
    from quartermaster.ui.scout_link import available
    return not recovery_busy(app) and available(app) and saved_gpio_available(app, node)


def recovery_required(app, node=None):
    """Read the existing quarantine mark without changing or probing the link."""
    from quartermaster.nodes.scout_managed import RECOVERY_MARK
    from quartermaster.system import hardware
    if not supported(app) or hardware.port_mark(managed_port(app)) != RECOVERY_MARK:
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


def managed_port(app):
    from quartermaster.nodes.scout_companion import CompanionProfile, PORT
    profile = getattr(app, "_scout_profile", None)
    if type(profile) is CompanionProfile or (profile is None and companion_ready_to_enable(app)):
        return PORT
    return scout_gpio.PORT


def last_check_word(app):
    from quartermaster.ui.scout_link import available
    progress = recovery_view(app)
    if progress:
        return progress["word"], progress["color"]
    if recovery_required(app):
        return ui_message("Interrupted"), AMBER
    if available(app):
        return ui_message("Connect C5"), GOLD
    if scan_snapshot(app).get("scanning") is True:
        return ui_message("Scanning"), GREEN
    checked = getattr(app, "_scout_gpio_last_check", None)
    if checked is not None and checked.status is not None:
        return ui_message("Last verified"), MUTED
    if checked is not None and checked.error:
        return ui_message("Check again"), AMBER
    return ui_message("Check"), GOLD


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
        "2.4 GHz" if bands == {"2.4"} else "5 GHz" if bands == {"5"} else ui_message("Bands pending")


def scan_word(app):
    status = scan_snapshot(app)
    if status.get("scanning") is True:
        return ui_message("Scanning"), GREEN
    if status.get("state") == "ready":
        return ui_message("Ready"), GOLD
    return ui_message("Unavailable"), AMBER


def hardware_card(app):
    """A prepared GPIO slot is not proof that a scanner is physically connected."""
    if not slot_available(app):
        return None
    status = scan_snapshot(app)
    word, color = scan_word(app)
    checked = getattr(app, "_scout_gpio_last_check", None)
    identified = checked is not None and checked.status is not None
    active = status.get("scanning") is True
    detail = (ui_message("%s · %d observations") % (active_band_label(status), status.get("received", 0)) if active else
              ui_message("%s selected · Scan link unavailable") % band_label(app) if identified else
              ui_message("%s selected · Check the C5 in My nodes") % band_label(app))
    return {"tag": "SCOUT", "color": color, "title": "Scout Cap · ESP32-C5",
            "right": word if active else ui_message("Not scanning"), "detail": detail,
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


def blocked(app, own_worker=None, *, recovery=False, allow_preempt_auto=False):
    if not supported(app):
        return ui_message("CardputerZero only")
    if recovery_busy(app):
        return ui_message("Scout recovery is automatic. GPS and other radios are unchanged.")
    auto_worker = getattr(app, "_scout_auto_worker", None) if allow_preempt_auto else None
    if any(worker is not own_worker and worker is not auto_worker for worker, _ in active_checks(app)):
        return ui_message("Finishing the previous Scout check")
    from quartermaster.nodes.scout_managed import RECOVERY_MARK
    from quartermaster.system import hardware
    if hardware.port_mark(managed_port(app)) == RECOVERY_MARK and not recovery:
        return ui_message("Scout link needs recovery before reconnecting.")
    return app.flash_blocked() or (ui_message("Wait for flashing to finish") if app.flashing() else "")


def gps_status(app):
    """Use the existing receiver's snapshot; do not open, configure or restart it."""
    fix = app.gps.snapshot()
    if app.cfg.get("gps_source") == "off":
        return ui_message("Off in Settings"), MUTED
    if fix.get("valid"):
        return ui_message("Locked"), GREEN
    return (ui_message("Acquiring"), GOLD) if fix.get("source", "none") != "none" else (ui_message("Not detected"), MUTED)


class ScoutMenu(Screen, ListMixin):
    title = ui_message("SCOUT CAP")
    ENTRIES = (("gpio", ui_message("Top connector"), ui_message("Check factory firmware while the cap is seated.")),
               ("usb", ui_message("USB connection"), ui_message("Check a detached Scout on USB power alone.")))

    def __init__(self):
        self.index = self.top = 0

    def hints(self, app):
        if not supported(app):
            return super().hints(app)
        return [("OK", ui_message("Open")), ("F/X", ui_message("Move")), ("Esc", ui_message("Back"))]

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
            return empty_state(c, "chip", ui_message("Scout check unavailable"), ui_message("CardputerZero only"))
        c.text((10, TOP + 2), ui_message("Choose the Scout connection"), font("bold", 12), TEXT)
        for index, (_, title, description) in enumerate(self.ENTRIES):
            y = TOP + 28 + index * 36
            if self.index == index:
                c.select(y - 2, 33)
            c.text((12, y), title, font("bold", 12), TEXT)
            c.text((12, y + 17), description, font("ui", 9), MUTED, width=W - 24)
        c.text((10, TOP + 112), ui_message("Status checks keep the installed firmware."), font("ui", 10), MUTED)


class ScoutGPIO(Screen):
    title = ui_message("SCOUT CAP")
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
            return [("Esc", ui_message("Cancel"))]
        if blocked(app):
            return super().hints(app)
        return [("OK", ui_message("Check again") if self.checked_at is not None else ui_message("Check")),
                ("B", ui_message("Bands")), ("Esc", ui_message("Back"))]

    def handle(self, key, app):
        if key == "B" and not key.repeat and supported(app) and not self.worker:
            if recovery_busy(app) or app.wardriving or app.recon_running or app.flashing():
                app.toast(ui_message("Stop scanning and flashing before changing Scout bands"), AMBER, 5)
                return True
            from quartermaster.system.config import SCOUT_SCAN_SETTING
            from quartermaster.ui.screens.dialogs import Picker
            app.push(Picker(ui_message("SCOUT SCAN BANDS"), [(value, label, "") for value, label in SCOUT_SCAN_SETTING[2]],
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
                error = ui_message("Could not complete the Scout check")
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
            return empty_state(c, "chip", ui_message("Scout check unavailable"), ui_message("CardputerZero only"))
        self._restore(app)
        c.text((10, TOP + 2), ui_message("Scout Cap · ESP32-C5 · Top connector"), font("bold", 12), TEXT)
        if self.worker:
            link, color = ui_message("Checking…"), GOLD
        elif self.error:
            link, color = ui_message("Not verified"), AMBER
        elif self.status is not None:
            link, color = ui_message("Verified at last check"), MUTED
        else:
            link, color = ui_message("Not checked"), MUTED
        gps, gps_color = gps_status(app)
        firmware = "Pingequa " + self.status.version if self.status is not None else "—"
        scan, scan_color = scan_word(app)
        live = scan_snapshot(app)
        scan_bands = active_band_label(live) if live.get("scanning") is True else band_label(app)
        rows = ((ui_message("C5 link"), link, color), (ui_message("Firmware"), firmware, TEXT), (ui_message("Host GPS"), gps, gps_color),
                (ui_message("Local scan"), scan_bands + " · " + scan, scan_color))
        for index, (label, value, color) in enumerate(rows):
            y = TOP + 24 + index * 17
            c.text((10, y), label, font("ui", 10), MUTED)
            c.text((89, y), value, font("bold", 10), color, width=W - 99)
        reason = blocked(app, self.worker)
        setup_reason = ""
        if self.worker:
            detail = ui_message("Reading factory status. GPS keeps running.")
        elif reason:
            detail = reason
        elif self.error:
            detail = scout_error(self.error)
        elif self.checked_at is not None:
            age = max(0, int(self.clock() - self.checked_at))
            detail = ui_message("Last checked %d s ago. Press OK to check again.") % age
        else:
            setup_reason = companion_setup_reason(app)
            if setup_reason:
                detail = "Top Header — Host Pin Setup Needed: %s (Scout-Companion-Migration.md)" % setup_reason
            else:
                detail = ui_message("Press OK to check the seated Scout.")
        for index, line in enumerate(c.wrap(detail, W - 20, font("ui", 10))[:2]):
            c.text((10, TOP + 92 + index * 12), line, font("ui", 9),
                   AMBER if self.error or reason or setup_reason else MUTED)
        c.text((10, TOP + 117), ui_message("Factory firmware: hub unavailable."), font("ui", 9), GOLD)
