"""Alert tones played one at a time on a dedicated audio thread.

The tone queue rules come from Dragon Detector (MIT, Valleytech Custom Solutions).
"""

import errno
import hashlib
import importlib.util
import io
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
import time
import wave

from quartermaster.alerts import tone_stream

RATE = 22050
# Original tone curve, also used for dedicated device warnings.
LOUDNESS = {"high": 1.0, "kinda": 0.70, "medium": 0.45, "low": 0.20, "off": 0.0}
PEAK = 0.95             # the loudest a tone may peak, kept just under full scale so it never clips
VOLUMES = {name: round(PEAK * share ** (1 / 0.6), 4) for name, share in LOUDNESS.items()}
PLAIN_VOLUMES = {"high": 0.7, "kinda": 0.55, "medium": 0.4, "low": 0.2, "off": 0.0}
# Ordinary alerts use one volume curve on both backends, with headroom below full scale.
# The system slider and mute remain in charge of the speaker. Do not boost a stream to
# compensate for a quiet slider, or bake a second slider attenuation into fallback WAVs.
CARDPUTER_PEAK = 0.85
CARDPUTER_VOLUMES = {name: round(CARDPUTER_PEAK * share ** (1 / 0.6), 4)
                    for name, share in LOUDNESS.items()}
CARDPUTER_PLAIN_VOLUMES = CARDPUTER_VOLUMES
PCM_CACHE_BYTES = 4 * 1024 * 1024
PREPARE_MAX = 64
# A boosted player that ends this soon after it started could not play: aplay plays from then on.
EARLY_SECONDS = 2.0
PIPEWIRE_AGAIN_SECONDS = 120.0     # after pw-play failed, aplay plays the tones this long, then pw-play again
REPEAT_SECONDS, EXPIRE_SECONDS = 4.0, 10.0
# Every new device sounds: its tone plays once more after the one playing, up to EACH_MAX waiting per kind
# (so a flood of fake adverts never rings on for minutes), and waits up to EACH_EXPIRE_SECONDS for its turn.
EACH_MAX, EACH_EXPIRE_SECONDS = 3, 30.0
NOTICE_PRIORITY = 100       # ahead of ordinary alerts, waiting for the current sound to finish
PREVIEW = 1000              # a preview or anything more urgent can interrupt the current sound
WRITE_PRIORITY = PREVIEW + 1
BATTERY_PRIORITY = WRITE_PRIORITY + 1
RETRY_SECONDS = (2.0, 10.0, 60.0)
PLAY_TIMEOUT, END_TIMEOUT = 10.0, 0.1
PREVIEW_SETTLE = 0.14  # Keep playing through quick back-and-forth choices.
# Upper bound on compensation for device warnings and other audio users of speaker_gain.
MAX_GAIN, GAIN_SECONDS, GAIN_TIMEOUT = 10.0, 10.0, 2.0
# Target after software speaker attenuation for dedicated device warnings and other users.
SPEAKER_CLEAN = 0.5


def _seg(f0, f1, ms, kind="sine", level=1.0, curve="lin"):
    return (f0, f1, ms, kind, level, curve)


def _rest(ms):
    return (0, 0, ms, "sine", 0.0, "lin")


C5 = 523.25


TONES = {
    # A police wail, twice: one unbroken sound that climbs fast, slows near the top, holds a moment and falls away.
    "siren": ("Siren", [_seg(750, 1700, 3400, "wail", 1.0, 2)]),
    "yelp": ("Yelp", [_seg(650, 1650, 170, "tri"), _seg(1650, 650, 170, "tri")] * 4),
    "chirp": ("Chirp", [_seg(2000, 3400, 55), _rest(45)] * 3 + [_seg(3300, 1900, 180, curve="exp")]),
    "caw": ("Crow caw", [_seg(495, 365, 270, "caw"), _rest(155), _seg(470, 330, 310, "caw", 0.9)]),
    "shutter": ("Shutter", [_seg(0, 0, 10, "noise"), _rest(45), _seg(0, 0, 14, "noise", 0.8), _rest(70),
                            _seg(700, 2600, 320, "sine", 0.55, "exp")]),
    "ping": ("Ping", [_seg(2093, 2093, 180, "glass"), _seg(2637, 2637, 320, "glass")]),
    "blip": ("Blip", [_seg(880, 880, 50, level=0.55), _rest(35), _seg(1320, 1320, 70, level=0.55)]),
    "scream": ("Scream", [_seg(300, 440, 1700, "scream")]),
    "hilo": ("Hi-lo", [_seg(932, 932, 220, "tri", 0.8), _seg(698, 698, 220, "tri", 0.8)] * 3),
    "sonar": ("Sonar", [_seg(1340, 1318, 520, "decay"), _seg(1318, 1318, 430, "decay", 0.36),
                        _seg(1318, 1318, 380, "decay", 0.13)]),
    "laser": ("Laser", [_seg(3300, 420, 150, "square", 0.5, "exp"), _rest(60)] * 3),
    "owl": ("Owl hoot", [_seg(585, 540, 180, "hoot"), _rest(95), _seg(585, 540, 180, "hoot"), _rest(270),
                         _seg(560, 480, 430, "hoot")]),
    "horn": ("Ship horn", [_seg(185, 185, 1150, "horn")]),
    "whistle": ("Wolf whistle", [_seg(1000, 2350, 250, "sine", 0.8, "exp"), _rest(120),
                                 _seg(1050, 2500, 540, "sine", 0.8, "arc")]),
    "oolala": ("Oo la la", [_seg(294, 349, 430, "voice", 1.0, "oo"), _rest(35), _seg(440, 440, 170, "voice", 1.0, "la"),
                            _rest(25), _seg(392, 349, 520, "voice", 1.0, "la")]),
    "powerup": ("Power up", [_seg(C5, C5, 120, "chip", 1.0, (step, step + 4, step + 7, step + 12))
                             for step in (0, 2, 4, 6)] + [_seg(C5, C5, 240, "chip", 1.0, (12, 16, 19, 24) * 4),
                                                          _seg(C5, C5, 120, "chip", 0.5, (12, 16, 19, 24) * 2)]),
    "arcade": ("Arcade alarm", [_seg(880, 880, 150, "chip", 1.0, (0, 12) * 5),
                                _seg(659.26, 659.26, 150, "chip", 1.0, (0, 12) * 5)] * 4),
    "sprinter": ("Pixel sprint", [_seg(659, 659, 105, "chip", 0.56, (0,)), _rest(38),
                                  _seg(831, 831, 66, "chip", 0.52, (0,)), _rest(18),
                                  _seg(740, 740, 147, "tri", 0.88), _rest(32),
                                  _seg(1109, 1109, 72, "chip", 0.53, (0,)), _rest(22),
                                  _seg(988, 988, 166, "tri", 0.90),
                                  _seg(1245, 1245, 108, "chip", 0.48, (0,))]),
    "boost": ("Bit boost", [_seg(311, 311, 205, "chip", 0.52, (0, 3, 5, 8)),
                            _seg(311, 311, 185, "chip", 0.55, (7, 10, 12, 17, 19)),
                            _rest(38), _seg(311, 311, 94, "chip", 0.55, (19, 22, 24)),
                            _seg(1245, 1245, 165, "decay", 0.9)]),
    "beacon": ("Beacon fanfare", [_seg(370, 370, 145, "brass"), _rest(38), _seg(554, 554, 195, "brass"),
                                  _rest(55), _seg(494, 494, 94, "brass"), _rest(26),
                                  _seg(659, 659, 142, "brass"), _seg(740, 740, 365, "brass")]),
    "wrist": ("Wrist call", [_seg(1180, 1930, 63, level=0.78), _rest(31),
                              _seg(2075, 1820, 85, level=0.74), _rest(143),
                              _seg(965, 1510, 92, level=0.85), _rest(29),
                              _seg(1700, 1330, 158, "decay", 0.93)]),
    "yesohmy": ("Yes! Oh my God!", []),
}
TONES["silent"] = ("Silent", [])
TONES["beep"] = ("Recon beep", [_seg(1760, 1760, 90, level=0.9), _rest(40), _seg(2349, 2349, 120, level=0.9)])
# Three falling pairs, distinct from the sounds users can assign to detections.
TONES["battery"] = ("Low battery", [_seg(2093, 2093, 170, "chip", 1.0, (0,)), _rest(45),
                                    _seg(1397, 1397, 260, "chip", 1.0, (0,)), _rest(160)] * 3)
