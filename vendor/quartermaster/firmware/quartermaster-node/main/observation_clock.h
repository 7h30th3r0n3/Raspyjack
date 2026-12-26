#pragma once

#include <stdbool.h>
#include <stdint.h>
#include "proto.h"

/* Optional obsclock1 evidence. This clock never owns a radio lease. */
typedef struct {
    uint32_t boot, generation;
    char session[17];
} observation_clock_t;

typedef struct {
    uint32_t boot, now;
    char session[17], token[17];
} observation_sample_t;

void observation_clock_init(observation_clock_t *state, uint32_t boot);
void observation_clock_reset(observation_clock_t *state);
bool observation_clock_args(const proto_cmd_t *command);
bool observation_clock_request(observation_clock_t *state, const proto_cmd_t *command,
                               uint32_t now, observation_sample_t *sample);
int observation_clock_reply(char *out, size_t cap, const observation_sample_t *sample);
/* A zero result means timing is not available, never that arrival time is proven.
 * The unchanged W payload is covered by one outer checksum; no adjacent sidecar.
 * start/end are the actual SDK scan interval, on the same clock as the sample. */
int observation_clock_envelope(char *out, size_t cap, const observation_clock_t *state,
                               uint32_t generation, uint32_t start, uint32_t end,
                               const char *native, size_t length);
