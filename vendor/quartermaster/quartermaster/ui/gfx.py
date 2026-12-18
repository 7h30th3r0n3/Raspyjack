"""Themes, fonts and drawing primitives for the 320x170 CardputerZero screen.

The colors written here are the Dark theme: a near-black ground with brass-gold accents from the Quartermaster
spyglass. Screens name these colors whatever theme is on, and a canvas draws each one as the theme shows it.
"""

from functools import lru_cache
import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from quartermaster.system.names import one_line
from quartermaster.ui import textlayout

W, H = 320, 170
ASSETS = Path(__file__).resolve().parent.parent / "assets"

BG = (4, 7, 10)
SURFACE = (13, 19, 23)
SURFACE_2 = (20, 29, 35)
LINE = (32, 45, 52)
GREEN = (77, 255, 77)
TEXT = (234, 241, 237)
MUTED = (136, 153, 146)
FAINT = (86, 100, 95)
AMBER = (255, 178, 36)
RED = (255, 84, 84)
CYAN = (64, 214, 255)
GOLD = (245, 179, 1)
GOLD_DIM = (96, 70, 4)
GOLD_INK = (26, 18, 0)
VIOLET = (178, 140, 255)

BAND_COLOR = {"2.4": GREEN, "5": CYAN, "6": VIOLET}
WHITE = (255, 255, 255)
PINK = (255, 120, 200)
HACKER = (180, 140, 255)
ROSE = (255, 80, 150)
ALARM_FILL, WATCH_FILL, GLASS_FILL = (70, 12, 14), (60, 44, 8), (40, 28, 70)
BANNER_TEXT = (230, 220, 210)


# The heat of a fox hunt, from very cold to holy moly: ice blue through yellow and red to white hot.
HEAT = ((96, 156, 255), (60, 205, 232), (255, 220, 60), (255, 166, 44), (255, 110, 40), (255, 52, 72),
        (255, 244, 214))


def mix(color, ground, part):
    """The color laid over the ground at this strength, from 0 to 1."""
    return tuple(int(round(g + (c - g) * part)) for c, g in zip(color, ground))


def heat_dim(colors, ground):
    """The heat colors as unlit marks on the ground."""
    return tuple(mix(color, ground, 0.26) for color in colors)


HEAT_DIM = heat_dim(HEAT, BG)


