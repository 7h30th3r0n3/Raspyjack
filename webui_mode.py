#!/usr/bin/env python3
"""Read and validate the WebUI services mode (WEBUI_MODE key in gui_conf.json)."""

import json
import os
import subprocess
import sys

WEBUI_MODES = ("always", "with-app", "off")
DEFAULT_WEBUI_MODE = "always"
FALLBACK_MARKER = "using 'always'"


def normalize_webui_mode(raw: object) -> str:
    if isinstance(raw, str):
        candidate = raw.strip().lower()
        if candidate in WEBUI_MODES:
            return candidate
    return DEFAULT_WEBUI_MODE


def read_webui_mode(config_path: str) -> str:
    try:
        with open(config_path, "r", encoding="utf-8") as config_file:
            data = json.load(config_file)
    except (OSError, ValueError):
        return DEFAULT_WEBUI_MODE
    if not isinstance(data, dict):
        return DEFAULT_WEBUI_MODE
    return normalize_webui_mode(data.get("WEBUI_MODE"))


def merge_webui_mode(data: dict, config_path: str) -> dict:
    # SaveConfig rewrites the whole file, so the key would be lost without this.
    data["WEBUI_MODE"] = read_webui_mode(config_path)
    return data


def write_webui_mode(config_path: str, mode: str) -> str:
    """Persist the mode in gui_conf.json, keeping every other key. Raises ValueError."""
    if mode not in WEBUI_MODES:
        raise ValueError(f"invalid WebUI mode: {mode!r}")
    data = {}
    if os.path.exists(config_path):
        try:
            with open(config_path, "r", encoding="utf-8") as config_file:
                data = json.load(config_file)
        except (OSError, ValueError) as error:
            raise ValueError(f"cannot read {config_path}: {error}") from error
        if not isinstance(data, dict):
            raise ValueError(f"{config_path} is not a JSON object")
    data["WEBUI_MODE"] = mode
    temporary_path = f"{config_path}.tmp"
    try:
        with open(temporary_path, "w", encoding="utf-8") as temporary_file:
            json.dump(data, temporary_file, indent=4)
        os.replace(temporary_path, config_path)
        try:
            os.chmod(config_path, 0o600)
        except OSError:
            pass
    except OSError as error:
        if os.path.exists(temporary_path):
            os.remove(temporary_path)
        raise ValueError(f"cannot write {config_path}: {error}") from error
    return mode


def apply_webui_mode(mode: str, config_path: str, script_path: str, run=subprocess.run) -> tuple:
    """Save the mode, then apply it with set_webui_mode.sh. Returns (status, detail)."""
    try:
        write_webui_mode(config_path, mode)
    except ValueError as error:
        return "error", str(error)
    try:
        result = run(["bash", script_path, mode], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as error:
        return "error", str(error)
    stderr_lines = [line for line in (result.stderr or "").splitlines() if line.strip()]
    if result.returncode != 0:
        return "error", stderr_lines[-1] if stderr_lines else f"exit code {result.returncode}"
    if FALLBACK_MARKER in (result.stderr or ""):
        return "fallback", "with-app needs the systemd install; running as always"
    return "ok", mode


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(f"usage: {sys.argv[0]} <path to gui_conf.json>", file=sys.stderr)
        sys.exit(2)
    print(read_webui_mode(sys.argv[1]))
