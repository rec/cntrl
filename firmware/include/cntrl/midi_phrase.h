#pragma once
#include "midi_stream_timeline.h"

namespace cntrl::midi {

struct PhraseEvent {
    uint64_t time = 0;
    uint32_t offset = 0, length = 0, previous = 0, next = 0;
    uint8_t status = 0, first = 0, second = 0, reverse_value = 0;
    bool complete_sysex = false, meta = false;

    bool reverse_time(uint64_t duration) {
        if (time > duration) return false;
        time = duration - time;
        return true;
    }

    bool reverse_message() {
        if (status >= 0xf0) return true;
        Packet packet{uint8_t(status >> 4), {status, first, second}};
        if (!reverse_note(packet, reverse_value)) return false;
        status = packet.bytes[0];
        second = packet.bytes[2];
        if (packet.cin == 11 && first >= 64 && first <= 69)
            std::swap(second, reverse_value);
        return true;
    }
};

} // namespace cntrl::midi
