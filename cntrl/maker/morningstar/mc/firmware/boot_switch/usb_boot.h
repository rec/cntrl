#pragma once
#include <cstdint>

class UsbBootRequest {
public:
    bool update(uint32_t baud, uint32_t now) {
        if (baud == previous_) return false;
        previous_ = baud;
        if (baud == 500000) {
            armed_ = true;
            armed_at_ = now;
            return false;
        }
        const bool requested = armed_ && baud == 576000 && now - armed_at_ <= 2000;
        armed_ = false;
        return requested;
    }

private:
    uint32_t previous_ = 0;
    uint32_t armed_at_ = 0;
    bool armed_ = false;
};
