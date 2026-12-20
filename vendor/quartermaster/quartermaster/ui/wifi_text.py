"""Wi-Fi display hints, kept separate from observed SSIDs and exported records."""

from quartermaster.system.language import message as ui_message


def network_title(name, previous_name, address):
    """An observed name wins; a remembered name is explicitly historical."""
    if name:
        return name
    if previous_name:
        return ui_message("Previously: %s") % previous_name
    # A short AP identifier distinguishes unnamed rows without guessing an SSID.
    suffix = ":".join(str(address or "").upper().split(":")[-3:])
    return ui_message("Hidden %s") % suffix if suffix else ui_message("(hidden network)")


def radio_details(band, channel, security, rssi):
    """Compact factual details; no lookup, inference of identity, or file access."""
    signal = "%s dBm" % rssi if rssi is not None else "? dBm"
    return "%sG ch%s %s %s" % (band or "?", channel or "?", security or "?", signal)
