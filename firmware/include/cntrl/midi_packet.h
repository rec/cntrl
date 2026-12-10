#pragma once
#include <cstdint>

namespace cntrl::midi {
// A complete short message, or up to three bytes of a streamed SysEx.
struct Packet {
    uint8_t cin = 0, bytes[3] = {};
    // Live input identity is internal metadata, never part of the MIDI payload.
    uint16_t source = 65535;
    unsigned size() const {
        static constexpr uint8_t lengths[] = {0, 0, 2, 3, 3, 1, 2, 3, 3, 3, 3, 3, 2, 2, 3, 1};
        return lengths[cin & 15];
    }
    uint32_t packed(unsigned cable = 0) const {
        return cin | (cable << 4) | uint32_t(bytes[0]) << 8
            | uint32_t(bytes[1]) << 16 | uint32_t(bytes[2]) << 24;
    }
};

struct PlaybackTransform {
    int16_t transpose = 0;
    uint8_t output_channel = 0;

    unsigned channels(unsigned source_channels) const {
        return output_channel ? 1u << (output_channel - 1) : source_channels;
    }

    bool apply(Packet &packet) const {
        const unsigned kind = packet.bytes[0] >> 4;
        if (kind < 8 || kind >= 15) return true;
        if (kind <= 10) {
            const int note = int(packet.bytes[1]) + transpose;
            if (note < 0 || note > 127) return false;
            packet.bytes[1] = uint8_t(note);
        }
        if (output_channel) packet.bytes[0] = uint8_t((kind << 4) | (output_channel - 1));
        return true;
    }
};
} // namespace cntrl::midi
