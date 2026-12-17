#include "scout_poll_v2.h"
#include "engine.hpp"
#include <cstring>
namespace {
scout_v2::Engine engine;
std::array<std::uint8_t,scout_v2::kRequestBytes> request{};
std::size_t used{};
bool discard{};
void reset() { used=0; discard=false; request={}; }
qm_sp2_result result(const scout_v2::Result &r) {
    qm_sp2_result out{}; out.release_tx=r.release_tx;
    if(r.release_tx) reset();
    if(r.emit) {
        std::array<std::uint8_t,scout_v2::kReplyBytes> encoded{};
        if(scout_v2::encode_reply(r.frame,encoded)) {
            out.emit=true; out.length=encoded.size(); std::memcpy(out.frame,encoded.data(),out.length);
        } else { out.release_tx=engine.abort().release_tx; reset(); }
    }
    return out;
}
}
extern "C" {
qm_sp2_result qm_sp2_init(void) { reset(); return result(engine.abort()); }
void qm_sp2_set_reset_reason(std::uint8_t reason) { engine.set_reset_reason(reason); }
qm_sp2_result qm_sp2_abort(void) { reset(); return result(engine.abort()); }
qm_sp2_result qm_sp2_tick(std::uint32_t now) { return result(engine.tick(now)); }
qm_sp2_result qm_sp2_feed(std::uint8_t byte,std::uint32_t now) {
    auto expired=engine.tick(now);
    if(expired.release_tx) return result(expired);
    if(byte=='\n') {
        bool valid=!discard && used==request.size()-1;
        if(valid) request[used]=byte;
        auto reply=valid ? engine.receive(request.data(),request.size(),now) : scout_v2::Result{};
        reset(); return result(reply);
    }
    if(discard) return {};
    if(byte<0x20 || byte>0x7e || used>=request.size()-1) { discard=true; used=0; return {}; }
    request[used++]=byte; return {};
}
bool qm_sp2_active(void) { return engine.active(); }
std::uint32_t qm_sp2_generation(void) { return engine.active() ? engine.generation() : 0; }
std::uint32_t qm_sp2_session(void) { return engine.session(); }
std::size_t qm_sp2_capacity(bool control) { return engine.capacity(control ? scout_v2::Priority::Control : scout_v2::Priority::Data); }
std::size_t qm_sp2_queued(void) { return engine.queued(); }
qm_sp2_accepted qm_sp2_enqueue(const std::uint8_t *line,std::size_t size,std::uint32_t serialized,
                             std::uint32_t now,bool control,std::uint32_t generation,std::uint32_t native_uncertainty_ms) {
    return static_cast<qm_sp2_accepted>(engine.enqueue(line,size,serialized,now,
        control ? scout_v2::Priority::Control : scout_v2::Priority::Data,generation,native_uncertainty_ms));
}
bool qm_sp2_take_command(std::uint8_t *out,std::size_t capacity,std::size_t *written) {
    if(!written) return false;
    return engine.take_command(out,capacity,*written);
}
}
