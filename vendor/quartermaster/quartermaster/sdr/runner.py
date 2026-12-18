"""The one program at a time that may read an RTL-SDR stick outside a wardrive. A stick has one reader: two programs
on it and both fail. So every tool that opens the stick is started here, one after the other, by one thread that lives
as long as the app does. A tool is asked to stop the polite way and given time to let go, because a stick whose reader
was killed can stay stuck until it is unplugged; and after a tool ended the stick rests for a moment before the next
one opens it, while the kernel's own driver takes it back.

Nothing here is used during a wardrive: the wardrive's own aircraft receiver has the stick then, and comes first."""

import os
import shutil
import signal
import subprocess
import threading
import time
from pathlib import Path

from quartermaster.aircraft import adsb
from quartermaster.system import faults

WAITING, RUNNING, DONE, STOPPED, FAILED = "waiting", "running", "done", "stopped", "failed"
BUSY = "busy"
# After a tool let go of the stick, this long before the stick counts as free again.
REST_SECONDS = 0.5
TICK_SECONDS = 0.5
STOP_WAIT = 3.0
# A tool that prints more than this is flooding: it is stopped, and what it said so far is what counts.
MAX_OUTPUT = 256 * 1024
TAIL = 64 * 1024


def launch(*args, **more):
    """Start a program. On its own line so that tests can make sure none is ever started."""
    return subprocess.Popen(*args, **more)


def find(name):
    """Where a program is installed, or None."""
    return shutil.which(name)


def run_dir():
    """Where a tool's output is kept while it runs: beside the aircraft receiver's own folder, in memory."""
    shared = adsb.run_dir()
    return shared.with_name(shared.name.replace("adsb", "stick"))


def gentle(which=None, tools=("setpriv", "nice", "ionice", "stdbuf")):
    """The programs a tool is started through, each only where it is installed. setpriv ends the tool when
    Quartermaster dies, however it dies. nice and ionice put it behind everything else the device does. stdbuf makes
    it hand over each line as it prints it instead of keeping them back. `tools` names the ones that suit the tool:
    one that prints sound instead of lines must not be made to hand it over line by line."""
    which = which or find
    prefix = []
    for tool, args in (("setpriv", ["--pdeathsig", "TERM"]), ("nice", ["-n", "15"]), ("ionice", ["-c", "3"]),
                       ("stdbuf", ["-oL"])):
        found = which(tool) if tool in tools else None
        if found:
            prefix += [found] + args
    return prefix


class Job:
    """One run of one program on the stick. state goes from waiting to running to done, stopped or failed; out is
    what the program printed and said what it wrote beside it, both kept fresh while it runs."""

    def __init__(self, name, argv, seconds=None, on_end=None, cancel=None):
        self.name, self.argv, self.seconds, self.on_end = name, list(argv), seconds, on_end
        # cancel() is asked twice a second, on the tool's thread: true ends the tool, for a scan that started.
        self.cancel = cancel
        self.state, self.out, self.said, self.error = WAITING, "", "", ""
        self.started = self.ended = None
        self.flooded = False
        self._stop = threading.Event()

    @property
    def over(self):
        return self.state in (DONE, STOPPED, FAILED)

    def ran(self, now):
        """How many seconds it has read the stick."""
        if self.started is None:
            return 0.0
        return max(0.0, (self.ended if self.ended is not None else now) - self.started)


class Stream(Job):
    """A tool that runs until it is stopped and is read while it runs, such as a radio whose sound is played.
    body(hold) runs on the tool's thread and starts its programs through the hold. It returns "" or why it ended in
    words. A body never waits longer than a moment at a time: while it waits, nothing that asked for the stick gets
    it, and a wardrive that wants to start is kept waiting."""

    def __init__(self, name, body, on_end=None, cancel=None):
        super().__init__(name, [], None, on_end, cancel)
        self.body = body


