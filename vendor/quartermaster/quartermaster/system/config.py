"""Settings: defaults, the on-disk file, and the list the Settings screen shows."""

import json
import os
from pathlib import Path
import re

PATH = Path(os.environ.get("QUARTERMASTER_CONFIG", str(Path.home() / ".config" / "quartermaster" / "config.json")))
ON_OFF = [(True, "On"), (False, "Off")]
# The countries a Quartermaster Node knows. The country sets the Wi-Fi channels the nodes may use.
COUNTRIES = [("US", "United States"), ("CA", "Canada"), ("GB", "United Kingdom"), ("DE", "Germany"),
             ("FR", "France"), ("AU", "Australia"), ("JP", "Japan"), ("AT", "Austria"), ("BE", "Belgium"),
             ("BR", "Brazil"), ("BG", "Bulgaria"), ("CN", "China"), ("HR", "Croatia"), ("CY", "Cyprus"),
             ("CZ", "Czechia"), ("DK", "Denmark"), ("EE", "Estonia"), ("FI", "Finland"), ("GR", "Greece"),
             ("HK", "Hong Kong"), ("HU", "Hungary"), ("IS", "Iceland"), ("IN", "India"), ("IE", "Ireland"),
             ("IT", "Italy"), ("LV", "Latvia"), ("LI", "Liechtenstein"), ("LT", "Lithuania"), ("LU", "Luxembourg"),
             ("MT", "Malta"), ("MX", "Mexico"), ("NL", "Netherlands"), ("NZ", "New Zealand"), ("NO", "Norway"),
             ("PL", "Poland"), ("PT", "Portugal"), ("RO", "Romania"), ("SK", "Slovakia"), ("SI", "Slovenia"),
             ("KR", "South Korea"), ("ES", "Spain"), ("SE", "Sweden"), ("CH", "Switzerland"), ("TW", "Taiwan"),
             ("01", "Anywhere else")]

