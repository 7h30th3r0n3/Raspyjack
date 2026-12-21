#include "coordination.h"

#include <string.h>

static bool hex(const char *text, size_t length, uint32_t *value)
{
    if (strlen(text) != length) {
        return false;
    }
    uint32_t result = 0;
    for (size_t i = 0; i < length; i++) {
        char c = text[i];
        unsigned digit = c >= '0' && c <= '9' ? (unsigned)(c - '0') :
                         c >= 'a' && c <= 'f' ? (unsigned)(c - 'a' + 10) :
                         c >= 'A' && c <= 'F' ? (unsigned)(c - 'A' + 10) : 16;
        if (digit > 15) {
            return false;
        }
        result = (result << 4) | digit;
    }
    if (value) {
        *value = result;
    }
    return true;
}

static bool decimal(const char *text, uint32_t *value)
{
    size_t n = strlen(text);
    if (!n || n > 10) {
        return false;
    }
    uint64_t result = 0;
    for (size_t i = 0; i < n; i++) {
        if (text[i] < '0' || text[i] > '9') {
            return false;
        }
        result = result * 10 + (unsigned)(text[i] - '0');
    }
    if (result > UINT32_MAX) {
        return false;
    }
    *value = (uint32_t)result;
    return true;
}

void coord_init(coord_t *state, uint32_t boot)
{
    memset(state, 0, sizeof(*state));
    state->boot = boot ? boot : 1;
}

uint32_t coord_remaining(const coord_t *state, uint32_t now)
{
    uint32_t remaining = state->deadline - now;
    return state->armed && !state->revoked && remaining <= COORD_LEASE_MS ? remaining : 0;
}

bool coord_wifi_allowed(const coord_t *state, uint32_t now)
{
    return !state->armed || coord_remaining(state, now) != 0;
}

const char *coord_request(coord_t *state, const proto_cmd_t *command, uint32_t now,
                          uint32_t plan, bool air, char token[17])
{
    uint32_t boot, epoch, expected, deadline;
    token[0] = 0;
    if (command->argc != 5 || !hex(command->argv[0], 16, NULL) ||
        !hex(command->argv[1], 8, &boot) || !hex(command->argv[2], 8, &epoch) ||
        !decimal(command->argv[3], &expected) || !decimal(command->argv[4], &deadline)) {
        return "args";
    }
    memcpy(token, command->argv[0], 17);
    /* Read-only discovery works on hubs and leaves, including after reboot. */
    if (!epoch && !expected && !deadline) {
        return NULL;
    }
    if (boot != state->boot || !epoch || !air) {
        return "session";
    }
    if (!deadline) {
        if (state->epoch == epoch) {
            state->revoked = true;
            state->armed = true;
        }
        return NULL;
    }
    uint32_t remaining = deadline - now;
    if (expected != plan || !remaining || remaining > COORD_LEASE_MS ||
        (state->epoch == epoch && state->revoked) ||
        (state->epoch != epoch && coord_remaining(state, now))) {
        return "lease";
    }
    state->epoch = epoch;
    state->deadline = deadline;
    state->armed = true;
    state->revoked = false;
    return NULL;
}

int coord_line(char *out, size_t cap, const coord_t *state, const char *token,
               const proto_plan_t *plan, unsigned role, bool running, bool wifi_idle, uint32_t now)
{
    if (!hex(token, 16, NULL) || role > 2) {
        return -1;
    }
    const char *name = role == 2 ? "air" : role == 1 ? "hub" : "usb";
    int n = proto_put(out, cap, 0, "@Q,1,%s,%08lx,%08lx,%lu,%u,%lu,%u,%s,%s,%u,%u,%lu,%lu",
                      token, (unsigned long)state->boot, (unsigned long)state->epoch,
                      (unsigned long)plan->version, plan->ch2, (unsigned long)plan->ch5,
                      plan->ble, plan->country, name, running ? 1u : 0u,
                      role == 2 && wifi_idle && coord_wifi_allowed(state, now) ? 1u : 0u,
                      (unsigned long)coord_remaining(state, now), (unsigned long)now);
    return proto_end(out, cap, n);
}

bool coord_args(const proto_cmd_t *command)
{
    coord_t dummy;
    coord_init(&dummy, 1);
    char token[17];
    (void)coord_request(&dummy, command, 0, 0, false, token);
    return token[0] != 0;
}
