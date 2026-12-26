# SYNC-2W v4 Raspberry Pi / CardputerZero Host Bridge (`host/rpi_sync2w`)

MIT-licensed, zero-dependency host bridge that turns the two bare top-header GPIOs on **CardputerZero** (`BCM7` / `BCM22`) into a transparent, high-throughput POSIX virtual serial port (`/run/ttySCOUT0`) for **`Scout Cap v1.0`** running `esp32-c5-companion` — with **no external USB cable**, **no kernel-version lock**, and **no need to disable Raspberry Pi audio (`dtparam=audio=off`)**.

## Why SYNC-2W v4?

On CardputerZero's 14-pin top header:
- `EXT #12/#14` (`BCM14/15`, `/dev/serial0`) is the only hardware UART and is dedicated to the onboard LNA GNSS receiver (`115200 8N1`).
- `EXT #13/#5` (`BCM7/22`) connects to ESP32-C5 `GPIO6/GPIO7` (`1 kΩ` series resistors on both lines) and has no hardware UART mux.
- Using `rpi-fw-uart` (`/dev/ttyRFU0`) caps payload throughput at `<= 420 B/s` (32-slot VPU RX ring polled every 50 ms) and conflicts with onboard audio.

`SYNC-2W v4` keeps `Scout Cap v1.0` in standard `115200 8N1 UART1 + QUIET_HIZ` at boot (100% compatible with Cardputer-ADV), then upgrades the link on demand via `#SYNC2W,1*7F` to a **100% clock-synchronous hardware half-duplex** transport backed by ESP32-C5's `GPSPI2` non-DMA Mode 1 (`CPOL=0, CPHA=1`) slave engine and `PCNT` Level-3 IRAM falling-edge counter (`3`-cycle `75 ns` APB glitch filter):
- **Zero Software Edge Timing / Zero PWM (`ver=4`)**: Eliminates GPIO edge ISRs and pulse-width modulation completely, making both uplink and downlink immune to Linux non-RT scheduler preemption and ESP32-C5 Wi-Fi 6 + NimBLE (`ble=1`) radio interrupt bursts.
- **4-Phase Hardware Transaction**:
  1. **Phase 1 `UPLINK_TX` (`505` clocks, C5→Pi)**: Fixed `63 B` CRC-16/CCITT frame (`0xA5`, `(4<<4)|flags`, `tx_seq`, `rx_ack_seq`, `len 0..56`, `payload[56]`, `CRC16_BE`) + `Byte63=0x00` locking `SDIO=LOW` (`BUSY=0`) on clock `505` (all-zero floating-low reads are deterministically rejected).
  2. **Phase 2 `TOKEN_RX` (`16` clocks, Pi→C5)**: `2 B` CRC-7 (`poly=0x09`) control token (`ACK_NEXT`, `NACK_RETRY`, `REQ_DL_ACK`, `REQ_DL_NACK`, `EXIT_TO_UART [seq_lo5=0x15]`) with Bit 15 `= 1` Pre-Tri-State.
  3. **Phase 3 `DL_GRANT` (`17` clocks, C5→Pi)**: `2 B` complement-protected grant (`0x40 | (rx_ready<<5) | (tx_seq&0x1F)`, `~B0`) + `BUSY=0`; `rx_ready=0` provides deadlock-free online `512 B` `RX_FULL` backpressure.
  4. **Phase 4 `DOWNLINK_RX` (`504` clocks, Pi→C5)**: `63 B` zero-prefilled downlink (`0x5A`, `dl_seq`, `len 0..57`, `payload[57]`, `CRC16_BE`, `((~dl_seq)<<1)|0x01`), leaving `W15.Byte63=0x00` untouched.
- **Zero-Contention Static Turnaround & BCM2837 APB Barriers**: ESP32-C5 (`GPIO7` `DRIVE_CAP_0` + pull-up) and Raspberry Pi (`BCM22` `GPPUD=2` pull-up) signal `RX_READY=1` purely by releasing `SDIO` to `INPUT` (`2 µs` high recheck before driving; Pre-Tri-State before the final clock falling edge), and flush every BCM2837 `GPSET0/GPCLR0/GPFSEL` write with a `REG_GPLEV0` read barrier so 4-core AXI-to-APB write merging never collapses clock pulses.

| Backend | Build Step | CardputerZero `SYNC-2W v4` Silicon Benchmark (`Linux 6.18.39+rpt-rpi-v8` + `ble=1`) | Reliability & Self-Healing | Dependencies |
| :--- | :--- | :--- | :--- | :--- |
| **Single-File C** (`sync2w_fast.c` / `--backend c`) | 1 `cc` command | **`56.66 KB/s`** wire rate at `1.25 MHz` (`--half-period-ns 400` default) / **`45.49 KB/s`** at `1 MHz` (`500 ns`) | **`10,000 / 10,000` full-duplex frames `0` CRC errors, `0` timeouts** under concurrent Wi-Fi 6 + `ble=1` + 4-core CPU load | Pure POSIX `libc` only |
| **Pure Python `mmap`** (`scout_sync2w.py --backend python`) | Zero build | Full `SYNC-2W v4` 4-phase protocol (`57 B` DL chunks, `GPPUD=2` pull-up + `REG_GPLEV0` APB barriers) | Zero-compile fallback; `250 ms` intra-frame stall self-healing + `30 s` watchdog | Python 3.9+ stdlib only |

All 5 coexisting protocols (`Quartermaster v1`, `C5+`, `Evil`, `M5PORKCHOP`, `Marauder-Lite`) pass through `/run/ttySCOUT0` transparently.

