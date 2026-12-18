"""Shared pieces of every screen: the base classes, the list behavior and the small formatting helpers."""

from quartermaster.system.language import message as ui_message
from quartermaster.system.language import count_message

import time

from quartermaster.ui import icons
from quartermaster.ui.gfx import (CONTENT_BOTTOM, CONTENT_TOP, LINE, MUTED, TEXT, W, font)


TOP = CONTENT_TOP + 3


WHITE = (255, 255, 255)


class Screen:
    title = ""
    refresh = 1.0
    chrome = True
    text_mode = False

    def hints(self, app):
        return [("Esc", ui_message("Back"))]

    def render(self, c, app):
        raise NotImplementedError

    def handle(self, key, app):
        if key in ("ESC", "BACKSPACE"):
            app.pop()
            return True
        return False

    def closed(self, app):
        """Called once when the screen leaves the stack."""


class Modal(Screen):
    pass


class ListMixin:
    index = 0
    top = 0

    def move(self, key, count, visible):
        if not count:
            return False
        step = {"UP": -1, "DOWN": 1, "PAGEUP": -visible, "PAGEDOWN": visible}.get(key.name)
        if step is None:
            return False
        self.index = max(0, min(count - 1, self.index + step)) if abs(step) > 1 else (self.index + step) % count
        self.clamp(count, visible)
        return True

    def clamp(self, count, visible):
        self.index = max(0, min(self.index, max(0, count - 1)))
        if self.index < self.top:
            self.top = self.index
        if self.index >= self.top + visible:
            self.top = self.index - visible + 1
        self.top = max(0, min(self.top, max(0, count - visible)))

    def scrollbar(self, c, count, visible, x=W - 4, y0=TOP, y1=CONTENT_BOTTOM - 2):
        if count <= visible:
            return
        c.rect((x, y0, x + 1, y1), fill=LINE)
        span = y1 - y0
        height = max(8, span * visible // count)
        y = y0 + (span - height) * self.top // max(1, count - visible)
        c.rect((x - 1, y, x + 2, y + height), fill=MUTED, radius=1)


def empty_state(c, icon, title, detail):
    c.empty = (title, detail)
    icons.draw(c, icon, W // 2 - 14, 40, 28, LINE)
    c.text_center(W // 2, 76, title, font("bold", 12), TEXT)
    for i, line in enumerate(c.wrap(detail, 280, font("ui", 10))[:4]):
        c.text_center(W // 2, 94 + i * 13, line, font("ui", 10), MUTED)


def fmt_rssi(value):
    return "—" if value is None else "%d" % round(value)


def when(epoch):
    return time.strftime("%b %d  %H:%M", time.localtime(epoch)) if epoch else ui_message("Unknown time")


def size_text(size):
    if size >= 1024 * 1024:
        return ui_message("%.1f MB") % (size / 1048576)
    return ui_message("%d KB") % max(1, size // 1024)


def plural(count, word):
    return count_message(count, "%d " + word, "%d " + word + "s")


class Details(Screen, ListMixin):
    """Scrollable list of labelled values."""

    VISIBLE = 10

    def __init__(self, title):
        self.title = title
        self.index = self.top = 0

    def rows(self, app):
        return []

    def hints(self, app):
        return [("F/X", ui_message("Scroll")), ("Esc", ui_message("Back"))]

    def layout(self, c, app):
        out = []
        for label, value, *rest in self.rows(app):
            color = rest[0] if rest else TEXT
            lines = c.wrap(str(value), W - (96 if label else 22), font("mono", 9)) or [""]
            out.append((label, lines[0], color))
            out.extend((None if label else "", line, color) for line in lines[1:])
        return out

    def render(self, c, app):
        rows = self.layout(c, app)
        self.top = max(0, min(self.top, max(0, len(rows) - self.VISIBLE)))
        for i, (label, value, color) in enumerate(rows[self.top:self.top + self.VISIBLE]):
            y = TOP + i * 13
            if label:
                c.ui_text((8, y), label, font("ui", 9), MUTED, width=72)
            c.text((84 if (label or label is None) else 8, y), value, font("mono", 9), color)
        self.index = self.top
        self.scrollbar(c, len(rows), self.VISIBLE)

    def handle(self, key, app):
        step = {"UP": -1, "DOWN": 1, "PAGEUP": -self.VISIBLE, "PAGEDOWN": self.VISIBLE}.get(key.name)
        if step is not None:
            self.top = max(0, self.top + step)
            return True
        return super().handle(key, app)
