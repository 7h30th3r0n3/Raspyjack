#!/usr/bin/env python3
"""
RaspyJack Payload -- C5+ Dual-Band Recon (2.4 GHz + 5 GHz)
==========================================================
Clean-room MIT payload for ESP32-C5 companion hardware speaking the
CC0 C5+ v1.0 compact TSV serial protocol (e.g. Scout Cap v1.0 over
USB-CDC or SYNC-2W v4 /run/ttySCOUT0).

Exports WiGLE v1.4 CSV sessions directly to:
  /root/Raspyjack/loot/wardriving/sessions/c5_<YYYYMMDD_HHMMSS>_wigle.csv
so the RaspyJack WebUI (wardriving.html / /api/wardriving/sessions) can
render discovered 2.4 GHz and 5 GHz networks without extra conversion.

Controls:
  OK         Trigger immediate scan / toggle auto-scan
  KEY1       Cycle band filter (ALL -> 2G -> 5G)
  KEY2       Export / flush WiGLE CSV now
  UP/DOWN    Scroll discovered AP list
  KEY3       Stop companion (C5+STOP + C5+QUIET), save CSV, and exit

Safety:
  - Pure passive Wi-Fi scanning via C5+ v1.0 TSV (0-TX).
  - Never drives BCM23 or alters expansion power-rail sysfs controls.
  - Refuses /dev/ttyRFU0 (31-byte VPU FIFO cannot carry scan streams).
"""

from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass
from datetime import datetime, timezone
import math
import os
import signal
import sys
import time
from typing import Dict, Iterable, List, Optional, Tuple

sys.path.append(os.path.abspath(os.path.join(__file__, "..", "..", "..")))

from payloads._c5p_client import (
    C5PAccessPoint,
    C5PBusyError,
    C5PError,
    C5PIdent,
    VALID_SCAN_BANDS,
    enc_to_wigle_auth,
    open_c5p_session,
)
from payloads._gps_helper import get_gps_data, start_gps

try:
    import RPi.GPIO as GPIO
except ImportError:
    GPIO = None

try:
    import LCD_1in44
    import LCD_Config  # noqa: F401
except ImportError:
    LCD_1in44 = None
    LCD_Config = None

try:
    from PIL import Image
except ImportError:
    Image = None

try:
    from payloads._display_helper import ScaledDraw, scaled_font
except ImportError:
    ScaledDraw = None
    scaled_font = None

try:
    from payloads._input_helper import get_button
except ImportError:
    get_button = None


PINS = {
    "UP": 6,
    "DOWN": 19,
    "LEFT": 5,
    "RIGHT": 26,
    "OK": 13,
    "KEY1": 21,
    "KEY2": 20,
    "KEY3": 16,
}

LOOT_DIR = "/root/Raspyjack/loot/wardriving"
SESSION_DIR = os.path.join(LOOT_DIR, "sessions")
BAND_CYCLE = ("ALL", "2G", "5G")
WIGLE_PREAMBLE = (
    "WigleWifi-1.4,appRelease=RaspyJack-C5P,model=ScoutCap,"
    "release=1.0,device=RaspyJack,display=LCD,board=RaspberryPi,brand=PINGEQUA"
)
WIGLE_COLUMNS = (
    "MAC",
    "SSID",
    "AuthMode",
    "FirstSeen",
    "Channel",
    "RSSI",
    "CurrentLatitude",
    "CurrentLongitude",
    "AltitudeMeters",
    "AccuracyMeters",
    "Type",
)
MAX_RECORDS = 4096
SCAN_INTERVAL_S = 4.0


@dataclass
class GpsFix:
    lat: float
    lon: float
    alt: float = 0.0
    accuracy: float = 10.0
    sats: int = 0
    mode: int = 2


@dataclass
class ObservedAP:
    bssid: str
    ssid: str
    channel: int
    rssi: int
    enc: str
    band: str
    first_seen: str
    last_seen: str
    seen_count: int = 1
    gps: Optional[GpsFix] = None


