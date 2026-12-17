"""Quartermaster Nodes: My nodes, a node's details, wireless pairing, and flashing a board."""

import functools
import json
import os
import re
import time

from quartermaster.nodes import flasher
from quartermaster.nodes.esp32 import (CHIP_NAMES, IDENTITY_REVIEW, IDENTITY_SAVE_FAILED, IDENTITY_SAVING,
                                       NEWER, NO_HUB, NOT_ON_HUB, NOT_PLUGGED, OLDER, PAIR_SECONDS,
                                       SCOUT_PLATFORM, UNPLUGGED, chip_of)
from quartermaster.online import updates_check
from quartermaster.system import config, hardware
from quartermaster.ui import icons
from quartermaster.ui.gfx import (AMBER, CONTENT_BOTTOM, FAINT, GOLD, GREEN, LINE, MUTED, RED, SURFACE,
                                  TEXT, W, ago, font)
from quartermaster.ui.screens.base import TOP, ListMixin, Screen, empty_state, plural
from quartermaster.ui.screens.dialogs import Picker, TextInput


BOARD_NAMES = {"stamp-c5": "Stamp-C5", "scout-c5": "Scout Cap"}
BAND_NAMES = {"auto": "All supported", "2.4": "2.4 GHz only", "5": "5 GHz only"}


FOREIGN = {"jcmk": "C5 Wardriver", "jcmk6g": "C5 Wardriver", "piglet": "Piglet"}


# The status light of each board, as #LED takes it, with the name in the list and the short name on the row.
LIGHTS = (("gpio,27,1", "XIAO ESP32-C5", "XIAO"), ("ws2812,27", "ESP32-C5-DevKitC-1", "DevKitC"),
          ("gpio,28", "Stamp-C5", "Stamp-C5"), ("none", "No light", "None"))


CHIP_LIGHTS = {
    "c5": LIGHTS,
    "c3": (("ws2812,8", "ESP32-C3-DevKitM-1", "DevKitM"), ("gpio,8,1", "ESP32-C3 Super Mini", "Mini"),
           ("none", "No light", "None")),
    "c6": (("gpio,15,1", "XIAO ESP32-C6", "XIAO"), ("ws2812,8", "ESP32-C6-DevKitC-1", "DevKitC"),
           ("none", "No light", "None")),
    "s3": (("gpio,21,1", "XIAO ESP32-S3", "XIAO"), ("ws2812,48", "ESP32-S3-DevKitC-1", "DevKitC"),
           ("ws2812,38", "ESP32-S3-DevKitC-1 v1.1", "DevKitC 1.1"), ("none", "No light", "None")),
}


BOOT_HELP = ("XIAO: hold BOOT while you plug it in.", "Stamp-C5: hold G28 to GND while you plug it in.",
             "DevKit: hold BOOT and press RESET.")
SCOUT_BOOT_HELP = ("Keep Scout off the top connector.", "Unplug USB for 5 s, then reconnect.",
                   "Use the Scout's native USB socket.")


@functools.lru_cache(maxsize=3)
def bundled_firmware(profile="standard"):
    """The version of the node firmware that came with Quartermaster."""
    try:
        with open(flasher.manifest_for(profile), encoding="utf-8") as f:
            return str(json.load(f)["version"])
    except (OSError, ValueError, KeyError, TypeError):
        return ""


def foreign(node):
    """The name of the other wardriver firmware a wireless node runs, or ""."""
    return FOREIGN.get(node.get("firmware") or "", "")


def board_name(node):
    board = node.get("board") or ""
    return foreign(node) or BOARD_NAMES.get(board) or CHIP_NAMES[chip_of(board)]


def lights_of(node):
    if node.get("board") == "scout-c5":
        return (("none", "GPIO controls disabled", "None"),)
    return CHIP_LIGHTS[chip_of(node.get("board"))]


def band_choices(node):
    caps = node.get("capabilities", ())
    choices = [("auto", BAND_NAMES["auto"], "Use this node's supported bands")]
    if "wifi24" in caps:
        choices.append(("2.4", BAND_NAMES["2.4"], "Listen on 2.4 GHz channels"))
    if chip_of(node.get("board")) == "c5" and "wifi5" in caps:
        choices.append(("5", BAND_NAMES["5"], "Leave 2.4 GHz to other radios"))
    return choices


def light_name(node):
    if foreign(node):
        return "Its own"
    if not node["led"]:
        return "Not set"
    return next((short for value, _, short in lights_of(node) if value == node["led"]), node["led"])


def default_name(node):
    return "%s %s" % (board_name(node), node["id"][-4:].upper())


def saved_name(node):
    name = default_name(node)
    if len(name) > config.NODE_NAME_MAX:
        name = "%s %s" % (board_name(node).split()[-1], node["id"][-4:].upper())
    return name


def old_firmware(node):
    """True when the firmware that came with Quartermaster is newer than the node's."""
    if foreign(node):
        return False
    if node.get("error") == SCOUT_PLATFORM:
        return False
    newer = scout_firmware_newer if node.get("board") == "scout-c5" else updates_check.newer
    return node["error"] == OLDER or newer(node_firmware(node), node["firmware"] or "")


def scout_firmware_newer(found, current):
    """Order Scout builds numerically, with a final numeric release after previews of that version.

    This is local to the Scout profile; store releases and standard node firmware keep their existing rules.
    Unknown versions cannot establish that an update is newer.
    """
    # GPIO and USB builds are distinct firmware families, not successive revisions.
    gpio = any(isinstance(value, str) and "-scout-gpio" in value for value in (found, current))

    def key(value):
        if not isinstance(value, str):
            return None
        suffix = r"-scout-gpio-exp\.(\d+)" if gpio else r"-scout\.(\d+)"
        preview = re.fullmatch(r"([vV]?\d+\.\d+\.\d+)" + suffix, value.strip())
        if preview:
            epoch, upstream, _ = updates_check.version_key(preview.group(1))
            return epoch, upstream, 0, (int(preview.group(2)),)
        release = None if gpio else updates_check.version_key(value)
        if release is not None:
            epoch, upstream, revision = release
            return epoch, upstream, 1, revision
        return None

    found_key, current_key = key(found), key(current)
    return found_key is not None and current_key is not None and found_key > current_key


def node_profile(node):
    """Use a Scout's existing firmware family for updates, including older GPIO previews."""
    if node.get("board") != "scout-c5":
        return "standard"
    if "-scout-gpio" in (node.get("firmware") or "") or "gpio-flow2" in node.get("capabilities", ()):
        return "scout-gpio"
    return "scout"


def node_firmware(node):
    return bundled_firmware(node_profile(node))


