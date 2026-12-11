"""A public message as the bytes a mesh sends: Meshtastic on LongFast or LongTurbo, MeshCore on its Public channel.

Only what everyone can already read is built here: text on the public default channels, with the keys every node
ships with, and the note that names this node to the others. No private key, no position and no hardware address is
ever put in a frame, and a frame is marked as not to be passed on to the internet. This module builds bytes and
nothing else: whether, when and how strongly one is sent is decided where the radio is.

The frames are the ones the decoder in meshpackets reads back. Adapted from LORA Tunnel for the CardputerZero
(Copyright 2026 Valleytech Solutions, MIT). Wire formats: Meshtastic mesh.proto and MeshCore's packet_format.md and
payloads.md.
"""

import hashlib
import hmac
import os
import struct

from quartermaster.lora import meshpackets

BROADCAST = 0xFFFFFFFF
MESHTASTIC_TEXT_MAX = 200           # bytes of text
MESHCORE_TEXT_MAX = 140             # bytes of "name: text", as LORA Tunnel sends
PORT_TEXT, PORT_NODEINFO = 1, 4
HW_PRIVATE = 255
ROLE_CLIENT_MUTE = 1
CHANNELS = ("LongFast", "LongTurbo")
LONG_NAME_MAX, SHORT_NAME_MAX, MESHCORE_NAME_MAX = 39, 4, 31
LOWEST_NODE = 10


class SendError(ValueError):
    """Why a message cannot be sent, in words fit for the screen. It never names the node or its owner."""


def clean(text):
    """A text as every node will show it: what cannot be printed is left out, and so are spaces at the ends."""
    return "".join(c for c in (" " if c.isspace() else c for c in str(text)) if c.isprintable()).strip()


def cut(text, limit):
    """A text cut to at most limit bytes without splitting a character."""
    return clean(text).encode("utf-8")[:limit].decode("utf-8", "ignore").strip()


def _varint(number):
    out = bytearray()
    while number > 127:
        out.append((number & 127) | 128)
        number >>= 7
    out.append(number)
    return bytes(out)


def _bytes_field(number, data):
    return _varint(number << 3 | 2) + _varint(len(data)) + data


def _uint_field(number, value):
    return _varint(number << 3) + _varint(value)


def valid_node(number):
    """Whether a number can be a node of ours: not one a mesh keeps for itself, and with a last byte to relay by."""
    return isinstance(number, int) and LOWEST_NODE <= number < BROADCAST and bool(number & 0xFF)


def new_node_number():
    while True:
        number = int.from_bytes(os.urandom(4), "little")
        if valid_node(number):
            return number


def new_packet_id(recent=()):
    """A number for one frame, never one used a moment ago: two frames under one number would share their cipher
    stream, and a relay drops the second as a repeat of the first."""
    while True:
        number = int.from_bytes(os.urandom(4), "little")
        if number and number not in recent:
            return number


def meshtastic_id(source, packet_id):
    """The name the decoder gives a message, to know it again when a relay repeats it."""
    return "%08x%08x" % (source, packet_id)


def meshtastic_frame(source, packet_id, port, payload, channel="LongFast", hop_limit=3):
    if not valid_node(source):
        raise SendError("No LoRa identity")
    if channel not in CHANNELS:
        raise SendError("This channel cannot be sent on")
    if not 0 < packet_id < BROADCAST + 1:
        raise SendError("The message could not be made")
    hop_limit = max(0, min(7, int(hop_limit)))
    # Field 9 is the bitfield: 0 says the frame is not to be passed on to the internet.
    data = _uint_field(1, port) + _bytes_field(2, payload) + _uint_field(9, 0)
    header = struct.pack("<IIIBBBB", BROADCAST, source, packet_id, hop_limit | hop_limit << 5,
                         meshpackets.channel_hash(channel), 0, source & 0xFF)
    cipher = meshpackets._aes_ctr(meshpackets.DEFAULT_KEY, struct.pack("<QII", packet_id, source, 0), data)
    if cipher is None:
        raise SendError("Encryption is not available")
    frame = header + cipher
    if len(frame) > 255:
        raise SendError("The message is too long")
    return frame


def meshtastic_text(source, packet_id, text, channel="LongFast"):
    body = clean(text).encode("utf-8")
    if not body:
        raise SendError("Type a message first")
    if len(body) > MESHTASTIC_TEXT_MAX:
        raise SendError("Too long: %d of %d bytes" % (len(body), MESHTASTIC_TEXT_MAX))
    return meshtastic_frame(source, packet_id, PORT_TEXT, body, channel)


def meshtastic_nodeinfo(source, packet_id, long_name, short_name, channel="LongFast"):
    """The note that gives this node's names. No hardware address and no key is in it, it says the node does not
    relay, and that it takes no direct messages."""
    if not valid_node(source):
        raise SendError("No LoRa identity")
    user = (_bytes_field(1, b"!%08x" % source) + _bytes_field(2, cut(long_name, LONG_NAME_MAX).encode("utf-8"))
            + _bytes_field(3, cut(short_name, SHORT_NAME_MAX).encode("utf-8")) + _uint_field(5, HW_PRIVATE)
            + _uint_field(7, ROLE_CLIENT_MUTE) + _uint_field(9, 1))
    return meshtastic_frame(source, packet_id, PORT_NODEINFO, user, channel)


def meshcore_name(name):
    """A MeshCore name as it may be sent, or SendError: it stands before ": " in every message, so it has no
    colon."""
    name = clean(name)
    if not name:
        raise SendError("Give a name first")
    if ":" in name:
        raise SendError("A name cannot have a colon")
    if len(name.encode("utf-8")) > MESHCORE_NAME_MAX:
        raise SendError("The name is too long")
    return name


def meshcore_room(name):
    """How many bytes of text fit behind a name."""
    return MESHCORE_TEXT_MAX - len(clean(name).encode("utf-8")) - 2


def _aes_ecb_encrypt(key, data):
    try:
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
        encryptor = Cipher(algorithms.AES(key), modes.ECB()).encryptor()
        return encryptor.update(data) + encryptor.finalize()
    except Exception:
        pass
    try:
        from Crypto.Cipher import AES
        return AES.new(key, AES.MODE_ECB).encrypt(data)
    except Exception:
        return None


def meshcore_public_text(name, text, timestamp):
    """One message on MeshCore's Public channel, as a flood packet with an empty path."""
    name, body = meshcore_name(name), clean(text)
    if not body:
        raise SendError("Type a message first")
    message = ("%s: %s" % (name, body)).encode("utf-8")
    if len(message) > MESHCORE_TEXT_MAX:
        raise SendError("Too long: %d of %d bytes" % (len(body.encode("utf-8")), meshcore_room(name)))
    plain = struct.pack("<I", int(timestamp) & 0xFFFFFFFF) + b"\x00" + message
    plain += bytes(-len(plain) % 16)
    cipher = _aes_ecb_encrypt(meshpackets.MESHCORE_PUBLIC, plain)
    if cipher is None:
        raise SendError("Encryption is not available")
    mac = hmac.new(meshpackets.MESHCORE_PUBLIC, cipher, hashlib.sha256).digest()[:2]
    return bytes([(5 << 2) | 1, 0x00, meshpackets.MESHCORE_PUBLIC_HASH]) + mac + cipher


def meshcore_id(frame):
    """The name the decoder gives a MeshCore message: the path a repeater adds is not part of it."""
    return hashlib.sha256(bytes(frame)[2:]).hexdigest()[:16]