# (section, [(key, label, choices, help)]). choices is None for a setting that opens its own screen.
SECTIONS = [
    ("SCANNING", [
        ("wifi_adapters", "Wi-Fi adapters", [("all", "All"), ("external", "USB only"), ("internal", "Built-in only")],
         "Which radios scan. All uses every adapter at once."),
        ("wifi_bands", "Wi-Fi bands kept", [("all", "All"), ("2.4", "2.4 GHz"), ("5", "5 GHz"), ("6", "6 GHz"),
                                            ("5+6", "5 + 6 GHz")], "Networks on other bands are left out."),
        ("wifi_pause", "Pause between sweeps", [(0.0, "None"), (1.0, "1 s"), (3.0, "3 s"), (10.0, "10 s")],
         "None is fastest. A pause saves battery."),
        ("power_guard", "Power guard", ON_OFF,
         "Starts USB radios one by one and eases extra adapters when USB power runs short, so the GPS keeps going."),
        ("hub_power", "USB hub power", [(False, "Auto"), (True, "Hub has power")],
         "Pick Hub has power if your USB hub has its own power supply plugged in, even if it says it does not."),
        ("min_rssi", "Weakest signal kept", [(-100, "Everything"), (-90, "-90 dBm"), (-85, "-85 dBm"),
                                             (-80, "-80 dBm"), (-70, "-70 dBm")],
         "Ignore sightings weaker than this."),
        ("ble", "Bluetooth scan", ON_OFF, "Log Bluetooth LE and classic devices."),
        ("ble_source", "Bluetooth radio", [("auto", "Auto"), ("external", "USB only"),
                                           ("internal", "Built-in only")],
         "Auto keeps the current BlueZ choice. USB and built-in filter that radio; nodes scan independently."),
        ("ble_random", "Random BLE addresses", [(True, "Log"), (False, "Skip")],
         "Phones rotate random addresses. Skip keeps logs smaller."),
        ("ble_interval", "Bluetooth check", [(0.5, "0.5 s"), (1.0, "1 s"), (2.0, "2 s"), (5.0, "5 s")],
         "How often Bluetooth results are read."),
        ("adsb", "Aircraft (ADS-B)", [("auto", "Auto"), (True, "On"), (False, "Off")],
         "Logs aircraft with the selected receiver. Auto listens when it is plugged in. Sent to WDGWars and Wardrift "
         "only."),
        ("adsb_source", "Aircraft source", [("auto", "Default (RTL / system)"), ("hackrf", "HackRF (experimental)")],
         "Default keeps RTL-SDR and existing system feeds. HackRF uses USB HRF mode at 2.4 MS/s; extra CPU and USB load."),
        ("adsb_hackrf_serial", "HackRF receiver", [("", "Only connected HackRF")],
         "Choose the receiver for aircraft. With more than one HackRF, select its serial. No RF amplifier or antenna power."),
        ("lora", "LoRa mesh", [("auto", "Auto"), (True, "On"), (False, "Off")],
         "Logs Meshtastic and MeshCore nodes with a LoRa cap or USB stick, for WDGWars and Wardrift. Auto listens "
         "when one is plugged in."),
        ("country", "Country", COUNTRIES, "Where you are. Nodes use the Wi-Fi channels and LoRa the band allowed "
         "here."),
        ("usb_warn_ma", "USB load warning", [(1000, "1,000 mA"), (1500, "1,500 mA")],
         "Warn above this estimated USB load. Port capacity and Power guard protections stay the same."),
        ("radio_assignments", "Radio assignments", None,
         "Wardrive and Recon: choose a radio, then its bands or Bluetooth role. Auto keeps the existing behavior."),
    ]),
    ("DEEP SCAN", [
        ("deep_scan", "USB monitor mode", [(False, "Off"), (True, "On"), ("debug", "Debug all USB")],
         "Off: normal scans. On: saved monitor settings. Debug: each USB sweeps all bands; more CPU/power."),
        ("deep_scan_plan", "Listen pattern", [("balanced", "Balanced"), ("flock", "Flock first")],
         "Auto/Off: Balanced adds busy 5 GHz channels; Flock first favors 1, 6 and 11. All USB covers every enabled channel."),
        ("deep_scan_all", "All adapters listen", [("auto", "Auto"), (False, "Off"), ("usb", "All USB")],
         "With USB monitor mode On, All USB listens with capable USB radios. Auto keeps normal scans too."),
        ("deep_scan_adapter", "Monitor adapter", [("auto", "Auto")],
         "Leave Auto for All USB, including one USB radio. A manual choice requires other radios to keep normal band coverage."),
        ("direct_scan", "Direct scans", [(False, "Off"), (True, "On")],
         "USB adapters scan through Quartermaster's radio helper instead of NetworkManager: fresher results."),
        ("radio_tuning", "Radio tuning", [(False, "Off"), (True, "During a wardrive")],
         "Power save off and full legal transmit power on USB adapters, put back after. The country is never "
         "changed."),
    ]),
    ("LOGGING", [
        ("log_rows", "Rows per device", [("extremes", "Closest + furthest"), ("track", "Full track")],
         "Closest + furthest keeps two rows per device in a log. Full track adds rows as you move."),
        ("rssi_step", "Log when signal changes", [(2, "2 dB"), (4, "4 dB"), (6, "6 dB"), (10, "10 dB")],
         "Full track only. A stronger or weaker sighting by this much adds a row."),
        ("relog_meters", "Log again after moving", [(10, "10 m"), (25, "25 m"), (50, "50 m"), (100, "100 m")],
         "Full track only. Extra rows as you move help WiGLE place the device."),
        ("relog_seconds", "Shortest time between rows", [(5, "5 s"), (10, "10 s"), (30, "30 s"), (60, "60 s")],
         "Full track only. Per device. Lower means bigger logs."),
        ("log_hidden", "Hidden networks", [(True, "Log"), (False, "Skip")], "Networks that do not send a name."),
        ("ignore", "Ignored networks", None, "Names or addresses that are never written to a log."),
    ]),
    ("GPS", [
        ("top_board", "Top board", [("standard", "Standard"), ("babelfin", "BabelFin"),
                                     ("cardconverter-v2", "CardConverter V2"), ("palpack", "PALPack")],
         "Next launch. PALPack uses a USB scanner and GPIO GPS. Other adapters use Adapter module. Power off to fit."),
        ("top_board_status", "Top board status", None,
         "Active board, GPIO route and manual 5 V power. Adapter power starts off each launch."),
        ("top_module", "Adapter module", [("none", "None"), ("c5-node", "C5 Node")],
         "Next launch. Verified C5 UART with Quartermaster Node firmware at 921600 baud. Not Marauder or Stamp pins."),
        ("gps_source", "GPS source", [("auto", "Auto"), ("gpsd", "gpsd"), ("/dev/ttyUSB0", "USB (ttyUSB0)"),
                                      ("/dev/ttyACM0", "USB (ttyACM0)"), ("/dev/ttyS0", "Cap / Grove"),
                                      ("off", "Off")], "Auto finds a USB, Cap LoRa or Grove GPS by itself."),
        ("gps_max_hdop", "GPS accuracy needed", [(0, "Any fix"), (10, "Fair"), (5, "Good"), (2, "Best")],
         "Rows wait until the fix is at least this good."),
        ("gps_power", "Cap and Grove power", [(True, "When needed"), (False, "Leave off")],
         "Switches on 5 V for a GPS on the Cap or the Grove port."),
        ("top_port", "Top port TX/RX", [("gps", "GPS"), ("node", "Stamp C5 node")],
         "Stamp C5 node: a Stamp C5 on 5V, GND, TX and RX of the top port joins My nodes. No Cap or Grove GPS then."),
        ("top_usb", "Top port USB", [(False, "Off"), (True, "On")],
         "On: D+ and D- of the top port are a USB port, for a USB board there. A LoRa cap uses them first."),
    ]),
    ("UPLOADS", [
        ("home_wifi", "Home Wi-Fi", None, "Joins a network with the built-in Wi-Fi so logs can upload."),
        ("system_clock", "System clock", None,
         "Check the device date against GPS and enable network time for secure uploads."),
        ("auto_upload", "Send logs", [(True, "Automatic"), (False, "Only when asked")],
         "Automatic sends finished logs whenever the Cardputer is online."),
    ]),
    ("DRIVE ALERTS", [
        ("drive_alerts", "Alerts while wardriving", ON_OFF,
         "Warns you about the devices you pick while you wardrive, from what the scan already hears."),
        ("drive_alert_types", "Alert me about", None, "Which kinds of device alert, and the tone of each."),
        ("my_sounds", "My alert sounds", None, "Your own MP3 or WAV sounds, to pick as tones in Alert me about."),
        ("drive_alert_tones", "Alert tones", ON_OFF, "Off shows alerts on screen without a sound."),
        ("drive_alert_volume", "Tone volume", [("high", "Loud"), ("kinda", "Kinda loud"), ("medium", "Medium"),
                                               ("low", "Quiet"), ("off", "Silent")],
         "Sets alert volume for previews, wardriving and Recon. Speaker volume also matters."),
        ("alert_place", "Alert position", [("bottom", "Bottom"), ("top", "Top")],
         "Where alert banners show, in wardrive alerts and in Recon. Del hides one, Q is quiet for 10 min."),
        ("drive_alert_min", "Alert from", [("medium", "Medium evidence"), ("high", "Strong only"),
                                           ("low", "Weak hints")],
         "Evidence needed before a wardrive alert. Weaker finds are still saved."),
        ("drive_alert_again", "Alert again (moving devices)", [(900, "After 15 min"), (3600, "After 1 h"),
                                                               (0, "Once per drive")],
         "When a body camera or other moving device may alert again after it has gone. Fixed cameras alert once "
         "per drive."),
        ("drive_alert_floor", "Only when signal is above", [(-100, "Any"), (-85, "-85 dBm"), (-75, "-75 dBm")],
         "Weaker finds are saved but do not alert."),
        ("drive_watch", "My alerts", None, "Wi-Fi names or addresses that always alert, such as veh* for patrol "
         "cars."),
        ("drive_alert_skip", "No alerts for", None, "Devices you silenced from an alert, such as your own glasses. "
         "They are still logged."),
    ]),
    ("SYSTEM ALERTS", [
        ("storage_alert_sounds", "Storage sounds", ON_OFF,
         "Play a sound when storage is low or a log cannot be written."),
        ("gps_alert_sounds", "GPS fix sounds", [(False, "Off"), (True, "On")],
         "Play a sound when the GPS loses or regains its fix."),
    ]),
    ("RECON", [
        ("recon_display_min", "Show devices from", [("low", "Weak hints"), ("medium", "Medium evidence"),
                                                    ("high", "Strong only")], "Weakest evidence listed in Recon."),
        ("recon_alert_min", "Alert from", [("medium", "Medium evidence"), ("high", "Strong only"),
                                           ("low", "Weak hints")], "Evidence needed before Recon alerts you."),
        ("recon_sound", "Alert sound", ON_OFF, "Recon plays the tone each kind has in Drive Alerts > Alert me about, "
         "at the Tone volume."),
        ("recon_categories", "Watch list", None, "Kinds of devices Recon looks for."),
        ("fox_volume", "Fox hunt sound", [("medium", "Medium"), ("high", "Loud"), ("low", "Quiet"), ("off", "Off")],
         "How loud a fox hunt beeps. Faster and higher as you get closer."),
    ]),
    ("SCREEN", [
        ("theme", "Theme", [("dark", "Dark"), ("light", "Light"), ("bwm", "BWM"), ("wdgwars", "WDGWars")],
         "The colors of every screen. Dark is the classic black and gold."),
        ("live_list", "Live list shows", [("all", "Wi-Fi + BLE"), ("wifi", "Wi-Fi"), ("ble", "Bluetooth")],
         "What scrolls on the wardrive screen."),
        ("auto_start", "Start wardrive on launch", [(False, "No"), (True, "Yes")],
         "Skip the menu and start scanning."),
        ("splash", "Boot animation", ON_OFF, "Show the ship at launch."),
    ]),
    ("WAVESHARE DIY", [
        ("hat_rotation", "Display rotation", [(0, "0 degrees"), (90, "90 degrees"),
                                             (180, "180 degrees"), (270, "270 degrees")],
         "Clockwise from the normal view. The HAT joystick follows the picture; USB keyboard arrows stay the same."),
        ("pi_hat", "Expansion board", [("none", "None"), ("hg", "HG HAT (Zero 2 W)")],
         "Applies next launch. HG battery status needs I2C setup. GPS and Wi-Fi use USB HUB mode."),
        ("hg_status", "HG board status", None,
         "Battery, USB mode and RTC status. Reads the board without changing USB mode or scheduling a power cut."),
    ]),
    ("KEYS AND ABOUT", [
        ("diagnostics", "Diagnostics", None, "Drive performance and a support report without keys, network names or locations."),
        ("check_updates", "Check for updates", None, "Asks the AppStore and GitHub for a newer version. Nothing "
         "is downloaded."),
        ("keys", "Keys", None, "Your upload keys. They send your logs. The WiGLE and WDGWars keys also read your "
         "stats."),
        ("about", "About", None, "The version, who made Quartermaster, its license, the thanks and the tips."),
    ]),
]
NODE_SETTINGS = [
    ("biscuit_name", "Name on the Biscuit", [("pager", "Pager"), ("quartermaster", "Pager QUARTERMASTER")],
     "What a Biscuit node reports as. Pager is the tested name. The other adds QUARTERMASTER after it."),
]
SCOUT_SCAN_SETTING = (
    "scout_scan_band", "Scout scan bands", [("5", "5 GHz"), ("2.4", "2.4 GHz"), ("all", "Both")],
    "Scout preference only. Requires a verified scanning link; USB radios and GPS keep their settings.")
