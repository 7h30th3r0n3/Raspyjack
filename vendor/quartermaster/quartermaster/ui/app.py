"""Navigation, the status bar and key hints, and the main loop."""


from collections import deque
import json
import os
from pathlib import Path
import threading
import time

from PIL import Image

from quartermaster.system.language import message as ui_message
from quartermaster.aircraft import adsb, hackrf, skyview
from quartermaster.alerts import drive_watch, tones
from quartermaster.lora import mesh, radios, session as lora_session, sx1262, topusb
from quartermaster.logbook.wifi_names import NameHistory
from quartermaster.logbook import unlocated
from quartermaster.modes import engine
from quartermaster.modes.engine import DEFAULT_ROOT, Wardrive
from quartermaster.modes.foxhunt import FoxHunt
from quartermaster.modes.recon_engine import AlertSound, Recon
from quartermaster.nodes import flasher
from quartermaster.nodes.biscuit import BiscuitLink
from quartermaster.nodes.esp32 import NodeManager, SCOUT_PLATFORM
from quartermaster.nodes.jcmk import JcmkLink
from quartermaster.online import accounts, updates_check, uploads
from quartermaster.online.setup_server import SetupServer
from quartermaster.online.stats import Stats, path_for
from quartermaster.sdr import runner as stick_runner
from quartermaster.system import config, faults, hardware, launcher, power, powerguard, selfupdate
from quartermaster.system.clock_health import ClockHealth, gps_discrepancy
from quartermaster.ui import fox_screen, icons, lora_screens, recon_screens, screens
from quartermaster.ui.gfx import (ALARM_FILL, AMBER, FOOTER_H, GOLD, GREEN, H, LINE, MUTED, RED, STATUS_H, SURFACE,
                                  TEXT, W, Canvas, clock, dim, font, set_theme)
from quartermaster.ui.keys import navigation
from quartermaster.ui.node_screen import NodeMenu
from quartermaster.ui.radio_screens import RadioMenu
from quartermaster.ui.recording_alerts import RecordingAlerts, storage_status
from quartermaster.ui.stats_screen import StatsPages

STALL_SECONDS = 10
FAULT_LIMIT, FAULT_WINDOW = 3, 10.0
LOW, VERY_LOW, EMPTY = 20, 10, 3
# The Cardputer stops here. Square handhelds keep recording with frequent checkpoints.
SAVE_LEVEL = 5
EMPTY_SECONDS, CLOSING_SECONDS = 15, 10
BATTERY_SILENCE = 60
BANNER_GRACE = 1.0
REPEATING = ("UP", "DOWN", "LEFT", "RIGHT", "PAGEUP", "PAGEDOWN", "BACKSPACE", "DELETE")
NODES_SECONDS = 1.0
PLUGS_SECONDS = 1.0
PORT_WAIT, PORT_STEP = 20.0, 0.1
FLASH_WAIT = 60.0
FINISH_WAIT = 30.0
UPDATE_SECONDS = 2 * 4 * updates_check.TIMEOUT
NODE_ON = ui_message("%s node mode is on. Stop it under Node > %s node first.")
NODE_ON_SHORT = ui_message("%s node mode is on. Stop it under Node.")
GONE = "The node is not plugged in any more. Plug it in again and retry."
FLASH_LAST = ui_message("Battery almost empty. Closing once the board is flashed.")
BUSY = "Something else is using this board's port. Plug the board in again and retry."


def serial_ports(sys_tty=hardware.SYS_TTY, dev=Path("/dev"), by_id=hardware.BY_ID):
    """USB serial ports an ESP32-C5 board may be on: its own USB port first, then the bridges such boards use."""
    links = hardware.by_id_links(by_id)
    found = []
    for name in hardware.usb_serial_names(sys_tty):
        usb_id = hardware.usb_id_of(name, sys_tty)
        if usb_id != hardware.NODE_NATIVE and usb_id not in hardware.NODE_BRIDGES:
            continue
        real = os.path.realpath(str(Path(dev) / name))
        found.append({"name": name, "path": links.get(real, str(Path(dev) / name)), "real": real,
                      "native": usb_id == hardware.NODE_NATIVE})
    return sorted(found, key=lambda port: not port["native"])


class HardwareWatch:
    """Keeps the battery level and the lists of adapters, Bluetooth radios and GPS ports fresh off the screen thread."""

    def __init__(self, interval=5.0, gps_ports=None, battery_reader=None):
        self.interval = interval
        self._gps_ports = gps_ports
        self._battery_reader = battery_reader
        self.adapters, self.bluetooth, self.gps_ports, self.stalled = [], [], [], []
        self.gh0st_bt_blocks = {} if updates_check.on_gh0st() else None
        self.serial_ports = []
        self.sdr, self.decoder, self.sky_use = [], "", ""
        self.hackrfs, self.hackrf_tools = [], None
        self.power = None
        self.hub_power = lambda: False
        self.battery, self._battery_read = None, 0.0
        self.log_folder = self.storage = None
        self._since, self._why = {}, {}
        self._module_index = ()
        self._stop = threading.Event()
        self._thread = None

    def refresh(self):
        level, now = (self._battery_reader or power.battery)(), time.monotonic()
        # The fuel gauge misses a reading now and then, and the battery is still there.
        if level:
            self.battery, self._battery_read = level, now
        elif self._battery_reader is not None or now - self._battery_read > BATTERY_SILENCE:
            self.battery = None
        if self.log_folder is not None:
            self.storage = storage_status(self.log_folder)
        try:
            self.adapters = hardware.wifi_adapters()
            self.bluetooth = hardware.bluetooth_adapters()
            if self.gh0st_bt_blocks is not None:
                self.gh0st_bt_blocks = hardware.bluetooth_blocks()
            self.gps_ports = (self._gps_ports or hardware.gps_candidates)()
            self.serial_ports = serial_ports()
            self.sdr, self.decoder = hardware.rtl_sdr_dongles(), adsb.find_decoder()
            self.sky_use = adsb.in_use() if self.sdr else ""
            self.hackrfs = hackrf.devices()
            self.hackrf_tools = adsb.find_hackrf_tools() if self.hackrfs else None
            found = hardware.stalled_usb_adapters()
            self.power = powerguard.usb_load(hubs_powered=self.hub_power())
        except OSError:
            return
        # A driver needs a few seconds after plugging in; only a lasting stall is worth a warning.
        # A driver disc that turns into an adapter is a new device on the same port, so it gets its few seconds too.
        found = {(item["port"], item["usb_id"], item.get("plugged", "")): item for item in found}
        self._since = {key: self._since.get(key, now) for key in found}
        stalled = {key: item for key, item in found.items() if now - self._since[key] >= STALL_SECONDS}
        # A new driver can bind without unplugging. Recheck after depmod or a binding change,
        # without rereading the kernel log during ordinary refreshes.
        if stalled:
            index = hardware.module_index_state()
            if index != self._module_index:
                self._why.clear()
                self._module_index = index
        reasons = {}
        for key, item in stalled.items():
            prior = self._why.get(key)
            reasons[key] = prior if prior and prior.get("bound") == item.get("bound") else hardware.explain(item)
        self._why = reasons
        self.stalled = list(reasons.values())

    def addresses(self):
        return hardware.local_addresses()

    def start(self):
        self._check()
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, daemon=True, name="hardware")
            self._thread.start()

    def _loop(self):
        while not self._stop.wait(self.interval):
            self._check()

    def _check(self):
        try:
            self.refresh()
        except Exception:
            faults.note("Hardware check")

    def stop(self):
        self._stop.set()


