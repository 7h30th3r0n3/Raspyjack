"""
CC1101 Sub-GHz transceiver driver for CardputerZero Cap HAT.

Hardware: TI CC1101 on SPI0.1, ST25R3916 NFC on SPI0.2 (separate driver).
Power:    ext_5v_out LED class + GPIO26 output HIGH.
Pins:     GDO0=GPIO15 (packet ready), RF_SW0=GPIO14 (antenna band select).

Usage:
    from payloads._cc1101_driver import CC1101

    radio = CC1101()
    if not radio.open():
        print("CC1101 not found")
    radio.set_frequency(433.92)
    radio.start_rx()
    pkt = radio.read_packet(timeout=2.0)
    radio.close()
"""

import os
import time
import struct
import threading

try:
    import spidev
    SPIDEV_OK = True
except ImportError:
    spidev = None
    SPIDEV_OK = False

try:
    import gpiod
    # These drivers use the libgpiod v2 API (LineSettings / request_lines).
    # Raspberry Pi OS Bookworm ships python3-libgpiod 1.x: treat it as absent.
    if not hasattr(gpiod, "LineSettings"):
        raise ImportError("libgpiod v2 API required")
    GPIOD_OK = True
except ImportError:
    gpiod = None
    GPIOD_OK = False


def _busy_wait_us(us):
    end = time.monotonic_ns() + int(us * 1000)
    while time.monotonic_ns() < end:
        pass

# CC1101 SPI command strobes
SRES = 0x30
SRX = 0x34
STX = 0x35
SIDLE = 0x36
SFRX = 0x3A
SFTX = 0x3B
SNOP = 0x3D

# CC1101 status registers (read with burst bit 0xC0)
REG_PARTNUM = 0x30
REG_VERSION = 0x31
REG_FREQEST = 0x32
REG_RSSI = 0x34
REG_MARCSTATE = 0x35
REG_PKTSTATUS = 0x38
REG_RXBYTES = 0x3B
REG_TXBYTES = 0x3A

# CC1101 config registers
REG_IOCFG2 = 0x00
REG_IOCFG1 = 0x01
REG_IOCFG0 = 0x02
REG_FIFOTHR = 0x03
REG_SYNC1 = 0x04
REG_SYNC0 = 0x05
REG_PKTLEN = 0x06
REG_PKTCTRL1 = 0x07
REG_PKTCTRL0 = 0x08
REG_ADDR = 0x09
REG_CHANNR = 0x0A
REG_FSCTRL1 = 0x0B
REG_FSCTRL0 = 0x0C
REG_FREQ2 = 0x0D
REG_FREQ1 = 0x0E
REG_FREQ0 = 0x0F
REG_MDMCFG4 = 0x10
REG_MDMCFG3 = 0x11
REG_MDMCFG2 = 0x12
REG_MDMCFG1 = 0x13
REG_MDMCFG0 = 0x14
REG_DEVIATN = 0x15
REG_MCSM2 = 0x16
REG_MCSM1 = 0x17
REG_MCSM0 = 0x18
REG_FOCCFG = 0x19
REG_BSCFG = 0x1A
REG_AGCCTRL2 = 0x1B
REG_AGCCTRL1 = 0x1C
REG_AGCCTRL0 = 0x1D
REG_FREND1 = 0x21
REG_FREND0 = 0x22
REG_FSCAL3 = 0x23
REG_FSCAL2 = 0x24
REG_FSCAL1 = 0x25
REG_FSCAL0 = 0x26
REG_TEST2 = 0x2C
REG_TEST1 = 0x2D
REG_TEST0 = 0x2E

FIFO_ADDR = 0x3F
PA_TABLE = 0x3E

MARCSTATE_IDLE = 0x01
MARCSTATE_RX = 0x0D
MARCSTATE_TX = 0x13
MARCSTATE_RXFIFO_OVERFLOW = 0x11
MARCSTATE_TXFIFO_UNDERFLOW = 0x16

FOSC = 26_000_000

