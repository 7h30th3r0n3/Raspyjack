#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "observation_clock.h"
#include "wire.h"

static proto_cmd_t request(char *session, char *token)
{
    proto_cmd_t command = {.name = "CLOCK", .argc = 2};
    command.argv[0] = session;
    command.argv[1] = token;
    return command;
}

static void test_negotiation_and_queued_sample(void)
{
    observation_clock_t state;
    observation_clock_init(&state, 0x12345678);
    observation_sample_t first, later;
    proto_cmd_t command = request("abcdef0123456789", "fedcba9876543210");
    assert(observation_clock_request(&state, &command, 0xfffffff0, &first));
    uint32_t generation = state.generation;
    char out[PROTO_LINE_MAX + 1];
    int n = observation_clock_reply(out, sizeof(out), &first);
    const char *prefix = "@T,1,abcdef0123456789,fedcba9876543210,12345678,fffffff0*";
    assert(n > 0 && !strncmp(out, prefix, strlen(prefix)));
    command = request("abcdef0123456789", "0000000000000001");
    assert(observation_clock_request(&state, &command, 5, &later));
    assert(state.generation == generation); /* Clock wrap is not a reboot. */
    assert(first.now == 0xfffffff0 && later.now == 5);
    /* A response delayed in the output queue retains the exact original sample. */
    assert(observation_clock_reply(out, sizeof(out), &first) == n);
    assert(strstr(out, ",fffffff0*"));
    command.argc = 1;
    assert(!observation_clock_request(&state, &command, 7, &later));
    assert(state.generation == generation);
    command = request("new-session", "0000000000000001");
    assert(!observation_clock_request(&state, &command, 7, &later));
    command = request("ABCDEF0123456789", "0000000000000001");
    assert(!observation_clock_request(&state, &command, 7, &later));
    command = request("0000000000000000", "0000000000000001");
    assert(!observation_clock_request(&state, &command, 7, &later));
    command = request("0000000000000002", "0000000000000003");
    assert(observation_clock_request(&state, &command, 9, &later));
    assert(state.generation != generation);
    observation_clock_reset(&state);
    assert(!state.session[0]);
    observation_clock_init(&state, 0);
    assert(state.boot != 0);
}

static void test_atomic_wifi_and_wire_limits(void)
{
    observation_clock_t state;
    observation_clock_init(&state, UINT32_MAX);
    observation_sample_t sample;
    proto_cmd_t command = request("0123456789abcdef", "fedcba9876543210");
    assert(observation_clock_request(&state, &command, 0x1000, &sample));
    proto_wifi_t wifi = {.rssi = -128, .channel = 177, .auth = 255, .pairwise = 255,
                         .group = 255, .flags = 65535, .ssid_len = 32};
    memset(wifi.bssid, 255, sizeof(wifi.bssid));
    memset(wifi.ssid, 255, sizeof(wifi.ssid));
    char native[PROTO_LINE_MAX + 1], out[PROTO_LINE_MAX + 1], relayed[PROTO_LINE_MAX + 1];
    int n = proto_wifi(native, sizeof(native), UINT32_MAX, UINT32_MAX, &wifi);
    assert(n > 0);
    int m = observation_clock_envelope(out, sizeof(out), &state, state.generation,
                                       0xfffffff0, 0x20, native, (size_t)n);
    assert(m > 0 && m <= WIRE_LINE_MAX);
    const char *payload = strstr(out, ",W,");
    assert(payload && !memcmp(payload + 1, native + 1, (size_t)n - 5));
    uint8_t id[6] = {0x10, 0x20, 0x30, 0x40, 0x50, 0x60};
    int wrapped = wire_relay(relayed, sizeof(relayed), id, out, (size_t)m - 4, UINT32_MAX);
    assert(wrapped > 0 && wrapped <= PROTO_LINE_MAX);
    assert(!memcmp(relayed + 16, out, (size_t)m - 4)); /* Relays cannot rewrite source time. */
    assert(observation_clock_envelope(out, 16, &state, state.generation, 1, 2,
                                      native, (size_t)n) < 0);
    assert(observation_clock_envelope(out, sizeof(out), &state, state.generation,
                                      1, 0x80000001, native, (size_t)n) == 0);
    assert(observation_clock_envelope(out, sizeof(out), &state, state.generation - 1,
                                      1, 2, native, (size_t)n) == 0);
    uint32_t old = state.generation;
    observation_clock_reset(&state);
    assert(observation_clock_request(&state, &command, 0x2000, &sample));
    assert(observation_clock_envelope(out, sizeof(out), &state, old, 1, 2, native, (size_t)n) == 0);
    proto_ble_t ble = {0};
    n = proto_ble(native, sizeof(native), 1, 0, &ble);
    assert(observation_clock_envelope(out, sizeof(out), &state, state.generation,
                                      1, 2, native, (size_t)n) < 0); /* No invented BLE RF interval. */
}

static void test_routed_clock_command_and_reply(void)
{
    proto_cmd_t command = {.name = "TO", .argc = 4};
    command.argv[0] = "102030405060";
    command.argv[1] = "CLOCK";
    command.argv[2] = "0123456789abcdef";
    command.argv[3] = "fedcba9876543210";
    char out[PROTO_LINE_MAX + 1];
    uint8_t id[6];
    assert(wire_remote_ok("CLOCK"));
    assert(!wire_to_args(&command, id, out, sizeof(out)));
    assert(!strcmp(out, "#CLOCK,0123456789abcdef,fedcba9876543210"));
    observation_sample_t sample = {.boot = 1, .now = 200,
        .session = "0123456789abcdef", .token = "fedcba9876543210"};
    char reply[PROTO_LINE_MAX + 1];
    int n = observation_clock_reply(reply, sizeof(reply), &sample);
    assert(n > 0);
    int m = wire_relay(out, sizeof(out), id, reply, (size_t)n - 4, 999999);
    assert(m > 0 && !memcmp(out + 16, reply, (size_t)n - 4));
}

int main(void)
{
    test_negotiation_and_queued_sample();
    test_atomic_wifi_and_wire_limits();
    test_routed_clock_command_and_reply();
    puts("Observation clock tests passed");
    return 0;
}
