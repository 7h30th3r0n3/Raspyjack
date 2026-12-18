#ifndef SCOUT_EXPERIMENTAL_V2_ENGINE_HPP
#define SCOUT_EXPERIMENTAL_V2_ENGINE_HPP
#include "wire.hpp"
#include "compact.hpp"
namespace scout_v2 {
constexpr std::size_t kRecords=16, kControlReserve=4, kEnvelope=14;
constexpr std::uint32_t kLeaseMs=30000;
enum class Priority { Data, Control };
enum class Accepted { Yes, Inactive, Full, Invalid, Exhausted };
enum Kind : std::uint8_t { Open=1,Opened=2,Poll=3,Data=4,AckAndPoll=5,
    Reserved=6,Empty=7,Status=8,Stats=9,Close=10,Clock=11,Time=12,
    Command=13,CommandAck=14,CommandAccepted=15 };
struct Result { bool emit{}; bool release_tx{}; Frame frame{}; };
struct Counters {
    std::uint32_t accepted{}, refused_full{}, invalid{}, replay{}, abandoned{}, commands{}, command_abandoned{};
};
// Single owner / external mutex required. No I/O, dynamic allocation or timers.
class Engine {
public:
    Result receive(const std::uint8_t *wire,std::size_t size,std::uint32_t now);
    Result tick(std::uint32_t now);
    Result abort();
    // Boot diagnostic only: retain across leases; zero is ESP_RST_UNKNOWN.
    void set_reset_reason(std::uint8_t reason) { reset_reason_=reason; }
    Accepted enqueue(const std::uint8_t *native,std::size_t size,std::uint32_t serialized,
                     std::uint32_t now,Priority priority,std::uint32_t expected_generation,
                     std::uint32_t native_uncertainty_ms=0xffffffff);
    std::size_t capacity(Priority priority) const;
    std::size_t queued() const { return count_; }
    bool active() const { return active_; }
    std::uint32_t generation() const { return generation_; }
    std::uint32_t session() const { return session_; }
    const Counters &counters() const { return counters_; }
    bool take_command(std::uint8_t *out,std::size_t capacity,std::size_t &written);
private:
    struct Record {
        std::array<std::uint8_t,kEnvelope+kEncodedMax> bytes{};
        std::size_t size{};
        std::uint64_t order{};
        std::uint16_t sequence{}, served{};
        bool used{}, control{};
    };
    std::array<Record,kRecords> records_{};
    std::size_t count_{};
    int current_{-1};
    std::uint64_t order_{};
    std::uint32_t session_{},retired_{},generation_{},next_sequence_{1},last_request_{},opened_{};
    bool active_{},ack_valid_{};
    std::uint8_t control_run_{};
    std::uint8_t reset_reason_{};
    Frame last_ack_{};
    Result ack_response_{};
    Counters counters_{};
    std::array<std::uint8_t,kNativeMax+6> command_{};
    std::uint32_t next_command_{1};
    std::uint16_t command_sequence_{},command_size_{};
    std::uint8_t command_fragments_{};
    bool command_ready_{},command_complete_{};
    Result response(std::uint8_t kind,std::uint16_t seq=0,std::uint8_t fragment=0) const;
    Result poll(std::uint16_t seq,std::uint8_t fragment,std::uint32_t now);
    Result command(const Frame &request,std::uint32_t now);
};
}
#endif
