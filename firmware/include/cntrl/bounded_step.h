#pragma once
#include <algorithm>

namespace cntrl {
inline int bounded_step(int value, int delta, int minimum, int maximum, bool wrap) {
    const int next = value + delta;
    if (wrap) {
        if (next < minimum) return maximum;
        if (next > maximum) return minimum;
    }
    return std::clamp(next, minimum, maximum);
}
} // namespace cntrl