TONES["space"] = ("Storage low", [_seg(880, 880, 110), _rest(100), _seg(880, 880, 260)])
TONES["write_error"] = ("Log write failed", [_seg(1568, 784, 180, "tri"), _rest(55)] * 3)
TONES["gps_lost"] = ("GPS fix lost", [_seg(1319, 1319, 95), _rest(55), _seg(659, 659, 180)])
TONES["gps_restored"] = ("GPS fix restored", [_seg(659, 659, 95), _rest(55), _seg(1319, 1319, 145)])
DEVICE_TONES = {"battery", "space", "write_error", "gps_lost", "gps_restored"}
ORDER = ("siren", "yelp", "chirp", "caw", "shutter", "ping", "blip", "scream", "hilo", "sonar", "laser", "owl",
         "horn", "whistle", "oolala", "powerup", "arcade", "sprinter", "boost", "beacon", "wrist", "yesohmy", "silent")
VOWEL = ((820, 120, 1.0), (1220, 140, 0.85), (2650, 200, 0.5), (3500, 260, 0.3))
# Mouth shapes of a singing voice: (center Hz, width Hz, gain) of its first four formants.
VOICE = {"oo": ((380, 160, 1.0), (950, 200, 0.7), (2700, 300, 0.4), (3600, 400, 0.2)),
         "l": ((380, 160, 0.9), (1300, 200, 0.45), (2900, 300, 0.3), (3700, 400, 0.15)),
         "a": ((850, 180, 1.0), (1220, 200, 0.8), (2810, 300, 0.4), (3700, 400, 0.2))}


# Your own sounds: MP3 and WAV files in the tones folder, named "my:" and the file's name without its ending. Copy
# them in, or add one from the phone setup page, which turns an MP3 or WAV into a WAV there. Only the first
# MY_SECONDS are played. An MP3 needs ffmpeg, which plays it once into the tone cache.
MY = "my:"
MY_SECONDS = 6.0
SOUNDS = "tones"        # the folder, next to logs
MY_LIMIT = 20
MY_BYTES = 4 * 1024 * 1024
MY_ENDINGS = (".wav", ".mp3")       # a WAV wins over an MP3 of the same name
# A name copied in by hand may hold any letters but no slashes, and may not start with a dot (a hidden file).
MY_NAME = re.compile(r"[^\x00-\x1f/\\.][^\x00-\x1f/\\]{0,47}")
_folder = None
_ffmpeg = []


def use_folder(folder):
    """Where your own sounds are: the app's tones folder."""
    global _folder
    _folder = Path(folder) if folder else None


def folder():
    return _folder


def ffmpeg():
    """The ffmpeg that turns an MP3 into samples, looked for once, or None."""
    if not _ffmpeg:
        _ffmpeg.append(shutil.which("ffmpeg"))
    return _ffmpeg[0]


def my_name(text):
    """A file name made from what was typed, or "": letters, digits, spaces, dots, dashes and underscores."""
    text = re.sub(r"[^A-Za-z0-9 _.-]+", "", str(text or "")).strip(" ._-")[:32].strip()
    return text if MY_NAME.fullmatch(text) else ""


