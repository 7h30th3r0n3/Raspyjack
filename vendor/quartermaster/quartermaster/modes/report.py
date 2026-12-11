"""A report on one saved wardrive log: what was found, how well it was protected and how the drive went.

The log is read once, row by row. Nothing is kept per row, and for each device only its best signal, so a full
8 MB log costs a few megabytes for a few seconds. The numbers follow the Analyze page of Quartermaster Desktop,
with two choices of its own: a stop of a minute or more is not moving time, and top speed is taken over 5 s
stretches, so a log written once a second still has one.
"""

import calendar
import time

from quartermaster.logbook import wigle
from quartermaster.logbook.tracker import WIFI, distance_m
from quartermaster.radio.wifi import band_of, security_label

SECURITY_ORDER = ("OPEN", "WEP", "WPA", "WPA2", "WPA2/3", "WPA3", "OWE", "EAP")
SECURITY_NAMES = {"OPEN": "Open", "WEP": "WEP", "WPA": "WPA", "WPA2": "WPA2", "WPA2/3": "WPA2/WPA3", "WPA3": "WPA3",
                  "OWE": "Enhanced Open", "EAP": "Enterprise"}
# What each kind of security is worth to the grade, and the grades themselves.
SECURITY_SCORE = {"OPEN": 0, "WEP": 5, "WPA": 25, "WPA2": 70, "WPA2/3": 88, "WPA3": 100, "OWE": 80, "EAP": 100}
WPS_COST, TKIP_COST = 10, 15
GRADES = (("A", 85, "Well protected: modern encryption almost everywhere."),
          ("B", 72, "Mostly sound: WPA2 dominates, with few weak spots."),
          ("C", 58, "Mixed: a real share of networks is open or poorly set up."),
          ("D", 42, "Weak: many networks are open, outdated or leaking WPS."),
          ("F", 0, "Exposed: most of what was heard has little or no protection."))
# The best signal of each network, in steps: (label, lowest dBm in the step).
SIGNAL_STEPS = (("-50 up", -50), ("-60", -60), ("-70", -70), ("-80", -80), ("-90", -90), ("weaker", -999))
BANDS = ("2.4", "5", "6")
TOP_CHANNELS = 3

ROUTE_STEP_M = 8.0      # a move shorter than this, within a minute, is the GPS wandering
GAP_SECONDS = 300.0     # a longer pause is not driving
JUMP_MPS = 70.0         # faster than this between two fixes is a GPS jump
SPEED_SECONDS = 5       # each speed is the average over at least this much driving
PER_KM_FROM_M = 200.0   # found per km and per minute mean nothing on a shorter drive
PER_MINUTE_FROM_S = 30.0
# A log holds 2 rows a device or 8 MB of rows, far below this. More is not a log of this app: stop counting there.
MAX_DEVICES = 120_000
CHECK_ROWS = 2000       # how often a long read asks whether it is still wanted

BAD, WARN, GOOD, INFO = "bad", "warn", "good", "info"


class Cancelled(Exception):
    """The reader of the report went away."""


def _plural(count, one, many=None):
    return one if count == 1 else (many or one + "s")


def _epoch(stamp, days):
    """Seconds since 1970 of "YYYY-MM-DD HH:MM:SS" in UTC, or None. The day is worked out once for each date."""
    day = days.get(stamp[:10])
    if day is None:
        try:
            day = days[stamp[:10]] = calendar.timegm(time.strptime(stamp[:10], "%Y-%m-%d"))
        except ValueError:
            return None
    try:
        return day + int(stamp[11:13]) * 3600 + int(stamp[14:16]) * 60 + int(stamp[17:19])
    except ValueError:
        return None


def _security(auth, known):
    """(label, WPS on, TKIP without CCMP, score) of a capabilities string, worked out once for each."""
    found = known.get(auth)
    if found is None:
        label = security_label({"capabilities": auth or "[ESS]"})
        wps, tkip = "[WPS]" in auth, "TKIP" in auth and "CCMP" not in auth and label not in ("WEP", "WPA")
        score = SECURITY_SCORE[label] - (WPS_COST if wps else 0) - (TKIP_COST if tkip else 0)
        found = known[auth] = (label, wps, tkip, max(0, score))
    return found


