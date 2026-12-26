#!/usr/bin/env python3
"""
RaspyJack Payload -- nRF24 2.4 GHz Spectrum & Passive ESB Sniffer (0-TX)
========================================================================
Real-time 126-channel (2400-2525 MHz) spectrum waterfall and pure-passive
(0-TX) Enhanced ShockBurst address sniffer for nRF24L01+ modules.

Works on M5Stack CardputerZero (PINGEQUA Hydra RF 424/824/924 on SPI0.2 +
CE=BCM23) and Raspberry Pi Waveshare DIY setups (SPI0.1 + CE=BCM22).

Controls:
  OK          Toggle view: Spectrum Waterfall <-> Passive ESB Sniffer (0-TX)
  UP / DOWN   Spectrum: switch 2.4 GHz band preset | Sniffer: scroll devices
  LEFT/RIGHT  Spectrum: switch data rate | Sniffer: lock & step channel
  KEY1        Spectrum: toggle waterfall | Sniffer: save JSON loot
  KEY2        Spectrum: reset peak & waterfall | Sniffer: cycle rate / resume HOP
  KEY3        Exit (strict C-01 cleanup: CE LOW -> PWR_UP=0 -> INPUT)
"""

from __future__ import annotations

import json
import os
import signal
import sys
import time
from datetime import datetime

sys.path.append(os.path.abspath(os.path.join(__file__, "..", "..", "..")))

try:
    from PIL import Image, ImageDraw, ImageFont
    PIL_OK = True
except ImportError:
    Image = None
    ImageDraw = None
    ImageFont = None
    PIL_OK = False

from payloads._nrf24_driver import NRF24, NUM_CHANNELS

PINS = {
    "UP": 6, "DOWN": 19, "LEFT": 5, "RIGHT": 26,
    "OK": 13, "KEY1": 21, "KEY2": 20, "KEY3": 16,
}

BAND_PRESETS = (
    {"name": "FULL 2400-2525", "start": 0, "end": 125},
    {"name": "WiFi 1-14", "start": 2, "end": 84},
    {"name": "BLE/ESB 0-83", "start": 0, "end": 83},
    {"name": "ISM HI 80-125", "start": 80, "end": 125},
)

RATE_ORDER = ("2Mbps", "1Mbps", "250kbps")
SNIFFER_HOP_CHANNELS = tuple(range(2, 84, 2))
DEBOUNCE = 0.2

WATERFALL_COLORS = []
for _i in range(256):
    if _i < 64:
        WATERFALL_COLORS.append((0, 0, int(_i * 4)))
    elif _i < 128:
        WATERFALL_COLORS.append((0, int((_i - 64) * 4), 255))
    elif _i < 192:
        WATERFALL_COLORS.append((int((_i - 128) * 4), 255, 255 - int((_i - 128) * 4)))
    else:
        WATERFALL_COLORS.append((255, 255 - int((_i - 192) * 4), 0))

_running = True


def _sig_handler(sig, frame):
    global _running
    _running = False


def _level_to_color(level: float) -> tuple[int, int, int]:
    norm = max(0.0, min(1.0, float(level)))
    return WATERFALL_COLORS[min(255, int(norm * 255))]


