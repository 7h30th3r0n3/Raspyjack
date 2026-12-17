#include "scout_poll.h"
#include "poll_transport.hpp"
#include <algorithm>
#include <new>

namespace {
scout_poll::Engine engine;
scout_poll::Receiver receiver;
qm_sp_result convert(scout_poll::Result result) {
    qm_sp_result out{};
    out.release_tx = result.release_tx;
    if (result.release_tx) receiver.reset();
    if (result.emit) {
        std::array<char, scout_poll::kWireBytes> wire{};
        if (!scout_poll::encode(result.frame, wire)) {
            const auto stopped = engine.abort();
            out.release_tx = out.release_tx || stopped.release_tx;
            return out;
        }
        out.emit = true;
        out.length = wire.size();
        std::copy(wire.begin(), wire.end(), out.wire);
    }
    return out;
}
}
extern "C" {
void qm_sp_init(void) {
    engine.~Engine();
    new (&engine) scout_poll::Engine(); // Placement initialization: no heap.
    receiver.reset();
}
qm_sp_result qm_sp_abort(void) { receiver.reset(); return convert(engine.abort()); }
qm_sp_result qm_sp_tick(uint32_t now_ms) { return convert(engine.tick(now_ms)); }
qm_sp_result qm_sp_feed(char byte, uint32_t now_ms) {
    std::array<char, scout_poll::kWireBytes> line{};
    if (!receiver.byte(byte, line)) return {};
    return convert(engine.receive(line.data(), line.size(), now_ms));
}
qm_sp_result qm_sp_receive(const char *line, size_t length, uint32_t now_ms) {
    return convert(engine.receive(line, length, now_ms));
}
bool qm_sp_active(void) { return engine.active(); }
bool qm_sp_enqueue(const uint8_t *record, size_t length, uint32_t serialized_at_ms, uint32_t now_ms) {
    return engine.enqueue(record, length, serialized_at_ms, now_ms);
}
bool qm_sp_enqueue_reserved(const uint8_t *record, size_t length, uint32_t serialized_at_ms,
                            uint32_t now_ms, size_t reserved_slots) {
    return engine.enqueue(record, length, serialized_at_ms, now_ms, reserved_slots);
}
bool qm_sp_take_command(uint8_t *out, size_t capacity, size_t *length) {
    if (!length) return false;
    return engine.take_command(out, capacity, *length);
}
size_t qm_sp_queued(void) { return engine.queued(); }
uint32_t qm_sp_overflow(void) { return engine.counters().overflow; }
}
