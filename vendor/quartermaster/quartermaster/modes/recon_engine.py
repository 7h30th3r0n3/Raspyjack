"""Recon mode: watch for surveillance and tracking devices on every radio, without logging a wardrive.

Wi-Fi comes from every adapter at once and Bluetooth from BlueZ. Both only
scan: nothing is connected to. Each device is graded by the classifier in
`recon`, and flagged devices are kept in a live table and written to a JSON
Lines log.
"""

from array import array
from collections import deque
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import threading
import time

import zlib

from quartermaster.alerts import drive_watch, recon, tones
from quartermaster.logbook import wigle
from quartermaster.logbook.wifi_names import NameHistory
from quartermaster.logbook.gnss import gps_epoch
from quartermaster.logbook.tracker import distance_m
from quartermaster.logbook.timed_position import TimedPositions, timed
from quartermaster.modes.engine import BANDS, DEFAULT_ROOT, MIN_FREE_BYTES, _ScoutSession, _stop_deep, _stop_source
from quartermaster.radio import selected_scan, deepscan, shared_scan
from quartermaster.radio.ble import BleScanner, fresh_observation, poll_delay
from quartermaster.system import radio_choices
from quartermaster.radio.wifi import ScanUnavailable, WifiFleet
from quartermaster.system import faults, hardware, ownership

BLE_INTERVAL = 1.0
LOG_INTERVAL = 30.0
ALERT_AGAIN = 900.0
FOLLOW_MIN_SECONDS = 600
FOLLOW_MIN_METERS = 800
MAX_DEVICES = 3000
ACTIVE_SECONDS = 60
WRITE_BATCH = 32
STOP_TIMEOUT = 5.0


class SignalHistory:
    """The last signal readings of a device as (time, dBm), packed in one array to keep a busy session small."""

    __slots__ = ("points", "limit")

    def __init__(self, limit=60):
        self.points, self.limit = array("d"), limit

    def append(self, point):
        when, rssi = point
        if isinstance(rssi, (int, float)):
            self.points.extend((when, rssi))
            if len(self.points) > 2 * self.limit:
                del self.points[:2]

    def __iter__(self):
        points = self.points.tolist()
        return iter(list(zip(points[::2], points[1::2])))

    def __len__(self):
        return len(self.points) // 2


class AlertSound:
    """Queue Recon sounds on the tone player's thread."""

    def __init__(self, player=None):
        self.player = player if player is not None else tones.Player()

    def play(self, volume="medium", tone="beep", kind="recon"):
        return self.player.play(tone, volume, kind=kind)

    def prepare(self, cfg):
        """Make the Recon tones ahead, as Drive Alerts does, so the first alert of each kind sounds at once: a tone
        made when its first alert comes takes up to two seconds on a CardputerZero."""
        volume = cfg.get("drive_alert_volume", "medium")
        prepare = getattr(self.player, "prepare", None)
        if prepare is None or not cfg.get("recon_sound", True) or volume == "off":
            return None
        muted = cfg.get("drive_alert_mute", ())
        return prepare([("beep", volume)] + [(drive_watch.tone_for(cfg, kind), volume)
                                             for kind in sorted(drive_watch.DEFAULT_TONES) if kind not in muted])