def my_files(where=None):
    """Your own sounds' files by name, at most MY_LIMIT, in the tones folder or where. An MP3 counts only when
    ffmpeg can play it."""
    where = Path(where) if where else _folder
    if where is None:
        return {}
    endings = MY_ENDINGS if ffmpeg() else MY_ENDINGS[:1]
    found = {}
    try:
        for path in where.iterdir():
            ending = path.suffix.lower()
            if ending in endings and MY_NAME.fullmatch(path.stem) and path.is_file():
                kept = found.get(path.stem)
                if kept is None or endings.index(ending) < endings.index(kept.suffix.lower()):
                    found[path.stem] = path
    except OSError:
        return {}
    return {stem: found[stem] for stem in sorted(found, key=lambda stem: (stem.lower(), stem))[:MY_LIMIT]}


def my_path(tone):
    """The file of one of your sounds, or None when tone is not one, or its file is gone."""
    if _folder is None or not isinstance(tone, str) or not tone.startswith(MY):
        return None
    stem = tone[len(MY):]
    return my_files().get(stem) if MY_NAME.fullmatch(stem) else None


def my_tones():
    """Your own sounds, by name, in order."""
    return tuple(MY + stem for stem in my_files())


def known(tone):
    """A tone that can play: a built-in one, or one of your sounds whose file is there."""
    return tone in TONES or my_path(tone) is not None


def read_sound(path):
    """One of your sound files as read_wav gives it. An MP3 is played into a WAV by ffmpeg first."""
    path = Path(path)
    if path.suffix.lower() == ".wav":
        return read_wav(path)
    command = ffmpeg()
    if command is None:
        raise ValueError("an MP3 needs ffmpeg")
    try:
        done = subprocess.run([command, "-nostdin", "-v", "error", "-t", "%g" % MY_SECONDS, "-i", str(path),
                               "-vn", "-ac", "1", "-ar", str(RATE), "-f", "wav", "-"],
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=30)
    except (OSError, subprocess.SubprocessError) as error:
        raise ValueError("ffmpeg could not play it") from error
    if done.returncode or not done.stdout:
        raise ValueError("ffmpeg could not play it")
    # ffmpeg writes to a pipe, so its WAV header cannot say how long the sound is: read the samples after it.
    data = done.stdout
    at = data.find(b"data", 12)
    if at < 0:
        raise ValueError("ffmpeg could not play it")
    header = bytearray(data[:at + 8])
    header[at + 4:at + 8] = (len(data) - at - 8).to_bytes(4, "little")
    header[4:8] = (len(data) - 8).to_bytes(4, "little")
    return read_wav(bytes(header) + data[at + 8:])


def choices():
    """Every tone to pick from, in order: the built-in ones, then your own, then Silent."""
    return ORDER[:-1] + my_tones() + ORDER[-1:]


def name(tone):
    if isinstance(tone, str) and tone.startswith(MY):
        return tone[len(MY):]
    return TONES.get(tone, ("?",))[0]


