"""The wardrive: scanners in, deduplicated devices and WiGLE logs out."""

from bisect import bisect_right
from collections import deque
import csv
import errno
import functools
import os
from pathlib import Path
import queue
import shutil
import threading
import time

from quartermaster.aircraft import adsb, hackrf
from quartermaster.alerts.drive_watch import DriveWatch
from quartermaster.logbook import recovery, summary_rows, unlocated, wigle
from quartermaster.logbook.summary_rows import RowOwners
from quartermaster.logbook.gnss import STALE_SECONDS, gps_epoch
from quartermaster.logbook.positions import FixIndex
from quartermaster.logbook.timed_position import LATEST, OLDEST, TimedPositions, finite, observation_time, timed
from quartermaster.logbook.tracker import BLE, BT, WIFI, Tracker
from quartermaster.logbook.wifi_names import NameHistory
from quartermaster.lora import mesh, sx1262
from quartermaster.radio import autoconnect, deepscan, managed_scan, selected_scan, shared_scan
from quartermaster.radio.ble import BleScanner, fresh_observation, poll_delay
from quartermaster.radio.wifi import ScanUnavailable, WifiFleet
from quartermaster.system import faults, hardware, ownership, performance, powerguard, radio_choices
from quartermaster.system.config import ignoring, is_mac

MIN_FREE_BYTES = 32 * 1024 * 1024
# Every upload site takes a file this size: Wardrift stops at 10 MiB, WDGWars at 15 MB.
ROTATE_BYTES = 8 * 1024 * 1024
EXTREME_IDLE_SECONDS = 120
# A wireless node is somewhere within radio range of the hub, not at the hub.
AIR_RANGE_M = 50.0
# Fixes are kept this long, to place what was heard a while before it is read: every fix of a receiver that tells
# its place up to ten times a second, so that it leaves as many seconds as one that tells it once.
FIX_SECONDS = 40
FIX_APART = 0.09
FIX_HISTORY = 440
UPKEEP_SECONDS = 4.0
# On a low battery everything heard is put on disk this often, on top of the rows that go there every few seconds.
# A save that takes long is made less often, so that saving takes no more than 1/LOW_BATTERY_SHARE of the time.
LOW_BATTERY_SECONDS = 20.0
LOW_BATTERY_SHARE = 20
# How long after a node last reported Bluetooth it still counts as hearing Bluetooth for the drive. A node tells
# again of a device it keeps hearing every 30 seconds, so this has to be well over that.
NODE_BLE_SECONDS = 60.0
# Devices kept in memory: about 1.1 KB each with full tracks and 1.4 KB with closest + furthest, so about 40 MB at
# either cap. The CardputerZero has only about 80 MB free while Quartermaster runs.
MAX_TRACKED = 35_000
MAX_TRACKED_EXTREMES = 25_000
DEFAULT_ROOT = Path(os.environ.get("QUARTERMASTER_HOME", str(Path.home() / "quartermaster")))
BANDS = {"2.4": {"2.4"}, "5": {"5"}, "6": {"6"}, "5+6": {"5", "6"}}
# What a LoRa wardrive switches off, in its own copy of the settings: everything but the LoRa cap and the GPS.
MESH_UNSAVED = "Cannot write the mesh log"
AIRCRAFT_UNSAVED = "Cannot write the aircraft log"
LORA_ONLY = {"ble": False, "adsb": False, "power_guard": False, "deep_scan": False, "direct_scan": False,
             "radio_tuning": False}
SUMMARY_COLUMNS = ("MAC", "Type", "Name", "Security", "Channel", "FrequencyMHz", "Band", "FirstSeen", "LastSeen",
                   "Sightings", "LogRows", "StrongestRSSI", "StrongestLatitude", "StrongestLongitude",
                   "StrongestTime", "WeakestRSSI", "WeakestLatitude", "WeakestLongitude", "WeakestTime")


class _LocalFixCoverage:
    """Usable GPS intervals for optional local recording, on the node's monotonic clock.

    A nearest coordinate alone cannot establish that a delayed observation was positioned.
    Keep only the same bounded time window as position history; older observations remain local.
    The owner holds _fixes_lock while updating or looking up these intervals.
    """

    def __init__(self):
        self.periods = []
        self.checked = None

    def observe(self, when, usable):
        periods = self.periods
        if self.checked is not None and when < self.checked:
            periods.clear()
            # A stale concurrent snapshot must not reopen an interval across a newer outage.
            # Wait for a fresh check before accepting delayed placement again.
            return
        self.checked = when
        active = bool(periods and periods[-1][1] is None)
        if usable and not active:
            periods.append((when, None))
        elif not usable and active:
            periods[-1] = (periods[-1][0], when)
        cutoff = when - FIX_SECONDS
        while periods and periods[0][1] is not None and periods[0][1] <= cutoff:
            periods.pop(0)
        if len(periods) > FIX_HISTORY:
            del periods[:-FIX_HISTORY]
        if periods and periods[0][0] < cutoff:
            periods[0] = (cutoff, periods[0][1])

    def contains(self, when, until=None):
        until = when if until is None else until
        at = bisect_right(self.periods, when, key=lambda period: period[0]) - 1
        return at >= 0 and until >= when and (self.periods[at][1] is None or until < self.periods[at][1])


@functools.lru_cache(maxsize=1024)
def _second(second):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(second))


def _utc(epoch):
    return _second(int(epoch)) if epoch and epoch >= wigle.MIN_EPOCH else ""


def _summary_row(d, tracker):
    best, worst, rows = d.best or d.unlocated_best, d.worst or d.unlocated_worst, tracker.log_rows(d)
    chosen = d.ends.chosen() if d.ends is not None else None
    if chosen:
        best, worst = chosen[0], chosen[-1]
    return [d.mac.lower(), d.kind, wigle._text(d.name), d.security, d.channel or "", d.frequency or "", d.band,
            _utc(d.first_seen), _utc(d.last_seen), d.sightings, rows, *_extreme(best), *_extreme(worst)]


def _settle(folder):
    """A file's new name lasts through a power cut only once its folder is on disk as well."""
    wigle.sync_folder(folder)


def _summary_path(log):
    return log.with_name(log.name.replace(".wigle.csv", ".summary.csv"))


def _compact(journal, names=None, selected=None, finished=None):
    """Finish a log from its journal and remove the journal. Returns the rows in the log of each (type, mac)."""
    kept = wigle.compact(journal, wigle.log_of(journal), names, **({"selected": selected} if selected else {}))
    if kept:
        _settle(journal.parent)
    if finished is not None and not finished():
        return kept  # CSV is complete; retain the original when accounting could not be committed.
    try:
        journal.unlink(missing_ok=True)
    except OSError:
        pass
    return kept


_recovering = threading.Lock()
_writing = set()


def ignored_names(items):
    """A names function for compact() that leaves out what the ignore list names."""
    macs, names = ignoring(items)

    def named(kind, mac, ssid, auth):
        return None if mac.upper() in macs or ssid in names else (ssid, auth)
    return named


def leftovers(logs):
    """Whether a crash or a power cut left a log to finish."""
    try:
        patterns = (wigle.JOURNAL_GLOB, adsb.JOURNAL_GLOB, mesh.JOURNAL_GLOB,
                    ".quartermaster_*.aircraft.*.tmp", ".quartermaster_*.mesh.*.tmp")
        return any(any(Path(logs).glob(pattern)) for pattern in patterns)
    except OSError:
        return False


def recover(logs, names=None):
    """Finish the logs of a wardrive that a crash or a power cut ended before its journal was compacted. Returns
    how many logs were finished. Only one runs at a time, and never while a wardrive writes to the folder."""
    with _recovering:
        if os.path.realpath(str(logs)) in _writing:
            return 0
        return _recover(Path(logs), names)


def _recover(logs, names):
    done = 0
    for journal in sorted(logs.glob(wigle.JOURNAL_GLOB)):
        try:
            if wigle.log_of(journal).exists():
                journal.unlink()
            elif _compact(journal, names):
                done += 1
        except OSError:
            faults.note("Finishing an earlier log")
    for leftover in logs.glob(wigle.JOURNAL_GLOB.replace(".part", ".tmp")):
        try:
            leftover.unlink(missing_ok=True)
        except OSError:
            pass
    try:
        summary_rows.recover(logs)
    except OSError:
        faults.note("Removing recovered summary accounting")
    try:
        done += len(adsb.recover(logs))
    except OSError:
        faults.note("Finishing an earlier aircraft log")
    try:
        done += len(mesh.recover(logs))
    except OSError:
        faults.note("Finishing an earlier mesh log")
    return done


def _record(device):
    return {"mac": device.mac, "name": device.name, "capabilities": device.capabilities,
            "channel": device.channel, "frequency": device.frequency, "mfgr": device.extra, "visit": device.order}


class _ScoutSession:
    """Fence an optional factory source at each engine's recording boundary.

    The source owns its transport lease and asynchronous close. This small
    wrapper owns only the sink generation; it never adds Scout to node plans.
    """

    def __init__(self, owner, source, enabled):
        self.owner = owner
        self.source = source if enabled else None
        self._gate = threading.RLock()
        self._lifecycle = threading.Lock()
        self._generation = None
        self._claimed = self._attached = False

    def available(self):
        try:
            return self.source is not None and bool(self.source.available())
        except Exception:
            faults.note("Checking Scout scanner readiness")
            return False

    def start(self, bands):
        if not self.available():
            return
        with self._lifecycle:
            with self._gate:
                if self.owner.state != "running" or self.owner._stop.is_set():
                    return
                generation = self._generation = object()
                self._claimed = True

            def receive(networks, adapter):
                with self._gate:
                    if self._generation is generation and self.owner.state == "running" and \
                            not self.owner._stop.is_set():
                        self.owner._wifi_sink(networks, adapter)

            try:
                attached = bool(self.source.attach(self.owner, receive, bands=bands))
            except Exception:
                faults.note("Starting Scout scanner")
                attached = False
            with self._gate:
                self._attached = attached and self._generation is generation and not self.owner._stop.is_set()
                if not self._attached:
                    self._generation = None
            if not self._attached:
                self._detach()

    def _detach(self):
        if self._claimed:
            self._claimed = self._attached = False
            try:
                self.source.detach(self.owner)
            except Exception:
                faults.note("Stopping Scout scanner")

    def stop(self):
        # Wait for a callback already writing, then reject every later one.
        # No engine/log lock is held while the source releases its transport.
        with self._gate:
            self._generation = None
        with self._lifecycle:
            self._detach()

    def status(self):
        if self.source is not None:
            try:
                found = self.source.status()
                return dict(found) if isinstance(found, dict) else None
            except Exception:
                faults.note("Reading Scout scanner status")
        return None

    def radios(self):
        found = self.status() if self._attached else None
        return [found] if found is not None else []


