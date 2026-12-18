"""Optional choices for physical host radios. An absent choice preserves automatic behavior."""

import re

BANDS = ("2.4", "5", "6")
WIFI_MODES = ("off",)
BT_MODES = ("selected", "off")
MAX_RADIOS = 32
_ID = re.compile(r"(?:wifi|bt):[0-9a-f]{32}")


def entries(value):
    """Validated preferences; Auto has no entry. Retired Wi-Fi band limits return to Auto."""
    out, selected = {}, False
    if not isinstance(value, dict):
        return out
    for identity, item in value.items():
        if len(out) >= MAX_RADIOS:
            break
        if not isinstance(identity, str) or not _ID.fullmatch(identity) or not isinstance(item, dict):
            continue
        mode = item.get("mode")
        if mode not in (WIFI_MODES if identity.startswith("wifi:") else BT_MODES):
            continue
        if mode == "selected":
            if selected:
                continue
            selected = True
        label = item.get("label", "")
        label = " ".join(label.split())[:64] if isinstance(label, str) else ""
        out[identity] = {"mode": mode, "label": label}
    return out


def choice(cfg, radio):
    return entries(cfg.get("radio_assignments")).get(radio.get("radio_id"), {}).get("mode", "auto")


def label(mode):
    if mode == "auto":
        return "Auto"
    if mode == "off":
        return "Disabled"
    if mode == "selected":
        return "Use this radio"
    return " + ".join(mode.split("+")) + " GHz"


def wifi_options(radio):
    return [("auto", "Auto", "Scan supported bands automatically"),
            ("off", "Disabled", "Skip this adapter")]


def changed(cfg, radio, mode):
    identity = radio.get("radio_id")
    if not isinstance(identity, str) or not _ID.fullmatch(identity):
        raise ValueError("This radio has no stable identity yet")
    if radio.get("identity_ambiguous") and mode != "auto":
        raise ValueError("Two radios share this identity. Unplug the duplicate before assigning.")
    allowed = [item[0] for item in wifi_options(radio)] if identity.startswith("wifi:") else ["auto", *BT_MODES]
    if mode not in allowed:
        raise ValueError("Choose Auto or Disabled for Wi-Fi" if identity.startswith("wifi:") else
                         "Choose a supported Bluetooth role")
    out = entries(cfg.get("radio_assignments"))
    if mode == "selected":
        out = {key: item for key, item in out.items() if item["mode"] != "selected"}
    if mode == "auto":
        out.pop(identity, None)
    else:
        if identity not in out and len(out) >= MAX_RADIOS:
            raise ValueError("Remove an unplugged radio preference first")
        out[identity] = {"mode": mode, "label": str(radio.get("label") or "Radio")[:64]}
    return out


def wifi_adapters(adapters, cfg):
    """Keep enabled radios on the automatic scan path without changing their capabilities."""
    return [adapter for adapter in adapters if choice(cfg, adapter) != "off"]


def frequency_band(frequency):
    if type(frequency) is not int:
        return ""
    if 2412 <= frequency <= 2484:
        return "2.4"
    if 4900 <= frequency < 5925:
        return "5"
    if 5925 <= frequency <= 7125:
        return "6"
    return ""


def bluetooth_options(cfg):
    return {identity: item["mode"] for identity, item in entries(cfg.get("radio_assignments")).items()
            if identity.startswith("bt:")}


def bluetooth_names(radios, source, assignments):
    """Eligible controller names. An explicit selected radio does not fall back when unplugged."""
    selected = next((key for key, mode in assignments.items() if mode == "selected"), None)
    if selected:
        return {radio["name"] for radio in radios if radio.get("radio_id") == selected
                and not radio.get("identity_ambiguous")}
    return {radio["name"] for radio in radios if assignments.get(radio.get("radio_id")) != "off"
            and (source == "auto" or radio["external"] == (source == "external"))}