class Recon:
    def __init__(self, cfg, gps, root=DEFAULT_ROOT, adapters=None, ble=None, fleet=WifiFleet, sound=None,
                 clock=time.time, nodes=None, deep=deepscan.DeepScan, *, display_profile="cardputer", scout=None,
                 wifi_names=None):
        self.cfg = dict(cfg)
        self.deep_class, self.deep = deep, None
        self.nodes = nodes
        self.gps = gps
        self.root = Path(root)
        self._own_wifi_names = wifi_names is None
        self.wifi_names = wifi_names if wifi_names is not None else NameHistory(self.root, clock=clock)
        self.adapters = adapters
        self.ble = ble
        self._own_ble = ble is None
        self.fleet_class = fleet
        self.fleet = None
        self._selected_scans = None
        self._closed_selected_scans = None
        self._popular_channels = None
        self._scan_policy_lock = threading.Lock()
        self._scan_recovery = None
        self.sound = sound or AlertSound()
        self.clock = clock
        self.node_clock = getattr(nodes, "clock", None) or time.monotonic
        self._scout_positions = TimedPositions()
        self.lock = threading.Lock()
        self._log_lock = threading.Lock()
        self._observations = threading.Condition()
        self._active_observations = 0
        self._accepting_observations = True
        self._finishing_stop = False
        self.state = "idle"
        self.errors = {}
        self.devices = {}
        self.alerts = deque(maxlen=50)
        self.unseen_alerts = 0
        self.log_path = None
        self.started = 0.0
        self.counters = dict(observations=0, classified=0, alerts=0, log_errors=0, logged=0)
        self.totals = {"wifi": 0, "ble": 0}
        self._seen = set()
        self._cache = {}
        self._log = None
        self._synced = 0.0
        self._stop = threading.Event()
        self._threads = []
        self._ble_thread = None
        self._ble_finished = threading.Event()
        self._ble_finished.set()
        self._hotplug = False
        self._scout = _ScoutSession(self, scout, display_profile == "cardputer" and self.cfg.get("wifi", True))

    def enabled(self, category):
        return category in self.cfg.get("recon_categories", recon.CATEGORIES)

    def display_min(self):
        return recon.CONFIDENCE_BY_KEY.get(self.cfg.get("recon_display_min", "low"), recon.LOW)

    def alert_min(self):
        return recon.CONFIDENCE_BY_KEY.get(self.cfg.get("recon_alert_min", "medium"), recon.MEDIUM)

    def start(self):
        if self.state == "running":
            return
        if self.state == "stopping":
            raise RuntimeError("Recon is still finishing its recording")
        ownership.claim("recon")
        try:
            self.wifi_names.start()
            directory = self.root / "recon"
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            self._hotplug = self._hotplug or self.adapters is None
            if self._hotplug:
                hardware.forget_radios()
                self.adapters = hardware.wifi_adapters()
            self.errors.clear()
            self._closed_selected_scans = None
            self._popular_channels = None
            self._scout_positions.clear()
            self._remember_position(self.gps.snapshot())
            self.devices.clear()
            self.alerts.clear()
            self._cache.clear()
            self._seen = set()
            self.totals = {"wifi": 0, "ble": 0}
            self.unseen_alerts = 0
            self.counters = dict(observations=0, classified=0, alerts=0, log_errors=0, logged=0)
            stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime(gps_epoch(self.gps.snapshot(), self.clock())))
            self.log_path = directory / ("recon_%s.jsonl" % stamp)
            self._log = None
            # A timed-out scan may still be returning from the previous session. Never clear its stop token.
            with self._observations:
                self._stop = threading.Event()
                self._ble_thread = None
                self._ble_finished = threading.Event()
                self._accepting_observations = True
                self.started = time.monotonic()
                self.state = "running"
            usable = self._priority_roles(self._usable())
            self._selected_roles(usable)  # Reserve before recovering old selected leases.
            self._reserve_selected(usable)
            self._scan_recovery = selected_scan.RecoveryGroup(selected=[a["interface"] for a in usable
                if a.get("external") and ("scan_selection" in a or a.get("shared_scan"))])
            usable = [a for a in usable if not self._scan_recovery.blocked(a)]
            self.fleet = self.fleet_class(self._selected_roles(self._deep_scan(usable)), self._wifi_sink, 0.0)
            self.fleet.start()
            if self.nodes is not None:
                self.nodes.attach(self, self._wifi_sink, self._node_ble)
            if hasattr(self.sound, "prepare"):
                self.sound.prepare(self.cfg)
            self._threads = [threading.Thread(target=self._housekeeping, args=(self._stop,), daemon=True,
                                              name="recon-housekeeping")]
            source = self.cfg.get("ble_source", "auto")
            assignments = radio_choices.bluetooth_options(self.cfg)
            if self._own_ble and self.ble is not None and (getattr(self.ble, "source", "auto") != source or
                    getattr(self.ble, "assignments", {}) != assignments):
                self.ble.close()
                self.ble = None
            if self.ble is None:
                args = {"source": source} if source != "auto" else {}
                if assignments:
                    args["assignments"] = assignments
                self.ble = BleScanner(**args)
            self._ble_thread = threading.Thread(target=self._ble_worker,
                                                args=(self._stop, self.ble, self._ble_finished), daemon=True,
                                                name="recon-ble")
            self._threads.append(self._ble_thread)
            for thread in self._threads:
                thread.start()
            self._scout.start(BANDS.get(self.cfg.get("wifi_bands", "all")))
        except BaseException:
            if self.state == "running":
                _stop_source("Cleaning up a failed Recon start", self.stop)
            else:
                ownership.release("recon")
                if self._own_wifi_names:
                    _stop_source("Closing Recon network name history", self.wifi_names.close, timeout=0.0)
            raise

    def _deep_scan(self, usable):
        """Deep scan in Recon: the monitor adds what it hears; the other adapters scan as before."""
        self.deep = None
        if self.deep_class is None or not deepscan.wanted(self.cfg):
            return usable
        ordinary, selected = selected_scan.split(usable)
        try:
            deep = self.deep = self.deep_class(self.cfg)
            if hasattr(deep, "configure_channel_history") and self.cfg.get("wifi_channel_priority") in ("popular", "coordinated"):
                deep.configure_channel_history(self.root / "logs")
            if hasattr(deep, "delegate_tuning"):
                deep.delegate_tuning(getattr(self, "_popular_channels", None))
            if not deep.open():
                return deep.scanners(ordinary) + selected
            deep.plan_roles(ordinary, self._node_bands())
            deep.start(self._wifi_sink, self._deep_frame)
            managed = deep.managed(ordinary)
            deep.tune(managed)
            return deep.scanners(managed) + selected
        except Exception:
            faults.note("Starting Deep scan in Recon")
            if self.deep is not None:
                if not _stop_deep(self.deep, "Cleaning up a failed Recon Deep scan start"):
                    raise RuntimeError("Radio helper cleanup failed; Recon was not started")
                self.deep = None
            return usable

    def _node_bands(self):
        return self.nodes.wifi_bands() if self.nodes is not None else ()

    def _deep_frame(self, event):
        frame = bytes(event.get("frame") or b"")
        result = recon.classify_wifi(event.get("address"), frame=frame, hopping=bool(event.get("hopping")))
        item = {"bssid": str(result.get("address") or event.get("address") or "").upper(), "ssid": "",
                "rssi": event.get("rssi"), "channel": event.get("channel"), "frequency": event.get("frequency"),
                "frame": frame, "hopping": bool(event.get("hopping"))}
        self._observe("wifi", item)

    def _selected_scan_status(self):
        plans = self._selected_scans or self._closed_selected_scans
        return plans.status if plans is not None else []

    def _reserve_selected(self, adapters):
        with self._scan_policy_lock:
            if self._stop.is_set():
                return
            if self._selected_scans is not None:
                self._selected_scans.reserve(adapters)
            if isinstance(self._popular_channels, shared_scan.Shared):
                self._popular_channels.reserve(adapters)

    def _selected_roles(self, adapters):
        with self._scan_policy_lock:
            if self._stop.is_set():
                return []
            if self._selected_scans is None and any("scan_selection" in a and not selected_scan.shared_owned(a)
                                                    for a in adapters):
                self._selected_scans = selected_scan.Selections()
            result = self._selected_scans.attach(adapters) if self._selected_scans is not None else adapters
            if self._popular_channels is not None:
                self._popular_channels.observe(result)
            return result

    def _priority_roles(self, adapters):
        with self._scan_policy_lock:
            if self._stop.is_set():
                return []
            if self._popular_channels is None:
                self._popular_channels = shared_scan.Shared(self.cfg, self.root / "logs", nodes=self.nodes, owner=self,
                                                            stopping=self._stop.is_set)
            return self._popular_channels.attach(adapters)

    def _close_scan_policies(self):
        with self._scan_policy_lock:
            selected = self._selected_scans
            if selected is not None:
                self._closed_selected_scans = selected
                self._selected_scans = None
            priority = self._popular_channels
        if selected is not None:
            _stop_source("Restoring Recon selected Wi-Fi bands", selected.close)
        if priority is not None:
            _stop_source("Stopping Recon channel priority", priority.close)

    def _channel_priority_status(self):
        priority = getattr(self, "_popular_channels", None)
        return priority.status if priority is not None else {"state": "off"}

    def _usable(self):
        return radio_choices.wifi_adapters([a for a in self.adapters if a.get("bands") or not a.get("phy")], self.cfg)

    def _housekeeping(self, session=None):
        session = self._stop if session is None else session
        upkeep = time.monotonic()
        while not session.wait(.5):
            try:
                fix = self.gps.snapshot()
                with self._observing(session) as admitted:
                    if not admitted:
                        return
                    self._remember_position(fix)
                if time.monotonic() - upkeep >= 4:
                    self._follow_adapters(session)
                    upkeep = time.monotonic()
            except Exception:
                if not session.is_set():
                    faults.note("Recon upkeep")

    def _follow_adapters(self, session=None):
        session = self._stop if session is None else session
        fleet, deep = self.fleet, self.deep
        if (self._hotplug or self._popular_channels is not None) and hasattr(fleet, "refresh"):
            try:
                adapters = hardware.wifi_adapters() if self._hotplug else self.adapters
                # Discovery can outlive the bounded stop. Apply it only to the session that requested it.
                with self._observing(session) as admitted:
                    if not admitted:
                        return
                    self.adapters = adapters
                    usable = self._priority_roles(self._usable())
                    usable = self._selected_roles(usable)
                    self._reserve_selected(usable)
                    if self._scan_recovery is not None:
                        usable = [a for a in usable if not self._scan_recovery.blocked(a)]
                    if deep is not None:
                        ordinary, selected = selected_scan.split(usable)
                        usable = deep.follow(ordinary, adapters, self._node_bands()) + selected
                    fleet.refresh(self._selected_roles(usable))
            except OSError:
                pass
        with self._observing(session) as admitted:
            if not admitted:
                return
            errors = [("%s: %s" % (s["label"], s["error"]) if s.get("method") == "node" else s["error"])
                      for s in self.radio_status() if s.get("error")]
            if errors:
                self.errors["wifi"] = errors[0]
            else:
                self.errors.pop("wifi", None)

    def stop(self):
        with self._observations:
            if self.state != "running":
                return
            self.state = "stopping"
            self._stop.set()
        self._scout.stop()
        if self.nodes is not None:
            _stop_source("Detaching Recon nodes", self.nodes.detach, self)
        if self.fleet is not None:
            _stop_source("Stopping Recon Wi-Fi scans", self.fleet.stop)
        if self.deep is not None:
            _stop_deep(self.deep, "Stopping Deep scan in Recon")
        self._close_scan_policies()
        if self._scan_recovery is not None:
            _stop_source("Restoring previous Recon scan ownership", self._scan_recovery.close)
        deadline = time.monotonic() + STOP_TIMEOUT
        for thread in self._threads:
            if thread.ident is not None:
                _stop_source("Joining a Recon worker", thread.join, timeout=max(0.0, deadline - time.monotonic()))
        if self._ble_thread is None or self._ble_thread.ident is None:
            # A constructor/start failure never entered the worker's finalizer.
            if self.ble is not None:
                _stop_source("Stopping Recon Bluetooth scans", self.ble.close)
            self._ble_finished.set()
        # Sources finish callbacks already handed to us before this gate closes. If storage outlives the
        # bounded join, the last admitted observer closes the file; stop must not close between its chunks.
        with self._observations:
            self._accepting_observations = False
        self._finish_stop()
        with self._observations:
            self._observations.wait_for(lambda: self.state == "idle",
                                        timeout=max(0.0, deadline - time.monotonic()))

    def _finish_stop(self):
        with self._observations:
            if self.state != "stopping" or self._accepting_observations or self._active_observations or \
                    not self._ble_finished.is_set() or \
                    self._finishing_stop:
                return
            self._finishing_stop = True
        with self._log_lock:
            if self._log is not None:
                try:
                    self._log.close()
                except OSError:
                    pass
                self._log = None
        ownership.release("recon")
        if self._own_wifi_names:
            # Persistence belongs to its worker; finishing a scan or releasing radios never waits on storage.
            _stop_source("Closing Recon network name history", self.wifi_names.close, timeout=0.0)
        with self._observations:
            self.state = "idle"
            self._finishing_stop = False
            self._observations.notify_all()

    def elapsed(self):
        return time.monotonic() - self.started if self.state == "running" else 0

    def radio_status(self):
        """The radios Recon listens with: the Wi-Fi adapters, then the nodes."""
        found = self.fleet.status() if self.fleet else []
        if self.deep is not None and self.fleet:
            found += self.deep.radio_status()
        return found + (self.nodes.adapters() if self.nodes is not None and self.fleet else []) + self._scout.radios()

    def _wifi_sink(self, networks, adapter):
        for net in networks:
            self._observe("wifi", net)

    def _node_ble(self, seen):
        self._ble_batch(seen, partial=True)

    def _observe(self, transport, item, partial=False, deferred=None):
        """One device that cannot be read must not hide the others heard with it."""
        try:
            self.observe(transport, item, partial=partial, deferred=deferred)
        except Exception:
            faults.note("Recon, a %s device" % transport)

    def _ble_worker(self, session, scanner, finished):
        try:
            self._ble_loop(session, scanner)
        finally:
            # A pending BlueZ call can reopen discovery before returning. Close only after it settles, and
            # retain ownership until this finalizer completes so no new session can share its connection.
            _stop_source("Stopping Recon Bluetooth scans", scanner.close)
            finished.set()
            self._finish_stop()

    def _ble_loop(self, session=None, scanner=None):
        session = self._stop if session is None else session
        scanner = self.ble if scanner is None else scanner
        last_rssi = {}
        interval = self.cfg.get("ble_interval", BLE_INTERVAL)
        while not session.is_set():
            began = time.monotonic()
            try:
                seen = scanner.scan()
                with self._observing(session) as admitted:
                    if not admitted:
                        return
                    self.errors.pop("ble", None)
                    self._ble_batch(seen, last_rssi)
            except ScanUnavailable as exc:
                with self._observing(session) as admitted:
                    if not admitted:
                        return
                    self.errors["ble"] = str(exc)
                session.wait(5)
                continue
            except Exception:
                with self._observing(session) as admitted:
                    if not admitted:
                        return
                    faults.note("Recon Bluetooth scan")
                    self.errors["ble"] = "Bluetooth scan failed. Trying again."
                session.wait(5)
                continue
            session.wait(poll_delay(interval, began, time.monotonic()))

    def _ble_batch(self, seen, previous=None, *, partial=False):
        with self._observing() as admitted:
            if not admitted:
                return
            records, processed = [], 0
            try:
                for item in seen:
                    try:
                        if previous is None or fresh_observation(item, previous):
                            self._observe_device("ble", item, partial=partial, deferred=records)
                    except Exception:
                        faults.note("Recon, a ble device")
                    processed += 1
                    if processed >= WRITE_BATCH:
                        self._flush_records(records)
                        processed = 0
            finally:
                self._flush_records(records)

    def _flush_records(self, records):
        # A bounded group of alerts reaches audio before storage can block, without retaining a full scan's
        # records in memory. Keep the file open until every admitted group is written during shutdown.
        with self._log_lock:
            for record in records:
                try:
                    self._write(record)
                except Exception:
                    self.counters["log_errors"] += 1
                    self.errors["storage"] = "Recon log write failed"
                    faults.note("Writing Recon observations")
            records.clear()

    @contextmanager
    def _observing(self, session=None):
        with self._observations:
            admitted = self._accepting_observations and (session is None or
                                                        session is self._stop and not session.is_set())
            if admitted:
                self._active_observations += 1
        try:
            yield admitted
        finally:
            if admitted:
                with self._observations:
                    self._active_observations -= 1
                    self._observations.notify_all()
                self._finish_stop()

    def classify(self, transport, item):
        if len(self._cache) > 8000:
            self._cache.clear()
        if transport == "wifi":
            frame = item.get("frame")
            if frame:
                key = ("frame", item["bssid"], zlib.crc32(bytes(frame[:64])), bool(item.get("hopping")))
                if key not in self._cache:
                    self._cache[key] = recon.classify_wifi(item["bssid"], frame=bytes(frame),
                                                           hopping=bool(item.get("hopping")))
                return self._cache[key]
            key = ("wifi", item["bssid"], item.get("ssid", ""))
            if key not in self._cache:
                self._cache[key] = recon.classify_wifi(item["bssid"], item.get("ssid", ""))
            return self._cache[key]
        ad = item.get("raw_ad") or recon.advertisement_from_properties(
            item.get("name"), item.get("uuids", ()), item.get("manufacturer"), item.get("service_data"))
        key = ("ble", item["address"], item.get("address_type", 1), ad)
        if key not in self._cache:
            self._cache[key] = recon.classify_ble(item["address"], item.get("address_type", 1), ad)
        return self._cache[key]

    def observe(self, transport, item, now=None, partial=False, deferred=None):
        with self._observing() as admitted:
            if admitted:
                return self._observe_device(transport, item, now=now, partial=partial, deferred=deferred)

    def _observe_device(self, transport, item, now=None, partial=False, deferred=None):
        """partial: the item carries less than a full advertisement (a node's line), so what was found from a
        fuller one is kept."""
        now = self.clock() if now is None else now
        address = item["bssid"] if transport == "wifi" else item["address"]
        result = self.classify(transport, item)
        known = self.devices.get((transport, address)) if partial or transport == "wifi" else None
        if known is not None and known.get("result", result)["confidence"] > result["confidence"] and \
                (partial or known.get("remote_id") and not item.get("frame")):
            result = known["result"]
        category = result.get("category")
        shown = bool(category) and self.enabled(category) and result["confidence"] >= self.display_min()
        # A delayed batch without observation ages cannot use its arrival position.
        current_gps = self.gps.snapshot()
        self._remember_position(current_gps)
        observed_at = None
        gps = {} if item.get("position_unknown") else current_gps
        if timed(item):
            observed_at, placed = self._scout_positions.place(item, self.node_clock())
            gps = placed or {}
        rssi = item.get("rssi")
        key = (transport, address)
        record = alert = None
        followed = False
        with self.lock:
            self.counters["observations"] += 1
            seen = hash(key)
            if seen not in self._seen and len(self._seen) < 50000:
                self._seen.add(seen)
                self.totals[transport] += 1
            device = self.devices.get(key)
            if device is None:
                if len(self.devices) >= MAX_DEVICES:
                    self._make_room()
                device = self.devices[key] = {
                    "transport": transport, "address": address, "first_seen": now, "count": 0, "best_rssi": rssi,
                    "rssi_history": SignalHistory(), "places": [], "alerted_at": None, "logged_at": 0.0,
                    "follow": False, "category": None, "confidence": 0}
            device["count"] += 1
            away = now - device.get("last_seen", now)
            device["last_seen"] = now
            device["rssi"] = rssi
            device["rssi_history"].append((now, rssi))
            if transport == "wifi":
                # A blank reading does not erase a name actually heard in this session. Classification above
                # still uses this observation's own fields, never a name remembered from another session.
                name = item.get("ssid")
                if name:
                    self.wifi_names.observe(address, name, now)
                device["name"] = name or device.get("name", "")
                device["previous_name"] = "" if device["name"] else self.wifi_names.lookup(address, now)
            else:
                device["name"] = item.get("name") or result.get("name", "") or (
                    device.get("name", "") if partial else "")
            device["result"] = result
            for field in ("channel", "frequency", "security", "band", "address_type"):
                if item.get(field) not in (None, ""):
                    device[field] = item[field]
            changed = (device["category"], device["confidence"]) != (category if shown else None,
                                                                     result["confidence"] if shown else 0)
            device["category"] = category if shown else None
            device["confidence"] = result["confidence"] if shown else 0
            for field in ("label", "evidence", "vendor", "beacon"):
                if result.get(field):
                    device[field] = result[field]
            if result.get("remote_id"):
                device["remote_id"] = recon._merge_drone(device.get("remote_id"), result["remote_id"])
            if isinstance(rssi, (int, float)) and (device["best_rssi"] is None or rssi >= device["best_rssi"]):
                device["best_rssi"] = rssi
                if gps.get("valid"):
                    device["best_fix"] = (gps["latitude"], gps["longitude"])
            if gps.get("valid"):
                places = device["places"]
                if not places or now - places[-1][0] >= 60:
                    places.append((now, gps["latitude"], gps["longitude"]))
                    del places[:-30]
                if shown and not device["follow"] and self._following(places):
                    device["follow"] = followed = True
                    changed = True
            if shown and changed:
                self.counters["classified"] += 1
            follow = device["follow"] and not result.get("hint_only")
            if shown and (result["confidence"] >= self.alert_min() or follow) and \
                    (device["alerted_at"] is None or away >= ALERT_AGAIN or followed):
                device["alerted_at"] = now
                alert = {"time": now, "transport": transport, "address": address, "category": category,
                         "label": recon.CATEGORY_LABELS[category], "confidence": result["confidence"],
                         "evidence": result.get("evidence", ""), "rssi": rssi, "name": device.get("name", ""),
                         "follow": follow}
                self.alerts.appendleft(alert)
                self.unseen_alerts += 1
                self.counters["alerts"] += 1
            if shown and (changed or alert or now - device["logged_at"] >= LOG_INTERVAL):
                device["logged_at"] = now
                record = {"time": now, "transport": transport, "address": address, "rssi_dbm": rssi,
                          "name": device.get("name", ""), "category": category, "label": result.get("label"),
                          "confidence": recon.CONFIDENCE_KEYS[result["confidence"]],
                          "evidence": result.get("evidence", ""), "vendor": result.get("vendor", ""),
                          "alert": bool(alert), "following": device["follow"]}
                if gps.get("valid"):
                    record["receiver"] = {"latitude": gps["latitude"], "longitude": gps["longitude"]}
                    if observed_at is not None:
                        record["observed_time"] = observed_at
                        record["observation_uncertainty_ms"] = item["observation_uncertainty_ms"]
                for field in ("channel", "frequency", "security", "address_type"):
                    if field in device:
                        record[field] = device[field]
                if result.get("remote_id"):
                    record["remote_id"] = device["remote_id"]
                if result.get("beacon"):
                    record["beacon"] = result["beacon"]
        try:
            if alert and self.cfg.get("recon_sound", True):
                volume = self.cfg.get("drive_alert_volume", "medium")
                # Every kind with a tone in Settings > Alert me about sounds that tone here too; a kind without one beeps.
                if category in drive_watch.DEFAULT_TONES:
                    tone = drive_watch.tone_for(self.cfg, category)
                    if tone != "silent" and category not in self.cfg.get("drive_alert_mute", ()):
                        self.sound.play(volume, tone, "recon-" + category)
                else:
                    self.sound.play(volume)
        finally:
            if record is not None:
                if deferred is not None:
                    deferred.append(record)
                else:
                    with self._log_lock:
                        self._write(record)
        return device

    def _remember_position(self, fix):
        epoch = gps_epoch(fix, self.clock())
        usable = fix if wigle.usable(fix, epoch, self.cfg.get("gps_max_hdop") or None) else None
        self._scout_positions.observe(usable, self.node_clock(), epoch)

    @staticmethod
    def _following(places):
        """Heard at places far apart over a long time: it may be traveling with you."""
        if len(places) < 3 or places[-1][0] - places[0][0] < FOLLOW_MIN_SECONDS:
            return False
        first = (places[0][1], places[0][2])
        return max(distance_m(first, (p[1], p[2])) for p in places) >= FOLLOW_MIN_METERS

    def _write(self, record):
        try:
            if self._log is None:
                if shutil.disk_usage(self.log_path.parent).free < MIN_FREE_BYTES:
                    self.errors["storage"] = "Storage is almost full: Recon log paused"
                    return
                fd = os.open(str(self.log_path), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
                self._log = os.fdopen(fd, "a", encoding="utf-8")
            self._log.write(json.dumps(record, ensure_ascii=True, allow_nan=False, default=_plain) + "\n")
            self._log.flush()
            if time.monotonic() - self._synced >= wigle.SYNC_SECONDS:
                wigle.fsync(self._log.fileno())
                self._synced = time.monotonic()
            self.counters["logged"] += 1
        except (OSError, ValueError):
            self.counters["log_errors"] += 1
            self.errors["storage"] = "Recon log write failed"

    def _make_room(self):
        """Drop the tenth of the table least worth keeping: not flagged first, then longest unheard."""
        keys = sorted(self.devices, key=lambda k: (bool(self.devices[k]["category"]), self.devices[k]["last_seen"]))
        for key in keys[:max(1, MAX_DEVICES // 10)]:
            del self.devices[key]

    def device_list(self, show_all=False, sort="threat"):
        with self.lock:
            items = [dict(d) for d in self.devices.values() if show_all or d.get("category")]
        now = self.clock()
        if sort == "signal":
            items.sort(key=lambda d: d.get("rssi") if d.get("rssi") is not None else -999, reverse=True)
        elif sort == "recent":
            items.sort(key=lambda d: d["last_seen"], reverse=True)
        else:
            items.sort(key=lambda d: (now - d["last_seen"] < ACTIVE_SECONDS, d.get("follow", False),
                                      d.get("confidence", 0), recon.PRIORITY.get(d.get("category"), 0),
                                      d.get("rssi") or -999), reverse=True)
        return items

    def device(self, transport, address):
        with self.lock:
            found = self.devices.get((transport, address))
            return dict(found, rssi_history=list(found["rssi_history"])) if found else None

    def summary(self):
        with self.lock:
            devices = list(self.devices.values())
        now = self.clock()
        active = [d for d in devices if now - d["last_seen"] < ACTIVE_SECONDS]
        flagged = [d for d in devices if d.get("category")]
        summary = {"wifi": sum(1 for d in active if d["transport"] == "wifi"),
                "ble": sum(1 for d in active if d["transport"] == "ble"),
                "flagged": sum(1 for d in active if d.get("category")), "flagged_total": len(flagged),
                "strong": sum(1 for d in active if d.get("category") and d.get("confidence", 0) >= recon.STRONG),
                "following": sum(1 for d in devices if d.get("follow")),
                "wifi_total": self.totals["wifi"], "ble_total": self.totals["ble"],
                "radios": len(self.radio_status())}
        scout = self._scout.status()
        if scout is not None:
            summary["scout"] = scout
        return summary


def _plain(value):
    if isinstance(value, (bytes, bytearray)):
        return value.hex()
    if isinstance(value, (set, tuple, deque)):
        return list(value)
    raise TypeError("not serializable")
