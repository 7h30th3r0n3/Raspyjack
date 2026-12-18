"""The selected top connector adapter, its shared pins and deliberate power control."""


from quartermaster.system.language import message as ui_message
from quartermaster.system.topboard import BOARDS, MODULES
from quartermaster.ui.gfx import AMBER, GOLD, MUTED, RED, TEXT, W, font
from quartermaster.ui.screens.base import TOP, Screen
from quartermaster.ui.screens.dialogs import Confirm


class TopBoardStatus(Screen):
    title = "TOP BOARD"
    refresh = 1.0

    def hints(self, app):
        if not app.top_board.active:
            return [("Esc", ui_message("Back"))]
        return [("P", "Power"), ("R", "Retry setup"), ("Esc", ui_message("Back"))]

    def render(self, c, app):
        board = app.top_board
        status = board.status()
        pending = app.cfg.get("top_board", "standard")
        pending_module = app.cfg.get("top_module", "none")
        c.text((10, TOP), "Active: " + board.label, font("bold", 12), GOLD)
        next_board = dict(BOARDS).get(pending, "Standard")
        changed = pending != board.selected or (pending != "palpack" and pending_module != board.module)
        next_module = "USB + GPS" if pending == "palpack" else dict(MODULES).get(pending_module, "None")
        next_text = "Next: %s / %s" % (next_board, next_module) if changed else \
                    "Selected manually; not detected"
        c.text((10, TOP + 19), next_text, font("ui", 10), AMBER if changed else MUTED)
        if board.active:
            c.text((10, TOP + 36), "Route: %s    5 V: %s" % (status["route"], status["power"]), font("ui", 11), TEXT)
            if board.gps_enabled:
                data = "C5 via USB; GPS via GPIO UART"
            elif board.node_enabled:
                nodes = app.nodes.known() + app.nodes.found()
                connected = any(node.get("top_port") and node.get("connected") for node in nodes)
                state = "Power off" if status["power"] == "Off" else ui_message("Connected") if connected else "Waiting for reply"
                data = "C5 Node 921600: " + state
            else:
                data = "Module data: not enabled"
            c.text((10, TOP + 55), data, font("bold", 10), AMBER)
            paused = "LoRa cap, Stamp UART and top USB paused" if board.gps_enabled else \
                     "Top USB, LoRa cap and Cap/Grove GPS paused"
            c.text((10, TOP + 73), paused, font("ui", 9), MUTED)
            note = status["error"] or (app.nodes.top_error if board.node_enabled and status["power"] != "Off" else "")
            note = note or ("USB may still supply power. Verify jumper and 5 V wiring; see the PALPack guide."
                            if board.gps_enabled else
                            "Open Node > My nodes to add the C5. Shut down before changing boards." if board.node_enabled
                            else "Verify module wiring before power. Shut down before fitting or removing boards.")
        else:
            c.text((10, TOP + 39), "Existing USB, LoRa cap and GPS settings apply.", font("ui", 10), TEXT)
            note = "Choose Top board in Settings, then relaunch. Shut down before fitting or removing boards."
        for index, line in enumerate(c.wrap(note, W - 20, font("ui", 10))[:3]):
            c.text((10, TOP + 91 + 12 * index), line, font("ui", 10), RED if status["error"] else MUTED)

    def handle(self, key, app):
        if key in ("P", "R") and not key.repeat and app.top_board.active:
            if key == "R":
                app.top_board_power(None)
            elif app.top_board.status()["power"] == "Off":
                app.push(Confirm("POWER TOP BOARD?", "Only power a module whose wiring and supply you verified. "
                                 + ("PALPack: GPS-to-host only. Isolate C5 UART and verify USB/header power."
                                    if app.top_board.gps_enabled else
                                    "Quartermaster Node firmware is required." if app.top_board.node_enabled else
                                    "Module data remains disabled."), "Power on", lambda: app.top_board_power(True)))
            else:
                app.top_board_power(False)
            return True
        return super().handle(key, app)
