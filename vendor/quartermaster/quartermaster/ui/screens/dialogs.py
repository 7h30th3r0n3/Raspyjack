"""Questions asked over the current screen: a choice from a list, a confirmation and a line of text."""

import time

from quartermaster.system.language import message as ui_message
from quartermaster.ui.gfx import (BG, FAINT, GOLD, GOLD_DIM, GOLD_INK, LINE, MUTED, RED, SURFACE,
                                  SURFACE_2, TEXT, W, font)
from quartermaster.ui.screens.base import WHITE, ListMixin, Modal


class Picker(Modal, ListMixin):
    VISIBLE = 6

    def __init__(self, title, options, current=None, on_select=None, *, native_languages=False):
        self.title = title
        self.options = options
        self.on_select = on_select
        self.native_languages = native_languages
        self.index = next((i for i, option in enumerate(options) if option[0] == current), 0)
        self.top = 0
        self.clamp(len(options), self.VISIBLE)

    def hints(self, app):
        return [("OK", ui_message("Select")), ("Esc", ui_message("Cancel"))]

    def render(self, c, app):
        x0, y0, x1 = 34, 20, W - 34
        y1 = y0 + 28 + min(self.VISIBLE, len(self.options)) * 17
        c.rect((x0, y0, x1, y1), fill=SURFACE, outline=GOLD_DIM, radius=7)
        c.text((x0 + 10, y0 + 6), self.title, font("bold", 11), GOLD, width=x1 - x0 - 20)
        for row, (_, label, detail) in enumerate(self.options[self.top:self.top + self.VISIBLE]):
            y = y0 + 24 + row * 17
            selected = self.top + row == self.index
            if selected:
                c.rect((x0 + 4, y, x1 - 4, y + 15), fill=GOLD, radius=4)
            available = x1 - x0 - 24
            if detail:
                available -= min(84, c.text_width(detail, font("mono", 8))) + 4
            wide = c.text((x0 + 10, y + 2), label, font("ui", 11 if self.native_languages else 10), GOLD_INK if selected else TEXT,
                          width=available)
            if detail:
                # What is beside a label never runs over it: it is cut to the room that is left.
                detail = c.fit(detail, max(0, x1 - x0 - 28 - wide), font("mono", 8))
                c.text_right(x1 - 10, y + 3, detail, font("mono", 8), GOLD_INK if selected else MUTED)
        self.scrollbar(c, len(self.options), self.VISIBLE, x=x1 - 3, y0=y0 + 25, y1=y1 - 4)

    def handle(self, key, app):
        if self.move(key, len(self.options), self.VISIBLE):
            return True
        if key == "ENTER":
            app.pop()
            if self.on_select:
                self.on_select(self.options[self.index][0])
            return True
        return super().handle(key, app)


