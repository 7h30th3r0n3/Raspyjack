#include "scout_backlog.h"
#include "proto.h"

#include <limits.h>
#include <stdio.h>
#include <string.h>

static void put32(uint8_t *p, uint32_t value)
{
    for (unsigned i = 0; i < 4; ++i) p[i] = (uint8_t)(value >> (8 * i));
}

static uint32_t get32(const uint8_t *p)
{
    uint32_t value = 0;
    for (unsigned i = 0; i < 4; ++i) value |= (uint32_t)p[i] << (8 * i);
    return value;
}

static size_t record_size(const uint8_t *p)
{
    return (size_t)p[0] | ((size_t)p[1] << 8);
}

static void copy_out(const scout_backlog_t *queue, size_t offset, void *out, size_t size)
{
    size_t start = (queue->read + offset) % SCOUT_BACKLOG_BYTES;
    size_t first = SCOUT_BACKLOG_BYTES - start;
    if (first > size) first = size;
    memcpy(out, queue->bytes + start, first);
    memcpy((uint8_t *)out + first, queue->bytes, size - first);
}

void scout_backlog_init(scout_backlog_t *queue)
{
    memset(queue, 0, sizeof(*queue));
}

size_t scout_backlog_space(const scout_backlog_t *queue)
{
    return queue && queue->used <= SCOUT_BACKLOG_BYTES ? SCOUT_BACKLOG_BYTES - queue->used : 0;
}

bool scout_batch_add(scout_batch_t *batch, const char *line, size_t size, uint32_t at, uint32_t epoch)
{
    if (!batch || !line || !size || size > SCOUT_RECORD_BYTES || !epoch ||
        batch->used > SCOUT_BACKLOG_BYTES || SCOUT_RECORD_HEADER + size > SCOUT_BACKLOG_BYTES - batch->used) return false;
    uint8_t *p = batch->bytes + batch->used;
    p[0] = (uint8_t)size;
    p[1] = (uint8_t)(size >> 8);
    put32(p + 2, at);
    put32(p + 6, epoch);
    memcpy(p + SCOUT_RECORD_HEADER, line, size);
    batch->used += SCOUT_RECORD_HEADER + size;
    return true;
}

bool scout_batch_valid(const scout_batch_t *batch)
{
    if (!batch || batch->used > SCOUT_BACKLOG_BYTES) return false;
    size_t offset = 0;
    while (offset < batch->used) {
        if (batch->used - offset < SCOUT_RECORD_HEADER) return false;
        size_t size = record_size(batch->bytes + offset);
        if (!size || size > SCOUT_RECORD_BYTES || !get32(batch->bytes + offset + 6) ||
            size + SCOUT_RECORD_HEADER > batch->used - offset) return false;
        offset += SCOUT_RECORD_HEADER + size;
    }
    return true;
}

static void append(scout_backlog_t *queue, const uint8_t *bytes, size_t size)
{
    size_t first = SCOUT_BACKLOG_BYTES - queue->write;
    if (first > size) first = size;
    memcpy(queue->bytes + queue->write, bytes, first);
    memcpy(queue->bytes, bytes + first, size - first);
    queue->write = (queue->write + size) % SCOUT_BACKLOG_BYTES;
    queue->used += size;
}

bool scout_backlog_push(scout_backlog_t *queue, const scout_batch_t *batch)
{
    if (!queue || !scout_batch_valid(batch) || batch->used > scout_backlog_space(queue)) return false;
    append(queue, batch->bytes, batch->used);
    return true;
}

bool scout_backlog_push_one(scout_backlog_t *queue, const char *line, size_t size, uint32_t at, uint32_t epoch)
{
    if (!queue || !line || !size || size > SCOUT_RECORD_BYTES || !epoch ||
        size + SCOUT_RECORD_HEADER > scout_backlog_space(queue)) return false;
    uint8_t header[SCOUT_RECORD_HEADER];
    header[0] = (uint8_t)size;
    header[1] = (uint8_t)(size >> 8);
    put32(header + 2, at);
    put32(header + 6, epoch);
    append(queue, header, sizeof(header));
    append(queue, (const uint8_t *)line, size);
    return true;
}

bool scout_backlog_peek(const scout_backlog_t *queue, scout_record_t *record)
{
    if (!queue || !record || queue->used < SCOUT_RECORD_HEADER || queue->used > SCOUT_BACKLOG_BYTES) return false;
    uint8_t header[SCOUT_RECORD_HEADER];
    copy_out(queue, 0, header, sizeof(header));
    size_t size = record_size(header);
    if (!size || size > SCOUT_RECORD_BYTES || size + SCOUT_RECORD_HEADER > queue->used) return false;
    record->size = size;
    record->at = get32(header + 2);
    record->epoch = get32(header + 6);
    record->ticket = queue->ticket;
    copy_out(queue, SCOUT_RECORD_HEADER, record->line, size);
    record->line[size] = 0;
    return record->epoch != 0;
}

bool scout_backlog_pop(scout_backlog_t *queue, uint32_t ticket)
{
    if (!queue || ticket != queue->ticket || queue->used < SCOUT_RECORD_HEADER) return false;
    uint8_t header[SCOUT_RECORD_HEADER];
    copy_out(queue, 0, header, sizeof(header));
    size_t size = record_size(header);
    if (!size || size > SCOUT_RECORD_BYTES || size + SCOUT_RECORD_HEADER > queue->used) return false;
    queue->read = (queue->read + size + SCOUT_RECORD_HEADER) % SCOUT_BACKLOG_BYTES;
    queue->used -= size + SCOUT_RECORD_HEADER;
    ++queue->ticket;
    return true;
}

