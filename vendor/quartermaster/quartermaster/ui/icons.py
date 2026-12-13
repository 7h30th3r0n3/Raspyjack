"""Small icons, drawn large and scaled down so their edges stay smooth at any size."""

from functools import lru_cache, partial

from PIL import Image, ImageChops, ImageDraw

from quartermaster.ui.gfx import image

INK, HOLE = 255, 0
BISCUIT_LOGO, BISCUIT_WHOLE, BISCUIT_GAIN = "biscuitshop-logo.png", 24, 1.6
JCMK_LOGO, JCMK_GAIN = "jcmk-logo.png", 1.5
LOGOS = {"node": ("biscuit", "jcmk")}


def _disc(d, cx, cy, r, fill=INK):
    d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=fill)


def _arc(d, cx, cy, r, start, end, width):
    d.arc((cx - r, cy - r, cx + r, cy + r), start, end, fill=INK, width=int(width))


def wifi(d, s):
    cx, cy = s * 0.5, s * 0.82
    for r in (0.70, 0.48, 0.26):
        _arc(d, cx, cy, s * r, 225, 315, max(1, s * 0.11))
    _disc(d, cx, cy - s * 0.02, s * 0.09)


def eye(d, s):
    d.chord((s * 0.04, s * 0.22, s * 0.96, s * 1.04), 200, 340, fill=INK)
    d.chord((s * 0.04, -s * 0.04, s * 0.96, s * 0.78), 20, 160, fill=INK)
    _disc(d, s * 0.5, s * 0.5, s * 0.18, HOLE)
    _disc(d, s * 0.5, s * 0.5, s * 0.08)


def _rounded(d, box, radius, snap):
    # Pillow 9 and 11 round fractional corners differently. On the small
    # Waveshare tiles this can move an entire edge of the icon.
    if snap:
        box = tuple(map(round, box))
    d.rounded_rectangle(box, radius=radius, fill=INK)


def folder(d, s, *, snap=False):
    _rounded(d, (s * 0.06, s * 0.18, s * 0.46, s * 0.42), s * 0.06, snap)
    _rounded(d, (s * 0.06, s * 0.32, s * 0.94, s * 0.84), s * 0.08, snap)


def cloud(d, s):
    _disc(d, s * 0.27, s * 0.60, s * 0.19)
    _disc(d, s * 0.47, s * 0.42, s * 0.23)
    _disc(d, s * 0.72, s * 0.58, s * 0.21)
    d.rectangle((s * 0.27, s * 0.58, s * 0.72, s * 0.79), fill=INK)
    d.polygon([(s * 0.50, s * 0.36), (s * 0.67, s * 0.56), (s * 0.33, s * 0.56)], fill=HOLE)
    d.rectangle((s * 0.445, s * 0.54, s * 0.555, s * 0.72), fill=HOLE)


def chip(d, s, *, snap=False):
    _rounded(d, (s * 0.22, s * 0.22, s * 0.78, s * 0.78), s * 0.08, snap)
    d.rectangle((s * 0.37, s * 0.37, s * 0.63, s * 0.63), fill=HOLE)
    w = s * 0.045
    for t in (0.34, 0.50, 0.66):
        d.rectangle((s * t - w, s * 0.06, s * t + w, s * 0.22), fill=INK)
        d.rectangle((s * t - w, s * 0.78, s * t + w, s * 0.94), fill=INK)
        d.rectangle((s * 0.06, s * t - w, s * 0.22, s * t + w), fill=INK)
        d.rectangle((s * 0.78, s * t - w, s * 0.94, s * t + w), fill=INK)


def sliders(d, s):
    w = max(1, int(s * 0.09))
    for i, knob in enumerate((0.30, 0.68, 0.45)):
        y = s * (0.22 + i * 0.28)
        d.line((s * 0.08, y, s * 0.92, y), fill=INK, width=w)
        _disc(d, s * knob, y, s * 0.13)
        _disc(d, s * knob, y, s * 0.055, HOLE)


