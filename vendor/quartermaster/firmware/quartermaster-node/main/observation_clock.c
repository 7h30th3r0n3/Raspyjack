#include "observation_clock.h"

#include <string.h>

static bool hex16(const char *text)
{
    if (!text || strlen(text) != 16) {
        return false;
    }
    bool nonzero = false;
    for (size_t i = 0; i < 16; ++i) {
        char c = text[i];
        if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'))) {
            return false;
        }
        nonzero |= c != '0';
    }
    return nonzero;
}

void observation_clock_init(observation_clock_t *state, uint32_t boot)
{
    memset(state, 0, sizeof(*state));
    state->boot = boot ? boot : 1;
    state->generation = 1;
}

void observation_clock_reset(observation_clock_t *state)
{
    memset(state->session, 0, sizeof(state->session));
    if (++state->generation == 0) {
        ++state->generation;
    }
}

bool observation_clock_args(const proto_cmd_t *command)
{
    return command && command->argc == 2 && hex16(command->argv[0]) && hex16(command->argv[1]);
}

bool observation_clock_request(observation_clock_t *state, const proto_cmd_t *command,
                               uint32_t now, observation_sample_t *sample)
{
    if (!state || !sample || !observation_clock_args(command)) {
        return false;
    }
    char session[17];
    memcpy(session, command->argv[0], sizeof(session));
    if (strcmp(state->session, session)) {
        observation_clock_reset(state);
        memcpy(state->session, session, sizeof(state->session));
    }
    sample->boot = state->boot;
    sample->now = now;
    memcpy(sample->session, state->session, sizeof(sample->session));
    memcpy(sample->token, command->argv[1], sizeof(sample->token));
    return true;
}

int observation_clock_reply(char *out, size_t cap, const observation_sample_t *sample)
{
    if (!sample || !sample->boot || !hex16(sample->session) || !hex16(sample->token)) {
        return -1;
    }
    int n = proto_put(out, cap, 0, "@T,1,%s,%s,%08lx,%08lx", sample->session, sample->token,
                      (unsigned long)sample->boot, (unsigned long)sample->now);
    return proto_end(out, cap, n);
}

int observation_clock_envelope(char *out, size_t cap, const observation_clock_t *state,
                               uint32_t generation, uint32_t start, uint32_t end,
                               const char *native, size_t length)
{
    if (!state || !state->boot || !generation || generation != state->generation ||
        !hex16(state->session) || end - start >= UINT32_C(0x80000000)) {
        return 0;
    }
    if (!native || length < 8 || native[0] != '@' || native[1] != 'W' || native[2] != ',' ||
        native[length - 1] != '\n' || native[length - 4] != '*') {
        return -1;
    }
    size_t body = length - 4;
    for (size_t i = 1; i < body; ++i) {
        if ((unsigned char)native[i] < 32 || (unsigned char)native[i] > 126 || native[i] == '*') {
            return -1;
        }
    }
    /* The native W builder owns validation of the payload and original checksum.
     * Exact byte preservation here keeps its sequence/age/SSID representation. */
    int n = proto_put(out, cap, 0, "@O,1,%s,%08lx,%08lx,%08lx,%.*s", state->session,
                      (unsigned long)state->boot, (unsigned long)start, (unsigned long)end,
                      (int)(body - 1), native + 1);
    return proto_end(out, cap, n);
}