def read_wav(source):
    """A WAV file (a path or bytes) as samples from -1 to 1 at RATE, one channel, at most MY_SECONDS, the loudest
    sample at 1. Raises ValueError for anything that is not a short uncompressed WAV."""
    import numpy as np
    try:
        with wave.open(io.BytesIO(source) if isinstance(source, (bytes, bytearray)) else str(source), "rb") as w:
            channels, width, rate, frames = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
            if not 1 <= channels <= 2 or width not in (1, 2, 3, 4) or not 4000 <= rate <= 192000:
                raise ValueError("not a sound this can play")
            raw = w.readframes(min(frames, int(rate * MY_SECONDS) + 1))
    except (wave.Error, EOFError, OSError) as error:
        raise ValueError("not a WAV file") from error
    raw = raw[:len(raw) - len(raw) % (width * channels)]
    if width == 3:
        bytes3 = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3).astype(np.int64)
        values = bytes3[:, 0] | bytes3[:, 1] << 8 | bytes3[:, 2] << 16
        samples = (values - (values >> 23 << 24)).astype(float)
    else:
        samples = np.frombuffer(raw, dtype={1: np.uint8, 2: "<i2", 4: "<i4"}[width]).astype(float)
    if width == 1:
        samples -= 128
    samples = samples.reshape(-1, channels).mean(axis=1)
    if not len(samples):
        raise ValueError("an empty sound")
    if rate != RATE:
        count = max(1, int(len(samples) * RATE / rate))
        samples = np.interp(np.arange(count) * rate / RATE, np.arange(len(samples)), samples)
    samples = samples[:int(RATE * MY_SECONDS)]
    loudest = float(np.max(np.abs(samples)))
    if loudest <= 0:
        raise ValueError("a silent sound")
    samples = samples / loudest
    # A short fade at each end, so a cut-off sound never ends in a click.
    fade = min(len(samples) // 2, int(RATE * 0.01))
    if fade:
        ramp = np.linspace(0.0, 1.0, fade)
        samples[:fade] *= ramp
        samples[-fade:] *= ramp[::-1]
    return samples


def _smooth(x):
    import numpy as np
    x = np.clip(x, 0.0, 1.0)
    return x * x * (3 - 2 * x)


def _clean_square(angle, freq):
    """A square wave whose edges are smoothed over one sample (polyBLEP), so its high notes keep their pitch at
    RATE instead of folding back into the tones a cheap square wave adds."""
    import numpy as np
    step = np.minimum(0.5, freq / RATE)
    phase = (angle / (2 * math.pi)) % 1.0

    def blep(at):
        before, after = at / step, (at - 1.0) / step
        return np.where(at < step, 2 * before - before * before - 1,
                        np.where(at > 1.0 - step, after * after + 2 * after + 1, 0.0))

    return np.where(phase < 0.5, 1.0, -1.0) + blep(phase) - blep((phase + 0.5) % 1.0)


def _sing(syllable, angle, freq, n, noise):
    """One sung syllable, "oo" or "la": a voice through the formants of its mouth shape. An "l" opens into the
    "a" within 50 ms, a little quieter at first, as a sung "la" does."""
    import numpy as np
    seconds = np.arange(n) / RATE
    start, end = ("l", "a") if syllable == "la" else ("oo", "oo")
    move = _smooth(seconds / 0.05)
    # Every partial at once: a loop of small numpy calls waited for the GIL on each call while other threads ran.
    k = np.arange(1, int(RATE * 0.45 / float(np.max(freq))) + 1, dtype=float)[:, None]
    partial = k * freq
    shape = 0.0
    for (c0, w0, g0), (c1, w1, g1) in zip(VOICE[start], VOICE[end]):
        center, width, gain = c0 + (c1 - c0) * move, w0 + (w1 - w0) * move, g0 + (g1 - g0) * move
        shape = shape + gain / (1 + ((partial - center) / (width / 2)) ** 2)
    voice = np.sum(shape / k ** 0.5 * np.sin(k * angle), axis=0)
    voice = voice / np.max(np.abs(voice)) + 0.04 * noise.uniform(-1.0, 1.0, n)
    voice = voice / np.max(np.abs(voice))
    onset = 0.55 + 0.45 * move if syllable == "la" else np.minimum(1, seconds / 0.06)
    tail = np.minimum(1, (n / RATE - seconds) / 0.08)
    return np.tanh(1.8 * voice) / math.tanh(1.8) * onset * tail


def render(tone, volume="high", *, cardputer=False, plain=False):
    """The tone as signed 16-bit samples at RATE. Use the plain levels for aplay."""
    import numpy as np
    alert = cardputer and tone not in DEVICE_TONES
    levels = CARDPUTER_VOLUMES if alert else PLAIN_VOLUMES if plain else VOLUMES
    peak = 32767 * levels.get(volume, levels["high"])

    def encode(samples):
        if alert:
            return (np.clip(samples, -1.0, 1.0) * peak).astype("<i2")
        return np.clip(samples * peak, -32767, 32767).astype("<i2")

    if isinstance(tone, str) and tone.startswith(MY):
        path = my_path(tone)
        if path is None:
            raise ValueError("not a sound of yours")
        return encode(read_sound(path))
    noise = np.random.default_rng(7)
    out, phase = [], 0.0
    if tone == "yesohmy":
        voice = Path(__file__).resolve().parents[1] / "assets" / "sounds" / "yes-oh-my-god.wav"
        with wave.open(str(voice), "rb") as source:
            out.append(np.frombuffer(source.readframes(source.getnframes()), dtype="<i2") / 32768.0)
    segments = TONES[tone][1]
    for index, (f0, f1, ms, kind, level, curve) in enumerate(segments):
        n = int(RATE * ms / 1000)
        if n <= 0:
            continue
        t = np.arange(n) / n
        if kind == "noise":
            wave_ = noise.uniform(-1.0, 1.0, n)
        elif not f0:
            out.append(np.zeros(n))
            continue
        else:
            if kind == "scream":
                rise = np.minimum(1, t / 0.1)
                freq = (f0 * (f1 / f0) ** rise) * (1 - 0.2 * np.maximum(0, (t - 0.72) / 0.28) ** 2)
                seconds = np.arange(n) / RATE
                freq = freq * (1 + 0.012 * np.sin(2 * math.pi * 5.6 * seconds) + 0.006 * np.sin(2 * math.pi * 31 * seconds))
            elif kind == "chip":
                # 8-bit sound: the note changes in whole steps, as an arcade sound chip did, never in a slide.
                steps = np.asarray(curve, dtype=float)
                freq = f0 * 2 ** (steps[np.minimum(len(steps) - 1, np.arange(n) * len(steps) // n)] / 12)
            elif kind == "voice":
                seconds = np.arange(n) / RATE
                if f1 > f0:
                    glide = _smooth(seconds / 0.12)
                elif f1 < f0:
                    glide = _smooth((seconds - (n / RATE - 0.2)) / 0.2)
                else:
                    glide = 0.0
                freq = f0 * (f1 / f0) ** glide * (1 + 0.018 * np.sin(2 * math.pi * 5.6 * seconds) *
                                                  np.minimum(1, seconds / 0.15))
            elif kind == "wail":
                # One segment, never one per sweep: a join between segments fades out and in, and was heard as a
                # skip at the top. Each cycle (curve is how many) climbs for 40 %, holds for 8 % and falls for the
                # rest, down to where the next climb starts.
                cycle = (t * curve) % 1.0
                up = 1 - (1 - np.minimum(1.0, cycle / 0.40)) ** 2
                down = _smooth((cycle - 0.48) / 0.52)
                freq = f0 * (f1 / f0) ** np.where(cycle < 0.48, up, 1 - down)
            elif curve == "arc":
                freq = np.where(t < 0.4, f0 * (f1 / f0) ** (t / 0.4), f1 * (0.8 * f0 / f1) ** ((t - 0.4) / 0.6))
            else:
                freq = f0 * (f1 / f0) ** t if curve == "exp" else f0 + (f1 - f0) * t
            angle = phase + np.cumsum(2 * math.pi * freq / RATE)
            phase = float(angle[-1]) % (2 * math.pi)
            if kind == "tri":
                wave_ = 2 / math.pi * np.arcsin(np.sin(angle))
            elif kind == "square":
                wave_ = np.where(np.sin(angle) >= 0, 1.0, -1.0)
            elif kind == "wail":
                if alert:
                    # Keep the sweep and a little horn character, without the sustained square-wave buzz.
                    wave_ = (np.sin(angle) + 0.1 * np.sin(3 * angle)) / 0.9
                else:
                    wave_ = 0.85 * _clean_square(angle, freq) + 0.15 * np.sin(angle)
                wave_ = np.clip(wave_, -1.0, 1.0) * np.minimum(1, t / 0.006) * np.minimum(1, (1 - t) / 0.02)
            elif kind == "chip":
                wave_ = _clean_square(angle, freq)
            elif kind == "voice":
                wave_ = _sing(curve, angle, freq, n, noise)
            elif kind == "glass":
                wave_ = (np.sin(angle) + 0.35 * np.sin(2.76 * angle)) / 1.35 * np.exp(-5 * t)
            elif kind == "brass":
                bloom = np.minimum(1, t / 0.18)
                wave_ = (0.61 * np.sin(angle) + bloom * (0.26 * np.sin(2 * angle) + 0.13 * np.sin(3 * angle)))
                wave_ *= bloom * np.minimum(1, (1 - t) / 0.24)
            elif kind == "caw":
                # A crow's call has a rough, nasal voice with a short attack and a fading tail.
                voice = (np.sin(angle) + 0.8 * np.sin(2 * angle) + 0.65 * np.sin(3 * angle)
                         + 0.4 * np.sin(4 * angle)) / 2.85
                rasp = 0.75 + 0.25 * np.sin(angle / 8)
                wave_ = voice * rasp * np.minimum(1, t / 0.1) * np.minimum(1, (1 - t) / 0.28)
            elif kind == "scream":
                # A long open "aaaa": a rough voice through the mouth shape of that vowel.
                voice = np.zeros(n)
                for k in range(1, 13):
                    partial = k * freq
                    shape = sum(gain / (1 + ((partial - center) / (width / 2)) ** 2) for center, width, gain in VOWEL)
                    voice += shape / k ** 0.6 * np.sin(k * angle) * (partial < RATE * 0.45)
                voice += 0.12 * np.sin(angle / 2)
                rough = 1 - 0.22 * (0.5 + 0.5 * np.sin(2 * math.pi * 68 * seconds))
                breath = 0.05 * noise.uniform(-1.0, 1.0, n)
                swell = np.minimum(1, t / 0.03) * np.minimum(1, (1 - t) / 0.22) ** 0.7
                wave_ = (voice / np.max(np.abs(voice)) * rough + breath) * swell
            elif kind == "decay":
                wave_ = np.sin(angle) * np.exp(-5.5 * t)
            elif kind == "hoot":
                voice = (np.sin(angle) + 0.28 * np.sin(2 * angle) + 0.08 * np.sin(3 * angle)) / 1.36
                wave_ = voice * np.sin(math.pi / 2 * np.minimum(1, t / 0.25)) ** 2 * \
                    np.sin(math.pi / 2 * np.minimum(1, (1 - t) / 0.4)) ** 2
            elif kind == "horn":
                voice = np.zeros(n)
                for ratio in (1.0, 1.26):
                    for k in range(1, 17):
                        voice += np.sin(k * ratio * angle) / k
                wave_ = voice / np.max(np.abs(voice)) * np.minimum(1, t / 0.1) * np.minimum(1, (1 - t) / 0.2)
            else:
                wave_ = np.sin(angle)
        fade = max(1, min(int(RATE * 0.004), n // 2))
        ramp = np.arange(n)
        envelope = np.minimum(1.0, np.minimum(ramp / fade, (n - ramp) / fade))
        if cardputer and tone == "yelp":
            # The sweeps share a continuous phase. Fade only the start and end of the whole Yelp.
            if index:
                envelope[:fade] = 1.0
            if index < len(segments) - 1:
                envelope[-fade:] = 1.0
        out.append(wave_ * envelope * level)
    samples = np.concatenate(out) if out else np.zeros(0)
    return encode(samples)


def wav_bytes(tone, volume="high", *, cardputer=False, plain=False):
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(RATE)
        out.writeframes(render(tone, volume, cardputer=cardputer, plain=plain).tobytes())
    return buffer.getvalue()


def find_player():
    if importlib.util.find_spec("numpy") is None:
        return None
    return shutil.which("aplay")


def speaker_gain(run=subprocess.run):
    """Return pw-play and the requested stream gain, or None for aplay.

    wpctl shows the cubic-root volume (60 % corresponds to a linear gain of 0.216).
    Ordinary alerts use unity stream gain instead. The system slider and mute are read only."""
    command, wpctl = shutil.which("pw-play"), shutil.which("wpctl")
    if not command or not wpctl:
        return None
    try:
        said = run([wpctl, "get-volume", "@DEFAULT_AUDIO_SINK@"], capture_output=True, text=True,
                   timeout=GAIN_TIMEOUT).stdout or ""
        level = float(said.split()[1]) ** 3 if said.startswith("Volume:") else None
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None
    if level is None:
        return None
    return command, min(MAX_GAIN, SPEAKER_CLEAN / max(level, 1e-6))


class ToneQueue:
    """Bounded tone requests with fair service between ordinary alert kinds.

    New devices may queue EACH_MAX tones per kind. More requests are counted as coalesced and refused, so the
    caller does not report them as accepted. The oldest waiting request sets that kind's deadline; neither a new
    arrival nor playing one repeat extends it. Device notices, warnings and previews retain strict priority.
    """

    def __init__(self):
        self.pending, self.last = {}, {}
        self.coalesced, self.expired = 0, 0
        self._served, self._turn = {}, 0

    @property
    def pending_count(self):
        return sum(item[3] for item in self.pending.values())

    def request(self, kind, sound, priority, now, force=False, each=False):
        self.best(now)
        held = self.pending.get(kind)
        if each:
            count = (held[3] if held and held[4] else 0) + 1
            if count > EACH_MAX:
                self.coalesced += 1
                return False
            at = held[1] if held and held[4] else now
            self.pending[kind] = (max(priority, held[0]) if held else priority, at, sound, count, True)
            return True
        if not force and now - self.last.get(kind, -REPEAT_SECONDS) < REPEAT_SECONDS:
            return False
        if held is not None and held[4]:
            return True                     # a new device's tone already waits: it plays
        self.pending[kind] = (priority, held[1] if held else now, sound, 1, False)
        return True

    def best(self, now):
        for kind in [k for k, item in self.pending.items()
                     if now - item[1] > (EACH_EXPIRE_SECONDS if item[4] else EXPIRE_SECONDS)]:
            self.expired += self.pending[kind][3]
            del self.pending[kind]
        return max((item[0] for item in self.pending.values()), default=None)

    def next_kind(self):
        if not self.pending:
            return None
        notices = [kind for kind, item in self.pending.items() if item[0] >= NOTICE_PRIORITY]
        if notices:
            return max(notices, key=lambda kind: self.pending[kind][0])
        # A new kind gets a turn before another repeat. Among kinds already heard, serve the least recent first.
        # Priority breaks ties, including a burst that arrives before any of its kinds have sounded.
        return min(self.pending, key=lambda kind: (self._served.get(kind, -1), -self.pending[kind][0]))

    def take(self, now):
        if self.best(now) is None:
            return None
        kind = self.next_kind()
        priority, at, sound, count, each = self.pending.pop(kind)
        if count > 1:
            self.pending[kind] = (priority, at, sound, count - 1, each)
        self.last[kind] = now
        self._served[kind] = self._turn
        self._turn += 1
        return kind, priority, sound


class Player:
    """Queue tones for the audio thread. CardputerZero can share one stream across a burst."""

    def __init__(self, directory=None, popen=subprocess.Popen, clock=time.monotonic, *, cardputer=False, gain=None,
                 streaming=True):
        self.command = find_player()
        self.directory = Path(directory) if directory else None
        self.cardputer = cardputer
        self.popen, self.clock = popen, clock
        self.queue = ToneQueue()
        self.failed = False
        self.played = 0
        self.failures, self.retry_at = 0, 0.0
        self._child, self._child_priority, self._child_boosted = None, 0, False
        self._child_at = 0.0
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._thread = None
        self._stopping = False
        self.gain = gain
        self._route, self._route_at, self._pipewire, self._pipewire_off = None, None, True, None
        self._child_job = None
        self._request = None
        self._generation = 0
        self._retiring = None
        self._use_stream = cardputer and streaming
        self._stream = None
        self._pcm_cache, self._pcm_bytes = {}, 0
        self._pcm_lock = threading.Lock()
        self._prepare_lock = threading.Lock()
        self._prepare_thread, self._prepare_pending = None, {}

    def available(self):
        return bool(self.command) and not self.failed

    @property
    def unheard(self):
        """Every try of the last tones failed: aplay is there, but the sound device is missing or busy."""
        return self.failures >= len(RETRY_SECONDS)

    def audio_status(self):
        """A numeric snapshot for diagnostics; no sound or device identifiers are included."""
        with self._lock:
            return {"pending": self.queue.pending_count, "coalesced": self.queue.coalesced,
                    "expired": self.queue.expired, "played": self.played, "failures": self.failures}

    def start(self):
        """Start an idle worker from the caller's thread, before a detector lowers its own priority."""
        with self._lock:
            return self.available() and self._start()

    def _start(self):
        """The caller holds _lock. Starting early plays nothing and the idle worker waits without polling."""
        if self._thread is not None:
            return not self._stopping
        self._stopping = False
        try:
            thread = threading.Thread(target=self._run, daemon=True, name="tones")
            thread.start()
        except (RuntimeError, OSError):
            # Leave the player restartable. Never queue sounds for, or join, an unstarted worker.
            return False
        self._thread = thread
        return True

    def play(self, tone, volume="high", kind=None, priority=50, preview=False, each=False):
        """Queue a tone without waiting. each adds a new-device tone up to the bounded per-kind limit."""
        if not known(tone) or tone == "silent" or volume == "off" or not self.available():
            return False
        with self._lock:
            if not self._start():
                return False
            if preview:
                previous = self.queue.pending.pop("preview", None)
                # Cancel a pending switch back to the current sound and ignore rapid duplicate presses.
                # A later press of P can still replay a tone deliberately.
                if (self._stream and self._stream.remaining and not self._stream.fading and not self._stream.draining
                        and (previous or self.clock() - self._child_at < 0.35)
                        and self._child_job == ("preview", PREVIEW, (tone, volume))):
                    return True
            accepted = self.queue.request("preview" if preview else (kind or tone), (tone, volume),
                                          PREVIEW if preview else priority, self.clock(), force=preview,
                                          each=each and not preview)
        if accepted:
            self._wake.set()
        return accepted

    def prepare(self, wanted):
        """Warm the selected WAVs and PCM on a background thread before alerts need them.

        Rendering can take over a second on CardputerZero. Returns the warm-up thread, or None."""
        wanted = [(tone, volume) for tone, volume in dict.fromkeys(wanted)
                  if tone != "silent" and volume != "off" and known(tone)]
        if not wanted or not self.available():
            return None

        def make():
            try:
                os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), 10)
            except (AttributeError, OSError):
                pass
            try:
                while True:
                    with self._prepare_lock:
                        if self._stopping or not self._prepare_pending:
                            self._prepare_pending.clear()
                            self._prepare_thread = None
                            return
                        tone, volume = next(iter(self._prepare_pending))
                        del self._prepare_pending[tone, volume]
                    try:
                        for plain in ((False, True) if self.cardputer else (True,)):
                            path = self.path(tone, volume, plain=plain)
                            if self.cardputer and tone not in DEVICE_TONES:
                                self.samples(path)
                                self.playback_path(path)
                    except Exception:
                        from quartermaster.system import faults
                        faults.note("Alert tone")
            finally:
                with self._prepare_lock:
                    if self._prepare_thread is threading.current_thread():
                        self._prepare_thread = None

        with self._prepare_lock:
            for pair in wanted:
                self._prepare_pending.pop(pair, None)
                self._prepare_pending[pair] = None
            while len(self._prepare_pending) > PREPARE_MAX:
                self._prepare_pending.pop(next(iter(self._prepare_pending)))
            if self._prepare_thread is not None:
                return self._prepare_thread
            try:
                thread = threading.Thread(target=make, daemon=True, name="tones-ahead")
                self._prepare_thread = thread
                thread.start()
            except (RuntimeError, OSError):
                self._prepare_thread = None
                self._prepare_pending.clear()
                return None  # Optional warm-up. The player can still render a tone on demand.
            return thread

    def stop(self):
        with self._lock:
            self._stopping = True
            self._generation += 1
            self.queue.pending.clear()
            self._end_child()
            thread = self._thread
        with self._prepare_lock:
            self._prepare_pending.clear()
        self._wake.set()
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2)
            with self._lock:
                if self._thread is thread and not thread.is_alive():
                    self._thread = None

    def hush(self):
        """Quiet ordinary alerts and previews while letting device warnings play."""
        with self._lock:
            self.queue.pending = {kind: request for kind, request in self.queue.pending.items()
                                  if request[2][0] in DEVICE_TONES}
            if self._request is not None and self._request[2][0] not in DEVICE_TONES:
                self._generation += 1
                self._end_child()

    def _end_child(self):
        child, self._child = self._child, None
        if self._stream is not None:
            self._stream.close()
            self._stream = None
        self._request = None
        if child is not None and child.poll() is None:
            self._retiring = child
            try:
                child.terminate()
            except (OSError, subprocess.SubprocessError):
                pass
            self._wake.set()

    def _reap_ended(self):
        """Wait only on the sound worker, before letting a replacement use the speaker."""
        with self._lock:
            child = self._retiring
        if child is None:
            return True
        wait = getattr(child, "wait", None)
        if wait is not None:
            try:
                try:
                    wait(timeout=END_TIMEOUT)
                except subprocess.TimeoutExpired:
                    child.kill()
                    wait(timeout=END_TIMEOUT)
            except (OSError, subprocess.SubprocessError):
                if child.poll() is None:
                    return False
        with self._lock:
            if self._retiring is child:
                self._retiring = None
        return True

    def _run(self):
        try:
            while not self._stopping:
                with self._lock:
                    active = self.queue.pending or self._child is not None or self._retiring is not None
                interval = 0.01 if self._stream is not None else 0.05
                self._wake.wait(interval if active else None)
                self._wake.clear()
                try:
                    self.step()
                except Exception:
                    from quartermaster.system import faults
                    faults.note("Alert tone")
        finally:
            self._reap_ended()
            with self._lock:
                if self._thread is threading.current_thread():
                    self._thread = None

    def _backoff(self, now):
        self.retry_at = now + RETRY_SECONDS[min(self.failures, len(RETRY_SECONDS) - 1)]
        self.failures += 1

    def _retry(self, request, now):
        """Keep the original deadline and never replace a newer tone of the same kind."""
        if request is None:
            return
        kind, priority, sound, at, each = request
        if now - at > (EACH_EXPIRE_SECONDS if each else EXPIRE_SECONDS):
            self.queue.expired += 1
            return
        held = self.queue.pending.get(kind)
        if held is None:
            self.queue.pending[kind] = (priority, at, sound, 1, each)
        elif each and held[2] == sound and held[4]:
            if held[3] >= EACH_MAX:
                self.queue.coalesced += 1
            self.queue.pending[kind] = (max(priority, held[0]), min(at, held[1]), sound,
                                        min(EACH_MAX, held[3] + 1), True)
        else:
            self.queue.coalesced += 1

    def step(self):
        """Start the next tone when the speaker is free. Returns the kind started, if any."""
        reuse = None
        with self._lock:
            now = self.clock()
            if self._stopping:
                return None
            child = self._child
            running = child is not None and child.poll() is None
            if running and (now - self._child_at >= PLAY_TIMEOUT or (self._stream and self._stream.broken)):
                if self._stream is not None:
                    self._use_stream = False
                    self._retry(self._request, now)
                self._end_child()
                child, running = None, False
            if child is not None and not running:
                self._child = None
                stream, self._stream = self._stream, None
                request, self._request = self._request, None
                if stream is not None and (child.poll() or stream.broken or not stream.closed):
                    # A player without raw support can still play the cached WAV. Retry the current
                    # request through the original file path without replaying completed clips.
                    stream.close()
                    self._use_stream = False
                    self._retry(request, now)
                elif child.poll():
                    if self._child_boosted and now - self._child_at < EARLY_SECONDS:
                        # pw-play could not play: the same tone plays again at once with aplay, and so do the next
                        # ones until PipeWire is tried again. A tone is never lost to it.
                        self._pipewire, self._pipewire_off = False, now
                    else:
                        self._backoff(now)
                    self._retry(request, now)
                else:
                    self.failures = 0
            best = self.queue.best(now)
            if running and self._stream and (best is None or best <= PREVIEW):
                preview = self.queue.pending.get("preview")
                switch = preview is not None and now - preview[1] >= PREVIEW_SETTLE
                if not self._stream.feed(replace=switch):
                    return None
                if best is None or self.failed or now < self.retry_at:
                    self._stream.finish()
                    return None
                reuse = self._stream
            elif running:
                if best is None or self.failed or now < self.retry_at or best < PREVIEW or best < self._child_priority:
                    return None
                self._end_child()
            reap = self._retiring is not None
        if reap and not self._reap_ended():
            return None
        with self._lock:
            now = self.clock()
            if self._stopping or self.failed or now < self.retry_at or self.queue.best(now) is None:
                return None
            best = self.queue.next_kind()
            _, at, sound, _, each = self.queue.pending[best]
            if reuse is not None:
                if reuse is not self._stream:
                    return None
                if sound[0] in DEVICE_TONES:
                    reuse.finish()  # Dedicated warning sounds keep their own levels.
                    return None
            kind, priority, (tone, volume) = self.queue.take(now)
            request = self._request = (kind, priority, (tone, volume), at, each)
            generation = self._generation
        route = None
        try:
            route = reuse.route if reuse is not None else self.route(alert=tone not in DEVICE_TONES)
            path = self.path(tone, volume, plain=not route)
            streaming = self._use_stream and tone not in DEVICE_TONES
            pcm = self.samples(path) if streaming else None
            file_path = self.playback_path(path) if self.cardputer and tone not in DEVICE_TONES else path
            gain = None
            if route:
                gain = route[1] if tone in DEVICE_TONES else 1.0
                argv = [route[0], "--media-role=Notification", "--volume=%.3f" % gain, str(file_path)]
            else:
                argv = [self.command, "-q", str(file_path)]
            with self._lock:
                # Preparing a custom sound or checking PipeWire can take time. Quiet and Stop still apply.
                if self._stopping or generation != self._generation:
                    return None
                if self.cardputer and kind == "preview" and "preview" in self.queue.pending:
                    self._request = None  # A newer selection arrived while preparing this sound.
                    return None
                if self.cardputer and (self.queue.best(self.clock()) or 0) > max(priority, PREVIEW):
                    self._retry(request, self.clock())
                    self._request = None
                    return None
                if self.clock() - at > (EACH_EXPIRE_SECONDS if each else EXPIRE_SECONDS):
                    self.queue.expired += 1
                    self._request = None
                    return None
                if streaming:
                    if reuse is None:
                        try:
                            raw = tone_stream.command(argv[0], gain, RATE)
                            self._stream = tone_stream.Stream(self.popen, raw, RATE, route, self.clock())
                        except (OSError, ValueError, ImportError, AttributeError, subprocess.SubprocessError):
                            self._use_stream = False
                    if self._stream is not None:
                        self._stream.begin(pcm, first=reuse is None, preview=kind == "preview")
                        self._stream.feed()
                if self._stream is not None:
                    child = self._stream.child
                else:
                    child = self.popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
                self._child, self._child_priority, self._child_boosted = child, priority, bool(route)
                self._child_at, self._child_job = self.clock(), (kind, priority, (tone, volume))
                self.played += 1
        except (ValueError, wave.Error, EOFError):
            with self._lock:
                if self._request is request:
                    self._request = None
            return None
        except OSError as error:
            with self._lock:
                if generation != self._generation or self._stopping:
                    return None
                self._request = None
                if route and error.errno in (errno.ENOENT, errno.ENOEXEC, errno.EACCES):
                    self._pipewire, self._pipewire_off = False, self.clock()
                    self._backoff(self.clock())
                    self._retry(request, self.clock())
                elif error.errno in (errno.EAGAIN, errno.ENOMEM, errno.EMFILE, errno.ENFILE, errno.ENOSPC, errno.EDQUOT):
                    self._backoff(self.clock())
                    self._retry(request, self.clock())
                else:
                    self.failed = True
            return None
        return kind

    def route(self, *, alert=False):
        """Return the backend and stream gain, or None for aplay.

        Ordinary alerts use unity gain without a speaker query. Dedicated warning gain is
        refreshed at most every GAIN_SECONDS, away from scanning and screen threads."""
        if not self._pipewire and self._pipewire_off is not None and \
                self.clock() - self._pipewire_off >= PIPEWIRE_AGAIN_SECONDS:
            self._pipewire, self._route_at = True, None
        if not self._pipewire or not self.cardputer:
            # Only the CardputerZero's speaker volume is in software. Elsewhere the slider may be the sound card's
            # own, and a louder stream would clip: aplay plays at the slider there, as it always did.
            return None
        if alert and self.gain is None:
            # Ordinary alerts never need a volume probe. In particular, a slow wpctl must
            # not hold up the first alert or a burst that starts after the previous one.
            command = shutil.which("pw-play")
            return (command, 1.0) if command else None
        now = self.clock()
        if self._route_at is None or now - self._route_at >= GAIN_SECONDS:
            self._route, self._route_at = (self.gain or speaker_gain)(), now
        return self._route

    def samples(self, path):
        """Keep prepared PCM in bounded memory so a burst does not reread the SD card."""
        with self._pcm_lock:
            if path in self._pcm_cache:
                return self._pcm_cache[path]
        pcm = tone_stream.samples(path, RATE)
        with self._pcm_lock:
            if path not in self._pcm_cache and len(pcm) <= PCM_CACHE_BYTES:
                while self._pcm_cache and self._pcm_bytes + len(pcm) > PCM_CACHE_BYTES:
                    oldest = next(iter(self._pcm_cache))
                    self._pcm_bytes -= len(self._pcm_cache.pop(oldest))
                self._pcm_cache[path] = pcm
                self._pcm_bytes += len(pcm)
        return pcm

    def playback_path(self, path):
        """A fresh file player needs the same startup guard as a fresh raw stream."""
        guarded = path.parent / ("start-%d" % round(tone_stream.LEAD_SECONDS * 1000)) / path.name
        if not guarded.exists():
            pcm = self.samples(path)
            data = io.BytesIO()
            with wave.open(data, "wb") as out:
                out.setnchannels(1)
                out.setsampwidth(2)
                out.setframerate(RATE)
                out.writeframes(tone_stream.startup_silence(RATE) + pcm)
            guarded.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            tmp = guarded.with_name("." + guarded.name + ".%d" % threading.get_ident())
            tmp.write_bytes(data.getvalue())
            os.replace(tmp, guarded)
        return guarded

    def path(self, tone, volume, plain=False):
        directory = self.directory or Path(os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir()) / (
            "quartermaster-tones-%d-v5" % os.getuid())       # a new name whenever a tone changes
        if self.cardputer:
            directory = directory / "cardputer-v6"
            if tone not in DEVICE_TONES:
                plain = False  # Both backends play the same ordinary-alert samples.
        # Off the CardputerZero aplay always plays, so its tones are the plain ones under their own names.
        stem = tone
        mine = my_path(tone)
        if mine is not None:
            # Named after the file as it is now, so a sound replaced under the same name plays new.
            stat = mine.stat()
            stem = "my-" + hashlib.sha256(("%s|%d|%d" % (tone, stat.st_mtime_ns, stat.st_size)).encode()).hexdigest()[:16]
        path = directory / ("%s-%s%s.wav" % (stem, volume, "-plain" if plain and self.cardputer else ""))
        if not path.exists():
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            tmp = path.with_name("." + path.name + ".%d" % threading.get_ident())
            tmp.write_bytes(wav_bytes(tone, volume, cardputer=self.cardputer, plain=plain))
            os.replace(tmp, path)
        return path