SETTINGS = [item for _, items in SECTIONS for item in items] + NODE_SETTINGS + [SCOUT_SCAN_SETTING]
DEFAULTS = {key: choices[0][0] for key, _, choices, _ in SETTINGS if choices}
DEFAULTS.update(min_rssi=-100, rssi_step=4, relog_meters=25, relog_seconds=30, ble_interval=1.0,
                drive_alert_volume="medium", lora_listen="all", lora_source="auto", lora_tx=False, lora_tx_dbm=17, sdr_ppm=0,
                listen_hz=0, listen_mode="wfm", listen_band="", listen_step=0, listen_squelch=0, listen_gain=-1,
                listen_volume="medium", listen_told=False)
# What Listen may be set to. The same lists as in quartermaster.sdr.listen, which is a layer above this one.
LISTEN_HZ = (24_000_000, 1_766_000_000)
LISTEN_MODES = ("am", "nfm", "wfm")
LISTEN_STEPS = (0, 5000, 8333, 12500, 25000, 100000, 200000, 1000000)
LISTEN_GAINS = (-1, 0, 77, 144, 197, 254, 297, 338, 372, 402, 445, 496)
LISTEN_VOLUMES = ("low", "medium", "high")
LISTS = ("ignore", "recon_categories", "nodes", "drive_alert_types", "drive_alert_mute", "drive_watch",
         "drive_alert_skip")