---

## Hardware Pin Map & Safety Guards

| CardputerZero Top Header | Raspberry Pi BCM | `Scout Cap v1.0` ESP32-C5 | Direction / Policy |
| :---: | :---: | :---: | :--- |
| `EXT #13` | **`BCM7`** | `GPIO6` (`UART1 RX` / `FSPICLK_IN` + `PCNT`) | Host → C5 (`115200` wake TX + `SYNC-2W v4` `CLK`; released to `INPUT` on exit) |
| `EXT #5` | **`BCM22`** | `GPIO7` (`UART1 TX` / `FSPIQ_OUT` + `FSPID_IN`) | Half-duplex `SDIO` (`1 kΩ` series + dual pull-ups + Pre-Tri-State; released to `INPUT` on exit) |
| `EXT #3` | **`BCM23`** | NC / Legacy Reset | **Hard C-01 lock: ALWAYS `INPUT`, NEVER driven** |
| `EXT #12` / `#14` | `BCM14` / `BCM15` | GNSS UART (`/dev/serial0`) | Untouched (blocked from selection by default) |

### Built-in Pre-Flight Safety Guards

Both Python and C backends refuse to touch GPIO unless all guards pass:
1. **`--require-cm0` Hardware Platform Guard (opt-in)**: Reads `/proc/device-tree/model` and fails closed unless it contains `Raspberry Pi Compute Module 0` (CardputerZero). Recommended for host daemons/launchers that embed `rpi_sync2w`.
2. **`/dev/spidev0.1` Process Occupancy Guard (always on)**: Scans `/proc/<pid>/fd/*` without opening the device and blocks startup if any process currently holds `/dev/spidev0.1` (which shares `BCM7` / `SPI0_CE1` with `SYNC-2W` `CLK`; `/dev/spidev0.0` used by the ST7789 LCD is untouched).
3. **`rpi-fw-uart` / `/dev/ttyRFU0` VPU Conflict Guard**: Scans `/dev/ttyRFU*`, `/proc/device-tree`, `/proc/modules`, and `/sys/bus/platform/drivers/rpi-fw-uart`. Passing `--unload-rfu` attempts `unbind` + `rmmod` and re-scans (fail-closed).
4. **`ext_usb_gpio_fun == 0` Guard**: Reads `/sys/class/leds/ext_usb_gpio_fun/brightness` (fail-closed if non-zero or unreadable unless `--enforce-ext-usb-zero` writes and verifies `0`).
5. **`--power-on-ext-5v` Shared 5V Rail Power-On (opt-in, never powers off on exit)**: When `/sys/class/leds/ext_5v_out/brightness` is `0`, transitions it `0 -> 1`, verifies readback `>= 1`, and waits `350 ms` for ESP32-C5 + LNA power-up (no extra wait if already `1`; fail-closed if missing/invalid/unwritable). **Exit paths NEVER write `0` to `ext_5v_out`** so the shared top-header LNA GNSS receiver stays powered.
6. **`BCM23 = INPUT` (`C-01`) Enforcement**: Rejects `BCM23` as `--clk-pin` or `--miso-pin`, enforces `GPFSEL2[11:9] == 0b000` upon `mmap("/dev/gpiomem")` and on exit, and restricts `GPSET0`/`GPCLR0` writes strictly to `clk_pin` and half-duplex `miso_pin` (`SDIO`).

---

## Quick Start on CardputerZero

```bash
echo 0 | sudo tee /sys/class/leds/ext_usb_gpio_fun/brightness
echo 1 | sudo tee /sys/class/leds/ext_5v_out/brightness

# 1. Pre-flight check (read-only)
python3 /path/to/esp32-c5-companion/host/rpi_sync2w/scout_sync2w.py --check-only

# 2. Build & self-test single-file C accelerator (recommended: 1.25 MHz default)
cc -O2 -Wall -Wextra -Werror \
  /path/to/esp32-c5-companion/host/rpi_sync2w/sync2w_fast.c \
  -o /path/to/esp32-c5-companion/host/rpi_sync2w/sync2w_fast
/path/to/esp32-c5-companion/host/rpi_sync2w/sync2w_fast --self-test

# 3. Launch C daemon (default 1.25 MHz --half-period-ns 400; optional --rt / --cpu 3)
sudo /path/to/esp32-c5-companion/host/rpi_sync2w/sync2w_fast \
  --require-cm0 --enforce-ext-usb-zero --power-on-ext-5v --pty /run/ttySCOUT0

# 4. Or launch pure-Python mmap fallback (zero build)
sudo python3 /path/to/esp32-c5-companion/host/rpi_sync2w/scout_sync2w.py \
  --backend python --require-cm0 --enforce-ext-usb-zero --power-on-ext-5v \
  --pty /run/ttySCOUT0

# 5. Host unit & cross-language parity tests (macOS / Linux)
python3 -m unittest discover -s /path/to/esp32-c5-companion/host/rpi_sync2w -v
```

---

## Clean Exit & Recovery

Sending `SIGINT` or `SIGTERM` clocks an authenticated `EXIT_TO_UART` CRC-7 token (`op=4, seq_lo5=0x15`) during Phase 2, immediately parking `GPSPI2` virtual `CS` + `PCNT`, restoring `115200 8N1 UART1 + QUIET_HIZ`, removing `/run/ttySCOUT0`, and releasing `BCM7` and `BCM22` to `INPUT` (with ESP32-C5's `250 ms` intra-frame stall resync and `30 s` inactivity watchdog as crash fallbacks).
