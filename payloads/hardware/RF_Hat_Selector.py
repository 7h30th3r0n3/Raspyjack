#!/usr/bin/env python3
"""
RaspyJack Payload -- RF HAT Selector
------------------------------------
Switch CardputerZero top-port RF HAT topology & Hydra RF band profile:
  - Default (M5 Cap / Scout / LoRa)
  - Hydra RF 424 (433 MHz)
  - Hydra RF 824 (868 MHz)
  - Hydra RF 924 (915 MHz)

Same-topology Hydra band switches (424 <-> 824 <-> 924) update gui_conf.json
immediately with no reboot. Cross-topology switches (Default <-> Hydra RF)
invoke scripts/setup_hydra_rf.sh to toggle the DT overlay and preserve/restore
dtoverlay=rpi-fw-uart for Scout Cap v1.0, then prompt for systemctl reboot.

Controls:
  UP/DOWN  : Navigate
  OK       : Select and apply
  KEY3     : Cancel / Exit
"""

import json
import os
import subprocess
import sys
import tempfile
import time

REPO_ROOT = os.path.abspath(os.path.join(__file__, "..", "..", ".."))
if REPO_ROOT not in sys.path:
    sys.path.append(REPO_ROOT)

from payloads._cc1101_driver import read_rf_hat_config, read_spi0_cs1_gpio

_LOCAL_CONF = os.path.join(REPO_ROOT, "gui_conf.json")
CONF_PATH = _LOCAL_CONF if os.path.isfile(_LOCAL_CONF) else "/root/Raspyjack/gui_conf.json"
SETUP_SCRIPT = os.path.join(REPO_ROOT, "scripts", "setup_hydra_rf.sh")

# (profile_id, display_label, topology, band_code, sublabel)
RF_HAT_OPTIONS = [
    ("default", "Default (M5 Cap/Scout/LoRa)", "default", 433, "CS1=BCM7  GDO0=BCM15"),
    ("hydra_424", "Hydra RF 424 (433 MHz)", "hydra_rf", 424, "CS1=BCM14 GDO0=BCM7"),
    ("hydra_824", "Hydra RF 824 (868 MHz)", "hydra_rf", 824, "CS1=BCM14 GDO0=BCM7"),
    ("hydra_924", "Hydra RF 924 (915 MHz)", "hydra_rf", 924, "CS1=BCM14 GDO0=BCM7"),
]
_OPTION_BY_ID = {opt[0]: opt for opt in RF_HAT_OPTIONS}

PINS = {
    "UP": 6, "DOWN": 19, "LEFT": 5, "RIGHT": 26,
    "OK": 13, "KEY1": 21, "KEY2": 20, "KEY3": 16,
}


def get_active_topology(dt_root="/proc/device-tree"):
    """Return 'hydra_rf' when DT spi0 CS1 is BCM14, otherwise 'default'."""
    return "hydra_rf" if read_spi0_cs1_gpio(dt_root=dt_root) == 14 else "default"


def get_current_selection(conf_path=CONF_PATH, dt_root="/proc/device-tree"):
    """Return (configured_profile, active_topology)."""
    active_topology = get_active_topology(dt_root=dt_root)
    cfg = read_rf_hat_config(conf_paths=(conf_path,))
    profile = str(cfg.get("profile", "") or "").strip().lower()
    if profile not in _OPTION_BY_ID:
        profile = "hydra_424" if active_topology == "hydra_rf" else "default"
    return profile, active_topology