def dim(color):
    """The color at half its light, for a mark that blinks."""
    return tuple(part // 2 for part in color)


def lift(color):
    """A banner's fill at twice its light, for its sign while the banner is not lit."""
    return tuple(part * 2 for part in color)


LIGHT = {
    BG: (246, 247, 244), SURFACE: (233, 236, 231), SURFACE_2: (220, 225, 219), LINE: (186, 194, 187),
    TEXT: (18, 24, 22), MUTED: (82, 95, 89), FAINT: (124, 135, 129),
    GREEN: (0, 120, 38), AMBER: (164, 80, 0), RED: (196, 26, 32), CYAN: (0, 106, 152), VIOLET: (104, 64, 200),
    GOLD: (132, 90, 0), GOLD_DIM: (238, 220, 170), GOLD_INK: (255, 250, 235),
    PINK: (184, 20, 116), HACKER: (112, 72, 208), ROSE: (196, 16, 92),
    ALARM_FILL: (255, 222, 222), WATCH_FILL: (255, 236, 190), GLASS_FILL: (232, 222, 255),
    BANNER_TEXT: (60, 48, 44),
    dim(RED): (232, 150, 150), dim(AMBER): (226, 186, 130),
    lift(ALARM_FILL): (226, 150, 150), lift(WATCH_FILL): (214, 184, 120), lift(GLASS_FILL): (188, 170, 236),
}
LIGHT_HEAT = ((24, 88, 214), (0, 122, 160), (150, 116, 0), (190, 96, 0), (204, 62, 0), (196, 18, 44),
              (140, 0, 120))
LIGHT.update(zip(HEAT, LIGHT_HEAT))
LIGHT.update(zip(HEAT_DIM, heat_dim(LIGHT_HEAT, LIGHT[BG])))
BWM = {
    BG: (0, 0, 0), SURFACE: (18, 4, 5), SURFACE_2: (44, 8, 10), LINE: (92, 16, 18),
    TEXT: (255, 238, 234), MUTED: (196, 128, 124), FAINT: (132, 72, 70),
    GREEN: (242, 242, 242), AMBER: (255, 140, 40), RED: (255, 80, 80), CYAN: (255, 170, 170), VIOLET: (232, 52, 112),
    GOLD: (253, 0, 0), GOLD_DIM: (72, 0, 0), GOLD_INK: (0, 0, 0),
    PINK: (255, 120, 160), HACKER: (255, 200, 200), ROSE: (255, 60, 120),
    ALARM_FILL: (84, 0, 0), WATCH_FILL: (44, 14, 0), GLASS_FILL: (56, 0, 20),
    BANNER_TEXT: (255, 214, 208),
    dim(RED): (127, 40, 40), dim(AMBER): (127, 70, 20),
    lift(ALARM_FILL): (150, 20, 20), lift(WATCH_FILL): (104, 44, 6), lift(GLASS_FILL): (120, 0, 44),
}
BWM_HEAT = ((150, 150, 164), (205, 205, 212), (255, 214, 204), (255, 156, 136), (255, 96, 84), (253, 16, 16),
            (255, 255, 255))
BWM.update(zip(HEAT, BWM_HEAT))
BWM.update(zip(HEAT_DIM, heat_dim(BWM_HEAT, BWM[BG])))
WDGWARS = {
    BG: (0, 0, 0), SURFACE: (8, 10, 20), SURFACE_2: (24, 18, 50), LINE: (0, 72, 84),
    TEXT: (224, 224, 224), MUTED: (139, 148, 158), FAINT: (96, 104, 118),
    GREEN: (0, 228, 54), AMBER: (251, 191, 36), RED: (255, 0, 77), CYAN: (168, 85, 247), VIOLET: (255, 45, 149),
    GOLD: (0, 229, 255), GOLD_DIM: (0, 70, 84), GOLD_INK: (0, 0, 0),
    PINK: (240, 171, 252), HACKER: (192, 132, 252), ROSE: (255, 80, 150),
    ALARM_FILL: (64, 0, 20), WATCH_FILL: (52, 40, 0), GLASS_FILL: (40, 16, 72),
    BANNER_TEXT: (192, 192, 192),
    dim(RED): (127, 0, 38), dim(AMBER): (125, 95, 18),
    lift(ALARM_FILL): (128, 0, 40), lift(WATCH_FILL): (104, 80, 0), lift(GLASS_FILL): (84, 42, 124),
}
WDGWARS_HEAT = ((0, 128, 255), (0, 229, 255), (168, 85, 247), (206, 72, 236), (255, 45, 149), (255, 0, 77),
                (255, 250, 252))
WDGWARS.update(zip(HEAT, WDGWARS_HEAT))
WDGWARS.update(zip(HEAT_DIM, heat_dim(WDGWARS_HEAT, WDGWARS[BG])))
THEMES = {"dark": None, "light": LIGHT, "bwm": BWM, "wdgwars": WDGWARS}
ON_LIGHT = {"quartermaster-logo-dark.png": "quartermaster-logo.png"}
WHITE_ART = ("biscuitshop-logo.png", "jcmk-logo.png")
_inks, _light = None, False


def set_theme(name):
    """Draw in this theme from the next frame on. An unknown name, or a Pillow that does not let a canvas change
    the colors it is given, leaves the Dark theme on. Returns the theme in use."""
    global _inks, _light
    _inks = THEMES.get(name)
    if _inks is not None:
        probe = Canvas((1, 1))
        probe.rect((0, 0, 0, 0), fill=TEXT)
        if probe.image.getpixel((0, 0)) != _inks[TEXT]:
            _inks = None
    _light = _inks is not None and sum(_inks[BG]) > sum(_inks[TEXT])
    return next(key for key, inks in THEMES.items() if inks is _inks)


def themed(color):
    """The color as the theme in use shows it. The Dark theme shows every color as written."""
    if _inks is None:
        return color
    try:
        return _inks.get(color, color)
    except TypeError:
        return color


class _ThemeDraw(ImageDraw.ImageDraw):
    """Draws every color it is given as the theme in use shows it."""

    def _getink(self, ink, fill=None):
        return super()._getink(themed(ink), themed(fill))

STATUS_H = 18
FOOTER_H = 15
CONTENT_TOP = STATUS_H + 1
CONTENT_BOTTOM = H - FOOTER_H - 1


@lru_cache(maxsize=None)
def font(kind="ui", size=11):
    files = {
        "display": "InterDisplay-ExtraBold.otf",
        "ui": "Inter-SemiBold.otf",
        "bold": "Inter-Bold.otf",
        "mono": "JetBrainsMono-Regular.ttf",
        "monob": "JetBrainsMono-Bold.ttf",
    }
    try:
        return ImageFont.truetype(str(ASSETS / "fonts" / files[kind]), size)
    except OSError:
        return ImageFont.load_default()


@lru_cache(maxsize=None)
def image(name, size=None):
    path = ASSETS / name
    with Image.open(path) as source:
        result = source.convert("RGBA")
    if size:
        result.thumbnail(size, Image.Resampling.LANCZOS)
    return result


@lru_cache(maxsize=None)
def stencil(name, size, color):
    """A picture drawn in white only, in another color."""
    shape = image(name, size)
    picture = Image.new("RGBA", shape.size, tuple(color) + (0,))
    picture.putalpha(shape.getchannel("A"))
    return picture


@lru_cache(maxsize=8192)
def _length(f, text, direction=None, language=None):
    return f.getlength(text, "L", **textlayout.options(direction, language))


@lru_cache(maxsize=1024)
def _stamp(f, text, anchor, fx, fy, direction=None, language=None):
    """The text as a mask, and where its corner goes from the drawing point.

    Drawing glyphs is by far the slowest part of a frame and most strings are the same on the
    next frame, so each is drawn once and pasted from then on.
    """
    options = textlayout.options(direction, language)
    left, top, right, bottom = f.getbbox(text, anchor=anchor, **options)
    ox, oy = 1 - min(left, 0), 1 - min(top, 0)
    mask = Image.new("L", (ox + max(right, 0) + 2, oy + max(bottom, 0) + 2))
    ImageDraw.Draw(mask).text((ox + fx, oy + fy), text, font=f, fill=255, anchor=anchor, **options)
    box = mask.getbbox()
    if box is None:
        return None
    return mask.crop(box), box[0] - ox, box[1] - oy


class Canvas:
    """A PIL image with the handful of primitives the screens need."""

    def __init__(self, size=(W, H), plain=False):
        """`plain` draws every color as written, whatever theme is on: the boot animation is its own picture."""
        self.plain = plain or _inks is None
        self.image = Image.new("RGB", size, self.hue(BG))
        self.draw = ImageDraw.Draw(self.image) if self.plain else _ThemeDraw(self.image)
        self.selected_row = None
        self.empty = None

    def hue(self, color):
        """The color as this canvas draws it."""
        return color if self.plain else themed(color)

    def art(self, name, size=None):
        """A picture from the assets as it reads on this canvas. On a light ground the spyglass has its dark
        outline, and a picture drawn in white only is in the color of the text."""
        if self.plain or not _light:
            return image(name, size)
        if name in WHITE_ART:
            return stencil(name, size, themed(TEXT))
        return image(ON_LIGHT.get(name, name), size)

    def text_width(self, text, f, *, direction=None):
        direction = direction or textlayout.ui_direction(text)
        text = one_line(text)
        face, language = textlayout.resolve(f, text)
        return _length(face, text, direction, language)

    def ink(self, xy, text, f, anchor="la", *, direction=None):
        direction = direction or textlayout.ui_direction(text)
        text = one_line(text)
        face, language = textlayout.resolve(f, text)
        x, y = xy
        stamp = _stamp(face, text, anchor, math.modf(x)[0], math.modf(y)[0], direction, language)
        return (int(x) + stamp[1], int(x) + stamp[1] + stamp[0].width) if stamp else (x, x)

    def put(self, xy, text, f, fill=TEXT, anchor="la", *, direction=None):
        """Draw the text exactly as given, at the anchor."""
        direction = direction or textlayout.ui_direction(text)
        text = one_line(text)
        f, language = textlayout.resolve(f, text)
        x, y = xy
        fx, fy = math.modf(x)[0], math.modf(y)[0]
        if fx < 0 or fy < 0 or not isinstance(f, ImageFont.FreeTypeFont):
            self.draw.text(xy, text, font=f, fill=fill, anchor=anchor,
                           **textlayout.options(direction, language))
            return
        stamp = _stamp(f, text, anchor, fx, fy, direction, language)
        if stamp:
            mask, dx, dy = stamp
            self.draw.bitmap((int(x) + dx, int(y) + dy), mask, fill)

    def fit(self, text, width, f, *, direction=None):
        direction = direction or textlayout.ui_direction(text)
        text = one_line(text)
        if self.text_width(text, f, direction=direction) <= width:
            return text
        if self.text_width("…", f, direction=direction) > width:
            return ""
        units = text if text.isascii() else textlayout.clusters(text)
        lo, hi = 0, len(units)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            prefix = "".join(units[:mid]).rstrip()
            if self.text_width(textlayout.balanced(prefix) + "…", f, direction=direction) <= width:
                lo = mid
            else:
                hi = mid - 1
        return textlayout.balanced("".join(units[:lo]).rstrip()) + "…"

    def text(self, xy, text, f, fill=TEXT, width=None, anchor="la", *, direction=None):
        direction = direction or textlayout.ui_direction(text)
        if width is not None:
            text = self.fit(text, width, f, direction=direction)
        if direction is None:
            self.put(xy, text, f, fill, anchor)
        else:
            self.put(xy, text, f, fill, anchor, direction=direction)
        return self.text_width(text, f, direction=direction)

    def ui_text(self, xy, text, f, fill=TEXT, width=None, anchor="la"):
        """Draw a localized field at its logical start; translate before calling.

        A bounded RTL field begins at its right edge. Physical data coordinates,
        plots, icons and ordinary put/text calls are not mirrored.
        """
        from quartermaster.system import language
        direction = "rtl" if language.direction() == "rtl" else None
        if direction == "rtl" and width is not None and anchor.startswith("l"):
            xy, anchor = (xy[0] + width, xy[1]), "r" + anchor[1:]
        return self.text(xy, text, f, fill, width, anchor, direction=direction)

    def text_right(self, x, y, text, f, fill=TEXT):
        self.put((x, y), text, f, fill, "ra")

    def text_center(self, x, y, text, f, fill=TEXT):
        self.put((x, y), text, f, fill, "ma")

    def wrap(self, text, width, f, *, direction=None):
        direction = direction or textlayout.ui_direction(text)
        lines = []
        text = str(text)
        has_isolates = any(c in text for c in "\u2066\u2067\u2068")
        for paragraph in text.split("\n"):
            words, line = paragraph.split(" "), ""
            for word in words:
                trial = (line + " " + word).strip()
                if self.text_width(trial, f, direction=direction) <= width:
                    line = trial
                    continue
                if line:
                    lines.append(line)
                while self.text_width(word, f, direction=direction) > width:
                    if word.isascii():
                        cut = len(self.fit(word, width, f, direction=direction).rstrip("…")) or 1
                        lines.append(word[:cut] if self.text_width(word[:cut], f) <= width else "")
                        word = word[cut:]
                    else:
                        units = textlayout.line_units(word)
                        cut = 0
                        for index in range(1, len(units) + 1):
                            prefix = textlayout.balanced("".join(units[:index]))
                            if self.text_width(prefix, f, direction=direction) > width:
                                break
                            cut = index
                        if not cut:
                            lines.append(self.fit(units[0], width, f, direction=direction))
                            cut = 1
                        else:
                            lines.append("".join(units[:cut]))
                        word = "".join(units[cut:])
                line = word
            lines.append(line)
        return textlayout.balance_lines(lines) if has_isolates else lines

    def rect(self, box, fill=None, outline=None, radius=0, width=1):
        if radius:
            self.draw.rounded_rectangle(box, radius=radius, fill=fill, outline=outline, width=width)
        else:
            self.draw.rectangle(box, fill=fill, outline=outline, width=width)

    def line(self, points, fill=LINE, width=1):
        self.draw.line(points, fill=fill, width=width)

    def paste(self, img, xy):
        self.image.paste(img, (int(xy[0]), int(xy[1])), img if img.mode == "RGBA" else None)

    def select(self, y, height=15, x0=4, x1=W - 8):
        """Highlight behind the chosen row of a list."""
        self.selected_row = (y, y + height)
        self.rect((x0, y, x1, y + height), fill=SURFACE_2, radius=3)
        self.rect((x0, y + 2, x0 + 1, y + height - 2), fill=GOLD)

    def pill(self, x, y, text, f, fg, bg, pad=4, height=None, radius=None):
        w = int(self.text_width(text, f)) + pad * 2
        h = height or (f.size + 4)
        self.rect((x, y, x + w, y + h), fill=bg, radius=h // 2 if radius is None else radius)
        self.put((x + pad, y + h / 2), text, f, fg, "lm")
        return w

    def tag(self, x, y, text, color, width=19):
        self.rect((x, y, x + width, y + 11), fill=color, radius=3)
        self.put((x + width / 2 + 0.5, y + 6), text, font("monob", 9), BG, "mm")
        return width + 2

    def keycap(self, x, y, key, label):
        f = font("monob", 8)
        w = int(self.text_width(key, f)) + 6
        self.rect((x, y, x + w, y + 10), fill=SURFACE_2, outline=LINE, radius=2)
        self.put((x + w / 2, y + 5), key, f, TEXT, "mm")
        x += w + 3
        t = font("ui", 9)
        self.put((x, y + 5), label, t, MUTED, "lm")
        return w + 3 + int(self.text_width(label, t)) + 8

    def progress(self, box, fraction, fg=GOLD, bg=SURFACE_2):
        x0, y0, x1, y1 = box
        self.rect(box, fill=bg, radius=(y1 - y0) // 2)
        fraction = max(0.0, min(1.0, fraction))
        if fraction > 0:
            self.rect((x0, y0, x0 + max(y1 - y0, int((x1 - x0) * fraction)), y1), fill=fg, radius=(y1 - y0) // 2)

    def battery(self, x, y, percent, color, edge):
        """A battery 22 wide and 10 high, filled from the left up to the percentage."""
        self.rect((x, y, x + 19, y + 9), outline=edge, radius=2)
        self.rect((x + 20, y + 3, x + 21, y + 6), fill=edge)
        if percent > 0:
            self.rect((x + 2, y + 2, x + 1 + max(1, round(16 * percent / 100)), y + 7), fill=color)
        return 22

    def signal_bars(self, x, y, rssi, color=None):
        """Four ascending bars; -95 dBm is one, -55 dBm or better is all four."""
        level = 0 if rssi is None else max(1, min(4, int((rssi + 95) / 13) + 1))
        color = color or (GREEN if level >= 3 else AMBER if level == 2 else RED)
        for i in range(4):
            h = 3 + i * 2
            self.rect((x + i * 4, y + 9 - h, x + i * 4 + 2, y + 9), fill=color if i < level else LINE)
        return 16


def rssi_color(rssi):
    if rssi is None:
        return FAINT
    if rssi >= -67:
        return GREEN
    if rssi >= -82:
        return AMBER
    return RED


def ago(seconds):
    if seconds is None:
        return "—"
    seconds = max(0, int(seconds))
    if seconds < 60:
        return "%ds" % seconds
    if seconds < 3600:
        return "%dm" % (seconds // 60)
    if seconds < 86400:
        return "%dh" % (seconds // 3600)
    return "%dd" % (seconds // 86400)


def clock(seconds):
    seconds = int(seconds)
    return "%02d:%02d:%02d" % (seconds // 3600, seconds // 60 % 60, seconds % 60)


def distance_m(a, b):
    lat1, lon1 = map(math.radians, a)
    lat2, lon2 = map(math.radians, b)
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371000 * math.asin(math.sqrt(h))


def bearing(a, b):
    lat1, lon1 = map(math.radians, a)
    lat2, lon2 = map(math.radians, b)
    y = math.sin(lon2 - lon1) * math.cos(lat2)
    x = math.cos(lat1) * math.sin(lat2) - math.sin(lat1) * math.cos(lat2) * math.cos(lon2 - lon1)
    return (math.degrees(math.atan2(y, x)) + 360) % 360


def compass(degrees):
    return ("N", "NE", "E", "SE", "S", "SW", "W", "NW")[int((degrees + 22.5) // 45) % 8]


def human_distance(meters):
    if meters < 1000:
        return "%d m" % meters
    return "%.1f km" % (meters / 1000)