class Hold:
    """What a Stream's body is handed: how to start its programs, how to let go of them, and when to stop."""

    def __init__(self, broker, job, folder):
        self.broker, self.job, self.folder = broker, job, folder
        self.clock, self.rest, self.tick = broker.clock, broker.rest, broker.tick
        self.opened = False
        self.killed = False
        self._procs = []
        self._asked, self._cancelled = None, False

    def find(self, name):
        return self.broker.find(name)

    def stopping(self):
        """True once the body must end: it was asked to stop, the app closes, or a scan started."""
        if self.job._stop.is_set() or self.broker._closed:
            return True
        if self.job.cancel is not None and not self._cancelled:
            now = self.clock()
            if self._asked is None or now - self._asked >= 0.1:
                self._asked = now
                self._cancelled = bool(self.job.cancel())
        return self._cancelled

    def wait(self, seconds):
        """Wait, but no longer than until the body is asked to stop. True when it must end."""
        self.job._stop.wait(seconds)
        return self.stopping()

    def pause(self, seconds):
        """A short wait that a stop request does not cut short, for the moments of letting go."""
        self.broker.sleep(seconds)

    def spawn(self, argv, stick=False, **pipes):
        """Start one program. stick: it opens the stick, so it is let go the polite way and the stick rests after."""
        options = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        options.update(pipes)
        proc = (self.broker.launcher or launch)(list(argv), cwd=str(self.folder), close_fds=True,
                                                start_new_session=True, **options)
        with adsb._children_lock:
            adsb._children.add(proc)
        self._procs.append((proc, stick))
        self.opened = self.opened or stick
        return proc

    def let_go(self, proc):
        """End a program that has the stick, the polite way. Its sound is no longer read from here on, which by
        itself tells it to end. False when it never listened and had to be killed, or is still not gone after that:
        the stick may then be stuck. One that was ended before it could listen at all is gone, and so is its hold
        on the stick."""
        self._shut(getattr(proc, "stdout", None))
        self.broker._let_go(proc)
        self._forget(proc)
        code = proc.poll()
        if code is None:
            # Killed and still not gone. It stays known, so that closing the app ends it all the same, and it is
            # looked at again before the next tool starts, so that it is not kept for ever once it is gone.
            with adsb._children_lock:
                adsb._children.add(proc)
            self.broker._stuck.append(proc)
        if code is None or code == -signal.SIGKILL:
            self.killed = True
            return False
        return True

    def drop(self, proc, wait=0.3):
        """End a program that does not have the stick. It may be killed."""
        self._shut(getattr(proc, "stdin", None))
        adsb.end(proc, self.broker.kill, wait)
        self._shut(getattr(proc, "stdout", None))
        self._forget(proc)

    def end(self):
        """Whatever the body left running: the programs on the stick first, the polite way."""
        for proc, stick in sorted(self._procs, key=lambda item: not item[1]):
            try:
                (self.let_go if stick else self.drop)(proc)
            except Exception:
                faults.note("Ending a tool on the RTL-SDR stick")

    def _forget(self, proc):
        self._procs = [item for item in self._procs if item[0] is not proc]

    @staticmethod
    def _shut(pipe):
        if pipe is not None:
            try:
                pipe.close()
            except (OSError, ValueError):
                pass


