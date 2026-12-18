"""Localize explicitly allowed application statuses at a display boundary.

Backend state and recorded data remain ordinary English strings. Callers pass
literal message templates for a known status field, never received names or raw
protocol lines. An unrecognized status is returned unchanged.
"""

from functools import lru_cache
from itertools import islice
import math
import re

from quartermaster.system.language import Message

MAX_TEXT = 4096
MAX_TEMPLATES = 256
MAX_FIELDS = 8
MAX_ATTEMPTS = 512
_FIELD = re.compile(r"%[-+#0 ]*\d*(?:\.\d+)?[sdiufgeEG]")


@lru_cache(maxsize=1024)
def _parts(source):
    if len(source) > MAX_TEXT:
        return None
    literals, fields, literal, index = [], [], "", 0
    while index < len(source):
        if source[index] != "%":
            literal += source[index]
            index += 1
            continue
        if source[index:index + 2] == "%%":
            literal += "%"
            index += 2
            continue
        match = _FIELD.match(source, index)
        if match is None or len(fields) >= MAX_FIELDS:
            return None
        if any(len(number) > 4 or int(number) > MAX_TEXT for number in re.findall(r"\d+", match.group())):
            return None
        literals.append(literal)
        fields.append(match.group())
        literal, index = "", match.end()
    literals.append(literal)
    # Adjacent substitutions have no reliable boundary in the rendered status.
    if any(not part for part in literals[1:-1]):
        return None
    return tuple(literals), tuple(fields)


def _value(token, text):
    kind = token[-1]
    if kind == "s":
        value = text
    else:
        if len(text) > 64:
            raise ValueError("Numeric status field is too long")
        value = int(text) if kind in "diu" else float(text)
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError("Numeric status field must be finite")
    if token % value != text:
        raise ValueError("Status field does not match its source format")
    return value


def _values(text, literals, fields, budget):
    if not text.startswith(literals[0]):
        return None

    def take(field, start, values):
        if budget[0] <= 0:
            return None
        suffix = literals[field + 1]
        end = text.find(suffix, start) if suffix else len(text)
        while end >= 0 and budget[0] > 0:
            budget[0] -= 1
            try:
                value = _value(fields[field], text[start:end])
            except (ValueError, TypeError, OverflowError):
                value = None
            after = end + len(suffix)
            if value is not None:
                if field + 1 == len(fields):
                    if after == len(text):
                        return values + (value,)
                else:
                    found = take(field + 1, after, values + (value,))
                    if found is not None:
                        return found
            if not suffix:
                break
            end = text.find(suffix, end + 1)
        return None

    return take(0, len(literals[0]), ())


@lru_cache(maxsize=128)
def _sources(templates):
    return tuple(str.__str__(template) for template in templates
                 if isinstance(template, Message) and template.operation == "plain")


@lru_cache(maxsize=512)
def _recognized(value, candidates):
    for source in candidates:
        if source == value:
            return Message(source)
    budget = [MAX_ATTEMPTS]
    for source in candidates:
        parsed = _parts(source)
        if parsed is None or not parsed[1]:
            continue
        values = _values(value, *parsed, budget)
        if values is not None:
            return Message(source, operation="percent", values=values, original=value)
        if budget[0] <= 0:
            break
    return value


def status_message(value, templates):
    """Resolve only a caller's literal ui_message allowlist, preserving raw values.

    Supports bounded positional printf substitutions used by status producers.
    Matching uses literal separators with a fixed work budget, not an expression
    constructed from incoming text. Cached Message objects still resolve the
    active language only when displayed; no translated text is cached here.
    """
    if isinstance(value, Message) or not isinstance(value, str) or len(value) > MAX_TEXT:
        return value
    trusted = tuple(template for template in islice(templates, MAX_TEMPLATES) if isinstance(template, Message))
    return _recognized(value, _sources(trusted))
