# Cap-ID — shared I2C identity EEPROM for CardputerZero top-slot Caps

One tiny, firmware-agnostic standard so **any** host firmware (RaspyJack / Quartermaster
on the Pi side, the ESP32 node firmware, Evil-M5Project, a vendor's own firmware) can
identify a top-slot Cap and bring it up **without hardcoding SKUs**.

Version: format `1`, flags schema `1`.

## Where it lives

- A standard I2C EEPROM (24C32 recommended) at **`0x50`** on the host's always-on I2C bus
  (**I2C1** on the CardputerZero).
- **Hard invariant:** the EEPROM MUST be reachable independent of the top-slot USB mux.
  It must never sit behind the pins that get muxed (CardputerZero pins 1/3). This is the
  whole reason auto-bring-up works: the host reads "I am a USB cap, flip me" over I2C
  *before* USB exists.

## Byte layout — fixed 32-byte header (one sequential read)

| Off | Size | Field | Notes |
|-----|------|-------|-------|
| 0   | 4    | magic | ASCII `"MCAP"` (4D 43 41 50) |
| 4   | 1    | format_version | `1` |
| 5   | 1    | header_len | `32` |
| 6   | 2    | vendor_id | u16 LE, from the registry |
| 8   | 2    | product_id | u16 LE, vendor-scoped |
| 10  | 1    | board_rev | hardware revision |
| 11  | 1    | flags_schema | meaning-version of the two flag words (`1`) |
| 12  | 4    | feature_flags | u16/u32 LE bitfield, what the Cap *can do* |
| 16  | 4    | host_flags | u32 LE bitfield, what the host must *do* to wake it |
| 20  | 8    | unit_serial | per-unit; for a full UUID use TLV type `0x01` |
| 28  | 2    | tlv_len | u16 LE, bytes of TLV following the header |
| 30  | 2    | crc16 | u16 LE, CRC-16/CCITT-FALSE over bytes 0..29 |

I2C EEPROM **reads** are not page-limited, so the header (and TLV) can be read in one
sequential read. Only writes are bound to the 32-byte page.

## feature_flags (what the Cap can do)

| Bit | Name | Meaning |
|-----|------|---------|
| 0 | wifi_2g4 | 2.4 GHz Wi-Fi |
| 1 | wifi_5g  | 5 GHz Wi-Fi |
| 2 | wifi_6g  | 6 GHz Wi-Fi (6E) |
| 3 | bt       | Bluetooth / BLE |
| 4 | gnss     | GNSS receiver |
| 5 | pps      | 1PPS output present |
| 6 | cc1101   | sub-GHz CC1101 |
| 7 | nrf24    | nRF24 |
| 8 | rtc      | battery/supercap-backed RTC |
| 9 | sdr      | SDR front-end |
| 10..31 | reserved | zero |

## host_flags (what the host must do to bring it up — SKU-less)

| Bit | Name | Host action |
|-----|------|-------------|
| 0 | needs_usb_mux | flip the top-slot mux to USB. **CardputerZero: runtime, no reboot** — write `1` to `/sys/class/leds/ext_usb_gpio_fun/brightness` (pins 1/3 → USB, enumerates immediately) |
| 1 | needs_uart_rfu0 | expect data/GNSS on `/dev/ttyRFU0` |
| 2 | needs_pps_g22 | enable `dtoverlay=pps-gpio,gpiopin=22` |
| 3 | needs_spi0_1 | device on `spi0.1` (CC1101 convention) |
| 4 | needs_i2c1 | uses I2C1 beyond this EEPROM |
| 5 | needs_persistent_boot_setup | bring-up requires a boot-config/overlay step (reboot), not just a runtime toggle |
| 6 | has_ext5v_reset | `ext_5v_out` fast-discharge cold-reset is wired and usable for radio recovery |
| 7..31 | reserved | zero |

A host reads the EEPROM, applies the `host_flags` it understands (flip USB mux, add the
PPS overlay, etc.), then lights up features by `feature_flags`. A Cap that does not set
`needs_usb_mux` is never forced into USB mode: everything is opt-in per-Cap.

## TLV block (optional, from offset 32, `tlv_len` bytes)

`[type:u8][len:u8][value:len] ...`  New fields never break old parsers: unknown types are
skipped. Reserved types:

| Type | Meaning |
|------|---------|
| 0x00 | end / padding |
| 0x01 | uuid (16 bytes) |
| 0x02 | vendor name (UTF-8) |
| 0x03 | product name (UTF-8) |
| 0x04 | gnss_baud (u32 LE) hint |
| 0xFF | crc16 (u16 LE) of the TLV bytes before it |

## CRC

CRC-16/CCITT-FALSE: poly `0x1021`, init `0xFFFF`, no reflection, xorout `0x0000`.
A reader rejects the EEPROM if magic or CRC fails (treat as "no Cap").

## Registry

Vendor/product/flag allocations are the single source of truth in `cap_id.json`
(and mirrored in `cap_id.h` / `cap_id.py`). Vendors request an id by PR against that file,
so every firmware pulls the same table. `0x0000` and `0xFFFF` are reserved/invalid.
