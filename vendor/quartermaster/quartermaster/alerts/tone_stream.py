"""A bounded, nonblocking raw audio pipe for consecutive CardputerZero alert sounds."""

import os
import select
import struct
import subprocess
import wave


# Preview changes keep a small backlog. Ordinary alerts have enough PCM queued to
# survive a short scheduling stall while scans and storage are busy.
AHEAD_BYTES = 4096
ALERT_AHEAD_SECONDS = 0.250
# The CardputerZero amplifier can lose the opening of a newly opened stream.
# Give it one bounded startup guard; later tones on the same stream have no gap.
LEAD_SECONDS = 0.100


def startup_silence(rate):
    return bytes(int(rate * LEAD_SECONDS) * 2)


def queued_bytes(fd):
    import fcntl
    import termios
    return struct.unpack("I", fcntl.ioctl(fd, termios.FIONREAD, bytes(4)))[0]


def samples(path, rate):
    """Read only a cached mono tone produced by the renderer."""
    with wave.open(str(path), "rb") as wav:
        if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) != (1, 2, rate):
            raise ValueError("Unexpected tone format")
        return wav.readframes(wav.getnframes())


def command(player, gain, rate):
    if gain is None:
        return [player, "-q", "-t", "raw", "-f", "S16_LE", "-r", str(rate), "-c", "1", "-B", "100000"]
    return [player, "--raw", "--media-role=Notification", "--volume=%.3f" % gain,
            "--rate=%d" % rate, "--channels=1", "--format=s16", "--latency=80ms", "-"]


class Stream:
    """The audio worker is the only writer. A caller may stop the player between writes."""

    def __init__(self, popen, argv, rate, route, opened):
        import fcntl
        self.route, self.opened = route, opened
        self.rate = rate
        self.alert_ahead = max(AHEAD_BYTES, int(rate * ALERT_AHEAD_SECONDS) * 2)
        self.ahead_bytes = self.alert_ahead
        self.fading = False
        self.draining = False
        self.closed = False
        self.broken = False
        # Linux cannot always refill a partially consumed pipe page. Keep a spare page
        # available beyond the largest backlog, while previews still queue only 93 ms.
        # Configure both ends before spawning. A failed setup must not leave a second player behind.
        read_fd, self.fd = os.pipe()
        try:
            try:
                page = os.sysconf("SC_PAGESIZE")
                wanted = ((self.alert_ahead + page - 1) // page + 1) * page
                try:
                    capacity = fcntl.fcntl(self.fd, fcntl.F_SETPIPE_SZ, wanted)
                except OSError:
                    capacity = fcntl.fcntl(self.fd, fcntl.F_GETPIPE_SZ)
                if capacity < 2 * page:
                    raise OSError("Audio pipe has no refill headroom")
                self.alert_ahead = min(self.alert_ahead, capacity - page)
                queued_bytes(self.fd)
                os.set_blocking(self.fd, False)
                self.errors = select.poll()
                self.errors.register(self.fd, select.POLLERR)
                self.child = popen(argv, stdin=read_fd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   start_new_session=True)
            finally:
                os.close(read_fd)
        except BaseException:
            self.close()
            raise
        self.remaining = memoryview(b"")

    def begin(self, pcm, first=False, preview=False):
        # Give the audio server a short silent lead-in only when opening a new stream.
        if first:
            pcm = startup_silence(self.rate) + pcm
        self.remaining = memoryview(pcm)
        self.fading = False
        self.ahead_bytes = min(AHEAD_BYTES, self.alert_ahead) if preview else self.alert_ahead

    def feed(self, replace=False):
        """Return True once this clip has been written. Fade the unplayed part on a preview change."""
        if self.closed:
            return False
        if replace and not self.draining and not self.fading and self.remaining:
            import numpy as np
            n = min(len(self.remaining) // 2, int(self.rate * 0.012))
            tail = np.frombuffer(self.remaining, dtype="<i2", count=n)
            self.remaining = memoryview((tail * np.linspace(1, 0, n)).astype("<i2").tobytes())
            self.fading = True
        if self.remaining:
            try:
                room = self.ahead_bytes - queued_bytes(self.fd)
                if room <= 0:
                    # A living child can close its input while a full pipe still reports unread data.
                    if self.errors.poll(0):
                        raise BrokenPipeError
                    return False
                n = os.write(self.fd, self.remaining[:room])
            except BlockingIOError:
                return False
            except OSError:
                self.broken = True
                self.close()
                return False
            self.remaining = self.remaining[n:]
        if self.draining and not self.remaining:
            self.close()
            return False
        return not self.remaining

    def finish(self):
        """Pad only the final PipeWire buffer. Closing at the last note can truncate its fade."""
        if self.route is None:
            self.close()
        else:
            self.draining = True
            self.remaining = memoryview(bytes(int(self.rate * 0.080) * 2))
            self.feed()

    def close(self):
        if not self.closed:
            self.closed = True
            try:
                os.close(self.fd)
            except OSError:
                pass
