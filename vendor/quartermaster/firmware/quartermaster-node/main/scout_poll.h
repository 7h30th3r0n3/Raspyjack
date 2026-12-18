#ifndef QM_PRIVATE_SCOUT_POLL_H
#define QM_PRIVATE_SCOUT_POLL_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define QM_SP_WIRE_BYTES 24
#define QM_SP_MAX_OPAQUE 240

#ifdef __cplusplus
extern "C" {
#endif
typedef struct {
    bool emit;
    bool release_tx;
    size_t length;
    char wire[QM_SP_WIRE_BYTES];
} qm_sp_result;

// One instance, no internal locks. The caller must serialize every entry point.
// Init is offline/reset state only; call abort and finish physical TX shutdown
// before reinitializing an already connected adapter.
void qm_sp_init(void);
qm_sp_result qm_sp_abort(void);
qm_sp_result qm_sp_tick(uint32_t now_ms);
qm_sp_result qm_sp_feed(char byte, uint32_t now_ms);
qm_sp_result qm_sp_receive(const char *line, size_t length, uint32_t now_ms);
bool qm_sp_active(void);
bool qm_sp_enqueue(const uint8_t *record, size_t length, uint32_t serialized_at_ms, uint32_t now_ms);
bool qm_sp_enqueue_reserved(const uint8_t *record, size_t length, uint32_t serialized_at_ms,
                            uint32_t now_ms, size_t reserved_slots);
bool qm_sp_take_command(uint8_t *out, size_t capacity, size_t *length);
size_t qm_sp_queued(void);
uint32_t qm_sp_overflow(void);
#ifdef __cplusplus
}
#endif
#endif
