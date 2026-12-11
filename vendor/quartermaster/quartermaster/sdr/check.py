"""Reading what rtl_test says about a stick. rtl_test opens the stick, names its tuner and the gains it has, then reads
samples and reports every time some were lost; with -p it also measures how far off the stick's clock runs. Nothing
here starts a program: it turns the text rtl_test printed into a verdict in words, and distrusts every number in it."""

import re
from collections import namedtuple

from quartermaster.aircraft import adsb
from quartermaster.system.names import one_line

BINARY = "rtl_test"
CHECK_SECONDS = 5.0
MEASURE_SECONDS = 120.0
# rtl_test gives a reading about every ten seconds. Fewer than this many and the number has not settled.
SURE_READINGS = 6
PPM_LIMIT = 200
MAX_GAINS = 64
MAX_LOST = 10 ** 9
MAX_READINGS = 1000
OK, WARN, BAD = "ok", "warn", "bad"

_TUNER = re.compile(r"Found (.{1,40}?) tuner")
_GAINS = re.compile(r"Supported gain values \((\d{1,3})\):[ \t]*([-0-9. ]+)")
_USING = re.compile(r"Using device (\d+):")
_LISTED = re.compile(r"^\s*(\d+):\s+(.*), SN: (.*)$", re.MULTILINE)
_LOST = re.compile(r"lost at least (\d{1,20}) bytes")
_PPM = re.compile(r"real sample rate:\s*(\d{1,12})\s+current PPM:\s*(-?\d{1,9})\s+cumulative PPM:\s*(-?\d{1,9})")
V4_SEEN = "RTL-SDR Blog V4 Detected"
NO_TUNER = "no supported tuner found"
NOT_OPENED = ("failed to open", "no matching devices")

Result = namedtuple("Result", "tuner gains serial v4 losses lost late sampling ppm readings state broke track")
# The clock reading has settled when it moved no more than this over the second half of the measurement.
STEADY_PPM = 10
FIRST = "Measuring. The first reading takes 15 seconds."
BROKE = ("library error", "cb transfer status")


def command(binary, index, measure=False):
    """rtl_test on the stick in that place of the list. -p measures the clock, one reading every ten seconds."""
    return [binary, "-d", str(int(index))] + (["-p"] if measure else [])


def _gains(text):
    """The gains the tuner offers, in dB, lowest first. Empty where rtl_test found no tuner: it then lists a
    made-up 0.0."""
    match = _GAINS.search(text)
    if match is None or NO_TUNER in text.lower():
        return ()
    found = []
    for word in match.group(2).split()[:MAX_GAINS]:
        try:
            value = float(word)
        except ValueError:
            return ()
        if not -20.0 <= value <= 100.0:
            return ()
        found.append(value)
    # A list that is not as long as rtl_test said it is was cut short or is not a list of gains at all.
    return tuple(sorted(set(found))) if len(found) == int(match.group(1)) else ()


def parse(out, said, plugged=True):
    """What one run of rtl_test told: `out` is what it printed, `said` what it wrote beside it as it opened the
    stick. state is "" when the stick was opened, else why not, in the names the aircraft receiver uses."""
    out, said = str(out), str(said)
    text = said + "\n" + out
    tuner = _TUNER.search(text)
    using = _USING.search(text)
    serial = ""
    if using is not None:
        for index, _, number in _LISTED.findall(text):
            if index == using.group(1):
                serial = one_line(number).strip()[:40]
    lost = [min(int(number), MAX_LOST) for number in _LOST.findall(out)]
    readings = _PPM.findall(out)
    first = _PPM.search(out)
    late = len(_LOST.findall(out[first.end():])) if first else 0
    track = tuple(int(reading[2]) for reading in readings[-MAX_READINGS:])
    ppm = track[-1] if track else None
    sampling = "reading samples" in text.lower() or bool(readings) or bool(lost)
    state = ""
    if not sampling:
        state = adsb.stopped_state(text.lower(), plugged)
    # A stick without a tuner still opens and still gives samples, from the chip alone: it is told by its own words.
    if NO_TUNER in text.lower() and state in ("", adsb.FAILED):
        state = NO_TUNER
    return Result(one_line(tuner.group(1)).strip() if tuner else "", _gains(text), serial, V4_SEEN in text,
                  len(lost), sum(lost), late, sampling, ppm, len(readings), state,
                  any(word in text.lower() for word in BROKE), track)


