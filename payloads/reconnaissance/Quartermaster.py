#!/usr/bin/env python3
"""Launch the full Quartermaster UI with the device owner's identity and display."""

import json
import os
from pathlib import Path
import pwd
import subprocess


CARDPUTER = "/usr/share/APPLaunch/bin/quartermaster"
DIY = "/usr/bin/quartermaster"
HATS = {"ST7735_128": "st7735-128", "ST7789_240": "st7789-240"}
INSTALLER = Path(__file__).resolve().parents[2] / "scripts/install_quartermaster.sh"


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


def install(target, log_path):
    with open(log_path, "ab") as log:
        result = subprocess.run(["/bin/bash", str(INSTALLER), "--target", target],
                                stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
    if result.returncode:
        raise LaunchError("Setup failed.\nSee payload.log")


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
    # RaspyJack supplies the display and releases its hardware before launch.
    # This entry also works from a console when the application is installed.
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
