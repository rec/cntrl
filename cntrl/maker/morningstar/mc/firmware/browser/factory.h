#pragma once
#include <charconv>
#include <cstdint>
#include <cstring>

namespace cntrl::device {
enum class CleanupRequest { unrelated, allowed, changed };

// A bare reset can resume partial cleanup. An archive must still describe
// the exact card generation captured before its first download.
inline CleanupRequest cleanup_request(const char *line, uint64_t generation, bool cleaning) {
    constexpr char prefix[] = "CNTRL FACTORY CLEAN";
    if (!std::strcmp(line, prefix)) return CleanupRequest::allowed;
    if (std::strncmp(line, "CNTRL FACTORY CLEAN ", sizeof(prefix))) return CleanupRequest::unrelated;
    const char *end = line + std::strlen(line);
    uint64_t expected = 0;
    auto parsed = std::from_chars(line + sizeof(prefix), end, expected);
    if (parsed.ec != std::errc{} || parsed.ptr != end || cleaning || expected != generation)
        return CleanupRequest::changed;
    return CleanupRequest::allowed;
}
}