def format_wigle_time(now: Optional[datetime] = None) -> str:
    dt = now if now is not None else datetime.now(timezone.utc)
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc)
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def make_session_csv_path(
    session_dir: str = SESSION_DIR,
    now: Optional[datetime] = None,
) -> str:
    dt = now if now is not None else datetime.now(timezone.utc)
    ts = dt.strftime("%Y%m%d_%H%M%S")
    return os.path.join(session_dir, f"c5_{ts}_wigle.csv")


def sanitize_csv_ssid(ssid: str) -> str:
    """Strip CR/LF/NUL control characters so CSV rows remain single-line."""
    if not ssid:
        return ""
    return "".join(ch if ord(ch) >= 0x20 and ch != "\x7f" else " " for ch in ssid)


def extract_valid_gps(gps_dict: Optional[Dict[str, object]]) -> Optional[GpsFix]:
    """Validate a _gps_helper.get_gps_data() dict and reject Null Island / invalid fixes."""
    if not isinstance(gps_dict, dict):
        return None
    try:
        mode = int(gps_dict.get("mode", 0) or 0)
    except (TypeError, ValueError):
        return None
    if mode < 2:
        return None
    lat_raw = gps_dict.get("lat")
    lon_raw = gps_dict.get("lon")
    if lat_raw is None or lon_raw is None:
        return None
    try:
        lat = float(lat_raw)
        lon = float(lon_raw)
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(lat) and math.isfinite(lon)):
        return None
    if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        return None
    if lat == 0.0 and lon == 0.0:
        return None
    alt_raw = gps_dict.get("alt")
    try:
        alt = float(alt_raw) if alt_raw is not None and math.isfinite(float(alt_raw)) else 0.0
    except (TypeError, ValueError):
        alt = 0.0
    try:
        sats = int(gps_dict.get("sats", 0) or 0)
    except (TypeError, ValueError):
        sats = 0
    return GpsFix(lat=lat, lon=lon, alt=alt, accuracy=10.0, sats=sats, mode=mode)