def write_rf_hat_conf(conf_path, profile, band, topology):
    """Atomically write RF_HAT section in gui_conf.json while preserving other keys."""
    if os.path.islink(conf_path):
        raise ValueError(f"Refusing to overwrite symlink gui_conf: {conf_path}")
    data = {}
    if os.path.exists(conf_path):
        with open(conf_path, "r", encoding="utf-8") as fh:
            loaded = json.load(fh)
        if not isinstance(loaded, dict):
            raise ValueError(f"Invalid non-object JSON in {conf_path}")
        data = loaded
    data["RF_HAT"] = {
        "profile": profile,
        "band": int(band),
        "topology": topology,
    }
    parent = os.path.dirname(os.path.abspath(conf_path))
    os.makedirs(parent, exist_ok=True)
    orig_mode = 0o644
    if os.path.exists(conf_path):
        try:
            orig_mode = os.stat(conf_path).st_mode & 0o777
        except OSError:
            orig_mode = 0o644
    fd, tmp_path = tempfile.mkstemp(prefix=".gui_conf.", dir=parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=4)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp_path, orig_mode)
        os.replace(tmp_path, conf_path)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def apply_rf_hat_selection(
    profile,
    conf_path=CONF_PATH,
    dt_root="/proc/device-tree",
    setup_script=SETUP_SCRIPT,
    runner=subprocess.run,
):
    """Apply selected RF HAT profile; return dict with ok/reboot_required/message."""
    if profile not in _OPTION_BY_ID:
        return {
            "ok": False,
            "reboot_required": False,
            "message": f"Unknown RF HAT profile: {profile}",
        }

    _, label, target_topology, band, _ = _OPTION_BY_ID[profile]
    active_topology = get_active_topology(dt_root=dt_root)

    # Same-topology Hydra band change (424 <-> 824 <-> 924): instant, no reboot.
    # If a previous pending --disable cleared gui_conf/config.txt before reboot,
    # re-run --enable to restore the overlay block so the next boot stays Hydra.
    if active_topology == "hydra_rf" and target_topology == "hydra_rf":
        prev_cfg = read_rf_hat_config(conf_paths=(conf_path,))
        if prev_cfg and not str(prev_cfg.get("profile", "")).startswith("hydra_"):
            env = dict(os.environ)
            env["RJ_GUI_CONF"] = conf_path
            proc = runner(
                ["bash", setup_script, "--enable", str(band), "--no-reboot"],
                capture_output=True,
                text=True,
                env=env,
            )
            if proc.returncode != 0:
                err = (proc.stderr or proc.stdout or "re-enable failed").strip().splitlines()
                return {
                    "ok": False,
                    "reboot_required": False,
                    "message": err[-1][:44] if err else "re-enable failed",
                }
        else:
            try:
                write_rf_hat_conf(conf_path, profile, band, "hydra_rf")
            except (OSError, ValueError) as exc:
                return {
                    "ok": False,
                    "reboot_required": False,
                    "message": f"gui_conf error: {str(exc)[:28]}",
                }
        return {
            "ok": True,
            "reboot_required": False,
            "message": f"{label} active (instant)",
        }

    # Cross-topology: Default -> Hydra RF (enable overlay, reboot required).
    if target_topology == "hydra_rf":
        env = dict(os.environ)
        env["RJ_GUI_CONF"] = conf_path
        proc = runner(
            ["bash", setup_script, "--enable", str(band), "--no-reboot"],
            capture_output=True,
            text=True,
            env=env,
        )
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "setup_hydra_rf failed").strip().splitlines()
            return {
                "ok": False,
                "reboot_required": False,
                "message": err[-1][:44] if err else "setup_hydra_rf failed",
            }
        return {
            "ok": True,
            "reboot_required": True,
            "message": f"{label} enabled; reboot required",
        }

    # Target is Default topology (M5 Cap / Scout Cap / LoRa).
    if active_topology == "hydra_rf":
        env = dict(os.environ)
        env["RJ_GUI_CONF"] = conf_path
        proc = runner(
            ["bash", setup_script, "--disable", "--no-reboot"],
            capture_output=True,
            text=True,
            env=env,
        )
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "disable failed").strip().splitlines()
            return {
                "ok": False,
                "reboot_required": False,
                "message": err[-1][:44] if err else "disable failed",
            }
        return {
            "ok": True,
            "reboot_required": True,
            "message": "Default restored; reboot required",
        }

    # Already on Default DT: clean any pending Hydra config if present, no reboot.
    prev_cfg = read_rf_hat_config(conf_paths=(conf_path,))
    if str(prev_cfg.get("profile", "")).startswith("hydra_"):
        env = dict(os.environ)
        env["RJ_GUI_CONF"] = conf_path
        proc = runner(
            ["bash", setup_script, "--disable", "--no-reboot"],
            capture_output=True,
            text=True,
            env=env,
        )
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "disable failed").strip().splitlines()
            return {
                "ok": False,
                "reboot_required": False,
                "message": err[-1][:44] if err else "disable failed",
            }
    else:
        write_rf_hat_conf(conf_path, "default", 433, "default")
    return {
        "ok": True,
        "reboot_required": False,
        "message": "Default topology active",
    }


