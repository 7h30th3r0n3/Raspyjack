#include "poll_transport.hpp"

#include <algorithm>
#include <limits>

namespace scout_poll {
namespace {
constexpr char kAlphabet[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";
void add(std::uint32_t &value, std::uint32_t amount = 1) {
    const auto limit = std::numeric_limits<std::uint32_t>::max();
    value = amount > limit - value ? limit : value + amount;
}
void put16(std::uint8_t *p, std::uint16_t n) { p[0] = n & 255; p[1] = n >> 8; }
void put32(std::uint8_t *p, std::uint32_t n) {
    for (unsigned i = 0; i < 4; ++i) p[i] = (n >> (8 * i)) & 255;
}
std::uint16_t get16(const std::uint8_t *p) {
    return static_cast<std::uint16_t>(p[0] | (static_cast<unsigned>(p[1]) << 8));
}
std::uint32_t get32(const std::uint8_t *p) {
    std::uint32_t n = 0;
    for (unsigned i = 0; i < 4; ++i) n |= static_cast<std::uint32_t>(p[i]) << (8 * i);
    return n;
}
bool zero(const std::array<std::uint8_t, kPayloadBytes> &p, std::size_t first = 0) {
    return std::all_of(p.begin() + first, p.end(), [](std::uint8_t b) { return b == 0; });
}
int base64_value(char c) {
    if (c >= 'A' && c <= 'Z') return c - 'A';
    if (c >= 'a' && c <= 'z') return c - 'a' + 26;
    if (c >= '0' && c <= '9') return c - '0' + 52;
    if (c == '-') return 62;
    if (c == '_') return 63;
    return -1;
}
bool ack_equal(const Frame &a, const Frame &b) {
    return a.session == b.session && a.sequence == b.sequence &&
           a.fragment == b.fragment && a.payload == b.payload;
}
}

std::uint16_t crc16(const std::uint8_t *bytes, std::size_t size) {
    std::uint16_t crc = 0xffff;
    for (std::size_t i = 0; i < size; ++i) {
        crc ^= static_cast<std::uint16_t>(bytes[i]) << 8;
        for (unsigned bit = 0; bit < 8; ++bit)
            crc = static_cast<std::uint16_t>((crc << 1) ^ ((crc & 0x8000) ? 0x1021 : 0));
    }
    return crc;
}

bool encode(const Frame &frame, std::array<char, kWireBytes> &wire) {
    const auto kind = static_cast<unsigned>(frame.kind);
    if (kind == 0 || kind > 15) return false;
    std::array<std::uint8_t, 16> raw{};
    raw[0] = static_cast<std::uint8_t>(0x10 | kind);
    put32(raw.data() + 1, frame.session);
    put16(raw.data() + 5, frame.sequence);
    raw[7] = frame.fragment;
    std::copy(frame.payload.begin(), frame.payload.end(), raw.begin() + 8);
    put16(raw.data() + 14, crc16(raw.data(), 14));
    wire[0] = '~';
    std::uint32_t accumulator = 0;
    unsigned bits = 0;
    std::size_t out = 1;
    for (auto b : raw) {
        accumulator = (accumulator << 8) | b;
        bits += 8;
        while (bits >= 6) { bits -= 6; wire[out++] = kAlphabet[(accumulator >> bits) & 63]; }
    }
    if (bits) wire[out++] = kAlphabet[(accumulator << (6 - bits)) & 63];
    wire[out++] = '\n';
    return out == wire.size();
}

bool decode(const char *wire, std::size_t size, Frame &frame) {
    if (!wire || size != kWireBytes || wire[0] != '~' || wire[size - 1] != '\n') return false;
    std::array<std::uint8_t, 16> raw{};
    std::uint32_t accumulator = 0;
    unsigned bits = 0;
    std::size_t out = 0;
    for (std::size_t i = 1; i < size - 1; ++i) {
        int value = base64_value(wire[i]);
        if (value < 0) return false;
        accumulator = (accumulator << 6) | static_cast<unsigned>(value);
        bits += 6;
        if (bits >= 8) { bits -= 8; raw[out++] = (accumulator >> bits) & 255; }
    }
    if (out != raw.size() || (accumulator & ((1u << bits) - 1u))) return false;
    if ((raw[0] >> 4) != 1 || (raw[0] & 15) == 0) return false;
    if (get16(raw.data() + 14) != crc16(raw.data(), 14)) return false;
    frame.kind = static_cast<Kind>(raw[0] & 15);
    frame.session = get32(raw.data() + 1);
    frame.sequence = get16(raw.data() + 5);
    frame.fragment = raw[7];
    std::copy(raw.begin() + 8, raw.begin() + 14, frame.payload.begin());
    return true;
}

Result Engine::response(Kind kind, std::uint16_t sequence, std::uint8_t fragment) {
    Result result{};
    result.emit = true;
    result.frame.kind = kind;
    result.frame.session = session_;
    result.frame.sequence = sequence;
    result.frame.fragment = fragment;
    return result;
}

Result Engine::close() {
    Result result{};
    result.release_tx = active_;
    if (active_) retired_session_ = session_;
    active_ = false;
    add(counters_.abandoned, static_cast<std::uint32_t>(count_));
    if (command_ready_ || (command_received_ && !command_complete_)) add(counters_.commands_abandoned);
    head_ = count_ = 0;
    session_ = 0;
    last_ack_valid_ = false;
    command_ = {};
    command_sequence_ = command_size_ = command_received_ = 0;
    command_ready_ = command_complete_ = false;
    return result;
}
Result Engine::abort() { return close(); }
Result Engine::tick(std::uint32_t now_ms) {
    if (active_ && static_cast<std::uint32_t>(now_ms - last_request_) >= kLeaseMs) return close();
    return {};
}

bool Engine::enqueue(const std::uint8_t *opaque, std::size_t size,
                     std::uint32_t serialized_at_ms, std::uint32_t now_ms, std::size_t reserved_slots) {
    // The adapter also calls tick() regularly to observe its release_tx action.
    if (!active_ || static_cast<std::uint32_t>(now_ms - last_request_) >= kLeaseMs) return false;
    if (!opaque || size == 0 || size > kMaxOpaque) { add(counters_.invalid_record); return false; }
    if (reserved_slots >= kQueueRecords || count_ >= kQueueRecords - reserved_slots) {
        add(counters_.overflow); return false;
    }
    if (next_sequence_ > 65535) { add(counters_.sequence_exhausted); return false; }
    Record &record = records_[(head_ + count_) % kQueueRecords];
    record = {};
    record.size = static_cast<std::uint16_t>(size + kEnvelopeBytes);
    record.sequence = static_cast<std::uint16_t>(next_sequence_++);
    put16(record.bytes.data(), static_cast<std::uint16_t>(size));
    put32(record.bytes.data() + 2, serialized_at_ms);
    std::copy(opaque, opaque + size, record.bytes.begin() + kEnvelopeBytes);
    ++count_;
    add(counters_.accepted);
    return true;
}

Result Engine::receive(const char *wire, std::size_t size, std::uint32_t now_ms) {
    Result expired = tick(now_ms);
    // Never combine release of an expired TX lease with a new response.
    if (expired.release_tx) return expired;
    Frame request{};
    if (!decode(wire, size, request)) { add(counters_.invalid_request); return expired; }
    if (request.kind == Kind::Open) {
        if (!request.session || request.sequence || request.fragment || !zero(request.payload)) return expired;
        if (!active_) {
            if (request.session == retired_session_) return expired;
            active_ = true;
            session_ = request.session;
            next_sequence_ = 1;
            next_command_sequence_ = 1;
            opened_at_ = now_ms;
        } else if (request.session != session_) return expired;
        last_request_ = now_ms;
        Result result = response(Kind::Opened, 0, 0);
        put32(result.frame.payload.data(), opened_at_);
        put16(result.frame.payload.data() + 4, kMaxOpaque);
        return result;
    }
    if (!active_ || request.session != session_) return expired;
    if (request.kind == Kind::Command) return command(request, now_ms);
    if (request.kind == Kind::Close && !request.sequence && !request.fragment && zero(request.payload)) return close();
    if ((request.kind == Kind::Status || request.kind == Kind::Clock) &&
        !request.sequence && !request.fragment && zero(request.payload)) {
        last_request_ = now_ms;
        Result result = response(request.kind == Kind::Status ? Kind::Stats : Kind::Time, 0, 0);
        put32(result.frame.payload.data(), request.kind == Kind::Status ? counters_.overflow : now_ms);
        result.frame.payload[4] = static_cast<std::uint8_t>(count_);
        result.frame.payload[5] = (next_sequence_ > 65535 ? 1 : 0) |
                                  (next_command_sequence_ > 65535 ? 2 : 0);
        return result;
    }
    if (request.kind == Kind::Ack && zero(request.payload, 2)) {
        if (last_ack_valid_ && ack_equal(request, last_ack_)) {
            last_request_ = now_ms;
            return response(Kind::Acked, request.sequence, request.fragment);
        }
        if (!count_) return {};
        const Record &record = records_[head_];
        const std::size_t fragments = (record.size + kPayloadBytes - 1) / kPayloadBytes;
        const std::uint64_t all = (std::uint64_t{1} << fragments) - 1;
        if (request.sequence != record.sequence || request.fragment != fragments - 1 ||
            record.served != all || get16(request.payload.data()) != crc16(record.bytes.data(), record.size)) return {};
        last_request_ = now_ms;
        last_ack_ = request;
        last_ack_valid_ = true;
        records_[head_] = {};
        head_ = (head_ + 1) % kQueueRecords;
        --count_;
        return response(Kind::Acked, request.sequence, request.fragment);
    }
    if (request.kind != Kind::Poll || !zero(request.payload)) return {};
    if (!count_) {
        if (request.sequence || request.fragment) return {};
        last_request_ = now_ms;
        return response(Kind::Empty, 0, 0);
    }
    Record &record = records_[head_];
    if ((!request.sequence && request.fragment) ||
        (request.sequence && request.sequence != record.sequence)) return {};
    const std::size_t offset = static_cast<std::size_t>(request.fragment) * kPayloadBytes;
    if (offset >= record.size) return {};
    last_request_ = now_ms;
    const std::uint64_t mask = std::uint64_t{1} << request.fragment;
    if (record.served & mask) add(counters_.replayed_fragments);
    record.served |= mask;
    Result result = response(Kind::Data, record.sequence, request.fragment);
    const auto amount = std::min(kPayloadBytes, static_cast<std::size_t>(record.size) - offset);
    std::copy_n(record.bytes.begin() + offset, amount, result.frame.payload.begin());
    return result;
}

Result Engine::command(const Frame &request, std::uint32_t now_ms) {
    const std::size_t offset = static_cast<std::size_t>(request.fragment) * kPayloadBytes;
    if (!request.sequence || offset >= kMaxRecord) return {};
    if (request.sequence == command_sequence_ && request.fragment < command_received_) {
        const auto amount = std::min(kPayloadBytes, static_cast<std::size_t>(command_size_) - offset);
        if (!std::equal(command_.begin() + offset, command_.begin() + offset + amount,
                        request.payload.begin()) || !zero(request.payload, amount)) return {};
        last_request_ = now_ms;
        const bool last = command_complete_ && offset + kPayloadBytes >= command_size_;
        return response(last ? Kind::CommandAccepted : Kind::CommandAck, request.sequence, request.fragment);
    }
    if (request.sequence != next_command_sequence_ || command_ready_) return {};
    if (!request.fragment) {
        // Header: opaque command byte count, whole command CRC, two zero bytes.
        const auto length = get16(request.payload.data());
        if (!length || length > kMaxOpaque || !zero(request.payload, 4)) return {};
        if (command_received_ && !command_complete_) return {};
        command_ = {};
        command_sequence_ = request.sequence;
        command_size_ = static_cast<std::uint16_t>(length + kEnvelopeBytes);
        command_received_ = 0;
        command_complete_ = false;
    }
    if (request.sequence != command_sequence_ || request.fragment != command_received_ ||
        offset >= command_size_) return {};
    const auto amount = std::min(kPayloadBytes, static_cast<std::size_t>(command_size_) - offset);
    if (!zero(request.payload, amount)) return {};
    std::copy_n(request.payload.begin(), amount, command_.begin() + offset);
    ++command_received_;
    const bool last = offset + kPayloadBytes >= command_size_;
    if (last) {
        const std::size_t length = command_size_ - kEnvelopeBytes;
        if (get16(command_.data() + 2) != crc16(command_.data() + kEnvelopeBytes, length)) {
            // Fail closed for this sequence. A new lease is required; no corrupt
            // command reaches the application and no error burst is generated.
            command_received_ = 0;
            command_size_ = 0;
            command_sequence_ = 0;
            next_command_sequence_ = 65536;
            return {};
        }
        command_complete_ = command_ready_ = true;
        ++next_command_sequence_;
        add(counters_.commands_accepted);
    }
    last_request_ = now_ms;
    return response(last ? Kind::CommandAccepted : Kind::CommandAck, request.sequence, request.fragment);
}

bool Engine::take_command(std::uint8_t *out, std::size_t capacity, std::size_t &size) {
    size = 0;
    if (!command_ready_ || !out || capacity < command_size_ - kEnvelopeBytes) return false;
    size = command_size_ - kEnvelopeBytes;
    std::copy_n(command_.begin() + kEnvelopeBytes, size, out);
    command_ready_ = false;
    return true;
}

bool Receiver::byte(char ch, std::array<char, kWireBytes> &complete) {
    if (ch == '\n') {
        const bool ready = !discard_ && size_ == kWireBytes - 1;
        if (ready) { line_[size_] = ch; complete = line_; }
        reset();
        return ready;
    }
    if (discard_) return false;
    if (ch < 0x20 || ch > 0x7e || size_ >= kWireBytes - 1) { discard_ = true; size_ = 0; return false; }
    line_[size_++] = ch;
    return false;
}
void Receiver::reset() { size_ = 0; discard_ = false; }
} // namespace scout_poll