class FlashJob:
    """Flashes one board on a worker thread, so that the screen thread only draws how far it got.

    state is "starting", "writing", "done" or "failed", with error in words when it failed."""

    def __init__(self, nodes, target, mode, flasher_class=flasher.Flasher, manifest=flasher.MANIFEST, *,
                 cardputer=False):
        self.nodes, self.target, self.mode = nodes, target, mode
        self.cardputer = cardputer is True
        self.flasher_class, self.manifest = flasher_class, manifest
        if target.get("profile") in flasher.SCOUT_PROFILES and manifest == flasher.MANIFEST:
            self.manifest = flasher.manifest_for(target["profile"])
        self.state, self.error, self.waiting = "starting", "", False
        self.stage = ui_message("Connecting")
        self.restart_needed = False
        self.done = self.total = 0
        self.path = target["path"]
        self._thread = None

    @property
    def fraction(self):
        return self.done / self.total if self.total else 0.0

    @property
    def needs_boot(self):
        return self.error in (flasher.NO_ANSWER, flasher.UNREADY)

    def start(self):
        self._thread = threading.Thread(target=self.run, daemon=True, name="flash")
        self._thread.start()

    def wait(self, seconds):
        if self._thread is not None:
            self._thread.join(seconds)

    def native(self, path):
        """Whether the board is on the ESP32-C5's own USB port, from the port it is on now."""
        name = os.path.basename(os.path.realpath(path))
        usb_id = hardware.usb_id_of(name, getattr(self.nodes, "sys_tty", hardware.SYS_TTY))
        if self.target.get("profile") in flasher.SCOUT_PROFILES and not usb_id and not name.startswith("ttyACM"):
            return False
        return usb_id == hardware.NODE_NATIVE if usb_id else self.target["native"]

    def node_on(self, path):
        real = os.path.realpath(path)
        detected = getattr(self.nodes, "detected", self.nodes.found)
        return next((node["id"] for node in self.nodes.known() + detected()
                     if node["connected"] and os.path.realpath(node["port"]) == real), None)

    def hold(self, path):
        """Take the port of a board without node firmware. The GPS search or a look for a node may have it for a
        few seconds; the node itself when it turns out to be one."""
        deadline = time.monotonic() + PORT_WAIT
        if hardware.port_mark(path) == "gps":
            raise flasher.FlashError(flasher.GPS_PORT)
        while not hardware.hold_port(path, "flash"):
            if hardware.port_mark(path) == "gps":
                raise flasher.FlashError(flasher.GPS_PORT)
            node_id = self.node_on(path)
            if node_id is not None:
                return node_id
            if hardware.port_mark(path) == "dragon":
                raise flasher.FlashError(flasher.DRAGON)
            if time.monotonic() >= deadline:
                raise flasher.FlashError(BUSY)
            self.waiting = True
            time.sleep(PORT_STEP)
        self.waiting = False
        if hardware.port_mark(path) == "gps":
            hardware.let_go_port(path, "flash")
            raise flasher.FlashError(flasher.GPS_PORT)
        if hardware.port_mark(path) == "dragon":
            hardware.let_go_port(path, "flash")
            raise flasher.FlashError(flasher.DRAGON)
        return None

    def progress(self, done, total):
        self.done, self.total = done, total

    def run(self):
        error, held, path = "", False, None
        identity, firmware, verified = None, None, False
        try:
            if not self.cardputer and (self.target.get("profile") in flasher.SCOUT_PROFILES or
                                       self.manifest in (flasher.SCOUT_MANIFEST, flasher.SCOUT_GPIO_MANIFEST)):
                raise flasher.FlashError(SCOUT_PLATFORM)
            if not self.cardputer:
                # A copied manifest must not bypass the host boundary by changing its path.
                try:
                    index = json.loads(Path(self.manifest).read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    raise flasher.FlashError(flasher.DAMAGED)
                if not isinstance(index, dict):
                    raise flasher.FlashError(flasher.DAMAGED)
                if index.get("profile") in flasher.SCOUT_PROFILES:
                    raise flasher.FlashError(SCOUT_PLATFORM)
            if os.path.basename(os.path.realpath(self.target["path"])).startswith(("ttyAMA", "ttyS", "serial")):
                raise flasher.FlashError(flasher.SCOUT_USB)
            node_id = self.target["node"]
            if node_id is None:
                node_id = self.hold(self.target["path"])
                held = node_id is None
                path = self.target["path"] if held else None
            if node_id is not None:
                node = self.nodes.node(node_id)
                if node is not None and node.get("top_port"):
                    raise flasher.FlashError(flasher.SCOUT_USB)
                if node is not None and node.get("board") == "scout-c5":
                    if not self.cardputer:
                        raise flasher.FlashError(SCOUT_PLATFORM)
                    # Discovery can finish after the port was listed as an unknown ESP32.
                    # Updates preserve the running firmware family; a deliberate first install may change it.
                    flasher.verify_selection(flasher.chip_named("esp32c5"),
                                             self.target.get("expected_chip", "auto"))
                    profile = self.target.get("profile")
                    if self.mode == "update" or not self.target.get("firmware_selected") or \
                            profile not in flasher.SCOUT_PROFILES:
                        profile = screens.node_profile(node)
                    if self.manifest in (flasher.MANIFEST, flasher.SCOUT_MANIFEST, flasher.SCOUT_GPIO_MANIFEST):
                        self.manifest = flasher.manifest_for(profile)
                    self.target = dict(self.target, node=node_id, profile=profile, expected_chip="esp32c5",
                                       configured=node["configured"],
                                       title=node["name"] if node["configured"] else screens.default_name(node))
            if self.target.get("profile") in flasher.SCOUT_PROFILES:
                manifest, _ = flasher.load(self.manifest, "esp32c5")
                if manifest.get("profile") != self.target["profile"]:
                    raise flasher.FlashError(flasher.SCOUT_PROFILE)
                if not self.target.get("scout_detached"):
                    raise flasher.FlashError(flasher.SCOUT_DETACH)
            if node_id is not None:
                self.waiting = False
                if self.mode == "update" and hasattr(self.nodes, "identity_update"):
                    identity = self.nodes.identity_update(node_id)
                path = self.nodes.release(node_id)
                if path is None:
                    raise flasher.FlashError(GONE)
            self.path = path
            if hardware.port_mark(path) == "gps":
                raise flasher.FlashError(flasher.GPS_PORT)
            native = self.native(path)
            if self.target.get("profile") in flasher.SCOUT_PROFILES and not native:
                raise flasher.FlashError(flasher.SCOUT_USB)
            with self.flasher_class(path) as board:
                board.connect(native)
                self.stage = ui_message("Checking chip and image")
                flasher.verify_selection(getattr(board, "chip", None), self.target.get("expected_chip", "auto"),
                                         self.target.get("profile", "standard"), native)
                if identity is not None:
                    index, _ = flasher.load(self.manifest, board.chip.key)
                    firmware = index.get("version")
                self.state = "writing"
                self.stage = ui_message("Writing and verifying")
                try:
                    board.install(self.manifest, self.mode, progress=self.progress)
                except flasher.RestartNeeded:
                    verified = True
                    raise
                verified = True
        except flasher.RestartNeeded:
            self.restart_needed = True
        except flasher.FlashError as exc:
            error = str(exc) or flasher.FAILED
        except Exception:
            faults.note("Flashing a node")
            error = flasher.FAILED
        finally:
            if held:
                hardware.let_go_port(path, "flash")
            if path is not None:
                if verified and identity is not None:
                    self.nodes.verified_identity_update(identity, firmware)
                self.nodes.take_back(path)
        self.error = error
        self.state = "failed" if error else "done"


class App:
    def __init__(self, display, keyboard, gps, cfg, root=DEFAULT_ROOT, splash=True, wardrive=None, recon=None,
                 uploader=None, hw=None, accounts_path=None, config_path=None, tester=uploads.test,
                 setup=SetupServer, nodes=None, flasher_class=flasher.Flasher, updates=updates_check.check, cap=None,
                 viewer=None, intro=None, stats=None, fox=None, stick=None, launcher_link=None, top_board=None,
                 diy_hat=None, scout_profile=None, wifi_names=None):
        self.display, self.keyboard, self.gps, self.cfg = display, keyboard, gps, cfg
        self._restored = cfg.pop("config_restored", None)
        set_theme(cfg.get("theme"))
        from quartermaster.system import language
        from quartermaster.ui.textlayout import language_available
        try:
            code = cfg.get("language", "en")
            language.set_language(code if language_available(code) else "en")
        except language.PackError:
            language.set_language("en")
        self.square = None
        profile = getattr(display, "profile", "cardputer")
        self.cardputer = getattr(display, "profile", None) == "cardputer"
        self._scout_profile = scout_profile if self.cardputer else None
        self.companion_top_reserved = False
        if self.cardputer:
            from quartermaster.nodes.scout_companion_profile import companion_reserved
            self.companion_top_reserved = companion_reserved(self._scout_profile, cardputer=True)
        self.waveshare = profile in ("st7735-128", "st7789-240")
        self.diy_hat = diy_hat if self.waveshare else None
        if profile in ("st7735-128", "st7789-240", "r36max"):
            from quartermaster.ui.square import SquareUI
            self.square = SquareUI(display.width, handheld=profile == "r36max")
        self.root = root
        self.wifi_names = wifi_names if wifi_names is not None else NameHistory(root)
        self.logs_dir = root / "logs"
        self.accounts_path = accounts_path
        self.config_path = config_path
        from quartermaster.system.topboard import TopBoard
        self.top_board = top_board if top_board is not None and not self.companion_top_reserved else TopBoard(
            cfg.get("top_board", "standard"), module=cfg.get("top_module", "none"),
            cardputer=self.cardputer and not self.companion_top_reserved)
        self.nodes = nodes if nodes is not None else NodeManager(
            cfg, rails=getattr(gps, "rails", None), top_reserved=self.top_board.active, allow_scout=self.cardputer)
        if hasattr(self.nodes, "scout_platform"):
            self.nodes.scout_platform(self.cardputer)
        if self.top_board.active:
            self.nodes.use_adapter(self.top_board)
            self.gps.allow_uart = self.top_board.gps_enabled
            if self.top_board.gps_enabled:
                self.gps.uart_guard = self.top_board.gps_port
        self._thread = threading.current_thread()
        self.nodes.on_change = lambda entries: self.on_screen_thread(lambda: self.change("nodes", self.nodes.entries()))
        self.nodes.on_key = lambda key: self.call_soon(lambda: self.change("cluster_key", key))
        if hasattr(self.nodes, "commit_identity"):
            self.nodes.on_identity = lambda request: self.call_soon(lambda: self.node_identity(request))
        self.cap = cap if cap is not None else sx1262.Cap(getattr(gps, "rails", None))
        self.country_asked = False
        self.player = tones.Player(cardputer=profile == "cardputer")
        tones.use_folder(Path(root) / tones.SOUNDS)
        self.prepare_alert_tones()
        from quartermaster.nodes.scout_factory import FactoryScanner
        # The production transport remains unavailable until its GPIO data path
        # is validated. Constructing this source performs no hardware access.
        self.scout = FactoryScanner(cardputer=self.cardputer, band=cfg.get("scout_scan_band", "5"))
        self.wardrive_factory = wardrive or (
            lambda c, g, **extra: Wardrive(c, g, root=root, nodes=self.nodes, cap=self.cap, player=self.player,
                                          scout=self.scout, display_profile=profile, wifi_names=self.wifi_names, **extra))
        self.recon = recon or Recon(cfg, gps, root=root, nodes=self.nodes, sound=AlertSound(self.player),
                                    scout=self.scout, display_profile=profile, wifi_names=self.wifi_names)
        self.fox_factory = fox or (lambda c, device: FoxHunt(c, device, self.gps))
        self.fox = None
        self.viewer_factory = viewer or (lambda: skyview.Viewer(
            root, gps, drive=lambda: self.drive if self.wardriving else None, diy=bool(self.square),
            source=self.cfg.get("adsb_source", "auto"), serial=self.cfg.get("adsb_hackrf_serial", "")))
        self.sky = None
        self.stick_factory = stick or stick_runner.Broker
        self.sticks = None              # what runs a tool on the RTL-SDR stick, made when the first one is asked for
        self._drive_waits = False
        self._drive_wants = (True, False)       # the wardrive last asked for while the stick was let go
        self.lora = None                # the LoRa screen's own listening, only while no wardrive runs
        self.lora_feed = lora_session.Feed()
        self.lora_sender = None         # what the LoRa screen sends through, made when sending is first used
        self.lora_send_choice = None
        self.biscuit = BiscuitLink()
        self.jcmk = JcmkLink()
        self.flasher_class = flasher_class
        self.flash_job = None
        self.updates = updates
        self.update, self._update_ask, self._update_at = None, None, 0.0
        self.update_watch = selfupdate.Watch()
        self.restart_for, self._restart_told = None, False
        self._announced, self._nodes_at = set(), None
        self._cap_state = None
        self._plugs, self._plugs_at = None, None
        self.uploader = uploader or uploads.Uploader(root, cfg, active=self.active_log, accounts_path=accounts_path)
        self._home_wifi = None
        self.uploader.reporter.on_change = lambda: self.call_soon(self.save)
        self.hw = hw or HardwareWatch()
        self.hw.log_folder = self.logs_dir
        self.recording_alerts = RecordingAlerts()
        self.clock_health = ClockHealth() if profile == "cardputer" else None
        self.hw.hub_power = lambda: bool(self.cfg.get("hub_power"))
        self.tester = tester
        self.stats = stats if stats is not None else Stats(path_for(accounts_path))
        self.stats.on_change = lambda: self.call_soon(lambda: None)
        self.setup_class = setup
        self.drive = None
        self.tests = {}
        self.running = True
        self.dirty = True
        self.stack = [screens.Home()]
        if splash and cfg.get("splash", True):
            self.stack.append(screens.Splash(intro))
        elif intro is not None:
            intro.stop()
        self._intro = intro
        self.toast_text, self.toast_color, self.toast_until = "", GOLD, 0.0
        self._booted = False
        self._calls = deque()
        self._files, self._files_at = [], None
        self._upload, self._upload_at = None, None
        self._accounts, self._accounts_stamp = None, None
        self._shade = Image.new("RGBA", (W, H), (0, 0, 0, 170))
        self._faults = []
        self._battery_step, self._empty_since, self._charger_since, self._closing = None, None, None, None
        self._low_since, self._low_charger, self._low_saved = None, None, None
        self._battery_warned = False
        self._battery_notice = None
        self._pressed = None
        self.recon_hidden = None
        self._banners, self._banners_gone, self._banners_on = (), None, None
        self._banner_held = None
        self._deaf = False
        self._finisher = None
        self._scout_auto_worker = None
        self._scout_auto_cancel = None
        self._scout_auto_connected = False
        self._scout_auto_failed_at = None
        self.launcher = launcher_link if launcher_link is not None else launcher.Awake()

    @property
    def screen(self):
        return self.stack[-1]

    @property
    def wardriving(self):
        return self.drive is not None and self.drive.state == "running"

    @property
    def recon_running(self):
        return self.recon.state == "running"

    @property
    def fox_running(self):
        return self.fox is not None and self.fox.running

    def active_log(self):
        return self.drive.active_log() if self.drive is not None else None

    def is_active_log(self, path):
        owns = getattr(self.drive, "owns_log", None)
        return bool(owns(path)) if owns is not None else path == self.active_log()

    def home_wifi(self):
        """Home Wi-Fi, made the first time it is asked for: nothing about it runs before."""
        if self._home_wifi is None:
            from quartermaster.online import homewifi
            self._home_wifi = homewifi.Service(on_change=lambda: self.call_soon(self.stale),
                                               on_joined=lambda: self.call_soon(self.uploader.kick))
        return self._home_wifi

    def accounts(self):
        stamp = accounts.stamp(self.accounts_path)
        if self._accounts is None or stamp != self._accounts_stamp:
            self._accounts, self._accounts_stamp = accounts.load(self.accounts_path), stamp
        return self._accounts

    def upload_status(self, *, fresh=False):
        now = time.monotonic()
        if fresh or self._upload_at is None or now - self._upload_at > 1.5:
            # Once displayed, keep the last complete counts while a background
            # receipt write owns the ledger. Slow fsync must not stop frames or
            # keyboard handling during a drive. Initial reads remain complete.
            refresh = getattr(self.uploader, "poll_status", self.uploader.status) \
                if self._upload is not None and not fresh else self.uploader.status
            current = refresh()
            if current is not None:
                self._upload = current
            self._upload_at = now
        return self._upload

    def log_files(self, refresh=False):
        now = time.monotonic()
        if refresh or self._files_at is None or now - self._files_at > 3:
            active, files = self.active_log(), []
            try:
                paths = sorted(uploads.log_paths(self.logs_dir) + unlocated.local_logs(self.logs_dir), reverse=True)
            except OSError:
                paths = []
            for path in paths:
                try:
                    size = path.stat().st_size
                except OSError:
                    continue
                files.append({"path": path, "name": path.name, "size": size, "active": path == active or self.is_active_log(path),
                              "epoch": screens.log_epoch(path.name), "aircraft": adsb.is_aircraft(path),
                              "mesh": mesh.is_mesh(path), "local": unlocated.is_local(path)})
            self._files, self._files_at = files, now
        return self._files

    def stale(self):
        """Forget cached lists after something changed them."""
        self._files_at = self._upload_at = None
        self.dirty = True

    def push(self, screen):
        self.stack.append(screen)
        self.dirty = True

    def pop(self):
        if len(self.stack) > 1:
            self.stack.pop().closed(self)
        self.dirty = True

    def home(self):
        while len(self.stack) > 1:
            self.stack.pop().closed(self)
        self.dirty = True

    def open(self, name):
        if name == "Wardrive":
            return self.start_wardrive()
        factory = {"Recon": recon_screens.Recon, "Logs": screens.Logs, "Radio": RadioMenu,
                   "Hardware": screens.Hardware,
                   "Settings": lambda: screens.Settings(diy=bool(self.square), updates=self.updates is not None,
                                                        waveshare=self.waveshare, cardputer=self.cardputer),
                   "Keys": screens.Keys, "Node": NodeMenu, "Stats": StatsPages}
        self.home()
        self.push(factory[name]())

    def quit(self):
        self.running = False

    def ask_quit(self):
        if self.flashing():
            return self.toast(ui_message("Wait until the board is flashed"), AMBER)
        said = self.drive.failed if self.wardriving else ""
        detail = ui_message("Finished logs keep uploading next time.")
        if self.wardriving or self.recon_running:
            detail = self.ending(ui_message("The scan stops and its log is saved."), ui_message("The scan stops."))
        elif self.fox_running:
            detail = ui_message("The fox hunt stops.")

        self.confirm(ui_message("Quit Quartermaster?"), detail, ui_message("Quit"), lambda: self.leave(said), danger=True)

    def leave(self, said=""):
        """Quit as asked. A wardrive that turns out not to be saved, when nothing has said so yet, shows why first."""
        drive = self.drive if self.wardriving else None
        self.stop_wardrive(show=False, upload=False)
        if drive is None or drive.failed in ("", said):
            return self.quit()
        self.push(screens.Summary(drive.status()))

    def ending(self, saved, stops):
        """What a dialog says of the wardrive it would end: once rows were lost, why, and never that it is saved."""
        failed = self.drive.failed if self.wardriving else ""
        if failed:
            return "%s %s." % (stops, failed)
        if self.wardriving and self.drive.waiting:
            return ui_message("%s No GPS fix yet, so nothing is logged.") % stops
        if self.wardriving and self.drive.log_path is None and not any(self.companions_heard()):
            if getattr(self.drive, "_local_log", None) is not None:
                return "%s %s." % (stops, ui_message("Local records without GPS are never uploaded"))
            return ui_message("%s Nothing has been logged yet.") % stops
        return saved

    def toast(self, text, color=GOLD, seconds=3.0):
        self.toast_text, self.toast_color, self.toast_until = text, color, time.monotonic() + seconds
        self.dirty = True

    def confirm(self, title, detail, action, callback, danger=False, default=0):
        self.push(screens.Confirm(title, detail, action, callback, danger=danger, default=default))

    def call_soon(self, function):
        """Run a function on the screen thread. Safe to call from any thread."""
        self._calls.append(function)

    def on_screen_thread(self, function):
        """Run a function now on the screen thread, else as soon as the screen thread can."""
        if threading.current_thread() is self._thread:
            function()
        else:
            self.call_soon(function)

    def busy(self, text):
        """Show a notice right away, before a call that takes a few seconds."""
        if self.square:
            self.display.show(self.square.notice(text))
            self._deaf = True
            return
        picture = self.compose()
        c = Canvas()
        c.image.paste(picture, (0, 0))
        c.image.paste(self._shade, (0, 0), self._shade)
        c.rect((50, 68, W - 50, 102), fill=SURFACE, outline=GOLD, radius=8)
        c.text_center(W // 2, 78, text, font("bold", 11), GOLD)
        self.display.show(c.image)
        self._deaf = True

    def save(self):
        try:
            config.save(self.cfg, self.config_path or config.PATH)
            return True
        except OSError:
            self.toast(ui_message("The settings could not be saved"), RED)
            return False

    def node_identity(self, request):
        """Commit a verified node identity on the UI thread without exposing half-saved configuration."""
        def persist(entries):
            if (config.node_entries(self.cfg.get("nodes", [])) != self.nodes.entries() or
                    config.cluster_key(self.cfg.get("cluster_key")) != self.nodes.key):
                return False
            candidate = dict(self.cfg, nodes=entries)
            try:
                config.save(candidate, self.config_path or config.PATH)
            except OSError:
                self.toast(ui_message("Node settings kept. Could not save corrected identity."), AMBER, 8)
                return False
            self.cfg["nodes"] = entries
            return True
        if self.nodes.commit_identity(request, persist):
            self.toast(ui_message("Node updated. Saved node settings kept."), GREEN, 5)
        else:
            self.toast(ui_message("Identity not changed. Saved node settings kept; check My nodes."), AMBER, 8)
        self.dirty = True

    def review_node_identity(self, node_id):
        request = self.nodes.identity_repair(node_id)
        if request is None:
            self.toast(ui_message("Cannot safely match this node. Saved settings kept; check connected boards."), AMBER, 8)
            return
        ticket, link = request["ticket"], request["link"]
        name = ticket["entry"].get("name") or ticket["old"]
        detail = (ui_message("Use %s (%s) settings for %s on %s? Confirm this is the same physical board.") %
                  (name, ticket["old"], link.node_id, os.path.basename(link.real)))
        self.confirm(ui_message("Use saved node settings?"), detail, ui_message("Use settings"), lambda: self.node_identity(request))

    def change(self, key, value):
        if key == "language":
            from quartermaster.system import language
            from quartermaster.ui.textlayout import language_available
            previous = language.current()
            old_setting = self.cfg.get(key, "en")
            try:
                if not language_available(value):
                    raise language.PackError("Text shaping fonts are unavailable")
                language.set_language(value)
            except language.PackError:
                return self.toast(ui_message("Language pack or text shaping is unavailable"), AMBER, 5)
            self.cfg[key] = value
            if not self.save():
                self.cfg[key] = old_setting
                language.set_language(previous)
                return
            self.stale()
            return
        if key == "wifi_channel_priority":
            if value not in ("auto", "popular", "coordinated", "shared"):
                return
            from quartermaster.system.scan_policy import visit_mode
            value = visit_mode(value)
            if self.wardriving or self.recon_running or self._drive_waits or any(
                    getattr(mode, "state", "") == "stopping" for mode in (self.drive, self.recon)):
                return self.toast(ui_message("Stop scanning before changing channel priority"), AMBER, 5)
            previous = self.cfg.get(key, "auto")
            self.cfg[key] = value
            if not self.save():
                self.cfg[key] = previous
                return
            self.recon.cfg = dict(self.cfg)
            self.toast(ui_message("Channel priority saved for the next scan"), GOLD, 5)
            self.stale()
            return
        if key == "radio_assignments":
            from quartermaster.system.radio_choices import entries
            if self.wardriving or self.recon_running:
                return self.toast(ui_message("Stop scanning before changing radio assignments"), AMBER, 5)
            previous = self.cfg.get(key, {})
            self.cfg[key] = entries(value)
            if not self.save():
                self.cfg[key] = previous
                return
            self.recon.cfg = dict(self.cfg)
            self.toast(ui_message("Radio assignment saved for the next scan"), GOLD, 5)
            self.stale()
            return
        if key == "scout_scan_band":
            if not self.cardputer or value not in ("2.4", "5", "all"):
                return
            if self.wardriving or self.recon_running or self.flashing():
                return self.toast(ui_message("Stop scanning and flashing before changing Scout bands"), AMBER, 5)
            previous = self.cfg.get(key, "5")
            if not self.scout.set_band(value):
                return self.toast(ui_message("Wait for the Scout connection to close"), AMBER, 5)
            self.cfg[key] = value
            if not self.save():
                self.cfg[key] = previous
                self.scout.set_band(previous)
                return
            self.toast(ui_message("Scout preference saved; scanning requires a verified link"), GOLD, 5)
            self.stale()
            return
        if key in ("adsb_source", "adsb_hackrf_serial"):
            if self.wardriving or self.sky is not None:
                return self.toast(ui_message("Stop the wardrive and close Aircraft before changing its receiver"), AMBER, 5)
            if key == "adsb_source" and value not in ("auto", "hackrf"):
                return
            if key == "adsb_hackrf_serial" and not isinstance(value, str):
                return
            if key == "adsb_hackrf_serial" and value:
                try:
                    value = hackrf.serial_number(value)
                except ValueError:
                    return self.toast(ui_message("Choose a connected HackRF receiver"), AMBER, 5)
        if self.companion_top_reserved and key in ("top_usb", "top_board", "top_module"):
            return self.toast(ui_message("Paused") + " · Pingequa Companion", AMBER, 5)
        if key in ("top_board", "top_module"):
            from quartermaster.system.topboard import BOARDS, MODULES
            options = BOARDS if key == "top_board" else MODULES
            if self.square or value not in dict(options):
                return
            if key == "top_module" and self.cfg.get("top_board") == "palpack":
                return self.toast(ui_message("PALPack uses a USB scanner and GPIO GPS. No UART node module."), AMBER, 5)
            if self.wardriving or self.recon_running or self.node_mode() or self.flashing():
                return self.toast(ui_message("Stop recording or node work before changing boards"), AMBER, 5)
            old = self.cfg.get(key, options[0][0])
            self.cfg[key] = value
            if not self.save():
                self.cfg[key] = old
                return
            self.toast(ui_message("Saved for next launch. Power off before changing boards."), GOLD, 8)
            self.stale()
            return
        if self.top_board.active and (key in ("top_usb", "top_port") or
                                      (key == "gps_power" and self.top_board.gps_enabled) or
                                      (key == "gps_source" and value == "/dev/ttyS0" and not self.top_board.gps_enabled)):
            return self.toast(ui_message("Paused by %s. See Top board status.") % self.top_board.label, AMBER, 5)
        if key == "pi_hat":
            if not self.waveshare or value not in ("none", "hg"):
                return
            if self.wardriving or self.recon_running or self.flashing():
                return self.toast(ui_message("Stop scanning and flashing before changing the expansion board"), AMBER, 5)
            previous = self.cfg.get(key, "none")
            self.cfg[key] = value
            if not self.save():
                self.cfg[key] = previous
                return
            self.toast(ui_message("Expansion board saved. Applies next launch."), GOLD, 5)
            self.stale()
            return
        if key == "hat_rotation":
            if not self.waveshare:
                return
            from quartermaster.ui import orientation
            orientation.apply(self.display, self.keyboard, value)
        self.cfg[key] = value
        if key == "country":
            self.cfg["country_set"] = True
        if key == "adsb":
            self.cfg["adsb_set"] = True
        self.save()
        if key == "top_port" and value == "node" and self.cfg.get("gps_source") == "/dev/ttyS0":
            self.cfg["gps_source"] = "auto"
            self.gps.mode = "auto"
            self.save()
        if key == "gps_source" and value == "/dev/ttyS0" and self.cfg.get("top_port") == "node" and not self.top_board.active:
            self.cfg["top_port"] = "gps"
            self.save()
        if key == "top_usb":
            self.top_usb.set(value)
            if self.top_usb.held:
                self.toast(ui_message("A LoRa cap is fitted. It uses these pins."), AMBER, 5)
        if key in ("top_port", "gps_source"):
            self.nodes.set_top_port(self.top_board.node_enabled if self.top_board.active else
                                    self.cfg.get("top_port") == "node")
        if key == "gps_source":
            self.gps.mode = value
        if key == "gps_power":
            self.gps.power = value
        if key == "theme":
            set_theme(value)
        if key == "ignore" and self.drive is not None:
            self.drive.set_ignore(value)
        if (key == "ignore" or key.startswith("drive_")) and self.drive is not None and self.wardriving:
            self.drive.set_alerts(self.cfg)
        if key == "auto_upload" and value:
            self.uploader.kick()
        if key == "country":
            self.nodes.set_country(value)
        if key in ("lora_tx", "lora"):
            self.lora_arm()
        if key == "lora" and value is not False and self.cap.state == sx1262.OFF:
            self.cap.state = sx1262.CHECKING
            self.cap.start()
        self.recon.cfg = dict(self.cfg)
        if key in drive_watch.TONE_SETTINGS and not self.wardriving and not self.recon_running:
            self.prepare_alert_tones()
        self.stale()

    def prepare_alert_tones(self):
        """Warm enabled sounds while the Cardputer is idle, without playing or waiting."""
        wanted = drive_watch.tone_requests(self.cfg)
        if wanted and getattr(self.player, "cardputer", False):
            return self.player.prepare(wanted)
        return None

    def top_board_power(self, on=None):
        """A deliberate idle-only power action; None retries a failed setup, with power off."""
        if not self.top_board.active:
            return self.toast(ui_message("Choose a board, then relaunch Quartermaster"), AMBER, 5)
        if self.wardriving or self.recon_running or self.node_mode() or self.flashing() or self.fox_running:
            return self.toast(ui_message("Stop recording or radio work before changing board power"), AMBER, 5)
        ok = self.top_board.prepare(retry=True) if on is None else self.top_board.set_power(on)
        if not ok:
            self.toast(self.top_board.error, RED, 6)
        else:
            self.toast(ui_message("Top board power %s") % self.top_board.status()["power"].lower(), GOLD, 4)
        self.stale()

    def ignore(self, entry):
        entry = entry.strip()[:64]
        entries = list(self.cfg.get("ignore", []))
        if entry and entry not in entries:
            self.change("ignore", (entries + [entry])[:config.MAX_IGNORED])
            self.toast(ui_message("%s will not be logged") % entry)

    def watch_add(self, entry):
        entry = entry.strip()[:config.WATCH_LENGTH]
        entries = list(self.cfg.get("drive_watch", []))
        if entry and entry not in entries:
            self.change("drive_watch", (entries + [entry])[:config.MAX_WATCH])
            self.toast(ui_message("%s will always alert") % entry)

    def silence_alert(self, shown):
        """No more alerts for the device of an alert. It is still logged, unlike an ignored network."""
        watch = self.drive.watch if self.drive is not None else None
        known = watch.silence(shown) if watch is not None else False
        entry = drive_watch.silence_entry(shown)
        if entry:
            entries = [item for item in self.cfg.get("drive_alert_skip", []) if item != entry]
            self.change("drive_alert_skip", (entries + [entry])[-config.MAX_SKIP:])
            if config.is_mac(entry):
                self.toast(ui_message("No more alerts for %s") % (shown.get("name") or entry))
            else:
                self.toast(ui_message("No alerts for %s") % entry)
        elif known and shown.get("transport") == "ble" and shown.get("address_type") in (1, 3):
            self.toast(ui_message("No more alerts this drive. Its address keeps changing."))
        elif known:
            self.toast(ui_message("No more alerts for it on this drive"))
        else:
            self.toast(ui_message("It has no name or address to go by"), AMBER)

    def alert_defaults(self):
        self.change("drive_alert_types", list(drive_watch.DEFAULT_TYPES))
        self.change("drive_alert_sounds", dict(drive_watch.DEFAULT_TONES))
        self.change("drive_alert_mute", [])
        self.toast(ui_message("Alert types and tones restored"))

    def preview(self, tone):
        """Play a tone as it would sound in an alert, at once."""
        if tone == "silent":
            return
        if not self.cfg.get("drive_alert_tones", True):
            return self.toast(ui_message("Alert tones are off"), AMBER)
        if self.cfg.get("drive_alert_volume") == "off":
            return self.toast(ui_message("Tone volume is Silent"), AMBER)
        played = self.player.play(tone, self.cfg.get("drive_alert_volume", "medium"), preview=True)
        if not played or getattr(self.player, "unheard", False):
            self.toast(ui_message("No speaker found"), AMBER)

    def save_key(self, field, value):
        try:
            saved = accounts.update({field: value}, self.accounts_path)
        except OSError:
            return self.toast(ui_message("The key could not be saved"), RED)
        self.keys_changed()
        service = screens.FIELD_SERVICE[field]
        self.tests.pop(service, None)
        if not value:
            self.toast(ui_message("Key removed"))
        elif accounts.configured(saved, service):
            self.toast(ui_message("Saved. Checking it now"))
            self.test_key(service)
        else:
            self.toast(ui_message("Saved. Now add the WiGLE API %s") % (ui_message("token") if field == "wigle_name" else ui_message("name")))

    def keys_changed(self):
        self._accounts = None
        self.uploader.kick()
        self.stale()

    def test_key(self, service):
        if self.tests.get(service, ("",))[0] == "busy":
            return

        def work():
            try:
                outcome = self.tester(service, accounts.load(self.accounts_path))
                self.tests[service] = (outcome.state, outcome.detail)
            except Exception:
                self.tests[service] = (uploads.RETRY, ui_message("The key could not be checked"))
            if self.tests[service][0] == uploads.DONE:
                self.uploader.unblock(service)
            self.call_soon(self.keys_checked)
        self.tests[service] = ("busy", ui_message("Checking with %s…") % accounts.SERVICE_NAMES[service])
        self.dirty = True
        threading.Thread(target=work, daemon=True, name="key-test").start()

    def keys_checked(self):
        self.uploader.kick()
        self.stale()

    def watch_cap(self):
        """A LoRa cap or stick plugged in while Quartermaster runs is looked for again and announced once it is
        found."""
        cap = self.cap
        if not self.wardriving and self.lora is None:
            cap.refresh()
        state = cap.state
        if state == sx1262.FOUND and self._cap_state == sx1262.ABSENT and not self.wardriving:
            self.toast(ui_message("%s found. Mesh nodes are logged on a wardrive.") % cap.label, GREEN, 5)
        self._cap_state = state
        self.top_usb.sync()
        if cap.wants_look() and self.cfg.get("lora", "auto") == "auto" and not self.wardriving and \
                self.lora is None:
            cap.look_again()

    def plugged(self):
        """What is plugged in now that a wardrive uses, by a key that stays the same while it stays plugged in."""
        found = {}
        for adapter in getattr(self.hw, "adapters", ()):
            if adapter.get("external"):
                name = ui_message("%s adapter") % (adapter.get("chipset") or "Wi-Fi")
                found[("wifi", adapter["interface"])] = (name, "", "")
        if getattr(self.hw, "sdr", ()):
            found[("sdr",)] = ("RTL-SDR stick", "", ui_message(". Aircraft paused"))
        if getattr(self.gps, "source", "none") not in ("none", "", None):
            found[("gps",)] = ("GPS", "", ui_message(". Rows wait for a fix"))
        if self.cap.found:
            stick = self.cap.stick if self.cap.kind == "stick" else None
            found[("cap",) if stick is None else ("lorastick", stick.port)] = (
                self.cap.label, ui_message(". Mesh nodes are logged"), ui_message(". LoRa paused"))
        return found

    def watch_plugs(self):
        """During a wardrive, say what was plugged in or pulled out. The wardrive itself follows each of them."""
        now = time.monotonic()
        if self._plugs_at is not None and now - self._plugs_at < PLUGS_SECONDS:
            return
        self._plugs_at = now
        try:
            found = self.plugged()
        except Exception:
            faults.note("Watching what is plugged in")
            return
        before = self._plugs
        self._plugs = found
        if before is None or not self.wardriving:
            return
        # A LoRa wardrive uses the cap or stick and the GPS alone: no other radio coming or going matters to it.
        only = ("gps", "cap", "lorastick") if getattr(self.drive, "lora_only", False) else None
        added = [found[key] for key in found if key not in before and (only is None or key[0] in only)]
        removed = [before[key] for key in before if key not in found and (only is None or key[0] in only)]
        if len(added) + len(removed) > 1:
            self.toast(ui_message("%d devices changed. See Hardware.") % (len(added) + len(removed)), AMBER, 5)
        elif added:
            name, back, _ = added[0]
            self.toast("%s %s%s." % (name, ui_message("found") if name in ("GPS", "LoRa cap") else ui_message("plugged in"), back), GREEN, 5)
        elif removed:
            name, _, gone = removed[0]
            self.toast("%s %s%s." % (name, ui_message("lost") if name == "GPS" else ui_message("removed"), gone), AMBER, 5)

    def watch_nodes(self):
        """Say once per node and session that a node not in the settings was plugged in."""
        now = time.monotonic()
        if self._nodes_at is not None and now - self._nodes_at < NODES_SECONDS:
            return
        self._nodes_at = now
        with self.nodes.lock:
            dragons = [real for real in self.nodes.dragons if real not in self._announced]
        if dragons:
            self._announced.update(dragons)
            self.toast(ui_message("Dragon Detector found. Its alerts join wardrive alerts."), GOLD, 5)
        fresh = [node["id"] for node in self.nodes.found() if node["id"] not in self._announced]
        if fresh:
            self._announced.update(fresh)
            if isinstance(self.screen, screens.Flashing):
                kind, node = self.screen.offer(self)
                fresh = [node_id for node_id in fresh if kind != "add" or node_id != node["id"]]
            if fresh and not isinstance(self.screen, screens.Nodes):
                self.toast(ui_message("New node found. Node > My nodes to add it."), GOLD, 5)

    def add_node(self, node_id, name):
        """Put a node in the settings, and say so. False when there is no room."""
        try:
            self.nodes.add(node_id, name)
        except ValueError as exc:
            self.toast(screens.nodes.node_status(str(exc)), AMBER)
            return False
        self.toast(ui_message("%s added") % name, GREEN)
        return True

    def open_nodes(self, node_id=None):
        """My nodes, in place of the flashing screens, with a node chosen. Asks for the country first, once."""
        while isinstance(self.screen, (screens.Flashing, screens.FlashTargets)):
            self.pop()
        if not isinstance(self.screen, screens.Nodes):
            self.push(screens.Nodes())
        if node_id is not None:
            self.screen.choose(self, node_id)
        if not self.cfg.get("country_set") and not self.wardriving:
            self.push(screens.Picker(ui_message("Where are you?"), [(code, name, "") for code, name in config.COUNTRIES],
                                     self.cfg.get("country"), lambda code: self.change("country", code)))

    def remove_node(self, node_id):
        node = self.nodes.node(node_id)
        self.nodes.remove(node_id)
        self.pop()
        self.toast(ui_message("%s removed") % node["name"])

    def scout_connecting(self):
        """A cached worker check; DIY packages do not import Scout UI modules."""
        worker = getattr(self, "_scout_link_worker", None)
        return self.cardputer and worker is not None and worker.is_alive()

    def reserve_companion_top(self):
        """Synchronize top-header ownership in the running session after handheld Companion enable."""
        self.companion_top_reserved = True
        cap = getattr(getattr(self, "_cap", None), "cap", None)
        if cap is not None:
            cap.reserved = True
            cap.state = sx1262.ABSENT
        top_usb = getattr(self, "top_usb", None)
        if top_usb is not None:
            top_usb.reserved = True

    def cancel_scout_auto(self, *, disconnect_stale=False):
        """Cancel any background top-connector auto-connect attempt and return its worker without blocking UI."""
        cancel = getattr(self, "_scout_auto_cancel", None)
        worker = getattr(self, "_scout_auto_worker", None)
        if cancel is not None:
            cancel.set()
        if disconnect_stale and getattr(self, "_scout_auto_connected", False) and (
                worker is None or not worker.is_alive()):
            self._scout_auto_connected = False
            self.nodes.disconnect_scout()
        return worker

    def disable_scout_companion(self):
        """Disable handheld-enabled Scout Companion opt-in without touching root markers."""
        if not self.cardputer or self.cfg.get("scout_companion_enabled") is not True:
            return False
        from quartermaster.ui import scout_gpio
        if self.wardriving or self.recon_running or self.flashing() or self.scout_connecting() or \
                scout_gpio.recovery_busy(self):
            self.toast(ui_message("Stop scanning and flashing before disabling Scout Companion"), AMBER, 5)
            return False
        auto_worker = getattr(self, "_scout_auto_worker", None)
        if any(worker is not auto_worker for worker, _ in scout_gpio.active_checks(self)):
            self.toast(ui_message("Finishing the previous Scout check"), AMBER, 5)
            return False
        from quartermaster.nodes import scout_companion_profile
        if scout_companion_profile.read() is not None:
            self._scout_companion_marker = (time.monotonic(), True)
            self.dirty = True
            return False
        worker = self.cancel_scout_auto(disconnect_stale=False)
        if worker is not None and worker.is_alive():
            worker.join(2.0)
            if worker.is_alive():
                self.toast(ui_message("Finishing the previous Scout check"), AMBER, 5)
                return False
        prev_enabled = self.cfg.get("scout_companion_enabled")
        self.cfg["scout_companion_enabled"] = False
        if not self.save():
            self.cfg["scout_companion_enabled"] = prev_enabled
            return False
        self._scout_auto_connected = False
        self.nodes.disconnect_scout()
        self._scout_profile = None
        self._scout_companion_host = None
        self._scout_companion_marker = None
        self._scout_auto_failed_at = None
        self.dirty = True
        self.toast(ui_message("Scout Companion disabled. Restart to restore top-port accessories."), GOLD, 6)
        return True

    SCOUT_BOOT_POWER_WAIT = 6.0
    SCOUT_BOOT_POWER_POLL = 0.05
    SCOUT_BOOT_POWER_SETTLE = 1.5
    SCOUT_BOOT_ATTEMPTS = 4
    SCOUT_BOOT_RETRY_DELAY = 0.5

    def _scout_usb_same_board_connected(self, profile, known=None):
        if not hasattr(self.nodes, "scout_usb_connected"):
            return False
        expected_id = profile.expected_factory_id
        if expected_id is None:
            entries = known if known is not None else (self.nodes.known() if hasattr(self.nodes, "known") else [])
            saved_scouts = [node["id"] for node in entries
                            if not node.get("wireless") and node.get("board") == "scout-c5"]
            if len(saved_scouts) == 1:
                expected_id = saved_scouts[0]
        return expected_id is not None and self.nodes.scout_usb_connected(expected_id)

    def _wait_scout_boot_power(self, rails, cancel, should_stop):
        if rails is None:
            return True
        target = Path(hardware.TOP_PORT_POWER)
        rail_path = next((Path(item) for item in getattr(rails, "paths", ()) if Path(item) == target), None)
        if rail_path is None:
            return True
        switched_getter = getattr(rails, "switched_on_at", None)
        cur_initial = power._word(rail_path)
        switched_at = switched_getter(rail_path) if callable(switched_getter) else None
        if cur_initial == "0":
            gps_power = getattr(self.gps, "power", self.cfg.get("gps_power", True))
            gps_mode = getattr(self.gps, "mode", self.cfg.get("gps_source", "auto"))
            if not gps_power or gps_mode in ("off", "gpsd") or (
                    isinstance(gps_mode, str) and ("ttyUSB" in gps_mode or "ttyACM" in gps_mode)):
                return False
            deadline = time.monotonic() + self.SCOUT_BOOT_POWER_WAIT
            powered_on = False
            while not should_stop() and time.monotonic() < deadline:
                cur = power._word(rail_path)
                if cur is not None and cur.isdecimal() and int(cur) > 0:
                    powered_on = True
                    switched_at = (switched_getter(rail_path) if callable(switched_getter) else None) or time.monotonic()
                    break
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                cancel.wait(min(self.SCOUT_BOOT_POWER_POLL, remaining))
            if not powered_on:
                return False
        if switched_at is not None:
            settle_deadline = switched_at + self.SCOUT_BOOT_POWER_SETTLE
            while not should_stop():
                settle_left = settle_deadline - time.monotonic()
                if settle_left <= 0:
                    break
                cancel.wait(min(self.SCOUT_BOOT_POWER_POLL, settle_left))
        return not should_stop()

    def auto_connect_scout(self, trigger="boot"):
        """Silently connect an already-enabled top-connector Companion on boot or activity start."""
        if not self.cardputer or not getattr(self.nodes, "allow_scout", False):
            return False
        if getattr(getattr(self, "top_board", None), "active", False) or \
                self.cfg.get("top_board", "standard") != "standard":
            return False
        if self.scout_connecting() or self.flashing():
            return False
        worker = getattr(self, "_scout_auto_worker", None)
        if worker is not None and worker.is_alive():
            return False
        from quartermaster.nodes.scout_companion import CompanionConnector, CompanionProfile
        profile = getattr(self, "_scout_profile", None)
        if type(profile) is not CompanionProfile or not profile.valid():
            return False
        known = self.nodes.known() if hasattr(self.nodes, "known") else []
        enabled = self.cfg.get("scout_companion_enabled") is True or any(
            not node.get("wireless") and node.get("board") == "scout-c5" for node in known)
        if not enabled:
            return False
        from quartermaster.ui import scout_gpio
        if scout_gpio.recovery_busy(self) or scout_gpio.recovery_required(self):
            return False
        if hasattr(self.nodes, "scout_top_connected") and self.nodes.scout_top_connected():
            return False
        if self._scout_usb_same_board_connected(profile, known):
            return False
        if trigger != "boot" and self._scout_auto_failed_at is not None and \
                time.monotonic() - self._scout_auto_failed_at < 15.0:
            return False

        cancel = threading.Event()
        rails = getattr(self.gps, "rails", None)
        scan_band = self.cfg.get("scout_scan_band", "5")
        max_attempts = max(1, int(self.SCOUT_BOOT_ATTEMPTS)) if trigger == "boot" else 1

        def finish(node_id, cleaned):
            if self._scout_auto_worker is thread:
                self._scout_auto_worker = None
                self._scout_auto_cancel = None
            pending = self._scout_auto_connected
            if cancel.is_set() or not self.running:
                if pending and node_id is not None and not cleaned and not self.scout_connecting():
                    self._scout_auto_connected = False
                    self.nodes.disconnect_scout()
                return
            if not node_id or not pending:
                return
            self._scout_auto_connected = False
            self._scout_auto_failed_at = None
            info = self.nodes.node(node_id)
            if type(getattr(self, "_scout_profile", None)) is CompanionProfile and \
                    info.get("connected") and not info.get("configured") and not info.get("error"):
                self.add_node(node_id, screens.nodes.saved_name(info))
            self.dirty = True

        def should_stop():
            if cancel.is_set() or not self.running or self._scout_auto_worker is not thread:
                return True
            if getattr(getattr(self, "top_board", None), "active", False) or \
                    self.cfg.get("top_board", "standard") != "standard":
                return True
            if self.scout_connecting() or self.flashing():
                return True
            if scout_gpio.recovery_busy(self) or scout_gpio.recovery_required(self):
                return True
            if hasattr(self.nodes, "scout_top_connected") and self.nodes.scout_top_connected():
                return True
            return self._scout_usb_same_board_connected(profile)

        def run():
            node_id = None
            cleaned = False
            failed = False
            try:
                if trigger == "boot" and not self._wait_scout_boot_power(rails, cancel, should_stop):
                    return
                for attempt in range(max_attempts):
                    if should_stop():
                        failed = False
                        break
                    connector = CompanionConnector(cardputer=True, enabled=True, profile=profile,
                                                   cancelled=cancel.is_set, scan_band=scan_band,
                                                   rails=rails, recovery=False)
                    try:
                        node_id = self.nodes.connect_scout(connector)
                        if node_id is not None:
                            self._scout_auto_connected = True
                        failed = False
                        break
                    except Exception as exc:
                        if isinstance(exc, ValueError) and "already connected on USB" in str(exc):
                            failed = False
                            break
                        failed = True
                        if attempt + 1 >= max_attempts or should_stop():
                            break
                        cancel.wait(self.SCOUT_BOOT_RETRY_DELAY)
                if node_id is None and failed and not cancel.is_set() and self.running:
                    self._scout_auto_failed_at = time.monotonic()
            finally:
                if node_id is not None and cancel.is_set() and self._scout_auto_worker is thread:
                    self._scout_auto_connected = False
                    self.nodes.disconnect_scout()
                    cleaned = True
                self.call_soon(lambda: finish(node_id, cleaned))

        thread = threading.Thread(target=run, name="scout-auto-connect", daemon=True)
        self._scout_auto_worker = thread
        self._scout_auto_cancel = cancel
        self._scout_gpio_workers = scout_gpio.active_checks(self) + [(thread, cancel)]
        thread.start()
        return True

    def flash_blocked(self):
        if self.scout_connecting():
            return ui_message("Wait for the Scout connection to finish")
        if self.wardriving:
            return ui_message("Stop the wardrive first")
        if self.recon_running:
            return ui_message("Stop Recon first")
        return ""

    def flashing(self):
        return self.flash_job is not None and self.flash_job.state in ("starting", "writing")

    def ask_flash(self, target):
        blocked = self.flash_blocked()
        if blocked:
            return self.toast(ui_message("%s. Flashing restarts the board.") % blocked, AMBER, 4)
        node = self.nodes.node(target["node"]) if target["node"] else None
        if node is not None and screens.nodes.companion_firmware(node):
            return self.toast(ui_message("Experimental Scout link supports scan and hub controls only"), AMBER, 5)
        if node is not None and node.get("board") == "scout-c5":
            target = dict(target, profile=screens.node_profile(node), expected_chip="esp32c5")
        if target.get("profile") in flasher.SCOUT_PROFILES and not self.cardputer:
            return self.toast(screens.nodes.flash_error(SCOUT_PLATFORM), AMBER, 5)
        if target["node"] is None and not target.get("firmware_selected"):
            options = [("auto", ui_message("Auto-detect ESP32"), ui_message("Standard node firmware")),
                       ("esp32c5", "ESP32-C5", ui_message("2.4 and 5 GHz capable")),
                       ("esp32c3", "ESP32-C3", "2.4 GHz"),
                       ("esp32c6", "ESP32-C6", "2.4 GHz"),
                       ("esp32s3", "ESP32-S3", "2.4 GHz")]
            if self.cardputer:
                options.extend((("scout", ui_message("Scout Cap USB"), ui_message("Use Scout over its USB socket")),
                                ("scout-gpio", ui_message("Scout Cap GPIO (experimental)"), ui_message("Use Scout on the top connector"))))
            initial = target.get("expected_chip", "auto")
            if target.get("profile") in flasher.SCOUT_PROFILES:
                initial = target["profile"]
                options = [option for option in options if option[0] in flasher.SCOUT_PROFILES]

            def firmware(choice):
                selected = dict(target, firmware_selected=True,
                                profile=choice if choice in flasher.SCOUT_PROFILES else "standard",
                                expected_chip="esp32c5" if choice in flasher.SCOUT_PROFILES else choice)
                self.ask_flash(selected)

            return self.push(screens.Picker(ui_message("Node firmware"), options, initial, firmware))
        if target["node"] is None:
            return self.confirm(ui_message("Install the node firmware?"), ui_message("This erases the board and its settings. It installs "
                                "Quartermaster Node firmware and takes about a minute."), ui_message("Install"), lambda: self.flash(target, "first"),
                                default=1)

        def install(mode, selected, confirm=False):
            lost = self.pairing_lost(target["node"]) if mode == "first" else ""
            if lost or confirm:
                self.confirm(ui_message("Install from scratch?"), ui_message("This erases the board and its settings. ") + lost, ui_message("Install"),
                             lambda: self.flash(selected, mode), danger=True)
            else:
                self.flash(selected, mode)

        def chosen(mode):
            if self.cardputer and mode == "first" and target.get("native") and \
                    target.get("expected_chip") == "esp32c5":
                def profile(choice):
                    selected = dict(target, profile=choice, expected_chip="esp32c5", firmware_selected=True)
                    install(mode, selected, confirm=True)

                options = [("standard", ui_message("Standard ESP32-C5"), ui_message("Regular node firmware")),
                           ("scout", ui_message("Scout Cap USB"), ui_message("Use Scout over its USB socket")),
                           ("scout-gpio", ui_message("Scout Cap GPIO (experimental)"), ui_message("Use Scout on the top connector"))]
                if target.get("profile") in flasher.SCOUT_PROFILES:
                    options = options[1:]
                return self.push(screens.Picker(ui_message("Node firmware"), options, target.get("profile", "standard"), profile))
            install(mode, target)
        options = [("update", ui_message("Update"), ui_message("keeps its settings")), ("first", ui_message("First install"), ui_message("erases the board"))]
        self.push(screens.Picker(ui_message("How to flash it?"), options, target["mode"], chosen))

    def pairing_lost(self, node_id):
        """What erasing a node in My nodes also takes: the wireless nodes the hub knows, or a wireless node's place
        on the hub. "" when nothing more."""
        node = self.nodes.node(node_id) if node_id else None
        if node is None or not node["configured"]:
            return ""
        count = self.nodes.wireless()
        if count and not self.nodes.stranded(node_id):
            return ui_message("Your %s must be added again. Hold BOOT on each one for 2 seconds.") % \
                screens.plural(count, ui_message("wireless node"))
        if node["wireless"]:
            return ui_message("It must be added to the hub again. Hold BOOT on it for 2 seconds.")
        return ""

    def flash(self, target, mode):
        """Flash a board on a worker thread, and show how far it got."""
        blocked = self.flash_blocked()
        if blocked:
            return self.toast(ui_message("%s. Flashing restarts the board.") % blocked, AMBER, 4)
        if self.flashing():
            return self.toast(ui_message("Another board is being flashed"), AMBER)
        node = self.nodes.node(target["node"]) if target["node"] else None
        if node is not None and screens.nodes.companion_firmware(node):
            return self.toast(ui_message("Experimental Scout link supports scan and hub controls only"), AMBER, 5)
        self.cancel_scout_auto()
        if node is not None and node.get("board") == "scout-c5" and (mode == "update" or
                                                                   target.get("profile") not in flasher.SCOUT_PROFILES):
            target = dict(target, profile=screens.node_profile(node), expected_chip="esp32c5")
        if target.get("profile") in flasher.SCOUT_PROFILES:
            if not self.cardputer:
                return self.toast(screens.nodes.flash_error(SCOUT_PLATFORM), AMBER, 5)
            if not target.get("native") or node is not None and node.get("top_port"):
                return self.toast(screens.nodes.flash_error(flasher.SCOUT_USB), AMBER, 5)
            if not target.get("scout_detached"):
                return self.confirm(ui_message("Scout detached?"), ui_message("Remove Scout from the top connector. Power it only "
                                    "through its USB socket while flashing."), ui_message("Detached"),
                                    lambda: self.flash(dict(target, scout_detached=True), mode))
        before = [node["id"] for node in self.nodes.found()]
        self.flash_job = FlashJob(self.nodes, target, mode, self.flasher_class, cardputer=self.cardputer)
        self.flash_job.start()
        self.push(screens.Flashing(self.flash_job, before))

    def retry_flash(self, job, mode=None):
        """Try again on the same board: as a node if it came back as one, else on the port it was on."""
        target = dict(job.target)
        node = self.nodes.node(target["node"]) if target["node"] else None
        if node is None or not node["connected"]:
            target.update(node=None, path=job.path)
        while isinstance(self.screen, (screens.Flashing, screens.Confirm)):
            self.pop()
        self.flash(target, mode or job.mode)

    def check_updates(self):
        """Ask in the background whether a newer Quartermaster is out. Nothing is downloaded."""
        if self.update_state()[0] == "busy":
            return
        ask = object()

        def work():
            try:
                state, _, text = self.updates()
            except Exception:
                faults.note("Update check")
                state, text = updates_check.UNKNOWN, updates_check.UNKNOWN_TEXT
            if self._update_ask is ask:
                self.update = (state, text)
            self.call_soon(lambda: None)
        self.update, self._update_ask, self._update_at = ("busy", ""), ask, time.monotonic()
        self.dirty = True
        threading.Thread(target=work, daemon=True, name="update-check").start()

    def update_state(self):
        """(state, words) of the last check. One with no answer after UPDATE_SECONDS counts as offline, because the
        timeout of each request does not bound the name lookup."""
        state, text = self.update or ("", "")
        if state == "busy" and time.monotonic() - self._update_at >= UPDATE_SECONDS:
            return updates_check.OFFLINE, updates_check.OFFLINE_TEXT
        return state, text

    def setup_server(self):
        def changed():
            self.call_soon(self.keys_changed)
            self.call_soon(lambda: self.toast(ui_message("Keys saved from the setup page"), GREEN))

        def ignored(items):
            self.call_soon(lambda: self.change("ignore", list(items)))

        def tested(service, saved):
            outcome = self.tester(service, saved)
            if outcome.state == uploads.DONE:
                self.uploader.unblock(service)
                self.uploader.kick()
            return outcome
        return self.setup_class(self.logs_dir, self.cfg, self.accounts_path, on_keys=changed, on_ignore=ignored,
                                on_upload=lambda: self.call_soon(self.upload_now), tester=tested,
                                marks=self.uploader.marks, diy=bool(self.square), sounds_dir=self.root / tones.SOUNDS,
                                on_sound=lambda name: self.call_soon(
                                    lambda: self.toast(ui_message("Sound %s saved from the setup page") % name, GREEN)))

    def stick_tool(self):
        """What starts the tools that open the RTL-SDR stick outside a wardrive, one at a time."""
        if self.sticks is None:
            self.sticks = self.stick_factory()
        return self.sticks

    def stick_yields(self, then):
        """True when a tool still has the RTL-SDR stick. It is asked to let go, and then() runs on the screen thread
        once the stick is free, so that what wanted the stick never opens it while the tool still has it."""
        if self.sticks is None or not self.sticks.holder:
            return False
        if not self._drive_waits:
            self._drive_waits = True

            def free():
                self._drive_waits = False
                then()
            self.sticks.stop(lambda: self.call_soon(free))
        return True

    def sky_open(self):
        """The aircraft viewer's session, started when its screen opens."""
        if self.sky is None:
            self.sky = self.viewer_factory()
            self.sky.start()
        return self.sky

    def sky_close(self):
        """End the viewer's session with its screen. A capture still running is saved, and the stick is let go."""
        viewer, self.sky = self.sky, None
        if viewer is None:
            return
        try:
            name = viewer.stop()
        except Exception:
            faults.note("Closing the aircraft viewer")
            return
        if name:
            self.toast(ui_message("Capture saved in quartermaster/aircraft"), GREEN, 5)

    def lora_open(self):
        """The listener the LoRa screen shows, with the screen's feed on it, or None when nothing listens. During a
        wardrive that is the wardrive's own listener, which is only looked at. Outside one, listening starts here
        and lasts until lora_close."""
        if self.wardriving:
            self._lora_stop()
            live = self.drive.mesh
        else:
            live = self.lora
            if live is None and lora_screens.why_quiet(self) is None:
                live = lora_session.Session(self.gps, self.cap.radio, self.lora_plan())
                live.presence = self._lora_presence
                self.lora = live
                self.lora_arm()
                live.begin()
        if live is not None and self.lora_feed not in live.taps:
            live.taps = (self.lora_feed,)
        if live is not None and live is self.lora and live.state == mesh.LISTENING and \
                self.cap.state == sx1262.ABSENT:
            self.cap.state = sx1262.FOUND       # set to On, the cap was never looked for: listening found it
        return live

    def lora_sending(self):
        """What the LoRa screen sends through. Made when first asked for, so nothing of it loads before."""
        if self.lora_sender is None:
            from quartermaster.lora import sending
            self.lora_sender = sending.Sender(lambda: self.cfg, self.lora_feed)
        return self.lora_sender

    def lora_arm(self):
        """Let the LoRa screen's own listening send while sending is on, and leave this device's own node out of
        what it hears. A wardrive's listener is never let: it only listens."""
        live = self.lora
        if live is None:
            return
        if self.cfg.get("lora_tx") is True and self.cfg.get("lora", "auto") is not False:
            sender = self.lora_sending()
            live.own = sender.own()
            self.lora_feed.own = sender.node
            live.permit = sender.permit
        else:
            live.permit = None

    def lora_plan(self):
        """What the LoRa screen listens to by itself: the saved choice, or everything in turn where the country has
        no such channel."""
        country = self.cfg.get("country", "US")
        return sx1262.listen(country, self.cfg.get("lora_listen", "all")) or sx1262.plan(country)

    def lora_listen(self, choice):
        """Listen to another choice of sx1262.LISTEN from now on, and keep it. Only the screen's own listening
        changes: a wardrive always listens to everything in turn."""
        self.change("lora_listen", choice)
        if self.lora is not None:
            self.lora.replan(self.lora_plan())

    def lora_close(self):
        """End what the LoRa screen started, and stop telling it of the wardrive's packets."""
        self._lora_stop()
        live = getattr(self.drive, "mesh", None)
        if live is not None:
            live.taps = ()
        self.lora_feed.clear()

    def _lora_stop(self):
        live, self.lora = self.lora, None
        if live is not None:
            live.taps = ()
            try:
                live.stop()
            except Exception:
                faults.note("Closing the LoRa screen")

    def _lora_presence(self, present):
        self.cap.state = sx1262.FOUND if present else sx1262.ABSENT

    @property
    def cap(self):
        """The LoRa radio: the cap, or a USB LoRa stick when no cap is found. Either one is "the cap" to the rest of
        the app."""
        return self._cap

    @cap.setter
    def cap(self, cap):
        self._cap = cap if isinstance(cap, radios.Lora) else radios.Lora(cap)
        self._cap.source = self.cfg.get("lora_source", "auto")
        reserved = self.top_board.active or self.companion_top_reserved
        if reserved:
            self._cap.cap.reserved = True
            self._cap.cap.state = sx1262.ABSENT
        self.top_usb = topusb.TopUsb(self._cap.cap, reserved=reserved)
        self.top_usb.want = bool(self.cfg.get("top_usb"))

    def node_mode(self):
        """The name of the node mode that runs, or None."""
        return "Biscuit" if self.biscuit.running else "JCMK" if self.jcmk.running else None

    def node_mode_on(self):
        """Say that a node mode runs and where to stop it. False when none runs."""
        mode = self.node_mode()
        if mode:
            self.toast(NODE_ON % (mode, mode) if self.square else NODE_ON_SHORT % mode, AMBER, 4)
        return bool(mode)

    def lora_drive_heard(self):
        """How many mesh nodes a running LoRa wardrive has heard: what it has to save. 0 on any other wardrive."""
        drive = self.drive
        if not self.wardriving or not getattr(drive, "lora_only", False):
            return 0
        return getattr(drive.mesh, "count", 0) or 0

    def companions_heard(self):
        """Aircraft and mesh records a running drive can save even without a Wi-Fi CSV."""
        if not self.wardriving:
            return 0, 0
        return tuple(getattr(getattr(self.drive, side, None), "count", 0) or 0
                     for side in ("aircraft", "mesh"))

    def start_wardrive(self, ask=True, lora_only=False):
        """lora_only: a LoRa wardrive, which logs mesh nodes with the LoRa cap and starts no other radio."""
        if self.scout_connecting():
            self.toast(ui_message("Wait for the Scout connection to finish"), AMBER, 5)
            return False
        if self.node_mode_on():
            return False
        if self.wardriving:
            if not isinstance(self.screen, screens.Wardrive):
                self.home()
                self.push(screens.Wardrive(self))
            return True
        battery = self.hw.battery
        if not self.square and battery and not battery["charging"] and battery["percent"] <= SAVE_LEVEL:
            self.toast(ui_message("Low battery. Plug in to start a wardrive."), RED, 5)
            return False
        if lora_only:
            quiet = lora_screens.why_quiet(self)
            if quiet:
                self.toast(quiet[0], AMBER, 5)
                return False
        # The one asked for last is the one that starts: a full Wardrive pressed after a LoRa one, or the other
        # way round, while the stick is let go.
        self._drive_wants = (ask, lora_only)
        if self.stick_yields(lambda: self.start_wardrive(*self._drive_wants)):
            # A check of the stick is still running. It ends first: the wardrive starts by itself a moment later.
            self.toast(ui_message("Letting go of the RTL-SDR stick"), GOLD, 3)
            return False
        if self.sky is not None:
            self.home()
        if self.recon_running:
            self.confirm(ui_message("Stop Recon first?"), ui_message("Recon and a wardrive never run together. Recon stops and the "
                         "wardrive starts."), ui_message("Start wardrive"),
                         (lambda: self._swap_to_wardrive(True)) if lora_only else self._swap_to_wardrive, default=1)
            return False
        if not lora_only and ask and self.ask_country():
            return False
        drive = self.wardrive_factory(self.cfg, self.gps, **({"lora_only": True} if lora_only else {}))
        if drive.leftovers():
            self.busy(ui_message("Finishing the last wardrive…"))
        self._lora_stop()       # the wardrive listens with the cap itself: the LoRa screen lets go of it first
        if self.lora_sender is not None or self.cfg.get("lora_tx") is True:
            # A relay may still repeat what this device sent a moment ago: that is not a node met on the drive.
            drive.mesh_own = self.lora_sending().own()
        try:
            drive.start()
        except RuntimeError as exc:
            self.toast(str(exc) or ui_message("The wardrive could not start"), RED, 5)
            return False
        except OSError as exc:
            self.toast(ui_message("The logs folder cannot be used: %s") % (exc.strerror or exc), RED, 5)
            return False
        self.drive = drive
        self.recording_alerts = RecordingAlerts()
        self._battery_warned = False
        self.stale()
        self.home()
        self.push(screens.Wardrive(self))
        if not lora_only:
            self.auto_connect_scout("activity")
        if self.hw.stalled and not lora_only:
            label = self.hw.stalled[0]["label"]
            text = ui_message("%s is not starting. See Hardware") % label
            if not (screens.Wardrive.warning(self, drive.status()) or ("",))[0].startswith(text):
                if not self.square and font("bold", 10).getlength(text) > W - 32:
                    text = text.replace(label, label.split(" (")[0], 1)
                self.toast(text, AMBER, 5)
        return True

    def ask_country(self):
        """The LoRa band depends on the country, so with the cap found and no country chosen yet, ask once."""
        if self.square or self.country_asked or self.cfg.get("country_set") or not self.cap.found or \
                self.cfg.get("lora", "auto") is False:
            return False
        self.country_asked = True

        def chosen(value):
            self.change("country", value)
            self.start_wardrive(ask=False)
        self.push(screens.Picker(ui_message("Where are you?"), [(value, text, "") for value, text in config.COUNTRIES],
                                 self.cfg.get("country"), chosen))
        return True

    def _swap_to_wardrive(self, lora_only=False):
        self.stop_recon()
        self.start_wardrive(lora_only=lora_only)

    def ask_stop_wardrive(self):
        self.push(screens.Confirm(ui_message("Stop the wardrive?"),
                                  self.ending(ui_message("The log is saved and sent to your upload sites."),
                                              ui_message("The wardrive stops.")),
                                  ui_message("Stop") if self.drive.waiting else ui_message("Stop + save"), self.stop_wardrive, default=1,
                                  extra=(ui_message("Stop, don't save"), self.ask_discard_wardrive,
                                         ui_message("The wardrive stops and is thrown away. You are asked once more first."))))

    def sent_early(self, names):
        """Whether an upload site already has a part of a log, or is being sent one now. On a long drive finished
        parts are sent while it still runs, and what a site has stays there."""
        names, state, sending = set(names), self.uploader.ledger.state, self.uploader.current
        return bool(sending and sending[0] in names) or any(
            state(name, site) in (uploads.DONE, uploads.DUPLICATE) for name in names for site in uploads.SERVICES)

    def ask_discard_wardrive(self):
        if not self.wardriving:
            return
        found = self.drive.tracker.summary()
        aircraft, mesh_nodes = self.companions_heard()
        parts = [screens.plural(found["wifi"], "network")] if found["wifi"] or not (aircraft or mesh_nodes) else []
        if found["ble"]:
            parts.append(screens.plural(found["ble"], ui_message("Bluetooth device")))
        if aircraft:
            parts.append(ui_message("{:,} aircraft").format(aircraft))
        if mesh_nodes:
            parts.append(screens.plural(mesh_nodes, ui_message("mesh node")))
        lost = ui_message(" and ").join(parts)
        if getattr(self.drive, "lora_only", False):
            lost = screens.plural(self.lora_drive_heard(), ui_message("mesh node"))
        if self.sent_early(path.name for path in self.drive.log_paths):
            detail = ui_message("%s will be removed from this device. Parts already uploaded stay on the upload sites.")
        else:
            detail = ui_message("%s will be lost. No recording is kept or uploaded.")
        detail = detail % lost
        if not getattr(self.drive, "lora_only", False):
            detail += " " + ui_message("Remembered Wi-Fi names are kept.")
        self.confirm(ui_message("Throw away this wardrive?"), detail, ui_message("Throw away"), self.discard_wardrive, danger=True)

    def discard_wardrive(self):
        """Stop the wardrive and remove its recording files. Nothing more of it is uploaded, and the toast says
        what happened: files that could not be removed, or parts an upload site already had."""
        if not self.wardriving:
            return
        self.busy(ui_message("Stopping the wardrive…"))
        drive = self.drive
        drive.discard()
        self.recording_alerts.notice = None
        sent = self.sent_early(drive.removed)
        for name in drive.removed:
            self.uploader.ledger.forget(name)
        self.stale()
        self.home()
        if drive.failed:
            self.toast(drive.failed, RED, 5)
        elif sent:
            self.toast(ui_message("Wardrive thrown away. Uploaded parts stay on the sites."), GOLD, 5)
        else:
            self.toast(ui_message("Wardrive thrown away. Recording not kept."), GOLD, 5)

    def stop_wardrive(self, show=True, upload=True, *, low_battery=False):
        if not self.wardriving:
            return
        if low_battery:
            self._deaf = True
            try:
                self.display.show(self.compose())
            except Exception:
                faults.note("Showing the low battery warning")
            # Preserve buffered rows before stop waits for devices and finishes the files.
            try:
                self.drive.checkpoint()
            except Exception:
                faults.note("Saving the wardrive on a low battery")
        else:
            self.busy(ui_message("Saving the wardrive…"))
        self.drive.stop()
        self.recording_alerts.notice = None
        if not low_battery and self._closing is None:
            self.recording_alerts.check_write(self)
        status = self.drive.status()
        self.stale()
        if upload:
            self.uploader.kick()
        if show:
            self.home()
            self.push(screens.Summary(status))
            counts = self.drive.watch.summary() if self.drive.watch is not None else {}
            if counts:
                self.toast(ui_message("Alerts on this drive: %s") % drive_watch.summary_text(counts), GOLD, 5)

    def toggle_recon(self):
        if self.recon_running:
            flagged = self.recon.summary()["flagged_total"]
            self.stop_recon()
            return self.toast(ui_message("Recon stopped. %s flagged") % screens.plural(flagged, "device"))
        if self.wardriving:
            return self.confirm(ui_message("Stop the wardrive first?"), self.ending(
                ui_message("Recon and a wardrive never run together. The wardrive is saved and Recon starts."),
                ui_message("The wardrive stops and Recon starts.")), ui_message("Start Recon"), self._swap_to_recon, default=1)
        self.start_recon()

    def _swap_to_recon(self):
        drive = self.drive
        self.stop_wardrive(show=False)
        self.start_recon()
        if drive.failed:
            self.toast(drive.failed, RED, 5)

    def start_recon(self):
        if self.scout_connecting():
            return self.toast(ui_message("Wait for the Scout connection to finish"), AMBER, 5)
        if self.node_mode_on():
            return
        self.recon.cfg = dict(self.cfg)
        try:
            self.recon.start()
        except RuntimeError as exc:
            return self.toast(str(exc) or ui_message("Recon could not start"), RED, 5)
        except OSError as exc:
            return self.toast(ui_message("Recon could not start: %s") % (exc.strerror or exc), RED, 5)
        if not isinstance(self.screen, recon_screens.Recon):
            self.home()
            self.push(recon_screens.Recon())
        self.toast(ui_message("Recon started"), GREEN)
        self.auto_connect_scout("activity")

    def start_fox(self, device):
        """Stop Recon and hunt one device from its list with every radio that can hear it."""
        if self.fox is not None:
            return
        hunt = self.fox_factory(self.cfg, device)
        self.busy(ui_message("Starting the fox hunt…"))
        self.recon.stop()
        self.player.hush()
        try:
            hunt.start()
        except RuntimeError as exc:
            self.start_recon()
            return self.toast(str(exc) or ui_message("The fox hunt could not start"), RED, 5)
        self.fox = hunt
        self.push(fox_screen.FoxHunt(hunt.target))

    def end_fox(self, resume=False):
        """Stop the hunt. Going back from it starts Recon again, so the list fills up as before."""
        hunt, self.fox = self.fox, None
        if hunt is None:
            return
        self.busy(ui_message("Stopping the fox hunt…"))
        hunt.stop()
        self.dirty = True
        if resume and self.running:
            self.call_soon(self._resume_recon)

    def _resume_recon(self):
        if not self.recon_running and not self.wardriving and self.fox is None:
            self.start_recon()

    def stop_recon(self):
        if self.recon_running:
            self.busy(ui_message("Stopping Recon…"))
            self.recon.stop()
            self.dirty = True

    def upload_now(self, name=None):
        if not accounts.ready(self.accounts()):
            return self.toast(ui_message("Add a key first under Settings > Keys"), AMBER, 4)
        if not self.upload_status(fresh=True)["files"]:
            return self.toast(ui_message("There are no finished logs to send yet"), AMBER)
        queued = self.uploader.send_again(name)
        self.stale()
        if type(queued) is int:
            if not queued:
                if self.upload_status(fresh=True).get("queue_error"):
                    return self.toast(ui_message("Upload queue could not be saved. Check storage."), AMBER, 5)
                return self.toast(ui_message("No uploads queued. Check log status."), AMBER)
            return self.toast(ui_message("Queued: %s") % screens.plural(queued, "upload"))
        # Older injected uploaders may not expose the admitted batch size.
        self.toast(ui_message("Uploading now"))

    def delete_log(self, entry):
        from quartermaster.system import performance
        path = entry["path"]
        if self.is_active_log(path):
            return self.toast(ui_message("Stop the wardrive before deleting its log"), AMBER)
        try:
            path.unlink()
        except OSError:
            return self.toast(ui_message("The log could not be deleted"), RED)
        summary = adsb.summary_path(path) if entry.get("aircraft") else mesh.summary_path(path) if entry.get("mesh") \
            else unlocated.summary_path(path)
        try:
            summary.unlink()
        except OSError:
            pass
        local_left = False
        if not (entry.get("aircraft") or entry.get("mesh")):
            for local in unlocated.companions(path):
                try:
                    local.unlink(missing_ok=True)
                except OSError:
                    local_left = True
            try:
                performance.path_for(unlocated.base(path)).unlink(missing_ok=True)
            except OSError:
                pass
        self.uploader.ledger.forget(path.name)
        self.stale()
        self.pop()
        self.toast(ui_message("Some local recording files could not be deleted") if local_left else
                   ui_message("Log deleted"), RED if local_left else GREEN)

    def compose(self):
        top = self.stack[-1]
        modal = isinstance(top, screens.Modal)
        under = next(s for s in reversed(self.stack) if not isinstance(s, screens.Modal))
        if not self.square:
            c = Canvas()
            if under.chrome:
                self.status_bar(c, under)
            under.render(c, self)
        shown = self.banners(under, modal)
        if shown:
            self._banners, self._banners_gone, self._banners_on = shown, None, top
        elif self._banners and self._banners_gone is None:
            self._banners_gone = time.monotonic()
        if self.square:
            return self.square.render(self, shown)
        if "recon" in shown:
            recon_screens.alert_banner(c, self, under)
        if "drive" in shown:
            recon_screens.drive_alert_banner(c, self, under)
        banner = bool(shown) and recon_screens.banner_y(self, under) == recon_screens.BANNER_TOP
        if modal:
            c.image.paste(self._shade, (0, 0), self._shade)
            top.render(c, self)
        if under.chrome:
            self.footer(c, top)
        if self._battery_notice:
            message, _ = self._battery_notice
            battery = self.hw.battery
            title = ui_message("LOW BATTERY") + ("  %d%%" % battery["percent"] if battery else "")
            c.image.paste(self._shade, (0, 0), self._shade)
            c.rect((18, 42, W - 18, 128), fill=ALARM_FILL, outline=RED, radius=9, width=2)
            c.text_center(W // 2, 53, title, font("bold", 16), RED)
            c.text_center(W // 2, 79, message, font("bold", 12), TEXT)
            c.text_center(W // 2, 102, ui_message("Plug in the charger."), font("ui", 11), TEXT)
        elif self.recording_alerts.notice:
            self.recording_alerts.draw(c, STATUS_H)
        elif self.toast_text and time.monotonic() < self.toast_until:
            f = font("bold", 10)
            width = min(W - 16, int(c.text_width(self.toast_text, f)) + 24)
            x, y = (W - width) // 2, recon_screens.BANNER_TOP - 22 if banner else H - FOOTER_H - 24
            c.rect((x, y, x + width, y + 18), fill=SURFACE, outline=self.toast_color, radius=9)
            c.text_center(W // 2, y + 3, c.fit(self.toast_text, width - 16, f), f, self.toast_color)
        return c.image

    def banners(self, under=None, modal=False):
        """Which alert banners the screen shows now: "recon", "drive" or both."""
        if under is None:
            modal = isinstance(self.stack[-1], screens.Modal)
            under = next(s for s in reversed(self.stack) if not isinstance(s, screens.Modal))
        if not under.chrome or modal or isinstance(under, recon_screens.Recon):
            return ()
        shown = ("recon",) if recon_screens.fresh_alert(self) else ()
        if not isinstance(under, (recon_screens.DriveAlerts, recon_screens.DriveAlertDetail)) and \
                recon_screens.drive_alert(self) is not None:
            shown += ("drive",)
        return shown

    def banner_key(self, key):
        """Del hides the banners on screen, Q makes wardrive alerts quiet for 10 minutes. A banner that went a
        moment before the press still counts on the same screen, so the key does not fall through to it."""
        if key.repeat:
            return key.name == self._banner_held
        self._banner_held = None
        if key.name not in ("BACKSPACE", "DELETE", "Q") or self.screen.text_mode:
            return False
        shown = self.banners()
        if not shown and self._banners and self._banners_gone is not None and self.stack[-1] is self._banners_on \
                and time.monotonic() - self._banners_gone < BANNER_GRACE:
            shown = self._banners
        if key == "Q":
            if "drive" not in shown or not recon_screens.toggle_quiet(self):
                return False
            self._banners, self._banner_held = (), key.name
            return True
        if not shown:
            return False
        watch = self.drive.watch if self.drive is not None and self.wardriving else None
        if watch is not None:
            watch.hide()
        if self.recon.alerts:
            self.recon_hidden = self.recon.alerts[0]
        self._banners, self._banner_held = (), key.name
        return True

    def status_bar(self, c, screen):
        c.rect((0, 0, W, STATUS_H - 1), fill=SURFACE)
        c.line((0, STATUS_H, W, STATUS_H), fill=LINE)
        c.paste(c.art("quartermaster-logo-dark.png", (22, 16)), (3, 1))
        f, battery = font("bold", 11), self.hw.battery
        parts = self.indicators(c)
        if battery:
            room = W - 29 - sum(width + 8 for width, _ in parts) - c.text_width(screen.title, f)
            parts.insert(0, self.gauge(c, battery, room))
        right = W - 5
        for width, paint in parts:
            paint(right)
            right -= width + 8
        c.text((28, 3), screen.title, f, GOLD, width=max(0, right - 24))

    def indicators(self, c):
        """What the status bar shows left of the battery, from the right inwards: (width, paint at that edge)."""
        parts = []
        fix = self.gps.snapshot()
        label = "GPS %s" % (fix.get("satellites") or "OK") if fix.get("valid") else \
            (ui_message("NO GPS") if fix.get("source", "none") == "none" else "GPS --")
        parts.append(self.counted(c, None, label, GREEN if fix.get("valid") else AMBER))
        # Reuse the displayed fix. No clock service calls or extra GPS reads while recording.
        if self.clock_health and gps_discrepancy(fix, time.time()) is not None:
            parts.append(self.counted(c, None, ui_message("TIME!"), AMBER))
        status = self.upload_status()
        if status["uploading"] or (status["waiting"] and status["keys"]):
            parts.append(self.counted(c, "cloud", str(status["waiting"]), GOLD if status["uploading"] else MUTED))
        if self.recon_running:
            summary = self.recon.summary()
            color = RED if summary["strong"] or summary["following"] else AMBER if summary["flagged"] else GREEN
            parts.append(self.counted(c, "eye", str(summary["flagged"] or ""), color))
        if self.wardriving:
            if self.drive.waiting:
                parts.append(self.recording(c, ui_message("GPS WAIT"), AMBER))
            else:
                parts.append(self.recording(c, clock(self.drive.elapsed())))
        return parts

    def gauge(self, c, battery, room):
        """The battery: green with a bolt while it charges, amber from 20 % down and red from 10 %.

        `room` is what the title and the other indicators leave. Where that is too little for both, the number
        stays and the bolt goes. Where the number does not fit either, the bolt comes back alone for as long as
        it fits. The number is judged as "100%", so that it does not come and go with the level.
        """
        level, charging = battery["percent"], battery["charging"]
        color = GREEN if charging else RED if level <= 10 else AMBER if level <= 20 else TEXT
        small = font("monob", 9)
        widest = int(c.text_width("100%", small)) + 3
        reading = "%d%%" % level if room >= 30 + widest else ""
        bolt = charging and room >= 41 + (widest if reading else 0)
        text = int(c.text_width(reading, small)) + 3 if reading else 0

        def paint(right):
            c.battery(right - 22, 4, level, color, MUTED if color == TEXT else color)
            if reading:
                c.text_right(right - 25, 4, reading, small, color)
            if bolt:
                icons.draw(c, "bolt", right - 33 - text, 3, 11, color)
        return 22 + text + (11 if bolt else 0), paint

    def counted(self, c, icon, text, color):
        """A number or a word, with an icon before it."""
        small = font("monob", 9)
        width = int(c.text_width(text, small))

        def paint(right):
            c.text_right(right, 4, text, small, color)
            if icon:
                icons.draw(c, icon, right - width - (15 if text else 13), 2, 13, color)
        return width + ((15 if text else 13) if icon else 0), paint

    def recording(self, c, text, color=RED):
        small = font("monob", 8)
        width = int(c.text_width(text, small)) + 18

        def paint(right):
            c.rect((right - width, 3, right, 15), fill=ALARM_FILL if color == RED else SURFACE, radius=6)
            blink = int(time.monotonic() * 2) % 2 == 0
            c.draw.ellipse((right - width + 5, 6, right - width + 11, 12), fill=color if blink else dim(color))
            c.text((right - width + 14, 4), text, small, color)
        return width, paint

    def footer(self, c, screen):
        y = H - FOOTER_H
        c.rect((0, y, W, H), fill=SURFACE)
        c.line((0, y, W, y), fill=LINE)
        x = 4
        for key, label in screen.hints(self):
            if x > W - 36:
                break
            x += c.keycap(x, y + 3, key, label)

    def watch_battery(self):
        """Say so as the battery runs down. Almost empty, save what is running and close.

        The system's own low battery warning and safe power-off wait for as long as an app is open.
        A weak charger comes and goes with the load. Reset the 3% timer only when the charger holds
        for as long as the timer itself. Once the closing notice is up, plugging in cancels the close.
        """
        battery, now = self.hw.battery, time.monotonic()
        charging = bool(battery) and battery["charging"]
        if self._battery_notice and (charging or now >= self._battery_notice[1]):
            self._battery_notice = None
            self.dirty = True
        if self._closing is not None:
            if charging:
                self._empty_since = self._closing = None
                self.toast(ui_message("Charging. Quartermaster stays open."), GREEN, 5)
            elif now >= self._closing:
                if not self.flashing():
                    return self.quit()
                self._closing = now + 1
                if self.toast_text != FLASH_LAST:
                    self.toast(FLASH_LAST, RED, CLOSING_SECONDS)
            return
        if not battery:
            return
        level = battery["percent"]
        if level >= VERY_LOW:
            self._battery_warned = False
        if level > EMPTY:
            self._empty_since = None
        elif not charging:
            self._charger_since = None
            if self._empty_since is None:
                self._empty_since = now
            elif now - self._empty_since >= EMPTY_SECONDS:
                return self.close_soon()
        elif self._charger_since is None:
            self._charger_since = now
        elif now - self._charger_since >= EMPTY_SECONDS:
            self._empty_since = None
        step = VERY_LOW if level <= VERY_LOW else LOW if level <= LOW else 101
        if self._battery_step is None or level >= LOW + 5 and not charging:
            self._battery_step = step
        elif step < self._battery_step and not charging:
            self._battery_step = step
            self.toast(ui_message("Battery at %d%%. Plug in %s.") % (level, ui_message("soon") if step == VERY_LOW else ui_message("to keep going")),
                       RED if step == VERY_LOW else AMBER, 5)
        if self.square:
            self.watch_low(level, charging, now)
        elif level <= SAVE_LEVEL and not charging and (
                not self._battery_warned or self.wardriving and self._battery_notice is None):
            self.warn_low_battery()

    def warn_low_battery(self):
        """Warn once per discharge. A new drive started on the charger needs its own protection if unplugged."""
        self.dirty = True
        self.toast_text = ""
        if not self._battery_warned:
            self._battery_warned = True
            try:
                self.player.play("battery", "high", priority=tones.BATTERY_PRIORITY)
            except Exception:
                faults.note("Playing the low battery warning")
        message = ui_message("Quartermaster closes at 3%.")
        if self.wardriving:
            self._battery_notice = (ui_message("Saving the wardrive…"), time.monotonic() + CLOSING_SECONDS)
            try:
                self.stop_wardrive(low_battery=True)
            except Exception:
                # A still-running drive gets another attempt after the notice, without another alarm.
                faults.note("Stopping the wardrive on a low battery")
                message = ui_message("Could not confirm the save.")
            else:
                if self.drive.failed:
                    message = ui_message("Stopped. Log may be incomplete.")
                elif self.screen.saved:
                    message = ui_message("Wardrive stopped and saved.")
                else:
                    message = ui_message("Stopped. Nothing to save.")
        self._battery_notice = (message, time.monotonic() + CLOSING_SECONDS)

    def watch_low(self, level, charging, now):
        """At SAVE_LEVEL or less and off the charger for EMPTY_SECONDS, a running wardrive is put on disk in full
        and told to keep doing so, so that a battery that then gives out takes nothing with it. One reading of a
        charger does not end the wait, as for the close. A charger that has held that long ends the extra saving,
        which starts again when the charger goes. Each wardrive is told once, until the battery is back at LOW."""
        if level >= LOW:
            self._low_saved = None
        if level > SAVE_LEVEL:
            self._low_since = None
        if charging:
            if self._low_charger is None:
                self._low_charger = now
            elif now - self._low_charger >= EMPTY_SECONDS:
                self._low_since = None
                if self.wardriving:
                    self.drive.low_battery = False
            return
        self._low_charger = None
        if level > SAVE_LEVEL:
            return
        if self._low_since is None:
            self._low_since = now
        elif now - self._low_since >= EMPTY_SECONDS and self.wardriving and not self.drive.low_battery:
            self.save_low(level)

    def save_low(self, level):
        drive = self.drive
        told, self._low_saved = self._low_saved is drive, drive
        if not told:
            self.busy(ui_message("Saving the wardrive…"))
        try:
            saved = drive.checkpoint(keep=True)
        except Exception:
            drive.low_battery = True
            faults.note("Saving the wardrive on a low battery")
            if not told:
                self.toast(ui_message("Battery %d%%. The wardrive could not be saved just now.") % level, RED, 6)
            return
        if told:
            return
        if saved:
            self.toast(ui_message("Battery %d%%. Wardrive saved. Still recording.") % level, GREEN, 6)
        elif drive.failed or drive.error:
            reason = drive.failed or drive.error
            text = ui_message("Battery %d%%. %s") % (level, reason)
            self.toast(text if font("bold", 10).getlength(text) <= W - 32 else reason, RED, 6)
        else:
            self.toast(ui_message("Battery %d%%. Nothing to save yet. Still recording.") % level, AMBER, 6)

    def close_soon(self):
        """Save, say so, and after a moment leave the screen to the system."""
        self._battery_notice = None
        self._closing = time.monotonic() + CLOSING_SECONDS
        drive = self.drive if self.wardriving else None
        self.stop_wardrive()
        self.stop_recon()
        self.end_fox()
        saved = drive is not None and not drive.failed and (
            drive.log_path is not None or bool(getattr(drive, "lora_only", False) and drive.mesh_path is not None))
        self._closing = time.monotonic() + CLOSING_SECONDS
        self.toast(ui_message("Battery almost empty. %s") % (ui_message("Wardrive saved. Closing now.") if saved else ui_message("Closing now.")), RED,
                   CLOSING_SECONDS)

    def booted(self):
        if self.cfg.get("auto_start"):
            self.start_wardrive(ask=False)
        elif not accounts.ready(self.accounts()):
            self.toast(ui_message("Add your upload keys under Settings > Keys"), GOLD, 5)
        if self._restored:
            self.toast(ui_message("Settings were damaged. The backup was loaded.") if self._restored == "backup" else
                       ui_message("Settings were damaged and are back to defaults."), AMBER, 6)

    def step(self, timeout=0.05):
        while self._calls:
            self._calls.popleft()()
            self.dirty = True
        if isinstance(self.screen, screens.Splash) and self.screen.done():
            self.pop()
        if not self._booted and not isinstance(self.screen, screens.Splash):
            self._booted = True
            self.booted()
        if self._booted:
            self.watch_battery()
            self.watch_nodes()
            self.watch_cap()
            self.watch_plugs()
            self.recording_alerts.update(self)
        self._listen()
        for key in self.keyboard.poll(timeout):
            if self._battery_notice and key != "QUIT":
                if not key.repeat:
                    self._battery_notice = None
                    self.dirty = True
                continue
            if key == "QUIT":
                self.ask_quit()
                self.dirty = True
                break
            if not self.screen.text_mode:
                key = navigation(key)
            if not key.repeat:
                self._pressed = (self.screen, key.name)
            elif (self.screen, key.name) != self._pressed or \
                    (key.name not in REPEATING and not (self.screen.text_mode and key.char)):
                continue
            if not (self.square and self.square.handle(key, self)) and not self.banner_key(key):
                self.screen.handle(key, self)
            self.dirty = True
            if self._deaf or not self.running:
                break
        self._listen()
        self.keep_awake()

    def keep_awake(self):
        """Keep Gh0st's foreground app running while a radio or drive is active."""
        self.launcher.update(self.wardriving or self.recon_running or self.fox_running or self.flashing() or
                             self.biscuit.running or self.jcmk.running or self.lora is not None or
                             self.sky is not None or bool(getattr(self.sticks, "holder", "")))

    def _listen(self):
        """Keys pressed while a notice held the screen were meant for nothing on it."""
        if self._deaf:
            self._deaf = False
            getattr(self.keyboard, "flush", lambda: None)()

    def finish_last(self):
        """Finish the log of a wardrive that a crash or a power cut ended, then let the uploader look at the logs."""
        try:
            if engine.leftovers(self.logs_dir) and \
                    engine.recover(self.logs_dir, engine.ignored_names(self.cfg.get("ignore", ()))):
                self.call_soon(lambda: self.toast(ui_message("Finished the log of your last wardrive."), GREEN, 5))
        except Exception:
            faults.note("Finishing the last wardrive")
        if self.running:
            self.uploader.start()

    def run(self):
        self.top_board.prepare()
        if self.top_board.error:
            self.toast(self.top_board.error + ui_message(". See Top board status."), RED, 8)
        self.cap.start(self.cfg.get("lora", "auto") is not False)
        self.top_usb.sync()
        self.hw.start()
        self.nodes.start()
        self.auto_connect_scout("boot")
        self._finisher = threading.Thread(target=self.finish_last, daemon=True, name="finish-last")
        self._finisher.start()
        if self._intro is not None or isinstance(self.screen, screens.Splash):
            getattr(self.keyboard, "flush", lambda: None)()
        drawn = 0.0
        try:
            self.wifi_names.start()
            while self.running:
                try:
                    self.step(0.02 if isinstance(self.screen, screens.Splash) else 0.05)
                    self.restart_if_updated()
                    now = time.monotonic()
                    if self.dirty or now - drawn >= self.screen.refresh:
                        self.display.show(self.compose())
                        drawn, self.dirty = now, False
                except Exception:
                    self.recover()
        finally:
            self.shutdown()

    def restart_if_updated(self):
        """Ends the run so __main__ starts the new copy, once a newer Quartermaster is installed and nothing is
        recording, flashing or acting as a node."""
        version = self.update_watch.ready()
        if version is None or self.restart_for is not None or self._battery_notice:
            return
        if self.wardriving or self.recon_running or self.fox_running or self.flashing() or self.biscuit.running or \
                self.jcmk.running or getattr(self.sticks, "holder", ""):
            if not self._restart_told:
                self._restart_told = True
                self.toast(ui_message("Quartermaster %s is installed. It starts when you stop.") % version, GOLD, 8)
            return
        self.restart_for = version
        self.running = False

    def recover(self):
        """A screen failed: go back to the menu. Scanning runs in its own threads and carries on.

        A screen that keeps failing ends the app instead, so that it can be started again.
        """
        faults.note("Screen %s" % type(self.screen).__name__)
        now = time.monotonic()
        self._faults = [at for at in self._faults if now - at < FAULT_WINDOW] + [now]
        if len(self._faults) >= FAULT_LIMIT:
            raise
        self.home()
        self.toast(ui_message("That screen hit a problem. Back at the menu."), AMBER, 5)

    def shutdown(self):
        try:
            self._shutdown()
        finally:
            try:
                self.wifi_names.close()
            finally:
                try:
                    self.top_board.close()
                finally:
                    self.launcher.close(preserve=self.restart_for is not None)

    def _shutdown(self):
        if self.cardputer and getattr(self, "_scout_gpio_workers", ()):
            from quartermaster.ui.scout_gpio import cancel_and_wait
            if not cancel_and_wait(self):
                # Never replace the process while a cancelled Scout check still owns its port.
                self.restart_for = None
        self.biscuit.stop(wait=True)
        self.jcmk.stop(wait=True)
        if self.wardriving:
            self.drive.stop()
        if self.recon_running:
            self.recon.stop()
        self.end_fox()
        while self.stack:
            self.stack.pop().closed(self)
        if self.flashing():
            self.flash_job.wait(FLASH_WAIT)
        if self._finisher is not None:
            self._finisher.join(FINISH_WAIT)
        self.uploader.stop()
        self.nodes.stop()
        self.hw.stop()
        if self.sticks is not None:
            self.sticks.close()
        self.player.stop()
