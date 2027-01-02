#pragma once
#include "document.h"
#include "midi_state.h"

namespace cntrl {
enum ValueReadKind : uint8_t {
    literal_integer, literal_boolean, named_value, counter_value, midi_cc7, midi_cc14, midi_program, trigger_value, destination_value,
};
enum ValueReadFlag : uint8_t {
    add_value = 1, minimum_value = 2, maximum_value = 4, fallback_value = 8, wrap_value = 16,
};
struct ValueDestination {
    const char *output;
    midi::Parameter parameter;
};
struct ValueRange { int minimum, maximum; };
constexpr unsigned value_read_size = 48;

#ifdef CNTRL_FLASH_ROUTINE
CNTRL_FLASH_ROUTINE(value_range)
#endif
inline ValueRange value_range(const uint8_t *read, const Document &document) {
    switch (read[0]) {
    case literal_boolean: return {0, 1};
    case named_value: {
        const auto *definition = document.value(u16(read + 2));
        return {Values::minimum(definition), Values::maximum(definition)};
    }
    case counter_value: {
        const auto *definition = document.counter(u16(read + 2));
        const int offset = definition[96] >> 4 == 12;
        return {definition[99] + offset, definition[100] + offset};
    }
    case midi_program: return {1, 128};
    case midi_cc14: return {0, 16383};
    case midi_cc7: case trigger_value: return {0, 127};
    default: return {INT16_MIN, INT16_MAX};
    }
}

#ifdef CNTRL_FLASH_ROUTINE
CNTRL_FLASH_ROUTINE(read_value_source)
#endif
inline int read_value_source(const uint8_t *read, const Document &document, const Values *values,
                             const Counters *counters, const midi::MidiState *state, midi::Outputs outputs,
                             int trigger = midi::Parameter::unknown, const ValueDestination *destination = nullptr) {
    const auto index = u16(read + 2);
    switch (read[0]) {
    case literal_integer: case literal_boolean: return Values::number(read + 2);
    case named_value: {
        const auto initial = Values::initial(document.value(index));
        return values ? values->read(document.setup_identity(), index, initial) : initial;
    }
    case counter_value: {
        const auto *definition = document.counter(index);
        const int wire = counters ? counters->value(document.setup_identity(), index, definition[98]) : definition[98];
        return wire + (definition[96] >> 4 == 12);
    }
    case trigger_value: return trigger;
    case midi_cc7: case midi_cc14: case midi_program: case destination_value: {
        if (!state || (read[0] == destination_value && !destination)) return midi::Parameter::unknown;
        const ValueDestination source = read[0] == destination_value ? *destination : ValueDestination{
            reinterpret_cast<const char *>(read + 12),
            {uint8_t(read[0] == midi_cc7 ? midi::Parameter::cc7
                     : read[0] == midi_cc14 ? midi::Parameter::cc14 : midi::Parameter::program),
             uint8_t(read[44] - 1), read[45]},
        };
        const auto *output = outputs.find(source.output);
        return output ? state->parameter_value(output->route, source.parameter) : midi::Parameter::unknown;
    }
    default: return midi::Parameter::unknown;
    }
}

#ifdef CNTRL_FLASH_ROUTINE
CNTRL_FLASH_ROUTINE(adjust_value)
#endif
inline int adjust_value(const uint8_t *read, int value, int minimum, int maximum, bool &limited) {
    if (value == midi::Parameter::unknown && (read[1] & fallback_value)) value = Values::number(read + 10);
    if (value == midi::Parameter::unknown || !(read[1] & add_value)) return value;
    if (read[1] & minimum_value) minimum = Values::number(read + 6);
    if (read[1] & maximum_value) maximum = Values::number(read + 8);
    const int delta = Values::number(read + 4);
    const bool wrap = read[1] & wrap_value;
    if (!wrap && read[0] == destination_value && ((delta > 0 && value >= maximum) || (delta < 0 && value <= minimum))) {
        limited = true;
        return value;
    }
    return bounded_step(value, delta, minimum, maximum, wrap);
}

inline int read_value(const uint8_t *read, const Document &document, const Values *values, const Counters *counters,
                      const midi::MidiState *state, midi::Outputs outputs) {
    const auto range = value_range(read, document);
    bool limited = false;
    return adjust_value(read, read_value_source(read, document, values, counters, state, outputs),
                        range.minimum, range.maximum, limited);
}
} // namespace cntrl
