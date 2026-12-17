#ifndef SCOUT_PRIVATE_POLL_TRANSPORT_HPP
#define SCOUT_PRIVATE_POLL_TRANSPORT_HPP

// Offline prototype only. No UART, GPIO, radio, filesystem or operating-system I/O.
#include <array>
#include <cstddef>
#include <cstdint>

namespace scout_poll {
constexpr std::size_t kWireBytes = 24; // Includes '~' and final LF.
constexpr std::size_t kPayloadBytes = 6;
constexpr std::size_t kMaxOpaque = 240; // Existing Quartermaster protocol line limit.
constexpr std::size_t kEnvelopeBytes = 6; // Length u16 + serialization uptime u32.
constexpr std::size_t kMaxRecord = kEnvelopeBytes + kMaxOpaque;
constexpr std::size_t kQueueRecords = 16;
constexpr std::uint32_t kLeaseMs = 30000;

enum class Kind : std::uint8_t {
    Open = 1, Opened, Poll, Data, Ack, Acked, Empty, Status, Stats, Close, Clock, Time,
    Command, CommandAck, CommandAccepted
};

struct Frame {
    Kind kind{};
    std::uint32_t session{};
    std::uint16_t sequence{};
    std::uint8_t fragment{};
    std::array<std::uint8_t, kPayloadBytes> payload{};
};

std::uint16_t crc16(const std::uint8_t *bytes, std::size_t size);
bool encode(const Frame &frame, std::array<char, kWireBytes> &wire);
bool decode(const char *wire, std::size_t size, Frame &frame);

struct Result {
    bool emit{};
    bool release_tx{}; // Adapter must first drain TX with a bounded wait.
    Frame frame{};
};

struct Counters {
    std::uint32_t accepted{};
    std::uint32_t overflow{};
    std::uint32_t invalid_record{};
    std::uint32_t invalid_request{};
    std::uint32_t replayed_fragments{};
    std::uint32_t abandoned{};
    std::uint32_t sequence_exhausted{};
    std::uint32_t commands_accepted{};
    std::uint32_t commands_abandoned{};
};

// Single-owner state machine. A firmware adapter must serialize calls from
// scan/ESP-NOW producers and the UART task; this class supplies no locking.
class Engine {
public:
    Result receive(const char *wire, std::size_t size, std::uint32_t now_ms);
    Result tick(std::uint32_t now_ms);
    bool enqueue(const std::uint8_t *opaque, std::size_t size,
                 std::uint32_t serialized_at_ms, std::uint32_t now_ms, std::size_t reserved_slots = 0);
    bool active() const { return active_; }
    std::size_t queued() const { return count_; }
    const Counters &counters() const { return counters_; }
    // Returns each fully checked host command at most once. A CommandAccepted
    // response means queued here, not that the logical application succeeded.
    bool take_command(std::uint8_t *out, std::size_t capacity, std::size_t &size);
    // After a partial UART write or adapter error, no further response is safe.
    Result abort();

private:
    struct Record {
        std::array<std::uint8_t, kMaxRecord> bytes{};
        std::uint16_t size{};
        std::uint16_t sequence{};
        std::uint64_t served{};
    };
    std::array<Record, kQueueRecords> records_{};
    std::size_t head_{};
    std::size_t count_{};
    std::uint32_t session_{};
    std::uint32_t retired_session_{};
    std::uint32_t next_sequence_{1};
    std::uint32_t last_request_{};
    std::uint32_t opened_at_{};
    bool active_{};
    bool last_ack_valid_{};
    Frame last_ack_{};
    Counters counters_{};
    std::array<std::uint8_t, kMaxRecord> command_{};
    std::uint32_t next_command_sequence_{1};
    std::uint16_t command_sequence_{};
    std::uint16_t command_size_{};
    std::uint8_t command_received_{};
    bool command_ready_{};
    bool command_complete_{};
    Result close();
    Result response(Kind kind, std::uint16_t sequence, std::uint8_t fragment);
    Result command(const Frame &request, std::uint32_t now_ms);
};

// Bounded line assembler. Malformed/overlong input is discarded through LF;
// it cannot turn into a second command by truncating an oversized line.
class Receiver {
public:
    bool byte(char ch, std::array<char, kWireBytes> &complete);
    void reset();
private:
    std::array<char, kWireBytes> line_{};
    std::size_t size_{};
    bool discard_{};
};
} // namespace scout_poll
#endif