MAX_IGNORED = 64
# 2 from 1.4.19, when Oo la la took over from Wolf whistle as the adult device tone.
SOUNDS_VERSION = 2
# Kinds added since a settings file was saved are switched on in it once: 1 is the KARR car alarm.
TYPES_VERSION = 1
NEW_TYPES = {1: ("karr",)}
MAX_WATCH, WATCH_LENGTH = 8, 32
MAX_SKIP, SKIP_LENGTH = 32, 64
MAX_NODES = 8
MAX_WIRELESS = 17
MAX_TOTAL = 20
NODE_NAME_MAX = 16
_MAC = re.compile(r"(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}")
_NODE_ID = re.compile(r"[0-9a-f]{12}")
_LED = re.compile(r"none|(gpio|ws2812),([0-9]|[1-3][0-9]|4[0-8])(,[01])?")
_KEY = re.compile(r"[0-9a-f]{32}")
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_IFACE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,14}")
HELPER_SETTINGS = ("deep_scan", "direct_scan", "radio_tuning")


def is_mac(text):
    return bool(_MAC.fullmatch(str(text).strip()))


def ignoring(items):
    """The addresses and the names on an ignore list, which are shown but never logged."""
    items = [str(item).strip() for item in items if str(item).strip()]
    macs = {item.upper().replace("-", ":") for item in items if is_mac(item)}
    return macs, {item for item in items if not is_mac(item)}


