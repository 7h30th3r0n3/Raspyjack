"""Alert tones: a small library of synthesized sounds, played one at a time with aplay off every scan thread.

The tone queue rules come from Dragon Detector (MIT, Valleytech Custom Solutions).
"""

import importlib.util
import io
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
import wave

RATE = 22050
VOLUMES = {"high": 0.7, "medium": 0.4, "low": 0.2}
REPEAT_SECONDS, EXPIRE_SECONDS = 4.0, 10.0
PREEMPT, PREVIEW = 95, 1000
RETRY_SECONDS = (2.0, 10.0, 60.0)


def _seg(f0, f1, ms, kind="sine", level=1.0, curve="lin"):
    return (f0, f1, ms, kind, level, curve)


def _rest(ms):
    return (0, 0, ms, "sine", 0.0, "lin")


C5 = 523.25


TONES = {
    "siren": ("Siren", [_seg(620, 1480, 600, "tri", 1.0, "exp"), _seg(1480, 620, 600, "tri", 1.0, "exp")]),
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
}
TONES["silent"] = ("Silent", [])
TONES["beep"] = ("Recon beep", [_seg(1760, 1760, 90, level=0.4), _rest(40), _seg(2349, 2349, 120, level=0.4)])
ORDER = ("siren", "yelp", "chirp", "caw", "shutter", "ping", "blip", "scream", "hilo", "sonar", "laser", "owl",
         "horn", "whistle", "oolala", "powerup", "arcade", "silent")
VOWEL = ((820, 120, 1.0), (1220, 140, 0.85), (2650, 200, 0.5), (3500, 260, 0.3))
# Mouth shapes of a singing voice: (center Hz, width Hz, gain) of its first four formants.
VOICE = {"oo": ((380, 160, 1.0), (950, 200, 0.7), (2700, 300, 0.4), (3600, 400, 0.2)),
         "l": ((380, 160, 0.9), (1300, 200, 0.45), (2900, 300, 0.3), (3700, 400, 0.15)),
         "a": ((850, 180, 1.0), (1220, 200, 0.8), (2810, 300, 0.4), (3700, 400, 0.2))}


def name(tone):
    return TONES.get(tone, ("?",))[0]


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


def render(tone, volume="high"):
    """The tone as signed 16-bit samples at RATE."""
    import numpy as np
    peak = 32767 * VOLUMES.get(volume, VOLUMES["high"])
    noise = np.random.default_rng(7)
    out, phase = [], 0.0
    for f0, f1, ms, kind, level, curve in TONES[tone][1]:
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
            elif kind == "chip":
                wave_ = _clean_square(angle, freq)
            elif kind == "voice":
                wave_ = _sing(curve, angle, freq, n, noise)
            elif kind == "glass":
                wave_ = (np.sin(angle) + 0.35 * np.sin(2.76 * angle)) / 1.35 * np.exp(-5 * t)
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
        out.append(wave_ * envelope * level)
    samples = np.concatenate(out) if out else np.zeros(0)
    return np.clip(samples * peak, -32767, 32767).astype("<i2")


def wav_bytes(tone, volume="high"):
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(RATE)
        out.writeframes(render(tone, volume).tobytes())
    return buffer.getvalue()


def find_player():
    if importlib.util.find_spec("numpy") is None:
        return None
    return shutil.which("aplay")


class ToneQueue:
    """One waiting request per kind. A kind that played under four seconds ago is not asked again, a request
    left waiting ten seconds lapses, and the most important waiting kind plays first."""

    def __init__(self):
        self.pending, self.last = {}, {}

    def request(self, kind, sound, priority, now, force=False):
        if not force and now - self.last.get(kind, -REPEAT_SECONDS) < REPEAT_SECONDS:
            return False
        held = self.pending.get(kind)
        self.pending[kind] = (priority, held[1] if held else now, sound)
        return True

    def best(self, now):
        for kind in [k for k, (_, at, _) in self.pending.items() if now - at > EXPIRE_SECONDS]:
            del self.pending[kind]
        return max((item[0] for item in self.pending.values()), default=None)

    def take(self, now):
        if self.best(now) is None:
            return None
        kind = max(self.pending, key=lambda k: self.pending[k][0])
        priority, _, sound = self.pending.pop(kind)
        self.last[kind] = now
        return kind, priority, sound


