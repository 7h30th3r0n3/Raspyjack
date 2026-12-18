"""Who this Cardputer is on the meshes when it sends: a Meshtastic node number with its names, and a MeshCore name.

It is made the first time sending is switched on, kept in a file only the user can read, and never changed without a
word: a mesh knows a node by its number. It holds no key, no position and nothing of the hardware, and the MeshCore
name is not made from the Meshtastic number, so the two cannot be told to be one device by their names. It is never
uploaded, logged or written into a wardrive.
"""

import json
import os
from pathlib import Path

from quartermaster.lora import meshsend

PATH = Path(os.environ.get("QUARTERMASTER_LORA_IDENTITY",
                           str(Path.home() / ".config" / "quartermaster" / "lora-identity.json")))
FIELDS = {"long_name": ("meshtastic", "long_name"), "short_name": ("meshtastic", "short_name"),
          "meshcore_name": ("meshcore", "name")}


def node_number(identity):
    return int(identity["meshtastic"]["node"], 16)


def own(identity):
    """This device's nodes as a listener names them, so that an echo of its own frames is not logged as a node."""
    return frozenset({("meshtastic", identity["meshtastic"]["node"])}) if identity else frozenset()


def _valid(data):
    try:
        if data.get("version") != 1:
            return None
        node = data["meshtastic"]["node"]
        if not (isinstance(node, str) and len(node) == 8 and all(c in "0123456789abcdef" for c in node)
                and meshsend.valid_node(int(node, 16))):
            return None
        long_name, short_name = data["meshtastic"]["long_name"], data["meshtastic"]["short_name"]
        if long_name != meshsend.cut(long_name, meshsend.LONG_NAME_MAX) or not long_name:
            return None
        if short_name != meshsend.cut(short_name, meshsend.SHORT_NAME_MAX) or not short_name:
            return None
        name = meshsend.meshcore_name(data["meshcore"]["name"])
        if name != data["meshcore"]["name"]:
            return None
    except (AttributeError, KeyError, TypeError, ValueError):
        return None
    return {"version": 1, "meshtastic": {"node": node, "long_name": long_name, "short_name": short_name},
            "meshcore": {"name": name}}


def load(path=None):
    """The identity, or None when there is none yet or the file is damaged. Never writes."""
    try:
        return _valid(json.loads(Path(path or PATH).read_text(encoding="utf-8")))
    except (OSError, ValueError, RecursionError):
        return None


def save(identity, path=None):
    path = Path(path or PATH)
    os.replace(_written(identity, path), path)


def _written(identity, path):
    """The identity written out whole beside where it belongs. Returns that file, ready to be moved into place."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_name("." + path.name)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    if hasattr(os, "fchmod"):
        os.fchmod(fd, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as out:
        out.write(json.dumps(identity, indent=1) + "\n")
        out.flush()
        os.fsync(out.fileno())
    return tmp


def create(path=None):
    """A new identity, saved. Returns it and whether a damaged file had to be set aside for it, which the user is
    told: the mesh will see a new node."""
    path = Path(path or PATH)
    aside = None
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        text = None
    except UnicodeDecodeError:
        text = ""
    # Any other failure to read is not a damaged file: it is left alone, and so is the node number in it.
    if text is not None:
        try:
            kept = _valid(json.loads(text))
        except (ValueError, RecursionError):
            kept = None
        if kept is not None:
            return kept, False
        aside, count = path.with_name(path.name + ".bad"), 0
        while aside.exists() and count < 99:
            count += 1
            aside = path.with_name("%s.bad%d" % (path.name, count))
    node = meshsend.new_node_number()
    tail = "%08x" % node
    identity = {"version": 1,
                "meshtastic": {"node": tail, "long_name": "Quartermaster " + tail[-4:], "short_name": tail[-4:]},
                "meshcore": {"name": "QM-" + os.urandom(2).hex()}}
    # The new one is written out whole before the damaged one is touched: where it cannot be saved, the damaged
    # file stays, so the next try still finds it and still says a new node was made.
    tmp = _written(identity, path)
    if aside is not None:
        os.replace(path, aside)
    try:
        os.replace(tmp, path)
    except OSError:
        if aside is not None:
            try:
                os.replace(aside, path)
            except OSError:
                pass
        raise
    return identity, aside is not None


def rename(identity, field, value, path=None):
    """The identity with one name changed, saved. ValueError, in words for the screen, for a name that cannot be
    used."""
    section, key = FIELDS[field]
    if field == "meshcore_name":
        value = meshsend.meshcore_name(value)
    else:
        limit = meshsend.LONG_NAME_MAX if field == "long_name" else meshsend.SHORT_NAME_MAX
        cleaned = meshsend.clean(value)
        if not cleaned:
            raise meshsend.SendError("Give a name first")
        if len(cleaned.encode("utf-8")) > limit:
            raise meshsend.SendError("The name is too long")
        value = cleaned
    changed = json.loads(json.dumps(identity))
    changed[section][key] = value
    save(changed, path)
    return changed