def node_word(node):
    """The word the lists show for a node, and its color."""
    if node.get("error") == SCOUT_PLATFORM:
        return "Unavailable", AMBER
    if node.get("error") in (IDENTITY_REVIEW, IDENTITY_SAVE_FAILED):
        return "Review identity", AMBER
    if node.get("error") == IDENTITY_SAVING:
        return "Saving settings", GOLD
    if node["updating"]:
        return "Updating", GOLD
    if not node["connected"] and node.get("wireless"):
        return ("Waiting", FAINT) if node["error"] == NO_HUB else ("Not heard", FAINT)
    if not node["connected"]:
        return "Not plugged in", FAINT
    if node["error"] == OLDER:
        return "Old firmware", AMBER
    if node["error"] == NEWER:
        return "Newer firmware", AMBER
    if node.get("hub"):
        return ("Hub", GREEN) if node["hub_ready"] else ("Hub", AMBER)
    if node["state"] == "run":
        return "Scanning", GREEN
    if old_firmware(node):
        return "Old firmware", AMBER
    return "Ready", MUTED


def channels_text(node):
    return "ch " + " ".join(str(channel) for channel in node["plan_channels"])


def link_text(node):
    """When a wireless node was last heard and how well the hub hears it."""
    parts = []
    if node["last_heard"] is not None:
        parts.append("heard %s ago" % ago(node["last_heard"]))
    if node.get("link_rssi") is not None:
        parts.append("%d dBm" % node["link_rssi"])
    return "  ".join(parts)


def hub_note(app):
    """A line for the Nodes list about the hub, or None."""
    hub = app.nodes.hub()
    if hub is None:
        return None
    from quartermaster.ui.scout_gpio import recovery_required
    if recovery_required(app, hub):
        return "Scout hub link interrupted. Recovery required.", AMBER
    if not hub["connected"]:
        return "The hub is unplugged. Wireless nodes wait for it.", AMBER
    if hub["error"]:
        return hub["error"], AMBER
    return None


class Nodes(Screen, ListMixin):
    title = "MY NODES"
    VISIBLE = 6

    def __init__(self):
        self.index = self.top = 0

    @staticmethod
    def rows(app):
        found, known = app.nodes.found(), app.nodes.known()
        rows = [("new", node) for node in found] + [("known", node) for node in known]
        if getattr(app, "cardputer", False) is True:
            from quartermaster.ui.scout_gpio import slot_available
            if slot_available(app, found + known):
                rows.insert(0, ("scout-gpio", None))
        hub = app.nodes.hub()
        if hub is not None and hub["ready"]:
            rows.append(("pair", None))
        return rows

    EMPTY = "Plug in an ESP32 board that runs the node firmware. To put the firmware on a board, press OK."

    def choose(self, app, node_id):
        self.index = next((i for i, (_, node) in enumerate(self.rows(app)) if node and node["id"] == node_id),
                          self.index)
        self.clamp(len(self.rows(app)), self.VISIBLE)

    def choose_scout(self, app):
        from quartermaster.ui.scout_gpio import scout_nodes
        rows = self.rows(app)
        ids = {node["id"] for node in scout_nodes(app, [node for _, node in rows if node])}
        expected = getattr(getattr(app, "_scout_profile", None), "expected_factory_id", None)
        wanted = expected if expected in ids else None
        self.index = next((i for i, (kind, node) in enumerate(rows)
                           if kind == "scout-gpio" or node and node["id"] in ids and
                           (wanted is None or node["id"] == wanted)), self.index)
        self.clamp(len(rows), self.VISIBLE)

    @staticmethod
    def scout_hint(app):
        return [("U", "Scout USB")] if getattr(app, "cardputer", False) is True else []

    def hints(self, app):
        rows = self.rows(app)
        if not rows:
            return [("OK", "Flash a node"), *self.scout_hint(app), ("Esc", "Back")]
        self.clamp(len(rows), self.VISIBLE)
        word = {"new": "Add", "pair": "Pair"}.get(rows[self.index][0], "Open")
        selected = rows[self.index][1]
        if selected and selected.get("error") in (IDENTITY_REVIEW, IDENTITY_SAVE_FAILED, IDENTITY_SAVING):
            word = "Review" if rows[self.index][0] == "new" else "Open"
        return [("OK", word), ("F/X", "Move"), *self.scout_hint(app), ("Esc", "Back")]

    def render(self, c, app):
        rows = self.rows(app)
        if not rows:
            empty_state(c, "chip", "No nodes yet", app.nodes.error or self.EMPTY)
            return
        self.clamp(len(rows), self.VISIBLE)
        for row, (kind, node) in enumerate(rows[self.top:self.top + self.VISIBLE]):
            y = TOP + row * 17
            if self.top + row == self.index:
                c.select(y, 15)
            if kind == "scout-gpio":
                from quartermaster.ui.scout_gpio import last_check_word
                word, color = last_check_word(app)
                c.text((11, y + 2), "Scout Cap", font("ui", 10), TEXT, width=130)
                c.text((150, y + 3), "Top connector", font("mono", 8), MUTED, width=80)
                c.text_right(W - 14, y + 2, word, font("ui", 9), color)
                continue
            if kind == "new":
                review = node.get("error") in (IDENTITY_REVIEW, IDENTITY_SAVE_FAILED, IDENTITY_SAVING)
                c.text((11, y + 2), "Identity changed" if review else "New node found", font("bold", 10), GOLD,
                       width=130)
                c.text((150, y + 3), default_name(node), font("mono", 8), MUTED, width=95)
                c.text_right(W - 14, y + 2, "OK to review" if review else "OK to add", font("ui", 9), GOLD)
                continue
            if kind == "pair":
                c.text((11, y + 2), "Add a wireless node", font("ui", 10), GOLD, width=200)
                c.text((W - 18, y), "›", font("bold", 11), FAINT)
                continue
            word, color = node_word(node)
            reconnect = False
            if getattr(app, "cardputer", False) is True:
                from quartermaster.ui.scout_gpio import reconnect_available, recovery_required
                reconnect = reconnect_available(app, node)
                if recovery_required(app, node):
                    word, color = "Interrupted", AMBER
                elif reconnect:
                    word, color = "Disconnected", FAINT
            kind_text = "wireless" if node["wireless"] and not node["port"] else "hub" if node["hub"] else \
                board_name(node) if node["board"] else ""
            if reconnect:
                kind_text = "Top connector"
            c.text((11, y + 2), node["name"], font("ui", 10), TEXT, width=130)
            c.text((150, y + 3), kind_text, font("mono", 8), MUTED, width=80 if reconnect else 95)
            c.text_right(W - 14, y + 2, word, font("ui", 9), color)
        self.scrollbar(c, len(rows), self.VISIBLE, y1=TOP + self.VISIBLE * 17 - 2)
        if rows[self.index][0] == "scout-gpio":
            from quartermaster.ui.scout_gpio import band_label, recovery_required, scan_word
            word, color = scan_word(app)
            note = "%s selected · Scan %s · Open for GPS and link" % (band_label(app), word.lower())
            if recovery_required(app):
                note, color = "Connection interrupted. Recovery required.", AMBER
        else:
            note, color = (app.nodes.error, AMBER) if app.nodes.error else hub_note(app) or \
                ("Up to %d nodes. Each one scans its share of the channels." % config.MAX_TOTAL, FAINT)
            selected = rows[self.index][1]
            if selected and getattr(app, "cardputer", False) is True:
                from quartermaster.ui.scout_gpio import reconnect_available, recovery_required
                if recovery_required(app, selected):
                    note, color = "Connection interrupted. Recovery required.", AMBER
                elif reconnect_available(app, selected):
                    note, color = "Disconnected. Open for Connect C5 and saved settings.", MUTED
        c.text((10, CONTENT_BOTTOM - 13), note, font("ui", 8), color, width=W - 20)

    def handle(self, key, app):
        if key == "U" and not key.repeat and getattr(app, "cardputer", False) is True:
            from quartermaster.ui.scout_usb import ScoutUSB
            app.push(ScoutUSB())
            return True
        rows = self.rows(app)
        self.clamp(len(rows), self.VISIBLE)
        if self.move(key, len(rows), self.VISIBLE):
            return True
        if key == "ENTER" and not rows and not key.repeat:
            app.push(FlashTargets())
            return True
        if key == "ENTER" and rows:
            kind, node = rows[self.index]
            if kind == "scout-gpio":
                if not key.repeat:
                    from quartermaster.ui.scout_gpio import open_gpio
                    open_gpio(app)
                return True
            if kind == "known":
                app.push(NodeDetail(node["id"]))
                return True
            if kind == "pair":
                Pairing.open(app)
                return True
            if node.get("error") in (IDENTITY_REVIEW, IDENTITY_SAVE_FAILED, IDENTITY_SAVING):
                app.review_node_identity(node["id"])
                return True
            if app.add_node(node["id"], saved_name(node)):
                self.choose(app, node["id"])
            return True
        return super().handle(key, app)

    def square(self, ui, c, app):
        """On a square HAT: each node with its state, and under the list what the chosen row does. The small HAT
        keeps the rows for the names and says the state under the list."""
        rows = self.rows(app)
        if not rows:
            y = ui.paragraph(c, "No nodes yet", ui.top + 3, TEXT, face=ui.bold)
            ui.paragraph(c, app.nodes.error or self.EMPTY, y + 3, AMBER if app.nodes.error else MUTED, face=ui.small)
            return "OK flash a node · K2 back"
        self.clamp(len(rows), self.VISIBLE)
        entries = []
        for kind, node in rows:
            if kind == "new":
                review = node.get("error") in (IDENTITY_REVIEW, IDENTITY_SAVE_FAILED, IDENTITY_SAVING)
                entries.append((default_name(node), ("Review" if review else "New") if ui.large else "", GOLD))
            elif kind == "pair":
                entries.append(("Add a wireless node", "", MUTED))
            else:
                entries.append((node["name"],) + (node_word(node) if ui.large else ("", MUTED)))
        kind, node = rows[self.index]
        note = hub_note(app) if kind == "known" and (node["hub"] or node["wireless"]) else None
        word, tint = node_word(node) if kind == "known" and not ui.large and not note else ("", MUTED)
        if kind == "new":
            review = node.get("error") in (IDENTITY_REVIEW, IDENTITY_SAVE_FAILED, IDENTITY_SAVING)
            text, color = ("Identity changed. OK reviews settings." if review else "New node. OK adds it."), GOLD
        elif kind == "pair":
            text, color = "Pair with the hub.", GOLD
        elif note:
            text, color = note
        elif node["plan_channels"]:
            text, color = channels_text(node), MUTED
        else:
            text, color = ("", MUTED) if word else node_word(node)
        lines = len(c.wrap(text, ui.size - 10, ui.small)) if note else 1
        band = max(ui.row + 2, lines * (ui.small.size + 3) + 4)
        ui.rows(c, entries, self.index, bottom=ui.bottom - band)
        y, x = ui.bottom - band + 3, 5
        if note:
            ui.paragraph(c, text, y, color, face=ui.small)
            text = ""
        if word:
            c.text((x, y), word, ui.small, tint)
            x += int(c.text_width(word, ui.small)) + 6
        if text:
            c.text((x, y), text, ui.small, color, width=ui.size - 5 - x)
        action = "review" if kind == "new" and review else {"new": "add", "pair": "pair"}.get(kind, "open")
        return "OK %s · K2 back" % action


