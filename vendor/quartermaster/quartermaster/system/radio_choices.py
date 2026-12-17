"""Optional choices for physical host radios. An absent choice preserves automatic behavior."""

import re

BANDS = ("2.4", "5", "6")
WIFI_MODES = ("2.4", "5", "6", "2.4+5", "2.4+6", "5+6", "off")
BT_MODES = ("selected", "off")
MAX_RADIOS = 32
_ID = re.compile(r"(?:wifi|bt):[0-9a-f]{32}")


def entries(value):
    """Bounded, validated preferences; Auto is represented by no entry."""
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
    supported = set(radio.get("bands") or ())
    if "freqs" in radio:
        supported &= {frequency_band(freq) for freq in radio["freqs"] or ()}
    return [("auto", "Auto (no limit)", "No per-radio limit")] + [
        (mode, label(mode) + (" only" if "+" not in mode else ""),
         "Scan both bands" if "+" in mode else "Scan one band") for mode in WIFI_MODES if mode != "off"
        and set(mode.split("+")) <= supported and
        (radio.get("external") or set(mode.split("+")) == set(radio.get("bands") or ()))
    ] + [("off", "Disabled", "Skip this adapter")]


def changed(cfg, radio, mode):
    identity = radio.get("radio_id")
    if not isinstance(identity, str) or not _ID.fullmatch(identity):
        raise ValueError("This radio has no stable identity yet")
    if radio.get("identity_ambiguous") and mode != "auto":
        raise ValueError("Two radios share this identity. Unplug the duplicate before assigning.")
    allowed = [item[0] for item in wifi_options(radio)] if identity.startswith("wifi:") else ["auto", *BT_MODES]
    if mode not in allowed:
        raise ValueError("Choose a band this radio supports")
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


def needs_helper(cfg):
    return any(identity.startswith("wifi:") and item["mode"] != "off"
               for identity, item in entries(cfg.get("radio_assignments")).items())


def wifi_adapters(adapters, cfg):
    """Apply optional limits without changing the discovery records or the existing default path."""
    out = []
    for adapter in adapters:
        mode = choice(cfg, adapter)
        if mode == "off":
            continue
        if mode == "auto":
            out.append(adapter)
            continue
        if adapter.get("identity_ambiguous"):
            out.append(dict(adapter, scan_choice=mode, scan_freqs=[], bands=[], scan_bands=[],
                            scan_error="Saved radio identity is shared by two devices. Check Radio assignments."))
            continue
        supported = set(adapter.get("bands") or ())
        bands = [band for band in BANDS if band in supported and band in mode.split("+")]
        frequencies = [freq for freq in adapter.get("freqs") or () if frequency_band(freq) in bands]
        restricted = set(bands) != supported or not supported
        # Both the managed scanner and full-channel USB monitor planner enforce this limit.
        selected = dict(adapter, scan_choice=mode, scan_bands=bands, bands=bands,
                        scan_freqs=frequencies if restricted else None)
        if not bands or (not frequencies and (restricted or "freqs" in adapter)):
            selected["scan_error"] = "No enabled channels for the selected bands"
        elif restricted and not adapter.get("external"):
            selected["scan_error"] = "Partial band assignments need a USB Wi-Fi adapter"
        out.append(selected)
    return out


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
