#!/usr/bin/env python3
"""Validate separate coordination-candidate package identity, without promoting firmware."""

import argparse
import hashlib
import json
from pathlib import Path
import struct


VERSIONS = {"standard": "1.3.3-rc2", "scout": "1.3.3-scout.2", "scout-gpio": "1.3.3-scout-gpio-exp.1"}
CHIPS = {"esp32c5", "esp32c3", "esp32c6", "esp32s3"}
ASSETS = Path(__file__).resolve().parents[1] / "quartermaster/assets/node"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def check(profile, directory):
    directory = Path(directory).resolve()
    require(directory != ASSETS.resolve() and ASSETS.resolve() not in directory.parents,
            "Candidate output must remain outside bundled firmware assets")
    manifest = directory / "quartermaster-node.json"
    require(not manifest.is_symlink() and manifest.is_file() and manifest.stat().st_size <= 32768,
            "Candidate manifest is missing or invalid")
    document = json.loads(manifest.read_text(encoding="utf-8"))
    require(isinstance(document, dict), "Candidate manifest must be an object")
    version = VERSIONS[profile]
    require(document.get("version") == version, "Candidate firmware version does not match its profile")
    chips = document.get("chips", {})
    require(isinstance(chips, dict) and set(chips) == (CHIPS if profile == "standard" else {"esp32c5"}),
            "Candidate firmware targets do not match its profile")
    if profile == "standard":
        require(not any(key in document for key in ("profile", "board", "transport", "gpio_transport", "gpio_baudrate")),
                "Standard candidate contains Scout metadata")
    else:
        require(document.get("profile") == profile and document.get("board") == "scout-c5"
                and document.get("transport") == "native-usb", "Scout candidate metadata does not match its profile")
        if profile == "scout-gpio":
            require(document.get("gpio_transport") == "scout-gpio-poll-v2" and document.get("gpio_baudrate") == 38400,
                    "Scout GPIO candidate transport metadata changed")
        else:
            require("gpio_transport" not in document and "gpio_baudrate" not in document,
                    "Scout USB candidate contains GPIO metadata")
    for target, chip in chips.items():
        require(isinstance(chip, dict), "Candidate chip metadata is invalid")
        merged, app = chip["merged"], chip["app"]
        require(isinstance(merged, dict) and isinstance(app, dict), "Candidate image metadata is invalid")
        name = "quartermaster-node-%s-%s.bin" % (version, target)
        require(merged.get("file") == name and type(merged.get("offset")) is int and merged["offset"] == 0,
                "Candidate image name or offset changed")
        path = directory / name
        require(not path.is_symlink() and path.is_file() and 0 < path.stat().st_size <= 4 * 1024 * 1024,
                "Candidate image is missing or invalid")
        image = path.read_bytes()
        require(type(merged.get("size")) is int and merged["size"] == len(image)
                and merged.get("sha256") == digest(image), "Candidate merged image integrity mismatch")
        offset, size = app.get("offset"), app.get("size")
        require(app.get("slice") == "merged" and type(offset) is int and type(size) is int
                and offset > 0 and size >= 288 and offset + size == len(image), "Candidate application slice is invalid")
        payload = image[offset:]
        require(app.get("sha256") == digest(payload), "Candidate application integrity mismatch")
        require(payload[0] == 0xE9 and payload[1] > 0 and 256 <= struct.unpack_from("<I", payload, 28)[0] <= len(payload) - 32
                and struct.unpack_from("<I", payload, 32)[0] == 0xABCD5432,
                "Candidate application descriptor is missing")
        require(payload[48:80].split(b"\0", 1)[0].decode("ascii") == version,
                "Candidate application descriptor version mismatch")
    return version, tuple(sorted(chips))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=VERSIONS)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    try:
        version, targets = check(args.profile, args.directory)
    except (OSError, ValueError, KeyError, TypeError, struct.error) as exc:
        parser.exit(1, "Coordination candidate package check failed: %s\n" % exc)
    print("Coordination candidate %s: %s; package identity checked, hardware acceptance still required" %
          (version, ", ".join(targets)))


if __name__ == "__main__":
    main()