class Confirm(Modal):
    """A question with Cancel and one action. `extra` adds a third choice, (label, callback, what it does), drawn
    as the risky one: the stop dialog's "Stop, don't save". While it is the one chosen, the dialog says what it
    does instead of what the action does: a small screen shows one choice at a time."""

    def __init__(self, title, detail, action, callback, danger=False, default=0, extra=None):
        self.title, self.detail, self.action, self.callback = title, detail, action, callback
        self.danger = danger
        self.choice = default
        self.extra = extra

    @property
    def labels(self):
        return (ui_message("Cancel"), self.action) + ((self.extra[0],) if self.extra else ())

    @property
    def words(self):
        return self.extra[2] if self.extra and self.choice == 2 else self.detail

    def hints(self, app):
        return [("Z/C", ui_message("Choose")), ("OK", ui_message("Confirm")), ("Esc", ui_message("Cancel"))]

    def render(self, c, app):
        labels = self.labels
        x0, y0, x1, y1 = (36, 32, W - 36, 136) if len(labels) == 2 else (8, 32, W - 8, 136)
        c.rect((x0, y0, x1, y1), fill=SURFACE, outline=LINE, radius=8)
        c.text((x0 + 12, y0 + 9), self.title, font("bold", 12), TEXT, width=x1 - x0 - 24)
        for i, line in enumerate(c.wrap(self.words, x1 - x0 - 24, font("ui", 9))[:4]):
            c.text((x0 + 12, y0 + 28 + i * 12), line, font("ui", 9), MUTED)
        width = (x1 - x0 - 24 - 6 * (len(labels) - 1)) // len(labels)
        for i, label in enumerate(labels):
            x = x0 + 12 + i * (width + 6)
            selected = i == self.choice
            risky = i == 2 or self.danger and i == 1
            fill = (RED if risky else GOLD) if selected else SURFACE_2
            c.rect((x, y1 - 25, x + width, y1 - 8), fill=fill, radius=5)
            c.text((x + width // 2, y1 - 22), label, font("bold", 10),
                   (WHITE if risky else GOLD_INK) if selected else TEXT, width=width - 8, anchor="ma")

    def handle(self, key, app):
        if key.name in ("LEFT", "RIGHT", "TAB", "UP", "DOWN"):
            if not key.repeat:
                step = -1 if key.name in ("LEFT", "UP") else 1
                self.choice = (self.choice + step) % len(self.labels)
        elif key == "ENTER":
            app.pop()
            if self.choice == 1:
                self.callback()
            elif self.choice == 2:
                self.extra[1]()
        elif key == "Y":
            app.pop()
            self.callback()
        elif key in ("N", "ESC", "BACKSPACE"):
            app.pop()
        else:
            return False
        return True


class TextInput(Modal):
    refresh = 0.5
    SYMBOLS = "-_.@:/!#$%&*+=?~()[]{}<>'\"`^|\\,;"
    COLUMNS = 16

    PEEK = 1.5

    def __init__(self, title, on_submit, initial="", hint="", limit=64, secret=False, strip=True, peek=False,
                 ok=ui_message("Save")):
        """secret hides what is typed. peek then shows the newest character for a moment, as a phone does, so a
        password can be typed on small keys. strip False keeps the spaces at both ends of what is saved. ok is the
        word for what OK does with the text."""
        self.title, self.on_submit, self.hint, self.limit = title, on_submit, hint, limit
        self.secret, self.strip, self.peek, self.ok = secret, strip, peek, ok
        self.value = initial
        self.picking = False
        self.cell = 0
        self.typed = None

    @property
    def text_mode(self):
        return not self.picking

    def hints(self, app):
        if self.picking:
            return [("F/X/Z/C", ui_message("Move")), ("OK", ui_message("Add")), ("Tab", ui_message("Close"))]
        return [("OK", self.ok), ("Tab", ui_message("Symbols")), ("Del", ui_message("Erase")), ("Esc", ui_message("Cancel"))]

    def render(self, c, app):
        x0, y0, x1, y1 = 14, 38, W - 14, 122
        c.rect((x0, y0, x1, y1), fill=SURFACE, outline=GOLD_DIM, radius=8)
        c.text((x0 + 12, y0 + 8), self.title, font("bold", 11), GOLD, width=x1 - x0 - 24)
        c.rect((x0 + 10, y0 + 28, x1 - 10, y0 + 48), fill=BG, outline=LINE, radius=4)
        shown = self.display_value()[-41:]
        width = c.text((x0 + 16, y0 + 32), shown, font("mono", 10), TEXT)
        if int(time.monotonic() * 2) % 2 == 0:
            c.rect((x0 + 17 + width, y0 + 32, x0 + 18 + width, y0 + 44), fill=GOLD)
        if self.picking:
            for i, symbol in enumerate(self.SYMBOLS):
                x, y = x0 + 18 + i % self.COLUMNS * 16, y0 + 52 + i // self.COLUMNS * 15
                if i == self.cell:
                    c.rect((x, y, x + 15, y + 13), fill=GOLD, radius=3)
                c.put((x + 8, y + 7), symbol, font("monob", 12), GOLD_INK if i == self.cell else TEXT, "mm")
            return
        c.text_right(x1 - 12, y0 + 53, ui_message("%d typed") % len(self.value), font("mono", 8), FAINT)
        for i, line in enumerate(c.wrap(self.hint, x1 - x0 - 90, font("ui", 8))[:3]):
            c.text((x0 + 12, y0 + 53 + i * 10), line, font("ui", 8), MUTED)

    def insert(self, text):
        if len(self.value) < self.limit:
            self.value += text
            self.typed = time.monotonic()

    def display_value(self):
        if not self.secret:
            return self.value
        if self.peek and self.value and self.typed is not None and time.monotonic() - self.typed < self.PEEK:
            return "•" * (len(self.value) - 1) + self.value[-1]
        return "•" * len(self.value)

    def handle(self, key, app):
        if self.picking:
            return self.pick(key)
        if key == "ENTER":
            app.pop()
            if self.value.strip():
                self.on_submit(self.value.strip() if self.strip else self.value)
        elif key == "ESC":
            app.pop()
        elif key == "TAB":
            self.picking = True
        elif key.name in ("BACKSPACE", "DELETE"):
            self.value, self.typed = self.value[:-1], None
        elif key.char and key.char.isprintable():
            self.insert(key.char)
        else:
            return False
        return True

    def pick(self, key):
        step = {"LEFT": -1, "RIGHT": 1, "UP": -self.COLUMNS, "DOWN": self.COLUMNS}.get(key.name)
        if step:
            self.cell = (self.cell + step) % len(self.SYMBOLS)
        elif key == "ENTER":
            self.insert(self.SYMBOLS[self.cell])
            self.picking = False
        elif key in ("TAB", "ESC"):
            self.picking = False
        elif key.name in ("BACKSPACE", "DELETE"):
            self.value, self.typed = self.value[:-1], None
        else:
            return False
        return True
