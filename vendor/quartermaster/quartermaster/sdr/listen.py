"""Listen: one frequency, heard through the speaker. rtl_fm reads the RTL-SDR stick and turns the radio signal into
sound; this turns that sound into a level on the screen, mutes it under the squelch, hands it to one player that
shares the speaker with the alert tones, and can save it as a WAV file.

It runs as one tool on the stick, started by the one thread that starts them all, so it never has the stick while a
wardrive, Recon or a fox hunt runs. Every number rtl_fm prints is distrusted, and nothing here ever waits for the
stick, the speaker or the SD card for longer than a moment: a wardrive that wants to start must get the stick."""

import calendar
import importlib.util
import os
import queue
import re
import select
import shutil
import struct
import subprocess
import threading
import time
from collections import namedtuple
from pathlib import Path

from quartermaster.aircraft import adsb
from quartermaster.alerts import tones
from quartermaster.logbook import wigle
from quartermaster.sdr import bands as names
from quartermaster.sdr import check, runner
from quartermaster.sdr.bands import EUROPE, EVERYWHERE, NORTH_AMERICA, PACIFIC, but, holds

BINARY, PLAYER, NAME = "rtl_fm", "pw-play", "listen"
AM, NFM, WFM = "am", "nfm", "wfm"
MODES = (AM, NFM, WFM)
MODE_WORDS = {AM: "AM", NFM: "FM", WFM: "FM radio"}
MODE_TAGS = {AM: "AM", NFM: "NFM", WFM: "WFM"}
# The sound rtl_fm gives in each mode, in samples a second. It is set by what rtl_fm is asked, never read from it.
RATES = {AM: 12000, NFM: 16000, WFM: 32000}
MODE_ARGS = {AM: ["-M", "am", "-s", "12000"], NFM: ["-M", "fm", "-s", "16000"], WFM: ["-M", "wbfm"]}
LOW_HZ, HIGH_HZ = 24_000_000, 1_766_000_000
# 8333 stands for a third of 25 kHz, the channels of the European airband.
STEPS = (5000, 8333, 12500, 25000, 100000, 200000, 1000000)
STEP_WORDS = {5000: "5 kHz", 8333: "8.33 kHz", 12500: "12.5 kHz", 25000: "25 kHz", 100000: "100 kHz",
              200000: "200 kHz", 1000000: "1 MHz"}
# Tenths of a dB the common tuner offers. -1 lets the tuner choose.
GAINS = (-1, 0, 77, 144, 197, 254, 297, 338, 372, 402, 445, 496)
# How loud the sound may peak, as a share of full.
VOLUMES = {"low": 0.10, "medium": 0.20, "high": 0.35}
SQUELCH_MAX = 9

# How long a new frequency must stand before the stick is moved to it: holding an arrow moves it once.
SETTLE = 0.4
# rtl_fm only listens for a request to stop once it has opened the stick. It is given this long to get there.
OPEN_WAIT = 3.0
START_WAIT = 8.0
SILENT = 3.0
MAX_SAID = 256 * 1024
GAIN_SECONDS = tones.GAIN_SECONDS
SPEAKER_RETRY = 2.0
SPEAKER_TRIES = 3

# Recording
MIN_FREE = 32 * 1024 * 1024
LOW_FREE = 16 * 1024 * 1024
MAX_BYTES = 64 * 1024 * 1024
MAX_SECONDS = 30 * 60
HEADER_SECONDS = 5.0
REOPEN_GAP = 0.25
QUEUE = 64

STARTING, TUNING, PLAYING, QUIET = "starting", "tuning", "playing", "quiet"
STATE_WORDS = {STARTING: "Starting", TUNING: "Tuning", PLAYING: "Playing", QUIET: "Quiet, under the squelch"}

NO_SPEAKER = "No speaker found. Listen cannot play"
NO_NUMPY = "Listen needs numpy. Reinstall Quartermaster"
STUCK = "The stick did not let go. Unplug it once if it stays busy"
UNPLUGGED = "The stick was unplugged"
NO_TUNE = "The stick cannot tune to this frequency"
NO_GAIN = "The gain could not be set"
NO_PPM = "The clock correction could not be set"
OTHER_STICK = "Two sticks are plugged in. Listen chose one itself"
LOUD = "Very strong signal. A lower gain sounds better"
FULL = "Storage is almost full (under 32 MB free)"
SAVED = "Recording saved in quartermaster/listen"
RULE = "Receive only. What you may listen to, record or pass on differs by country."

Want = namedtuple("Want", "hz mode gain ppm index")
View = namedtuple("View", "state hz mode level open gain note rec")
Band = namedtuple("Band", "key name mode where low high step start channels")

