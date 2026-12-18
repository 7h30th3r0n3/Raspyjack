"""Lazy script fallback, shaping metadata and safe text boundaries.

This module never translates or rewrites a device name. Latin-only strings keep
their original font. The bundled font serves the installed UI catalogs; a full
system Noto CJK font can supply uncommon Han characters in external names.
"""

from functools import lru_cache
import json
from pathlib import Path
import re
import unicodedata

from PIL import ImageFont, features

FONTS = Path(__file__).resolve().parent.parent / "assets" / "fonts"
COMPLEX_LOCALES = frozenset(("ar", "fa", "hi", "bn", "zh-Hans-CN", "zh-Hant-TW", "zh-Hant-HK"))
_SCRIPTS = re.compile("[\u0600-\u08ff\u0900-\u09ff\u1cd0-\u1cff\u2e80-\u9fff\ua8e0-\ua8ff"
                      "\uf900-\ufaff\ufb50-\ufdff\ufe30-\ufeff\uff00-\uffef\U00020000-\U000323af]")
_ISOLATES = "\u2066\u2067\u2068"
_CLOSE = "\u2069"
_JOINERS = "\u200c\u200d"
_CLOSING = frozenset("、。，．！？：；）］｝〉》」』】〗〙〛’”")
_OPENING = frozenset("（［｛〈《「『【〖〘〚‘“")


@lru_cache(maxsize=1)
def shaping_available():
    """Whether Pillow can shape and reorder complex text using RAQM."""
    return bool(features.check_feature("raqm"))


def language_available(code):
    """Whether the bundled renderer can correctly display this language pack."""
    return code not in COMPLEX_LOCALES or (shaping_available() and all(
        (FONTS / ("QuartermasterUI-" + weight + ".ttf")).is_file() for weight in ("Regular", "Bold")))


def current_locale():
    from quartermaster.system import language
    return language.current()


def ui_direction(value):
    """Only an explicit interface message inherits the UI paragraph direction."""
    if type(value) is str or not isinstance(value, str):
        return None
    from quartermaster.system import language
    return "rtl" if isinstance(value, language.Message) and language.direction() == "rtl" else None


@lru_cache(maxsize=8192)
def needs_fallback(text):
    return bool(_SCRIPTS.search(text))


@lru_cache(maxsize=2)
def _coverage(weight):
    try:
        data = json.loads((FONTS / "language-fonts.json").read_text(encoding="utf-8"))
        return tuple(tuple(span) for span in data["fonts"]["QuartermasterUI-" + weight + ".ttf"]["coverage"])
    except (OSError, KeyError, ValueError):
        return ()


def _covered(point, spans):
    lo, hi = 0, len(spans)
    while lo < hi:
        mid = (lo + hi) // 2
        start, end = spans[mid]
        if point < start:
            hi = mid
        elif point > end:
            lo = mid + 1
        else:
            return True
    return False


def is_han(point):
    return 0x3400 <= point <= 0x9FFF or 0xF900 <= point <= 0xFAFF or 0x20000 <= point <= 0x323AF


@lru_cache(maxsize=4096)
def missing_characters(text, weight="Regular"):
    """Codepoints absent from the bundled UI font, excluding invisible controls."""
    spans = _coverage(weight)
    return frozenset(ord(char) for char in text if unicodedata.category(char) != "Cf"
                     and not _covered(ord(char), spans))


@lru_cache(maxsize=64)
def _face(weight, size):
    return ImageFont.truetype(str(FONTS / ("QuartermasterUI-" + weight + ".ttf")), size,
                              layout_engine=ImageFont.Layout.RAQM if shaping_available() else ImageFont.Layout.BASIC)


@lru_cache(maxsize=64)
def _system_cjk(weight, size, code):
    # Standard Debian fonts-noto-cjk collection order: JP, KR, SC, TC, HK.
    index = {"zh-Hant-TW": 3, "zh-Hant-HK": 4}.get(code, 2)
    paths = (Path("/usr/share/fonts/opentype/noto") / ("NotoSansCJK-" + weight + ".ttc"),
             Path("/usr/share/fonts/truetype/noto") / ("NotoSansCJK-" + weight + ".ttc"))
    for path in paths:
        if path.is_file():
            try:
                return ImageFont.truetype(str(path), size, index=index)
            except OSError:
                pass
    return None


