#ifndef SCOUT_EXPERIMENTAL_COMPACT_HPP
#define SCOUT_EXPERIMENTAL_COMPACT_HPP
#include <cstddef>
#include <cstdint>
namespace scout_v2 {
constexpr std::size_t kNativeMax = 240;
constexpr std::size_t kEncodedMax = 241;
// Original portable proof. No UART, GPIO, radio, filesystem, heap or callbacks.
// Successful encoding always decodes to the exact input bytes. Noncanonical
// numeric/text spellings and unrecognized native kinds use the opaque form.
bool pack(const std::uint8_t *native, std::size_t size, std::uint8_t *out,
          std::size_t capacity, std::size_t &written);
bool unpack(const std::uint8_t *encoded, std::size_t size, std::uint8_t *out,
            std::size_t capacity, std::size_t &written);
}
#endif
