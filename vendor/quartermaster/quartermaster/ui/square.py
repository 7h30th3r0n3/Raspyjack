"""Square HAT menus and a one-to-one viewport for Quartermaster's detailed panels."""

import string
import time

from PIL import Image

from quartermaster.system.language import current as current_language, message as ui_message
from quartermaster.system.language import join_messages
from quartermaster import __version__
from quartermaster.alerts import recon
from quartermaster.online import accounts, qr
from quartermaster.ui import icons, recon_screens, screens, sky_screens, splash
from quartermaster.ui.control_text import control_words, footer_words
from quartermaster.ui.channel_priority import mode_help
from quartermaster.ui.recon_text import category_label
from quartermaster.ui.biscuit_screen import BiscuitNode
from quartermaster.ui.gfx import (AMBER, BG, CYAN, FAINT, FOOTER_H, GOLD, GOLD_INK, GREEN, H, LINE, MUTED, RED,
                                  STATUS_H, SURFACE, SURFACE_2, TEXT, W, Canvas, ago as gfx_ago, clock, font,
                                  human_distance, rssi_color)
from quartermaster.ui.jcmk_screen import JcmkNode
from quartermaster.ui.hg_screen import HGStatus
from quartermaster.ui.keys import Key
from quartermaster.ui.listen_screens import ListenScreen
from quartermaster.ui.node_screen import NodeMenu
from quartermaster.ui.radio_screens import RadioMenu
from quartermaster.ui.screens.radio_assignments import RadioAssignments
from quartermaster.ui.stats_screen import StatsPages
from quartermaster.ui.wifi_text import network_title, radio_details


HANDHELD_RECON = (recon_screens.Recon, recon_screens.Categories, recon_screens.ReconDetail, recon_screens.Finder)


