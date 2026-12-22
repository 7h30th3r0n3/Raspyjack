#!/usr/bin/env python3
"""Cap-ID: shared I2C identity EEPROM for CardputerZero top-slot Caps.

Reference parser + generator. Firmware-agnostic; see CAP-ID-SPEC.md.

CLI:
  cap_id.py gen --vendor 0x0001 --product 0x0002 --rev 1 \
                --features wifi_2g4,wifi_5g,wifi_6g,bt,gnss,pps \
                --host needs_usb_mux,needs_uart_rfu0,needs_pps_g22,has_ext5v_reset \
                --serial 0011223344556677 --out cap.bin
  cap_id.py decode cap.bin
  cap_id.py read [--bus 1] [--addr 0x50]        # live EEPROM over I2C (needs smbus2)
  cap_id.py apply [--bus 1] [--dry-run]         # read + apply host_flags (flips the USB mux)
"""
import argparse
import os
import struct
import sys

# CardputerZero binding for needs_usb_mux: writing 1 flips top-slot pins 1/3 to
# USB at runtime (no reboot); the device enumerates right away.
USB_MUX_SYSFS = "/sys/class/leds/ext_usb_gpio_fun/brightness"

MAGIC = b"MCAP"
FORMAT_VERSION = 1
FLAGS_SCHEMA = 1
HEADER_LEN = 32
HEADER_FMT = "<4sBBHHBBII8sHH"  # 32 bytes
assert struct.calcsize(HEADER_FMT) == HEADER_LEN

FEATURE_BITS = {
    "wifi_2g4": 0, "wifi_5g": 1, "wifi_6g": 2, "bt": 3, "gnss": 4,
    "pps": 5, "cc1101": 6, "nrf24": 7, "rtc": 8, "sdr": 9,
}
HOST_BITS = {
    "needs_usb_mux": 0, "needs_uart_rfu0": 1, "needs_pps_g22": 2,
    "needs_spi0_1": 3, "needs_i2c1": 4, "needs_persistent_boot_setup": 5,
    "has_ext5v_reset": 6,
}