_OPEN = re.compile(r"Tuner gain set to|Tuned to \d|Output at \d|WARNING: Failed to (?:set tuner gain|enable manual gain)")
_GAIN = re.compile(r"Tuner gain set to (automatic|-?\d{1,3}\.\d{1,2} dB)")
_FILE = re.compile(r"quartermaster_(\d{8}-\d{6})(?:-\d+)?_(\d{1,4}(?:\.\d{1,5})?)MHz_(AM|NFM|WFM)\.wav")


def _frs():
    return tuple([462562500 + 25000 * n for n in range(7)] + [467562500 + 25000 * n for n in range(7)] +
                 [462550000 + 25000 * n for n in range(8)])


WEATHER = (162400000, 162425000, 162450000, 162475000, 162500000, 162525000, 162550000)
FRS = _frs()
PMR = tuple(446006250 + 12500 * n for n in range(16))
# What can be chosen from the list of presets. Where two rows share a key, the one that holds in the country is it.
BANDS = (
    Band("fm", "FM radio", WFM, NORTH_AMERICA, 87900000, 107900000, 200000, 98100000, ()),
    Band("fm", "FM radio", WFM, frozenset(("JP",)), 76000000, 95000000, 100000, 82500000, ()),
    Band("fm", "FM radio", WFM, but("US", "CA", "JP"), 87500000, 108000000, 100000, 98000000, ()),
    Band("air", "Airband", AM, EUROPE, 118000000, 136975000, 8333, 118000000, ()),
    Band("air", "Airband", AM, but(*EUROPE), 118000000, 136975000, 25000, 118000000, ()),
    Band("guard", "Air emergency", AM, EVERYWHERE, 121500000, 121500000, 0, 121500000, (121500000,)),
    Band("wx", "Weather radio", NFM, NORTH_AMERICA, WEATHER[0], WEATHER[-1], 0, 162550000, WEATHER),
    Band("marine", "Marine VHF", NFM, EVERYWHERE, 156000000, 157425000, 25000, 156800000, ()),
    Band("frs", "FRS and GMRS", NFM, NORTH_AMERICA, min(FRS), max(FRS), 0, FRS[0], FRS),
    Band("pmr", "PMR446", NFM, EUROPE, PMR[0], PMR[-1], 0, PMR[0], PMR),
    Band("ham2", "2 m ham radio", NFM, NORTH_AMERICA | frozenset(("MX", "BR")), 144000000, 148000000, 5000,
         146520000, ()),
    Band("ham2", "2 m ham radio", NFM, PACIFIC, 144000000, 148000000, 5000, 146500000, ()),
    Band("ham2", "2 m ham radio", NFM, frozenset(("CN",)), 144000000, 148000000, 12500, 145000000, ()),
    Band("ham2", "2 m ham radio", NFM, frozenset(("JP",)), 144000000, 146000000, 12500, 145000000, ()),
    Band("ham2", "2 m ham radio", NFM, but("US", "CA", "AU", "NZ", "MX", "BR", "CN", "JP"), 144000000, 146000000,
         12500, 145500000, ()),
)


# Frequencies, presets and the words for them
def bands(country=""):
    """The presets that hold in a country, in the order of the list."""
    return [item for item in BANDS if holds(item.where, country)]


def band(key, country=""):
    """The preset of that name in a country, or None."""
    for item in bands(country):
        if item.key == key:
            return item
    return None


def clamp(hz):
    return max(LOW_HZ, min(HIGH_HZ, int(hz)))


def guess(hz, country=""):
    """The way a frequency is most likely sent: aircraft speak AM, broadcast is wide FM, the rest narrow FM."""
    mhz = hz / 1e6
    if 108.0 <= mhz < 137.0 or 225.0 <= mhz < 400.0:
        return AM
    low, high = (76.0, 95.0) if country == "JP" else (87.5, 108.0)
    return WFM if low <= mhz <= high else NFM


def default_step(mode, country=""):
    if mode == WFM:
        return 200000 if country in NORTH_AMERICA else 100000
    return 25000 if mode == AM else 12500


def step(hz, size, way, within=None):
    """One step up (way 1) or down (-1) from a frequency. In a preset with channels it goes to the next channel, in
    the order they are numbered, and around; in a preset with a range it stays in the range and goes around; else
    it stops at what a stick can tune."""
    if within is not None and within.channels:
        listed = within.channels
        at = min(range(len(listed)), key=lambda i: abs(listed[i] - hz))
        return listed[(at + way) % len(listed)]
    size = size or 25000
    if size == 8333:
        to = int(round((round(hz * 3 / 25000.0) + way) * 25000 / 3.0))
    else:
        # A preset counts its steps from where it starts: FM radio in America sits on the odd tenths.
        base = within.low if within is not None and within.high > within.low else 0
        to = base + (int(round((hz - base) / float(size))) + way) * size
    if within is not None and within.high > within.low:
        if to > within.high:
            return within.low
        if to < within.low:
            return within.high
        return to
    return clamp(to)


