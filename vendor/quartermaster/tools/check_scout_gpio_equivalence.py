#!/usr/bin/env python3
"""Compare the reviewed Scout GPIO image with a host rebuild, without altering either."""

import argparse
import hashlib
import json
import lzma
from pathlib import Path
import re
import struct
import sys


ROOT = Path(__file__).resolve().parents[1]
REFERENCE_ELF_SHA256 = "2f2835150f6640323657f395acc14984ca03bdfb37f87697d10b5483083c4676"
REFERENCE_IMAGE_SHA256 = "709974203e296cf7df11ff3b878b60341d94879fa4ee31318f77a5c3f501b7a3"
REFERENCE_MANIFEST_SHA256 = "f0030b7b6209d6e88ca14e87633c29714665127aa33aadda61bb73c0c4528d9e"
REFERENCE_CONFIG_SHA256 = "2223a550d20f858f08863e9152c47a2135a0a5052c3fc10b6b25e25598ec579e"
DEBUG_SECTIONS = frozenset({".debug_info", ".debug_line", ".debug_line_str", ".debug_loc"})
MAX_FILE = 32 * 1024 * 1024


class InvalidBuild(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise InvalidBuild(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def json_digest(document):
    return sha(json.dumps(document, sort_keys=True, separators=(",", ":")).encode())


def read_file(path):
    path = Path(path)
    require(path.stat().st_size <= MAX_FILE, "Build input exceeds the size limit")
    data = path.read_bytes()
    require(len(data) <= MAX_FILE, "Build input exceeds the size limit")
    return data


def unique_object(pairs):
    out = {}
    for key, value in pairs:
        require(key not in out, "Duplicate manifest key")
        out[key] = value
    return out


def config_digest(text):
    settings = {}
    for line in text.splitlines():
        if line.startswith("CONFIG_"):
            require("=" in line, "Malformed configuration setting")
            key, value = line.split("=", 1)
        elif line.startswith("# CONFIG_") and line.endswith(" is not set"):
            key, value = line[2:-11], "n"
        else:
            require(not line.strip() or line.startswith("#"), "Unknown configuration line")
            continue
        require(re.fullmatch(r"CONFIG_[A-Z0-9_]+", key) is not None, "Malformed configuration key")
        require(key not in settings, "Duplicate configuration key")
        settings[key] = value
    require(settings, "Empty effective configuration")
    return json_digest(settings)


def interval(start, size, total, label):
    require(isinstance(start, int) and isinstance(size, int) and start >= 0 and size >= 0
            and start <= total and size <= total - start, "Invalid " + label + " extent")
    return start, start + size


def elf(raw):
    require(len(raw) >= 52, "Truncated ELF header")
    header = struct.unpack_from("<16sHHIIIIIHHHHHH", raw)
    require(header[0][:7] == b"\x7fELF\x01\x01\x01", "ELF must be little-endian ELF32")
    require(header[1:4] == (2, 243, 1), "ELF must be an executable RISC-V image")
    require(header[8] == 52 and header[9] == 32 and header[11] == 40, "Unsupported ELF table layout")
    require(0 < header[10] <= 128 and 0 < header[12] <= 4096
            and 0 < header[13] < header[12], "Invalid ELF table counts")
    ph_region = interval(header[5], header[10] * 32, len(raw), "ELF program table")
    sh_region = interval(header[6], header[12] * 40, len(raw), "ELF section table")
    require(sh_region[1] == len(raw), "Unaccounted trailing ELF bytes")
    entries = [struct.unpack_from("<IIIIIIIIII", raw, header[6] + n * 40) for n in range(header[12])]
    names_entry = entries[header[13]]
    require(names_entry[1] == 3, "Invalid ELF section-name table")
    ns, ne = interval(names_entry[4], names_entry[5], len(raw), "ELF section-name table")
    names = raw[ns:ne]
    require(names[:1] == b"\0" and names[-1:] == b"\0", "Malformed ELF section-name strings")
    sections = {}
    occupied = [(0, 52), ph_region, sh_region]
    for index, entry in enumerate(entries):
        name_at, kind, flags, address, offset, size, link, info, align, entsize = entry
        require(name_at < len(names), "Invalid ELF section name")
        end = names.find(b"\0", name_at)
        require(end >= name_at, "Unterminated ELF section name")
        try:
            name = names[name_at:end].decode("ascii")
        except UnicodeError as exc:
            raise InvalidBuild("Non-ASCII ELF section name") from exc
        require(name not in sections, "Duplicate ELF section name")
        require((index == 0 and entry == (0,) * 10) or (index > 0 and name),
                "Invalid ELF null section")
        require(align == 0 or align & (align - 1) == 0, "Invalid ELF section alignment")
        require(entsize == 0 or size % entsize == 0, "Invalid ELF section entry size")
        if kind == 8:
            require(offset <= len(raw), "Invalid ELF BSS file offset")
            data = b""
        else:
            start, stop = interval(offset, size, len(raw), "ELF section")
            data = raw[start:stop]
            if size:
                occupied.append((start, stop))
        sections[name] = {"entry": entry, "data": data}
    occupied.sort()
    cursor = 0
    for start, stop in occupied:
        require(start >= cursor, "Overlapping ELF file structures")
        require(not any(raw[cursor:start]), "Unaccounted nonzero ELF padding")
        cursor = stop
    require(cursor == len(raw), "Incomplete ELF file coverage")
    programs, loads = [], []
    for n in range(header[10]):
        program = struct.unpack_from("<IIIIIIII", raw, header[5] + n * 32)
        kind, offset, vaddr, paddr, filesz, memsz, flags, align = program
        interval(offset, filesz, len(raw), "ELF program")
        require(align == 0 or align & (align - 1) == 0, "Invalid ELF program alignment")
        if kind == 1:
            require(filesz <= memsz, "ELF load file extent exceeds memory extent")
            identity = program
            loads.append((offset, offset + filesz))
        elif filesz:
            owners = [(name, offset - section["entry"][4]) for name, section in sections.items()
                      if section["entry"][1] != 8 and section["entry"][4] <= offset
                      and offset + filesz <= section["entry"][4] + section["entry"][5]]
            require(len(owners) == 1 and owners[0][0] not in DEBUG_SECTIONS,
                    "Ambiguous non-load ELF program mapping")
            identity = (kind, owners[0], vaddr, paddr, filesz, memsz, flags, align)
        else:
            identity = program
        programs.append(identity)
    for name in DEBUG_SECTIONS & sections.keys():
        entry = sections[name]["entry"]
        first, last = entry[4], entry[4] + entry[5]
        require(not any(first < stop and last > start for start, stop in loads if stop > start),
                "Allowed debug section intersects a program load")
    return {"header": header, "programs": programs, "sections": sections,
            "load_bytes": [raw[start:stop] for start, stop in loads]}


def compare_elf(reference, candidate):
    old, new = elf(reference), elf(candidate)
    # e_shoff may move when an allowed debug section changes length.
    require(old["header"][:6] + old["header"][7:] == new["header"][:6] + new["header"][7:],
            "ELF header, entry point or table structure changed")
    require(old["programs"] == new["programs"], "ELF program/load layout changed")
    require(old["load_bytes"] == new["load_bytes"], "ELF program-load bytes changed")
    require(list(old["sections"]) == list(new["sections"]), "ELF section order or set changed")
    changed = []
    for name, before in old["sections"].items():
        after = new["sections"][name]
        a, b = before["entry"], after["entry"]
        # Name-table offsets and file offsets are bookkeeping; all other metadata is compared.
        if name in DEBUG_SECTIONS:
            require(not (a[2] & 2 or b[2] & 2), "Allowed debug section became allocated")
            require(a[1:4] + a[6:] == b[1:4] + b[6:], "Debug section metadata changed")
            if before["data"] != after["data"]:
                changed.append(name)
        else:
            require(a[1:4] + a[5:] == b[1:4] + b[5:], "Non-debug ELF section metadata changed")
            require(before["data"] == after["data"], "Non-debug ELF section bytes changed")
            if a[2] & 2:
                require(a[4] == b[4], "Allocated ELF file layout changed")
    return sorted(changed)


def esp_image(raw, start, limit):
    require(start + 24 <= limit <= len(raw), "Truncated ESP image header")
    require(raw[start] == 0xE9 and 0 < raw[start + 1] <= 16 and raw[start + 23] == 1,
            "Unsupported ESP image header")
    position, checksum, segments, memory = start + 24, 0xEF, [], []
    for _ in range(raw[start + 1]):
        require(position + 8 <= limit, "Truncated ESP segment header")
        address, size = struct.unpack_from("<II", raw, position)
        position += 8
        require(size > 0 and size % 4 == 0 and address + size <= 0x100000000,
                "Invalid ESP segment size or address")
        first, last = interval(position, size, limit, "ESP segment")
        require(not any(address < hi and address + size > lo for lo, hi in memory),
                "Overlapping ESP memory segments")
        memory.append((address, address + size))
        segments.append((address, first, last))
        for value in raw[first:last]:
            checksum ^= value
        position = last
    check_at = start + ((position - start) // 16 + 1) * 16 - 1
    require(check_at + 33 <= limit, "Truncated ESP image integrity")
    require(not any(raw[position:check_at]), "Unexpected ESP image padding")
    require(raw[check_at] == checksum, "ESP image checksum mismatch")
    require(hashlib.sha256(raw[start:check_at + 1]).digest() == raw[check_at + 1:check_at + 33],
            "ESP image SHA-256 mismatch")
    return {"end": check_at + 33, "checksum": check_at, "segments": segments}


def manifest_image(folder):
    folder = Path(folder)
    text = read_file(folder / "quartermaster-node.json")
    document = json.loads(text, object_pairs_hook=unique_object)
    require(isinstance(document, dict), "Manifest must be an object")
    require(document.get("profile") == "scout-gpio" and document.get("board") == "scout-c5",
            "Comparison is restricted to the Scout GPIO profile")
    require(document.get("version") == "1.3.2-scout-gpio-exp.3"
            and document.get("transport") == "native-usb"
            and document.get("gpio_baudrate") == 38400
            and document.get("gpio_transport") == "scout-gpio-poll-v2", "Unexpected GPIO firmware metadata")
    require(isinstance(document.get("chips"), dict) and set(document["chips"]) == {"esp32c5"},
            "Unexpected chip set")
    image = document["chips"]["esp32c5"]
    require(isinstance(image, dict), "Chip image must be an object")
    require(image.get("flash_freq") == "80m" and image.get("flash_mode") == "dio"
            and image.get("flash_size") == "4MB", "Unexpected Scout flash configuration")
    require(image.get("partition_offsets") == {"nvs": 0x9000, "ota_0": 0x20000, "ota_1": 0x1D0000,
                                               "otadata": 0xF000, "phy_init": 0x11000},
            "Unexpected Scout partition map")
    merged, app = image["merged"], image["app"]
    require(isinstance(merged, dict) and isinstance(app, dict), "Image slices must be objects")
    name = merged["file"]
    require(isinstance(name, str) and name == Path(name).name and "/" not in name and "\\" not in name,
            "Unsafe firmware filename")
    raw = read_file(folder / name)
    require(merged["offset"] == 0 and merged["size"] == len(raw) and merged["sha256"] == sha(raw),
            "Merged image manifest mismatch")
    require(app["slice"] == "merged" and isinstance(app["offset"], int)
            and not isinstance(app["offset"], bool), "Invalid application slice")
    boot_at, partition_at = image["bootloader_offset"], image["partition_table_offset"]
    require(boot_at == 0x2000 and partition_at == 0x8000 and app["offset"] == 0x20000,
            "Unexpected Scout partition offsets")
    esp_image(raw, boot_at, partition_at)
    parsed = esp_image(raw, app["offset"], len(raw))
    require(parsed["end"] == len(raw) and app["size"] == len(raw) - app["offset"]
            and app["sha256"] == sha(raw[app["offset"]:]), "Application image manifest mismatch")
    desc = parsed["segments"][0][1]
    require(parsed["segments"][0][2] - desc >= 256
            and struct.unpack_from("<I", raw, desc)[0] == 0xABCD5432, "Invalid application descriptor")
    require(raw[desc + 16:desc + 48].split(b"\0", 1)[0].decode("ascii") == document["version"],
            "Application descriptor version mismatch")
    return document, raw, parsed, desc, text


def compare_build(reference_dir, candidate_dir, reference_elf, candidate_elf, effective_config):
    require(sha(reference_elf) == REFERENCE_ELF_SHA256, "Reference ELF identity changed")
    require(config_digest(effective_config) == REFERENCE_CONFIG_SHA256, "Effective SDK configuration changed")
    before, original, old_image, old_desc, old_text = manifest_image(reference_dir)
    after, rebuilt, new_image, new_desc, new_text = manifest_image(candidate_dir)
    require(json_digest(before) == REFERENCE_MANIFEST_SHA256, "Reference manifest identity changed")
    require(sha(original) == REFERENCE_IMAGE_SHA256, "Hardware-tested reference image changed")
    require(original[old_desc + 144:old_desc + 176] == hashlib.sha256(reference_elf).digest(),
            "Reference image does not bind the reference ELF")
    require(rebuilt[new_desc + 144:new_desc + 176] == hashlib.sha256(candidate_elf).digest(),
            "Candidate image does not bind the candidate ELF")
    changed = compare_elf(reference_elf, candidate_elf)
    for document in (before, after):
        chip = document["chips"]["esp32c5"]
        chip["merged"]["sha256"] = None
        chip["app"]["sha256"] = None
    require(json.dumps(before, sort_keys=True) == json.dumps(after, sort_keys=True),
            "Non-identity manifest fields changed")
    require(len(original) == len(rebuilt) and old_desc == new_desc
            and old_image["checksum"] == new_image["checksum"], "ESP image layout changed")
    spans = [(old_desc + 144, old_desc + 176),
             (old_image["checksum"], old_image["checksum"] + 33)]
    cursor = 0
    for start, stop in spans:
        require(original[cursor:start] == rebuilt[cursor:start], "Runtime or partition bytes changed")
        cursor = stop
    require(original[cursor:] == rebuilt[cursor:], "Trailing image bytes changed")
    return {"exact_match": original == rebuilt and old_text == new_text,
            "runtime_equivalent": True, "elf_exact_match": reference_elf == candidate_elf,
            "allowed_different_elf_sections": changed,
            "reference_image_sha256": sha(original), "candidate_image_sha256": sha(rebuilt),
            "reference_elf_sha256": sha(reference_elf), "candidate_elf_sha256": sha(candidate_elf),
            "effective_config_sha256": config_digest(effective_config)}


def reference_elf(path):
    compressed = read_file(path)
    decoder = lzma.LZMADecompressor(format=lzma.FORMAT_XZ, memlimit=64 * 1024 * 1024)
    data = decoder.decompress(compressed, max_length=MAX_FILE + 1)
    require(len(data) <= MAX_FILE and decoder.eof and not decoder.unused_data, "Invalid reference ELF archive")
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference-dir", type=Path, default=ROOT / "quartermaster/assets/node/scout/gpio")
    parser.add_argument("--reference-elf", type=Path,
                        default=ROOT / "firmware/quartermaster-node/reference/scout-gpio-exp.3.elf.xz")
    parser.add_argument("--candidate-dir", type=Path, required=True)
    parser.add_argument("--candidate-elf", type=Path, required=True)
    parser.add_argument("--candidate-config", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = compare_build(args.reference_dir, args.candidate_dir, reference_elf(args.reference_elf),
                               read_file(args.candidate_elf), read_file(args.candidate_config).decode("utf8"))
    except (InvalidBuild, OSError, ValueError, KeyError, TypeError, struct.error, lzma.LZMAError) as exc:
        print("Scout GPIO build comparison failed: " + str(exc), file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())

