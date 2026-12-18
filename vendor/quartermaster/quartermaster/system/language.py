"""Separate, bounded interface language packs with an unchanged English fallback.

Only explicitly marked interface messages are translated. A network name or a
filename that happens to match an English label remains ordinary data.
"""

import json
from pathlib import Path
import re
from string import Formatter

PACKS = Path(__file__).resolve().parent.parent / "assets" / "languages"
LANGUAGES = (
    ("en", "English", "English", "ltr"),
    ("zh-Hans-CN", "简体中文", "Simplified Chinese", "ltr"),
    ("zh-Hant-TW", "繁體中文（台灣）", "Traditional Chinese (Taiwan)", "ltr"),
    ("zh-Hant-HK", "繁體中文（香港）", "Traditional Chinese (Hong Kong)", "ltr"),
    ("ar", "العربية", "Arabic", "rtl"),
    ("fr", "Français", "French", "ltr"),
    ("es", "Español", "Spanish", "ltr"),
    ("de", "Deutsch", "German", "ltr"),
    ("pl", "Polski", "Polish", "ltr"),
    ("hi", "हिन्दी", "Hindi", "ltr"),
    ("bn", "বাংলা", "Bengali", "ltr"),
    ("fa", "فارسی", "Persian (Farsi)", "rtl"),
    ("it", "Italiano", "Italian", "ltr"),
)
CODES = tuple(row[0] for row in LANGUAGES)
MAX_BYTES = 2 * 1024 * 1024
MAX_MESSAGES = 8192
MAX_TEXT = 4096
_PRINTF = re.compile(r"%(?:\([A-Za-z_][A-Za-z_0-9]*\))?[-+#0 ]*(?:\d+|\*)?(?:\.(?:\d+|\*))?[diouxXeEfFgGcrsa%]")
_UNSAFE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u202a-\u202e\ud800-\udfff]")
_FORMATTING = Formatter()
_code, _messages, _plurals = "en", {}, {}


class PackError(ValueError):
    """The pack cannot be used without risking broken interface messages."""


def current():
    return _code


def direction():
    return next(row[3] for row in LANGUAGES if row[0] == _code)


def choices():
    return [(code, native) for code, native, _, _ in LANGUAGES]


def _signature(text):
    percent = tuple(_PRINTF.findall(text))
    fields = []
    try:
        for _, name, spec, conversion in _FORMATTING.parse(text):
            if name is not None:
                if name and not re.fullmatch(r"(?:[A-Za-z_][A-Za-z_0-9]*|\d+)", name):
                    raise PackError("Message fields must be simple names")
                if "{" in spec or "}" in spec:
                    raise PackError("Nested message formats are not supported")
                fields.append((name, spec, conversion))
    except ValueError as exc:
        raise PackError("Message braces are not balanced") from exc
    return percent, tuple(sorted(fields, key=repr))


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise PackError("Language pack contains a duplicate field")
        result[key] = value
    return result


def _valid_pair(source, translated):
    if not isinstance(source, str) or not isinstance(translated, str) or not source or not translated:
        raise PackError("Every interface message needs text")
    if max(len(source), len(translated)) > MAX_TEXT or _UNSAFE.search(source + translated):
        raise PackError("Interface message contains unsupported text")
    if _signature(source) != _signature(translated):
        raise PackError("Translated message must preserve its formatting fields")