def mhz_text(hz):
    """A frequency in MHz with as many places as it needs, three at least: 121.500, 446.00625."""
    text = "%.5f" % (hz / 1e6)
    while text[-1] == "0" and len(text.split(".")[1]) > 3:
        text = text[:-1]
    return text


def channel(hz, within=None, size=0):
    """The channel a frequency goes by, or "": Ch 16 at sea, Ch 3 on a walkie-talkie, 118.010 in the airband."""
    if within is not None and within.key in ("frs", "pmr") and hz in within.channels:
        return "Ch %d" % (within.channels.index(hz) + 1)
    if 156000000 <= hz <= 157425000 and hz % 25000 == 0:
        if (hz - 156050000) % 50000 == 0 and hz >= 156050000 and (hz - 156050000) // 50000 < 28:
            return "Ch %d" % ((hz - 156050000) // 50000 + 1)
        if (hz - 156025000) % 50000 == 0 and hz >= 156025000:
            return "Ch %d" % ((hz - 156025000) // 50000 + 60)
    if size == 8333 and 117975000 <= hz <= 137000000:
        third = int(round(hz * 3 / 25000.0))
        if abs(hz - int(round(third * 25000 / 3.0))) > 1:
            return ""           # between two channels: it goes by no name
        khz = (third // 3) * 25 + 5 + 5 * (third % 3)
        return "%d.%03d" % (khz // 1000, khz % 1000)
    return ""


def title(hz, country="", within=None):
    """What is usually heard on a frequency: the preset's name, else the name of the band it lies in, else ""."""
    if within is not None and within.low <= hz <= within.high:
        return within.name
    return names.label(hz / 1e6, country)


def parse_mhz(text):
    """A typed frequency in MHz as Hz, or None when it is no frequency a stick can tune."""
    try:
        mhz = float(str(text).strip().replace(",", "."))
    except ValueError:
        return None
    if mhz != mhz or not LOW_HZ / 1e6 <= mhz <= HIGH_HZ / 1e6:
        return None
    return int(round(mhz * 1e6))


def gain_words(tenths):
    return "auto" if tenths < 0 else "%g dB" % (tenths / 10.0)


# The programs
def command(binary, want):
    """rtl_fm on one frequency. No squelch of its own: it then stops giving sound, and with it the level."""
    argv = [binary, "-d", str(int(want.index)), "-f", str(int(want.hz))] + MODE_ARGS[want.mode]
    if want.gain >= 0:
        argv += ["-g", "%.1f" % (want.gain / 10.0)]
    if want.ppm:
        argv += ["-p", str(int(want.ppm))]
    return argv + ["-"]


def player(binary, rate, gain):
    """The player the sound is handed to. It plays as music, so that an alert tone is never the one turned down."""
    return [binary, "--playback", "--raw", "--media-role=Music", "--rate=%d" % rate, "--channels=1", "--format=s16",
            "--latency=100ms", "--volume=%.3f" % gain, "-"]


_numpy = []


def available():
    """"" when this device can turn the radio's sound into something to hear, else why not. Asked once."""
    if not _numpy:
        _numpy.append(importlib.util.find_spec("numpy") is not None)
    return "" if _numpy[0] else NO_NUMPY


# What rtl_fm says
class Ear:
    """Reads what one run of rtl_fm writes beside its sound, only what is new each time, and keeps what matters."""

    def __init__(self, path):
        self.path, self.at, self.text = Path(path), 0, ""
        self.opened = self.gone = self.flooded = False
        self.serial = self.gain = ""
        self.notes = []

    def read(self):
        try:
            with open(self.path, "rb") as log:
                size = log.seek(0, 2)
                if size > MAX_SAID:
                    self.flooded = True
                log.seek(self.at)
                fresh = log.read(max(0, min(size - self.at, 65536)))
        except OSError:
            return
        if not fresh:
            return
        self.at += len(fresh)
        self.text = (self.text + fresh.decode("utf-8", "replace"))[-16384:]
        text, low = self.text, self.text.lower()
        if _OPEN.search(text):
            self.opened = True
        if "cb transfer status" in low or "library error" in low:
            self.gone = True
        using = check._USING.search(text)
        if using is not None and not self.serial:
            for index, _, number in check._LISTED.findall(text):
                if index == using.group(1):
                    self.serial = number.strip()[:40]
        gain = _GAIN.findall(text)
        if gain:
            self.gain = "auto" if gain[-1] == "automatic" else gain[-1]
        for mark, note in (("failed to set center freq", NO_TUNE), ("pll not locked", NO_TUNE),
                           ("failed to set tuner gain", NO_GAIN), ("failed to enable manual gain", NO_GAIN),
                           ("failed to set ppm", NO_PPM)):
            if mark in low and note not in self.notes:
                self.notes.append(note)


def ended_words(said, plugged, heard, pi=False):
    """Why rtl_fm ended by itself, in words, from what it said last. heard: it had given sound before."""
    low = said.lower()
    if not plugged:
        return UNPLUGGED
    if check.NO_TUNER in low:
        return "This stick's tuner is not supported"
    if "usbfs" in low:
        return "USB has too little memory for the stick"
    if "cb transfer status" in low:
        return "The stick stopped sending. Unplug it and plug it in again"
    state = adsb.stopped_state(low, plugged)
    if state in (adsb.DRIVER, adsb.BUSY, adsb.DENIED):
        return (adsb.PI_WORDS if pi else adsb.WORDS)[state]
    if state == adsb.NO_DONGLE:
        return UNPLUGGED
    if heard:
        return "The radio stopped by itself. Start it again"
    return "The stick could not be opened. Check it in Stick"


# The sound
class Chain:
    """Turns the sound of one mode into a level, an open or closed squelch, what is played and what is recorded.

    The level is only as true as rtl_fm's sound allows. AM: how strong the carrier is, on a scale of its own. Narrow
    FM: how clear the signal is, from how much of the hiss it pushed out; an empty channel is all hiss. FM radio:
    how loud the programme is, which says nothing about strength."""

    CAPTIONS = {AM: "Signal", NFM: "Clarity", WFM: "Sound"}
    HANG = 0.4
    REFERENCE = 5800.0

    def __init__(self, mode, np):
        self.mode, self.np, self.rate = mode, np, RATES[mode]
        self.dc = None
        self.reference = self.REFERENCE
        self.level, self.open, self.under = 0.0, True, 0
        self.loud = False

    def feed(self, raw, squelch, volume):
        """(level 0..1, squelch open, sound to play, sound to record) for one piece of rtl_fm's sound."""
        np = self.np
        heard = np.frombuffer(raw, dtype="<i2").astype(np.float32)
        count = len(heard)
        if not count:
            return self.level, self.open, b"", b""
        mean = float(heard.mean())
        start = mean if self.dc is None else self.dc
        self.dc = mean
        # What stays the same is no sound: it is taken out along a line, so that no step is heard between pieces.
        sound = heard - (start + (mean - start) * np.arange(1, count + 1, dtype=np.float32) / count)
        if self.mode == AM:
            # rtl_fm gives the strength of the carrier, which is never under zero: a number under zero is one
            # that grew too large for it and came around. The signal is then too strong, not weak.
            around = float(heard.min()) < 0.0 or float(heard.max()) >= 32000.0
            carrier = max(mean, 1.0)
            self.level = 1.0 if around else _share((20.0 * np.log10(carrier / 32768.0) + 60.0) / 60.0)
            self.loud = around or mean > 16000.0
            sound = sound / max(carrier, 16000.0 if around else 400.0)
        elif self.mode == NFM:
            if count >= 64:
                spectrum = np.abs(np.fft.rfft(sound))
                first, last = int(4500.0 * count / self.rate), int(7500.0 * count / self.rate)
                hiss = float(np.sqrt(2.0 * np.sum(spectrum[first:last] ** 2)) / count)
                self.reference = min(12000.0, max(self.reference, hiss))
                self.level = _share(20.0 * np.log10(self.reference / max(hiss, 1.0)) / 30.0)
            sound = sound / 10240.0
        else:
            sound = sound / 14456.0
            self.level = _share(float(np.sqrt(np.mean(sound ** 2))) * 3.0)
        if self.mode == WFM or squelch <= 0:
            self.open, self.under = True, 0
        else:
            threshold = squelch / 10.0
            if self.level >= threshold:
                self.open, self.under = True, 0
            elif self.level < threshold - 0.05:
                self.under += count
                if self.under >= self.HANG * self.rate:
                    self.open = False
        if not self.open:
            return self.level, False, bytes(2 * count), b""
        # Never louder than the volume allows, whatever the radio gives.
        sound = np.clip(sound, -1.0, 1.0)
        played = (sound * (volume * 32767.0)).astype("<i2").tobytes()
        kept = (sound * 16384.0).astype("<i2").tobytes()
        return self.level, True, played, kept


def _share(value):
    value = float(value)
    return 0.0 if value != value else max(0.0, min(1.0, value))


class Pacer:
    """Hands the player sound at the pace it plays it. rtl_fm gives sound in bursts and a player that runs dry
    clicks, so sound is kept back until there is enough of it, and silence is handed over while there is not. Too
    much kept back would make what is heard late, so the oldest is dropped."""

    CHUNK, LEAD, MOST = 0.02, 0.12, 1.0

    def __init__(self, rate, start=0.4):
        self.rate = rate
        self.size = 2 * int(rate * self.CHUNK)
        self.start = 2 * int(rate * start)
        self.most = 2 * int(rate * self.MOST)
        self.kept = bytearray()
        self.flowing = False
        self.written = None

    def add(self, sound):
        self.kept += sound
        if len(self.kept) > self.most:
            del self.kept[:len(self.kept) - self.start]
        if len(self.kept) >= self.start:
            self.flowing = True

    def clear(self):
        self.kept = bytearray()
        self.flowing = False

    def due(self, now):
        """The pieces to hand to the player now, each one CHUNK long."""
        if self.written is None or self.written < now:
            self.written = now
        pieces = []
        while self.written - now < self.LEAD - 1e-6 and len(pieces) < 16:
            if self.flowing and len(self.kept) >= self.size:
                pieces.append(bytes(self.kept[:self.size]))
                del self.kept[:self.size]
            else:
                self.flowing = False
                pieces.append(bytes(self.size))
            self.written += self.CHUNK
        return pieces


class Speaker:
    """The one player the sound goes to. It is never waited for: sound it does not take is dropped, and a player
    that died or stopped taking sound is started again, a few times."""

    def __init__(self, hold, binary):
        self.hold, self.binary = hold, binary
        self.proc = self.rate = None
        self.gain = 1.0
        self.opened = self.took = self.tried = self.asked = None
        self.fails = 0

    def play(self, piece, rate, gain, now):
        """Hand over one piece. False once the speaker failed for good."""
        if self.asked is not None and self.took is not None and now - self.asked > 0.5:
            self.took = now         # nothing was handed over for a while, as when tuning: the player refused nothing
        self.asked = now
        if self.proc is not None and (rate != self.rate or self.proc.poll() is not None):
            self.shut(now, failed=self.proc.poll() is not None and rate == self.rate)
        if self.proc is not None and self.took is not None and now - self.took > SPEAKER_RETRY:
            self.shut(now, failed=True)
        if self.proc is None:
            if self.fails >= SPEAKER_TRIES:
                return False
            if self.tried is not None and now - self.tried < SPEAKER_RETRY:
                return True
            self.tried = now
            try:
                self.proc = self.hold.spawn(runner.gentle(self.hold.find, ("setpriv",)) +
                                            player(self.binary, rate, gain), stdin=subprocess.PIPE)
                os.set_blocking(self.proc.stdin.fileno(), False)
            except (OSError, ValueError, subprocess.SubprocessError):
                self.shut(now, failed=True)
                return self.fails < SPEAKER_TRIES
            self.rate, self.gain, self.opened, self.took = rate, gain, now, now
        try:
            os.write(self.proc.stdin.fileno(), piece)
            self.took = now
            if now - self.opened > 2 * SPEAKER_RETRY:
                self.fails = 0
        except BlockingIOError:
            pass
        except (OSError, ValueError):
            self.shut(now, failed=True)
        return True

    def shut(self, now=None, failed=False):
        proc, self.proc = self.proc, None
        if failed:
            self.fails += 1
        if proc is not None:
            self.hold.drop(proc)


# Recording
def header(rate, size):
    """The 44 bytes a WAV file of 16-bit sound on one channel starts with."""
    return struct.pack("<4sI4s4sIHHIIHH4sI", b"RIFF", 36 + size, b"WAVE", b"fmt ", 16, 1, 1, rate, rate * 2, 2, 16,
                       b"data", size)


class Recorder:
    """Saves the sound as a WAV file, on a thread of its own: the SD card can stall, and the radio must never wait
    for it. Sound it cannot take in time is left out of the file and never held up."""

    def __init__(self, folder, hz, mode, epoch=time.time, free=shutil.disk_usage, clock=time.monotonic):
        self.folder, self.hz, self.mode, self.rate = Path(folder), hz, mode, RATES[mode]
        self.epoch, self.free, self.clock = epoch, free, clock
        self.queue = queue.Queue(QUEUE)
        self.seconds, self.note, self.saved, self.lost = 0.0, "", False, False
        self.done = threading.Event()
        self.path = None
        self.ending = ""
        self._gap = self._taken = False

    def start(self):
        threading.Thread(target=self._run, daemon=True, name="listen-rec").start()

    def put(self, sound, opened=True):
        """Hand over a piece of sound. A closed squelch gives nothing, and a short silence marks where it was."""
        if self.done.is_set() or self.ending:
            return
        if not sound:
            self._gap = True
            return
        if self._gap and self._taken:
            sound = bytes(2 * int(self.rate * REOPEN_GAP)) + sound
        self._gap, self._taken = False, True
        try:
            self.queue.put_nowait(sound)
        except queue.Full:
            self.lost = True

    def finish(self, why=""):
        """End the recording. why: the words for what ended it, when it was not the user."""
        self.ending = self.ending or why or SAVED
        try:
            self.queue.put_nowait(None)
        except queue.Full:
            pass

    def _name(self):
        stamp, serial = time.strftime("%Y%m%d-%H%M%S", time.gmtime(self.epoch())), 0
        while True:
            name = "quartermaster_%s%s_%sMHz_%s.wav" % (stamp, "-%d" % serial if serial else "",
                                                       mhz_text(self.hz), MODE_TAGS[self.mode])
            if not (self.folder / name).exists():
                return self.folder / name
            serial += 1

    def _run(self):
        try:
            self.note = self._record()
        except OSError as exc:
            self.note = self._cut_short(exc.strerror or "it failed")
        except Exception:
            self.note = self._cut_short("")
        self.done.set()

    def _cut_short(self, reason):
        """What is said when a recording failed. What was written of it is kept when it can be played, with its
        sizes set right, and removed when not: a file that plays nothing is never left in the list."""
        reason = ": " + reason if reason else ""
        if self.path is not None:
            try:
                size = self.path.stat().st_size - 44
                size -= size % 2
                if size > 0:
                    fd = os.open(self.path, os.O_WRONLY)
                    try:
                        os.lseek(fd, 0, 0)
                        os.write(fd, header(self.rate, size))
                    finally:
                        os.close(fd)
                    return "The recording was cut short" + reason
            except OSError:
                pass
            try:
                self.path.unlink(missing_ok=True)
            except OSError:
                pass
        return "The recording could not be saved" + reason

    def _record(self):
        if self.epoch() < wigle.MIN_EPOCH:
            return "The clock is not set yet, so nothing is recorded"
        self.folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.free(self.folder).free < MIN_FREE:
            return FULL
        path = self._name()
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        self.path = path            # only now: a file this recording did not make is never touched
        size, patched, why = 0, self.clock(), ""
        with os.fdopen(fd, "wb") as out:
            out.write(header(self.rate, 0))
            while not why:
                try:
                    sound = self.queue.get(timeout=0.5)
                except queue.Empty:
                    sound = b""
                    if self.ending:
                        break
                if sound is None:
                    break
                if sound:
                    out.write(sound)
                    size += len(sound)
                    self.seconds = size / (2.0 * self.rate)
                if self.seconds >= MAX_SECONDS or size >= MAX_BYTES:
                    why = self.ending = "Recording saved at the longest length allowed"
                elif self.clock() - patched >= HEADER_SECONDS:
                    # The sizes at the start are kept right while it runs, so that a file cut short still plays.
                    patched = self.clock()
                    out.flush()
                    out.seek(0)
                    out.write(header(self.rate, size))
                    out.seek(0, 2)
                    if self.free(self.folder).free < LOW_FREE:
                        # ending is set with it: no sound is taken any more, so none can be counted as lost.
                        why = self.ending = "Recording saved. Storage is almost full"
            out.seek(0)
            out.write(header(self.rate, size))
        if not size:
            self.path.unlink(missing_ok=True)
            return "Nothing was heard, nothing saved"
        if not self.path.exists():
            return "The recording was deleted, nothing saved"
        self.saved = True
        if self.lost:
            return "Recording saved, but some sound was lost"
        return why or self.ending or SAVED


def recordings(folder):
    """The recordings saved, newest first: {"path", "name", "epoch", "size", "mhz", "mode", "seconds"}."""
    found = []
    try:
        paths = sorted(Path(folder).iterdir(), reverse=True)
    except OSError:
        return []
    for path in paths:
        match = _FILE.fullmatch(path.name)
        if match is None:
            continue
        try:
            size = path.stat().st_size
            if size <= 44:
                continue            # nothing in it to play, as after the power was cut
            epoch = calendar.timegm(time.strptime(match.group(1), "%Y%m%d-%H%M%S"))
        except (OSError, ValueError, OverflowError):
            continue
        rate = RATES[match.group(3).lower()]
        found.append({"path": path, "name": path.name, "epoch": epoch, "size": size, "mhz": match.group(2),
                      "mode": match.group(3), "seconds": max(0, size - 44) / (2.0 * rate)})
    return found


def delete(entry):
    """Remove one recording. False when it stays."""
    try:
        entry["path"].unlink(missing_ok=True)
    except OSError:
        return False
    return True


# One time of listening
class Session:
    """Everything one time of listening needs. The screen sets what it wants with one assignment each and reads
    `view` and `told`; body() does the work on the thread that has the stick."""

    def __init__(self, want, squelch=0, volume="medium", folder=None, plugged=None, serial="", pi=False, gain=None,
                 epoch=time.time, free=shutil.disk_usage, ready=None):
        self.want, self.squelch, self.volume = want, squelch, volume
        self.folder, self.plugged, self.serial, self.pi = folder, plugged or (lambda: True), serial, pi
        self.gain = gain or tones.speaker_gain
        self.epoch, self.free = epoch, free
        self.ready = ready or _ready
        self.view = View(STARTING, want.hz, want.mode, 0.0, True, "", "", None)
        # (how many things were told, the words, "good", "warn" or "bad"): the screen shows each new one once.
        self.told = (0, "", "")
        self.recording = False
        self.settle, self.open_wait, self.start_wait, self.silent = SETTLE, OPEN_WAIT, START_WAIT, SILENT
        self.rec_wait = 0.3         # how long a recording that ends is given to say how it went
        self._recorder = None
        self._late = []             # recordings that were ended and had not said how it went in that time
        self._loudness = [None, None, False]       # the answer, when it was asked, whether an answer is awaited

    # The screen's side
    def tune(self, want):
        self.want = want

    def record(self, on):
        self.recording = bool(on)

    def tell(self, words, kind="warn"):
        self.told = (self.told[0] + 1, words, kind)

    @property
    def recording_path(self):
        """The file that is being recorded to right now, or None."""
        recorder = self._recorder
        if recorder is None:
            late = [item for item in list(self._late) if not item.done.is_set()]
            recorder = late[-1] if late else None
        return recorder.path if recorder is not None else None

    # The tool's side
    def body(self, hold):
        """Listen until asked to stop. "" or why it ended, in words."""
        try:
            return self._listen(hold)
        finally:
            self._end_recording("")

    def _load(self, hold):
        """numpy, loaded on a thread of its own: the first time takes seconds, and a stop must not wait for it."""
        found = []

        def load():
            try:
                import numpy
                numpy.fft.rfft(numpy.zeros(8, dtype=numpy.float32))
                found.append(numpy)
            except Exception:
                found.append(None)
        threading.Thread(target=load, daemon=True, name="listen-numpy").start()
        while not found:
            if hold.wait(0.05):
                return None, True
        return found[0], False

    def _ask_loudness(self, now):
        """How much louder the stream must be to make up for the speaker's slider, asked off this thread."""
        state = self._loudness
        if state[2] or (state[1] is not None and now - state[1] < GAIN_SECONDS):
            return
        state[1], state[2] = now, True

        def ask():
            try:
                answer = self.gain()
                state[0] = float(answer[1]) if answer else 1.0
            except Exception:
                state[0] = 1.0
            state[2] = False
        threading.Thread(target=ask, daemon=True, name="listen-gain").start()

    def _listen(self, hold):
        np, stopped = self._load(hold)
        if stopped:
            return ""
        if np is None:
            return NO_NUMPY
        binary, out = hold.find(BINARY), hold.find(PLAYER)
        if not binary:
            return adsb.WORDS[adsb.NO_TOOLS]
        if not out:
            return NO_SPEAKER
        self._ask_loudness(hold.clock())
        speaker = Speaker(hold, out)
        said = Path(hold.folder) / "listen.err"
        radio = ear = chain = pacer = running = pending = None
        spawned = changed = first = last = 0.0
        next_spawn = checked = 0.0
        carry = b""
        try:
            while not hold.stopping():
                now = hold.clock()
                want = self.want
                if radio is None:
                    if now < next_spawn:
                        hold.wait(0.02)
                        continue
                    running, pending = want, None
                    rate = RATES[want.mode]
                    chain = Chain(want.mode, np)
                    if pacer is None or pacer.rate != rate:
                        pacer = Pacer(rate)
                    pacer.clear()
                    try:
                        with open(said, "wb") as beside:
                            radio = hold.spawn(runner.gentle(hold.find, ("setpriv", "nice")) + command(binary, want),
                                               stick=True, stdout=subprocess.PIPE, stderr=beside)
                    except (OSError, subprocess.SubprocessError) as exc:
                        return "Listen could not start: %s" % (getattr(exc, "strerror", None) or "it failed")
                    ear, spawned, first, last, carry = Ear(said), now, None, now, b""
                    self._show(TUNING, running, 0.0, True, ear)
                    continue
                if want != running:
                    if want != pending:
                        pending, changed = want, now
                        pacer.clear()
                        self._end_recording("Recording saved. Tuning ends a recording")
                        self._show(TUNING, want, 0.0, True, ear)
                    if now - changed >= self.settle:
                        freed = self._release(hold, radio, ear, spawned)
                        radio = None
                        if not freed:
                            return STUCK
                        next_spawn = hold.clock() + hold.rest
                        continue
                elif pending is not None:
                    # Back on what plays before the stick was moved: the next step away is a new one.
                    pending = None
                sound = self._read(radio)
                if sound is None:
                    # rtl_fm closed its sound: it ended by itself.
                    ear.read()
                    hold.let_go(radio)
                    radio = None
                    return ended_words(ear.text, self.plugged(), first is not None, self.pi)
                if sound:
                    sound, carry = carry + sound, b""
                    if len(sound) % 2:
                        sound, carry = sound[:-1], sound[-1:]
                    first, last = first if first is not None else now, now
                    if want == running and sound:
                        level, opened, played, kept = chain.feed(sound, self.squelch, VOLUMES.get(self.volume, 0.2))
                        pacer.add(played)
                        if self._recorder is not None:
                            self._recorder.put(kept)
                        self._show(PLAYING if opened else QUIET, running, level, opened, ear, chain)
                if speaker is not None and (self._loudness[0] is not None or now - spawned > 2.5):
                    for piece in pacer.due(now):
                        if not speaker.play(piece, pacer.rate, self._loudness[0] or 1.0, now):
                            return NO_SPEAKER
                if now - checked >= 0.1:
                    checked = now
                    why = self._watch(ear, speaker, now, spawned, first, last, running if want == running else None)
                    if why:
                        return why
        finally:
            # The recording first: what is said about the stick must be the last thing said, and so the one read.
            self._end_recording("")
            if radio is not None and not self._release(hold, radio, ear, spawned):
                self.tell(STUCK, "bad")
            speaker.shut()
        return ""

    def _watch(self, ear, speaker, now, spawned, first, last, steady):
        """What is looked at ten times a second: what rtl_fm said, whether sound still comes, the recording and
        the speaker's slider. "" or why Listen must end."""
        ear.read()
        if ear.flooded:
            return "The radio program reported too many errors"
        if ear.gone or (first is not None and now - last > self.silent):
            return UNPLUGGED if not self.plugged() else "The stick stopped sending. Unplug it and plug it in again"
        if first is None and now - spawned > self.start_wait:
            return UNPLUGGED if not self.plugged() else "The stick opened but sent nothing. Check it in Stick"
        for late in [item for item in self._late if item.done.is_set()]:
            self._late.remove(late)
            self.tell(late.note, "good" if late.saved else "warn")
        self._ask_loudness(now)
        wanted = self._loudness[0]
        if speaker.proc is not None and wanted is not None and abs(wanted - speaker.gain) > 0.05 * speaker.gain:
            speaker.shut()          # the slider moved: the next piece opens a player at the new loudness
        recorder = self._recorder
        if self.recording and recorder is None and first is not None and steady is not None:
            recorder = self._recorder = Recorder(self.folder, steady.hz, steady.mode, self.epoch, self.free)
            recorder.start()
        elif not self.recording and recorder is not None and not recorder.ending:
            recorder.finish()
        if recorder is not None and recorder.done.is_set():
            self._recorder, self.recording = None, False
            self.tell(recorder.note, "good" if recorder.saved else "warn")
            recorder = None
        elif recorder is not None and self.view.rec != int(recorder.seconds):
            self.view = self.view._replace(rec=int(recorder.seconds))
        if recorder is None and self.view.rec is not None:
            self.view = self.view._replace(rec=None)
        return ""

    def _show(self, state, want, level, opened, ear, chain=None):
        note = ear.notes[0] if ear is not None and ear.notes else ""
        if not note and ear is not None and self.serial and ear.serial and ear.serial != self.serial:
            note = OTHER_STICK
        if not note and chain is not None and chain.loud:
            note = LOUD
        self.view = View(state, want.hz, want.mode, round(level, 2), opened, ear.gain if ear is not None else "",
                         note, self.view.rec)

    def _read(self, radio):
        """The sound rtl_fm has ready: bytes, b"" when there is none yet, None once it closed its sound."""
        try:
            fd = radio.stdout.fileno()
            if not self.ready(fd, 0.02):
                return b""
            return os.read(fd, 16384) or None
        except (OSError, ValueError):
            return None

    def _release(self, hold, radio, ear, spawned):
        """Let go of rtl_fm the polite way. It only hears a request to stop once it opened the stick, so it is given
        a moment to get there first. False when it had to be killed."""
        while not ear.opened and radio.poll() is None and hold.clock() - spawned < self.open_wait:
            hold.pause(0.05)
            ear.read()
        return hold.let_go(radio)

    def _end_recording(self, why):
        """End the recording that runs, if one does. Its thread is given a moment to say how it went; the SD card
        is never waited for longer than that."""
        recorder, self._recorder = self._recorder, None
        self.recording = False
        if recorder is None:
            return
        if not recorder.ending:
            recorder.finish(why)
        if recorder.done.wait(self.rec_wait):
            self.tell(recorder.note, "good" if recorder.saved else "warn")
        else:
            # How it went is said once it is known, for as long as Listen goes on.
            self._late.append(recorder)
            self.tell("The recording is still being saved", "warn")
        self.view = self.view._replace(rec=None)


def _ready(fd, seconds):
    return bool(select.select([fd], [], [], seconds)[0])
