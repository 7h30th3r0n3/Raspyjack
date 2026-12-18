#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define NODE_FACTORY_MAC_BYTES 6
#define NODE_MAC_EXTENSION_BYTES 2
#define NODE_ID_BYTES 13

typedef enum {
    NODE_MAC_FACTORY,
    NODE_MAC_EXTENSION,
} node_mac_field_t;

/* A reader returns zero on success, or its original platform error code.
 * Factory and extension requests always have lengths 6 and 2 respectively. */
typedef int (*node_mac_reader_t)(node_mac_field_t field, uint8_t *destination,
                                 size_t length, void *context);

typedef struct {
    uint8_t factory_mac[NODE_FACTORY_MAC_BYTES];
    uint8_t extension[NODE_MAC_EXTENSION_BYTES];
    char factory_id[NODE_ID_BYTES];
    char legacy_id[NODE_ID_BYTES];
} node_identity_t;

typedef enum {
    NODE_IDENTITY_OK,
    NODE_IDENTITY_ARGUMENT,
    NODE_IDENTITY_READ_FAILED,
    NODE_IDENTITY_INVALID_MAC,
} node_identity_result_t;

/* Read identity without the SDK API that expands a six-byte buffer to EUI-64.
 * Output is cleared on every failure. read_error preserves reader failures.
 * legacy_id explicitly preserves the old HELLO spelling on IEEE 802.15.4
 * chips; it is not the factory MAC and must not be used as a radio address. */
node_identity_result_t node_identity_load(node_identity_t *identity,
                                          bool ieee802154,
                                          node_mac_reader_t reader,
                                          void *context,
                                          int *read_error);