@lru_cache(maxsize=8192)
def _resolve(original, text, code):
    if not needs_fallback(text) or not isinstance(original, ImageFont.FreeTypeFont):
        return original, None
    path = str(getattr(original, "path", ""))
    weight = "Bold" if "Bold" in path and "SemiBold" not in path else "Regular"
    if code.startswith("zh-") and any(is_han(ord(char)) for char in text):
        tag = code
    elif any("\u0600" <= char <= "\u08ff" or "\ufb50" <= char <= "\ufdff"
             or "\ufe70" <= char <= "\ufeff" for char in text):
        tag = "fa" if code == "fa" else "ar"
    elif any("\u0900" <= char <= "\u097f" for char in text):
        tag = "hi"
    elif any("\u0980" <= char <= "\u09ff" for char in text):
        tag = "bn"
    else:
        tag = code if code.startswith("zh-") else "zh-Hans-CN"
    try:
        face = _face(weight, original.size)
    except OSError:
        return original, None
    missing = missing_characters(text, weight)
    # A CJK-only system face cannot replace a mixed Arabic/Indic line.
    if missing and all(is_han(point) for point in missing) and tag.startswith("zh-"):
        face = _system_cjk(weight, original.size, tag) or face
    return face, tag if shaping_available() else None


def resolve(original, text):
    """Return the face and shaping language without changing the input string."""
    if text.isascii() or not needs_fallback(text):
        return original, None
    return _resolve(original, text, current_locale())


def options(direction=None, language=None):
    if (direction is None and language is None) or not shaping_available():
        return {}
    return {"direction": direction, "language": language}


def _extension(char):
    point = ord(char)
    return (unicodedata.category(char).startswith("M") or char in _JOINERS
            or 0xFE00 <= point <= 0xFE0F or 0xE0100 <= point <= 0xE01EF
            or 0x1F3FB <= point <= 0x1F3FF)


@lru_cache(maxsize=4096)
def clusters(text):
    """Conservative display clusters for supported scripts, never byte slices.

    Keep combining signs, Indic virama conjuncts, joiner sequences, emoji flags
    and bidi controls together. Conservatively retaining a cluster is preferable
    to displaying a detached mark when a narrow field truncates a word.
    """
    result, pending, linked = [], "", False
    regional = 0
    for char in text:
        point = ord(char)
        if char in _ISOLATES or char in "\u200e\u200f\u202a\u202b\u202c\u202d\u202e":
            pending += char
            continue
        if char == _CLOSE:
            if result:
                result[-1] += pending + char
                pending = ""
            else:
                pending += char
            continue
        flag = 0x1F1E6 <= point <= 0x1F1FF
        extend = _extension(char) or linked or (flag and regional % 2 == 1)
        if result and extend and not pending:
            result[-1] += char
        else:
            result.append(pending + char)
            pending = ""
        if unicodedata.combining(char) == 9 or char == "\u200d":
            linked = True
        elif not _extension(char):
            linked = False
        regional = regional + 1 if flag else 0
    if pending:
        if result:
            result[-1] += pending
        else:
            result.append(pending)
    return tuple(result)


def balanced(text):
    """Close an isolate truncated by a display-only prefix operation."""
    depth = 0
    for char in text:
        if char in _ISOLATES:
            depth += 1
        elif char == _CLOSE:
            depth = max(0, depth - 1)
    return text + _CLOSE * depth


def balance_lines(lines):
    """Carry isolates across wrapped lines and close them on each display line."""
    active, result = [], []
    for line in lines:
        prefix = "".join(active)
        for char in line:
            if char in _ISOLATES:
                active.append(char)
            elif char == _CLOSE and active:
                active.pop()
        result.append(prefix + line + _CLOSE * len(active))
    return result


def line_units(text):
    """Clusters with CJK opening/closing punctuation kept beside their text."""
    units, pending = [], ""
    for cluster in clusters(text):
        if cluster in _OPENING:
            pending += cluster
        elif cluster in _CLOSING and units:
            units[-1] += cluster
        else:
            units.append(pending + cluster)
            pending = ""
    if pending:
        if units:
            units[-1] += pending
        else:
            units.append(pending)
    return units
