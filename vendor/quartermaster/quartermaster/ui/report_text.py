"""Display-only translations of app-generated saved-log summaries."""

from quartermaster.system.language import message as ui_message
from quartermaster.ui.status_text import status_message

SECURITY_NAMES = {
    "OPEN": ui_message("Open"), "WEP": "WEP", "WPA": "WPA", "WPA2": "WPA2",
    "WPA2/3": "WPA2/WPA3", "WPA3": "WPA3", "OWE": ui_message("Enhanced Open"),
    "EAP": ui_message("Enterprise"),
}

VERDICTS = (
    ui_message("Well protected: modern encryption almost everywhere."),
    ui_message("Mostly sound: WPA2 dominates, with few weak spots."),
    ui_message("Mixed: a real share of networks is open or poorly set up."),
    ui_message("Weak: many networks are open, outdated or leaking WPS."),
    ui_message("Exposed: most of what was heard has little or no protection."),
)

FINDINGS = (
    ui_message("%s network still uses WEP or first-generation WPA, which can be broken."),
    ui_message("%s networks still use WEP or first-generation WPA, which can be broken."),
    ui_message("%s of %s network (%d%%) has no password."),
    ui_message("%s of %s networks (%d%%) has no password."),
    ui_message("%s of %s network (%d%%) have no password."),
    ui_message("%s of %s networks (%d%%) have no password."),
    ui_message("%s network advertises WPS, which is often left open to PIN guessing."),
    ui_message("%s networks advertise WPS, which is often left open to PIN guessing."),
    ui_message("%s network still offers only the old TKIP cipher."),
    ui_message("%s networks still offer only the old TKIP cipher."),
    ui_message("%d%% of networks offer WPA3 or Enhanced Open."),
    ui_message("%s hidden network (no name broadcast)."),
    ui_message("%s hidden networks (no name broadcast)."),
    ui_message("%s network on 6 GHz (Wi-Fi 6E or 7)."),
    ui_message("%s networks on 6 GHz (Wi-Fi 6E or 7)."),
    ui_message("Busiest minute: %s new devices at %s."),
    ui_message("This file holds more devices than a log can. The rest was left out."),
)


def verdict_text(value):
    return status_message(value, VERDICTS)


def finding_text(value):
    return status_message(value, FINDINGS)