size_t scout_backlog_clear(scout_backlog_t *queue)
{
    size_t records = 0;
    scout_record_t record;
    while (scout_backlog_peek(queue, &record) && scout_backlog_pop(queue, record.ticket)) ++records;
    queue->used = queue->read = queue->write = 0;
    ++queue->ticket;
    return records;
}

static int digit(char c)
{
    return c >= '0' && c <= '9' ? c - '0' : c >= 'A' && c <= 'F' ? c - 'A' + 10 : -1;
}

bool scout_record_control(const char *line, size_t size)
{
    if (!line || size < 3 || line[0] != '@' || line[2] != ',') return false;
    size_t inner = 0;
    if (line[1] == 'R') {
        if (size < 19 || line[15] != ',' || line[16] != '@' || line[18] != ',') return false;
        inner = 16;
    }
    return line[inner + 1] == 'A' || line[inner + 1] == 'H' || line[inner + 1] == 'I' || line[inner + 1] == 'Q';
}

typedef struct {
    scout_backlog_t *queue[2];
    size_t needed[2];
    bool commit;
} transaction_t;

static bool transaction_emit(void *context, const char *line, size_t size, uint32_t at, uint32_t epoch)
{
    transaction_t *t = context;
    if (!line || !size || size > SCOUT_RECORD_BYTES || !epoch) return false;
    unsigned kind = scout_record_control(line, size) ? 1 : 0;
    size_t bytes = size + SCOUT_RECORD_HEADER;
    if (!t->commit) {
        if (bytes > scout_backlog_space(t->queue[kind]) - t->needed[kind]) return false;
        t->needed[kind] += bytes;
        return true;
    }
    if (bytes > t->needed[kind] || !scout_backlog_push_one(t->queue[kind], line, size, at, epoch)) return false;
    t->needed[kind] -= bytes;
    return true;
}

bool scout_backlog_accept(scout_backlog_t *data, scout_backlog_t *controls,
                           scout_visit_fn visit, void *source)
{
    if (!data || !controls || data == controls || !visit) return false;
    transaction_t t = {.queue = {data, controls}};
    if (!visit(source, transaction_emit, &t)) return false;
    size_t write[2] = {data->write, controls->write}, used[2] = {data->used, controls->used};
    t.commit = true;
    bool accepted = visit(source, transaction_emit, &t) && !t.needed[0] && !t.needed[1];
    if (!accepted) {
        /* Capacity was reserved before appending. No byte of a prior record
         * can have been overwritten; unpublished free bytes are irrelevant. */
        for (unsigned i = 0; i < 2; ++i) {
            t.queue[i]->write = write[i];
            t.queue[i]->used = used[i];
        }
    }
    return accepted;
}

int scout_record_age(char *out, size_t capacity, const char *line, size_t size, uint32_t elapsed_ms)
{
    if (!out || !line || size < 7 || size > SCOUT_RECORD_BYTES || elapsed_ms > INT32_MAX ||
        line[0] != '@' || line[2] != ',' || line[size - 1] != '\n' || line[size - 4] != '*' ||
        memchr(line, '*', size) != line + size - 4) return -1;
    for (size_t i = 0; i < size - 1; ++i) if ((unsigned char)line[i] < 32 || (unsigned char)line[i] > 126) return -1;
    int hi = digit(line[size - 3]), lo = digit(line[size - 2]);
    if (hi < 0 || lo < 0 || proto_xor(line + 1, size - 5) != (uint8_t)(hi * 16 + lo)) return -1;
    size_t inner = 0;
    if (line[1] == 'R') {
        if (size < 24 || line[15] != ',' || line[16] != '@' || line[18] != ',' || line[17] == 'R') return -1;
        for (size_t i = 3; i < 15; ++i) if (!((line[i] >= '0' && line[i] <= '9') || (line[i] >= 'a' && line[i] <= 'f'))) return -1;
        inner = 16;
    }
    if (line[inner + 1] != 'W' && line[inner + 1] != 'B') {
        if (size >= capacity) return -1;
        memcpy(out, line, size);
        out[size] = 0;
        return (int)size;
    }
    const char *comma = memchr(line + inner + 3, ',', size - inner - 7);
    if (!comma) return -1;
    size_t start = (size_t)(comma - line) + 1, end = start;
    uint64_t age = 0;
    while (end < size - 4 && line[end] >= '0' && line[end] <= '9' && end - start < 10) {
        age = age * 10 + (unsigned)(line[end++] - '0');
    }
    if (end == start || end >= size - 4 || line[end] != ',' || age > UINT32_MAX ||
        (end - start > 1 && line[start] == '0')) return -1;
    age += elapsed_ms;
    if (age > UINT32_MAX) age = UINT32_MAX;
    if (start >= capacity) return -1;
    memcpy(out, line, start);
    int n = proto_put(out, capacity, (int)start, "%lu", (unsigned long)age);
    size_t suffix = size - 4 - end;
    if (n < 0 || (size_t)n + suffix + 5 > capacity || (size_t)n + suffix + 4 > SCOUT_RECORD_BYTES) return -1;
    memcpy(out + n, line + end, suffix);
    return proto_end(out, capacity, n + (int)suffix);
}
