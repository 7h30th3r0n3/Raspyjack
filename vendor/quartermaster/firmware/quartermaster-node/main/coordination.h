#pragma once

#include <stdbool.h>
#include <stdint.h>
#include "proto.h"

#define COORD_LEASE_MS 10000u

/* Caller serializes access. The lease owns Wi-Fi work, never BLE or ESP-NOW. */
typedef struct {
    uint32_t boot, epoch, deadline;
    bool armed, revoked;
} coord_t;

void coord_init(coord_t *state, uint32_t boot);
uint32_t coord_remaining(const coord_t *state, uint32_t now);
bool coord_wifi_allowed(const coord_t *state, uint32_t now);
bool coord_args(const proto_cmd_t *command);
const char *coord_request(coord_t *state, const proto_cmd_t *command, uint32_t now,
                          uint32_t plan, bool air, char token[17]);
int coord_line(char *out, size_t cap, const coord_t *state, const char *token,
               const proto_plan_t *plan, unsigned role, bool running, bool wifi_idle, uint32_t now);
