#include "identity.h"

#include <string.h>

static void hex_id(const uint8_t mac[NODE_FACTORY_MAC_BYTES], char id[NODE_ID_BYTES])
{
    static const char hex[] = "0123456789abcdef";
    for (size_t i = 0; i < NODE_FACTORY_MAC_BYTES; i++) {
        id[2 * i] = hex[mac[i] >> 4];
        id[2 * i + 1] = hex[mac[i] & 15];
    }
    id[NODE_ID_BYTES - 1] = '\0';
}

node_identity_result_t node_identity_load(node_identity_t *identity,
                                          bool ieee802154,
                                          node_mac_reader_t reader,
                                          void *context,
                                          int *read_error)
{
    if (read_error) {
        *read_error = 0;
    }
    if (identity) {
        memset(identity, 0, sizeof(*identity));
    }
    if (!identity || !reader || !read_error) {
        return NODE_IDENTITY_ARGUMENT;
    }

    node_identity_t candidate = {0};
    int error = reader(NODE_MAC_FACTORY, candidate.factory_mac,
                       sizeof(candidate.factory_mac), context);
    if (error) {
        *read_error = error;
        return NODE_IDENTITY_READ_FAILED;
    }
    uint8_t any = 0;
    for (size_t i = 0; i < sizeof(candidate.factory_mac); i++) {
        any |= candidate.factory_mac[i];
    }
    if (!any || (candidate.factory_mac[0] & 1)) {
        return NODE_IDENTITY_INVALID_MAC;
    }

    uint8_t legacy[NODE_FACTORY_MAC_BYTES];
    memcpy(legacy, candidate.factory_mac, sizeof(legacy));
    if (ieee802154) {
        error = reader(NODE_MAC_EXTENSION, candidate.extension,
                       sizeof(candidate.extension), context);
        if (error) {
            *read_error = error;
            return NODE_IDENTITY_READ_FAILED;
        }
        /* Compatibility with historical HELLO IDs, derived in a separate
         * six-byte array instead of truncating an overflowing EUI-64 write.
         * The extension uses the SDK's byte order, not a CLI display order. */
        memcpy(legacy + 3, candidate.extension, sizeof(candidate.extension));
        legacy[5] = candidate.factory_mac[3];
    }
    hex_id(candidate.factory_mac, candidate.factory_id);
    hex_id(legacy, candidate.legacy_id);
    *identity = candidate;
    return NODE_IDENTITY_OK;
}