def _band(frequency, channel):
    try:
        band = band_of(int(frequency)) if frequency else ""
    except ValueError:
        band = ""
    if not band and channel:
        band = "2.4" if 1 <= channel <= 14 else "5" if 32 <= channel <= 177 else ""
    return band


def grade(score):
    """(letter, verdict) for a score of 0 to 100."""
    for letter, floor, verdict in GRADES:
        if score >= floor:
            return letter, verdict
    return GRADES[-1][0], GRADES[-1][2]


def analyze(path, cancelled=None):
    """Read one WiGLE log and return its report as a dictionary.

    cancelled() is asked every so often; when it says yes the read ends with Cancelled. A file that cannot be
    opened raises OSError. Rows that are damaged are counted in "skipped" and left out. Speeds are those while moving.
    """
    security = dict.fromkeys(SECURITY_ORDER, 0)
    bands, channels = dict.fromkeys(BANDS + ("",), 0), {band: {} for band in BANDS}
    best = {}                       # device -> its best signal, as a number shared by every device
    shared = list(range(-127, 1))
    known, days, minutes = {}, {}, {}
    counts = {"WIFI": 0, "BLE": 0, "BT": 0}
    rows = skipped = wps = tkip = hidden = score = 0
    truncated = False
    started = ended = None
    last = None                     # the last fix the route went through: (epoch, lat, lon)
    distance = moving = 0.0
    speeds, window = [], [0.0, 0]   # window: the distance and seconds driven since the last speed was taken
    for row in wigle.rows(path):
        rows += 1
        if cancelled is not None and not rows % CHECK_ROWS and cancelled():
            raise Cancelled()
        if row is None:
            skipped += 1
            continue
        kind, mac = row[13], row[0]
        rssi = max(-127, min(0, int(row[6])))
        when = _epoch(row[3], days)
        key = mac if kind == WIFI else kind + mac
        heard = best.get(key)
        if heard is None:
            if len(best) >= MAX_DEVICES:
                truncated = True
                continue
            best[key] = shared[rssi + 127]
            counts[kind] += 1
            if when is not None:
                minutes[when // 60] = minutes.get(when // 60, 0) + 1
            if kind == WIFI:
                label, has_wps, has_tkip, worth = _security(row[2], known)
                security[label] += 1
                wps += has_wps
                tkip += has_tkip
                score += worth
                hidden += not row[1]
                try:
                    channel = int(row[4] or 0)
                except ValueError:
                    channel = 0
                band = _band(row[5], channel)
                bands[band] += 1
                if band and channel:
                    channels[band][channel] = channels[band].get(channel, 0) + 1
        elif rssi > heard:
            best[key] = shared[rssi + 127]
        if when is None:
            continue
        if started is None or when < started:
            started = when
        if ended is None or when > ended:
            ended = when
        # The route, from the fixes the rows carry. Rows are in the order they were heard, or close to it.
        if last is not None and when <= last[0]:
            continue
        try:
            lat, lon = float(row[7]), float(row[8])
        except ValueError:
            continue
        if not (-90 <= lat <= 90 and -180 <= lon <= 180) or (abs(lat) < 1e-6 and abs(lon) < 1e-6):
            continue
        if last is None:
            last = (when, lat, lon)
            continue
        gap, step = when - last[0], distance_m(last[1:], (lat, lon))
        if gap > GAP_SECONDS or step / gap > JUMP_MPS:
            last, window = (when, lat, lon), [0.0, 0]
            continue
        if step < ROUTE_STEP_M:
            if gap >= 60:
                last, window = (when, lat, lon), [0.0, 0]     # standing still: no distance, and no moving time
            continue
        distance += step
        moving += gap
        # A speed is taken over a few seconds of driving, as one second of GPS steps jitters too much to trust.
        window[0] += step
        window[1] += gap
        if window[1] >= SPEED_SECONDS:
            speeds.append(window[0] / window[1])
            window = [0.0, 0]
        last = (when, lat, lon)
    wifi, bluetooth = counts["WIFI"], counts["BLE"] + counts["BT"]
    signal = [0] * len(SIGNAL_STEPS)
    for key, rssi in best.items():
        if len(key) == 17:              # a Wi-Fi key is the bare MAC
            for index, (_, floor) in enumerate(SIGNAL_STEPS):
                if rssi >= floor:
                    signal[index] += 1
                    break
    speeds.sort()
    duration = (ended - started) if started is not None else 0
    found = wifi + bluetooth
    busiest = max(minutes.items(), key=lambda item: (item[1], -item[0])) if minutes else None
    total = round(score / wifi) if wifi else None
    return {
        "rows": rows - skipped, "skipped": skipped, "truncated": truncated,
        "wifi": wifi, "bluetooth": bluetooth, "ble": counts["BLE"], "classic": counts["BT"], "found": found,
        "security": security, "wps": wps, "tkip": tkip, "hidden": hidden,
        "open": security["OPEN"], "weak": security["WEP"] + security["WPA"],
        "modern": security["WPA3"] + security["WPA2/3"] + security["OWE"],
        "bands": bands,
        "channels": {band: sorted(seen.items(), key=lambda item: (-item[1], item[0]))[:TOP_CHANNELS]
                     for band, seen in channels.items()},
        "signal": signal,
        "started": started, "ended": ended, "duration": duration,
        "distance_m": distance, "moving_s": moving,
        "avg_kmh": distance / moving * 3.6 if moving else 0.0,
        "top_kmh": speeds[int(0.98 * (len(speeds) - 1))] * 3.6 if speeds else 0.0,
        "per_km": found / (distance / 1000.0) if distance >= PER_KM_FROM_M else None,
        "per_minute": found / (duration / 60.0) if duration >= PER_MINUTE_FROM_S else None,
        "busiest": (busiest[0] * 60, busiest[1]) if busiest and busiest[1] > 1 else None,
        "score": total, "grade": grade(total) if total is not None else None,
    }


def _count(number):
    """A count as every page of the report writes it: 1,500."""
    return "{:,}".format(number)


def findings(report):
    """Plain sentences about the drive, most important first: [(level, sentence)]."""
    out, wifi = [], report["wifi"]
    if wifi:
        weak, without = report["weak"], report["open"]
        if weak:
            out.append((BAD, "%s %s still %s WEP or first-generation WPA, which can be broken." % (
                _count(weak), _plural(weak, "network"), _plural(weak, "uses", "use"))))
        if without:
            out.append((WARN, "%s of %s %s (%d%%) %s no password." % (
                _count(without), _count(wifi), _plural(wifi, "network"), round(100.0 * without / wifi),
                _plural(without, "has", "have"))))
        if report["wps"]:
            out.append((WARN, "%s %s %s WPS, which is often left open to PIN guessing." % (
                _count(report["wps"]), _plural(report["wps"], "network"),
                _plural(report["wps"], "advertises", "advertise"))))
        if report["tkip"]:
            out.append((WARN, "%s %s still %s only the old TKIP cipher." % (
                _count(report["tkip"]), _plural(report["tkip"], "network"),
                _plural(report["tkip"], "offers", "offer"))))
        out.append((GOOD, "%d%% of networks offer WPA3 or Enhanced Open." % round(100.0 * report["modern"] / wifi)))
        if report["hidden"]:
            out.append((INFO, "%s hidden %s (no name broadcast)." % (
                _count(report["hidden"]), _plural(report["hidden"], "network"))))
        six = report["bands"]["6"]
        if six:
            out.append((INFO, "%s %s on 6 GHz (Wi-Fi 6E or 7)." % (_count(six), _plural(six, "network"))))
    busiest = report["busiest"]
    if busiest:
        out.append((INFO, "Busiest minute: %s new devices at %s." % (
            _count(busiest[1]), time.strftime("%H:%M", time.localtime(busiest[0])))))
    if report["truncated"]:
        out.append((WARN, "This file holds more devices than a log can. The rest was left out."))
    return out