# Pre-computed radio profiles: (name, register_patch_dict)
# Each profile sets modulation, data rate, bandwidth, deviation.
PROFILES = {
    "2fsk_low": {
        "name": "2-FSK 1.2kbps",
        REG_MDMCFG4: 0xF5, REG_MDMCFG3: 0x83, REG_MDMCFG2: 0x00,
        REG_DEVIATN: 0x15,
        REG_AGCCTRL2: 0x03, REG_AGCCTRL1: 0x40, REG_AGCCTRL0: 0x91,
        REG_FOCCFG: 0x16, REG_BSCFG: 0x6C,
    },
    "2fsk_mid": {
        "name": "2-FSK 38.4kbps",
        REG_MDMCFG4: 0xCA, REG_MDMCFG3: 0x83, REG_MDMCFG2: 0x00,
        REG_DEVIATN: 0x34,
        REG_AGCCTRL2: 0x43, REG_AGCCTRL1: 0x40, REG_AGCCTRL0: 0x91,
        REG_FOCCFG: 0x16, REG_BSCFG: 0x6C,
    },
    "ook_4k8": {
        "name": "OOK/ASK 4.8kbps",
        REG_MDMCFG4: 0x87, REG_MDMCFG3: 0x32, REG_MDMCFG2: 0x30,
        REG_DEVIATN: 0x00,
        REG_AGCCTRL2: 0x04, REG_AGCCTRL1: 0x00, REG_AGCCTRL0: 0x92,
        REG_FOCCFG: 0x16, REG_BSCFG: 0x6C,
        REG_FREND0: 0x11,
    },
    "gfsk_100k": {
        "name": "GFSK 100kbps",
        REG_MDMCFG4: 0x5B, REG_MDMCFG3: 0xF8, REG_MDMCFG2: 0x10,
        REG_DEVIATN: 0x47,
        REG_AGCCTRL2: 0xC7, REG_AGCCTRL1: 0x00, REG_AGCCTRL0: 0xB0,
        REG_FOCCFG: 0x1D, REG_BSCFG: 0x1C,
    },
}

# Default register config (after reset, then patched for packet mode)
_DEFAULT_CONFIG = {
    REG_IOCFG2: 0x29,
    REG_IOCFG0: 0x06,   # GDO0 = asserts on sync word, deasserts end of packet
    REG_FIFOTHR: 0x47,
    REG_SYNC1: 0xD3, REG_SYNC0: 0x91,
    REG_PKTLEN: 0x3D,   # max 61 bytes
    REG_PKTCTRL1: 0x04, # append status (RSSI+LQI+CRC_OK)
    REG_PKTCTRL0: 0x05, # variable length, CRC enabled, whitening
    REG_ADDR: 0x00,
    REG_CHANNR: 0x00,
    REG_FSCTRL1: 0x06,
    REG_FSCTRL0: 0x00,
    REG_MDMCFG1: 0x22,
    REG_MDMCFG0: 0xF8,
    REG_MCSM2: 0x07,
    REG_MCSM1: 0x30,   # CCA mode, stay in RX after packet, go to IDLE after TX
    REG_MCSM0: 0x18,
    REG_FREND1: 0x56,
    REG_FREND0: 0x10,
    REG_FSCAL3: 0xE9,
    REG_FSCAL2: 0x2A,
    REG_FSCAL1: 0x00,
    REG_FSCAL0: 0x1F,
    REG_TEST2: 0x81,
    REG_TEST1: 0x35,
    REG_TEST0: 0x09,
}

# PA table for ~+10 dBm at each band
_PA_TABLE_BY_BAND = {
    315: [0xC0],
    433: [0xC0],
    868: [0xC2],
    915: [0xC0],
}

# Antenna-path RF switch control. The Cap CC1101 has TWO SP3T switch lines:
#   RF_SW0 -> host GPIO14
#   RF_SW1 -> the CC1101's GDO2 pin (set via the IOCFG2 register, NOT a host GPIO)
# Datasheet truth table (RF_SW0, RF_SW1) -> band:
#   (0,1)=315MHz  (1,0)=433MHz  (1,1)=868/915MHz
# Driving GDO2 as a static level: IOCFG2=0x6F -> constant 1 (RF_SW1=1),
#                                 IOCFG2=0x2F -> constant 0 (RF_SW1=0).
# Without RF_SW1 control the antenna only reaches the 433 path, so 315 and
# 868/915 RX/TX are dead (verified on CardputerZero).
_RF_SW_BY_BAND = {       # RF_SW0 (GPIO14)
    315: 0,
    433: 1,
    868: 1,
    915: 1,
}
_RF_SW1_BY_BAND = {      # RF_SW1 (CC1101 GDO2 via IOCFG2)
    315: 1,
    433: 0,
    868: 1,
    915: 1,
}
_IOCFG2_SW1_HIGH = 0x6F  # GDO2 constant 1 -> RF_SW1 = 1
_IOCFG2_SW1_LOW = 0x2F   # GDO2 constant 0 -> RF_SW1 = 0