class Broker:
    """Starts each tool, one at a time, and says who has the stick."""

    def __init__(self, launcher=None, which=None, clock=time.monotonic, folder=None, rest=REST_SECONDS,
                 tick=TICK_SECONDS, kill=None, wait=STOP_WAIT, sleep=time.sleep):
        self.launcher, self.which, self.clock, self.sleep = launcher, which, clock, sleep
        self.folder, self.rest, self.tick, self.kill, self.wait = folder, rest, tick, kill, wait
        self._wake = threading.Condition()
        self._next = self._job = None
        self._then = []
        self._closed = False
        self._thread = None
        self._stuck = []           # programs that were killed and were not gone yet; only the tool's thread uses it

    def find(self, name):
        """Where a tool is installed, or None."""
        return (self.which or find)(name)

    @property
    def holder(self):
        """The name of the tool that has the stick, "" when none has. A tool that just ended still has it for a
        moment: the stick is not free until it rested."""
        with self._wake:
            job = self._job or self._next
            return job.name if job is not None else ""

    def start(self, job):
        """Hand a tool the stick. "" when it will run, else why not: one is still on the stick."""
        with self._wake:
            if self._closed or self._job is not None or self._next is not None:
                return BUSY
            if self._thread is None:
                # Nothing is handed over before the thread runs: a thread that cannot start must never leave the
                # stick looking taken, which would hold up every wardrive after it.
                thread = threading.Thread(target=self._loop, daemon=True, name="stick")
                try:
                    thread.start()
                except RuntimeError:
                    return BUSY
                self._thread = thread
            self._next = job
            self._wake.notify_all()
        return ""

    def stop(self, then=None):
        """Ask the tool on the stick to stop. then() runs once the stick is free: at once when it already is, else
        on the tool's thread after the tool let go and the stick rested. True when there was a tool to stop."""
        with self._wake:
            job = self._job or self._next
            if job is not None:
                if then is not None:
                    self._then.append(then)
                job._stop.set()
        if job is None and then is not None:
            then()
        return job is not None

    def close(self, wait=None):
        """End for good, with the app. Whatever runs is stopped the polite way first."""
        with self._wake:
            self._closed = True
            job = self._job or self._next
            if job is not None:
                job._stop.set()
            self._wake.notify_all()
            thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            # As long as letting go of a tool can take, so that closing never leaves one to be killed half-way.
            thread.join(self.wait + 4.0 if wait is None else wait)

    def _loop(self):
        while True:
            with self._wake:
                while self._next is None and not self._closed:
                    self._wake.wait()
                if self._next is None:
                    return
                job, self._next = self._next, None
                self._job = job
            opened = False
            try:
                opened = self._run(job)
            except Exception:
                faults.note("A tool on the RTL-SDR stick")
                job.state, job.error = FAILED, job.error or "It could not be run"
            if job.ended is None:
                job.ended = self.clock()
            if opened and self.rest:
                self.sleep(self.rest)
            with self._wake:
                self._job = None
                waiting, self._then = self._then, []
            for call in [job.on_end] + waiting:
                if call is None:
                    continue
                try:
                    call()
                except Exception:
                    faults.note("After a tool on the RTL-SDR stick")

    def _run(self, job):
        """Run one tool to its end. True when the stick was opened, so that it must rest after."""
        if job._stop.is_set() or self._closed:
            job.state = STOPPED
            return False
        for proc in [proc for proc in self._stuck if proc.poll() is not None]:
            self._stuck.remove(proc)
            with adsb._children_lock:
                adsb._children.discard(proc)
        if isinstance(job, Stream):
            return self._stream(job)
        out = adsb._own_dir(Path(self.folder) if self.folder else run_dir())
        printed, said = out / "stick.out", out / "stick.err"
        proc = None
        try:
            with open(printed, "wb") as first, open(said, "wb") as second:
                try:
                    proc = (self.launcher or launch)(
                        gentle(self.which) + job.argv, stdin=subprocess.DEVNULL, stdout=first, stderr=second,
                        cwd=str(out), close_fds=True, start_new_session=True)
                except (OSError, subprocess.SubprocessError) as exc:
                    job.state, job.error = FAILED, getattr(exc, "strerror", None) or str(exc) or "It did not start"
                    return False
            with adsb._children_lock:
                adsb._children.add(proc)
            job.started = self.clock()
            job.state = RUNNING
            stopped = False
            while proc.poll() is None:
                self._read(job, printed, said)
                if job._stop.is_set() or self._closed or (job.cancel is not None and job.cancel()):
                    stopped = True
                    break
                if job.seconds is not None and self.clock() - job.started >= job.seconds:
                    break
                if job.flooded:
                    break
                job._stop.wait(self.tick)
            self._let_go(proc)
            job.ended = self.clock()
            self._read(job, printed, said)
            job.state = STOPPED if stopped else DONE
            return True
        finally:
            if proc is not None and proc.poll() is None:
                self._let_go(proc)
            for path in (printed, said):
                try:
                    path.unlink()
                except OSError:
                    pass

    def _stream(self, job):
        """Run a Stream's body to its end. True when it opened the stick, so that the stick must rest after."""
        hold = Hold(self, job, adsb._own_dir(Path(self.folder) if self.folder else run_dir()))
        job.started = self.clock()
        job.state = RUNNING
        try:
            job.error = job.body(hold) or ""
        except Exception:
            faults.note("A tool on the RTL-SDR stick")
            job.error = job.error or "It could not be run"
        finally:
            hold.end()
            job.ended = self.clock()
        job.state = FAILED if job.error else STOPPED
        return hold.opened

    def _let_go(self, proc):
        """Ask the tool to stop, and again for as long as it is given: a tool that is asked in the moment between
        opening the stick and reading it takes no notice the first time. Only one that never listens is killed."""
        kill, step = self.kill or os.killpg, max(self.tick, 0.05)
        for _ in range(max(1, int(self.wait / step))):
            if proc.poll() is not None:
                break
            try:
                kill(proc.pid, signal.SIGTERM)
            except OSError:
                break
            try:
                proc.wait(step)
                break
            except subprocess.TimeoutExpired:
                continue
        adsb.end(proc, self.kill, 1.0)

    @staticmethod
    def _read(job, printed, said):
        """What the tool has written so far. Only the end of a long output is kept."""
        texts = []
        for path in (printed, said):
            try:
                with open(path, "rb") as log:
                    size = log.seek(0, 2)
                    if size > MAX_OUTPUT:
                        job.flooded = True
                    log.seek(max(0, size - TAIL))
                    texts.append(log.read(TAIL).decode("utf-8", "replace"))
            except OSError:
                texts.append("")
        job.out, job.said = texts