def key(d, s):
    _disc(d, s * 0.28, s * 0.50, s * 0.23)
    _disc(d, s * 0.25, s * 0.50, s * 0.09, HOLE)
    d.rectangle((s * 0.46, s * 0.44, s * 0.95, s * 0.56), fill=INK)
    d.rectangle((s * 0.68, s * 0.56, s * 0.77, s * 0.73), fill=INK)
    d.rectangle((s * 0.84, s * 0.56, s * 0.93, s * 0.68), fill=INK)


def anchor(d, s):
    w = max(1, int(s * 0.10))
    d.ellipse((s * 0.38, s * 0.04, s * 0.62, s * 0.28), outline=INK, width=max(1, int(s * 0.07)))
    d.line((s * 0.5, s * 0.26, s * 0.5, s * 0.92), fill=INK, width=w)
    d.line((s * 0.30, s * 0.40, s * 0.70, s * 0.40), fill=INK, width=w)
    _arc(d, s * 0.5, s * 0.54, s * 0.38, 15, 165, w)
    d.polygon([(s * 0.74, s * 0.56), (s * 0.98, s * 0.50), (s * 0.94, s * 0.76)], fill=INK)
    d.polygon([(s * 0.26, s * 0.56), (s * 0.02, s * 0.50), (s * 0.06, s * 0.76)], fill=INK)


def pin(d, s):
    _disc(d, s * 0.5, s * 0.38, s * 0.30)
    d.polygon([(s * 0.245, s * 0.52), (s * 0.755, s * 0.52), (s * 0.5, s * 0.96)], fill=INK)
    _disc(d, s * 0.5, s * 0.38, s * 0.12, HOLE)


def alert(d, s):
    d.polygon([(s * 0.5, s * 0.06), (s * 0.96, s * 0.90), (s * 0.04, s * 0.90)], fill=INK)
    d.line((s * 0.5, s * 0.36, s * 0.5, s * 0.62), fill=HOLE, width=max(1, int(s * 0.10)))
    _disc(d, s * 0.5, s * 0.75, s * 0.06, HOLE)


def record(d, s):
    _disc(d, s * 0.5, s * 0.5, s * 0.36)


def phone(d, s):
    d.rounded_rectangle((s * 0.26, s * 0.04, s * 0.74, s * 0.96), radius=s * 0.10, fill=INK)
    d.rectangle((s * 0.33, s * 0.16, s * 0.67, s * 0.76), fill=HOLE)
    _disc(d, s * 0.5, s * 0.86, s * 0.045, HOLE)


def bolt(d, s):
    d.polygon([(s * 0.60, s * 0.02), (s * 0.16, s * 0.58), (s * 0.46, s * 0.58), (s * 0.38, s * 0.98),
               (s * 0.84, s * 0.40), (s * 0.54, s * 0.40)], fill=INK)


def podium(d, s):
    for left, top in ((0.06, 0.52), (0.37, 0.10), (0.68, 0.34)):
        d.rounded_rectangle((round(s * left), round(s * top), round(s * (left + 0.26)) - 1, round(s * 0.94) - 1),
                            radius=round(s * 0.05), fill=INK)


def tower(d, s):
    """A mast that sends to both sides."""
    cx, cy = s * 0.5, s * 0.34
    for r in (0.27, 0.45):
        _arc(d, cx, cy, s * r, 140, 220, max(1, s * 0.12))
        _arc(d, cx, cy, s * r, 320, 40, max(1, s * 0.12))
    d.polygon([(cx - s * 0.07, cy), (cx + s * 0.07, cy), (cx + s * 0.25, s * 0.96), (cx - s * 0.25, s * 0.96)],
              fill=INK)
    _disc(d, cx, cy, s * 0.12)


def plane(d, s):
    """An aircraft seen from above, nose up."""
    d.polygon([(s * 0.50, s * 0.03), (s * 0.58, s * 0.16), (s * 0.58, s * 0.38), (s * 0.97, s * 0.60),
               (s * 0.97, s * 0.70), (s * 0.58, s * 0.60), (s * 0.56, s * 0.80), (s * 0.70, s * 0.90),
               (s * 0.70, s * 0.97), (s * 0.50, s * 0.92), (s * 0.30, s * 0.97), (s * 0.30, s * 0.90),
               (s * 0.44, s * 0.80), (s * 0.42, s * 0.60), (s * 0.03, s * 0.70), (s * 0.03, s * 0.60),
               (s * 0.42, s * 0.38), (s * 0.42, s * 0.16)], fill=INK)