def _stop_source(where, stop, *args, **kwargs):
    """One failed close must not skip the other radios or the recording's final save."""
    try:
        stop(*args, **kwargs)
    except Exception:
        faults.note(where)
        return False
    return True


def _stop_deep(deep, where):
    """Close the helper lease even if an earlier worker or monitor cleanup failed."""
    stopped = _stop_source(where, deep.stop)
    client = getattr(deep, "client", None)
    if client is not None:
        closed = _stop_source("Closing the radio helper", client.close)
        if closed:
            deep.client = None
        return stopped and closed
    return stopped


class Wardrive:
    def __init__(self, cfg, gps, root=DEFAULT_ROOT, adapters=None, ble=None, fleet=WifiFleet, clock=time.time,
                 nodes=None, receiver=adsb.Receiver, sdr=None, cap=None, listener=mesh.Listener, alerts=DriveWatch,
                 player=None, deep=deepscan.DeepScan, guard=powerguard.PowerGuard, *, display_profile="cardputer",
                 lora_only=False, scout=None, wifi_names=None):
        self.cfg = dict(cfg)
        # A LoRa wardrive logs mesh nodes alone: no Wi-Fi, Bluetooth, node or aircraft radio is started for it.
        self.lora_only = bool(lora_only)
        if self.lora_only:
            self.cfg.update(LORA_ONLY)
        self.display_profile = display_profile
        self.guard_class, self.guard = guard, None
        self._scanning = []
        self._staged = threading.Lock()
        self._sky_waiting = False
        self.deep_class, self.deep = deep, None
        self.alerts, self.player = alerts, player
        self.watch = None
        self.sdr = sdr
        self.cap, self.listener = cap, listener
        self.mesh = None
        self.mesh_own = frozenset()     # this device's own mesh nodes, which are not nodes heard
        self.mesh_path = None
        self.nodes = nodes
        self.node_clock = getattr(nodes, "clock", None) or time.monotonic
        self.gps = gps
        self.root = Path(root)
        self._own_wifi_names = wifi_names is None
        self.wifi_names = wifi_names if wifi_names is not None else NameHistory(root, clock=clock)
        self.logs = self.root / "logs"
        self.clock = clock
        self.state = "idle"
        self._owns_radios = False
        self.error = self.failed = self.write_fault = ""
        self._journal_error = ""
        self.adapters = adapters
        self.ble = ble
        self._own_ble = ble is None
        self.fleet_class = fleet
        self.fleet = None
        self._usb_connections = None
        self._usb_closed_connections = None
        self._usb_connection_errors = {}
        self._usb_connection_lock = threading.Lock()
        self._scan_roles = None
        self._selected_scans = None
        self._closed_selected_scans = None
        self._popular_channels = None
        self._scan_policy_lock = threading.Lock()
        self._closed_scan_roles = None
        self._scan_recovery = None
        self._scan_recovery_blocked = set()
        self.receiver = receiver
        self.aircraft = None
        self.aircraft_path = None
        self.extremes = self.cfg.get("log_rows", "extremes") != "track"
        self.tracker = Tracker(self.cfg.get("relog_seconds", 30), self.cfg.get("relog_meters", 25),
                               self.cfg.get("rssi_step", 4), accuracy=wigle.accuracy_m, extremes=self.extremes)
        self.writer = None
        self.log_without_fix = self.cfg.get("log_without_fix", "off") if not self.lora_only else "off"
        if self.log_without_fix not in ("summary", "rows"):
            self.log_without_fix = "off"
        self._local_log = self._local_writer = None
        self.local_paths = []
        self.local_rows = 0
        self._local_saved = False
        self._local_write_failed = False
        self._local_checkpoint = 0.0
        self.log_paths = []
        self._made = []
        self._summaries = set()
        self._saving = threading.Lock()
        self.low_battery = False
        self._saved_at = self._save_took = 0.0
        self._watches = []
        self.discarded = False
        self.removed = []
        self._taken = set()
        self._aside = None
        self._summary_rows = RowOwners()
        self.rows = 0
        self._finishing = 0
        self._fixes = deque(maxlen=FIX_HISTORY)
        self._local_fix_coverage = _LocalFixCoverage()
        self._scout_positions = TimedPositions()
        self._fixes_lock = threading.Lock()
        self._position_lock = threading.Lock()
        self._parts = queue.Queue()
        self._finisher = None
        self._started = self._stopped = None
        self.waiting = False
        self._waited_at = None
        self.skipped_no_fix = 0
        self._gps_usable = False
        self.ble_error = ""
        self._node_ble_at = None
        self.set_ignore(self.cfg.get("ignore", ()))
        self._bands = BANDS.get(self.cfg.get("wifi_bands", "all"))
        self._stop = threading.Event()
        self._threads = []
        self._lock = threading.RLock()
        self._scout = _ScoutSession(self, scout, display_profile == "cardputer" and not self.lora_only and
                                   self.cfg.get("wifi", True))
        self._holding = False
        self._hotplug = False
        self.performance = performance.DrivePerformance()
        self._performance_report = None

    @property
    def log_path(self):
        paths = self.log_paths
        return paths[0] if paths else None

    def set_ignore(self, items):
        """Names and addresses that are shown but never logged. Takes effect at once."""
        self.ignore_macs, self.ignore_names = ignoring(items)

    def owns_log(self, path):
        """Every file of a running recording is protected, including local companions and old parts."""
        return self.state == "running" and unlocated.base(path) in self._made

    def elapsed(self):
        """Drive time, counted from the first usable GPS fix."""
        if self._started is None:
            return 0
        return (self._stopped if self._stopped is not None else time.monotonic()) - self._started

    def active_log(self):
        """The file being written right now, which must not be uploaded yet. With extremes, that is the journal."""
        writer = self.writer
        if self.state != "running":
            return None
        return writer.path if writer is not None else unlocated.summary_path(self._local_log) if self._local_log else None

    def start(self):
        if self.state == "running":
            return
        self.logs.mkdir(parents=True, exist_ok=True, mode=0o700)
        for leftover in self.logs.glob(".*.summary.csv*"):
            try:
                # A spill may be the only record of an unlocated device. Keep it privately after a crash.
                recovery.preserve(leftover, "unfinished-summary")
            except OSError:
                pass
        self._recover()
        unlocated.repair(self.logs)
        try:
            if not self.lora_only:
                self.wifi_names.start()
            self._begin()
        except BaseException:
            try:
                # The UI has not received this drive yet. Finish even a partial start here,
                # including observations accepted before the failing worker was launched.
                self.stop()
            except Exception:
                faults.note("Cleaning up a failed wardrive start")
            finally:
                self._release_radios()
                if self._own_wifi_names:
                    self.wifi_names.close(timeout=0.0)
                _writing.discard(os.path.realpath(str(self.logs)))
            raise

    def _begin(self):
        if shutil.disk_usage(self.logs).free < MIN_FREE_BYTES:
            raise RuntimeError("Storage is almost full (under 32 MB free)")
        self._taken.update(wigle.companion_log_names(self.logs))
        self._taken.update(unlocated.reserved_names(self.logs))
        if self.lora_only:
            if not self._mesh_wanted(checked=False):
                raise RuntimeError("The %s is not ready" % getattr(self.cap, "label", "LoRa cap"))
            self.adapters = []
        self._hotplug = self.adapters is None
        if self.adapters is None:
            hardware.forget_radios()
            self.adapters = hardware.wifi_adapters()
        chosen = self._chosen_adapters()
        if not chosen and not self.cfg.get("ble", True) and not self._sky_wanted() and \
                not self._mesh_wanted(checked=False) and \
                not (self.nodes is not None and self.nodes.in_use()) and not self._scout.available():
            raise RuntimeError("No Wi-Fi adapter found and Bluetooth is off")
        ownership.claim("wardrive")
        self._owns_radios = True
        self.watch = None
        self._scout_positions.clear()
        with self._fixes_lock:
            self._local_fix_coverage = _LocalFixCoverage()
        self.write_fault = ""
        self._stop.clear()
        self._closed_scan_roles = None
        self._closed_selected_scans = None
        self._popular_channels = None
        self._scan_recovery_blocked.clear()
        with self._usb_connection_lock:
            self._usb_closed_connections = None
            self._usb_connection_errors = {}
        self._started, self._stopped = None, None
        self.waiting, self._waited_at = True, None
        if self.log_without_fix != "off":
            self.waiting, self._started = False, time.monotonic()
        chosen = self._priority_roles(chosen)
        self._sync_usb_connections(chosen)
        if not self.lora_only:
            self._scan_recovery = selected_scan.RecoveryGroup(factory=managed_scan.Recovery,selected=[a["interface"] for a in chosen if a.get("external")])
            chosen = self._recovered_adapters(chosen)
        plan = self._guard_on(chosen)
        chosen = self._scanning = self._deep_scan(chosen)
        chosen = self._scanning = self._selected_roles(self._automatic_roles(chosen))
        self.fleet = self.fleet_class(chosen, self._wifi_sink, self.cfg.get("wifi_pause", 0.0))
        if hasattr(self.fleet, "performance"):
            self.fleet.performance = self.performance
        if plan["stagger"] and hasattr(self.fleet, "stagger"):
            self.fleet.stagger = plan["stagger"]
        self.state = "running"
        self._watch_on()
        self.fleet.start()
        self._sky_waiting = False
        if self._sky_wanted():
            self._sky_waiting = bool(plan["sky"])
            self._later(plan["sky"], self._sky_turn)
        if self._mesh_wanted():
            self._listen_mesh()
        if self.nodes is not None and not self.lora_only:
            self._later(plan["nodes"], self._attach_nodes)
        self._threads = [threading.Thread(target=self._housekeeping, daemon=True, name="wardrive-housekeeping")]
        if self.cfg.get("ble", True):
            source = self.cfg.get("ble_source", "auto")
            assignments = radio_choices.bluetooth_options(self.cfg)
            if self._own_ble and self.ble is not None and (getattr(self.ble, "source", "auto") != source or
                    getattr(self.ble, "assignments", {}) != assignments):
                self.ble.close()
                self.ble = None
            if self.ble is None:
                if self.display_profile == "r36max":
                    from quartermaster.radio.broadcom_recovery import BroadcomRecovery
                    args = {"recovery": BroadcomRecovery(active=lambda: not self._stop.is_set())}
                else:
                    args = {}
                if source != "auto":
                    args["source"] = source
                if assignments:
                    args["assignments"] = assignments
                if self.display_profile == "cardputer" and source == "auto":
                    args["prefer_internal"] = True
                self.ble = BleScanner(**args)
            self._threads.append(threading.Thread(target=self._ble_loop, daemon=True, name="ble"))
        for thread in self._threads:
            thread.start()
        self._scout.start(self._bands)

    def _sky_turn(self):
        try:
            self._listen_sky()
        finally:
            self._sky_waiting = False

    def _attach_nodes(self):
        self.nodes.attach(self, self._wifi_sink, self._node_ble, ble=self.cfg.get("ble", True), bands=self._bands)

    def _later(self, delay, start):
        """Start a radio now, or after a delay so that its power spike does not land on top of the others'."""
        if not delay:
            start()
            return

        def wait():
            if self._stop.wait(delay):
                return
            with self._staged:
                if not self._stop.is_set():
                    try:
                        start()
                    except Exception:
                        faults.note("Starting a radio")
        threading.Thread(target=wait, daemon=True, name="wardrive-stagger").start()

    def _guard_on(self, chosen):
        """With Power guard on: what is plugged in, and how far apart the radios start."""
        self.guard = None
        plan = {"stagger": 0.0, "sky": 0.0, "nodes": 0.0}
        if self.guard_class is None or not self.cfg.get("power_guard", True):
            return plan
        try:
            self.guard = self.guard_class(self.cfg)
            plan.update(self.guard.start(chosen))
        except Exception:
            faults.note("Starting the power guard")
            if self.guard is not None:
                _stop_source("Cleaning up the power guard", self.guard.stop)
            self.guard = None
        return plan

    def _guard_power(self):
        """Look for signs that USB power runs short and ease the extra adapters while it does."""
        guard = self.guard
        if guard is None:
            return
        deep = self.deep
        if hasattr(deep, "watched"):
            guard.listening = deep.watched()
        if hasattr(deep, "moving"):
            guard.moving = deep.moving()
        tuned = deep.tuned_names() if hasattr(deep, "tuned_names") else list(getattr(deep, "tuned", ()) or ())
        actions = guard.check(self._scanning, self._node_bands(), tuned,
                              hasattr(self.fleet, "space"))
        refresh = False
        for name in guard.forget():
            if deep is not None and hasattr(deep, "forget"):
                deep.forget(name)
            getattr(self.fleet, "spacing", {}).pop(name, None)
            refresh = True
        for action in actions:
            if action[0] in ("untune", "park") and deep is not None and hasattr(deep, "ease"):
                deep.ease(action[1])
            if action[0] == "space":
                self.fleet.space(action[1], action[2])
            if action[0] in ("park", "unpark"):
                refresh = True
        if refresh and hasattr(self.fleet, "refresh"):
            self.fleet.refresh(self._unparked(self._scanning))
        if getattr(guard, "stuck", False):
            guard.stuck = False
            if deep is not None and hasattr(deep, "shed"):
                deep.shed()
        if hasattr(guard, "revive_stalled"):
            guard.revive_stalled(self._reset_port)

    def _reset_port(self, port):
        """A USB port reset through the radio helper: True when done, False when refused, None when the helper is
        not there to do it."""
        reset = getattr(self.deep, "reset_port", None)
        if reset is not None:
            return reset(port)
        client = getattr(self.deep, "client", None)
        if client is None:
            return None
        try:
            client.request("usb_reset", port=port)
        except deepscan.helper_client.HelperError as exc:
            return None if "unknown command" in str(exc) else False
        return True

    def _unparked(self, adapters):
        guard = self.guard
        if guard is None or not getattr(guard, "parked", None):
            return adapters
        return [a for a in adapters if a["interface"] not in guard.parked]

    def _deep_scan(self, chosen):
        """With Deep scan, Direct scans or Radio tuning on: the radio helper session. Returns the adapters that scan
        as before, which never lose a band. Any failure leaves every adapter scanning as before."""
        self.deep = None
        if self.deep_class is None or not deepscan.wanted(self.cfg):
            return chosen
        ordinary, selected = selected_scan.split(chosen)
        try:
            deep = self.deep = self.deep_class(self.cfg)
            if hasattr(deep, "configure_channel_history") and self.cfg.get("wifi_channel_priority") in ("popular", "coordinated"):
                deep.configure_channel_history(self.logs, active=self.owns_log)
            if hasattr(deep, "delegate_tuning"):
                deep.delegate_tuning(getattr(self, "_popular_channels", None))
            if not deep.open():
                return deep.scanners(ordinary) + selected
            deep.plan_roles(ordinary, self._node_bands())
            deep.start(self._wifi_sink, self._deep_frames, self._deep_flood, self._deep_clash)
            managed = deep.managed(ordinary)
            deep.tune(managed)
            return deep.scanners(managed) + selected
        except Exception:
            faults.note("Starting Deep scan")
            if self.deep is not None:
                if not _stop_deep(self.deep, "Cleaning up a failed Deep scan start"):
                    raise RuntimeError("Radio helper cleanup failed; scanning was not started")
                self.deep = None
            return chosen

    def _node_bands(self):
        return self.nodes.wifi_bands() if self.nodes is not None else ()

    def _deep_frames(self, event):
        watch = self.watch
        if watch is not None:
            watch.offer_frames([event])

    def _deep_flood(self, burst):
        watch = self.watch
        if watch is not None:
            watch.offer_incident("deauth", burst["sender"], deauth_words(burst), burst.get("rssi"))

    def _deep_clash(self, clash):
        watch = self.watch
        if watch is not None:
            watch.offer_clash(clash)

    def _watch_on(self):
        if self.watch is not None or self.alerts is None or not self.cfg.get("drive_alerts", True):
            return
        watch = None
        try:
            watch = self.alerts(self.cfg, self.gps, self.root, player=self.player, clock=self.clock)
            if isinstance(watch, DriveWatch):
                watch.positioner = self._scout_alert_position
            watch.start(gps_epoch(self.gps.snapshot(), self.clock()))
            self.watch = watch
            self._watches.append(watch)
            if self.nodes is not None:
                self.nodes.dragon_sink = watch.offer_external
        except Exception:
            faults.note("Starting drive alerts")
            if watch is not None:
                _stop_source("Cleaning up drive alerts", watch.stop)

    def _unhook(self, watch):
        if self.nodes is not None and getattr(self.nodes, "dragon_sink", None) == watch.offer_external:
            self.nodes.dragon_sink = None

    def set_alerts(self, cfg):
        """Drive alert settings take effect at once, also during a wardrive."""
        for key, value in cfg.items():
            if key.startswith("drive_") or key == "ignore":
                self.cfg[key] = value
        watch = self.watch
        if watch is not None and not self.cfg.get("drive_alerts", True):
            self.watch = None
            self._unhook(watch)
            watch.stop()
        elif watch is not None:
            watch.configure(self.cfg)
            watch.prepare()
        elif self.state == "running":
            self._watch_on()
        replan = getattr(self.mesh, "replan", None)
        if replan is not None:
            replan(self._lora_plan())

    def _sky_wanted(self):
        """On always; Auto when the selected receiver is plugged in. HackRF is explicitly opt-in."""
        mode = self.cfg.get("adsb", "auto")
        if mode == "auto":
            try:
                if self.cfg.get("adsb_source") == "hackrf":
                    found = (self.sdr or hackrf.devices)()
                    return bool(hackrf.select_device(found, self.cfg.get("adsb_hackrf_serial", "")))
                return bool((self.sdr or hardware.rtl_sdr_dongles)())
            except (OSError, hackrf.Unavailable, ValueError):
                return False
        return mode is True

    def _listen_sky(self):
        source = {}
        if self.cfg.get("adsb_source") == "hackrf":
            source = dict(source="hackrf", serial=self.cfg.get("adsb_hackrf_serial", ""))
        self.aircraft = self.receiver(self.logs, self.gps, clock=self.clock, log=lambda: self.log_path,
                                      max_hdop=self.cfg.get("gps_max_hdop") or None,
                                      epoch=lambda fix: gps_epoch(fix, self.clock()), gate=self._counting, **source)
        self.aircraft.start(gps_epoch(self.gps.snapshot(), self.clock()))

    def _follow_sky(self):
        """With Aircraft on Auto, a stick plugged in during the wardrive starts listening."""
        if self.aircraft is None and not self._sky_waiting and self.cfg.get("adsb", "auto") == "auto" and \
                not self._stop.is_set() and self._sky_wanted():
            self._listen_sky()

    def _mesh_wanted(self, checked=True):
        """Whether the Cap LoRa-1262 listens: On always, Auto once the cap was found at start. Never while the
        look for it still holds the radio: the upkeep starts listening once it is done."""
        mode = self.cfg.get("lora", "auto")
        if mode is False or self.cap is None or not sx1262.plan(self.cfg.get("country", "US")):
            return False
        if checked and self.cap.state == sx1262.CHECKING:
            return False
        return mode is True or self.cap.found

    def _lora_plan(self):
        """The LoRa settings to listen on in turn. LoRaWAN uplinks join them only while LoRaWAN networks alert."""
        wanted = self.cfg.get("drive_alerts", True) and "lorawan" in self.cfg.get("drive_alert_types", ())
        return sx1262.plan(self.cfg.get("country", "US"), lorawan_too=wanted)

    def _lorawan_heard(self, hit):
        watch = self.watch
        if watch is not None:
            watch.offer_lorawan(hit)

    def _listen_mesh(self):
        self.mesh = self.listener(self.logs, self.gps, self.cap.radio, self._lora_plan(),
                                  clock=self.clock, log=lambda: self.log_path,
                                  max_hdop=self.cfg.get("gps_max_hdop") or None,
                                  epoch=lambda fix: gps_epoch(fix, self.clock()), gate=self._counting)
        self.mesh.lorawan_sink = self._lorawan_heard
        self.mesh.presence = self._cap_presence
        self.mesh.own = self.mesh_own
        self.mesh.start(gps_epoch(self.gps.snapshot(), self.clock()))

    def _cap_presence(self, present):
        """The listener noticed the cap pulled off or put back, so the rest of the app knows it too."""
        self.cap.state = sx1262.FOUND if present else sx1262.ABSENT

    def _follow_mesh(self):
        """A cap found after the wardrive started, because the look took a moment or it was plugged in later,
        starts listening."""
        if self.mesh is not None or self._stop.is_set():
            return
        if self._mesh_wanted():
            self._listen_mesh()
        elif self.cap is not None and self.cfg.get("lora", "auto") == "auto":
            self.cap.look_again()

    def leftovers(self):
        return leftovers(self.logs)

    def _recover(self):
        """Finish what an earlier wardrive left, and keep any other recovery away from this folder until the stop."""
        with _recovering:
            _recover(self.logs, self._names)
            _writing.add(os.path.realpath(str(self.logs)))

    def _housekeeping(self):
        """Put waiting rows on disk, follow adapters plugged in or pulled out, write the extremes of devices left."""
        ticks = 0
        while not self._stop.wait(UPKEEP_SECONDS):
            ticks += 1
            try:
                self._position()
                self._sync()
                self._follow_adapters()
                self._guard_power()
                self._follow_sky()
                self._follow_mesh()
                if ticks % 15 == 0:
                    with self._saving:
                        self._tidy()
                if self._local_log is not None and time.monotonic() - self._local_checkpoint >= unlocated.CHECKPOINT_SECONDS:
                    with self._saving:
                        self._write_summary(final=False)
                        self._local_checkpoint = time.monotonic()
                if self.low_battery:
                    self._keep_saving()
            except Exception:
                faults.note("Wardrive upkeep")

    def _sync(self, force=False):
        """Rows wait in memory for the next one. Where nothing new is heard, that row may never come."""
        began = time.monotonic()
        with self._lock:
            try:
                if self.writer is not None:
                    self.writer.sync(force=force)
            except OSError as exc:
                self._refused(exc)
            if self._local_writer is not None:
                try:
                    self._local_writer.sync(force=force)
                except OSError as exc:
                    self._local_refused(exc)
            for side, name in ((self.aircraft, "aircraft"), (self.mesh, "mesh")):
                error = getattr(side, "write_error", None)
                if error is not None:
                    self._write_failed(error, name + " log")
        self.performance.sync(time.monotonic() - began)

    def checkpoint(self, keep=False):
        """Put everything heard so far on disk now: the strongest and weakest sighting of every device, every row
        that waits, the summary, and the aircraft and mesh nodes. The next start can recover successfully flushed
        journals; later observations still depend on the next save. With keep, repeat every LOW_BATTERY_SECONDS.
        Returns whether there is saved data and every active journal checkpoint succeeded. A wardrive that is
        stopping saves everything itself."""
        if self.state != "running" or self._stop.is_set():
            return False
        if keep:
            self.low_battery = True
        with self._saving:
            if self._stop.is_set():
                return False
            began = self._saved_at = time.monotonic()
            self._flush_extremes()
            self._sync(force=True)
            journal_fault, journal_saved = None, False
            checked = ["Cannot write the log folder", "Cannot write the summary"]
            try:
                _settle(self.logs)
            except OSError as exc:
                self._write_failed(exc, "log folder")
                journal_fault = "Cannot write the log folder: %s" % (exc.strerror or exc)
            try:
                if self._write_summary(final=False) is False and journal_fault is None:
                    journal_fault = "Cannot write the summary: checkpoint incomplete"
            except Exception as exc:
                faults.note("Saving the summary")
                self._write_failed(exc, "summary")
                journal_fault = journal_fault or "Cannot write the summary: checkpoint incomplete"
            for side, what in ((self.aircraft, "aircraft"), (self.mesh, "mesh")):
                try:
                    if side is not None and hasattr(side, "checkpoint"):
                        side.checkpoint()
                        checked.append("Cannot write the %s log" % what)
                        journal_saved = bool(side.count) or journal_saved
                except Exception as exc:
                    faults.note("Saving the %s journal" % what)
                    with self._lock:
                        self._write_failed(exc, what + " log")
                    if journal_fault is None:
                        journal_fault = "Cannot write the %s log: %s" % (
                            what, getattr(exc, "strerror", None) or exc)
            self._save_took = time.monotonic() - began
            with self._lock:
                # Keep a current journal fault until a successful retry, without masking a main log error.
                previous = self._journal_error
                if journal_fault is None and previous and not previous.startswith(tuple(checked)):
                    journal_fault = previous
                self._journal_error = journal_fault or ""
                if journal_fault is not None:
                    if not self.error or self.error.startswith((MESH_UNSAVED, AIRCRAFT_UNSAVED)):
                        self.error = journal_fault
                elif previous and self.error == previous:
                    self.error = ""
        return (self.log_path is not None or self._local_log is not None or journal_saved) and \
            journal_fault is None and not self.error and not self._local_write_failed

    def _keep_saving(self):
        if time.monotonic() - self._saved_at >= max(LOW_BATTERY_SECONDS, LOW_BATTERY_SHARE * self._save_took):
            self.checkpoint()
        else:
            self._sync(force=True)

    def _write_failed(self, exc, what="log"):
        """Keep the storage warning after writes resume. Main log errors take precedence in the summary."""
        message = "Cannot write the %s: %s" % (what, getattr(exc, "strerror", None) or exc)
        if what == "log":
            self.error = self.failed = message
        elif not self.failed:
            self.failed = message
        number = getattr(exc, "errno", None)
        if number == errno.EROFS:
            self.write_fault = "readonly"
        elif number in (errno.ENOSPC, errno.EDQUOT) and self.write_fault != "readonly":
            self.write_fault = "full"
        elif not self.write_fault:
            self.write_fault = "failed"

    def _refused(self, exc):
        """The log took no more. Its file is given up, the next row starts a new one, and the summary will say so.

        Call this with the lock held.
        """
        self._write_failed(exc)
        writer = self.writer
        if writer is None:
            return
        try:
            lost = writer.abandon(exc)
        finally:
            self.writer = None
        if self.extremes:
            self._finish(writer)
            return
        self.rows -= lost
        if lost == writer.rows:
            self._drop(writer.path)

    def _finish(self, writer):
        """Compact the journal of a part that has ended into its log. Call this with the lock held.

        A journal that cannot be compacted stays, and the next start finishes it.
        """
        self._summary_rows.close(writer.path)
        self.tracker.reset_part()
        self._finished(writer.path, *self._compacted(writer.path))

    def _compacted(self, journal):
        try:
            return self._summary_rows.compact(journal, lambda selected, finished:
                                              _compact(journal, self._names, selected, finished)), None
        except OSError as exc:
            return {}, exc

    def _finished(self, journal, kept, exc):
        """Count the rows of a finished part. Call this with the lock held."""
        if exc is not None:
            self._write_failed(exc)
        if self._summary_rows.error is not None:
            self._write_failed(self._summary_rows.error, "summary")
        self.rows += sum(kept.values())
        self.tracker.add_rows(kept)
        if not kept:
            path = wigle.log_of(journal)
            self.log_paths = [other for other in self.log_paths if other != path]

    def _rotate(self, writer):
        """A part has reached the rotation size: it is finished away from the lock, so that no scan waits on it.
        Call this with the lock held."""
        self._summary_rows.close(writer.path)
        waiting = self.tracker.reset_part()
        self._finishing += waiting
        self._parts.put((writer.path, waiting))
        if self._finisher is None:
            self._finisher = threading.Thread(target=self._finish_parts, daemon=True, name="wardrive-parts")
            try:
                self._finisher.start()
            except BaseException:
                if self._finisher.ident is None:
                    self._finisher = None
                raise

    def _finish_parts(self):
        while True:
            item = self._parts.get()
            try:
                if item is None:
                    return
                journal, waiting = item
                kept, exc = self._compacted(journal)
                with self._lock:
                    self._finishing -= waiting
                    self._finished(journal, kept, exc)
            except Exception:
                faults.note("Finishing a part of the log")
            finally:
                # A worker can wait here for minutes. Finished address counts
                # must not survive that wait or overlap the next compaction.
                kept = exc = None
                self._parts.task_done()

    def _parts_done(self):
        """Wait until every part handed over has been finished."""
        if self._finisher is not None or not self._parts.empty():
            self._parts.put(None)
            if self._finisher is None:
                self._finish_parts()
            else:
                self._finisher.join()
            self._finisher = None

    def _names(self, kind, mac, ssid, auth):
        """The name and capabilities a device's rows are finished with, or None when it is not to be logged."""
        device = self.tracker.find(kind, mac)
        if device is not None:
            ssid, auth = wigle._text(device.name) or ssid, device.capabilities or auth
        if mac.upper() in self.ignore_macs or ssid in self.ignore_names:
            return None
        return ssid, auth

    def _drop(self, path):
        """A part left without a single row is no log, even where it cannot be removed: the next start clears it.

        The list is replaced, for whoever is reading it.
        """
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
        self.log_paths = [kept for kept in self.log_paths if kept != path]

    def _tidy(self):
        """Write the extremes of devices left behind and, on a very long drive, make room in memory."""
        idle = gps_epoch(self.gps.snapshot(), self.clock()) - EXTREME_IDLE_SECONDS
        self._flush_extremes(idle)
        limit = min(MAX_TRACKED, MAX_TRACKED_EXTREMES) if self.extremes else MAX_TRACKED
        self._set_aside(self.tracker.forget(limit, idle))

    def _follow_adapters(self):
        if self._stop.is_set():
            return
        fleet, priority = self.fleet, self._popular_channels
        if (self._hotplug or priority is not None) and hasattr(fleet, "refresh"):
            try:
                adapters = hardware.wifi_adapters() if self._hotplug else self.adapters
                # A slow discovery may return after Stop and another start on
                # the same object. Its result belongs only to its original fleet.
                if self._stop.is_set() or self.fleet is not fleet or self._popular_channels is not priority:
                    return
                self.adapters = adapters
                chosen = self._priority_roles(self._chosen_adapters())
                self._sync_usb_connections(chosen)
                if self._scan_recovery is not None:
                    chosen = self._recovered_adapters(chosen)
                chosen = self._selected_roles(chosen)
                if self.deep is not None:
                    held = list(self.guard.parked) if self.guard is not None else []
                    ordinary, selected = selected_scan.split(chosen)
                    chosen = self.deep.follow(ordinary, self.adapters, self._node_bands(), held=held) + selected
                chosen = self._selected_roles(self._automatic_roles(chosen))
                self._scanning = chosen
                if not self._stop.is_set() and self.fleet is fleet:
                    fleet.refresh(self._unparked(chosen))
            except OSError:
                pass

    def _recovered_adapters(self, adapters):
        blocked = {a["interface"] for a in adapters if self._scan_recovery.blocked(a)}
        self._scan_recovery_blocked = blocked
        return [a for a in adapters if a["interface"] not in blocked]

    def _scan_ownership_status(self):
        roles = self._scan_roles or self._closed_scan_roles
        report = roles.status if roles is not None else {"state": "all-bands", "bands": [], "interface": ""}
        if self._scan_recovery is not None and self._scan_recovery.status in ("pending", "recovery-unavailable"):
            report = dict(report, state="restore-pending")
        return report

    def _selected_scan_status(self):
        plans = self._selected_scans or self._closed_selected_scans
        return plans.status if plans is not None else []

    def _selected_roles(self, adapters):
        with self._scan_policy_lock:
            if self._stop.is_set():
                return []
            if self._selected_scans is None and any("scan_selection" in a and not selected_scan.shared_owned(a)
                                                    for a in adapters):
                self._selected_scans = selected_scan.Selections(held=lambda iface:
                    self._usb_connection_status().get(iface) in ("held", "already-blocked"))
            result = self._selected_scans.attach(adapters) if self._selected_scans is not None else adapters
            if self._popular_channels is not None:
                self._popular_channels.observe(result)
            return result

    def _priority_roles(self, adapters):
        if self.lora_only:
            return adapters
        with self._scan_policy_lock:
            if self._stop.is_set():
                return []
            if self._popular_channels is None:
                self._popular_channels = shared_scan.Shared(self.cfg, self.logs, active=self.owns_log,
                    held=lambda iface: self._usb_connection_status().get(iface) in ("held", "already-blocked"),
                    nodes=self.nodes, owner=self, stopping=self._stop.is_set)
            return self._popular_channels.attach(adapters)

    def _close_scan_policies(self):
        # Stop is set before this gate. In-flight discovery cannot create
        # another reservation after cleanup takes ownership.
        with self._scan_policy_lock:
            selected = self._selected_scans
            if selected is not None:
                self._closed_selected_scans = selected
                self._selected_scans = None
            priority = self._popular_channels
        if selected is not None:
            _stop_source("Restoring selected Wi-Fi bands", selected.close)
        if priority is not None:
            _stop_source("Stopping channel priority", priority.close)

    def _channel_priority_status(self):
        priority = getattr(self, "_popular_channels", None)
        return priority.status if priority is not None else {"state": "off"}

    def _automatic_roles(self, adapters):
        """Coordination has already assigned work before legacy lease restoration."""
        return adapters

    def _sync_usb_connections(self, adapters):
        """Reserve USB scanners without changing their scan backend, bands, or connection profiles.

        NetworkManager work runs in the guard's independent worker. Housekeeping only queues the desired
        adapters, so a slow service cannot hold up GPS placement or saving. The guard checks which devices
        are disconnected and restores each changed device when this wardrive ends.
        """
        chosen = [adapter for adapter in adapters if adapter.get("external")]
        with self._usb_connection_lock:
            if self._stop.is_set():
                return
            if self._usb_connections is None and not chosen:
                return
            try:
                if self._usb_connections is None:
                    self._usb_connections = autoconnect.Guard()
                self._usb_connections.sync(chosen)
                self._usb_connection_errors = {}
            except Exception:
                self._usb_connection_errors = {adapter["interface"]: "error" for adapter in chosen}
                faults.note("Reserving USB Wi-Fi scanners")

    def _close_usb_connections(self):
        with self._usb_connection_lock:
            held, self._usb_connections = self._usb_connections, None
            if held is not None:
                self._usb_closed_connections = held
            self._usb_connection_errors = {}
        if held is not None:
            _stop_source("Restoring USB Wi-Fi automatic connections", held.close)

    def _usb_connection_status(self):
        with self._usb_connection_lock:
            held = self._usb_connections or self._usb_closed_connections
            if held is None:
                return dict(self._usb_connection_errors)
            return dict(held.status, **self._usb_connection_errors)

    def _chosen_adapters(self):
        mode = self.cfg.get("wifi_adapters", "all")
        adapters = radio_choices.wifi_adapters(
            [a for a in self.adapters if a.get("bands") or not a.get("phy")], self.cfg)
        if mode == "external":
            external = [a for a in adapters if a["external"]]
            return external or adapters
        if mode == "internal":
            return [a for a in adapters if not a["external"]]
        if isinstance(mode, (list, tuple)):
            return [a for a in adapters if a["interface"] in mode]
        return adapters

    def discard(self):
        """Stop and keep nothing of this wardrive. See stop()."""
        self.stop(save=False)

    def _release_radios(self):
        if self._owns_radios:
            ownership.release("wardrive")
            self._owns_radios = False

    def _stop_sources(self):
        self._stop.set()
        self._scout.stop()
        with self._staged:
            pass
        if self.guard is not None:
            _stop_source("Stopping the power guard", self.guard.stop)
        if self.nodes is not None:
            _stop_source("Detaching wardrive nodes", self.nodes.detach, self)
        if self.fleet is not None:
            _stop_source("Stopping Wi-Fi scans", self.fleet.stop)
        if self.deep is not None:
            _stop_deep(self.deep, "Stopping Deep scan")
        if self._scan_roles is not None:
            _stop_source("Restoring automatic Wi-Fi scan roles", self._scan_roles.close)
            self._closed_scan_roles = self._scan_roles
            self._scan_roles = None
        if self._scan_recovery is not None:
            _stop_source("Restoring previous Wi-Fi scan ownership", self._scan_recovery.close)
        self._close_scan_policies()
        self._close_usb_connections()
        for thread in self._threads:
            if thread.ident is not None:
                _stop_source("Joining a wardrive worker", thread.join, timeout=5)
        with self._saving:
            pass
        if self.aircraft is not None:
            _stop_source("Stopping aircraft reception", self.aircraft.stop)
        if self.mesh is not None:
            _stop_source("Stopping LoRa reception", self.mesh.stop)
        if self.ble is not None:
            _stop_source("Stopping Bluetooth scans", self.ble.close)
        if self.watch is not None:
            self._unhook(self.watch)
            _stop_source("Stopping drive alerts", self.watch.stop)

    def stop(self, save=True):
        """End the wardrive and finish its files. With save off they are removed instead: every part of its log,
        its journal, its summary, its aircraft, mesh and alert files. Files of earlier wardrives are not touched:
        an alert file an earlier wardrive began is cut back to where this one found it."""
        if self.state != "running" and not self._owns_radios:
            return
        began = time.monotonic()
        monitor_stats = None
        try:
            monitor_stats = self.deep.status() if self.deep is not None else None
        except Exception:
            faults.note("Reading final monitor measurements")
        self._stop_sources()
        try:
            self._save_stop(save, began, monitor_stats)
        finally:
            with self._lock:
                if self.state != "stopped":
                    if self.writer is not None:
                        _stop_source("Closing a wardrive recording", self.writer.close)
                        self.writer = None
                    if self._local_writer is not None:
                        _stop_source("Closing a local recording", self._local_writer.close)
                        self._local_writer = None
                    self._stopped = time.monotonic()
                    self.state = "stopped"
            self._release_radios()
            self._summary_rows.close()
            if self._finisher is None:
                try:
                    self._summary_rows.close_db()
                except OSError as exc:
                    self._write_failed(exc, "summary")
            if self._own_wifi_names:
                self.wifi_names.close(timeout=0.0)
            _writing.discard(os.path.realpath(str(self.logs)))

    def _save_stop(self, save, began, monitor_stats):
        if save:
            self._flush_extremes()
        self._parts_done()
        with self._lock:
            try:
                if self.writer is not None:
                    writer = self.writer
                    if save:
                        self.writer.close()
                    else:
                        writer._let_go()
                    self.writer = None
                    if self.extremes and save:
                        self._finish(writer)
            except OSError as exc:
                self._refused(exc)
            if self._local_writer is not None:
                try:
                    self._local_writer.close() if save else self._local_writer._let_go()
                except OSError as exc:
                    self._local_refused(exc)
                self._local_writer = None
            self._stopped = time.monotonic()
            self.state = "stopped"
        if save:
            self._release_radios()
            with self._saving:
                self._write_summary()
            self._write_aircraft()
            self._write_mesh()
            self.performance.finish()
            try:
                self._write_performance(time.monotonic() - began, monitor_stats)
            except Exception:
                faults.note("Finishing drive performance")
        else:
            self.performance.finish()
            try:
                self._throw_away()
            finally:
                # No new drive may reuse an alert path before its old writer
                # is fenced and the discarded contribution has been removed.
                self._release_radios()

    def _write_performance(self, save_seconds, monitor_stats):
        """A report about the whole drive beside each finished Wi-Fi log, never an upload candidate."""
        found = self.performance.snapshot()
        found.update(save_seconds=save_seconds, rows=self.rows, parts=len(self.log_paths),
                     skipped_no_fix=self.skipped_no_fix, monitor_enabled=bool(self.cfg.get("deep_scan")))
        monitor = performance.monitor_snapshot(monitor_stats)
        if monitor is not None:
            found["monitor"] = monitor
        priority = performance.channel_priority_snapshot(self._channel_priority_status())
        if priority is not None:
            found["channel_priority"] = priority
        self._performance_report = found
        try:
            for log in self.log_paths or ([self._local_log] if self._local_log is not None else []):
                performance.write(performance.path_for(log), found)
        except (OSError, ValueError):
            faults.note("Saving drive performance")

    def performance_status(self):
        return self._performance_report or self.performance.snapshot()

    def _throw_away(self):
        """Remove everything this wardrive put on disk. Only names this wardrive made are touched. What could not
        be written earlier no longer matters: failed then says only whether something could not be removed."""
        doomed, left, self.removed = [], False, [path.name for path in self._made]
        for path in self._made:
            summary = _summary_path(path)
            doomed += [path, wigle.journal_path(path), path.with_name("." + path.name + ".tmp"), summary,
                       summary.with_name("." + summary.name), summary.with_name("." + summary.name + ".part")]
        if self._aside is not None:
            doomed.append(self._aside)
        try:
            self._summary_rows.cleanup()
        except OSError:
            left = True
        doomed += list(self._summaries)
        doomed += self.local_paths
        for side in (self.aircraft, self.mesh):
            if side is not None and hasattr(side, "discard"):
                try:
                    left = side.discard() is False or left
                except Exception:
                    left = True
                    faults.note("Removing a wardrive")
        # Later alert sessions can append to the same second's path. Undo them
        # newest first, before the first session restores/removes that file.
        for watch in reversed(self._watches):
            discard = getattr(watch, "discard", None)
            if discard is not None:
                try:
                    left = discard() is False or left
                except Exception:
                    left = True
                    faults.note("Removing drive alerts")
                continue
            alerts, earlier = getattr(watch, "log_path", None), getattr(watch, "log_start", None)
            if alerts is not None and earlier:
                left = wigle.cut(alerts, earlier) is False or left
            elif alerts is not None and earlier == 0:
                doomed.append(alerts)
        for path in doomed:
            try:
                Path(path).unlink(missing_ok=True)
            except OSError:
                left = True
        try:
            _settle(self.logs)
        except OSError:
            left = True
        self.log_paths, self.rows, self.discarded = [], 0, True
        self.local_paths, self.local_rows, self._local_log = [], 0, None
        self.error = self.write_fault = self._journal_error = ""
        self.failed = "Some files of this wardrive could not be removed" if left else ""

    def _write_aircraft(self):
        if self.aircraft is None:
            return
        try:
            self.aircraft_path = self.aircraft.finish()
        except (OSError, ValueError) as exc:
            self._write_failed(exc, "aircraft log")

    def _write_mesh(self):
        if self.mesh is None:
            return
        try:
            self.mesh_path = self.mesh.finish()
        except (OSError, ValueError) as exc:
            self._write_failed(exc, "mesh log")

    def _append(self, row, epoch, visit=None):
        with self._lock:
            if self.state != "running":
                return False
            try:
                if not self.extremes and self.writer is not None and self.writer.size >= ROTATE_BYTES:
                    self.writer.close()
                    self.writer = None
                if self.writer is None:
                    path = self._local_log if not self.log_paths and self._local_log is not None else \
                        wigle.new_log_path(self.logs, epoch, self._taken)
                    destination = wigle.journal_path(path) if self.extremes else path
                    self.writer = wigle.WigleWriter(destination, hardware.os_release(),
                                                    display_profile=self.display_profile)
                    if self.extremes:
                        self._taken.add(path.name)
                    if path not in self._made:
                        self._made.append(path)
                    self.log_paths.append(path)
                    try:
                        _settle(self.logs)
                    except OSError as exc:
                        # Keep collecting where file writes still work, but never hide the durability failure.
                        self._write_failed(exc, "log folder")
                if self.extremes:
                    self._summary_rows.append(self.writer.path, self.writer.size, visit)
                    if self._summary_rows.error is not None:
                        self._write_failed(self._summary_rows.error, "summary")
                self.writer.write_row(row)
                if not self.extremes:
                    self.rows += 1
                elif not self._holding:
                    self._end_if_full()
                self.error = self._journal_error
                return True
            except OSError as exc:
                self._refused(exc)
                return False

    def _local_seen(self, device, rssi, epoch, fix, observed_at=None):
        """Optional local persistence; never change the tracker state used to earn WiGLE rows."""
        if self.log_without_fix == "off" or device.ignored or self.state != "running":
            return
        if fix is None:
            point = (rssi, None, None, epoch, None, None)
            if device.unlocated_best is None or rssi > device.unlocated_best[0]:
                device.unlocated_best = point
            if device.unlocated_worst is None or rssi < device.unlocated_worst[0]:
                device.unlocated_worst = point
        if self._local_log is None:
            self._local_log = self.log_path or wigle.new_log_path(self.logs, epoch, self._taken)
            self._taken.add(self._local_log.name)
            if self._local_log not in self._made:
                self._made.append(self._local_log)
            # Checkpoints take _saving before _lock. Do not block a scan in the opposite lock order.
            if self._saving.acquire(blocking=False):
                try:
                    self._write_summary(final=False)
                    self._local_checkpoint = time.monotonic()
                finally:
                    self._saving.release()
        if fix is not None or self.log_without_fix != "rows":
            return
        observed_at = self.node_clock() if observed_at is None else observed_at
        if device.local_at is not None and observed_at - device.local_at < self.tracker.relog_seconds and \
                rssi - device.local_best < self.tracker.rssi_step and device.local_worst - rssi < self.tracker.rssi_step:
            return
        try:
            if self._local_writer is not None and self._local_writer.size >= ROTATE_BYTES:
                self._local_writer.close()
                self._local_writer = None
            if self._local_writer is None:
                path = unlocated.row_path(self._local_log, len(self.local_paths))
                self._local_writer = unlocated.Writer(path)
                self.local_paths.append(path)
                _settle(self.logs)
            self._local_writer.write_row(unlocated.Writer.row(device, rssi, epoch))
            self.local_rows += 1
            device.local_at = observed_at if device.local_at is None else max(device.local_at, observed_at)
            device.local_best = rssi if device.local_best is None else max(device.local_best, rssi)
            device.local_worst = rssi if device.local_worst is None else min(device.local_worst, rssi)
        except OSError as exc:
            self._local_refused(exc)

    def _local_refused(self, exc):
        self._local_write_failed = True
        if self._local_writer is not None:
            try:
                self.local_rows = max(0, self.local_rows - self._local_writer.abandon(exc))
            except OSError:
                pass
            self._local_writer = None
        self._write_failed(exc, "local recording")

    def _end_if_full(self):
        """A part that has reached the rotation size ends. Call this with the lock held."""
        if self.writer is not None and self.writer.size >= ROTATE_BYTES:
            self._ends_to(self.writer)
            writer = self.writer
            writer.close()
            try:
                self._rotate(writer)
            finally:
                self.writer = None

    def _ends_to(self, writer):
        """Before a part is finished, give it the exact strongest and weakest sightings it does not hold yet."""
        for device, point in self.tracker.take_extremes():
            row = wigle.WigleWriter.row(device.kind, _record(device), point[0], wigle.point_fix(point), point[3])
            if row is not None:
                self._summary_rows.append(writer.path, writer.size, device.order)
                writer.write_row(row)

    def _log(self, kind, record, rssi, fix, epoch):
        row = wigle.WigleWriter.row(kind, record, rssi, fix, epoch)
        return row is not None and self._append(row, epoch, record.get("visit"))

    def _flush_extremes(self, idle_before=None):
        """Give every device's exact strongest and weakest sighting a row of its own, in the part it is counted in."""
        with self._lock:
            self._holding = True
        try:
            for device, point in self.tracker.take_extremes(idle_before):
                self._log(device.kind, _record(device), point[0], wigle.point_fix(point), point[3])
        finally:
            with self._lock:
                self._holding = False
                if self.extremes and self.state == "running":
                    try:
                        self._end_if_full()
                    except OSError as exc:
                        self._refused(exc)

    def _position(self):
        """The fix, the time to stamp rows with, and the fix again only if it may be logged."""
        if self.log_without_fix == "off":
            fix, now, usable, looked = self._sample_position()
        else:
            # Optional local recording needs ordered usability intervals. Capture the
            # clock and snapshot together with their history update so overlapping
            # readers cannot erase earlier coverage or reopen an already observed gap.
            # Do not hold this lock while changing drive state or processing records.
            with self._position_lock:
                fix, now, usable, looked = self._sample_position()
        if self.waiting:
            if usable is None:
                self._waited_at = looked
            else:
                self._fixed()
        return fix, now, usable

    def _sample_position(self):
        """Sample and retain GPS metadata; local-recording callers serialize this step."""
        looked = self.node_clock()
        fix = self.gps.snapshot()
        now = gps_epoch(fix, self.clock())
        usable = fix if wigle.usable(fix, now, self.cfg.get("gps_max_hdop") or None) else None
        self._gps_usable = usable is not None
        self._scout_positions.observe(usable, looked, now)
        self.performance.gps(usable is not None)
        fixes = self._fixes
        with self._fixes_lock:
            if self.log_without_fix != "off":
                self._local_fix_coverage.observe(looked, usable is not None)
            last = fixes[-1] if fixes else None
            if usable is not None and (last is None or now - last[0] >= 1 or (abs(now - last[0]) >= FIX_APART and (
                    last[1]["latitude"] != usable["latitude"] or last[1]["longitude"] != usable["longitude"]))):
                fixes.append((now, usable))
                while abs(now - fixes[0][0]) > FIX_SECONDS:
                    fixes.popleft()
        return fix, now, usable, looked

    def _fixed(self):
        """The first usable fix: the drive time, the counters and the log start from here."""
        with self._lock:
            if self.waiting and self.state == "running":
                self._started, self.waiting = time.monotonic(), False

    def _before_fix(self, record, arrived):
        """Whether this was heard while the drive still had no usable fix, as a node reporting late may say."""
        lag, waited = record.get("lag"), self._waited_at
        return self.log_without_fix == "off" and (self.waiting or (
            lag is not None and waited is not None and arrived - lag < waited))

    def _counting(self):
        """Whether what is heard counts: not before the drive's first usable fix."""
        if self.waiting:
            self._position()
        return not self.waiting

    def _placement_index(self):
        with self._fixes_lock:
            fixes = tuple(self._fixes)
        return FixIndex(fixes)

    def _placed(self, record, now, fix, history=None, arrived=None):
        """When and where a node heard what it reports "lag" seconds late: the fix nearest that moment, its accuracy
        widened by the way driven between the two, and by the radio range of a wireless node."""
        if record.get("position_unknown"):
            return now, None
        if timed(record):
            when, placed = self._scout_positions.place(record, self.node_clock())
            if placed is not None and self.log_without_fix != "off":
                with self._fixes_lock:
                    if not self._local_fix_coverage.contains(record[OLDEST], record[LATEST]):
                        placed = None
            return (when if when is not None else now), placed if fix is not None else None
        lag = record.get("lag")
        if lag is None:
            return now, fix
        when = now - lag
        if fix is None:
            return when, None
        if self.log_without_fix != "off":
            heard = (self.node_clock() if arrived is None else arrived) - lag
            with self._fixes_lock:
                if not self._local_fix_coverage.contains(heard):
                    return when, None
        nearest = (history if history is not None else self._placement_index()).nearest(when)
        if nearest is None:
            return when, None
        gap, found = nearest
        spread = (found.get("speed") or 0.0) * gap + (AIR_RANGE_M if record.get("air") else 0.0)
        accuracy = wigle.accuracy_m(found)
        if spread and accuracy != "":
            found = dict(found, accuracy=round(accuracy + spread, 1))
        return when, found

    def _scout_alert_position(self, record):
        _, _, fix = self._position()
        if fix is None:
            return None, None
        return self._scout_positions.place(record, self.node_clock())

    def _local_epoch(self, sample, fallback):
        """Local receipt time from a recent GPS clock, even after its position becomes too old."""
        if not sample.get("utc"):
            return fallback
        stamp, age = gps_epoch(sample, None), sample.get("age_seconds")
        if stamp is not None and stamp >= wigle.MIN_EPOCH and finite(age) and 0 <= age <= STALE_SECONDS:
            return stamp + age
        return self.clock()

    def _local_timing(self, record, now, when, fix, arrived):
        """Date local sightings without allowing UTC corrections to change relog spacing."""
        observed = None
        if fix is None:
            when = now
        if timed(record):
            observed = observation_time(record, arrived)
            if observed is not None and fix is None:
                # Timing can be valid before GPS has any usable history. A verified
                # interval still dates a local row; an unset UTC clock stays unset.
                when = now + observed - arrived if now >= wigle.MIN_EPOCH else now
        elif not record.get("position_unknown"):
            lag = record.get("lag")
            if finite(lag) and lag >= 0:
                observed = arrived - lag
                if fix is None and now >= wigle.MIN_EPOCH:
                    when = now - lag
        return when, arrived if observed is None else observed

    def _wifi_sink(self, networks, adapter):
        began = time.monotonic()
        sample, now, fix = self._position()
        arrived = self.node_clock()
        local_now = self._local_epoch(sample, now) if self.log_without_fix != "off" else now
        min_rssi = self.cfg.get("min_rssi", -100)
        watch = self.watch
        if watch is not None:
            watch.offer_wifi(networks)      # first, so an alert never waits for the sweep to be logged
        counts = {"observations": len(networks), "waiting": len(networks) if self.waiting else 0}
        history = None
        for net in () if self.waiting else networks:
            try:
                if history is None and fix is not None and net.get("lag") is not None:
                    history = self._placement_index()
                when, place = self._placed(net, now, fix, history, arrived)
                observed = None
                if self.log_without_fix != "off":
                    when, observed = self._local_timing(net, local_now, when, place, arrived)
                if not self._before_fix(net, arrived):
                    outcome, new = self._wifi_seen(net, when, place, min_rssi, observed)
                    counts[outcome] = counts.get(outcome, 0) + 1
                    counts["new"] = counts.get("new", 0) + int(new)
                else:
                    counts["late"] = counts.get("late", 0) + 1
            except Exception:
                counts["errors"] = counts.get("errors", 0) + 1
                faults.note("Logging a Wi-Fi network")
        # The monitor protocol merges listeners before handing networks over. Do not falsely attribute all of
        # those sightings to the first USB adapter. Managed scanners and nodes keep their own contribution.
        source = adapter or {}
        if self.deep is not None and source.get("role") == "monitor":
            source = {"interface": "monitor-pool", "monitor_pool": True, "external": True}
        self.performance.batch(source, counts, time.monotonic() - began)

    def _wifi_seen(self, net, now, fix, min_rssi, observed_at=None):
        if net["rssi"] < min_rssi or (self._bands and net["band"] not in self._bands):
            return "filtered", False
        if not net["ssid"] and not self.cfg.get("log_hidden", True):
            return "filtered", False
        ignored = net["bssid"] in self.ignore_macs or net["ssid"] in self.ignore_names
        # History is display-only and does not bypass filters or store ignored names.
        if not ignored and net["ssid"]:
            self.wifi_names.observe(net["bssid"], net["ssid"], now)
        previous = self.wifi_names.lookup(net["bssid"], now) if not net["ssid"] and not ignored else ""
        with self._lock:
            device, new, reason = self.tracker.observe(
                WIFI, net["bssid"], net["rssi"], now, fix, name=net["ssid"], security=net["security"],
                capabilities=net["capabilities"], channel=net["channel"], frequency=net["frequency"],
                band=net["band"], ignored=ignored, previous_name=previous, time_span=self.log_without_fix != "off")
            self._local_seen(device, net["rssi"], now, fix, observed_at)
            if reason:
                self._log(WIFI, _record(device), net["rssi"], fix, now)
            elif fix is None:
                self.skipped_no_fix += 1
            return "filtered" if ignored else "with_fix" if fix is not None else "without_fix", new and not ignored

    def _ble_loop(self):
        interval = self.cfg.get("ble_interval", 1.0)
        last_rssi, waited = {}, True
        while not self._stop.is_set():
            began = time.monotonic()
            try:
                seen = self.ble.scan()
                self.ble_error = ""
                self._listening(True)
                if waited and not self.waiting:
                    last_rssi.clear()
                waited = self.waiting
                self._ble_sink(seen, last_rssi)
            except ScanUnavailable as exc:
                self.ble_error = str(exc)
                self._listening(False)
                self._stop.wait(5)
                continue
            except Exception:
                faults.note("Bluetooth scan")
                self.ble_error = "Bluetooth scan failed. Trying again."
                self._listening(False)
                self._stop.wait(5)
                continue
            self._stop.wait(poll_delay(interval, began, time.monotonic()))

    def _listening(self, on):
        watch = self.watch
        if watch is not None:
            watch.listening("ble", on)

    def _node_ble(self, seen):
        """A node reports a device again only when it has something new to say."""
        if seen:
            self._node_ble_at = time.monotonic()
        self._ble_sink(seen, {})

    def _ble_sink(self, seen, last_rssi):
        admitted = []
        for item in seen:
            try:
                if self._ble_admit(item, last_rssi, notify=False):
                    admitted.append(item)
            except Exception:
                faults.note("Logging a Bluetooth device")
        # Admit the whole batch to alert processing before a slow log write can hold up later detections.
        watch = self.watch
        if watch is not None:
            offer_batch = getattr(watch, "offer_ble_batch", None)
            if offer_batch is not None:
                try:
                    offer_batch(admitted)
                except Exception:
                    faults.note("Drive alerts, Bluetooth")
            else:
                for item in admitted:
                    try:
                        watch.offer_ble(item)
                    except Exception:
                        faults.note("Drive alerts, Bluetooth")
        sample, now, fix = self._position()
        arrived = self.node_clock()
        local_now = self._local_epoch(sample, now) if self.log_without_fix != "off" else now
        include_random = self.cfg.get("ble_random", True)
        min_rssi = self.cfg.get("min_rssi", -100)
        history = None
        for item in admitted:
            try:
                if history is None and fix is not None and item.get("lag") is not None:
                    history = self._placement_index()
                when, place = self._placed(item, now, fix, history, arrived)
                observed = None
                if self.log_without_fix != "off":
                    when, observed = self._local_timing(item, local_now, when, place, arrived)
                early = self._before_fix(item, arrived)
                self._ble_seen(item, last_rssi, when, place, include_random, min_rssi, early, admitted=True,
                               observed_at=observed)
            except Exception:
                faults.note("Logging a Bluetooth device")

    def _ble_admit(self, item, last_rssi, *, notify=True):
        mac = item["address"]
        if not is_mac(mac) or not fresh_observation(item, last_rssi):
            return False
        watch = self.watch
        if notify and watch is not None:
            watch.offer_ble(item)
        return True

    def _ble_seen(self, item, last_rssi, now, fix, include_random, min_rssi, early, *, admitted=False, observed_at=None):
        if not admitted and not self._ble_admit(item, last_rssi):
            return
        mac = item["address"]
        if early or item["rssi"] < min_rssi or (item.get("address_type", 1) != 0 and not include_random):
            return
        kind = BT if item.get("classic") else BLE
        manufacturer = item.get("manufacturer") or {}
        name = (item.get("name") or "")[:248]
        with self._lock:
            device, _, reason = self.tracker.observe(
                kind, mac, item["rssi"], now, fix, name=name, extra=min(manufacturer) if manufacturer else None,
                capabilities="Misc [BT]" if kind == BT else "Misc [LE]",
                ignored=mac in self.ignore_macs or (name and name in self.ignore_names),
                time_span=self.log_without_fix != "off")
            self._local_seen(device, item["rssi"], now, fix, observed_at)
            if reason:
                self._log(kind, _record(device), item["rssi"], fix, now)

    def status(self):
        fix = self.gps.snapshot() if self.state != "running" else self._position()[0]
        summary = self.tracker.summary()
        hdop, limit = fix.get("hdop"), self.cfg.get("gps_max_hdop") or None
        paths = self.log_paths
        kept = self.tracker.kept if self.extremes and self.writer is not None else 0
        summary.update(state=self.state, rows=self.rows + self._finishing + kept, files=len(paths),
                       log=str(paths[0]) if paths else "", skipped_no_fix=self.skipped_no_fix,
                       elapsed=self.elapsed(), waiting_for_fix=self.waiting,
                       local_log=str(unlocated.summary_path(self._local_log)) if self._local_log and self._local_saved
                       else str(self.local_paths[0]) if self.local_paths else "",
                       local_rows=self.local_rows, log_without_fix=self.log_without_fix,
                       aircraft=self.aircraft.count if self.aircraft is not None else None,
                       adsb=self.aircraft.status() if self.aircraft is not None else None,
                       aircraft_log=str(self.aircraft_path) if self.aircraft_path else "",
                       mesh=self.mesh.count if self.mesh is not None else None,
                       lora=self.mesh.status() if self.mesh is not None else None,
                       mesh_log=str(self.mesh_path) if self.mesh_path else "",
                       watch=self.watch.status() if self.watch is not None else None,
                       deep=self.deep.status() if self.deep is not None else None,
                       usb_autoconnect=self._usb_connection_status(),
                       wifi_allocation=self._scan_ownership_status(),
                       wifi_recovery_blocked=sorted(self._scan_recovery_blocked),
                       power=self._power_status(),
                       active_nodes=self.active_nodes(),
                       adapters=self.radio_status(), ble_error=self.ble_error, ble_nodes=self._nodes_hear_ble(),
                       error=self.error, failed=self.failed, write_fault=self.write_fault, gps=fix,
                       gps_usable=self._gps_usable,
                       gps_weak=bool(fix.get("valid") and limit and isinstance(hdop, (int, float)) and hdop > limit))
        if self.lora_only:
            summary["lora_only"] = True
        scout = self._scout.status()
        if scout is not None:
            summary["scout"] = scout
        return summary

    def _nodes_hear_ble(self):
        """Whether a node sent Bluetooth sightings lately, so a stopped built-in scan is not the whole picture."""
        heard = self._node_ble_at
        return heard is not None and time.monotonic() - heard < NODE_BLE_SECONDS

    def active_nodes(self):
        """Confirmed scanner nodes, without counting saved entries or bridges."""
        if self.state != "running" or self._stop.is_set() or self.lora_only:
            return 0
        count = 0
        if self.nodes is not None and hasattr(self.nodes, "active_count"):
            try:
                count = self.nodes.active_count(self)
            except Exception:
                faults.note("Counting active scanner nodes")
        scout = self._scout.radios()
        return count + int(bool(scout and scout[0].get("state") == "scanning"))

    def _power_status(self):
        guard = self.guard
        if guard is None:
            return None
        found = guard.status()
        if hasattr(guard, "adapters_line"):
            deep = self.deep.status() if self.deep is not None else None
            listening = [item["interface"] for item in (deep or {}).get("listeners") or ()]
            found["line"] = guard.adapters_line(list(self._scanning or ()), listening)
        return found

    def radio_status(self):
        """The radios of the wardrive: the Wi-Fi adapters, then the nodes."""
        found = self.fleet.status() if self.fleet else []
        if self.deep is not None and self.fleet:
            found += self.deep.radio_status()
        return found + (self.nodes.adapters() if self.nodes is not None and self.fleet else []) + self._scout.radios()

    def _set_aside(self, devices):
        """Summary lines of devices dropped from memory wait in a file until the wardrive ends."""
        devices, log = [d for d in devices if not d.ignored], self._local_log or self.log_path
        if not devices or log is None and self._aside is None:
            return
        if self._aside is None:
            path = _summary_path(log)
            suffix = ".part.visits-v1" if self.extremes else ".part"
            self._aside = path.with_name("." + path.name + suffix)
        try:
            _mend(self._aside)
            fd = os.open(str(self._aside), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            with os.fdopen(fd, "a", encoding="utf-8", newline="") as out:
                csv.writer(out, lineterminator="\n").writerows(
                    _summary_row(d, self.tracker) + ([d.order] if self.extremes else []) for d in devices)
        except OSError as exc:
            self._write_failed(exc, "summary")

    def _write_summary(self, final=True):
        """A spreadsheet next to the log: one line per device with its strongest and weakest sighting. Before the
        stop it is a copy of what is known so far, and the lines set aside for the stop are kept."""
        log = self._local_log or self.log_path
        if log is None:
            self._old_summaries(None)
            if final:
                try:
                    self._summary_rows.cleanup()
                except OSError as exc:
                    self._write_failed(exc, "summary")
                    return False
            return True
        path = _summary_path(log)
        tmp, aside = path.with_name("." + path.name), self._aside or path.with_name("." + path.name + ".part")
        saved = False
        try:
            if final and self.extremes and self._summary_rows.error is not None:
                raise self._summary_rows.error
            fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as out:
                writer = csv.writer(out, lineterminator="\n")
                writer.writerow(SUMMARY_COLUMNS)
                pending = []

                def flush_counts():
                    if pending:
                        counts = self._summary_rows.counts(visit for _, visit in pending)
                        for row, visit in pending:
                            row[10] = counts[visit]
                            writer.writerow(row)
                        pending.clear()

                if aside.exists():
                    _mend(aside)
                    with open(aside, encoding="utf-8", newline="") as earlier:
                        if self.extremes:
                            for row in csv.reader(earlier):
                                if not aside.name.endswith(".part.visits-v1"):
                                    if final or len(row) != len(SUMMARY_COLUMNS):
                                        raise ValueError("Legacy summary visit identity is missing")
                                    writer.writerow(row)
                                    continue
                                if len(row) != len(SUMMARY_COLUMNS) + 1:
                                    raise ValueError("Summary visit identity is missing")
                                visit = int(row.pop())
                                if final:
                                    pending.append((row, visit))
                                    if len(pending) >= summary_rows.BATCH_ROWS:
                                        flush_counts()
                                else:
                                    writer.writerow(row)
                        else:
                            shutil.copyfileobj(earlier, out)
                for device in self.tracker.found():
                    if device.ignored:
                        continue
                    row = _summary_row(device, self.tracker)
                    if self.extremes and final:
                        pending.append((row, device.order))
                        if len(pending) >= summary_rows.BATCH_ROWS:
                            flush_counts()
                    else:
                        writer.writerow(row)
                flush_counts()
                out.flush()
                wigle.fsync(out.fileno())
            os.replace(tmp, path)
            _settle(path.parent)
            saved = True
            if self._local_log is not None:
                self._local_saved = True
            if not final:
                self._summaries.add(path)
        except (OSError, ValueError) as exc:
            self._write_failed(exc, "summary")
        for hidden in (tmp, aside) if final and saved else (tmp,):
            try:
                hidden.unlink(missing_ok=True)
            except OSError:
                pass
        if final and saved:
            self._old_summaries(path)
            try:
                self._summary_rows.cleanup()
            except OSError as exc:
                self._write_failed(exc, "summary")
                return False
        return saved

    def _old_summaries(self, kept):
        """A summary saved early under the name of a part that held no rows in the end goes with that part."""
        for path in self._summaries - {kept}:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        self._summaries.clear()


def deauth_words(burst):
    """The evidence line of a disconnect flood heard by Deep scan."""
    if burst.get("any"):
        text = "Disconnect burst: %d frames to everyone in 3 s from several senders" % burst["count"]
    else:
        text = "Disconnect burst: %d frames in 3 s from %s; %d to everyone" % (
            burst["count"], burst["sender"], burst["bcast"])
    return text + (", ch %s" % burst["channel"] if burst.get("channel") else "")


def _mend(path):
    """Cut off a last line that a full card left half written, so that the next line does not join it."""
    try:
        with open(path, "rb+") as part:
            end = part.seek(0, os.SEEK_END)
            if not end:
                return
            part.seek(end - 1)
            if part.read(1) == b"\n":
                return
            # Summary fragments grow for the entire drive. A complete last row
            # needs one byte checked, and even a torn huge row needs only one
            # small block in memory instead of a copy of every earlier record.
            while end:
                start = max(0, end - 64 * 1024)
                part.seek(start)
                data = part.read(end - start)
                newline = data.rfind(b"\n")
                if newline >= 0:
                    part.truncate(start + newline + 1)
                    return
                end = start
            part.truncate(0)
    except FileNotFoundError:
        pass


def _extreme(point):
    if not point:
        return ["", "", "", ""]
    return [int(round(point[0])), "%.7f" % point[1] if point[1] is not None else "",
            "%.7f" % point[2] if point[2] is not None else "", _utc(point[3])]
