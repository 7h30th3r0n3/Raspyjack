#include "identity.h"

#include <assert.h>
#include <stdio.h>
#include <string.h>

typedef struct {
    uint8_t factory[NODE_FACTORY_MAC_BYTES];
    uint8_t extension[NODE_MAC_EXTENSION_BYTES];
    int factory_error, extension_error;
    unsigned factory_calls, extension_calls;
} fixture_t;

static fixture_t fixture(void)
{
    return (fixture_t){
        .factory = {0x02, 0x11, 0x22, 0x33, 0x44, 0x55},
        .extension = {0xa1, 0xb2},
    };
}

static int read_mac(node_mac_field_t field, uint8_t *destination,
                    size_t length, void *context)
{
    fixture_t *f = context;
    assert(destination);
    if (field == NODE_MAC_FACTORY) {
        assert(length == NODE_FACTORY_MAC_BYTES);
        assert(!f->factory_calls && !f->extension_calls);
        f->factory_calls++;
        memcpy(destination, f->factory, length);
        return f->factory_error;
    }
    assert(field == NODE_MAC_EXTENSION);
    assert(length == NODE_MAC_EXTENSION_BYTES);
    assert(f->factory_calls == 1 && !f->extension_calls);
    f->extension_calls++;
    memcpy(destination, f->extension, length);
    return f->extension_error;
}

static void zero_output(const node_identity_t *id)
{
    const node_identity_t zero = {0};
    assert(memcmp(id, &zero, sizeof(*id)) == 0);
}

static void identities(bool ieee802154)
{
    struct {
        uint8_t before[11];
        node_identity_t id;
        uint8_t after[17];
    } guarded;
    memset(&guarded, 0x5a, sizeof(guarded));
    fixture_t f = fixture();
    int error = -1;
    assert(node_identity_load(&guarded.id, ieee802154, read_mac, &f, &error) == NODE_IDENTITY_OK);
    assert(!error && f.factory_calls == 1 && f.extension_calls == (unsigned)ieee802154);
    assert(!strcmp(guarded.id.factory_id, "021122334455"));
    assert(!strcmp(guarded.id.legacy_id, ieee802154 ? "021122a1b233" : "021122334455"));
    assert(!memcmp(guarded.id.factory_mac, f.factory, sizeof(f.factory)));
    const uint8_t no_extension[NODE_MAC_EXTENSION_BYTES] = {0};
    assert(!memcmp(guarded.id.extension, ieee802154 ? f.extension : no_extension, sizeof(f.extension)));
    for (size_t i = 0; i < sizeof(guarded.before); i++) assert(guarded.before[i] == 0x5a);
    for (size_t i = 0; i < sizeof(guarded.after); i++) assert(guarded.after[i] == 0x5a);
}

static void errors(void)
{
    for (unsigned stage = 0; stage < 2; stage++) {
        fixture_t f = fixture();
        f.factory_error = stage == 0 ? 0x101 : 0;
        f.extension_error = stage == 1 ? 0x102 : 0;
        node_identity_t id;
        memset(&id, 0x5a, sizeof(id));
        int error = -1;
        assert(node_identity_load(&id, true, read_mac, &f, &error) == NODE_IDENTITY_READ_FAILED);
        assert(error == (stage == 0 ? 0x101 : 0x102));
        assert(f.factory_calls == 1 && f.extension_calls == stage);
        zero_output(&id);
    }
    for (unsigned invalid = 0; invalid < 2; invalid++) {
        fixture_t f = fixture();
        if (invalid) f.factory[0] |= 1;
        else memset(f.factory, 0, sizeof(f.factory));
        node_identity_t id;
        int error = -1;
        assert(node_identity_load(&id, true, read_mac, &f, &error) == NODE_IDENTITY_INVALID_MAC);
        assert(!error && f.factory_calls == 1 && !f.extension_calls);
        zero_output(&id);
    }
}

static void arguments(void)
{
    fixture_t f = fixture();
    int error = -1;
    assert(node_identity_load(NULL, true, read_mac, &f, &error) == NODE_IDENTITY_ARGUMENT);
    assert(!error);
    node_identity_t id;
    memset(&id, 0x5a, sizeof(id));
    assert(node_identity_load(&id, true, NULL, &f, &error) == NODE_IDENTITY_ARGUMENT);
    zero_output(&id);
    memset(&id, 0x5a, sizeof(id));
    assert(node_identity_load(&id, true, read_mac, &f, NULL) == NODE_IDENTITY_ARGUMENT);
    zero_output(&id);
    assert(!f.factory_calls && !f.extension_calls);
}

static void extension_byte_order(void)
{
    static const uint8_t values[][2] = {{0, 0}, {0xff, 0xff}, {0xfe, 0xff}};
    static const char *expected[] = {"021122000033", "021122ffff33", "021122feff33"};
    for (size_t i = 0; i < sizeof(values) / sizeof(values[0]); i++) {
        fixture_t f = fixture();
        memcpy(f.extension, values[i], sizeof(f.extension));
        node_identity_t id;
        int error = -1;
        assert(node_identity_load(&id, true, read_mac, &f, &error) == NODE_IDENTITY_OK);
        assert(!strcmp(id.factory_id, "021122334455"));
        assert(!strcmp(id.legacy_id, expected[i]));
    }
}

int main(void)
{
    identities(false);
    identities(true);
    errors();
    arguments();
    extension_byte_order();
    puts("Node identity tests passed");
    return 0;
}