def crc16_ccitt_false(data: bytes) -> int:
    """CRC-16/CCITT-FALSE: poly 0x1021, init 0xFFFF, no reflection, xorout 0."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if (crc & 0x8000) else (crc << 1) & 0xFFFF
    return crc


def _names_to_mask(names, table):
    mask = 0
    for name in names:
        name = name.strip()
        if not name:
            continue
        if name not in table:
            raise ValueError(f"unknown flag: {name!r} (known: {', '.join(table)})")
        mask |= 1 << table[name]
    return mask


def _mask_to_names(mask, table):
    return [name for name, bit in table.items() if mask & (1 << bit)]


def encode(vendor_id, product_id, board_rev=0, feature_mask=0, host_mask=0,
           unit_serial=b"\x00" * 8, tlv=b"") -> bytes:
    """Build a Cap-ID image (header + optional TLV). Returns bytes ready to flash."""
    serial = (unit_serial + b"\x00" * 8)[:8]
    body = struct.pack(
        "<4sBBHHBBII8sH",
        MAGIC, FORMAT_VERSION, HEADER_LEN, vendor_id & 0xFFFF, product_id & 0xFFFF,
        board_rev & 0xFF, FLAGS_SCHEMA, feature_mask & 0xFFFFFFFF,
        host_mask & 0xFFFFFFFF, serial, len(tlv) & 0xFFFF,
    )  # 30 bytes (everything before the crc field)
    crc = crc16_ccitt_false(body)
    return body + struct.pack("<H", crc) + tlv


def decode(buf: bytes) -> dict:
    """Parse and validate a Cap-ID image. Raises ValueError if not a valid Cap."""
    if len(buf) < HEADER_LEN:
        raise ValueError("short read: fewer than 32 header bytes")
    (magic, fmt, hlen, vendor, product, rev, schema, features, host,
     serial, tlv_len, crc) = struct.unpack(HEADER_FMT, buf[:HEADER_LEN])
    if magic != MAGIC:
        raise ValueError(f"bad magic {magic!r} (not a Cap-ID EEPROM)")
    want = crc16_ccitt_false(buf[:30])
    if crc != want:
        raise ValueError(f"crc mismatch: stored 0x{crc:04X}, computed 0x{want:04X}")
    tlv = buf[HEADER_LEN:HEADER_LEN + tlv_len]
    records = []
    i = 0
    while i + 2 <= len(tlv):
        t, ln = tlv[i], tlv[i + 1]
        if t == 0x00:
            break
        val = tlv[i + 2:i + 2 + ln]
        records.append((t, val))
        i += 2 + ln
    return {
        "format_version": fmt, "header_len": hlen, "flags_schema": schema,
        "vendor_id": vendor, "product_id": product, "board_rev": rev,
        "feature_flags": features, "features": _mask_to_names(features, FEATURE_BITS),
        "host_flags": host, "host": _mask_to_names(host, HOST_BITS),
        "unit_serial": serial.hex(), "tlv": records,
    }


def read_i2c(bus_num=1, addr=0x50, length=256) -> bytes:
    """Read a Cap-ID EEPROM (16-bit word address, e.g. 24C32) over I2C. Needs smbus2."""
    from smbus2 import SMBus, i2c_msg
    with SMBus(bus_num) as bus:
        write = i2c_msg.write(addr, [0x00, 0x00])   # point at offset 0 (2-byte address)
        read = i2c_msg.read(addr, length)
        bus.i2c_rdwr(write, read)
        return bytes(read)


def apply_host_flags(info: dict, root: str = "", dry_run: bool = False) -> list:
    """Apply the runtime host actions for a decoded Cap-ID.

    Only `needs_usb_mux` is a live action on the CardputerZero (a sysfs write);
    the rest are reported for the host's own config layer (gpsd, overlays, SPI).
    Returns a list of (flag, status) tuples.
    """
    actions = []
    host = info["host"]
    if "needs_usb_mux" in host:
        path = root + USB_MUX_SYSFS
        if not os.path.exists(path):
            actions.append(("needs_usb_mux", f"sysfs node absent ({path}); not a CardputerZero?"))
        elif dry_run:
            actions.append(("needs_usb_mux", f"would write 1 to {path}"))
        else:
            try:
                with open(path, "w") as fh:
                    fh.write("1")
                actions.append(("needs_usb_mux", f"flipped top-slot to USB (wrote 1 to {path})"))
            except OSError as err:
                actions.append(("needs_usb_mux", f"FAILED: {err} (need root?)"))
    if "needs_uart_rfu0" in host:
        actions.append(("needs_uart_rfu0", "point gpsd/reader at /dev/ttyRFU0"))
    if "needs_pps_g22" in host:
        actions.append(("needs_pps_g22", "boot-time: dtoverlay=pps-gpio,gpiopin=22 + PPS-enabled gpsd"))
    if "needs_spi0_1" in host:
        actions.append(("needs_spi0_1", "device on spi0.1 (enable SPI)"))
    if "needs_persistent_boot_setup" in host:
        actions.append(("needs_persistent_boot_setup", "requires a boot-config/overlay step"))
    if "has_ext5v_reset" in host:
        actions.append(("has_ext5v_reset", "available for radio cold-reset recovery"))
    return actions


def _print(info: dict) -> None:
    print(f"Cap-ID  format v{info['format_version']} / flags schema v{info['flags_schema']}")
    print(f"  vendor 0x{info['vendor_id']:04X}  product 0x{info['product_id']:04X}  rev {info['board_rev']}")
    print(f"  serial {info['unit_serial']}")
    print(f"  features: {', '.join(info['features']) or '(none)'}")
    print(f"  host    : {', '.join(info['host']) or '(none)'}")
    if info["tlv"]:
        print("  tlv:")
        for t, v in info["tlv"]:
            print(f"    0x{t:02X}: {v!r}")
    if "needs_usb_mux" in info["host"]:
        print("  -> host action: flip top-slot mux to USB before expecting the USB device")


def main(argv=None):
    p = argparse.ArgumentParser(description="Cap-ID reference tool")
    sub = p.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("gen", help="build a Cap-ID image")
    g.add_argument("--vendor", required=True, type=lambda x: int(x, 0))
    g.add_argument("--product", required=True, type=lambda x: int(x, 0))
    g.add_argument("--rev", type=lambda x: int(x, 0), default=0)
    g.add_argument("--features", default="")
    g.add_argument("--host", default="")
    g.add_argument("--serial", default="", help="hex, up to 16 chars (8 bytes)")
    g.add_argument("--out", default="-")
    d = sub.add_parser("decode", help="decode an image file")
    d.add_argument("file")
    r = sub.add_parser("read", help="read a live EEPROM over I2C")
    r.add_argument("--bus", type=int, default=1)
    r.add_argument("--addr", type=lambda x: int(x, 0), default=0x50)
    a = sub.add_parser("apply", help="read the live EEPROM and apply its host_flags (flips the USB mux)")
    a.add_argument("--bus", type=int, default=1)
    a.add_argument("--addr", type=lambda x: int(x, 0), default=0x50)
    a.add_argument("--file", help="decode this image instead of reading I2C")
    a.add_argument("--root", default="", help="prefix for sysfs paths (testing)")
    a.add_argument("--dry-run", action="store_true")
    args = p.parse_args(argv)

    if args.cmd == "gen":
        serial = bytes.fromhex(args.serial) if args.serial else b""
        img = encode(
            args.vendor, args.product, args.rev,
            _names_to_mask(args.features.split(","), FEATURE_BITS),
            _names_to_mask(args.host.split(","), HOST_BITS),
            serial,
        )
        if args.out == "-":
            sys.stdout.buffer.write(img)
        else:
            with open(args.out, "wb") as f:
                f.write(img)
            print(f"wrote {len(img)} bytes to {args.out}", file=sys.stderr)
            _print(decode(img))
        return 0
    if args.cmd == "decode":
        with open(args.file, "rb") as f:
            _print(decode(f.read()))
        return 0
    if args.cmd == "read":
        try:
            raw = read_i2c(args.bus, args.addr)
        except ImportError:
            print("read needs smbus2: pip install smbus2 / apt install python3-smbus2", file=sys.stderr)
            return 2
        try:
            _print(decode(raw))
        except ValueError as e:
            print(f"no valid Cap-ID at bus {args.bus} 0x{args.addr:02X}: {e}", file=sys.stderr)
            return 1
        return 0
    if args.cmd == "apply":
        if args.file:
            with open(args.file, "rb") as fh:
                raw = fh.read()
        else:
            try:
                raw = read_i2c(args.bus, args.addr)
            except ImportError:
                print("apply needs smbus2 to read I2C (or pass --file)", file=sys.stderr)
                return 2
        try:
            info = decode(raw)
        except ValueError as e:
            print(f"no valid Cap-ID: {e}", file=sys.stderr)
            return 1
        _print(info)
        for flag, status in apply_host_flags(info, root=args.root, dry_run=args.dry_run):
            print(f"  apply {flag}: {status}")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
