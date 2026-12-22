/* Cap-ID: shared I2C identity EEPROM for CardputerZero top-slot Caps.
 * Firmware-agnostic reference parser (C99, header-only). See CAP-ID-SPEC.md.
 *
 * Layout matches cap_id.py byte-for-byte. Read the 32-byte header (and any TLV)
 * from a 24C32 at 0x50 on the always-on I2C bus, then call cap_id_parse().
 */
#ifndef CAP_ID_H
#define CAP_ID_H

#include <stdint.h>
#include <stddef.h>
#include <string.h>

#define CAP_ID_MAGIC0 'M'
#define CAP_ID_MAGIC1 'C'
#define CAP_ID_MAGIC2 'A'
#define CAP_ID_MAGIC3 'P'
#define CAP_ID_FORMAT_VERSION 1
#define CAP_ID_FLAGS_SCHEMA   1
#define CAP_ID_HEADER_LEN     32
#define CAP_ID_I2C_ADDR       0x50

/* feature_flags: what the Cap can do */
#define CAP_FEAT_WIFI_2G4 (1u << 0)
#define CAP_FEAT_WIFI_5G  (1u << 1)
#define CAP_FEAT_WIFI_6G  (1u << 2)
#define CAP_FEAT_BT       (1u << 3)
#define CAP_FEAT_GNSS     (1u << 4)
#define CAP_FEAT_PPS      (1u << 5)
#define CAP_FEAT_CC1101   (1u << 6)
#define CAP_FEAT_NRF24    (1u << 7)
#define CAP_FEAT_RTC      (1u << 8)
#define CAP_FEAT_SDR      (1u << 9)

/* host_flags: what the host must do to bring the Cap up */
#define CAP_HOST_NEEDS_USB_MUX              (1u << 0)
#define CAP_HOST_NEEDS_UART_RFU0            (1u << 1)
#define CAP_HOST_NEEDS_PPS_G22              (1u << 2)
#define CAP_HOST_NEEDS_SPI0_1               (1u << 3)
#define CAP_HOST_NEEDS_I2C1                 (1u << 4)
#define CAP_HOST_NEEDS_PERSISTENT_BOOT_SETUP (1u << 5)
#define CAP_HOST_HAS_EXT5V_RESET           (1u << 6)

/* registry (see cap_id.json) */
#define CAP_VENDOR_PINGEQUA     0x0001
#define CAP_PRODUCT_SCOUT       0x0001
#define CAP_PRODUCT_WIFI_GPS    0x0002

typedef struct {
    uint8_t  format_version;
    uint8_t  flags_schema;
    uint16_t vendor_id;
    uint16_t product_id;
    uint8_t  board_rev;
    uint32_t feature_flags;
    uint32_t host_flags;
    uint8_t  unit_serial[8];
    uint16_t tlv_len;
} cap_id_t;

/* CRC-16/CCITT-FALSE: poly 0x1021, init 0xFFFF, no reflection, xorout 0. */
static inline uint16_t cap_id_crc16(const uint8_t *data, size_t len)
{
    uint16_t crc = 0xFFFF;
    for (size_t i = 0; i < len; i++) {
        crc ^= (uint16_t)data[i] << 8;
        for (int b = 0; b < 8; b++)
            crc = (crc & 0x8000) ? (uint16_t)((crc << 1) ^ 0x1021) : (uint16_t)(crc << 1);
    }
    return crc;
}

static inline uint16_t cap_id_rd16(const uint8_t *p) { return (uint16_t)(p[0] | (p[1] << 8)); }
static inline uint32_t cap_id_rd32(const uint8_t *p)
{
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

/* Parse + validate the 32-byte header from buf (len >= 32).
 * Returns 1 on a valid Cap-ID (magic + CRC ok), 0 otherwise. */
static inline int cap_id_parse(const uint8_t *buf, size_t len, cap_id_t *out)
{
    if (len < CAP_ID_HEADER_LEN)
        return 0;
    if (buf[0] != CAP_ID_MAGIC0 || buf[1] != CAP_ID_MAGIC1 ||
        buf[2] != CAP_ID_MAGIC2 || buf[3] != CAP_ID_MAGIC3)
        return 0;
    if (cap_id_crc16(buf, 30) != cap_id_rd16(buf + 30))
        return 0;
    if (out) {
        out->format_version = buf[4];
        out->vendor_id      = cap_id_rd16(buf + 6);
        out->product_id     = cap_id_rd16(buf + 8);
        out->board_rev      = buf[10];
        out->flags_schema   = buf[11];
        out->feature_flags  = cap_id_rd32(buf + 12);
        out->host_flags     = cap_id_rd32(buf + 16);
        memcpy(out->unit_serial, buf + 20, 8);
        out->tlv_len        = cap_id_rd16(buf + 28);
    }
    return 1;
}

#endif /* CAP_ID_H */