def mesh(d, s):
    """Three nodes that reach each other."""
    points = ((s * 0.50, s * 0.17), (s * 0.15, s * 0.80), (s * 0.85, s * 0.80))
    for i, start in enumerate(points):
        d.line([start, points[(i + 1) % 3]], fill=INK, width=max(1, round(s * 0.08)))
    for x, y in points:
        _disc(d, x, y, s * 0.15)


def speaker(d, s):
    """A loudspeaker seen from the side, with the sound it gives."""
    d.polygon([(s * 0.06, s * 0.36), (s * 0.24, s * 0.36), (s * 0.50, s * 0.12), (s * 0.50, s * 0.88),
               (s * 0.24, s * 0.64), (s * 0.06, s * 0.64)], fill=INK)
    for r in (0.20, 0.38):
        _arc(d, s * 0.50, s * 0.50, s * r, 310, 50, max(1, s * 0.10))


ICONS = {"speaker": speaker, "wifi": wifi, "eye": eye, "folder": folder, "cloud": cloud, "chip": chip, "sliders": sliders, "key": key,
         "hat-folder": partial(folder, snap=True), "hat-chip": partial(chip, snap=True),
         "anchor": anchor, "pin": pin, "alert": alert, "record": record, "phone": phone, "bolt": bolt,
         "podium": podium, "tower": tower, "plane": plane, "mesh": mesh}


@lru_cache(maxsize=None)
def biscuit(size):
    """The Biscuit Shop logo as an icon, its thin lines drawn stronger so that they stay clear. From BISCUIT_WHOLE
    pixels up it is the whole logo. Smaller than that the ring of words around it cannot be read, so it is the
    biscuit in its middle."""
    shape = image(BISCUIT_LOGO).getchannel("A")
    if size < BISCUIT_WHOLE:
        side = shape.width * 8
        first, last = int(side * 0.26), int(side * 0.74)
        middle = Image.new("L", (side, side), 0)
        ImageDraw.Draw(middle).ellipse((first, first, last, last), fill=INK)
        shape = ImageChops.multiply(shape.resize((side, side), Image.Resampling.LANCZOS), middle)
        shape = shape.crop((first, first, last, last))
    return shape.resize((size, size), Image.Resampling.LANCZOS).point(
        lambda level: min(255, int(level * BISCUIT_GAIN)))


@lru_cache(maxsize=None)
def jcmk(size):
    """justcallmekoko's mark as an icon, its lines drawn stronger so that they stay clear when small."""
    return image(JCMK_LOGO).getchannel("A").resize((size, size), Image.Resampling.LANCZOS).point(
        lambda level: min(255, int(level * JCMK_GAIN)))


@lru_cache(maxsize=256)
def render(name, size, color):
    scale = 4
    if name == "biscuit":
        mask = biscuit(size)
    elif name == "jcmk":
        mask = jcmk(size)
    else:
        mask = Image.new("L", (size * scale, size * scale), 0)
        ICONS[name](ImageDraw.Draw(mask), size * scale)
        mask = mask.resize((size, size), Image.Resampling.LANCZOS)
    picture = Image.new("RGBA", (size, size), tuple(color) + (0,))
    picture.putalpha(mask)
    return picture


def width(name, size):
    """How wide draw() makes the icon: a pair of logos is two icons side by side."""
    parts = len(LOGOS.get(name, (name,)))
    return parts * size + (parts - 1) * gap(size)


def gap(size):
    return max(1, size // 8)


def draw(canvas, name, x, y, size, color):
    size = int(size)
    for i, part in enumerate(LOGOS.get(name, (name,))):
        canvas.paste(render(part, size, canvas.hue(tuple(color))), (x + i * (size + gap(size)), y))
