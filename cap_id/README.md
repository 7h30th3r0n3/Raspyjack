# Cap-ID

A tiny shared I2C identity EEPROM so any firmware (RaspyJack / Quartermaster, the ESP32
node firmware, Evil-M5Project, a vendor's own) can identify a CardputerZero top-slot Cap
and bring it up **without hardcoding SKUs**.

- `CAP-ID-SPEC.md` — the standard (byte layout, feature/host flags, TLV, CRC, invariants).
- `cap_id.json` — the shared registry (vendor/product/flag allocations). One source of truth.
- `cap_id.py` — reference parser **+ generator** (Python 3). Also reads a live EEPROM.
- `cap_id.h` — reference parser (C99, header-only) for ESP32 / node firmware. Byte-identical.

## Test it in 30 seconds

Build an image for the WiFi/GPS Cap and decode it:

```bash
python3 cap_id.py gen --vendor 0x0001 --product 0x0002 --rev 1 \
  --features wifi_2g4,wifi_5g,wifi_6g,bt,gnss,pps \
  --host needs_usb_mux,needs_uart_rfu0,needs_pps_g22,has_ext5v_reset \
  --serial 0011223344556677 --out cap.bin
python3 cap_id.py decode cap.bin
```

Flash `cap.bin` to the 24C32 at `0x50`, then on the CardputerZero:

```bash
python3 cap_id.py read --bus 1 --addr 0x50   # needs smbus2
```

The C side parses the exact same bytes (`cap_id_parse()` in `cap_id.h`). Parity and CRC
rejection are covered by the round-trip above: a flipped byte is rejected by both parsers.

## The flow it enables

Host reads the EEPROM over the always-on I2C bus → validates magic + CRC → applies the
`host_flags` it understands (e.g. `needs_usb_mux` → flip the top-slot mux to USB) → then
lights up `feature_flags`. The EEPROM must never sit behind the USB mux, that is what lets
the host read "I am a USB cap, flip me" before USB exists.
