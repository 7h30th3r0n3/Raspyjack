"""Translate the application's square-screen control hints, never device data.

Key names are selected before translating action words. This keeps HAT long-press
and handheld button labels independent of a language's word order.
"""

from quartermaster.system.language import join_messages, message as ui_message


_ACTIONS = {
    "actions": ui_message("Actions").lower(), "add": ui_message("Add").lower(),
    "back": ui_message("Back").lower(), "change": ui_message("Change").lower(),
    "check": ui_message("Check").lower(), "choose": ui_message("Choose").lower(),
    "close": ui_message("Close").lower(), "confirm": ui_message("Confirm").lower(),
    "details": ui_message("Details").lower(), "device": ui_message("Device").lower(),
    "exit": ui_message("Exit").lower(), "find": ui_message("Find").lower(),
    "flash": ui_message("Flash").lower(), "flash a node": ui_message("Flash a node").lower(),
    "home": ui_message("Home").lower(), "join": ui_message("Join").lower(),
    "keyboard": ui_message("Keyboard").lower(), "keys": ui_message("Keys").lower(),
    "listen": ui_message("Listen").lower(),
    "menu": ui_message("Menu").lower(), "move": ui_message("Move").lower(),
    "on/off": ui_message("On/off").lower(), "open": ui_message("Open").lower(),
    "pair": ui_message("Pair").lower(), "play": ui_message("Play").lower(),
    "positions": ui_message("Positions").lower(), "quit": ui_message("Quit").lower(),
    "remove": ui_message("Remove").lower(), "save": ui_message("Save").lower(),
    "scroll": ui_message("Scroll").lower(), "select": ui_message("Select").lower(),
    "site": ui_message("Site").lower(), "start": ui_message("Start").lower(),
    "stop": ui_message("Stop").lower(), "test": ui_message("Test").lower(),
    "toggle": ui_message("Toggle").lower(), "tone": ui_message("Tone").lower(),
    "type": ui_message("Type").lower(), "watch list": ui_message("Watch list").lower(),
    "sign in": ui_message("Sign in").lower(), "add key": ui_message("Add key").lower(),
}
_KEYS = frozenset(("OK", "K1", "K2", "K3", "A", "B", "X", "↕", "↔", "↓", "Up/down"))


def control_words(text, *, handheld=False):
    """Apply physical key wording to a known UI hint or instruction."""
    if handheld:
        return text.replace("OK ", "A ").replace("K1", "A").replace("K2", "B").replace("K3", "X")
    return text.replace("K3 actions", "Hold K3")


def footer_words(text, *, handheld=False):
    """Localize an explicitly bounded control vocabulary after key remapping.

    A caller may supply an already marked, compound hint. Unknown hints retain
    that original message, including its own translation and any substitutions.
    This helper is only for the app-owned footer, not received or stored text.
    """
    if not isinstance(text, str):
        return text
    source = control_words(str.__str__(text), handheld=handheld)
    parts = []
    for part in source.split(" · "):
        if part in _KEYS or part == "":
            parts.append(part)
        elif part == "Hold K3":
            parts.append(ui_message("Hold %s") % "K3")
        elif part == "Pan with stick":
            parts.append(ui_message("Pan with stick"))
        else:
            key, separator, action = part.partition(" ")
            if not separator or key not in _KEYS or action not in _ACTIONS:
                return control_words(text, handheld=handheld)
            shown_key = ui_message("Up/down") if key == "Up/down" else key
            parts.append(shown_key + " " + _ACTIONS[action])
    return join_messages(" · ", parts)
