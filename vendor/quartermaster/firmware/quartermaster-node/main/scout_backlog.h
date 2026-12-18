#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define SCOUT_BACKLOG_BYTES 8192
#define SCOUT_RECORD_BYTES 240
#define SCOUT_RECORD_HEADER 10

/* Pure fixed-memory queue. Its caller serializes access. A whole radio batch
 * is accepted atomically before its sender is acknowledged. No OS or GPIO I/O. */
typedef struct {
    uint8_t bytes[SCOUT_BACKLOG_BYTES];
    size_t read, write, used;
    uint32_t ticket;
} scout_backlog_t;

typedef struct {
    uint8_t bytes[SCOUT_BACKLOG_BYTES];
    size_t used;
} scout_batch_t;

typedef struct {
    uint32_t at, epoch, ticket;
    size_t size;
    char line[SCOUT_RECORD_BYTES + 1];
} scout_record_t;

void scout_backlog_init(scout_backlog_t *queue);
size_t scout_backlog_space(const scout_backlog_t *queue);
bool scout_batch_add(scout_batch_t *batch, const char *line, size_t size, uint32_t at, uint32_t epoch);
bool scout_batch_valid(const scout_batch_t *batch);
bool scout_backlog_push(scout_backlog_t *queue, const scout_batch_t *batch);
bool scout_backlog_push_one(scout_backlog_t *queue, const char *line, size_t size, uint32_t at, uint32_t epoch);
bool scout_backlog_peek(const scout_backlog_t *queue, scout_record_t *record);
bool scout_backlog_pop(scout_backlog_t *queue, uint32_t ticket);
size_t scout_backlog_clear(scout_backlog_t *queue);

/* Add only elapsed waiting time to an existing canonical W/B (including @R)
 * observation. Other fields and relay identity remain unchanged. Rechecks XOR.
 * Returns the new size or -1 for malformed/stale/oversize data. */
int scout_record_age(char *out, size_t capacity, const char *line, size_t size, uint32_t elapsed_ms);
bool scout_record_control(const char *line, size_t size);

typedef bool (*scout_emit_fn)(void *context, const char *line, size_t size, uint32_t at, uint32_t epoch);
typedef bool (*scout_visit_fn)(void *source, scout_emit_fn emit, void *context);
/* Caller owns both queues exclusively. The source is visited twice; all
 * proposed bytes are checked before writing, and any changed/failed second
 * pass restores queue metadata before readers can observe a partial batch. */
bool scout_backlog_accept(scout_backlog_t *data, scout_backlog_t *controls,
                           scout_visit_fn visit, void *source);
