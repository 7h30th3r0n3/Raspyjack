#!/usr/bin/env python3
"""Launch the full Quartermaster UI with the device owner's identity and display."""

import json
import os
from pathlib import Path
import pwd
import select
import socket
import subprocess
import time


CARDPUTER = "/usr/share/APPLaunch/bin/quartermaster"
DIY = "/usr/bin/quartermaster"
HATS = {"ST7735_128": "st7735-128", "ST7789_240": "st7789-240"}
HAT_LINK = Path("/usr/lib/quartermaster/app/quartermaster/ui/hat_link.py")
HAT_KEYS = ("KEY_UP_PIN", "KEY_DOWN_PIN", "KEY_LEFT_PIN", "KEY_RIGHT_PIN",
            "KEY_PRESS_PIN", "KEY1_PIN", "KEY2_PIN", "KEY3_PIN")
HAT_CODES = (0, 1, 2, 3, 4, 4, 5, 7)
HOME, ACTIONS = 7, 6
ACTION_HOLD = 0.6
INSTALLER = Path(__file__).resolve().parents[2] / "scripts/install_quartermaster.sh"
INSTALL_RECEIPT = Path("/var/lib/raspyjack/quartermaster-install/pending.json")


class LaunchError(Exception):
    """A short message for the on-device dialog."""


class SetupNeeded(LaunchError):
    def __init__(self, target):
        self.target = target
        super().__init__("Quartermaster needs setup")


def login_user():
    name = os.environ.get("RJ_QUARTERMASTER_USER") or os.environ.get("SUDO_USER")
    users = [user for user in pwd.getpwall() if 1000 <= user.pw_uid < 60000
             and Path(user.pw_shell).name not in ("nologin", "false")]
    if name:
        users = [user for user in users if user.pw_name == name]
    if len(users) != 1:
        raise LaunchError("Set the login user\nin the service.\nSee Quartermaster docs.")
    return users[0]


def already_running(proc=Path("/proc")):
    # Both official launchers exec python3 -m quartermaster. This also catches a manual launch.
    for path in proc.glob("[0-9]*/cmdline"):
        try:
            args = path.read_bytes().split(b"\0")
        except OSError:
            continue
        if any(pair == (b"-m", b"quartermaster") for pair in zip(args, args[1:])) and b"--probe" not in args:
            return True
    return False


def prepare(display, framebuffer):
    if display == "CARDPUTER_320":
        command = [CARDPUTER]
        target = "cardputer"
    elif display in HATS:
        command = [DIY, "--display", HATS[display]]
        target = "pi"
    else:
        raise LaunchError("Unsupported display")
    if already_running():
        raise LaunchError("Quartermaster is\nalready running.")
    user = login_user()
    if not os.access(command[0], os.X_OK):
        raise SetupNeeded(target)
    check_install_handoff()
    env = {"HOME": user.pw_dir, "USER": user.pw_name, "LOGNAME": user.pw_name,
           "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}
    if display == "CARDPUTER_320" and framebuffer:
        env["APPLAUNCH_LINUX_FBDEV_DEVICE"] = framebuffer
    runtime = Path("/run/user") / str(user.pw_uid)
    if runtime.is_dir() and runtime.stat().st_uid == user.pw_uid:
        env["XDG_RUNTIME_DIR"] = str(runtime)
        if (runtime / "bus").is_socket():
            env["DBUS_SESSION_BUS_ADDRESS"] = "unix:path=" + str(runtime / "bus")
    return command, {"user": user.pw_uid, "group": user.pw_gid,
                     "extra_groups": os.getgrouplist(user.pw_name, user.pw_gid),
                     "env": env, "cwd": user.pw_dir, "stdin": subprocess.DEVNULL}


def check_hat(options):
    """Check the installed Pi bridge as its user before touching the working HAT."""
    try:
        package = subprocess.run(
            ["/usr/bin/dpkg-query", "-W", "-f=${Package}\t${db:Status-Status}", "quartermaster-pi"],
            capture_output=True, text=True, timeout=5)
        if package.returncode or package.stdout.split() != ["quartermaster-pi", "installed"]:
            raise LaunchError("Pi package missing.\nInstall Quartermaster.")
        if not HAT_LINK.is_file():
            raise LaunchError("Pi display link missing.\nReinstall Pi package.")
        # Import only the display bridge. It opens no GPIO, SPI, keyboard or socket
        # until constructed. The isolated interpreter ignores user Python paths.
        probe = (
            "import pathlib, sys; "
            f"sys.path.insert(0, {str(HAT_LINK.parents[2])!r}); "
            "from quartermaster.ui import hat_link; "
            f"assert pathlib.Path(hat_link.__file__).resolve() == pathlib.Path({str(HAT_LINK)!r}).resolve(); "
            "assert all(callable(getattr(hat_link.HatLink, name, None)) for name in ('show', 'poll', 'close'))"
        )
        result = subprocess.run(["/usr/bin/python3", "-I", "-c", probe], **options,
                                capture_output=True, text=True, timeout=20)
    except subprocess.TimeoutExpired as exc:
        raise LaunchError("Pi display check timed out.\nSee system journal.") from exc
    if result.returncode:
        print("[Quartermaster HAT] " + result.stderr[-4096:].strip(), flush=True)
        raise LaunchError("Pi display link failed.\nReinstall Pi package.")


class HatKeys:
    """Use RaspyJack's live mapping, including any display flip. Ignore held launch keys."""

    def __init__(self, pins, read):
        self.pins = [pins[name] for name in HAT_KEYS]
        self.read = read
        self.down = [not read(pin) for pin in self.pins]
        self.changed = [0.0] * len(self.pins)
        self.repeat = [float("inf")] * len(self.pins)
        self.home_at = None

    def poll(self, now):
        result = bytearray()
        for i, pin in enumerate(self.pins):
            down = not self.read(pin)
            if down != self.down[i]:
                if now - self.changed[i] < 0.04:
                    continue
                self.down[i], self.changed[i] = down, now
                if HAT_CODES[i] == HOME:
                    if down:
                        self.home_at = now
                    elif self.home_at is not None:
                        result.append(ACTIONS if now - self.home_at >= ACTION_HOLD else HOME)
                        self.home_at = None
                elif down:
                    result.append(HAT_CODES[i])
                    self.repeat[i] = now + 0.4
            elif down and HAT_CODES[i] == HOME and self.home_at is not None and now - self.home_at >= ACTION_HOLD:
                result.append(ACTIONS)
                self.home_at = None
            elif down and i < 4 and now >= self.repeat[i]:
                result.append(0x80 | HAT_CODES[i])
                self.repeat[i] = now + 0.4
        return result


def _frames(link, panel, keys, startup=45):
    from PIL import Image

    side = {"ST7735_128": 128, "ST7789_240": 240}[panel.display_type]
    # The unprivileged child supplies pixels only. No paths, sizes or commands.
    frame = bytearray(side * side * 3)
    view = memoryview(frame)
    offset = 0
    deadline = time.monotonic() + startup
    link.settimeout(1)
    while True:
        now = time.monotonic()
        if deadline is not None and now >= deadline:
            raise LaunchError("No display frame.\nCheck app version.")
        buttons = keys.poll(now)
        if deadline is not None and 5 in buttons:
            raise LaunchError("Start cancelled.")
        if buttons and deadline is None:
            try:
                link.sendall(buttons)
            except (BrokenPipeError, ConnectionResetError):
                return
        if not select.select([link], [], [], 0.015)[0]:
            continue
        count = link.recv_into(view[offset:])
        if not count:
            if offset or deadline is not None:
                raise LaunchError("No complete frame.\nCheck the journal.")
            return
        offset += count
        if offset == len(frame):
            panel.LCD_ShowImage(Image.frombytes("RGB", (side, side), bytes(frame)), 0, 0, mirror=False)
            offset, deadline = 0, None


def run_hat(command, options, panel, pins, read, *, startup=45):
    """Keep the already working HAT with RaspyJack until the Pi app exits."""
    keys = HatKeys(pins, read)
    parent, child = socket.socketpair()
    with parent, child:
        env = dict(options["env"], QUARTERMASTER_HAT_FD=str(child.fileno()))
        with subprocess.Popen(command, **dict(options, env=env, pass_fds=(child.fileno(),))) as process:
            child.close()
            try:
                _frames(parent, panel, keys, startup=startup)
                return process.wait(timeout=15)
            except BaseException:
                parent.close()
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=8)
                    except subprocess.TimeoutExpired:
                        process.kill()
                raise


