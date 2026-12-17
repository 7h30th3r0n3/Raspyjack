#ifndef SCOUT_EXPERIMENTAL_POLL_V2_C_H
#define SCOUT_EXPERIMENTAL_POLL_V2_C_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif
// Experimental proof only. External serialization required for EVERY call.
// init/abort preserve the monotonic generation within this runtime; they must
// not reconstruct the engine while producer queues can retain old generations.
typedef struct { bool emit; bool release_tx; uint8_t frame[31]; size_t length; } qm_sp2_result;
typedef enum { QM_SP2_OK=0, QM_SP2_INACTIVE=1, QM_SP2_FULL=2, QM_SP2_INVALID=3, QM_SP2_EXHAUSTED=4 } qm_sp2_accepted;
qm_sp2_result qm_sp2_init(void);
// Set once from the MCU boot reason before serving requests. No I/O or reset.
// OPENED payload[9] is the reason; [10] is format 1; [11..20] remain zero.
void qm_sp2_set_reset_reason(uint8_t reason);
qm_sp2_result qm_sp2_abort(void);
qm_sp2_result qm_sp2_tick(uint32_t now_ms);
qm_sp2_result qm_sp2_feed(uint8_t byte,uint32_t now_ms);
bool qm_sp2_active(void);
uint32_t qm_sp2_generation(void);
uint32_t qm_sp2_session(void);
size_t qm_sp2_capacity(bool control);
size_t qm_sp2_queued(void);
qm_sp2_accepted qm_sp2_enqueue(const uint8_t *line,size_t size,uint32_t serialized_ms,
                              uint32_t now_ms,bool control,uint32_t expected_generation,uint32_t native_uncertainty_ms);
bool qm_sp2_take_command(uint8_t *out,size_t capacity,size_t *written);
#ifdef __cplusplus
}
#endif
#endif
