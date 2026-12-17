#ifndef SCOUT_EXPERIMENTAL_V2_WIRE_HPP
#define SCOUT_EXPERIMENTAL_V2_WIRE_HPP
#include <array>
#include <cstddef>
#include <cstdint>
namespace scout_v2 {
constexpr std::size_t kRequestBytes=24, kReplyBytes=31, kReplyPayload=21;
struct Frame {
    std::uint8_t kind{};
    std::uint32_t session{};
    std::uint16_t sequence{};
    std::uint8_t fragment{};
    std::array<std::uint8_t,kReplyPayload> payload{};
};
std::uint16_t crc16(const std::uint8_t *data,std::size_t size);
bool encode_request(const Frame &frame,std::array<std::uint8_t,kRequestBytes> &wire);
bool decode_request(const std::uint8_t *wire,std::size_t size,Frame &frame);
bool encode_reply(const Frame &frame,std::array<std::uint8_t,kReplyBytes> &wire);
bool decode_reply(const std::uint8_t *wire,std::size_t size,Frame &frame);
}
#endif