class CC1101:
    """CC1101 transceiver driver for CardputerZero Cap HAT."""

    def __init__(self, spi_bus=0, spi_cs=1, speed_hz=500000,
                 gpio_chip="/dev/gpiochip0", gdo0_line=15,
                 rf_sw0_line=14, power_line=26):
        self._spi_bus = spi_bus
        self._spi_cs = spi_cs
        self._speed = speed_hz
        self._gpio_chip_path = gpio_chip
        self._gdo0_line = gdo0_line
        self._rf_sw0_line = rf_sw0_line
        self._power_line = power_line

        self._spi = None
        self._gpio_req = None
        self._freq_mhz = 433.92
        self._profile = "2fsk_mid"
        self._opened = False
        self._lock = threading.Lock()
        # USB bridge (ESP32-S3) transport; None when running on the SPI HAT.
        self._transport = None
        self.is_usb = False

    def open(self):
        if self._opened:
            return True
        # Transport selection: RJ_CC1101_TRANSPORT = auto (default) | usb | spi
        mode = os.environ.get("RJ_CC1101_TRANSPORT", "auto").lower()
        if mode in ("auto", "usb"):
            if self._try_open_usb():
                return True
            if mode == "usb":
                return False
        # --- SPI HAT path (CardputerZero Cap HAT) ---
        if not SPIDEV_OK or not GPIOD_OK:
            return False
        try:
            self._power_on()
            time.sleep(0.3)
            self._spi = spidev.SpiDev()
            self._spi.open(self._spi_bus, self._spi_cs)
            self._spi.max_speed_hz = self._speed
            self._spi.mode = 0
            self._reset()
            time.sleep(0.05)
            ver = self._read_status(REG_VERSION)
            if ver == 0x00 or ver == 0xFF:
                self.close()
                return False
            self._apply_config()
            self.set_frequency(self._freq_mhz)
            self._opened = True
            return True
        except Exception:
            self.close()
            return False

    def _try_open_usb(self):
        """Probe for the ESP32-S3 USB bridge; wire it up as self._spi if found."""
        try:
            from payloads import _cc1101_usb as usbmod
        except Exception:
            try:
                import _cc1101_usb as usbmod  # when payloads/ is on sys.path
            except Exception:
                return False
        try:
            link = usbmod.detect()
        except Exception:
            link = None
        if link is None:
            return False
        self._transport = link
        self._spi = link            # duck-typed: provides xfer2()
        self.is_usb = True
        try:
            link.power(1)
            time.sleep(0.05)
        except Exception:
            pass
        try:
            self._reset()
            time.sleep(0.05)
            ver = self._read_status(REG_VERSION)
            if ver in (0x00, 0xFF):
                self.close()
                return False
            self._apply_config()
            self.set_frequency(self._freq_mhz)
            self._opened = True
            return True
        except Exception:
            self.close()
            return False

    def close(self):
        self._opened = False
        if self.is_usb:
            if self._transport:
                try:
                    self._strobe(SIDLE)
                except Exception:
                    pass
                try:
                    self._transport.power(0)
                except Exception:
                    pass
                try:
                    self._transport.close()
                except Exception:
                    pass
            self._transport = None
            self._spi = None
            self.is_usb = False
            return
        if self._spi:
            try:
                self._strobe(SIDLE)
            except Exception:
                pass
            try:
                self._spi.close()
            except Exception:
                pass
            self._spi = None
        self._power_off()

    def _power_on(self):
        ext5v = "/sys/class/leds/ext_5v_out/brightness"
        if not os.path.exists(ext5v):
            return
        try:
            with open(ext5v, "w") as f:
                f.write("1")
        except Exception:
            pass
        try:
            chip = gpiod.Chip(self._gpio_chip_path)
            config = gpiod.LineSettings(
                direction=gpiod.line.Direction.OUTPUT,
                output_value=gpiod.line.Value.ACTIVE,
            )
            self._gpio_req = chip.request_lines(
                config={self._power_line: config, self._rf_sw0_line: config},
                consumer="raspyjack-cc1101",
            )
        except Exception:
            pass

    def _power_off(self):
        if self._gpio_req:
            try:
                self._gpio_req.release()
            except Exception:
                pass
            self._gpio_req = None

    def _set_rf_switch(self, band_mhz):
        band = int(band_mhz)
        for b in (315, 433, 868, 915):
            if abs(band - b) < 50:
                val = _RF_SW_BY_BAND[b]
                sw1 = _RF_SW1_BY_BAND[b]
                break
        else:
            val = 0
            sw1 = 0
        # RF_SW1 is wired to the CC1101 GDO2 pin -> set it via IOCFG2 so the
        # antenna reaches the correct band filter. Done via _write_reg so it
        # applies to both the native-SPI and USB-bridge transports. Without this
        # only the 433 path is selectable and 315 / 868 / 915 are isolated.
        try:
            self._write_reg(REG_IOCFG2,
                            _IOCFG2_SW1_HIGH if sw1 else _IOCFG2_SW1_LOW)
        except Exception:
            pass
        if self.is_usb:
            try:
                self._transport.rf_switch(val)
            except Exception:
                pass
            return
        if self._gpio_req:
            try:
                lv = gpiod.line.Value.ACTIVE if val else gpiod.line.Value.INACTIVE
                self._gpio_req.set_value(self._rf_sw0_line, lv)
            except Exception:
                pass

    def _strobe(self, cmd):
        with self._lock:
            r = self._spi.xfer2([cmd])
            return r[0] if r else 0

    def _write_reg(self, addr, value):
        with self._lock:
            self._spi.xfer2([addr, value])

    def _read_reg(self, addr):
        with self._lock:
            r = self._spi.xfer2([addr | 0x80, 0x00])
            return r[1]

    def _read_status(self, addr):
        with self._lock:
            r = self._spi.xfer2([addr | 0xC0, 0x00])
            return r[1]

    def _write_burst(self, addr, data):
        with self._lock:
            self._spi.xfer2([addr | 0x40] + list(data))

    def _read_burst(self, addr, length):
        with self._lock:
            r = self._spi.xfer2([addr | 0xC0] + [0x00] * length)
            return r[1:]

    def _reset(self):
        self._strobe(SRES)
        time.sleep(0.01)

    def _apply_config(self):
        for reg, val in _DEFAULT_CONFIG.items():
            self._write_reg(reg, val)
        profile = PROFILES.get(self._profile, PROFILES["2fsk_mid"])
        for reg, val in profile.items():
            if isinstance(reg, int):
                self._write_reg(reg, val)

    def _set_pa_table(self, band_mhz):
        band = int(band_mhz)
        for b in (315, 433, 868, 915):
            if abs(band - b) < 50:
                pa = _PA_TABLE_BY_BAND[b]
                break
        else:
            pa = [0xC0]
        self._write_burst(PA_TABLE, pa)

    # -- Public API --

    def set_profile(self, name):
        if name not in PROFILES:
            return False
        self._profile = name
        if self._opened:
            self._strobe(SIDLE)
            profile = PROFILES[name]
            for reg, val in profile.items():
                if isinstance(reg, int):
                    self._write_reg(reg, val)
        return True

    def set_frequency(self, freq_mhz):
        self._freq_mhz = freq_mhz
        freq_hz = int(freq_mhz * 1_000_000)
        freq_word = int(freq_hz * (2**16) / FOSC)
        self._write_reg(REG_FREQ2, (freq_word >> 16) & 0xFF)
        self._write_reg(REG_FREQ1, (freq_word >> 8) & 0xFF)
        self._write_reg(REG_FREQ0, freq_word & 0xFF)
        self._set_rf_switch(freq_mhz)
        self._set_pa_table(freq_mhz)

    def get_frequency(self):
        return self._freq_mhz

    def idle(self):
        self._strobe(SIDLE)

    def start_rx(self):
        self._strobe(SIDLE)
        self._strobe(SFRX)
        self._strobe(SRX)

    def start_tx(self):
        self._strobe(STX)

    def get_rssi(self):
        raw = self._read_status(REG_RSSI)
        if raw >= 128:
            rssi = (raw - 256) / 2.0 - 74
        else:
            rssi = raw / 2.0 - 74
        return rssi

    def get_marcstate(self):
        return self._read_status(REG_MARCSTATE) & 0x1F

    def get_version(self):
        return self._read_status(REG_VERSION)

    def read_packet(self, timeout=2.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            state = self.get_marcstate()
            if state == MARCSTATE_RXFIFO_OVERFLOW:
                self._strobe(SFRX)
                self._strobe(SRX)
                continue
            rxbytes = self._read_status(REG_RXBYTES)
            if rxbytes & 0x7F:
                pkt_len = self._read_reg(FIFO_ADDR)
                if pkt_len == 0 or pkt_len > 61:
                    self._strobe(SFRX)
                    self._strobe(SRX)
                    continue
                data = self._read_burst(FIFO_ADDR, pkt_len + 2)
                payload = bytes(data[:pkt_len])
                rssi_raw = data[pkt_len]
                lqi_crc = data[pkt_len + 1]
                crc_ok = bool(lqi_crc & 0x80)
                lqi = lqi_crc & 0x7F
                if rssi_raw >= 128:
                    rssi = (rssi_raw - 256) / 2.0 - 74
                else:
                    rssi = rssi_raw / 2.0 - 74
                if state != MARCSTATE_RX:
                    self._strobe(SRX)
                return {
                    "data": payload,
                    "rssi": rssi,
                    "lqi": lqi,
                    "crc_ok": crc_ok,
                    "length": pkt_len,
                }
            time.sleep(0.01)
        return None

    def send_packet(self, data):
        if len(data) > 61:
            data = data[:61]
        self._strobe(SIDLE)
        self._strobe(SFTX)
        self._write_burst(FIFO_ADDR, [len(data)] + list(data))
        self._strobe(STX)
        deadline = time.time() + 2.0
        while time.time() < deadline:
            state = self.get_marcstate()
            if state == MARCSTATE_IDLE or state == MARCSTATE_RX:
                return True
            if state == MARCSTATE_TXFIFO_UNDERFLOW:
                self._strobe(SFTX)
                return False
            time.sleep(0.005)
        return False

    def set_raw_rx(self, for_capture=False):
        self._strobe(SIDLE)
        self._write_reg(REG_IOCFG0, 0x0D)  # GDO0 = serial data output
        self._write_reg(REG_PKTCTRL0, 0x32)  # async serial, infinite length
        self._write_reg(REG_MDMCFG2, self._read_reg(REG_MDMCFG2) & 0xF8)  # sync off
        if for_capture:
            # Use fixed OOK threshold to suppress noise on idle channel
            # AGCCTRL2[6:5]=00 (reduce max DVGA gain)
            # AGCCTRL2[2:0]=011 (MAGN_TARGET=33dB)
            self._write_reg(0x1B, 0x03)  # AGCCTRL2: low max gain, MAGN=33dB
            self._write_reg(0x1C, 0x00)  # AGCCTRL1: no carrier sense
            self._write_reg(0x1D, 0xB2)  # AGCCTRL0: OOK fixed threshold, FILTER=16
        self._strobe(SFRX)
        self._strobe(SRX)

    def capture_raw(self, duration_s=1.0, rssi_gate=True, rssi_threshold=-50.0,
                    silence_s=0.5):
        """Capture raw OOK edges as a signed-µs pulse list (+ = high/carrier,
        - = low). Works transparently over the USB bridge (device-side RMT/ISR
        timing) and the SPI HAT (gpiod edge timestamps). Call set_raw_rx()
        first to put the CC1101 into async-serial mode.
        """
        # RSSI gating: only capture once a signal is above threshold.
        if rssi_gate:
            deadline = time.time() + duration_s
            while time.time() < deadline:
                try:
                    if self.get_rssi() > rssi_threshold:
                        break
                except Exception:
                    break
                time.sleep(0.005)
            else:
                return []

        if self.is_usb:
            try:
                return self._transport.rx_raw(
                    duration_s=duration_s, idle_us=int(silence_s * 1_000_000))
            except Exception:
                return []

        # --- SPI HAT path: timestamp GDO0 edges via gpiod ---
        if not GPIOD_OK:
            return []
        pulses = []
        try:
            chip = gpiod.Chip(self._gpio_chip_path)
            cfg = gpiod.LineSettings(
                direction=gpiod.line.Direction.INPUT,
                edge_detection=gpiod.line.Edge.BOTH,
            )
            req = chip.request_lines(
                config={self._gdo0_line: cfg}, consumer="cc1101-raw")
        except Exception:
            return pulses
        last_time = time.monotonic_ns()
        last_level = False
        last_edge = time.time()
        deadline = time.time() + duration_s
        try:
            while time.time() < deadline:
                if req.wait_edge_events(timeout=0.05):
                    for ev in req.read_edge_events():
                        now_ns = ev.timestamp_ns
                        dur_us = (now_ns - last_time) / 1000
                        if 50 < dur_us < 200000:
                            pulses.append(int(dur_us) if last_level else -int(dur_us))
                            last_edge = time.time()
                        last_level = ev.event_type == gpiod.EdgeEvent.Type.RISING_EDGE
                        last_time = now_ns
                if time.time() - last_edge > silence_s:
                    break
        except Exception:
            pass
        finally:
            try:
                req.release()
            except Exception:
                pass
        return pulses

    def send_raw_pulses(self, pulses, repeat=1, te_us=None):
        """Send raw OOK pulses via CC1101.

        Uses FIFO streaming for protocols with clean quantization (integer
        pulse ratios), falls back to Python gpiod async GPIO for protocols
        with non-integer ratios where FIFO quantization causes >5% error.
        Positive pulse = HIGH (carrier on), negative = LOW (carrier off).
        """
        if not pulses:
            return False

        pulses = list(pulses)
        if pulses[-1] > 0:
            pulses.append(-10000)
        elif abs(pulses[-1]) < 5000:
            pulses[-1] = -10000

        # USB bridge: timing is done on the ESP32 (RMT). Repeat is handled
        # device-side, so send a single frame + repeat count.
        if self.is_usb:
            try:
                return bool(self._transport.tx_raw(pulses, repeat=max(1, int(repeat))))
            except Exception:
                return False

        if repeat > 1:
            frame = list(pulses)
            for _ in range(repeat - 1):
                if frame[0] < 0:
                    pulses.append(100)
                    pulses.append(-100)
                pulses.extend(frame)
            repeat = 1

        if te_us is None:
            durs = [abs(p) for p in pulses if abs(p) < 50000]
            te_us = min(durs) if durs else 320
            te_us = max(100, min(te_us, 2000))

        max_err = 0
        for p in pulses:
            if abs(p) >= 50000:
                continue
            slots = max(1, round(abs(p) / te_us))
            actual = slots * te_us
            err = abs(abs(p) - actual) / abs(p) if p != 0 else 0
            if err > max_err:
                max_err = err
        ok = self._send_pulses_native(pulses, repeat)
        if ok:
            return True
        if GPIOD_OK:
            return self._send_pulses_gpiod(pulses, repeat)

        te_slots = []
        for pulse in pulses:
            dur = abs(pulse)
            slots = max(1, round(dur / te_us))
            is_high = pulse > 0
            te_slots.extend([1 if is_high else 0] * slots)

        if repeat > 1 and te_slots and te_slots[0] == 0 and te_slots[-1] == 0:
            sep = [1] + [0] * max(1, round(100 / te_us))
            all_slots = []
            for r in range(repeat):
                all_slots.extend(te_slots)
                if r < repeat - 1:
                    all_slots.extend(sep)
        else:
            all_slots = te_slots * repeat
        while len(all_slots) % 8 != 0:
            all_slots.append(0)
        tx_bytes = []
        for i in range(0, len(all_slots), 8):
            byte = 0
            for j in range(8):
                byte = (byte << 1) | all_slots[i + j]
            tx_bytes.append(byte)

        self._strobe(SIDLE)
        saved_mdm4 = self._read_reg(REG_MDMCFG4)
        saved_mdm3 = self._read_reg(REG_MDMCFG3)
        saved_mdm2 = self._read_reg(REG_MDMCFG2)
        saved_pktctrl = self._read_reg(REG_PKTCTRL0)
        saved_pktlen = self._read_reg(0x06)
        saved_frend0 = self._read_reg(0x22)
        saved_iocfg0 = self._read_reg(REG_IOCFG0)

        fosc = 26_000_000
        target_rate = 1_000_000 / te_us
        best_e, best_m, best_err = 0, 0, 1e9
        for e in range(13):
            m_f = (target_rate * (2**28) / (fosc * (2**e))) - 256
            m = max(0, min(255, round(m_f)))
            actual = (256 + m) * (2**e) * fosc / (2**28)
            err = abs(actual - target_rate)
            if err < best_err:
                best_e, best_m, best_err = e, m, err

        self._write_reg(REG_MDMCFG4, (saved_mdm4 & 0xF0) | (best_e & 0x0F))
        self._write_reg(REG_MDMCFG3, best_m)
        self._write_reg(REG_MDMCFG2, 0x30)  # OOK, no sync
        self._write_reg(REG_PKTCTRL0, 0x02)  # infinite packet length
        self._write_reg(0x22, 0x11)  # FREND0: PA_POWER=1
        self._write_burst(0x3E, [0x00, 0xC0, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00])
        self._write_reg(REG_IOCFG0, 0x02)  # GDO0 = TX FIFO below threshold

        try:
            self._strobe(SFTX)
            first_chunk = tx_bytes[:61]
            self._write_burst(FIFO_ADDR, first_chunk)
            self._strobe(STX)
            pos = len(first_chunk)

            while pos < len(tx_bytes):
                state = self.get_marcstate()
                if state == MARCSTATE_TXFIFO_UNDERFLOW:
                    self._strobe(SFTX)
                    break
                txbytes_free = 64 - (self._read_status(0xFA) & 0x7F)
                if txbytes_free >= 32:
                    chunk_size = min(32, len(tx_bytes) - pos)
                    self._write_burst(FIFO_ADDR, tx_bytes[pos:pos + chunk_size])
                    pos += chunk_size
                else:
                    time.sleep(0.0002)

            deadline = time.time() + 5.0
            while time.time() < deadline:
                state = self.get_marcstate()
                if state == MARCSTATE_IDLE or state == MARCSTATE_TXFIFO_UNDERFLOW:
                    break
                time.sleep(0.001)
            return True
        except Exception:
            return False
        finally:
            self._strobe(SIDLE)
            self._write_reg(REG_MDMCFG4, saved_mdm4)
            self._write_reg(REG_MDMCFG3, saved_mdm3)
            self._write_reg(REG_MDMCFG2, saved_mdm2)
            self._write_reg(REG_PKTCTRL0, saved_pktctrl)
            self._write_reg(0x06, saved_pktlen)
            self._write_reg(0x22, saved_frend0)
            self._write_reg(REG_IOCFG0, saved_iocfg0)

    def _send_pulses_native(self, pulses, repeat):
        """Send via cc1101_tx C binary (µs-precise libgpiod bitbang)."""
        import shutil, subprocess
        tx_bin = shutil.which("cc1101_tx")
        if not tx_bin:
            return False
        self._strobe(SIDLE)
        saved_iocfg0 = self._read_reg(REG_IOCFG0)
        saved_mdm2 = self._read_reg(REG_MDMCFG2)
        saved_pktctrl = self._read_reg(REG_PKTCTRL0)
        saved_frend0 = self._read_reg(0x22)
        self._write_reg(REG_IOCFG0, 0x2E)
        self._write_reg(REG_MDMCFG2, 0x30)
        self._write_reg(REG_PKTCTRL0, 0x32)
        self._write_reg(0x22, 0x11)
        self._write_burst(0x3E, [0x00, 0xC0, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00])
        try:
            self._strobe(STX)
            time.sleep(0.001)
            pulse_str = "\n".join(str(p) for p in pulses) + "\n---\n"
            proc = subprocess.run(
                [tx_bin, str(repeat)],
                input=pulse_str, capture_output=True, text=True, timeout=30,
            )
            return proc.returncode == 0
        except Exception:
            return False
        finally:
            self._strobe(SIDLE)
            self._write_reg(REG_IOCFG0, saved_iocfg0)
            self._write_reg(REG_MDMCFG2, saved_mdm2)
            self._write_reg(REG_PKTCTRL0, saved_pktctrl)
            self._write_reg(0x22, saved_frend0)

    def _send_pulses_gpiod(self, pulses, repeat):
        """Send via Python gpiod async GPIO (for non-integer TE ratios)."""
        self._strobe(SIDLE)
        saved_iocfg0 = self._read_reg(REG_IOCFG0)
        saved_mdm2 = self._read_reg(REG_MDMCFG2)
        saved_pktctrl = self._read_reg(REG_PKTCTRL0)
        saved_frend0 = self._read_reg(0x22)

        self._write_reg(REG_IOCFG0, 0x2E)
        self._write_reg(REG_MDMCFG2, 0x30)
        self._write_reg(REG_PKTCTRL0, 0x32)
        self._write_reg(0x22, 0x11)
        self._write_burst(0x3E, [0x00, 0xC0, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00])

        gdo0_req = None
        try:
            self._strobe(STX)
            time.sleep(0.001)
            chip = gpiod.Chip(self._gpio_chip_path)
            cfg = gpiod.LineSettings(
                direction=gpiod.line.Direction.OUTPUT,
                output_value=gpiod.line.Value.INACTIVE,
            )
            gdo0_req = chip.request_lines(
                config={self._gdo0_line: cfg}, consumer="cc1101-tx",
            )
            for _ in range(repeat):
                for pulse in pulses:
                    dur_us = abs(pulse)
                    val = gpiod.line.Value.ACTIVE if pulse > 0 else gpiod.line.Value.INACTIVE
                    gdo0_req.set_value(self._gdo0_line, val)
                    if dur_us >= 1000:
                        time.sleep(dur_us / 1_000_000)
                    else:
                        end = time.monotonic_ns() + dur_us * 1000
                        while time.monotonic_ns() < end:
                            pass
                gdo0_req.set_value(self._gdo0_line, gpiod.line.Value.INACTIVE)
                time.sleep(0.001)
            return True
        except Exception:
            return False
        finally:
            if gdo0_req:
                gdo0_req.set_value(self._gdo0_line, gpiod.line.Value.INACTIVE)
                gdo0_req.release()
            self._strobe(SIDLE)
            self._write_reg(REG_IOCFG0, saved_iocfg0)
            self._write_reg(REG_MDMCFG2, saved_mdm2)
            self._write_reg(REG_PKTCTRL0, saved_pktctrl)
            self._write_reg(0x22, saved_frend0)

    def set_packet_rx(self):
        self._strobe(SIDLE)
        self._write_reg(REG_IOCFG0, 0x06)
        self._write_reg(REG_PKTCTRL0, 0x05)
        self._strobe(SFRX)
        self._strobe(SRX)

    def detect_hat():
        if not SPIDEV_OK:
            return False
        if not os.path.exists("/dev/spidev0.1"):
            return False
        ext5v = "/sys/class/leds/ext_5v_out/brightness"
        if not os.path.exists(ext5v):
            return False
        req = None
        spi = None
        try:
            with open(ext5v, "w") as f:
                f.write("1")
            time.sleep(0.1)
            if GPIOD_OK:
                chip = gpiod.Chip("/dev/gpiochip0")
                config = gpiod.LineSettings(
                    direction=gpiod.line.Direction.OUTPUT,
                    output_value=gpiod.line.Value.ACTIVE,
                )
                req = chip.request_lines(config={26: config}, consumer="cc1101-detect")
                time.sleep(0.15)
            spi = spidev.SpiDev()
            spi.open(0, 1)
            spi.max_speed_hz = 500000
            spi.mode = 0
            spi.xfer2([SRES])
            time.sleep(0.01)
            r = spi.xfer2([REG_VERSION | 0xC0, 0x00])
            return r[1] not in (0x00, 0xFF)
        except Exception:
            return False
        finally:
            if spi is not None:
                try:
                    spi.close()
                except Exception:
                    pass
            if req is not None:
                try:
                    req.release()
                except Exception:
                    pass
    detect_hat = staticmethod(detect_hat)