class NodeDetail(Screen, ListMixin):
    title = "NODE"
    VISIBLE = 5
    HELP = {"name": "The name shown in lists and on the Hardware screen.",
            "band": "Limit this node's Wi-Fi bands. Other nodes keep their own choices.",
            "ble": "Bluetooth halves the node's time for Wi-Fi.",
            "light": "Which light the board has. Identify needs it.",
            "identify": "Blinks its light for 5 seconds, to tell it from the others.",
            "hub": "Scanner scans devices. Hub links nodes and does not scan.",
            "pair": "Add a wireless node through this hub.",
            "transport": "Queue pressure and record timing on the top-connector link.",
            "connect": "Choose Connect C5 on its page. Settings stay saved.",
            "scout-check": "Check factory firmware. This does not start scanning.",
            "update": "Writes the firmware that came with Quartermaster. Settings stay.",
            "remove": "Quartermaster stops using it. Add it back from My nodes.",
            "forget": "The hub forgets it. Hold BOOT on it for 2 seconds to add it again."}
    STRANDED = "Hold BOOT on it for 2 seconds, then add it from My nodes."
    AGAIN = "It shows up again while pairing is open."
    SHORT = {"hub": "Role", "pair": "Add wireless node", "update": "Update"}

    def __init__(self, node_id):
        self.node_id = node_id
        self.index = self.top = 0

    def node(self, app):
        node = app.nodes.node(self.node_id)
        return node if node["configured"] else None

    @staticmethod
    def actions(node, app=None):
        if node.get("error") == SCOUT_PLATFORM:
            return [("forget" if node["wireless"] else "remove", "Remove", "")]
        air = node["wireless"] and not node["port"]
        actions = [("name", "Name", node["name"])]
        if app is not None and getattr(app, "cardputer", False) is True:
            from quartermaster.ui.scout_gpio import reconnect_available, recovery_required, saved_gpio_available
            if saved_gpio_available(app, node):
                actions.insert(0, ("connect", "Connection status", "Recovery") if recovery_required(app, node) else
                                  ("connect", "Connect C5", "Top connector") if reconnect_available(app, node)
                                  else ("scout-check", "Top connector", "Check"))
        if not node["wireless"] and (node["hub"] or "espnow" in node["capabilities"]):
            actions.append(("hub", "Role", "Hub" if node["hub"] else "Scanner"))
        if node["hub"] and node["hub_ready"]:
            actions.append(("pair", "Add a wireless node", ""))
        if node.get("transport", "").startswith("scout-gpio-"):
            actions.append(("transport", "GPIO link", "Status"))
        if not node["hub"] and not foreign(node):
            actions.append(("ble", "Bluetooth", "On" if node["ble"] else "Off"))
            actions.append(("band", "Wi-Fi bands", BAND_NAMES.get(node.get("wifi_band"), "All supported")))
        if not foreign(node) and node.get("board") != "scout-c5":
            actions.append(("light", "Light", light_name(node)))
            actions.append(("identify", "Identify", "Blink its light"))
        if old_firmware(node) and not air:
            actions.append(("update", "Update firmware", "%s to %s" % (node["firmware"], node_firmware(node))))
        return actions + [("forget" if node["wireless"] else "remove", "Remove", "")]

    def hints(self, app):
        return [("OK", "Change"), ("F/X", "Move"), ("Esc", "Back")]

    def render(self, c, app):
        node = self.node(app)
        if node is None:
            return
        actions = self.actions(node, app)
        self.clamp(len(actions), self.VISIBLE)
        word, color = node_word(node)
        from quartermaster.ui.scout_gpio import recovery_required
        interrupted = recovery_required(app, node)
        if interrupted:
            word, color = "Interrupted", AMBER
        elif any(key == "connect" for key, _, _ in actions):
            word, color = "Disconnected", FAINT
        y0 = TOP - 2
        c.rect((4, y0, W - 4, y0 + 38), fill=SURFACE, radius=5)
        c.text((10, y0 + 2), node["name"], font("bold", 11), TEXT, width=200)
        c.text_right(W - 10, y0 + 3, word, font("ui", 9), color)
        facts, left, tint, right = self.summary(node)
        if interrupted:
            left, tint = "Recovery required", AMBER
        c.text((10, y0 + 16), facts, font("mono", 8), MUTED, width=W - 20)
        c.text_right(W - 10, y0 + 27, right, font("mono", 8), MUTED)
        room = W - 26 - (int(c.text_width(right, font("mono", 8))) if right else 0)
        c.text((10, y0 + 27), left, font("mono", 8), tint, width=room)
        for row, (key, label, value) in enumerate(actions[self.top:self.top + self.VISIBLE]):
            y = y0 + 43 + row * 15
            selected = self.top + row == self.index
            if selected:
                c.select(y - 1, 14)
            c.text((11, y), label, font("ui", 10), RED if key in ("remove", "forget") else TEXT)
            c.text_right(W - 22, y + 1, value, font("mono", 9), GOLD if selected else MUTED)
            c.text((W - 18, y - 1), "›", font("bold", 11), FAINT)
        self.scrollbar(c, len(actions), self.VISIBLE, y0=y0 + 42, y1=y0 + 41 + self.VISIBLE * 15)
        stranded = node["error"] == NOT_ON_HUB and actions[self.index][0] == "forget"
        words = self.HELP[actions[self.index][0]]
        if interrupted and actions[self.index][0] == "connect":
            words = "Recovery is required before reconnecting."
        if foreign(node) and actions[self.index][0] == "forget":
            words = "The hub forgets it. " + self.AGAIN
        lost = self.AGAIN + " Add it from My nodes." if foreign(node) else self.STRANDED
        c.text((10, y0 + 45 + min(len(actions), self.VISIBLE) * 15),
               lost if node["error"] == NOT_ON_HUB and not stranded else words,
               font("ui", 9), AMBER if node["error"] == NOT_ON_HUB and not stranded else MUTED, width=W - 20)

    @staticmethod
    def summary(node):
        """What the card at the top says: the board and firmware, the channels or the trouble with their color, and
        how much it heard."""
        air = node["wireless"] and not node["port"]
        if node["firmware"]:
            kind = ("wireless via %s" % node["via"][-4:].upper() if node.get("via") else "wireless") if air else \
                "hub" if node["hub"] else "on the top port" if node.get("top_port") else \
                "chip %s  %d MB flash" % (node["chip"], node["flash_mb"] or 0)
            facts = "%s  firmware %s  %s" % (board_name(node), node["firmware"], kind)
        else:
            facts = "Not heard since Quartermaster started" if air else "Not seen since Quartermaster started"
        if node["error"] and (node["connected"] or air or node["error"] not in (NOT_PLUGGED, UNPLUGGED)):
            left, tint = node["error"], AMBER
        elif node["hub"] and node["hub_ready"]:
            left, tint = "Hub for %s" % plural(node["wireless_nodes"], "wireless node"), TEXT
        elif node["plan_channels"]:
            left, tint = channels_text(node), TEXT
        elif node.get("in_use") and {"wifi24", "wifi5"} & set(node.get("capabilities", ())):
            left, tint = "No Wi-Fi channels in selected bands", AMBER
        else:
            left, tint = "Channels are shared out when a scan starts", FAINT
        right = []
        if node["connected"] and not node["hub"]:
            right.append("{:,} network{}".format(node["networks"], "" if node["networks"] == 1 else "s"))
        if air:
            right.append(link_text(node))
        elif node["last_heard"] is not None:
            right.append("heard %s ago" % ago(node["last_heard"]))
        right = "  ".join(part for part in right if part) if tint != AMBER else ""
        return facts, left, tint, right

    def square(self, ui, c, app):
        """On a square HAT: the name and state, what it heard or what is wrong, then its settings as a list."""
        node = self.node(app)
        if node is None:
            return "K2 back"
        actions = self.actions(node, app)
        self.clamp(len(actions), len(actions))
        word, color = node_word(node)
        y = ui.top + 2
        c.text_right(ui.size - 5, y + ui.bold.size - ui.small.size, word, ui.small, color)
        c.text((5, y), node["name"], ui.bold, TEXT, width=ui.size - 12 - int(c.text_width(word, ui.small)))
        y += ui.bold.size + 4
        _, left, tint, right = self.summary(node)
        if node["error"] == NOT_ON_HUB:
            left += " " + (self.AGAIN + " Add it from My nodes." if foreign(node) else self.STRANDED)
        if left and left != channels_text(node):
            y = ui.paragraph(c, left, y, tint, end=ui.bottom - ui.row, face=ui.small)
        elif left:
            c.text((5, y), left, ui.small, tint, width=ui.size - 10)
            y += ui.small.size + 3
        if right:
            c.text((5, y), right, ui.small, MUTED, width=ui.size - 10)
            y += ui.small.size + 3
        short = {} if ui.large else self.SHORT
        ui.rows(c, [(short.get(key, label), value, GOLD if self.index == i else MUTED)
                    if key not in ("remove", "forget") else (label, "", RED)
                    for i, (key, label, value) in enumerate(actions)], self.index, start=y + 2)
        return "OK change · K2 back"

    def handle(self, key, app):
        node = self.node(app)
        if node is None:
            return super().handle(key, app)
        actions = self.actions(node, app)
        self.clamp(len(actions), self.VISIBLE)
        if self.move(key, len(actions), self.VISIBLE):
            return True
        if key.name not in ("ENTER", "LEFT", "RIGHT", "SPACE"):
            return super().handle(key, app)
        if key.repeat:
            return True
        action, node_id = actions[self.index][0], self.node_id
        if action in ("connect", "scout-check"):
            if key == "ENTER":
                from quartermaster.ui.scout_gpio import open_gpio
                open_gpio(app)
        elif action == "ble":
            app.nodes.set_ble(node_id, not node["ble"])
        elif action == "band":
            if key != "ENTER":
                return True
            def chosen(value):
                try:
                    app.nodes.set_wifi_band(node_id, value)
                except ValueError as exc:
                    app.toast(str(exc), AMBER)
            app.push(Picker("Node Wi-Fi bands", band_choices(node), node.get("wifi_band", "auto"), chosen))
        elif action == "hub":
            if key == "ENTER":
                app.push(Picker("Node role", [("scanner", "Scanner", "Wi-Fi / Bluetooth scans"),
                                             ("hub", "Hub", "Relays nodes; no local scan")],
                                "hub" if node["hub"] else "scanner",
                                lambda value: self.choose_role(app, node_id, value)))
        elif action == "pair":
            if key == "ENTER":
                Pairing.open(app, node_id)
        elif action == "transport":
            if key == "ENTER":
                from quartermaster.ui.scout_link import ScoutLinkStatus
                app.push(ScoutLinkStatus(node_id))
        elif key != "ENTER":
            return True
        elif action == "name":
            app.push(TextInput("Node name", lambda value: app.nodes.rename(node_id, value), initial=node["name"],
                               hint="Up to %d letters." % config.NODE_NAME_MAX, limit=config.NODE_NAME_MAX))
        elif action == "light":
            current = node["led"] or ("gpio,28" if node["board"] == "stamp-c5" else None)
            app.push(Picker("Its light", [(value, label, "") for value, label, _ in lights_of(node)], current,
                            lambda value: self.set_light(app, node_id, value)))
        elif action == "identify":
            if not node["led"] or node["led"] == "none":
                app.toast("Set its light first", AMBER)
            elif app.nodes.identify(node_id):
                app.toast("Its light blinks for 5 seconds")
            elif node["wireless"] and not node["port"]:
                app.toast("It is not heard right now", AMBER)
            else:
                app.toast("It is not plugged in", AMBER)
        elif action == "update":
            target = next((t for t in flash_targets(app) if t["node"] == node_id), None)
            if target is None and node.get("top_port"):
                app.toast("Plug its USB-C in to update it", AMBER)
            elif target is None:
                app.toast("Plug it in first", AMBER)
            else:
                app.ask_flash(target)
        elif action == "remove":
            waiting = app.nodes.wireless() if node["hub"] else 0
            app.confirm("Remove this node?", "%s is no longer used. Press OK on it in My nodes to add it back.%s"
                        % (node["name"], " " + self.stops(waiting) if waiting else ""),
                        "Remove", lambda: app.remove_node(node_id), danger=True)
        elif action == "forget":
            again = self.AGAIN if foreign(node) else "Hold BOOT on it for 2 seconds to add it again."
            app.confirm("Remove this node?", "The hub forgets %s. %s" % (node["name"], again), "Remove",
                        lambda: app.remove_node(node_id), danger=True)
        return True

    @staticmethod
    def stops(count):
        return "Your %s stop%s until this node is the hub again." % (plural(count, "wireless node"),
                                                                     "s" if count == 1 else "")

    @staticmethod
    def set_light(app, node_id, value):
        def chosen():
            try:
                app.nodes.set_led(node_id, value)
            except ValueError as exc:
                app.toast(str(exc), AMBER)
        if value == "gpio,28":
            app.confirm("Use G28 as its light?", "Only on a Stamp-C5. Its BOOT button then stops working, so holding "
                        "it cannot add the node to a hub again.", "Use G28", chosen)
        else:
            chosen()

    @staticmethod
    def role_context(app, node_id):
        """The hub and membership affected by a role-change confirmation."""
        entries = app.nodes.entries()
        hub = app.nodes.hub()
        return (hub["id"] if hub is not None else None,
                tuple(sorted(entry["id"] for entry in entries if entry.get("wireless"))),
                next((bool(entry.get("last_hub")) for entry in entries if entry["id"] == node_id), False))

    @staticmethod
    def choose_role(app, node_id, value):
        """Use the current role when a picker closes; it may have changed while open."""
        if value not in ("scanner", "hub"):
            return
        on = value == "hub"
        with app.nodes.lock:
            node = app.nodes.node(node_id)
            if not node["configured"] or not any(action[0] == "hub" for action in NodeDetail.actions(node)):
                app.toast("This node's role is unavailable", AMBER)
                return
            if bool(node["hub"]) == on:
                return
            context = NodeDetail.role_context(app, node_id)
            stranded = app.nodes.stranded(node_id) if on else 0
            waiting = app.nodes.wireless() if not on else 0
        apply = lambda: NodeDetail.make_hub(app, node_id, on, expected=context)
        if stranded:
            app.confirm("Move the hub here?", "Your %s must be added again. Hold BOOT on each one for 2 seconds."
                        % plural(stranded, "wireless node"), "Move", apply)
        elif waiting:
            app.confirm("Stop the hub?", NodeDetail.stops(waiting), "Stop", apply)
        else:
            apply()

    @staticmethod
    def make_hub(app, node_id, on=True, *, expected=None):
        try:
            with app.nodes.lock:
                node = app.nodes.node(node_id)
                if not node["configured"] or not any(action[0] == "hub" for action in NodeDetail.actions(node)):
                    app.toast("This node's role is unavailable", AMBER)
                    return
                if bool(node["hub"]) == bool(on):
                    return
                if expected is not None and NodeDetail.role_context(app, node_id) != expected:
                    app.toast("Wireless setup changed. Choose the role again.", AMBER)
                    return
                app.nodes.set_hub(node_id, on)
        except ValueError as exc:
            app.toast(str(exc), AMBER)
            return
        app.toast("Hub role selected" if on else "Scanner role selected")