def unsaid(result):
    """True when rtl_test neither read samples nor said why not: it was ended before it got that far, or has not
    got that far yet. That is no verdict on the stick."""
    return not result.sampling and not result.broke and result.state in ("", adsb.FAILED)


def _seconds(seconds):
    return "%d s" % max(1, int(round(seconds)))


def tuner_words(result):
    """The tuner and its gains in one short line, or "" when rtl_test named none."""
    if not result.tuner:
        return ""
    if not result.gains:
        return result.tuner
    return "%s, %d gains to %g dB" % (result.tuner, len(result.gains), result.gains[-1])


def verdict(result, seconds, v4=False, serial=None, words=None):
    """(level, words) for a check that ran `seconds`. v4: USB says the stick is a Blog V4. serial: the serial number
    USB gives for the stick that was meant, or None when it is not known. words: how the aircraft receiver words
    its states on this device."""
    words = words or adsb.WORDS
    if result.state == NO_TUNER:
        return BAD, "The stick has no tuner this system knows. It may be damaged."
    if result.state:
        if result.state in (adsb.BUSY, adsb.DENIED, adsb.DRIVER, adsb.NO_DONGLE):
            return BAD, words[result.state]
        return BAD, "The stick could not be opened. Unplug it, plug it in again and check once more."
    if not result.sampling:
        return BAD, "The stick gave no samples. Unplug it, plug it in again and check once more."
    if result.broke:
        return BAD, "The stick stopped answering while it was read. Unplug it, plug it in again and check once more."
    if serial is not None and result.serial and result.serial != serial:
        return WARN, "The check ran on another stick, the one with serial %s. Unplug that one first." % result.serial
    if v4 and not result.v4:
        return BAD, "The rtl-sdr on this system is too old for a Blog V4. It tunes this stick wrong."
    if result.losses > 1 or result.late:
        return WARN, ("Samples were lost %d times in %s. Use another USB port or a shorter cable, without a hub."
                      % (result.losses, _seconds(seconds)))
    if result.losses:
        return OK, "Good. Samples were lost once, right at the start, which is common and harmless."
    return OK, "Good. No samples lost in %s." % _seconds(seconds)


def measured(result, running, words=None, serial=None):
    """(level, words, ppm) for a clock measurement. ppm is a number only when it can be used as the correction.
    serial: the serial number USB gives for the stick that was meant, or None when it is not known."""
    if running and unsaid(result):
        return "", FIRST, None
    if result.state or result.broke or not result.sampling or (
            serial is not None and result.serial and result.serial != serial):
        return verdict(result, 0, serial=serial, words=words)[:2] + (None,)
    if result.ppm is None:
        return ("", FIRST, None) if running else (WARN, "Stopped before the first reading.", None)
    if running:
        if result.readings >= SURE_READINGS:
            return "", "%+d ppm after %d readings" % (result.ppm, result.readings), None
        return "", "%+d ppm so far, from %d of %d readings" % (result.ppm, result.readings, SURE_READINGS), None
    if result.late or result.losses > 1:
        return WARN, "%+d ppm, but samples were lost, so it cannot be trusted." % result.ppm, None
    if not -PPM_LIMIT <= result.ppm <= PPM_LIMIT:
        return WARN, "%+d ppm is further off than a working stick runs." % result.ppm, None
    if result.readings < SURE_READINGS:
        return WARN, "%+d ppm after %d readings. Let it run for a minute to be sure." % (result.ppm,
                                                                                       result.readings), None
    # A loss of samples early on pulls the number off, and it then creeps back for as long as the measurement runs.
    if abs(result.ppm - result.track[len(result.track) // 2 - 1]) > STEADY_PPM:
        return WARN, "%+d ppm, but it was still moving. Measure again." % result.ppm, None
    return OK, "The stick runs %+d ppm off." % result.ppm, result.ppm