class SquareUI:
    def __init__(self, size, *, handheld=False):
        self.size = size
        self.handheld = handheld
        self.large = size == 240
        self.top = 26 if self.large else 17
        self.bottom = size - (23 if self.large else 15)
        self.row = 27 if self.large else 18
        self.body = font("ui", 15 if self.large else 11)
        self.small = font("ui", 12 if self.large else 9)
        self.bold = font("bold", 16 if self.large else 11)
        self.home_visible = 6 if self.large else 4
        self.screen = None

    def sync(self, screen):
        if screen is not self.screen:
            self.screen, self.mode = screen, ""
            self.x, self.y = 0, STATUS_H + 1
            self.index, self.cell = 0, 0
            self.detail_line = 0
            self.actions = []
            self.phone_qr = (None, None)

    def canvas(self):
        return Canvas((self.size, self.size))

    def heading(self, c, title, battery=None):
        c.rect((0, 0, self.size - 1, self.top - 1), fill=SURFACE)
        room = self.size - 8
        inset = 4 if self.handheld else 10 if self.large else 8
        room -= inset - 4
        if battery:
            level = battery["percent"]
            color = GREEN if battery["charging"] else RED if level <= 10 else AMBER if level <= 20 else MUTED
            right = self.size - 4
            if self.large:
                c.battery(right - 22, (self.top - 10) // 2, level, color, color)
                right -= 26
            reading = "%d%%" % level
            c.text_right(right, (self.top - self.small.size) // 2 - 1, reading, self.small, color)
            room = right - c.text_width(reading, self.small) - inset - 3
        face = self.small if not self.large and c.text_width(title, self.bold) > room else self.bold
        if not self.handheld:
            c.rect((2, 4, inset - 4, self.top - 5), fill=GOLD)
        c.text((inset, 1 if self.handheld else (self.top - face.size) // 2 - 1), title, face, GOLD, width=room)
        c.line((0, self.top - 1, self.size - 1, self.top - 1))

    def footer(self, c, text):
        if not self.handheld and isinstance(self.screen, screens.Home) and not self.mode and current_language() != "en":
            self.home_controls(c)
            return
        c.rect((0, self.bottom, self.size - 1, self.size - 1), fill=SURFACE)
        c.line((0, self.bottom, self.size - 1, self.bottom))
        if not self.handheld and isinstance(self.screen, screens.Home) and not self.mode:
            labels = (ui_message("Open"), ui_message("Quit"), ui_message("Actions")) if self.large else (ui_message("Go"), ui_message("Quit"), "")
            x = 5 if self.large else 2
            center = (self.bottom + self.size) // 2
            for key, action in zip(("OK", "K2", ui_message("Hold %s") % "K3"), labels):
                width = int(c.text_width(key, self.small)) + (7 if self.large else 3)
                half = self.small.size // 2 + 1
                c.rect((x, center - half, x + width, center + half), fill=LINE, radius=2)
                c.put((x + width // 2, center), key, self.small, TEXT, "mm")
                x += width + (5 if self.large else 2)
                if action:
                    c.put((x, center), action, self.small, MUTED, "lm")
                x += int(c.text_width(action, self.small)) + (6 if self.large else 5)
            return
        c.text((3, self.bottom + 1), footer_words(text, handheld=self.handheld), self.small, MUTED,
               width=self.size - 6)

    def home_controls(self, c):
        """Keep all three physical controls visible with longer translated words."""
        top = self.bottom - (2 if self.large else 10)
        c.rect((0, top, self.size - 1, self.size - 1), fill=SURFACE)
        c.line((0, top, self.size - 1, top))
        key_face = font("ui", 9)
        action_face = font("ui", 10 if self.large else 9)
        controls = (("OK", ui_message("Open") if self.large else ui_message("Go")),
                    ("K2", ui_message("Quit") if self.large else ui_message("Exit")),
                    (ui_message("Hold %s") % "K3", ui_message("Actions")) if self.large else
                    ("K3", ui_message("Hold %s") % ""))
        for index, (key, action) in enumerate(controls):
            left, right = index * self.size // 3, (index + 1) * self.size // 3
            center = (left + right) // 2
            c.put((center, top + 1), c.fit(key, right - left - 4, key_face), key_face, TEXT, "mt")
            c.put((center, top + 12), c.fit(action, right - left - 4, action_face), action_face, MUTED, "mt")

    def control_words(self, text):
        return control_words(text, handheld=self.handheld)

    def rows(self, c, entries, selected, start=None, bottom=None):
        y = self.top + 2 if start is None else start
        count = max(1, ((self.bottom if bottom is None else bottom) - y) // self.row)
        first = max(0, min(selected - count // 2, len(entries) - count))
        if len(entries) > count:
            track = count * self.row
            thumb_top = y + first * track // len(entries)
            thumb_bottom = y + (first + count) * track // len(entries)
            c.line((self.size - 1, thumb_top, self.size - 1, thumb_bottom), fill=GOLD)
        for i in range(first, min(first + count, len(entries))):
            name, value, tint = (entries[i], "", MUTED) if isinstance(entries[i], str) else entries[i]
            if i == selected:
                self.highlight(c, y, self.row)
            room = self.size - 13
            if value:
                if not self.handheld:
                    value = c.fit(value, room // 2, self.small)
                c.text_right(self.size - 7, y + 1 + self.body.size - self.small.size, value, self.small, tint)
                room -= int(c.text_width(value, self.small)) + 4
            c.text((6, y + 1), name, self.body, TEXT if i == selected else MUTED, width=room)
            y += self.row

    def highlight(self, c, y, row):
        if self.handheld:
            c.rect((2, y, self.size - 3, y + row - 2), fill=SURFACE_2, outline=GOLD, radius=3)
        else:
            c.rect((2, y, self.size - 4, y + row - 2), fill=SURFACE_2, radius=3)
            c.rect((2, y + 1, 4, y + row - 3), fill=GOLD)

    def listing(self, c, entries, selected, note="", tint=FAINT):
        """A list of rows, with a band under it that says one or two lines about it."""
        band = 0
        if note:
            band = min(2, len(c.wrap(note, self.size - 10, self.small))) * (self.small.size + 3) + 4
        self.rows(c, entries, selected, bottom=self.bottom - band)
        if note:
            self.paragraph(c, note, self.bottom - band + 3, tint, face=self.small)

    def paragraph(self, c, text, y, color=TEXT, end=None, face=None, offset=0):
        face = face or self.body
        height = face.size + 3
        end = self.bottom if end is None else end
        lines = c.wrap(text, self.size - 10, face)
        visible = max(1, (end - y) // height)
        first = min(offset, max(0, len(lines) - visible))
        for line in lines[first:first + visible]:
            c.text((5, y), line, face, color)
            y += height
        return y

    def notice(self, text):
        c = self.canvas()
        self.heading(c, "Quartermaster")
        self.paragraph(c, text, self.top + 8)
        return c.image

    def options(self, app):
        screen = app.screen
        actions = []
        for key, label in screen.hints(app):
            if key in ("Esc", "OK", "Letter") or "/" in key:
                continue
            name = {"Space": "SPACE", "Tab": "TAB", "Del": "BACKSPACE"}.get(key, key.upper())
            if isinstance(screen, screens.Wardrive) and name == "TAB":
                label = ui_message("Filter: %s") % label
            if self.handheld and isinstance(screen, recon_screens.Recon) and app.recon_running:
                order = screen.SORTS[(screen.sort + 1) % len(screen.SORTS)]
                order = {"threat": ui_message("Threat"), "signal": ui_message("Signal"),
                         "recent": ui_message("Recent")}[order]
                label = {"SPACE": ui_message("Stop Recon"),
                         "A": ui_message("Show flagged only") if screen.show_all else ui_message("Show all devices"),
                         "S": ui_message("Sort by %s") % order.lower()}.get(name, label)
            actions.append((label, name))
        if not self.handheld and isinstance(screen, screens.Home):
            actions.append((ui_message("Check controls"), "controls"))
        if app.banners():
            actions.append((ui_message("Dismiss alert"), "dismiss"))
            if "drive" in app.banners() and not any(key == "Q" for _, key in actions):
                actions.append((ui_message("Quiet 10 min"), "quiet"))
        if isinstance(screen, screens.PhoneSetup):
            actions.append((ui_message("Address and PIN"), "address"))
        if not isinstance(screen, (screens.Home, screens.Splash, screens.TextInput)) and not (
                self.handheld and isinstance(screen, HANDHELD_RECON)):
            actions.append((ui_message("Pan details"), "pan"))
        return actions

    def handle(self, key, app):
        screen = app.screen
        self.sync(screen)
        name = key.name
        if not self.handheld and name == "HAT_HOME":
            if not key.repeat and not isinstance(screen, screens.Splash):
                if app.flashing():
                    app.toast(ui_message("Wait until the board is flashed"), AMBER)
                else:
                    self.mode = ""
                    app.home()
            return True
        if self.mode == "controls":
            if name in ("ESC", "TAB"):
                self.mode = ""
            elif name in ("UP", "DOWN", "LEFT", "RIGHT", "ENTER") and not key.repeat:
                self.last_key = name
                self.checked.add(name)
            return True
        if self.mode == "actions":
            if name in ("UP", "DOWN"):
                self.index = (self.index + (1 if name == "DOWN" else -1)) % len(self.actions)
            elif not self.handheld and name in ("LEFT", "RIGHT"):
                self.index = 0 if name == "LEFT" else len(self.actions) - 1
            elif name in ("TAB", "ESC"):
                self.mode = ""
            elif name == "ENTER" and not key.repeat:
                _, chosen = self.actions[self.index]
                self.mode = chosen if chosen in ("pan", "address", "controls") else ""
                if chosen == "controls":
                    self.checked, self.last_key = set(), ""
                elif chosen == "dismiss":
                    app.banner_key(Key("DELETE"))
                elif chosen == "quiet":
                    recon_screens.toggle_quiet(app)
                elif not self.mode:
                    command = Key(chosen)
                    if not app.banner_key(command):
                        screen.handle(command, app)
            return True
        if self.mode == "address":
            if name in ("ESC", "TAB", "ENTER"):
                self.mode = ""
            return True
        if self.mode == "pan":
            if name in ("UP", "DOWN", "LEFT", "RIGHT"):
                stride = max(12, self.size // 4)
                self.x += {"LEFT": -stride, "RIGHT": stride}.get(name, 0)
                self.y += {"UP": -stride, "DOWN": stride}.get(name, 0)
                self.clamp_view()
            elif name in ("ENTER", "TAB", "ESC"):
                self.mode = ""
            return True
        if isinstance(screen, screens.TextInput):
            if name == "TAB":
                self.mode = "" if self.mode == "type" else "type"
                return True
            if self.mode == "type":
                moves = {"UP": -8, "DOWN": 8, "LEFT": -1, "RIGHT": 1}
                if name in moves:
                    count = len(self.characters())
                    if self.handheld:
                        self.cell = (self.cell + moves[name]) % count
                    else:
                        # The last row is short. Wrap only within this row or column.
                        row, col = divmod(self.cell, 8)
                        if name in ("LEFT", "RIGHT"):
                            col = (col + moves[name]) % min(8, count - row * 8)
                        else:
                            row = (row + moves[name] // 8) % ((count - col + 7) // 8)
                        self.cell = row * 8 + col
                elif name == "ENTER":
                    char = self.characters()[self.cell]
                    if char == "⌫":
                        screen.handle(Key("BACKSPACE"), app)
                    elif char == "✓":
                        screen.handle(Key("ENTER"), app)
                    else:
                        screen.insert(char)
                elif name == "ESC":
                    self.mode = ""
                else:
                    return False
                return True
            return False
        if self.handheld and name == "TAB" and isinstance(screen, recon_screens.Recon) and not app.recon_running:
            return screen.handle(Key("T"), app)
        if self.handheld and name == "ENTER" and isinstance(screen, recon_screens.ReconDetail) and \
                app.recon.device(*screen.key) is None:
            return True
        if name == "TAB" and not isinstance(screen, screens.Splash):
            self.actions = self.options(app)
            if self.actions:
                self.index, self.mode = 0, "actions"
            return True
        if not self.handheld and isinstance(screen, screens.Wardrive) and name == "LEFT" and not screen.lora_only:
            if not key.repeat:
                screen.filter = next(previous for previous, current in screen.NEXT.items() if current == screen.filter)
            return True
        if not self.handheld and name in ("LEFT", "RIGHT"):
            if isinstance(screen, screens.Hardware):
                return screen.handle(Key("UP" if name == "LEFT" else "DOWN"), app)
            if isinstance(screen, (screens.Logs, screens.Picker)):
                return screen.handle(Key("PAGEUP" if name == "LEFT" else "PAGEDOWN"), app)
        if isinstance(screen, screens.Home) and name in ("UP", "DOWN", "LEFT", "RIGHT"):
            if self.handheld:
                delta = -1 if name in ("UP", "LEFT") else 1
                screen.index = (screen.index + delta) % len(screen.TILES)
            else:
                delta = {"UP": -1, "DOWN": 1, "LEFT": -self.home_visible, "RIGHT": self.home_visible}[name]
                screen.index = max(0, min(len(screen.TILES) - 1, screen.index + delta))
            return True
        failed = isinstance(screen, screens.Flashing) and screen.job.state == "failed"
        if (failed or isinstance(screen, (screens.Confirm, screens.Summary))) and name in ("UP", "DOWN"):
            self.detail_line = max(0, self.detail_line + (1 if name == "DOWN" else -1))
            return True
        return False

    @staticmethod
    def characters():
        return "⌫✓ " + string.ascii_lowercase + string.ascii_uppercase + string.digits + string.punctuation

    def controls(self, c):
        """A local input check. Each logical direction stays marked once received."""
        self.heading(c, ui_message("Check controls"))
        cx, cy = self.size // 2, (self.top + self.bottom) // 2
        step = self.size // 3
        height = (self.bottom - self.top) // 3
        for name, dx, dy in (("UP", 0, -1), ("LEFT", -1, 0), ("ENTER", 0, 0), ("RIGHT", 1, 0), ("DOWN", 0, 1)):
            x, y = cx + dx * step, cy + dy * height
            selected = name == self.last_key
            color = GOLD if selected else GREEN if name in self.checked else LINE
            w, h = step // 2 - 2, height // 2 - 3
            c.rect((x - w, y - h, x + w, y + h), fill=GOLD if selected else SURFACE, outline=color, radius=4)
            c.put((x, y), "OK" if name == "ENTER" else name, self.small if not self.large else self.body,
                  GOLD_INK if selected else TEXT, "mm")

    def editor(self, c, screen):
        y = self.top + 4
        field = screen.display_value()
        while field and c.text_width(field, self.body) > self.size - 16:
            field = field[1:]
        c.rect((3, y, self.size - 4, y + self.row), fill=SURFACE, outline=LINE, radius=3)
        c.text((7, y + 1), field + "|", self.body, TEXT)
        y += self.row + 4
        if self.mode != "type":
            hint = ui_message("Use X to enter text.") if self.handheld else ui_message("Hold K3 to enter text.")
            self.paragraph(c, screen.hint or hint, y, MUTED, face=self.small)
            return join_messages(" · ", ("OK " + screen.ok.lower(), "K3 keyboard" if self.handheld else "Hold K3"))
        chars = self.characters()
        first = self.cell // 32 * 32
        step = max(12, (self.bottom - y) // 4)
        for i, char in enumerate(chars[first:first + 32]):
            x, yy = i % 8 * self.size // 8, y + i // 8 * step
            active = first + i == self.cell
            if active:
                c.rect((x + 1, yy, x + self.size // 8 - 1, yy + step - 1), fill=GOLD, radius=2)
            c.put((x + self.size // 16, yy + step // 2), "␣" if char == " " else char, self.body,
                  GOLD_INK if active else TEXT, "mm")
        return "OK type · K3 close" if self.handheld else "OK type · K2 close"

    def picker(self, c, screen):
        """The choices. When they say what they do, the chosen one says it under the list."""
        labels = [label for _, label, _ in screen.options]
        detail = screen.options[screen.index][2]
        if not any(option[2] for option in screen.options):
            self.rows(c, labels, screen.index)
            return
        band = self.row + 2
        self.rows(c, labels, screen.index, bottom=self.bottom - band)
        if detail:
            detail = str(detail)
            c.text((5, self.bottom - band + 3), detail[:1].upper() + detail[1:], self.small, MUTED,
                   width=self.size - 10)

    def home(self, c, app, screen, banners=()):
        if not self.handheld:
            return self.hat_home(c, app, screen, banners)
        band = self.row + 2
        self.rows(c, [label for _, label, _ in screen.TILES], screen.index, bottom=self.bottom - band)
        _, label, icon = screen.TILES[screen.index]
        detail, color = screen.subtitle(label, app)
        y = self.bottom - band
        icons.draw(c, icon, 5, y + 1, self.row - 4, color)
        x = icons.width(icon, self.row - 4) + 9
        c.text((x, y + 1), detail, self.small, color, width=self.size - x - 5)

    def hat_home(self, c, app, screen, banners):
        """A bounded single-column list with one live status strip for the focused action."""
        edge, row = (5, 25) if self.large else (2, 16)
        top = self.top + 2
        bottom = self.bottom - ((2 if self.large else 10) if current_language() != "en" else 0)
        status = bottom - (25 if self.large else 16)
        message, color, at_top = self.notice_text(app, banners)
        if message:
            lines = c.wrap(message, self.size - 10, self.small)[:3]
            height = len(lines) * (self.small.size + 3) + 4
            if at_top:
                self.notice_box(c, lines, color, top)
                top += height + 1
                status = bottom
            else:
                status = bottom - height - 1
                self.notice_box(c, lines, color, status + 1)
        count = max(1, (status - top) // row)
        self.home_visible = count
        screen.index = max(0, min(len(screen.TILES) - 1, screen.index))
        first = max(0, min(screen.index - count // 2, len(screen.TILES) - count))
        face = font("bold", 15 if self.large else 11)
        icon = 14 if self.large else 10
        for index in range(first, min(first + count, len(screen.TILES))):
            _, label, symbol = screen.TILES[index]
            y = top + (index - first) * row
            center = y + (row - 2) // 2
            active = screen.index == index
            live = (label == "Wardrive" and app.wardriving) or (label == "Recon" and app.recon_running)
            ink = GOLD_INK if active else TEXT
            c.rect((edge, y, self.size - edge - 3, y + row - 3), fill=GOLD if active else SURFACE,
                   radius=4 if self.large else 3)
            size = icon if symbol != "node" else icon * 3 // 4
            if symbol in ("folder", "chip"):
                symbol = "hat-" + symbol
            icons.draw(c, "record" if live else symbol, edge + 5, center - size // 2, size,
                       ink if active else RED if live else GOLD)
            left = edge + icon + 11
            c.text((left, center), label, face, ink, width=self.size - left - edge - 8, anchor="lm")
        if len(screen.TILES) > count:
            track = count * row - 3
            c.line((self.size - 2, top, self.size - 2, top + track), fill=LINE)
            c.line((self.size - 2, top + first * track // len(screen.TILES), self.size - 2,
                    top + (first + count) * track // len(screen.TILES)), fill=GOLD)
        if message:
            return
        detail, color = screen.subtitle(screen.TILES[screen.index][1], app)
        c.line((edge, status, self.size - edge - 1, status))
        c.put((self.size // 2, (status + bottom) // 2), c.fit(detail, self.size - 8, self.small),
              self.small, color, "mm")

    def hat_metric(self, c, label, value, color, y, height):
        """Keep the exact counter legible before giving the label its remaining space."""
        number = format(value, ",")
        label_face = self.body if height >= 18 else self.small
        metric = font("bold", (28 if self.large else 18) if height >= 24 else
                      (18 if self.large else 12) if height >= 16 else 9)
        while metric.size > 8 and c.text_width(number, metric) + c.text_width(label, label_face) > self.size - 20:
            metric = font("bold", metric.size - 1)
        while label_face.size > 7 and c.text_width(number, metric) + c.text_width(label, label_face) > self.size - 20:
            label_face = font("ui", label_face.size - 1)
        c.rect((2, y, self.size - 3, y + height - 2), fill=SURFACE, radius=3)
        c.rect((3, y + 2, 4, y + height - 4), fill=color)
        center = y + (height - 1) // 2
        room = self.size - 18 - int(c.text_width(number, metric))
        c.text((8, center), label, label_face, TEXT, width=room, anchor="lm")
        c.put((self.size - 7, center), number, metric, color, "rm")

    def hat_wardrive(self, c, app, screen, banners):
        """DIY totals without a network ticker. Rendering never changes collection or filtering."""
        if app.drive is None:
            return
        s = app.drive.status()
        screen.notices(app, s)
        y, bottom = self.top + 2, self.bottom
        message, color, at_top = self.notice_text(app, banners)
        if message:
            lines = c.wrap(message, self.size - 10, self.small)[:3]
            height = len(lines) * (self.small.size + 3) + 4
            if at_top:
                self.notice_box(c, lines, color, y)
                y += height + 1
            else:
                bottom -= height + 1
                self.notice_box(c, lines, color, bottom + 1)
        if s["waiting_for_fix"]:
            y = self.paragraph(c, ui_message("Waiting for GPS fix"), y, AMBER, end=bottom)
            self.paragraph(c, join_messages(" ", screens.gps_wait(app, s)), y + 2, MUTED,
                           end=bottom, face=self.small)
            return
        lora_only = screen.lora_only or s.get("lora_only")
        if lora_only:
            counts = [(ui_message("Mesh nodes"), s.get("mesh") or 0, GREEN),
                      (ui_message("Packets heard"), (s.get("lora") or {}).get("packets", 0), CYAN)]
        else:
            counts = [("Wi-Fi", s["wifi"], GOLD), (ui_message("Bluetooth"), s["ble"], CYAN),
                      (ui_message("Total found"), s["wifi"] + s["ble"], GREEN)]
        extras = []
        if s.get("aircraft") is not None:
            extras.append(ui_message("Aircraft %d") % s["aircraft"])
        if not lora_only and s.get("mesh") is not None:
            extras.append(ui_message("%d mesh") % s["mesh"])
        nodes = s.get("active_nodes", sum(1 for a in s["adapters"] if a.get("method") == "node"))
        if nodes:
            extras.append(screens.plural(nodes, "node"))
        if lora_only and (s.get("lora") or {}).get("detail"):
            extras.append(s["lora"]["detail"])
        warning = screen.warning(app, s)
        reserve = self.small.size + 3 if warning or extras else 0
        header = min(20 if self.large else 13, max(10, (bottom - y - reserve) // (len(counts) + 2)))
        face = self.body if header >= 18 else self.small
        timer = clock(s["elapsed"])
        c.text((5, y), timer, face, GOLD)
        fix = s["gps"].get("valid")
        gps = ui_message("GPS fix") if fix else ui_message("No fix")
        gps = c.fit(gps, self.size - 15 - c.text_width(timer, face), self.small)
        right = self.size - 5
        # Some shaped fonts extend past their advance width, even at a right anchor.
        right -= max(0, c.ink((right, y), gps, self.small, "ra")[1] - right)
        c.text_right(right, y, gps, self.small, GREEN if fix else AMBER)
        y += header
        height = min(48 if self.large else 26, max(10, (bottom - y - reserve) // len(counts)))
        for label, value, color in counts:
            self.hat_metric(c, label, value, color, y, height)
            y += height
        if bottom - y < self.small.size + 2:
            return
        if warning:
            self.paragraph(c, warning[0], y, warning[1], end=bottom, face=self.small)
        elif extras:
            self.paragraph(c, join_messages(" · ", extras), y, GOLD, end=bottom, face=self.small)

    def wardrive(self, c, app, screen, banners=()):
        if not self.handheld:
            return self.hat_wardrive(c, app, screen, banners)
        if app.drive is None:
            return
        s = app.drive.status()
        screen.notices(app, s)
        y = self.top + 2
        bottom = self.bottom
        if not self.handheld:
            # Reserve space before drawing. Even a three-line notice must leave
            # the clock, fix state and all counters visible on the small HAT.
            message, color, at_top = self.notice_text(app, banners)
            if message:
                lines = c.wrap(message, self.size - 10, self.small)[:3]
                height = len(lines) * (self.small.size + 3) + 4
                if at_top:
                    self.notice_box(c, lines, color, y)
                    y += height + 1
                else:
                    bottom -= height + 1
                    self.notice_box(c, lines, color, bottom + 1)
        if s["waiting_for_fix"]:
            y = self.paragraph(c, ui_message("Waiting for GPS fix"), y, AMBER, end=bottom)
            self.paragraph(c, join_messages(" ", screens.gps_wait(app, s)), y + 2, MUTED, end=bottom, face=self.small)
            return
        extras = []
        if s.get("aircraft") is not None:
            extras.append(ui_message("Aircraft %d") % s["aircraft"])
        nodes = sum(1 for adapter in s["adapters"] if adapter.get("method") == "node")
        if nodes:
            extras.append(screens.plural(nodes, "node"))
        warning = screen.warning(app, s)
        reserve = self.small.size + 3 if extras or warning else 0
        row = min(self.row, max(13, (bottom - y - reserve) // 4))
        face = self.small if row < 16 else self.body
        c.text((5, y), clock(s["elapsed"]), face, GOLD)
        fix = s["gps"].get("valid")
        c.text_right(self.size - 5, y, ui_message("GPS fix") if fix else ui_message("No fix"), self.small, GREEN if fix else AMBER)
        y += row
        counts = [("Wi-Fi", s["wifi"], GOLD), (ui_message("Bluetooth"), s["ble"], CYAN), (ui_message("Rows"), s["rows"], GREEN)]
        for label, value, color in counts:
            if self.handheld:
                c.text((5, y), label, self.body, MUTED)
                c.text_right(self.size - 6, y, format(value, ","), self.bold, color)
            else:
                c.rect((2, y, self.size - 3, y + row - 2), fill=SURFACE, radius=3)
                c.rect((3, y + 3, 4, y + row - 5), fill=color)
                center = y + (row - 1) // 2
                number = format(value, ",")
                metric = font("bold", 18 if self.large else 12) if row >= 16 else self.small
                if c.text_width(number, metric) + c.text_width(label, face) > self.size - 20:
                    metric = self.small
                room = self.size - 18 - int(c.text_width(number, metric))
                c.text((8, center), label, face, TEXT, width=room, anchor="lm")
                c.put((self.size - 7, center), number, metric, color, "rm")
            y += row
        if bottom - y < self.small.size + 3:
            return
        if warning:
            self.paragraph(c, warning[0], y, warning[1], end=bottom, face=self.small)
            return
        if extras:
            y = self.paragraph(c, join_messages(" · ", extras), y, GOLD, end=bottom, face=self.small)
        limit = (bottom - y) // (self.small.size + 3)
        if limit > 0:
            for device in app.drive.tracker.recent(limit, screen.KINDS[screen.filter]):
                if y + self.small.size + 3 > bottom:
                    break
                wifi = device.kind == "WIFI"
                title = network_title(device.name, getattr(device, "previous_name", ""), device.mac) if wifi else \
                    device.name or device.mac
                c.text((5, y), title, self.small, MUTED if wifi and not device.name else TEXT,
                       width=self.size - 10)
                y += self.small.size + 3
                if wifi and not device.name and y + self.small.size + 3 <= bottom:
                    c.text((5, y), radio_details(device.band, device.channel, device.security, device.rssi),
                           self.small, MUTED, width=self.size - 10)
                    y += self.small.size + 3

    def confirm(self, c, screen):
        y = self.paragraph(c, screen.title, 4, GOLD, face=self.bold)
        y1 = self.bottom - self.row - 3
        lines = len(c.wrap(screen.words, self.size - 10, self.small))
        self.detail_line = max(0, min(self.detail_line, lines - max(1, (y1 - y - 3) // (self.small.size + 3))))
        self.paragraph(c, screen.words, y + 3, end=y1, face=self.small, offset=self.detail_line)
        face = self.body if c.text_width(screen.action, self.body) <= self.size // 2 - 10 else self.small
        if screen.extra or c.text_width(screen.action, face) > self.size // 2 - 10:
            action = screen.labels[screen.choice]
            fill = RED if screen.choice == 2 or screen.choice and screen.danger else GOLD
            c.rect((2, y1, self.size - 3, self.bottom - 3), fill=fill, radius=3)
            c.text((5, y1 + 1), "‹ " + action + " ›", self.body, GOLD_INK, width=self.size - 10)
            return
        for i, label in enumerate((ui_message("Cancel"), screen.action)):
            x = i * self.size // 2 + 2
            selected = i == screen.choice
            fill = RED if selected and i and screen.danger else GOLD if selected else SURFACE_2
            c.rect((x, y1, x + self.size // 2 - 4, self.bottom - 3), fill=fill, radius=3)
            c.text((x + 3, y1 + 1), label, face, GOLD_INK if selected else TEXT, width=self.size // 2 - 10)

    def clamp_view(self):
        self.x = max(0, min(W - self.size, self.x))
        self.y = max(STATUS_H + 1, min(H - FOOTER_H - (self.bottom - self.top), self.y))

    def empty_state(self, c, title, detail):
        """What an empty list or a lost device says, wrapped to the screen."""
        y = self.paragraph(c, title, self.top + 4, face=self.bold)
        height = self.small.size + (3 if self.large else 2)
        for line in c.wrap(detail, self.size - 10, self.small)[:(self.bottom - y - 1) // height]:
            c.text((5, y), line, self.small, MUTED)
            y += height

    def viewport(self, c, app, screen):
        source = Canvas()
        screen.render(source, app)
        if self.mode != "pan" and source.empty:
            self.empty_state(c, *source.empty)
            return
        if self.mode != "pan" and source.selected_row:
            first, last = source.selected_row
            self.y = min(self.y, first)
            self.y = max(self.y, last + 2 - (self.bottom - self.top))
        self.clamp_view()
        height = min(self.bottom - self.top, H - FOOTER_H - self.y)
        y = self.top + (self.bottom - self.top - height) // 2
        c.paste(source.image.crop((self.x, self.y, self.x + self.size, self.y + height)), (0, y))

    def phone(self, c, screen, app):
        if time.monotonic() - screen.checked > 3:
            screen.check(app)
        if screen.error or not screen.server or not screen.addresses:
            instruction = (ui_message("Connect the R36MAX and phone to the same network.") if self.handheld else
                           ui_message("Connect the Pi and phone to the same network."))
            self.paragraph(c, screen.error or instruction, self.top + 6)
            return
        url = "http://%s:%d" % (screen.addresses[0], screen.server.port)
        link = "%s/#%s" % (url, screen.server.pin)
        if self.phone_qr[0] != link:
            try:
                tile = qr.image(link, scale=1, border=4)
                scale = max(1, (self.bottom - self.top - self.row - 2) // tile.width)
                tile = tile.resize((tile.width * scale,) * 2, Image.Resampling.NEAREST)
            except ValueError:
                tile = None
            self.phone_qr = link, tile
        tile = self.phone_qr[1]
        status = ui_message("PIN %s") % screen.server.pin
        if screen.server.locked:
            status = ui_message("Locked. Reopen setup.")
        elif screen.server.saves:
            status = ui_message("Keys saved")
        if tile and self.mode != "address":
            c.paste(tile, ((self.size - tile.width) // 2, self.top + 1))
            c.text_center(self.size // 2, self.top + tile.height + 2, status, self.small, GOLD)
            return
        y = self.top + 5
        y = self.paragraph(c, url, y, face=self.small)
        self.paragraph(c, status, y, GOLD, face=self.small)

    def settings(self, c, app, screen):
        """Every setting in a list under its section, each with its value, and what the chosen one does under the
        list: up and down move through them, so nothing takes the whole screen."""
        screen.skip_headers(1)
        key, _, _, detail = screen.items[screen.index]
        self.heading(c, ui_message("Settings"), app.hw.battery)
        color = MUTED
        if locked := screen.locked(app, key):
            detail, color = ui_message("Stop %s to change this.") % locked, AMBER
        elif helper := screen.helper_words(app, key):
            detail, color = ui_message("Helper: ") + helper, AMBER
        elif key == "wifi_channel_priority" and any(
                app.cfg.get(option) for option in ("deep_scan", "direct_scan", "radio_tuning")):
            detail, color = ui_message("Monitor, Direct scans or Radio tuning is enabled"), AMBER
        elif key == "wifi_channel_priority":
            detail = mode_help(app.cfg.get(key))
        if self.handheld and key == "auto_upload":
            detail = detail.replace("the Pi", "the R36MAX")
        detail = self.control_words(detail)
        line = self.small.size + 3
        band = len(c.wrap(detail, self.size - 10, self.small)) * line + 4
        face = self.body if self.large else self.small
        row = self.row if self.large else self.small.size + 6
        y = self.top + 2
        count = max(2, (self.bottom - band - y) // row)
        band = min(band, self.bottom - y - count * row)
        items = screen.items
        first = max(0, min(screen.index - count // 2, len(items) - count))
        if len(items) > count:
            track = count * row
            c.line((self.size - 1, y + first * track // len(items), self.size - 1,
                    y + (first + count) * track // len(items)), fill=GOLD)
        for i in range(first, min(first + count, len(items))):
            item_key, item_label = items[i][0], items[i][1]
            if item_key is None:
                c.text((5, y + (row - self.small.size) // 2 - 1), item_label, self.small, GOLD)
                x = 9 + int(c.text_width(item_label, self.small))
                c.line((x, y + row // 2, self.size - 6, y + row // 2), fill=LINE)
                y += row
                continue
            selected = i == screen.index
            if selected:
                self.highlight(c, y, row)
            value = screen.value(app, item_key)
            room = self.size - 13
            if value:
                value = c.fit(value, int(room * (0.5 if self.large else 0.45)), self.small)
                c.text_right(self.size - 7, y + (row - self.small.size) // 2 - 1, value, self.small,
                             GOLD if selected else MUTED)
                room -= int(c.text_width(value, self.small)) + 5
            tint = FAINT if screen.locked(app, item_key) else TEXT if selected else MUTED
            c.ui_text((6, y + (row - face.size) // 2 - 1), item_label, face, tint, width=room)
            y += row
        top = self.bottom - band
        c.line((0, top, self.size - 1, top), fill=LINE)
        self.paragraph(c, detail, top + 3, color, face=self.small)

    def logs(self, c, app, screen):
        files = screen.files(app)
        if not files:
            self.empty_state(c, *screen.empty_words())
            return
        screen.clamp(len(files), screen.VISIBLE)
        self.rows(c, [screens.when(item["epoch"]) for item in files], screen.index,
                  bottom=self.bottom - self.row)
        active, y = files[screen.index], self.bottom - self.row
        tag, color = ("REC", RED) if active["active"] else ("AIR", GOLD) if active.get("aircraft") else \
            ("MESH", CYAN) if active.get("mesh") else ("LOCAL", AMBER) if active.get("local") else ("", GOLD)
        x = 5 + (c.text((5, y), tag, self.small, color) + 8 if tag else 0)
        x += c.text((x, y), screens.size_text(active["size"]), self.small, GOLD) + 8
        if not active["active"]:
            marks = app.uploader.marks(active["name"], app.accounts()).values()
            if "rejected" in marks:
                c.text((x, y), ui_message("refused"), self.small, RED)
            elif "waiting" in marks:
                c.text((x, y), ui_message("waiting"), self.small, AMBER)

    def keys(self, c, app, screen):
        """The keys, and under them whether the chosen one is saved and what its last test said."""
        line = self.small.size + 3
        y = self.bottom - 3 * line
        self.rows(c, [ui_message("Phone / PC setup")] + [label for _, label, _ in accounts.FIELDS], screen.index, bottom=y)
        c.line((0, y - 2, self.size - 1, y - 2))
        if screen.index == 0:
            self.paragraph(c, ui_message("Scan a QR code, then paste all your keys in a web page."), y, MUTED, face=self.small)
            return
        field = accounts.FIELDS[screen.index - 1][0]
        value = app.accounts().get(field, "")
        c.text((5, y), accounts.masked(value) if value else ui_message("Not set"), self.small, GREEN if value else MUTED)
        test = screens.test_line(app, screens.FIELD_SERVICE[field])
        text, color = test or (self.control_words(ui_message("Hold K3 and choose Test to check it.")), MUTED)
        self.paragraph(c, text, y + line, color, face=self.small)

    def hardware(self, c, app, screen):
        cards = screen.cards(app)
        if not cards:
            return
        screen.top = min(screen.top, len(cards) - 1)
        card = cards[screen.top]
        y = self.top + 3
        c.text((5, y), card["tag"], self.small, card["color"])
        c.text_right(self.size - 5, y, "%d / %d" % (screen.top + 1, len(cards)), self.small, MUTED)
        if card.get("availability_hint") and not self.large:
            # A long USB product name must not push this actionable hint below
            # the 128px footer. The full name remains in the adapter picker.
            y += self.small.size + 5
            c.text((5, y), card["title"], self.bold, width=self.size - 10)
            y = self.paragraph(c, card["detail"], y + self.bold.size + 5,
                               card.get("detail_color", MUTED), face=self.small)
            if card.get("bands"):
                self.paragraph(c, " / ".join(card["bands"]) + " GHz", y + 2, CYAN, face=self.small)
            return
        y = self.paragraph(c, card["title"], y + self.small.size + 5, face=self.bold)
        if card.get("right"):
            y = self.paragraph(c, card["right"], y + 2, GOLD, face=self.small)
        if card.get("bands"):
            y = self.paragraph(c, " / ".join(card["bands"]) + " GHz", y + 2, CYAN, face=self.small)
        if card.get("detail"):
            self.paragraph(c, card["detail"], y + 2, card.get("detail_color", MUTED), face=self.small)

    def aircraft(self, c, app, screen):
        """The aircraft heard: one per row, and what is known of the chosen one below the list."""
        status, rows = screen.viewer.status(), screen.rows(app)
        screen.notice(app)
        capture = status["capture"]
        line = self.small.size + 3
        if not rows:
            title, detail = sky_screens.state_words(status)
            y = self.paragraph(c, title, self.top + 4, GOLD if status["listening"] else AMBER)
            self.paragraph(c, detail, y + 2, MUTED, end=self.bottom - line if capture else None, face=self.small)
            if capture:
                c.text_right(self.size - 5, self.bottom - line, "REC", self.small, RED)
            return
        band = 2 * line + 2
        self.rows(c, [seen.name for seen, _, _ in rows], screen.index, bottom=self.bottom - band)
        seen, km, angle = rows[screen.index]
        y = self.bottom - band
        c.line((0, y - 1, self.size - 1, y - 1))
        c.text((5, y), "%s  %s" % (sky_screens.feet(seen.altitude), sky_screens.knots(seen.gs)), self.small, TEXT,
               width=self.size - 10)
        y += line
        c.text((5, y), sky_screens.far(km, angle), self.small, GOLD)
        age = gfx_ago(screen.viewer.mono() - seen.last)
        c.text_right(self.size - 5, y, "REC  " + age if capture else age, self.small, RED if capture else MUTED)

    def details(self, c, app, screen, *, scrollbar=False):
        """Labelled values as wide as the screen, each row in its own color."""
        wrapped = []
        for label, value, *rest in screen.rows(app):
            line = ui_message("%s: %s") % (label, value) if label else value
            wrapped += [(part, rest[0] if rest else TEXT) for part in c.wrap(line, self.size - 10, self.small)]
        height = self.small.size + 3
        visible = max(1, (self.bottom - self.top - 4) // height)
        screen.top = max(0, min(screen.top, len(wrapped) - visible))
        if scrollbar:
            screen.scrollbar(c, len(wrapped), visible, x=self.size - 4, y0=self.top + 3, y1=self.bottom - 3)
        y = self.top + 3
        for line, color in wrapped[screen.top:screen.top + visible]:
            c.text((5, y), line, self.small, color)
            y += height

    def route(self, c, app, screen):
        """A fitted ground track with marker key and last-fix age. Down opens the received positions."""
        viewer = screen.viewer
        seen, here, parts = viewer.find(screen.code), viewer.here(), viewer.parts(screen.code)
        points = [point for part in parts for point in part]
        line = self.small.size + 3
        if screen.top and points:
            rows = screen.recent(here)
            visible = max(1, (self.bottom - self.top - 4) // line - 1)
            screen.top = min(screen.top, max(1, len(rows) - visible + 1))
            y = self.top + 2
            c.text((5, y), screens.plural(len(rows), "position"), self.small, GOLD, width=self.size - 10)
            for age, alt, km in rows[screen.top - 1:screen.top - 1 + visible]:
                y += line
                c.text((5, y), gfx_ago(age), self.small, MUTED)
                c.text_right(self.size * 5 // 8, y, sky_screens.feet(alt), self.small, TEXT)
                c.text_right(self.size - 5, y, sky_screens.far(km), self.small, GOLD if km is not None else MUTED)
            return "↕ scroll · K2 back"
        screen.top = 0
        box = (2, self.top + 1, self.size - 3, self.bottom - line * 2 - 3)
        age = max(0, viewer.mono() - points[-1][0]) if points else None
        stale = age is not None and age > sky_screens.STALE_SECONDS
        layout = sky_screens.draw_route(c, box, parts, here, self.small, seen.track if seen is not None else None,
                                       stale)
        if points:
            sky_screens.route_legend(c, 4, self.bottom - line * 2, self.small)
            receiver = ui_message("no GPS") if here is None else ui_message("+ You") if layout["receiver"] is not None else ui_message("You off map")
            words = ui_message("%s ago · %s") % (gfx_ago(age), receiver)
        else:
            words = ui_message("No position heard yet")
        c.text((4, self.bottom - line - 1), words, self.small, AMBER if stale else MUTED, width=self.size - 8)
        return "↓ positions · K2 back" if points else ui_message("K2 back")

    def captures(self, c, app, screen):
        entries = screen.entries()
        if not entries:
            y = self.paragraph(c, ui_message("No captures saved yet"), self.top + 4, face=self.small)
            self.paragraph(c, ui_message("Local track/frame files.\nWardrive uploads:\nHold K3 > Upload logs."), y + 4,
                           MUTED, face=self.small)
            return
        screen.clamp(len(entries), screen.VISIBLE)
        c.text((5, self.top + 2), ui_message("Hold K3: Upload logs"), self.small, MUTED, width=self.size - 10)
        self.rows(c, [screens.when(entry["epoch"]) for entry in entries], screen.index,
                  start=self.top + self.small.size + 6, bottom=self.bottom - self.row)
        entry = entries[screen.index]
        c.text((5, self.bottom - self.row), "%s  %s" % (screens.size_text(entry["size"]), screen.kinds(entry)),
               self.small, GOLD, width=self.size - 10)

    def finder(self, c, app, screen):
        """The signal meter: the device, its signal now, whether it gets stronger, the peak and a rough distance,
        then a bar and the last 30 s when there is room."""
        device = app.recon.device(*screen.key)
        if device is None:
            self.empty_state(c, ui_message("Device lost"), ui_message("It has not been heard for a while."))
            return
        now, rssi, history, (trend, tint), estimate = screen.reading(app, device)
        if self.handheld and rssi is None:
            trend, tint = ui_message("Signal stale") if device.get("rssi") is not None else ui_message("Waiting for signal"), MUTED
        y = self.top + 2
        c.text((5, y), recon_screens.device_title(device), self.bold, TEXT, width=self.size - 10)
        y += self.bold.size + 4
        big, reading = font("display", 34 if self.large else 20), screens.fmt_rssi(rssi)
        color = rssi_color(rssi) if rssi is not None else FAINT
        c.text((5, y), reading, big, color)
        baseline = y + big.getmetrics()[0]
        if rssi is not None or not self.handheld:
            c.text((9 + c.text_width(reading, big), baseline), "dBm", self.small, MUTED, anchor="ls")
        y = baseline + 4
        c.text((5, y), trend, self.bold, tint)
        y += self.bold.size + 4
        for text, shade in ((ui_message("peak %s dBm") % screens.fmt_rssi(screen.peak), MUTED),
                            (ui_message("≈ %s (rough)") % human_distance(estimate) if estimate is not None else "", FAINT)):
            if text:
                c.text((5, y), text, self.small, shade, width=self.size - 10)
                y += self.small.size + 3
        bar = 8 if self.large else 6
        level = 0 if rssi is None else max(0.0, min(1.0, (rssi + 110) / 70))
        c.progress((5, y + 1, self.size - 5, y + 1 + bar), level, fg=color if rssi is not None else LINE)
        y += bar + 5
        if self.bottom - 3 - y >= 14:
            box = (5, y, self.size - 5, self.bottom - 3)
            c.rect(box, fill=SURFACE, radius=3)
            if self.handheld:
                c.text((9, y + 1), ui_message("Last 30 s"), self.small, MUTED)
                box = (box[0], y + self.small.size + 4, box[2], box[3])
            screen.trace(c, box, history, now)

    def summary(self, c, app, screen):
        """What the wardrive found, each value at the right, then where its log goes. Long values wrap under their
        label, and the stick scrolls when it all does not fit."""
        lines, face = [], self.bold
        if screen.s["failed"]:
            lines += [("", part, RED) for part in c.wrap(screen.s["failed"], self.size - 10, self.small)]
        for label, value in screen.rows():
            color = TEXT if label != "Saved as" or screen.saved else AMBER
            if c.text_width(label, self.small) + c.text_width(value, face) + 8 <= self.size - 10:
                lines.append((label, value, color))
                continue
            lines.append((label, "", color))
            lines += [(None, part, color) for part in c.wrap(value, self.size - 10, face)]
        if not screen.s["failed"]:
            text, color = screen.sentence(app)
            lines += [("", part, color) for part in c.wrap(text, self.size - 10, self.small)]
        height = max(self.small.size + 3, face.size + 2)
        visible = max(1, (self.bottom - self.top - 4) // height)
        self.detail_line = max(0, min(self.detail_line, len(lines) - visible))
        if len(lines) > visible:
            track = self.bottom - self.top - 4
            first = self.top + 2 + self.detail_line * track // len(lines)
            c.line((self.size - 1, first, self.size - 1, first + visible * track // len(lines)), fill=GOLD)
        y = self.top + 3
        for label, value, color in lines[self.detail_line:self.detail_line + visible]:
            if label is None:
                c.text_right(self.size - 5, y, value, face, color)
            elif not label:
                c.text((5, y + face.size - self.small.size), value, self.small, color)
            else:
                c.text((5, y + face.size - self.small.size), label, self.small, MUTED)
                if value:
                    c.text_right(self.size - 5, y, value, face, color)
            y += height

    def render(self, app, banners):
        screen = app.screen
        self.sync(screen)
        if isinstance(screen, screens.Splash):
            source = Canvas(plain=True)
            screen.render(source, app)
            return splash.fit_square(source.image, self.size)
        c = self.canvas()
        self.heading(c, getattr(screen, "short_title", "") or screen.title or "Quartermaster", app.hw.battery)
        foot = "OK select · K3 actions"
        if self.mode == "controls":
            self.controls(c)
            foot = "K2 back · K3 home"
        elif self.mode == "actions":
            self.heading(c, ui_message("Actions"), app.hw.battery)
            self.rows(c, [label for label, _ in self.actions], self.index)
            foot = "OK select · K2 back" if self.handheld else "K2 back · K3 home"
        elif self.mode == "pan":
            self.viewport(c, app, screen)
            foot = "Pan with stick · K2 exit"
        elif isinstance(screen, screens.Home):
            self.home(c, app, screen, banners)
            if self.handheld:
                foot = "A select · B quit · X actions"
        elif isinstance(screen, screens.Wardrive):
            self.wardrive(c, app, screen, banners)
            foot = "OK stop · K3 actions"
        elif isinstance(screen, screens.Confirm):
            c.rect((0, 0, self.size, self.bottom), fill=BG)
            self.confirm(c, screen)
            foot = "↔ " + ui_message("Choose").lower() + " · OK " + ui_message("Confirm").lower()
        elif isinstance(screen, screens.Picker):
            self.picker(c, screen)
        elif isinstance(screen, screens.TextInput):
            foot = self.editor(c, screen)
        elif isinstance(screen, screens.PhoneSetup):
            self.phone(c, screen, app)
            foot = "K2 back · K3 actions"
        elif isinstance(screen, screens.Settings):
            self.settings(c, app, screen)
            action = ui_message("Open") if screen.items[screen.index][2] is None else ui_message("Change")
            foot = "↕ " + ui_message("Move").lower() + " · OK " + action.lower()
        elif isinstance(screen, screens.Hardware):
            self.hardware(c, app, screen)
            foot = "↕ device" if self.handheld else "↔ device"
            foot += " · OK choose" if screen.selectable_radio(app) is not None else " · K2 back"
        elif isinstance(screen, screens.Keys):
            self.keys(c, app, screen)
        elif isinstance(screen, screens.Logs):
            self.logs(c, app, screen)
        elif isinstance(screen, screens.Updates):
            state, text = app.update_state()
            y = self.paragraph(c, ui_message("Version %s") % __version__, self.top + 3, GOLD)
            self.paragraph(c, ui_message("Checking…") if state in ("busy", "") else text, y + 3, face=self.small)
            foot = "OK check · K2 back"
        elif isinstance(screen, sky_screens.AircraftList):
            self.aircraft(c, app, screen)
            foot = "OK details · K3 actions" if screen.chosen is not None else "K2 back · K3 actions"
        elif isinstance(screen, sky_screens.AircraftRoute):
            foot = self.route(c, app, screen)
        elif self.handheld and isinstance(screen, (recon_screens.Recon, recon_screens.Categories)):
            foot = screen.handheld(self, c, app)
        elif isinstance(screen, recon_screens.Finder):
            self.finder(c, app, screen)
            foot = "K2 back · K3 actions"
        elif self.handheld and isinstance(screen, recon_screens.ReconDetail):
            self.details(c, app, screen, scrollbar=True)
            if app.recon.device(*screen.key) is not None:
                foot = "A find · B back · X actions" if banners else "↕ scroll · A find · B back"
            else:
                foot = "B back · X actions" if banners else "B back"
        elif isinstance(screen, screens.Summary):
            self.summary(c, app, screen)
            foot = "OK menu · K3 actions"
        elif isinstance(screen, screens.Details):
            self.details(c, app, screen)
            ok = next((label for key, label in screen.hints(app) if key == "OK"), "")
            foot = "↕ " + ui_message("Scroll").lower() + " · OK " + ok.lower() if ok else "↕ scroll · K3 actions" if any(
                name != "pan" for _, name in self.options(app)) else "↕ scroll · K2 back"
        elif isinstance(screen, sky_screens.Captures):
            self.captures(c, app, screen)
            foot = "K2 back · K3 actions"
        elif isinstance(screen, (HGStatus, BiscuitNode, JcmkNode, ListenScreen, NodeMenu, RadioMenu, RadioAssignments,
                                 StatsPages, screens.Nodes,
                                 screens.HomeWifi, screens.IgnoreList, screens.MySounds, recon_screens.Categories,
                                 recon_screens.AlertTypes, recon_screens.MyAlerts, recon_screens.SkipList,
                                 screens.NodeDetail, screens.FlashTargets, screens.Flashing, screens.Pairing)):
            foot = screen.square(self, c, app)
        elif isinstance(screen, screens.About):
            y = self.paragraph(c, "Quartermaster " + __version__, self.top + 3, GOLD)
            y = self.paragraph(c, "R36MAX" if self.handheld else "Raspberry Pi DIY", y + 2)
            if "~" in __version__:
                y = self.paragraph(c, ui_message("Local test preview"), y + 2, MUTED, face=self.small)
            if self.handheld:
                y = self.paragraph(c, "dag nazty", y + 2, MUTED, face=self.small)
            y = self.paragraph(c, "Valleytech Solutions", y + 2, MUTED, face=self.small)
            self.paragraph(c, "GPL-3.0", y + 1, MUTED, face=self.small)
        else:
            self.viewport(c, app, screen)
            foot = "K2 back · K3 actions"
        if not self.mode and not isinstance(screen, screens.Modal) and (
                self.handheld or not isinstance(screen, (screens.Wardrive, screens.Home))):
            message, color, at_top = self.notice_text(app, banners)
            if message:
                lines = c.wrap(message, self.size - 10, self.small)[:3]
                h = len(lines) * (self.small.size + 3) + 3
                if self.handheld:
                    y = self.top + 1 if at_top else self.bottom - h
                    c.rect((1, y - 1, self.size - 2, y + h), fill=SURFACE, outline=color, radius=3)
                    for line in lines:
                        c.text((5, y), line, self.small, color)
                        y += self.small.size + 3
                else:
                    self.notice_box(c, lines, color, self.top if at_top else self.bottom - h - 1)
        self.footer(c, foot)
        if app.recording_alerts.notice:
            app.recording_alerts.draw(c, self.top)
        return c.image

    def notice_text(self, app, banners):
        message, color = "", AMBER
        at_top = app.cfg.get("alert_place") == "top"
        if "drive" in banners:
            view = recon_screens.drive_alert(app)
            if view:
                alert = view["alert"]
                message = category_label(alert.get("category"), alert.get("label") or ui_message("Drive alert"))
        elif "recon" in banners:
            alert = recon_screens.fresh_alert(app)
            if alert:
                message = category_label(alert.get("category"), alert["label"])
                if self.handheld:
                    device = alert.get("name") or alert["address"]
                    message += "\n" + device
                    color = RED if alert.get("follow") or alert["confidence"] >= recon.STRONG else AMBER
        if app.toast_text and time.monotonic() < app.toast_until:
            message, color = app.toast_text, app.toast_color
            at_top = False
        return message.replace(" > ", "\u00a0>\u00a0"), color, at_top

    def notice_box(self, c, lines, color, y):
        h = len(lines) * (self.small.size + 3) + 4
        c.rect((0, y, self.size - 1, y + h - 1), fill=SURFACE, outline=color, radius=3)
        for line in lines:
            c.text((5, y + 1), line, self.small, color)
            y += self.small.size + 3