def _draw(lcd, width, height, is_wide, font, font_big, font_sm, ScaledDraw,
          Image, ImageDraw, cursor, current_profile, active_topology):
    img = Image.new("RGB", (width, height), "black")
    d = ImageDraw.Draw(img) if is_wide else ScaledDraw(img)

    if is_wide:
        d.rectangle((0, 0, width, 22), fill="#003366")
        d.text((6, 3), "RF HAT SELECTOR", font=font_big, fill="#00CCFF")
        topo_tag = "DT:HYDRA" if active_topology == "hydra_rf" else "DT:DEFAULT"
        d.text((width - 6, 5), topo_tag, font=font_sm, fill="#FFAA00", anchor="ra")

        row_h = 30
        for i, (pid, label, _topo, _band, sub) in enumerate(RF_HAT_OPTIONS):
            y = 26 + i * row_h
            is_cur = pid == current_profile
            is_sel = i == cursor
            if is_sel:
                d.rectangle((4, y, width - 4, y + row_h - 3), fill="#1a1a2e")
                d.rectangle((4, y, 7, y + row_h - 3), fill="#00CCFF")
            marker = "*" if is_cur else " "
            color = "#00FF00" if is_sel else "#CCCCCC"
            d.text((12, y + 2), f"{marker} {label}", font=font, fill=color)
            d.text((22, y + 16), sub, font=font_sm, fill="#888888" if not is_sel else "#AAAAAA")

        d.rectangle((0, height - 16, width, height), fill="#0D0D14")
        d.text((width // 2, height - 8), "OK=Apply  K3=Exit", font=font_sm, fill="#777777", anchor="mm")
    else:
        d.rectangle((0, 0, 127, 14), fill="#003366")
        d.text((2, 1), "RF HAT SELECT", font=font_big, fill="#00CCFF")
        for i, (pid, label, _topo, _band, _sub) in enumerate(RF_HAT_OPTIONS):
            y = 18 + i * 24
            is_cur = pid == current_profile
            is_sel = i == cursor
            if is_sel:
                d.rectangle((2, y - 1, 125, y + 20), fill="#1a1a2e")
                d.rectangle((2, y - 1, 4, y + 20), fill="#00CCFF")
            marker = "*" if is_cur else " "
            color = "#00FF00" if is_sel else "#888888"
            d.text((7, y), f"{marker} {label[:18]}", font=font, fill=color)
        d.rectangle((0, 117, 127, 127), fill="#000000")
        d.text((2, 118), "OK=Apply  K3=Exit", font=font_sm, fill="#555555")

    lcd.LCD_ShowImage(img, 0, 0)


def _draw_notice(lcd, width, height, is_wide, font, font_big, font_sm,
                 ScaledDraw, Image, ImageDraw, title, line1, line2="", color="#00FF00"):
    img = Image.new("RGB", (width, height), "black")
    d = ImageDraw.Draw(img) if is_wide else ScaledDraw(img)
    cx = width // 2 if is_wide else 64
    cy = height // 2 if is_wide else 64
    d.text((cx, cy - 22), title, font=font_big, fill=color, anchor="mm")
    d.text((cx, cy), line1[:38], font=font, fill="#FFFFFF", anchor="mm")
    if line2:
        d.text((cx, cy + 22), line2[:38], font=font_sm, fill="#FFAA00", anchor="mm")
    lcd.LCD_ShowImage(img, 0, 0)


def main():
    import RPi.GPIO as GPIO
    import LCD_1in44
    from PIL import Image, ImageDraw, ImageFont
    from payloads._display_helper import ScaledDraw, scaled_font
    from payloads._input_helper import get_button

    GPIO.setmode(GPIO.BCM)
    for pin in PINS.values():
        GPIO.setup(pin, GPIO.IN, pull_up_down=GPIO.PUD_UP)

    lcd = LCD_1in44.LCD()
    lcd.LCD_Init(LCD_1in44.SCAN_DIR_DFT)
    width, height = lcd.width, lcd.height
    is_wide = width > 200

    if is_wide:
        try:
            font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 12)
            font_big = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 14)
            font_sm = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 10)
        except Exception:
            font = scaled_font(10)
            font_big = scaled_font(12)
            font_sm = scaled_font(8)
    else:
        font = scaled_font(9)
        font_big = scaled_font(11)
        font_sm = scaled_font(7)

    current_profile, active_topology = get_current_selection()
    cursor = 0
    for i, opt in enumerate(RF_HAT_OPTIONS):
        if opt[0] == current_profile:
            cursor = i
            break

    try:
        while True:
            _draw(lcd, width, height, is_wide, font, font_big, font_sm,
                  ScaledDraw, Image, ImageDraw, cursor, current_profile, active_topology)
            btn = get_button(PINS, GPIO)
            if btn == "KEY3":
                break
            elif btn == "UP":
                cursor = (cursor - 1) % len(RF_HAT_OPTIONS)
            elif btn == "DOWN":
                cursor = (cursor + 1) % len(RF_HAT_OPTIONS)
            elif btn == "OK":
                selected_id = RF_HAT_OPTIONS[cursor][0]
                res = apply_rf_hat_selection(selected_id)
                if not res["ok"]:
                    _draw_notice(lcd, width, height, is_wide, font, font_big, font_sm,
                                 ScaledDraw, Image, ImageDraw,
                                 "Apply failed", res["message"], "Press any key", color="#FF4444")
                    time.sleep(2.5)
                    continue

                current_profile = selected_id
                if not res["reboot_required"]:
                    _draw_notice(lcd, width, height, is_wide, font, font_big, font_sm,
                                 ScaledDraw, Image, ImageDraw,
                                 "RF HAT updated", res["message"], "No reboot needed", color="#00FF00")
                    time.sleep(1.5)
                    continue

                _draw_notice(lcd, width, height, is_wide, font, font_big, font_sm,
                             ScaledDraw, Image, ImageDraw,
                             "Reboot required", res["message"], "OK=Reboot  K3=Later", color="#FFAA00")
                while True:
                    btn2 = get_button(PINS, GPIO)
                    if btn2 == "OK":
                        _draw_notice(lcd, width, height, is_wide, font, font_big, font_sm,
                                     ScaledDraw, Image, ImageDraw,
                                     "Rebooting...", "Applying DT overlay", "", color="#FFAA00")
                        time.sleep(0.8)
                        subprocess.run(["systemctl", "reboot"], check=False)
                        return 0
                    elif btn2 == "KEY3":
                        break
                    time.sleep(0.05)
                break
            time.sleep(0.05)
    finally:
        lcd.LCD_Clear()
        try:
            GPIO.cleanup(list(PINS.values()))
        except Exception:
            GPIO.cleanup()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