def setup_result(code):
    if code == 73:
        raise LaunchError("Quartermaster is active.\nSave and quit it.\nThen retry setup.")
    if code == 75:
        raise LaunchError("Update installed.\nWaiting for radio cleanup.\nSee payload.log.")
    if code == 74:
        raise LaunchError("Setup check failed.\nKeep Quartermaster closed.\nRun setup --repair.")
    if code:
        raise LaunchError("Setup failed.\nSee payload.log")


def check_install_handoff():
    try:
        INSTALL_RECEIPT.lstat()
    except FileNotFoundError:
        return
    except OSError as error:
        raise LaunchError("Cannot check update.\nKeep Quartermaster closed.\nSee setup guide.") from error
    try:
        result = subprocess.run(["/usr/bin/python3", "-I", str(INSTALLER.with_name("quartermaster_install_guard.py")),
                                 "check"], stdin=subprocess.DEVNULL, capture_output=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise LaunchError("Cannot check update.\nKeep Quartermaster closed.\nSee setup guide.") from error
    setup_result(result.returncode)


def install(target, log_path):
    with open(log_path, "ab") as log:
        result = subprocess.run(["/bin/bash", str(INSTALLER), "--target", target],
                                stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
    setup_result(result.returncode)


def upgrade_target(command):
    target, package = ("cardputer", "quartermaster") if command[0] == CARDPUTER else ("pi", "quartermaster-pi")
    result = subprocess.run(["/usr/bin/dpkg-query", "-W", "-f=${db:Status-Status}\t${Version}", package],
                            capture_output=True, text=True)
    fields = result.stdout.split()
    if result.returncode or len(fields) != 2 or fields[0] != "installed":
        return None
    manifest = INSTALLER.parents[1] / "vendor/quartermaster/app-builder.json"
    try:
        bundled = json.loads(manifest.read_text(encoding="utf-8"))["version"]
    except (OSError, ValueError, KeyError):
        return None
    comparison = subprocess.run(["/usr/bin/dpkg", "--compare-versions", fields[1], "lt", bundled])
    return target if comparison.returncode == 0 else None


if __name__ == "__main__":
    # A standalone console launch owns its display directly. RaspyJack's menu
    # uses run_hat() for Waveshare and releases only the Cardputer framebuffer.
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--display", choices=[*HATS, "CARDPUTER_320"], required=True)
    parser.add_argument("--framebuffer")
    args = parser.parse_args()
    try:
        command, options = prepare(args.display, args.framebuffer)
    except LaunchError as error:
        parser.exit(1, f"{error}\n")
    if os.geteuid() != 0:
        if os.geteuid() != options["user"]:
            parser.exit(1, "Run as the configured Quartermaster user.\n")
        for option in ("user", "group", "extra_groups"):
            options.pop(option)
    raise SystemExit(subprocess.run(command, **options).returncode)