class DualBandSession:
    """In-memory deduplicated 2.4 GHz + 5 GHz recon table with WiGLE v1.4 export."""

    def __init__(self, max_records: int = MAX_RECORDS) -> None:
        self.max_records = max(1, int(max_records))
        self.records: Dict[str, ObservedAP] = {}
        self.scans_completed: int = 0

    def record_scan(
        self,
        aps: Iterable[C5PAccessPoint],
        *,
        gps: Optional[GpsFix] = None,
        now: Optional[datetime] = None,
    ) -> int:
        ts = format_wigle_time(now)
        added = 0
        for ap in aps:
            bssid = ap.bssid.upper()
            existing = self.records.get(bssid)
            if existing is None:
                self.records[bssid] = ObservedAP(
                    bssid=bssid,
                    ssid=sanitize_csv_ssid(ap.ssid),
                    channel=ap.channel,
                    rssi=ap.rssi,
                    enc=ap.enc,
                    band=ap.band,
                    first_seen=ts,
                    last_seen=ts,
                    seen_count=1,
                    gps=gps,
                )
                added += 1
            else:
                existing.last_seen = ts
                existing.seen_count += 1
                existing.channel = ap.channel
                existing.band = ap.band
                if ap.enc:
                    existing.enc = ap.enc
                clean_ssid = sanitize_csv_ssid(ap.ssid)
                if clean_ssid:
                    existing.ssid = clean_ssid
                if ap.rssi >= existing.rssi:
                    existing.rssi = ap.rssi
                    if gps is not None:
                        existing.gps = gps
                elif existing.gps is None and gps is not None:
                    existing.gps = gps

        if len(self.records) > self.max_records:
            overflow = len(self.records) - self.max_records
            oldest = sorted(
                self.records.items(),
                key=lambda kv: (kv[1].last_seen, kv[0]),
            )
            for key, _ in oldest[:overflow]:
                del self.records[key]

        self.scans_completed += 1
        return added

    def counts(self) -> Dict[str, int]:
        band_2g = sum(1 for r in self.records.values() if r.band == "2G")
        band_5g = sum(1 for r in self.records.values() if r.band == "5G")
        with_gps = sum(1 for r in self.records.values() if r.gps is not None)
        return {
            "total": len(self.records),
            "band_2g": band_2g,
            "band_5g": band_5g,
            "with_gps": with_gps,
            "scans": self.scans_completed,
        }

    def sorted_records(self, band: str = "ALL") -> List[ObservedAP]:
        norm = (band or "ALL").strip().upper()
        items = list(self.records.values())
        if norm in ("2G", "5G"):
            items = [r for r in items if r.band == norm]
        items.sort(key=lambda r: (-r.rssi, r.bssid))
        return items

    def export_wigle_csv(self, path: str) -> int:
        """Atomically write WiGLE v1.4 CSV compatible with web/wardriving.html."""
        parent = os.path.dirname(os.path.abspath(path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        tmp_path = f"{path}.tmp.{os.getpid()}"
        rows_written = 0
        try:
            with open(tmp_path, "w", encoding="utf-8", newline="") as handle:
                handle.write(WIGLE_PREAMBLE + "\n")
                writer = csv.writer(handle, lineterminator="\n")
                writer.writerow(WIGLE_COLUMNS)
                for rec in self.sorted_records("ALL"):
                    if rec.gps is not None:
                        lat_s = f"{rec.gps.lat:.6f}"
                        lon_s = f"{rec.gps.lon:.6f}"
                        alt_s = f"{rec.gps.alt:.1f}"
                        acc_s = f"{rec.gps.accuracy:.0f}"
                    else:
                        lat_s = "0.000000"
                        lon_s = "0.000000"
                        alt_s = "0.0"
                        acc_s = "0"
                    writer.writerow([
                        rec.bssid,
                        rec.ssid,
                        enc_to_wigle_auth(rec.enc),
                        rec.first_seen,
                        rec.channel,
                        rec.rssi,
                        lat_s,
                        lon_s,
                        alt_s,
                        acc_s,
                        "WIFI",
                    ])
                    rows_written += 1
            os.replace(tmp_path, path)
        except Exception:
            try:
                if os.path.exists(tmp_path):
                    os.unlink(tmp_path)
            except OSError:
                pass
            raise
        return rows_written


def _render_screen(
    lcd,
    font,
    *,
    width: int,
    height: int,
    status_line: str,
    band: str,
    session: DualBandSession,
    gps: Optional[GpsFix],
    ident: Optional[C5PIdent],
    scroll: int,
    auto_scan: bool,
) -> None:
    if lcd is None or Image is None or ScaledDraw is None:
        return
    img = Image.new("RGB", (width, height), "black")
    d = ScaledDraw(img)
    counts = session.counts()
    gps_tag = f"GPS:{gps.sats}" if gps is not None else "GPS:--"
    mode_tag = "AUTO" if auto_scan else "HOLD"

    d.rectangle((0, 0, 127, 13), fill="#102030")
    d.text((2, 2), f"C5+ {band:<3} {mode_tag} {gps_tag}"[:21], font=font, fill="#00e5ff")

    d.text(
        (2, 16),
        f"2G:{counts['band_2g']} 5G:{counts['band_5g']} T:{counts['total']}"[:21],
        font=font,
        fill="#a8ff60",
    )

    dev_label = ident.device if ident and ident.device else "Scout Cap"
    d.text((2, 27), f"{dev_label[:11]} {status_line}"[:21], font=font, fill="#cccccc")

    rows = session.sorted_records(band)
    visible = rows[scroll:scroll + 6]
    y = 40
    for rec in visible:
        ssid_disp = rec.ssid if rec.ssid else "<hidden>"
        color = "#00ff88" if rec.band == "5G" else "#ffaa00"
        line = f"{rec.band} c{rec.channel:<3d}{rec.rssi:>4d} {ssid_disp}"[:21]
        d.text((2, y), line, font=font, fill=color)
        y += 12

    if not visible:
        d.text((2, 52), "No APs yet", font=font, fill="#888888")

    d.rectangle((0, 114, 127, 127), fill="#111111")
    d.text((2, 116), "OK:Scan K1:B K2:CSV K3:X"[:21], font=font, fill="#888888")
    lcd.LCD_ShowImage(img, 0, 0)


def _parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="RaspyJack C5+ Dual-Band Recon")
    parser.add_argument("--port", default=None, help="Explicit serial/PTY port (never /dev/ttyRFU0)")
    parser.add_argument("--band", default="ALL", choices=sorted(VALID_SCAN_BANDS))
    parser.add_argument("--session-dir", default=SESSION_DIR)
    parser.add_argument("--once", action="store_true", help="Run one scan, write WiGLE CSV, and exit")
    parser.add_argument(
        "--no-auto-bridge",
        action="store_true",
        help="Disable automatic SYNC-2W v4 bridge start/stop on CardputerZero",
    )
    return parser.parse_args(argv)


def _init_hardware() -> Tuple[object, object, int, int]:
    if GPIO is None or LCD_1in44 is None or scaled_font is None:
        return None, None, 128, 128
    GPIO.setmode(GPIO.BCM)
    for pin in PINS.values():
        GPIO.setup(pin, GPIO.IN, pull_up_down=GPIO.PUD_UP)
    lcd = LCD_1in44.LCD()
    lcd.LCD_Init(LCD_1in44.SCAN_DIR_DFT)
    return lcd, scaled_font(), lcd.width, lcd.height


def _cleanup_hardware(lcd) -> None:
    if lcd is not None:
        try:
            lcd.LCD_Clear()
        except Exception:
            pass
    if GPIO is not None:
        try:
            GPIO.cleanup(list(PINS.values()))
        except Exception:
            pass


def run_once(
    *,
    port: Optional[str] = None,
    band: str = "ALL",
    session_dir: str = SESSION_DIR,
    auto_bridge: bool = True,
    display_type: Optional[str] = None,
    scout_helper: object = None,
) -> Tuple[int, str]:
    """Run a single C5+ dual-band scan and write a WiGLE v1.4 CSV session file."""
    session = DualBandSession()
    csv_path = make_session_csv_path(session_dir=session_dir)
    with open_c5p_session(
        port=port,
        auto_bridge=auto_bridge,
        display_type=display_type,
        scout_helper=scout_helper,
    ) as conn:
        start_gps()
        gps = extract_valid_gps(get_gps_data())
        aps = conn.scan_aps(band=band)
        session.record_scan(aps, gps=gps)
        rows = session.export_wigle_csv(csv_path)
        return rows, csv_path


def main(argv: Optional[List[str]] = None) -> int:
    args = _parse_args(argv)
    auto_bridge = not args.no_auto_bridge
    if args.once:
        try:
            rows, csv_path = run_once(
                port=args.port,
                band=args.band,
                session_dir=args.session_dir,
                auto_bridge=auto_bridge,
            )
            print(f"C5+ scan complete: {rows} APs -> {csv_path}")
            return 0
        except C5PError as exc:
            print(f"C5+ recon error: {exc}", file=sys.stderr)
            return 1

    lcd, font, width, height = _init_hardware()
    session = DualBandSession()
    csv_path = make_session_csv_path(session_dir=args.session_dir)
    band_idx = BAND_CYCLE.index(args.band)
    auto_scan = True
    scroll = 0
    running = True
    ident: Optional[C5PIdent] = None
    status_line = "Probing C5+"
    last_scan_ts = 0.0

    def _handle_stop(_signum, _frame):
        nonlocal running
        running = False

    def _on_status(msg: str) -> None:
        nonlocal status_line
        status_line = msg[:18]
        _render_screen(
            lcd, font, width=width, height=height,
            status_line=status_line, band=BAND_CYCLE[band_idx],
            session=session, gps=None, ident=ident, scroll=scroll, auto_scan=auto_scan,
        )

    signal.signal(signal.SIGINT, _handle_stop)
    signal.signal(signal.SIGTERM, _handle_stop)

    try:
        _render_screen(
            lcd, font, width=width, height=height,
            status_line=status_line, band=BAND_CYCLE[band_idx],
            session=session, gps=None, ident=ident, scroll=scroll, auto_scan=auto_scan,
        )
        # Open managed C5+ session (auto-bridging SYNC-2W v4 via RAII lease if needed)
        # and acquire flock() BEFORE starting GPS so _gps_helper never probes the port.
        try:
            with open_c5p_session(
                port=args.port,
                auto_bridge=auto_bridge,
                lcd=lcd,
                on_status=_on_status,
            ) as conn:
                ident = conn.ident
                status_line = "Init GPS..."
                _render_screen(
                    lcd, font, width=width, height=height,
                    status_line=status_line, band=BAND_CYCLE[band_idx],
                    session=session, gps=None, ident=ident, scroll=scroll, auto_scan=auto_scan,
                )
                start_gps()
                status_line = "Ready"

                while running:
                    band = BAND_CYCLE[band_idx]
                    gps = extract_valid_gps(get_gps_data())
                    now_mono = time.monotonic()

                    if auto_scan and (now_mono - last_scan_ts) >= SCAN_INTERVAL_S:
                        status_line = f"Scan {band}..."
                        _render_screen(
                            lcd, font, width=width, height=height,
                            status_line=status_line, band=band, session=session,
                            gps=gps, ident=ident, scroll=scroll, auto_scan=auto_scan,
                        )
                        try:
                            aps = conn.scan_aps(band=band)
                            gps = extract_valid_gps(get_gps_data())
                            session.record_scan(aps, gps=gps)
                            session.export_wigle_csv(csv_path)
                            status_line = f"+{len(aps)} APs"
                        except C5PBusyError:
                            status_line = "Radio BUSY"
                        except C5PError as exc:
                            status_line = str(exc)[:18]
                        last_scan_ts = time.monotonic()

                    _render_screen(
                        lcd, font, width=width, height=height,
                        status_line=status_line, band=band, session=session,
                        gps=gps, ident=ident, scroll=scroll, auto_scan=auto_scan,
                    )

                    btn = get_button(PINS, GPIO) if get_button and GPIO else None
                    if btn == "KEY3":
                        break
                    if btn == "OK":
                        auto_scan = not auto_scan
                        last_scan_ts = 0.0
                        status_line = "Auto ON" if auto_scan else "Paused"
                    elif btn == "KEY1":
                        band_idx = (band_idx + 1) % len(BAND_CYCLE)
                        scroll = 0
                        last_scan_ts = 0.0
                        status_line = f"Band {BAND_CYCLE[band_idx]}"
                    elif btn == "KEY2":
                        try:
                            n = session.export_wigle_csv(csv_path)
                            status_line = f"Saved {n}"
                        except OSError:
                            status_line = "Save err"
                    elif btn == "UP":
                        scroll = max(0, scroll - 1)
                    elif btn == "DOWN":
                        max_scroll = max(0, len(session.sorted_records(band)) - 6)
                        scroll = min(max_scroll, scroll + 1)

                    time.sleep(0.05)

                if session.records:
                    try:
                        session.export_wigle_csv(csv_path)
                    except OSError:
                        pass
                return 0
        except C5PError as exc:
            status_line = str(exc).splitlines()[0][:18] or "No C5+ found"
            _render_screen(
                lcd, font, width=width, height=height,
                status_line=status_line, band=BAND_CYCLE[band_idx],
                session=session, gps=extract_valid_gps(get_gps_data()),
                ident=None, scroll=0, auto_scan=False,
            )
            while running:
                btn = get_button(PINS, GPIO) if get_button and GPIO else None
                if btn == "KEY3":
                    break
                time.sleep(0.1)
            return 1
    finally:
        _cleanup_hardware(lcd)


if __name__ == "__main__":
    raise SystemExit(main())