def default_lists():
    from quartermaster.alerts.drive_watch import DEFAULT_TYPES
    from quartermaster.alerts.recon import CATEGORIES, OFF_BY_DEFAULT
    return {"ignore": [], "recon_categories": [c for c in CATEGORIES if c not in OFF_BY_DEFAULT], "nodes": [],
            "drive_alert_types": list(DEFAULT_TYPES), "drive_alert_mute": [], "drive_watch": [], "drive_alert_skip": []}


def renamed(kinds, fold=True):
    """A saved list of kinds of device, with the kinds of earlier versions under their SquachWatch names. A kind that
    became part of another turns that one on, unless fold is False."""
    from quartermaster.alerts.drive_watch import FOLDED, RENAMED
    out = set()
    for kind in kinds:
        if not isinstance(kind, str):
            continue
        if kind in FOLDED:
            if fold:
                out.add(FOLDED[kind])
        else:
            out.update(RENAMED.get(kind, (kind,)))
    return out


def default_sounds():
    from quartermaster.alerts.drive_watch import DEFAULT_TONES
    return dict(DEFAULT_TONES)


def cluster_key(value):
    """The key of the hub and its wireless nodes, or None when it is not one."""
    value = value.strip().lower() if isinstance(value, str) else ""
    return value if _KEY.fullmatch(value) and value.strip("0") else None


def node_entries(items):
    """The nodes of a settings file that make sense: {"id", "name", "ble"} and an optional "led", each id once.

    A node on USB may be the hub ("hub": True), only one; a node heard through the hub has "wireless": True. The node
    that was the hub last, and keeps the list of the wireless nodes, has "last_hub": True."""
    nodes, seen, hub, last = [], set(), False, False
    for item in items if isinstance(items, list) else ():
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            continue
        node_id = item["id"].strip().lower()
        if not _NODE_ID.fullmatch(node_id) or node_id in seen:
            continue
        name = item.get("name")
        entry = {"id": node_id, "name": " ".join(name.split())[:NODE_NAME_MAX] if isinstance(name, str) else "",
                 "ble": item.get("ble") is True}
        if item.get("wifi_band") in ("2.4", "5"):
            entry["wifi_band"] = item["wifi_band"]
        if isinstance(item.get("led"), str) and _LED.fullmatch(item["led"]):
            entry["led"] = item["led"]
        wireless = item.get("wireless") is True
        if not wireless and item.get("board") == "scout-c5":
            # Remember the saved hardware label, never a live connection or capabilities.
            entry["board"] = "scout-c5"
        if len(nodes) >= MAX_TOTAL or sum(1 for other in nodes if other.get("wireless", False) == wireless) >= \
                (MAX_WIRELESS if wireless else MAX_NODES):
            continue
        if wireless:
            entry["wireless"] = True
        else:
            if item.get("hub") is True and not hub:
                entry["hub"] = hub = True
            if item.get("last_hub") is True and not last:
                entry["last_hub"] = last = True
        nodes.append(entry)
        seen.add(node_id)
    if hub:
        for entry in nodes:
            entry.pop("last_hub", None)
            if entry.get("hub"):
                entry["last_hub"] = True
    return nodes


