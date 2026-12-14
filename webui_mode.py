#!/usr/bin/env python3
"""Read and validate the WebUI services mode (WEBUI_MODE key in gui_conf.json)."""

import json
import sys

WEBUI_MODES = ("always", "with-app", "off")
DEFAULT_WEBUI_MODE = "always"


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


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(f"usage: {sys.argv[0]} <path to gui_conf.json>", file=sys.stderr)
        sys.exit(2)
    print(read_webui_mode(sys.argv[1]))