class Pairing(Screen, ListMixin):
    """Node > My nodes > Add a wireless node. The hub's pairing window stays open while this screen does."""

    title = "ADD A WIRELESS NODE"
    short_title = "ADD WIRELESS"
    VISIBLE = 4

    def __init__(self, hub_id=None):
        self.index = self.top = 0
        self.pending, self.added = set(), []
        self.hub_id, self.bound = hub_id, hub_id is not None
        self.hub_changed = False

    @classmethod
    def open(cls, app, hub_id=None):
        with app.nodes.lock:
            hub = app.nodes.hub()
            if hub is None or (hub_id is not None and hub["id"] != hub_id) or not hub["ready"] or \
                    not app.nodes.pair():
                app.toast("The hub is not ready yet", AMBER)
                return
            selected = hub["id"]
        app.push(cls(selected))

    def hub(self, app):
        hub = app.nodes.hub()
        if not self.bound:
            self.hub_id, self.bound = hub["id"] if hub is not None else None, True
        self.hub_changed = hub is None or hub["id"] != self.hub_id
        return None if self.hub_changed else hub

    def follow(self, app):
        """A node being added shows as added once it is in the settings."""
        names = app.nodes.names()
        if self.hub(app) is None:
            return names
        for node_id in sorted(self.pending & set(names)):
            self.pending.discard(node_id)
            self.added.append(node_id)
        return names

    def rows(self, app, names=None):
        if self.hub(app) is None:
            return []
        names = app.nodes.names() if names is None else names
        return [("join", join) for join in app.nodes.joining() if join["id"] not in self.added] + \
            [("added", {"id": node_id, "name": names[node_id]}) for node_id in self.added if node_id in names]

    def hints(self, app):
        rows = self.rows(app)
        if rows and rows[min(self.index, len(rows) - 1)][0] == "join":
            return [("OK", "Add"), ("F/X", "Move"), ("Esc", "Done")]
        hub = self.hub(app)
        if hub is not None and hub["ready"] and not hub["pairing"]:
            return [("OK", "Pair again"), ("Esc", "Done")]
        return [("Esc", "Done")]

    def render(self, c, app):
        names = self.follow(app)
        hub = self.hub(app)
        left = hub["pairing"] if hub is not None and hub["ready"] else 0
        y0 = TOP - 2
        c.rect((4, y0, W - 4, y0 + 40), fill=SURFACE, radius=5)
        if self.hub_changed:
            first, second, color = "Hub selection changed.", "Go back and open pairing again.", AMBER
        elif hub is None or not hub["connected"]:
            first, second, color = "The hub is unplugged.", "Plug it in to add wireless nodes.", AMBER
        elif not hub["ready"]:
            first, second, color = "Waiting for the hub to answer.", hub["error"] or "This takes a few seconds.", AMBER
        elif left:
            first, second, color = "Hold BOOT on the new node for 2 seconds.", \
                "If its light is set, it blinks fast while it looks.", TEXT
            c.text_right(W - 12, y0 + 5, "%d:%02d" % divmod(left, 60), font("display", 24), GOLD)
        else:
            first, second, color = "Pairing is closed.", "Press OK to open it again.", MUTED
        c.text((10, y0 + 6), first, font("bold", 10), color, width=W - 90)
        c.text((10, y0 + 22), second, font("ui", 9), MUTED, width=W - 90)
        rows = self.rows(app, names)
        self.clamp(len(rows), self.VISIBLE)
        if not rows and left:
            c.text_center(W // 2, y0 + 62, "No new node has asked yet", font("ui", 10), FAINT)
        for row, (kind, item) in enumerate(rows[self.top:self.top + self.VISIBLE]):
            y = y0 + 46 + row * 17
            if self.top + row == self.index:
                c.select(y, 15)
            if kind == "join":
                c.text((11, y + 2), "New wireless node", font("bold", 10), GOLD, width=130)
                c.text((150, y + 3), default_name(item), font("mono", 8), MUTED, width=95)
                c.text_right(W - 14, y + 2, "Adding…" if item["adding"] else "OK to add", font("ui", 9), GOLD)
            else:
                c.text((11, y + 2), item["name"], font("ui", 10), TEXT, width=200)
                c.text_right(W - 14, y + 2, "Added", font("ui", 9), GREEN)
        self.scrollbar(c, len(rows), self.VISIBLE, y0=y0 + 46, y1=y0 + 44 + self.VISIBLE * 17)
        note = hub["note"] if hub is not None else ""
        c.text((10, CONTENT_BOTTOM - 13), note or "The hub takes up to %d wireless nodes." % config.MAX_WIRELESS,
               font("ui", 8), AMBER if note else FAINT, width=W - 20)

    def handle(self, key, app):
        self.follow(app)
        rows = self.rows(app)
        self.clamp(len(rows), self.VISIBLE)
        if self.move(key, len(rows), self.VISIBLE):
            return True
        if key != "ENTER":
            return super().handle(key, app)
        if key.repeat:
            return True
        with app.nodes.lock:
            hub = self.hub(app)
            if hub is None:
                app.toast("Hub selection changed. Open pairing again.", AMBER)
                return True
            if rows and rows[self.index][0] == "join":
                join = rows[self.index][1]
                if join["adding"]:
                    return True
                name = saved_name(join)
                try:
                    sent = app.nodes.admit(join["id"], name)
                except ValueError as exc:
                    app.toast(str(exc), AMBER)
                    return True
                if sent:
                    self.pending.add(join["id"])
                else:
                    app.toast("The hub is not ready yet", AMBER)
            elif hub["ready"] and not hub["pairing"]:
                app.nodes.pair(PAIR_SECONDS)
        return True

    def closed(self, app):
        with app.nodes.lock:
            if self.hub(app) is not None:
                app.nodes.pair(0)

    def square(self, ui, c, app):
        """On a square HAT: what to do now with the time left, then the nodes that asked and the ones added."""
        names = self.follow(app)
        hub = self.hub(app)
        left = hub["pairing"] if hub is not None and hub["ready"] else 0
        if self.hub_changed:
            first, color = "Hub selection changed. Go back and open pairing again.", AMBER
        elif hub is None or not hub["connected"]:
            first, color = "The hub is unplugged. Plug it in to add wireless nodes.", AMBER
        elif not hub["ready"]:
            first, color = "Waiting for the hub to answer.", AMBER
        elif left:
            first, color = "Hold BOOT on the new node for 2 seconds.", TEXT
        else:
            first, color = "Pairing is closed. Press OK to open it again.", MUTED
        note = hub["note"] if hub is not None else ""
        if note and left:
            first, color, note = note, AMBER, ""
        y = ui.top + 3
        if left:
            clock = "%d:%02d" % divmod(left, 60)
            c.text_right(ui.size - 5, y, clock, ui.bold, GOLD)
            y = ui.paragraph(c, first, y + ui.bold.size + 4, color, face=ui.small)
        else:
            y = ui.paragraph(c, first, y, color, face=ui.small)
        if hub is not None and hub["connected"] and not hub["ready"] and hub["error"]:
            y = ui.paragraph(c, hub["error"], y + 2, MUTED, face=ui.small)
        end = ui.bottom
        if note:
            end -= len(c.wrap(note, ui.size - 10, ui.small)) * (ui.small.size + 3) + 4
            ui.paragraph(c, note, end + 4, AMBER, face=ui.small)
        rows = self.rows(app, names)
        self.clamp(len(rows), len(rows))
        if rows and end - y - 2 >= ui.row:
            ui.rows(c, [(default_name(item), "Adding…" if item["adding"] else "New", GOLD) if kind == "join"
                        else (item["name"], "Added", GREEN) for kind, item in rows], self.index, start=y + 2,
                    bottom=end)
        elif left:
            ui.paragraph(c, "No new node has asked yet.", y + 4, FAINT, end=end, face=ui.small)
        return " · ".join("%s %s" % ("K2" if key == "Esc" else key, label.lower()) for key, label in self.hints(app)
                          if key in ("OK", "Esc"))


def flash_targets(app):
    """What can be flashed: the nodes plugged in, then the ports of ESP32-C5 boards that run no node firmware."""
    ports = {port["real"]: port for port in app.hw.serial_ports}
    targets = []
    detected = getattr(app.nodes, "detected", app.nodes.found)
    for node in app.nodes.known() + detected():
        if not node["connected"] or not node["port"] or node.get("top_port"):
            continue
        port = ports.pop(os.path.realpath(node["port"]), None)
        if node.get("board") == "scout-c5" and getattr(app, "cardputer", False) is not True:
            continue
        targets.append({"node": node["id"], "path": node["port"],
                        "native": port["native"] if port else node.get("board") != "scout-c5",
                        "title": node["name"] if node["configured"] else default_name(node),
                        "detail": "%s to %s" % (node["firmware"], node_firmware(node)) if old_firmware(node)
                        else "Up to date", "mode": "update", "configured": node["configured"],
                        "profile": node_profile(node),
                        "expected_chip": "esp32" + chip_of(node.get("board"))})
    gps = app.cfg.get("gps_source", "auto")
    gps = os.path.realpath(gps) if gps.startswith("/") else None
    for port in ports.values():
        if hardware.port_mark(port["real"]) in ("gps", "node", "dragon") or port["real"] == gps:
            continue
        targets.append({"node": None, "path": port["path"], "native": port["native"],
                        "title": "%s on %s" % ("ESP32" if port["native"] else "USB serial", port["name"]),
                        "detail": "No node firmware", "mode": "first", "configured": False})
    return targets


def boot_help(c, y, color=MUTED, lines=BOOT_HELP):
    for i, line in enumerate(lines):
        c.text((10, y + i * 12), line, font("ui", 9), color, width=W - 20)


class FlashTargets(Screen, ListMixin):
    title = "FLASH A NODE"
    VISIBLE = 5

    def __init__(self):
        self.index = self.top = 0

    def hints(self, app):
        if app.flash_blocked() or not flash_targets(app):
            return [("Esc", "Back")]
        return [("OK", "Flash"), ("F/X", "Move"), ("Esc", "Back")]

    def render(self, c, app):
        blocked = app.flash_blocked()
        if blocked:
            empty_state(c, "chip", blocked, "Flashing restarts the board and takes over its port, so it cannot "
                                            "happen while Quartermaster scans.")
            return
        targets = flash_targets(app)
        if not targets:
            icons.draw(c, "chip", W // 2 - 12, TOP + 2, 24, LINE)
            c.text_center(W // 2, TOP + 30, "No board found", font("bold", 12), TEXT)
            c.text_center(W // 2, TOP + 47, "Plug in an ESP32 board. If it does not show up:", font("ui", 9), MUTED)
            boot_help(c, TOP + 65, FAINT)
            return
        self.clamp(len(targets), self.VISIBLE)
        for row, target in enumerate(targets[self.top:self.top + self.VISIBLE]):
            y = TOP + row * 17
            if self.top + row == self.index:
                c.select(y, 15)
            c.text((11, y + 2), target["title"], font("ui", 10), TEXT, width=170)
            c.text_right(W - 14, y + 3, target["detail"], font("mono", 9),
                         AMBER if target["detail"] not in ("Up to date", "No node firmware") else MUTED)
        self.scrollbar(c, len(targets), self.VISIBLE, y1=TOP + self.VISIBLE * 17 - 2)
        c.text((10, CONTENT_BOTTOM - 25), "First install erases the board. Update keeps its settings.",
               font("ui", 8), FAINT, width=W - 20)
        version = bundled_firmware(targets[self.index].get("profile", "standard"))
        c.text((10, CONTENT_BOTTOM - 13), "Firmware %s came with Quartermaster." % version, font("ui", 8), FAINT,
               width=W - 20)

    def handle(self, key, app):
        targets = [] if app.flash_blocked() else flash_targets(app)
        self.clamp(len(targets), self.VISIBLE)
        if self.move(key, len(targets), self.VISIBLE):
            return True
        if key == "ENTER" and targets:
            app.ask_flash(targets[self.index])
            return True
        return super().handle(key, app)

    def square(self, ui, c, app):
        """On a square HAT: the boards to flash, and under the list what the chosen one runs now."""
        blocked = app.flash_blocked()
        if blocked:
            y = ui.paragraph(c, blocked, ui.top + 3, AMBER, face=ui.bold)
            ui.paragraph(c, "Flashing restarts the board, so it waits until the scan stops.", y + 3, MUTED,
                         face=ui.small)
            return "K2 back"
        targets = flash_targets(app)
        if not targets:
            y = ui.paragraph(c, "No board found", ui.top + 3, TEXT, face=ui.bold)
            ui.paragraph(c, "Plug in an ESP32 board. If it does not show up: " + " ".join(BOOT_HELP), y + 3, MUTED,
                         face=ui.small)
            return "K2 back"
        self.clamp(len(targets), self.VISIBLE)
        band = ui.row + 2
        ui.rows(c, [target["title"] for target in targets], self.index, bottom=ui.bottom - band)
        detail = targets[self.index]["detail"]
        c.text((5, ui.bottom - band + 3), detail, ui.small,
               MUTED if detail in ("Up to date", "No node firmware") else AMBER, width=ui.size - 10)
        return "OK flash · K2 back"


class Flashing(Screen):
    title = "FLASHING"
    refresh = 0.25
    PERMANENT = (flasher.NOT_C5, flasher.TOO_BIG, flasher.DAMAGED, flasher.NO_SERIAL, flasher.DRAGON,
                 flasher.GPS_PORT, flasher.SCOUT_USB, flasher.SCOUT_PROFILE, SCOUT_PLATFORM)
    PERMANENT_LIKE = tuple(re.compile(re.escape(words).replace("%s", ".+").replace("%d", "[0-9]+"))
                           for words in (flasher.LOCKED, flasher.EARLY, flasher.NEWER, flasher.SMALL, flasher.NO_BUILD,
                                         flasher.CHIP_MISMATCH, flasher.SECURE_BOOT, flasher.ENCRYPTED))

    COMEBACK = 30.0

    def __init__(self, job, before=()):
        self.job, self.before = job, set(before)
        self.done_at = None

    def offer(self, app):
        """What the screen offers once a board that is not added yet is flashed: ("add", the node) once it is back
        as a node, ("wait", None) for the first seconds, then ("late", None). ("", None) otherwise, as when it comes
        back as a node that is in My nodes."""
        job = self.job
        if job.state != "done":
            return "", None
        real = os.path.realpath(job.path) if job.path else ""

        def expected_profile(node):
            profile = job.target.get("profile")
            return profile not in flasher.SCOUT_PROFILES or node.get("board") == "scout-c5" and \
                node_profile(node) == profile

        def flashed(node):
            return expected_profile(node) and (node["id"] == job.target["node"] or
                                               real and node["port"] and os.path.realpath(node["port"]) == real)
        for node in app.nodes.known():
            if node["connected"] and flashed(node):
                if node.get("error") in (IDENTITY_REVIEW, IDENTITY_SAVE_FAILED):
                    return "review", node
                return "", None
        found = app.nodes.found()
        for node in found:
            if flashed(node):
                if node.get("error") in (IDENTITY_REVIEW, IDENTITY_SAVE_FAILED):
                    return "review", node
                if node.get("error") == IDENTITY_SAVING:
                    return "saving", node
                return "add", node
        if self.done_at is None:
            self.done_at = time.monotonic()
            self.before.update(node["id"] for node in found)
        fresh = [node for node in found if node["id"] not in self.before and expected_profile(node)]
        if len(fresh) == 1 and job.target["node"] is None:
            return "add", fresh[0]
        return ("late" if time.monotonic() - self.done_at > self.COMEBACK else "wait"), None

    def boot_steps(self):
        return SCOUT_BOOT_HELP if self.job.target.get("profile") in flasher.SCOUT_PROFILES else BOOT_HELP

    def error_text(self):
        if self.job.target.get("profile") in flasher.SCOUT_PROFILES and self.job.error == flasher.NO_ANSWER:
            return "Scout did not answer over native USB."
        return self.job.error

    def permanent(self):
        """A failure that trying again on the same board cannot mend."""
        error = self.job.error or ""
        return error in self.PERMANENT or any(words.fullmatch(error) for words in self.PERMANENT_LIKE)

    def hints(self, app):
        if self.job.state == "failed" and self.job.error == flasher.LAYOUT and self.job.mode != "first":
            return [("OK", "First install"), ("Esc", "Back")]
        if self.job.state == "failed" and self.permanent():
            return [("Esc", "Back")]
        if self.job.state == "failed":
            return [("OK", "Try again"), ("Esc", "Back")]
        if self.job.state == "done":
            kind, _ = self.offer(app)
            if kind == "add":
                return [("OK", "Add it"), ("Esc", "Not now")]
            if kind:
                return [("OK", "Back")] if self.job.target["configured"] else [("OK", "My nodes"), ("Esc", "Back")]
            return [("OK", "Done")]
        return []

    def words(self, app):
        """The lines under the bar, with their colors, while it flashes and once it is done."""
        job = self.job
        if job.state == "done":
            kind, node = self.offer(app)
            if kind == "review":
                return [("Firmware verified. Identity needs review.", AMBER),
                        ("Saved node settings kept. Check My nodes.", MUTED)]
            if kind == "saving":
                return [("Firmware verified. Saving node identity…", GOLD)]
            if kind == "add":
                return [("Done. It is back as a node: %s." % default_name(node), GREEN),
                        ("Press OK to add it to My nodes.", TEXT)]
            if kind == "late" or (kind == "wait" and job.restart_needed):
                restart = "Unplug Scout USB for 5 s, then reconnect." if job.target.get("profile") in flasher.SCOUT_PROFILES else \
                    "Press RESET with BOOT released, or reconnect the board."
                return [("Firmware verified. Node has not started.", AMBER),
                        (restart, MUTED)]
            if kind == "wait":
                return [("Firmware verified.", GREEN), ("Waiting for the node to start…", MUTED)]
            return [("Done. The node is back.", GREEN)]
        if job.state == "writing":
            return [("Writing the firmware. This takes about a minute.", MUTED), ("Do not unplug the board.", AMBER)]
        if job.waiting:
            return [("Waiting for the port…", MUTED), ("It is busy for a moment.", FAINT)]
        return [("Getting the board ready…", MUTED), ("Do not unplug the board.", AMBER)]

    def render(self, c, app):
        job = self.job
        c.text((10, TOP), job.target["title"], font("bold", 12), GOLD, width=W - 20)
        what = "Update to firmware %s" if job.mode == "update" else "First install of firmware %s"
        c.text((10, TOP + 17), what % bundled_firmware(job.target.get("profile", "standard")), font("ui", 9), MUTED,
               width=W - 20)
        bar = (10, TOP + 36, W - 52, TOP + 46)
        if job.state == "failed":
            c.text((10, TOP + 34), "Failed: %s" % job.stage, font("bold", 11), RED, width=W - 20)
            lines = c.wrap(self.error_text(), W - 20, font("ui", 9))[:3]
            for i, line in enumerate(lines):
                c.text((10, TOP + 50 + i * 12), line, font("ui", 9), TEXT)
            if job.needs_boot:
                boot_help(c, TOP + 54 + len(lines) * 12, lines=self.boot_steps())
            return
        done = job.state == "done"
        c.progress(bar, 1.0 if done else job.fraction, GREEN if done else GOLD)
        c.text_right(W - 10, TOP + 35, "%d %%" % round(100 * (1.0 if done else job.fraction)), font("bold", 10),
                     GREEN if done else GOLD)
        for i, (line, color) in enumerate(self.words(app)):
            c.text((10, TOP + 56 + i * 13), line, font("ui", 9), color, width=W - 20)

    def square(self, ui, c, app):
        """On a square HAT: the board, the bar and the same words, wrapped to the screen. The stick scrolls what
        went wrong when it is too long."""
        job = self.job
        y = ui.paragraph(c, job.target["title"], ui.top + 3, GOLD, face=ui.bold)
        if job.state == "failed":
            y = ui.paragraph(c, "Failed: %s" % job.stage, y + 2, RED, face=ui.bold) + 1
            parts = [(self.error_text(), TEXT)] + ([(" ".join(self.boot_steps()), MUTED)] if job.needs_boot else [])
            lines = [(line, color) for text, color in parts for line in c.wrap(text, ui.size - 10, ui.small)]
            height = ui.small.size + 3
            visible = max(1, (ui.bottom - y) // height)
            ui.detail_line = max(0, min(ui.detail_line, len(lines) - visible))
            if len(lines) > visible:
                track = visible * height
                c.line((ui.size - 1, y + ui.detail_line * track // len(lines), ui.size - 1,
                        y + (ui.detail_line + visible) * track // len(lines)), fill=GOLD)
            for line, color in lines[ui.detail_line:ui.detail_line + visible]:
                c.text((5, y), line, ui.small, color)
                y += height
        else:
            done = job.state == "done"
            high = 8 if ui.large else 6
            c.progress((5, y + 4, ui.size - 6, y + 4 + high), 1.0 if done else job.fraction, GREEN if done else GOLD)
            y += high + 8
            for line, color in self.words(app):
                y = ui.paragraph(c, line, y + 1, color, face=ui.small)
        return " · ".join("%s %s" % ("K2" if key == "Esc" else key, label.lower()) for key, label in self.hints(app)
                          if key in ("OK", "Esc")) or "Wait until it is done"

    def handle(self, key, app):
        state, job = self.job.state, self.job
        if state == "done" and key == "ENTER" and not key.repeat:
            kind, node = self.offer(app)
            if kind == "add":
                if app.add_node(node["id"], saved_name(node)):
                    app.open_nodes(node["id"])
            elif kind and not job.target["configured"]:
                app.open_nodes()
            else:
                app.pop()
            return True
        if state == "failed" and key == "ENTER" and job.error == flasher.LAYOUT and job.mode != "first":
            words = " ".join(part for part in ("This erases the board and its settings.",
                                               app.pairing_lost(job.target["node"])) if part)
            app.confirm("Install from scratch?", words, "Install", lambda: app.retry_flash(job, "first"), danger=True)
        elif state == "failed" and key == "ENTER" and not self.permanent():
            app.retry_flash(self.job)
        elif state in ("done", "failed") and key in ("ENTER", "ESC", "BACKSPACE"):
            app.pop()
        elif state not in ("done", "failed") and key in ("ESC", "BACKSPACE"):
            app.toast("Wait until it is done. Do not unplug the board.", AMBER)
        else:
            return False
        return True