class Player:
    """Plays tones with aplay on a thread of its own, one at a time. Asking never waits for anything."""

    def __init__(self, directory=None, popen=subprocess.Popen, clock=time.monotonic):
        self.command = find_player()
        self.directory = Path(directory) if directory else None
        self.popen, self.clock = popen, clock
        self.queue = ToneQueue()
        self.failed = False
        self.played = 0
        self.failures, self.retry_at = 0, 0.0
        self._child, self._child_priority = None, 0
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._thread = None
        self._stopping = False

    def available(self):
        return bool(self.command) and not self.failed

    @property
    def unheard(self):
        """Every try of the last tones failed: aplay is there, but the sound device is missing or busy."""
        return self.failures >= len(RETRY_SECONDS)

    def play(self, tone, volume="high", kind=None, priority=50, preview=False):
        if tone not in TONES or tone == "silent" or not self.available():
            return False
        with self._lock:
            if preview:
                self.queue.pending.pop("preview", None)
            accepted = self.queue.request("preview" if preview else (kind or tone), (tone, volume),
                                          PREVIEW if preview else priority, self.clock(), force=preview)
            if accepted and self._thread is None:
                self._stopping = False
                self._thread = threading.Thread(target=self._run, daemon=True, name="tones")
                self._thread.start()
        if accepted:
            self._wake.set()
        return accepted

    def stop(self):
        self._stopping = True
        self._wake.set()
        thread, self._thread = self._thread, None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2)
        self._end_child()

    def hush(self):
        """Drop the tones waiting and cut off the one playing."""
        with self._lock:
            self.queue.pending.clear()
            self._end_child()

    def _end_child(self):
        child, self._child = self._child, None
        if child is not None and child.poll() is None:
            try:
                child.terminate()
            except OSError:
                pass

    def _run(self):
        while not self._stopping:
            self._wake.wait(0.05 if self.queue.pending else None)
            self._wake.clear()
            try:
                self.step()
            except Exception:
                from quartermaster.system import faults
                faults.note("Alert tone")

    def step(self):
        """Start the next tone when the speaker is free. Returns the kind started, if any."""
        with self._lock:
            now = self.clock()
            child = self._child
            running = child is not None and child.poll() is None
            if child is not None and not running:
                self._child = None
                if child.poll():
                    self.retry_at = now + RETRY_SECONDS[min(self.failures, len(RETRY_SECONDS) - 1)]
                    self.failures += 1
                else:
                    self.failures = 0
            best = self.queue.best(now)
            if best is None or self.failed or now < self.retry_at:
                return None
            if running:
                if best < PREEMPT or best <= self._child_priority and best < PREVIEW:
                    return None
                self._end_child()
            kind, priority, (tone, volume) = self.queue.take(now)
        try:
            path = self.path(tone, volume)
            child = self.popen([self.command, "-q", str(path)], stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, start_new_session=True)
        except OSError:
            self.failed = True
            return None
        with self._lock:
            self._child, self._child_priority = child, priority
            self.played += 1
        return kind

    def path(self, tone, volume):
        directory = self.directory or Path(os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir()) / (
            "quartermaster-tones-%d" % os.getuid())
        path = directory / ("%s-%s.wav" % (tone, volume))
        if not path.exists():
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            tmp = path.with_name("." + path.name + ".%d" % threading.get_ident())
            tmp.write_bytes(wav_bytes(tone, volume))
            os.replace(tmp, path)
        return path