def _read(path):
    """The settings in a file, None when there is no file and False when it cannot be read."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return False
    return data if isinstance(data, dict) else False


def _backup(path):
    return path.with_name(path.name + ".bak")


def load(path=PATH):
    """The settings. For a damaged file, those of the backup or the defaults, and "config_restored" says which."""
    cfg = dict(DEFAULTS, country_set=False, adsb_set=False, drive_alert_sounds=default_sounds(), jcmk_core="",
               radio_assignments={})
    cfg.update(default_lists())
    path = Path(path)
    data = _read(path)
    if data is False:
        data = _read(_backup(path))
        cfg["config_restored"] = "backup" if data else "defaults"
    if not data:
        return cfg
    from quartermaster.system.radio_choices import entries
    cfg["radio_assignments"] = entries(data.get("radio_assignments"))
    for key, _, choices, _ in SETTINGS:
        if choices and key in data and any(data[key] == v and type(data[key]) is type(v) for v, _ in choices):
            cfg[key] = data[key]
    if data.get("lora_listen") in ("all", "longfast", "longturbo", "meshcore"):
        cfg["lora_listen"] = data["lora_listen"]
    if data.get("lora_source") in ("auto", "cap", "usb"):
        cfg["lora_source"] = data["lora_source"]
    serial = data.get("adsb_hackrf_serial")
    if isinstance(serial, str) and re.fullmatch(r"[0-9a-fA-F]{32}", serial):
        cfg["adsb_hackrf_serial"] = serial.lower()
    # Sending on LoRa is off unless the file says a plain true, and the power is one of the three offered.
    cfg["lora_tx"] = data.get("lora_tx") is True
    if data.get("lora_tx_dbm") in (10, 17, 22) and type(data["lora_tx_dbm"]) is int:
        cfg["lora_tx_dbm"] = data["lora_tx_dbm"]
    # The clock correction of the RTL-SDR stick is a whole number of ppm no working stick is further off than.
    if type(data.get("sdr_ppm")) is int and -200 <= data["sdr_ppm"] <= 200:
        cfg["sdr_ppm"] = data["sdr_ppm"]
    # Where Listen was left: a frequency a stick can tune, and settings from the lists Listen offers.
    hz = data.get("listen_hz")
    if type(hz) is int and (hz == 0 or LISTEN_HZ[0] <= hz <= LISTEN_HZ[1]):
        cfg["listen_hz"] = hz
    for key, allowed in (("listen_mode", LISTEN_MODES), ("listen_step", LISTEN_STEPS), ("listen_gain", LISTEN_GAINS),
                         ("listen_volume", LISTEN_VOLUMES), ("listen_squelch", tuple(range(10)))):
        if key in data and any(data[key] == value and type(data[key]) is type(value) for value in allowed):
            cfg[key] = data[key]
    if isinstance(data.get("listen_band"), str) and re.fullmatch(r"[a-z0-9]{0,8}", data["listen_band"]):
        cfg["listen_band"] = data["listen_band"]
    cfg["listen_told"] = data.get("listen_told") is True
    adapter = data.get("deep_scan_adapter")
    if isinstance(adapter, str) and _IFACE.fullmatch(adapter):
        cfg["deep_scan_adapter"] = adapter
    if "alert_place" not in data and cfg["drive_alert_volume"] == "high":
        cfg["drive_alert_volume"] = "medium"
    ignore = data.get("ignore")
    if isinstance(ignore, list):
        cfg["ignore"] = [str(item)[:64] for item in ignore if isinstance(item, str) and item.strip()][:MAX_IGNORED]
    from quartermaster.alerts.drive_watch import TYPES
    from quartermaster.alerts.recon import CATEGORIES
    from quartermaster.alerts.tones import MY, MY_NAME, ORDER

    def a_tone(tone):
        # One of your own sounds is kept by name, even while its file is missing: it plays again once it is back.
        return tone in ORDER or (isinstance(tone, str) and tone.startswith(MY) and
                                 bool(MY_NAME.fullmatch(tone[len(MY):])))

    categories = data.get("recon_categories")
    if isinstance(categories, list):
        categories = renamed(categories)
        cfg["recon_categories"] = [c for c in CATEGORIES if c in categories]
    for key in ("drive_alert_types", "drive_alert_mute"):
        if isinstance(data.get(key), list):
            chosen = renamed(data[key], fold=key == "drive_alert_types")
            cfg[key] = [t for t in TYPES if t in chosen]
    seen = data.get("types_version")
    seen = seen if isinstance(seen, int) and not isinstance(seen, bool) else 0
    for version, kinds in NEW_TYPES.items():
        if seen < version:
            for key, order in (("drive_alert_types", TYPES), ("recon_categories", CATEGORIES)):
                if isinstance(data.get(key), list):
                    cfg[key] = [k for k in order if k in cfg[key] or k in kinds]
    watch = data.get("drive_watch")
    if isinstance(watch, list):
        cfg["drive_watch"] = list(dict.fromkeys(item.strip()[:WATCH_LENGTH] for item in watch
                                                if isinstance(item, str) and item.strip()))[:MAX_WATCH]
    skip = data.get("drive_alert_skip")
    if isinstance(skip, list):
        cfg["drive_alert_skip"] = list(dict.fromkeys(item.strip()[:SKIP_LENGTH] for item in skip
                                                     if isinstance(item, str) and item.strip()))[-MAX_SKIP:]
    sounds = data.get("drive_alert_sounds")
    if isinstance(sounds, dict):
        from quartermaster.alerts.drive_watch import RENAMED
        for old, new in RENAMED.items():
            if a_tone(sounds.get(old)):
                for key in new:
                    sounds.setdefault(key, sounds[old])
        cfg["drive_alert_sounds"].update((k, v) for k, v in sounds.items() if k in TYPES and a_tone(v))
        version = data.get("sounds_version")
        if (not isinstance(version, int) or version < 2) and sounds.get("adult") == "whistle":
            cfg["drive_alert_sounds"]["adult"] = default_sounds()["adult"]
    cfg["country_set"] = data.get("country_set") is True and "country" in data
    cfg["adsb_set"] = data.get("adsb_set") is True
    if cfg["adsb"] is False and not cfg["adsb_set"]:
        cfg["adsb"] = "auto"
    cfg["nodes"] = node_entries(data.get("nodes"))
    if isinstance(data.get("wardrift_reporter"), str) and _UUID.fullmatch(data["wardrift_reporter"]):
        cfg["wardrift_reporter"] = data["wardrift_reporter"]
    sequence = data.get("wardrift_sequence")
    if isinstance(sequence, int) and not isinstance(sequence, bool) and 0 <= sequence < 2 ** 53:
        cfg["wardrift_sequence"] = sequence
    if cluster_key(data.get("cluster_key")):
        cfg["cluster_key"] = cluster_key(data["cluster_key"])
    from quartermaster.nodes.jcmk import core_address
    cfg["jcmk_core"] = core_address(data.get("jcmk_core"))
    return cfg


def _write(path, text):
    tmp = path.with_name("." + path.name)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.fchmod(fd, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as out:
        out.write(text)
        out.flush()
        os.fsync(out.fileno())
    os.replace(tmp, path)


def save(cfg, path=PATH):
    """Write the settings, keeping the last good file as config.json.bak and a damaged one as config.json.bad."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    keys = list(DEFAULTS) + list(LISTS) + ["drive_alert_sounds", "cluster_key", "country_set", "adsb_set",
                                           "wardrift_reporter", "wardrift_sequence", "jcmk_core", "radio_assignments"]
    old = _read(path)
    if old:
        _write(_backup(path), json.dumps(old, indent=1) + "\n")
    elif old is False:
        os.replace(path, path.with_name(path.name + ".bad"))
    saved = dict({k: cfg[k] for k in keys if k in cfg}, sounds_version=SOUNDS_VERSION,
                 types_version=TYPES_VERSION)
    _write(path, json.dumps(saved, indent=1) + "\n")


def shown(key, value):
    for name, _, choices, _ in SETTINGS:
        if name == key and choices:
            return next((text for v, text in choices if v == value), str(value))
    return str(value)