def read_pack(code, directory=PACKS):
    """Read data only. A pack cannot contain executable code or select another path."""
    if code not in CODES:
        raise PackError("Unknown interface language")
    path = Path(directory) / (code + ".json")
    try:
        with path.open("rb") as stream:
            raw = stream.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise PackError("Language pack is too large")
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)
    except (OSError, UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise PackError("Language pack is missing or unreadable") from exc
    if (not isinstance(data, dict) or type(data.get("schema")) is not int
            or data["schema"] != 1 or data.get("language") != code):
        raise PackError("Language pack identity does not match")
    messages, plurals = data.get("messages"), data.get("plurals", {})
    if not isinstance(messages, dict) or not isinstance(plurals, dict) or len(messages) + len(plurals) > MAX_MESSAGES:
        raise PackError("Language pack message table is invalid")
    for source, translated in messages.items():
        _valid_pair(source, translated)
    for source, forms in plurals.items():
        if not isinstance(forms, dict) or "other" not in forms or set(forms) - {"zero", "one", "two", "few", "many", "other"}:
            raise PackError("Plural message categories are invalid")
        for translated in forms.values():
            _valid_pair(source, translated)
    return data


def set_language(code, directory=PACKS):
    """Load one pack atomically. Failure leaves the current interface language intact."""
    global _code, _messages, _plurals
    if code == "en":
        _code, _messages, _plurals = "en", {}, {}
        return
    pack = read_pack(code, directory)
    _code, _messages, _plurals = code, pack["messages"], pack.get("plurals", {})


def translate(source):
    """Translate an explicit application message, never a general display string."""
    return _messages.get(source, source)


def plural_category(count, code=None):
    """CLDR cardinal categories for the nonnegative integer counts shown by the UI."""
    n = abs(int(count))
    code = code or _code
    if code.startswith("zh"):
        return "other"
    if code == "ar":
        if n in (0, 1, 2):
            return ("zero", "one", "two")[n]
        return "few" if 3 <= n % 100 <= 10 else "many" if 11 <= n % 100 <= 99 else "other"
    if code == "pl":
        if n == 1:
            return "one"
        return "few" if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else "many"
    if code in ("fr", "es", "it") and n and n % 1000000 == 0:
        return "many"
    if code in ("fr", "hi", "bn", "fa"):
        return "one" if n in (0, 1) else "other"
    return "one" if n == 1 else "other"


def _original(value):
    if isinstance(value, Message):
        return str.__str__(value)
    if isinstance(value, tuple):
        return tuple(_original(item) for item in value)
    if isinstance(value, dict):
        return {key: _original(item) for key, item in value.items()}
    return value


def _isolate(value):
    """Keep inserted identifiers/numbers in their own display-only bidi run."""
    text = str(value)
    # Raw text cannot close our boundary or insert an embedding/override.
    text = text.translate(dict.fromkeys((*range(0x202A, 0x202F), *range(0x2066, 0x206A))))
    return ("\u2066" if text.isascii() else "\u2068") + text + "\u2069"


def _percent(text, values):
    if direction() != "rtl":
        return text % values
    positional = values if isinstance(values, tuple) else (values,)
    index = 0

    def field(match):
        nonlocal index
        token = match.group()
        if token == "%%":
            return "%"
        named = re.match(r"%\(([A-Za-z_][A-Za-z_0-9]*)\)", token)
        if named:
            return _isolate(token % values)
        used = token.count("*") + 1
        args = positional[index:index + used]
        index += used
        return _isolate(token % args)

    return _PRINTF.sub(field, text)


class _DisplayFormatter(Formatter):
    def format_field(self, value, format_spec):
        return _isolate(super().format_field(value, format_spec))


_DISPLAY_FORMATTER = _DisplayFormatter()


class Message(str):
    """An explicitly marked UI label whose English identity stays stable for routing.

    Resolving a label only when drawn lets already-open menus change language.
    Comparisons, keys and serialized values retain their original English text.
    """

    def __new__(cls, source, *, operation="plain", values=None, keywords=None, original=None):
        instance = super().__new__(cls, source if original is None else original)
        instance.source = source
        instance.operation = operation
        instance.values = values
        instance.keywords = keywords or {}
        return instance

    def __str__(self):
        try:
            if self.operation == "join":
                return "".join(str(part) for part in self.values)
            if self.operation == "join_sep":
                separator, parts = self.values
                return str(separator).join(str(part) for part in parts)
            if self.operation == "transform":
                value, method, args = self.values
                return getattr(str(value), method)(*args)
            text = translate(self.source)
            if self.operation == "percent":
                return _percent(text, self.values)
            if self.operation == "format":
                if direction() == "rtl":
                    return _DISPLAY_FORMATTER.vformat(text, self.values, self.keywords)
                return text.format(*self.values, **self.keywords)
            if self.operation == "plural":
                count, many = self.values
                forms = _plurals.get(self.source, {})
                text = forms.get(plural_category(count), forms.get("other", self.source if count == 1 else many))
                return _percent(text, count)
            return text
        except (ValueError, TypeError, KeyError, IndexError, OverflowError):
            return str.__str__(self)

    def __mod__(self, values):
        original = str.__str__(self) % _original(values)
        return Message(self.source, operation="percent", values=values, original=original)

    def __format__(self, spec):
        return format(str(self), spec)

    def format(self, *args, **kwargs):
        original = str.__str__(self).format(*_original(args), **_original(kwargs))
        return Message(self.source, operation="format", values=args, keywords=kwargs, original=original)

    def __add__(self, other):
        if not isinstance(other, str):
            return NotImplemented
        return Message("", operation="join", values=(self, other), original=str.__str__(self) + _original(other))

    def __radd__(self, other):
        if not isinstance(other, str):
            return NotImplemented
        return Message("", operation="join", values=(other, self), original=_original(other) + str.__str__(self))

    def join(self, iterable):
        return join_messages(self, iterable)

    def _transform(self, method, *args):
        return Message("", operation="transform", values=(self, method, args),
                       original=getattr(str.__str__(self), method)(*args))

    def upper(self):
        return self._transform("upper")

    def lower(self):
        return self._transform("lower")

    def title(self):
        return self._transform("title")

    def replace(self, old, new, count=-1):
        return self._transform("replace", old, new, count)


def message(source):
    return source if isinstance(source, Message) else Message(source)


def join_messages(separator, iterable):
    parts = tuple(iterable)
    original = _original(separator).join(_original(part) for part in parts)
    if not isinstance(separator, Message) and not any(isinstance(part, Message) for part in parts):
        return original
    return Message("", operation="join_sep", values=(separator, parts), original=original)


def count_message(count, singular, plural):
    original = (singular if count == 1 else plural) % count
    return Message(singular, operation="plural", values=(count, plural), original=original)