class EsbTracker:
    """In-memory deduplicated registry of CRC-verified passive ESB devices."""

    def __init__(self, max_entries: int = 64):
        self.max_entries = max(1, int(max_entries))
        self._records: dict[str, dict] = {}
        self.total_packets = 0

    def record(self, pkt: dict, now: float | None = None) -> None:
        ts = time.time() if now is None else float(now)
        addr = pkt["address"]
        self.total_packets += 1
        existing = self._records.get(addr)
        if existing is None:
            if len(self._records) >= self.max_entries:
                oldest = min(self._records, key=lambda k: self._records[k]["last_seen"])
                del self._records[oldest]
            self._records[addr] = {
                "address": addr,
                "channel": pkt["channel"],
                "freq_mhz": pkt.get("freq_mhz", 2400 + pkt["channel"]),
                "data_rate": pkt.get("data_rate", "2Mbps"),
                "count": 1,
                "last_len": pkt.get("payload_len", 0),
                "last_seen": ts,
            }
        else:
            existing["channel"] = pkt["channel"]
            existing["freq_mhz"] = pkt.get("freq_mhz", 2400 + pkt["channel"])
            existing["data_rate"] = pkt.get("data_rate", existing["data_rate"])
            existing["count"] += 1
            existing["last_len"] = pkt.get("payload_len", existing["last_len"])
            existing["last_seen"] = ts

    def entries(self) -> list[dict]:
        return sorted(
            self._records.values(),
            key=lambda item: (-item["last_seen"], -item["count"], item["address"]),
        )

    def clear(self) -> None:
        self._records.clear()
        self.total_packets = 0

    def export_json(self, loot_dir: str) -> str:
        os.makedirs(loot_dir, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_path = os.path.join(loot_dir, f"nrf24_esb_{ts}.json")
        payload = {
            "mode": "passive_0tx_esb_sniffer",
            "total_packets": self.total_packets,
            "devices": self.entries(),
        }
        with open(out_path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2)
        return out_path


class AnalyzerState:
    """Pure UI/controller state machine decoupled from LCD/GPIO for host tests."""

    def __init__(self):
        self.view = "spectrum"  # "spectrum" | "sniffer"
        self.band_idx = 0
        self.rate_idx = 0
        self.show_waterfall = True
        self.peak_hold = True
        self.levels = [0.0] * NUM_CHANNELS
        self.peaks = [0.0] * NUM_CHANNELS
        self.waterfall_rows: list[list[float]] = []
        self.hop_enabled = True
        self.hop_idx = 0
        self.sniff_channel = SNIFFER_HOP_CHANNELS[0]
        self.sniff_preamble = 0xAA
        self.scroll_idx = 0
        self.tracker = EsbTracker()
        self.status_banner = ""
        self.banner_until = 0.0

    @property
    def band(self) -> dict:
        return BAND_PRESETS[self.band_idx]

    @property
    def data_rate(self) -> str:
        return RATE_ORDER[self.rate_idx]

    def reset_spectrum_buffers(self) -> None:
        self.levels = [0.0] * NUM_CHANNELS
        self.peaks = [0.0] * NUM_CHANNELS
        self.waterfall_rows = []

    def update_spectrum(self, start_ch: int, hits: list[int], samples_per_ch: int) -> None:
        denom = float(max(1, samples_per_ch))
        row = [0.0] * NUM_CHANNELS
        for i, h in enumerate(hits):
            ch = start_ch + i
            if 0 <= ch < NUM_CHANNELS:
                val = max(0.0, min(1.0, h / denom))
                self.levels[ch] = max(val, self.levels[ch] * 0.55)
                if self.peak_hold and self.levels[ch] > self.peaks[ch]:
                    self.peaks[ch] = self.levels[ch]
                row[ch] = self.levels[ch]
        self.waterfall_rows.insert(0, row)
        if len(self.waterfall_rows) > 120:
            self.waterfall_rows.pop()

    def toggle_view(self, radio: NRF24) -> str:
        if self.view == "spectrum":
            self.view = "sniffer"
            radio.enter_promiscuous_sniffer(
                channel=self.sniff_channel,
                data_rate=self.data_rate,
                preamble=self.sniff_preamble,
            )
        else:
            self.view = "spectrum"
            radio.enter_spectrum_mode(data_rate=self.data_rate)
        return self.view

    def step_sniffer_hop(self, radio: NRF24) -> None:
        if not self.hop_enabled:
            # In single-channel LOCK mode, still alternate 0xAA <-> 0x55 preamble
            # so both MSB=1 and MSB=0 ESB addresses on the locked channel are captured.
            self.sniff_preamble = 0x55 if self.sniff_preamble == 0xAA else 0xAA
            if hasattr(radio, "set_promiscuous_preamble"):
                radio.set_promiscuous_preamble(self.sniff_preamble)
            return
        next_idx = (self.hop_idx + 1) % len(SNIFFER_HOP_CHANNELS)
        if next_idx == 0:
            self.sniff_preamble = 0x55 if self.sniff_preamble == 0xAA else 0xAA
            if hasattr(radio, "set_promiscuous_preamble"):
                radio.set_promiscuous_preamble(self.sniff_preamble)
        self.hop_idx = next_idx
        self.sniff_channel = SNIFFER_HOP_CHANNELS[self.hop_idx]
        radio.set_channel(self.sniff_channel)


def _draw_text(draw, xy, text: str, font, fill, anchor=None) -> None:
    """Draw text with safe fallback when Pillow < 10.1 bitmap font rejects anchor."""
    if anchor is None:
        draw.text(xy, text, font=font, fill=fill)
        return
    try:
        draw.text(xy, text, font=font, fill=fill, anchor=anchor)
    except ValueError:
        x, y = xy
        tw = len(text) * 6
        th = 10
        if hasattr(draw, "textbbox"):
            try:
                box = draw.textbbox((0, 0), text, font=font)
                tw = max(1, box[2] - box[0])
                th = max(1, box[3] - box[1])
            except Exception:
                pass
        if anchor.startswith("r"):
            x -= tw
        elif anchor.startswith("m"):
            x -= tw // 2
        if anchor.endswith("m"):
            y -= th // 2
        draw.text((max(0, int(x)), max(0, int(y))), text, font=font, fill=fill)


def _load_fonts(width: int, font_mod=None):
    fm = ImageFont if font_mod is None else font_mod
    if fm is None:
        return (None, None, None)
    is_wide = width > 200
    sizes = (13, 10, 9) if is_wide else (9, 8, 7)
    fonts = []
    for sz in sizes:
        try:
            fonts.append(
                fm.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf", sz)
            )
        except Exception:
            fonts.append(fm.load_default())
    return tuple(fonts)


def render_spectrum_frame(
    state: AnalyzerState,
    width: int,
    height: int,
    fonts=None,
    image_mod=None,
    draw_mod=None,
):
    """Render 126-channel 2.4 GHz spectrum bargraph + optional waterfall."""
    im = Image if image_mod is None else image_mod
    dm = ImageDraw if draw_mod is None else draw_mod
    if im is None or dm is None:
        raise RuntimeError("Pillow (PIL) is required to render frames")
    font, font_sm, font_xs = fonts if fonts is not None else _load_fonts(width)
    is_wide = width > 200
    hdr_h = 16 if is_wide else 12
    ftr_h = 14 if is_wide else 10

    img = im.new("RGB", (width, height), "#000000")
    d = dm.Draw(img)

    band = state.band
    start_ch, end_ch = band["start"], band["end"]
    num_bins = max(1, end_ch - start_ch + 1)

    d.rectangle((0, 0, width, hdr_h - 1), fill="#0a0a1a")
    _draw_text(d, (4, 2), "nRF24 0-TX", font=font_sm, fill="#00E5FF")
    _draw_text(d, (width - 4, 2), state.data_rate, font=font_xs, fill="#00FF88", anchor="ra")

    body_h = max(16, height - hdr_h - ftr_h)
    spec_h = body_h // 2 if state.show_waterfall else body_h
    wf_h = body_h - spec_h if state.show_waterfall else 0
    bar_w = width / float(num_bins)

    spec_top = hdr_h
    spec_bot = spec_top + spec_h

    for i in range(num_bins):
        ch = start_ch + i
        lvl = state.levels[ch]
        bar_h = int(lvl * (spec_h - 2))
        x1 = int(i * bar_w)
        x2 = max(x1, int((i + 1) * bar_w) - 1)
        if bar_h > 0:
            d.rectangle((x1, spec_bot - bar_h, x2, spec_bot - 1), fill=_level_to_color(lvl))
        if state.peak_hold and state.peaks[ch] > 0.05:
            py = spec_bot - int(state.peaks[ch] * (spec_h - 2))
            d.rectangle((x1, py, x2, py), fill="#FF4444")

    if state.show_waterfall and wf_h > 0:
        wf_top = spec_bot + 1
        for row_idx in range(min(wf_h, len(state.waterfall_rows))):
            row = state.waterfall_rows[row_idx]
            y = wf_top + row_idx
            if y >= height - ftr_h:
                break
            for i in range(num_bins):
                lvl = row[start_ch + i]
                if lvl <= 0.01:
                    continue
                x1 = int(i * bar_w)
                x2 = max(x1, int((i + 1) * bar_w) - 1)
                d.rectangle((x1, y, x2, y), fill=_level_to_color(lvl))

    d.rectangle((0, height - ftr_h, width, height), fill="#0a0a1a")
    _draw_text(d, (3, height - ftr_h + 2), f"{2400 + start_ch}", font=font_xs, fill="#888888")
    _draw_text(d, (width // 2, height - ftr_h + 2), "OK:ESB", font=font_xs, fill="#FF8C00", anchor="ma")
    _draw_text(d, (width - 3, height - ftr_h + 2), f"{2400 + end_ch}", font=font_xs, fill="#888888", anchor="ra")
    return img


def render_sniffer_frame(
    state: AnalyzerState,
    width: int,
    height: int,
    fonts=None,
    image_mod=None,
    draw_mod=None,
):
    """Render passive 0-TX ESB address discovery view."""
    im = Image if image_mod is None else image_mod
    dm = ImageDraw if draw_mod is None else draw_mod
    if im is None or dm is None:
        raise RuntimeError("Pillow (PIL) is required to render frames")
    font, font_sm, font_xs = fonts if fonts is not None else _load_fonts(width)
    is_wide = width > 200
    hdr_h = 16 if is_wide else 12
    ftr_h = 14 if is_wide else 10
    row_h = 16 if is_wide else 13

    img = im.new("RGB", (width, height), "#000000")
    d = dm.Draw(img)

    d.rectangle((0, 0, width, hdr_h - 1), fill="#0a1622")
    mode_tag = "HOP" if state.hop_enabled else "LOCK"
    _draw_text(d, (4, 2), f"ESB 0-TX CH{state.sniff_channel:02d}", font=font_sm, fill="#00FFAA")
    _draw_text(d, (width - 4, 2), f"{mode_tag} {state.data_rate}", font=font_xs, fill="#FFCC00", anchor="ra")

    entries = state.tracker.entries()
    max_rows = max(1, (height - hdr_h - ftr_h - 4) // row_h)
    if not entries:
        _draw_text(
            d,
            (width // 2, height // 2 - 6),
            "Listening (0-TX)...",
            font=font_sm,
            fill="#888888",
            anchor="mm",
        )
        _draw_text(
            d,
            (width // 2, height // 2 + 10),
            f"CRC-16 ESB {2400 + state.sniff_channel} MHz",
            font=font_xs,
            fill="#555555",
            anchor="mm",
        )
    else:
        start_idx = min(state.scroll_idx, max(0, len(entries) - max_rows))
        for idx, item in enumerate(entries[start_idx:start_idx + max_rows]):
            y = hdr_h + 3 + idx * row_h
            line = (
                f"{item['address']} C{item['channel']:02d} #{item['count']}"
                if is_wide
                else f"{item['address'][:11]} C{item['channel']:02d}"
            )
            _draw_text(d, (4, y), line, font=font_xs, fill="#E0F7FA")

    d.rectangle((0, height - ftr_h, width, height), fill="#0a0a1a")
    now = time.time()
    if state.status_banner and now < state.banner_until:
        _draw_text(d, (width // 2, height - ftr_h + 2), state.status_banner[:28], font=font_xs, fill="#00FF88", anchor="ma")
    else:
        _draw_text(d, (4, height - ftr_h + 2), f"DEV:{len(entries)} PKT:{state.tracker.total_packets}", font=font_xs, fill="#888888")
        _draw_text(d, (width - 4, height - ftr_h + 2), "OK:SPEC", font=font_xs, fill="#FF8C00", anchor="ra")
    return img


def _cleanup_button_gpio(gpio_mod) -> None:
    """Clean up button pins ONLY; never invoke argumentless GPIO.cleanup()."""
    pins = list(PINS.values())
    try:
        gpio_mod.cleanup(pins)
    except TypeError:
        for pin in pins:
            try:
                gpio_mod.cleanup(pin)
            except Exception:
                pass
    except Exception:
        pass


def main(
    radio_factory=NRF24,
    gpio_mod=None,
    lcd_mod=None,
    get_button_fn=None,
    image_mod=None,
    draw_mod=None,
    font_mod=None,
) -> int:
    global _running
    _running = True
    signal.signal(signal.SIGINT, _sig_handler)
    signal.signal(signal.SIGTERM, _sig_handler)

    if gpio_mod is None:
        import RPi.GPIO as gpio_mod
    if lcd_mod is None:
        import LCD_1in44 as lcd_mod
    if get_button_fn is None:
        from payloads._input_helper import get_button as get_button_fn
    im = Image if image_mod is None else image_mod
    dm = ImageDraw if draw_mod is None else draw_mod

    gpio_mod.setmode(gpio_mod.BCM)
    for pin in PINS.values():
        gpio_mod.setup(pin, gpio_mod.IN, pull_up_down=gpio_mod.PUD_UP)

    lcd = lcd_mod.LCD()
    lcd.LCD_Init(lcd_mod.SCAN_DIR_DFT)
    w, h = lcd.width, lcd.height
    fonts = _load_fonts(w, font_mod=font_mod)
    font, font_sm, font_xs = fonts

    splash = im.new("RGB", (w, h), "#000000")
    sd = dm.Draw(splash)
    _draw_text(sd, (w // 2, h // 2 - 10), "nRF24 2.4GHz", font=font, fill="#00E5FF", anchor="mm")
    _draw_text(sd, (w // 2, h // 2 + 10), "Probing (0-TX)...", font=font_sm, fill="#666666", anchor="mm")
    lcd.LCD_ShowImage(splash, 0, 0)

    radio = radio_factory()
    try:
        if not radio.open():
            hint = getattr(radio, "last_error_hint", "") or "Check Hydra RF / SPI wiring"
            err_img = im.new("RGB", (w, h), "#000000")
            ed = dm.Draw(err_img)
            _draw_text(ed, (w // 2, h // 2 - 8), "nRF24 not found", font=font, fill="#FF4444", anchor="mm")
            _draw_text(ed, (w // 2, h // 2 + 10), hint[:34], font=font_xs, fill="#FFAA00", anchor="mm")
            lcd.LCD_ShowImage(err_img, 0, 0)
            time.sleep(2.0)
            return 1

        state = AnalyzerState()
        radio.enter_spectrum_mode(data_rate=state.data_rate)
        last_btn = 0.0
        last_hop = time.time()
        loot_dir = os.path.abspath(os.path.join(__file__, "..", "..", "..", "loot", "nrf24"))

        while _running:
            btn = get_button_fn(PINS, gpio_mod)
            if btn == "KEY3":
                break

            now = time.time()
            if btn and (now - last_btn) > DEBOUNCE:
                last_btn = now
                if btn == "OK":
                    state.toggle_view(radio)
                elif state.view == "spectrum":
                    if btn == "UP":
                        state.band_idx = (state.band_idx - 1) % len(BAND_PRESETS)
                        state.reset_spectrum_buffers()
                    elif btn == "DOWN":
                        state.band_idx = (state.band_idx + 1) % len(BAND_PRESETS)
                        state.reset_spectrum_buffers()
                    elif btn in ("LEFT", "RIGHT"):
                        delta = -1 if btn == "LEFT" else 1
                        state.rate_idx = (state.rate_idx + delta) % len(RATE_ORDER)
                        radio.enter_spectrum_mode(data_rate=state.data_rate)
                    elif btn == "KEY1":
                        state.show_waterfall = not state.show_waterfall
                    elif btn == "KEY2":
                        state.reset_spectrum_buffers()
                else:
                    if btn == "UP":
                        state.scroll_idx = max(0, state.scroll_idx - 1)
                    elif btn == "DOWN":
                        max_scroll = max(0, len(state.tracker.entries()) - 1)
                        state.scroll_idx = min(max_scroll, state.scroll_idx + 1)
                    elif btn == "LEFT":
                        state.hop_enabled = False
                        state.sniff_channel = (state.sniff_channel - 1) % NUM_CHANNELS
                        radio.set_channel(state.sniff_channel)
                    elif btn == "RIGHT":
                        if state.hop_enabled:
                            state.hop_enabled = False
                        state.sniff_channel = (state.sniff_channel + 1) % NUM_CHANNELS
                        radio.set_channel(state.sniff_channel)
                    elif btn == "KEY1":
                        try:
                            out = state.tracker.export_json(loot_dir)
                            state.status_banner = f"Saved {os.path.basename(out)}"
                            state.banner_until = now + 2.0
                        except OSError:
                            state.status_banner = "Save failed"
                            state.banner_until = now + 2.0
                    elif btn == "KEY2":
                        if not state.hop_enabled:
                            state.hop_enabled = True
                        else:
                            state.rate_idx = (state.rate_idx + 1) % len(RATE_ORDER)
                            radio.enter_promiscuous_sniffer(
                                channel=state.sniff_channel,
                                data_rate=state.data_rate,
                                preamble=state.sniff_preamble,
                            )

            if state.view == "spectrum":
                band = state.band
                hits = radio.sweep_spectrum(
                    samples_per_ch=4,
                    dwell_us=170,
                    start_ch=band["start"],
                    end_ch=band["end"],
                )
                state.update_spectrum(band["start"], hits, samples_per_ch=4)
                frame = render_spectrum_frame(state, w, h, fonts=fonts, image_mod=im, draw_mod=dm)
            else:
                pkts = radio.sniff_esb_packets(max_frames=8)
                for pkt in pkts:
                    state.tracker.record(pkt, now=now)
                hop_period = 0.08 if state.hop_enabled else 0.15
                if (now - last_hop) >= hop_period:
                    state.step_sniffer_hop(radio)
                    last_hop = now
                frame = render_sniffer_frame(state, w, h, fonts=fonts, image_mod=im, draw_mod=dm)

            lcd.LCD_ShowImage(frame, 0, 0)
        return 0
    finally:
        # Strict C-01 guaranteed cleanup on exit, exception, or SIGINT/SIGTERM
        radio.close()
        try:
            lcd.LCD_Init(lcd_mod.SCAN_DIR_DFT)
            lcd.LCD_Clear()
        except Exception:
            pass
        _cleanup_button_gpio(gpio_mod)


if __name__ == "__main__":
    raise SystemExit(main())
