"""The boot animation's screen and the menu."""

import time

from quartermaster.system.language import message as ui_message
from quartermaster.system import faults
from quartermaster.ui import icons, splash
from quartermaster.ui.gfx import (AMBER, FAINT, GOLD, GREEN, LINE, MUTED, RED, SURFACE, SURFACE_2,
                                  TEXT, W, clock, font)
from quartermaster.ui.screens.base import TOP, Screen, plural


class Splash(Screen):
    chrome = False
    refresh = splash.FRAME

    def __init__(self, intro=None):
        self.started, self.intro, self.failed = None, intro, False

    def hints(self, app):
        return []

    def take_over(self):
        """The intro drew the animation while the app loaded: stop it, and carry on from where it got to."""
        intro, self.intro = self.intro, None
        if intro is not None:
            self.started = intro.stop()

    def render(self, c, app):
        if self.started is None:
            self.take_over()
        try:
            if self.started is None:
                splash.warm()
                self.started = time.monotonic()
            c.image.paste(splash.frame(min(1.0, (time.monotonic() - self.started) / splash.SECONDS)), (0, 0))
        except Exception:
            faults.note("Boot animation")
            self.failed = True

    def done(self):
        return self.failed or self.started is not None and \
            time.monotonic() - self.started >= splash.SECONDS + splash.HOLD

    def handle(self, key, app):
        app.pop()
        return True

    def closed(self, app):
        self.take_over()


class Home(Screen):
    title = "QUARTERMASTER"
    TILES = [("W", ui_message("Wardrive"), "wifi"), ("R", ui_message("Recon"), "eye"), ("L", ui_message("Logs"), "folder"), ("A", ui_message("Radio"), "tower"),
             ("H", ui_message("Hardware"), "chip"), ("S", ui_message("Settings"), "sliders"), ("T", ui_message("Stats"), "podium"),
             ("N", ui_message("Node"), "node")]
    COLUMNS = 4
    ICON, LOGO = 18, 26

    def __init__(self):
        self.index = 0

    def hints(self, app):
        return [("OK", ui_message("Open")), ("Space", ui_message("Stop wardrive") if app.wardriving else ui_message("Start wardrive")), (ui_message("Letter"), ui_message("Jump"))]

    def subtitle(self, label, app):
        if label == "Wardrive":
            if app.wardriving:
                if app.drive.waiting:
                    return ui_message("No fix yet"), AMBER
                return ui_message("REC ") + clock(app.drive.elapsed()), RED
            radios = len(app.hw.adapters) + len(app.nodes.in_use())
            return (plural(radios, "radio") if radios else ui_message("BLE only")), MUTED
        if label == "Recon":
            if app.recon_running:
                summary = app.recon.summary()
                if summary["flagged"]:
                    return ui_message("%d flagged") % summary["flagged"], RED if summary["strong"] else AMBER
                return ui_message("Watching"), GREEN
            return ui_message("Surveillance"), MUTED
        if label == "Logs":
            # Logs holds the uploads too, so its tile says when one is going out or waiting.
            status, count = app.upload_status(), len(app.log_files())
            if status["uploading"]:
                return ui_message("Sending"), GOLD
            if status["keys"] and status["waiting"]:
                return ui_message("%d waiting") % status["waiting"], AMBER
            return (ui_message("%d saved") % count if count else ui_message("None yet")), MUTED
        if label == "Radio":
            from quartermaster.ui.radio_screens import tile
            return tile(app)
        if label == "Hardware":
            if app.hw.stalled:
                return ui_message("Check adapter"), AMBER
            fix = app.gps.snapshot()
            if fix.get("valid"):
                return ui_message("GPS fix"), GREEN
            return (ui_message("No GPS"), AMBER) if fix.get("source", "none") == "none" else (ui_message("GPS searching"), AMBER)
        if label == "Settings":
            return ui_message("Scan and log"), MUTED
        if label == "Stats":
            from quartermaster.ui.stats_screen import tile
            return tile(app)
        if label == "Node":
            from quartermaster.ui.node_screen import tile
            return tile(app)
        return "", MUTED

    def render(self, c, app):
        gap, x0 = 4, 4
        tw = (W - 2 * x0 - gap * (self.COLUMNS - 1)) // self.COLUMNS
        th = 63
        for i, (letter, label, icon) in enumerate(self.TILES):
            x, y = x0 + (i % self.COLUMNS) * (tw + gap), TOP + (i // self.COLUMNS) * (th + gap)
            selected = i == self.index
            text, color = self.subtitle(label, app)
            live = (label == "Wardrive" and app.wardriving) or (label == "Recon" and app.recon_running)
            c.rect((x, y, x + tw, y + th), fill=SURFACE_2 if selected else SURFACE, outline=GOLD if selected else LINE,
                   radius=6)
            size = self.LOGO if icon == "node" else self.ICON
            inset = 7 - (size - self.ICON) // 2
            icons.draw(c, "record" if live and label == "Wardrive" else icon, x + inset, y + inset, size,
                       color if live else (GOLD if selected else TEXT))
            c.text((x + tw - 7, y + 6), letter, font("monob", 9), GOLD if selected else FAINT, anchor="ra")
            face = font("bold", 11)
            if c.text_width(label, face) > tw - 10:
                face = font("bold", 10)
            c.ui_text((x + 7, y + 32), label, face, TEXT, width=tw - 10)
            c.ui_text((x + 7, y + 48), text, font("mono", 8), color, width=tw - 10)

    def handle(self, key, app):
        count = len(self.TILES)
        if key.name in ("LEFT", "RIGHT"):
            self.index = (self.index + (1 if key == "RIGHT" else -1)) % count
        elif key.name in ("UP", "DOWN"):
            self.index = (self.index + self.COLUMNS) % count
        elif key == "ENTER":
            app.open(self.TILES[self.index][1])
        elif key == "SPACE":
            if app.wardriving:
                app.ask_stop_wardrive()
            else:
                app.start_wardrive()
        elif key.name in [tile[0] for tile in self.TILES]:
            self.index = next(i for i, tile in enumerate(self.TILES) if tile[0] == key.name)
            app.open(self.TILES[self.index][1])
        elif key in ("ESC", "BACKSPACE", "Q"):
            app.ask_quit()
        else:
            return False
        return True
