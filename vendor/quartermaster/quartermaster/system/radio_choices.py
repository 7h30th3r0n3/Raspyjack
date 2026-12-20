"""Optional choices for physical host radios. An absent choice preserves automatic behavior."""

import re

BANDS = ("2.4", "5", "6")
BAND_MODES = ("2.4", "5", "6", "2.4+5", "2.4+6", "5+6", "all")
WIFI_MODES = ("off", *BAND_MODES)
BAND_SCHEMA = 1
BT_MODES = ("selected", "off")
MAX_RADIOS = 32
_ID = re.compile(r"(?:wifi|bt):[0-9a-f]{32}")


def entries(value):
    """Validate saved choices without reactivating retired, unversioned band limits."""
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
        if identity.startswith("wifi:") and mode in BAND_MODES and (
                type(item.get("band_schema")) is not int or item["band_schema"] != BAND_SCHEMA):
            continue
        if mode == "selected":
            if selected:
                continue
            selected = True
        label = item.get("label", "")
        label = " ".join(label.split())[:64] if isinstance(label, str) else ""
        out[identity] = {"mode": mode, "label": label}
        if identity.startswith("wifi:") and mode in BAND_MODES:
            out[identity]["band_schema"] = BAND_SCHEMA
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
    if mode == "all":
        return "All supported bands"
    return " + ".join(mode.split("+")) + (" GHz only" if "+" not in mode else " GHz")


def supported_bands(radio):
    """Use reported bands with at least one enabled frequency, never product names."""
    enabled = {frequency_band(freq) for freq in radio.get("freqs") or ()}
    return [band for band in BANDS if band in (radio.get("bands") or ()) and band in enabled]


def wifi_options(radio):
    options = [("auto", "Auto", "Use automatic radio allocation")]
    bands = supported_bands(radio)
    if bands:
        options.append(("all", "All supported bands", "Scan every supported band"))
        # Only USB radios can lease a restricted scan. Full-band internal scans
        # keep NetworkManager in charge, including the active internet link.
        if radio.get("external") is True:
            for mode in BAND_MODES[:-1]:
                requested = set(mode.split("+"))
                if requested < set(bands):
                    options.append((mode, label(mode), "Scan only these bands"))
    options.append(("off", "Disabled", "Skip this adapter"))
    return options


def changed(cfg, radio, mode):
    identity = radio.get("radio_id")
    if not isinstance(identity, str) or not _ID.fullmatch(identity):
        raise ValueError("This radio has no stable identity yet")
    if radio.get("identity_ambiguous") and mode != "auto":
        raise ValueError("Two radios share this identity. Unplug the duplicate before assigning.")
    allowed = [item[0] for item in wifi_options(radio)] if identity.startswith("wifi:") else ["auto", *BT_MODES]
    if mode not in allowed:
        raise ValueError("Choose bands supported by this adapter" if identity.startswith("wifi:") else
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
        if identity.startswith("wifi:") and mode in BAND_MODES:
            out[identity]["band_schema"] = BAND_SCHEMA
    return out


def wifi_adapters(adapters, cfg):
    """Carry explicit intent to the scan owner without rewriting physical capabilities."""
    selected = []
    for adapter in adapters:
        mode = choice(cfg, adapter)
        if mode == "off":
            continue
        if mode in BAND_MODES:
            bands = supported_bands(adapter) if mode == "all" else mode.split("+")
            selected.append(dict(adapter, scan_selection=bands, scan_selection_mode=mode))
        else:
            selected.append(adapter)
    return selected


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
