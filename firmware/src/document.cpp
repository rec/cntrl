#include <cntrl/document.h>
#include <cntrl/value_reader.h>

namespace cntrl {
namespace {
enum class ReadType { invalid, integer, boolean };

bool value_address_valid(unsigned kind, unsigned channel, unsigned controller) {
    if (channel < 1 || channel > 16) return false;
    if (kind == midi_cc7) return controller < 128;
    if (kind == midi_cc14) return controller && controller < 32 && controller != 6;
    return kind == midi_program && !controller;
}

bool decode_midi_label(const char *text, uint8_t (&address)[4]) {
    if (std::strncmp(text, "{midi:", 6)) return false;
    for (unsigned i = 0; i < 8; ++i) {
        char ch = text[6 + i];
        unsigned digit = ch >= '0' && ch <= '9' ? unsigned(ch - '0')
            : ch >= 'a' && ch <= 'f' ? unsigned(ch - 'a') + 10 : 16;
        if (digit >= 16) return false;
        address[i / 2] = uint8_t((i % 2 ? unsigned(address[i / 2]) * 16 : 0) + digit);
    }
    return text[14] == '}' && address[0] < midi::max_routes
        && value_address_valid(address[3], address[1], address[2]);
}

template<class CheckOutput>
ReadType operand_valid(const uint8_t *p, const uint8_t *end, const uint8_t *records, unsigned value_count,
                       const uint8_t *counters, unsigned counter_count, CheckOutput output,
                       unsigned destination = 0, const ValueRange *target = nullptr, bool wrap_allowed = false) {
    constexpr unsigned range = minimum_value | maximum_value;
    constexpr unsigned arithmetic = add_value | range | wrap_value;
    if (end - p < int(value_read_size) || p[0] > destination_value || (p[1] & ~(arithmetic | fallback_value))
        || p[46] || p[47]) return ReadType::invalid;
    const unsigned kind = p[0], flags = p[1], index = u16(p + 2);
    const bool boolean = kind == literal_boolean
        || (kind == named_value && index < value_count && records[index * value_definition_size + 64]);
    if ((kind == literal_boolean && index > 1) || (kind == named_value && index >= value_count)
        || (kind == counter_value && index >= counter_count) || (kind >= midi_cc7 && index)
        || (kind == destination_value && !destination) || (boolean && (flags & arithmetic))
        || (!(flags & add_value) && (flags & (range | wrap_value))) || ((flags & wrap_value) && !wrap_allowed)) return ReadType::invalid;
    for (unsigned i = 0; i < 4; ++i)
        if (!(flags & (1u << i)) && u16(p + 4 + i * 2)) return ReadType::invalid;
    if (kind >= midi_cc7 && kind <= midi_program) {
        if (!text_valid(p + 12, 32) || !output(p + 12)
            || !value_address_valid(kind, p[44], p[45])) return ReadType::invalid;
    } else {
        for (unsigned i = 12; i < 46; ++i) if (p[i]) return ReadType::invalid;
    }
    ValueRange domain{INT16_MIN, INT16_MAX};
    switch (kind == destination_value ? destination : kind) {
    case literal_boolean: domain = {0, 1}; break;
    case named_value: {
        const auto *record = records + index * value_definition_size;
        domain = {Values::minimum(record), Values::maximum(record)};
        break;
    }
    case counter_value: {
        const auto *record = counters + index * 104;
        const int shift = record[96] >> 4 == 12;
        domain = {record[99] + shift, record[100] + shift};
        break;
    }
    case midi_cc7: case trigger_value: domain = {0, 127}; break;
    case midi_cc14: domain = {0, 16383}; break;
    case midi_program: domain = {1, 128}; break;
    default: break;
    }
    if (flags & fallback_value) {
        const int fallback = Values::number(p + 10);
        if (fallback < domain.minimum || fallback > domain.maximum) return ReadType::invalid;
    }
    if (flags & add_value) {
        const auto limits = target ? *target : domain;
        const int low = flags & minimum_value ? Values::number(p + 6) : limits.minimum;
        const int high = flags & maximum_value ? Values::number(p + 8) : limits.maximum;
        if (low < limits.minimum || high > limits.maximum || low > high) return ReadType::invalid;
    }
    return boolean ? ReadType::boolean : ReadType::integer;
}

template<class ReadOperand>
bool condition_valid(const uint8_t *&p, const uint8_t *end, unsigned depth, ReadOperand operand) {
    if (p == end || depth >= 8) return false;
    const unsigned op = *p++;
    if (op <= 6) {
        const auto left = operand(p, end);
        if (left == ReadType::invalid) return false;
        p += value_read_size;
        if (op < 2) return op == 1 || left == ReadType::boolean;
        const auto right = operand(p, end);
        if (right != left || (op > 2 && left != ReadType::integer)) return false;
        p += value_read_size;
        return true;
    }
    if (op == 7) return condition_valid(p, end, depth + 1, operand);
    if (op > 9 || p == end) return false;
    const unsigned count = *p++;
    if (!count) return false;
    for (unsigned i = 0; i < count; ++i)
        if (!condition_valid(p, end, depth + 1, operand)) return false;
    return true;
}

#ifdef CNTRL_FLASH_ROUTINE
CNTRL_FLASH_ROUTINE(document_trigger_contexts)
#endif
bool trigger_contexts_valid(const uint8_t *graph, unsigned browser_count, CheckedArray<uint8_t> &reads,
                            const uint8_t *gestures, const uint8_t *hooks, const uint8_t *shifted,
                            const PatchListPrograms &programs) {
    if (reads.empty()) return true;
    constexpr uint8_t reads_trigger = 1, with_event = 2, without_event = 4;
    const unsigned count = reads.size(), switches = u16(graph + 10), named = u16(graph + 14);
    const auto *browser = graph + 16 + count * 4;
    const auto *assignments = browser + browser_count * 2;
    const auto *names = assignments + switches * 72;
    const auto *triggers = names + named * 66;
    const bool have_triggers = triggers != graph + u32(graph + 16);
    auto node = [&](unsigned index) { return graph + u32(graph + 16 + index * 4); };
    CheckedArray<uint16_t> pending;
    if (!pending.reserve(count)) return false;
    for (uint8_t context : {without_event, with_event}) {
        auto push = [&](unsigned index) {
            if (index == 65535) return true;
            if (index >= count || (context == without_event && (reads[index] & reads_trigger))) return false;
            if (reads[index] & context) return true;
            reads[index] |= context;
            return pending.append(uint16_t(index)) != nullptr;
        };
        auto actions = [&](const uint8_t *indices, unsigned size) {
            for (unsigned i = 0; i < size; ++i)
                if (!push(u16(indices + i * 2))) return false;
            return true;
        };
        for (unsigned i = 0; i < switches; ++i) {
            const auto *record = assignments + i * 72;
            const auto *trigger = have_triggers ? triggers + 4 + i * 5 : nullptr;
            const bool incoming_cc = record[0] == 255 && trigger && trigger[0] != 255 && trigger[1] >> 4 == 11;
            if (context == (incoming_cc ? with_event : without_event) && !actions(record + 2, 2)) return false;
        }
        if (context == without_event) {
            if (!actions(browser, browser_count)) return false;
            if (programs.size()) {
                auto program = programs.first();
                for (unsigned i = 0; i < programs.size(); ++i, program = program.next())
                    if (!push(program.node())) return false;
            }
            for (unsigned i = 0; i < switches; ++i) {
                if (gestures && !actions(gestures + i * gesture_record_size, gesture_event_count)) return false;
                if (hooks && !actions(hooks + i * 5, 2)) return false;
                if (shifted && !actions(shifted + i * shifted_action_size, 2 + gesture_event_count)) return false;
            }
            // Scene selection and the controls installed by a patch have their own
            // invocations. They cannot inherit the initial switch's MIDI event.
            for (unsigned i = 0; i < count; ++i) {
                const auto *n = node(i), *p = n + 4;
                if (n[0] != 10) continue;
                if ((p[67] & 16) && !push(i)) return false;
                if ((p[67] & 64) && !push(u16(p + u16(n + 2) - 2
                    - ((p[67] & 4) ? 2 : 0) - ((p[67] & 8) ? 64 : 0)))) return false;
                for (unsigned j = 0; j < p[66]; ++j) {
                    const auto *record = p + 220 + j * binding_record_size;
                    if (!actions(record + 2, 2) || !actions(record + 72, gesture_event_count)
                        || !actions(record + binding_hooks_offset, 2)
                        || !actions(record + binding_shifted_offset, 2 + gesture_event_count)) return false;
                }
            }
        }
        while (!pending.empty()) {
            const auto *n = node(pending.back()), *p = n + 4;
            pending.resize(pending.size() - 1);
            if (n[0] == 5 && !actions(p + 2, u16(p))) return false;
            if ((n[0] == 10 || n[0] == 12) && !push(u16(p))) return false;
            if (n[0] == 24 && !actions(p, 2)) return false;
            if (n[0] == 6 && u16(p) == 65535) {
                for (unsigned i = 0; i < named; ++i) {
                    const auto *name = names + i * 66;
                    if (std::strcmp(reinterpret_cast<const char *>(p + 2), reinterpret_cast<const char *>(name))) continue;
                    if (!push(u16(name + 64))) return false;
                    break;
                }
            }
        }
    }
    for (unsigned i = 0; i < count; ++i)
        if ((reads[i] & reads_trigger) && !(reads[i] & with_event)) return false;
    return true;
}
}

#ifdef CNTRL_FLASH_ROUTINE
CNTRL_FLASH_ROUTINE(document_value_field)
#endif
void Document::value_field(char *text, unsigned size, uint8_t kind, unsigned index,
                           const uint8_t *midi_address, const DisplayValues &values) const {
    uint8_t read[value_read_size] = {};
    read[0] = kind;
    binary::write16(read + 2, uint16_t(index));
    if (midi_address) {
        const auto *output = values.outputs.route(midi_address[0]);
        if (!output || !output->output) { std::snprintf(text, size, "?"); return; }
        std::snprintf(reinterpret_cast<char *>(read + 12), 32, "%s", output->name);
        read[44] = midi_address[1]; read[45] = midi_address[2];
    }
    const auto result = read_value(read, *this, values.named, values.counters, values.midi_state, values.outputs);
    if (result == midi::Parameter::unknown) std::snprintf(text, size, "?");
    else if (kind == named_value && value(index)[64]) std::snprintf(text, size, "%s", result ? "true" : "false");
    else std::snprintf(text, size, "%ld", static_cast<long>(result));
}

void Document::counter_field(char *text, unsigned size, unsigned index, const DisplayValues &values) const {
    value_field(text, size, counter_value, index, nullptr, values);
}

#ifdef CNTRL_FLASH_ROUTINE
CNTRL_FLASH_ROUTINE(document_value_text)
#endif
void Document::value_text(char *text, unsigned size, const char *source, const DisplayValues &values,
                          int bank, int page, int tempo) const {
    unsigned used = 0;
    auto append = [&](const char *replacement) {
        while (*replacement && used + 1 < size) text[used++] = *replacement++;
    };
    while (*source && used + 1 < size) {
        char number[16];
        if (tempo >= 0 && !std::strncmp(source, "\xef\x80\x80", 3)) {
            if (tempo) std::snprintf(number, sizeof(number), "%d", tempo);
            append(tempo ? number : "--"); source += 3;
            continue;
        }
        if ((bank >= 0 && !std::strncmp(source, "{bank:03d}", 10))
            || (page >= 0 && !std::strncmp(source, "{page}", 6))) {
            const bool is_bank = source[1] == 'b';
            std::snprintf(number, sizeof(number), is_bank ? "%03d" : "%d", (is_bank ? bank : page) + 1);
            append(number); source += is_bank ? 10 : 6;
            continue;
        }
        uint8_t address[4];
        if (decode_midi_label(source, address)) {
            value_field(number, sizeof(number), address[3], 0, address, values);
            append(number); source += 15;
            continue;
        }
        const bool named = !std::strncmp(source, "{value:", 7);
        const bool counter_field = !std::strncmp(source, "{counters.", 10);
        bool substituted = false;
        if (named || counter_field) {
            const char *name = source + (named ? 7 : 10);
            const char *end = std::strchr(name, '}');
            if (end) for (unsigned i = 0; i < (named ? value_count() : counters()); ++i) {
                const auto *record = reinterpret_cast<const char *>(named ? value(i) : counter(i));
                if (std::strlen(record) != unsigned(end - name) || std::strncmp(record, name, end - name)) continue;
                value_field(number, sizeof(number), named ? named_value : counter_value, i, nullptr, values);
                append(number); source = end + 1; substituted = true; break;
            }
        }
        if (!substituted) text[used++] = *source++;
    }
    if (size) text[used] = 0;
}

#ifdef CNTRL_FLASH_ROUTINE
CNTRL_FLASH_ROUTINE(document_load)
#endif
bool Document::load(const uint8_t *bytes, unsigned length, const Hardware &hardware) {
    return load(bytes, length, hardware, hardware.global_values());
}
#ifdef CNTRL_FLASH_ROUTINE
CNTRL_FLASH_ROUTINE(document_load_global)
#endif
bool Document::load(const uint8_t *bytes, unsigned length, const Hardware &hardware, const GlobalSettings::Values *globals) {
    const uint8_t *serialized = bytes;
    const unsigned serialized_length = length;
    binary::View persistent;
    if (!binary::open(bytes, length, binary::Kind::setup, persistent)) return false;
    const uint64_t explicit_fields = persistent.global_explicit_mask;
    auto setting = [&](unsigned field, uint32_t fallback) { return GlobalSettings::resolve(globals, explicit_fields, field, fallback); };
    bytes += persistent.offset; length = persistent.length;
    if (length < 76 || std::memcmp(bytes, "CSW1", 4)
        || u16(bytes + 4) != document_version || u16(bytes + 6) < 1
        || u32(bytes + 8) != length || u32(bytes + 24) > 2147483000u
        || checksum(bytes + 28, length - 28) != u32(bytes + 20)) return false;
    unsigned ni = u16(bytes + 12), nc = u16(bytes + 14), np = u16(bytes + 16);
    unsigned meta = 76 + ni * 68 + nc * 68 + np * 82;
    if (ni > max_instruments || nc > max_patch_lists || bool(nc) != bool(np)
        || meta + metadata_header_size + ni * 64 + np * 4 > length
        || std::memcmp(bytes + meta, "CMTA", 4)) return false;
    uint8_t effective_ports[4];
    for (unsigned i = 0; i < 4; ++i) effective_ports[i] = uint8_t(setting(19 + i, bytes[meta + trs_modes_offset + i]));
    uint8_t flags = (bytes[19] & ~uint8_t(8 | 16)) | (setting(3, (bytes[19] & 8) != 0) ? 8 : 0) | (setting(4, (bytes[19] & 16) != 0) ? 16 : 0);
    for (unsigned i = 0; i < 4; ++i) {
        auto mode = midi::TrsMode(effective_ports[i]);
        if (mode > midi::TrsMode::aux || !hardware.supports_trs_mode(i, mode)) return false;
    }
    unsigned nb = u16(bytes + meta + 4);
    if (!u16(bytes + meta + 6) || !u16(bytes + meta + scrolling_offset)) return false;
    for (unsigned i = 0; i < 3; ++i) if (bytes[meta + scrolling_offset + 2 + i] > 3) return false;
    if (bytes[meta + scrolling_offset + 5] > 63) return false;
    if (bytes[meta + scrolling_offset + 6] > 2 || bytes[meta + scrolling_offset + 7] > 1) return false;
    for (unsigned i = 0; i < 4; ++i)
        if (setting(23 + i, (bytes[meta + scrolling_offset + 5] & (4u << i)) != 0) && effective_ports[i] != unsigned(midi::TrsMode::aux)) return false;
    if (setting(29, u16(bytes + meta + 8)) < 2 || setting(30, bytes[meta + 10]) > setting(31, bytes[meta + 11])
        || !setting(31, bytes[meta + 11]) || setting(31, bytes[meta + 11]) > 128) return false;
    if (!u16(bytes + meta + 12)) return false;
    PageSettings right;
    for (unsigned i = 0; i < PageSettings::clock_outputs; ++i) right.words[i] = u16(bytes + meta + pages_offset + 2 * i);
    using R = PageSettings;
    if (!right[R::refresh] || !right[R::clock_timeout] || !right[R::clocks_per_quarter]
        || right[R::clocks_per_quarter] > 960 || !right[R::clock_beats] || right[R::clock_beats] > 16
        || !right[R::tap_intervals] || right[R::tap_intervals] > 8 || right[R::minimum_taps] < 2
        || right[R::minimum_taps] > right[R::tap_intervals] + 1 || !right[R::minimum_interval]
        || right[R::minimum_interval] > right[R::reset_gap] || !right[R::flash_fraction] || right[R::flash_fraction] > 1000
        || !right[R::diameter] || !right[R::annulus] || right[R::title_height] < 8 || right[R::tempo_height] < 8
        || unsigned(right[R::title_height]) * 3 / 2 + 4 + right[R::tempo_height] + right[R::diameter] + 2u * right[R::annulus] + 2u * right[R::padding] > hardware.display_height()
        || unsigned(right[R::diameter]) + 2u * right[R::annulus] + 2u * right[R::padding] > hardware.display_width()
        || !ui_font_valid(right[R::tempo_font]) || !ui_font_valid(right[R::status_font]) || !ui_font_valid(right[R::title_font])
        || !right[R::digits] || right[R::digits] > 4 || right[R::decimals] > 2) return false;
    unsigned names = meta + metadata_header_size + ni * 64 + nb * 8 + np * 4;
    if (bytes[19] & 0x80) {
        if (names + expression_section_size > length) return false;
        for (unsigned i = 0; i < 4; ++i) {
            const uint8_t *p = bytes + names + i * expression_record_size;
            if (!p[32]) continue;
            if (midi::TrsMode(effective_ports[i]) != midi::TrsMode::expression || !text_valid(p, 32)
                || !output_valid(effective_ports, p, hardware, 0xffff, flags)
                || !transport_enabled(reinterpret_cast<const char *>(p), flags, hardware)
                || p[32] > 16 || p[33] > 127 || p[34] > p[35] || p[35] > 127
                || p[36] > 1 || (p[37] & 3) > 2 || (p[37] >> 2) > 16) return false;
        }
        names += expression_section_size;
    }
    if (bytes[19] & 0x20) {
        if (names + clock_section_size > length) return false;
        read_clock(right, bytes + names);
        names += clock_section_size;
        if ((right[R::clock_options] & ~2u) || !right[R::slot1]) return false;
        for (unsigned i = R::slot1; i <= R::slot4; ++i) {
            unsigned bpm = right.words[i];
            if (bpm && (bpm < 20 || bpm > 600 || (i > R::slot1 && !right.words[i - 1]))) return false;
        }
    }
    right.words[R::clock_outputs] = uint16_t(setting(28, right[R::clock_outputs]));
    if (!output_mask_valid(right[R::clock_outputs], effective_ports, flags, hardware)) return false;
    unsigned gestures = names;
    if (bytes[19] & 0x40) names += 5 * gesture_record_size;
    unsigned hooks = names;
    bool has_hooks = names + 4 <= length && !std::memcmp(bytes + names, "CHOK", 4);
    if (has_hooks) names += 29;
    unsigned shifted = names;
    bool has_shifted = names + 4 <= length && !std::memcmp(bytes + names, "CSHF", 4);
    if (has_shifted) names += 4 + 5 * shifted_action_size;
    const unsigned layout = names;
    if (names + 12 > length || std::memcmp(bytes + names, "CPAG", 4)
        || bytes[names + 4] > PageLayout::max_pages || !bytes[names + 5]
        || bytes[names + 6] != 2 || bytes[names + 7] > bytes[names + 4]
        || bool(bytes[names + 7]) != bool(bytes[names + 4]) || bytes[names + 8] > 1
        || (bytes[names + 7] ? bytes[names + 9] >= bytes[names + 7] : bytes[names + 9] != 0)
        || (bytes[names + 10] && bytes[names + 10] != 4) || bytes[names + 11]) return false;
    const PageLayout arrangement{bytes + layout};
    unsigned page_count = arrangement.pages(), displays = arrangement.displays();
    names += arrangement.length();
    if (names > length || arrangement.controllers() > PageLayout::max_controllers) return false;
    if (hardware.display_count() && hardware.display_count() != displays) return false;
    for (unsigned i = 0; i < displays; ++i) {
        const auto *name = reinterpret_cast<const uint8_t *>(arrangement.display_name(i));
        if (!PageLayout::valid_name(name)) return false;
        if (const char *id = hardware.display_id(i))
            if (std::strcmp(id, arrangement.display_name(i))) return false;
        for (unsigned j = 0; j < i; ++j)
            if (!std::strcmp(arrangement.display_name(i), arrangement.display_name(j))) return false;
    }
    for (unsigned i = 0; i < page_count; ++i) {
        const auto *p = arrangement.record(i);
        if (!PageLayout::valid_name(p) || p[32] > PageLayout::contact || p[32] == 0 || p[32] == 2 || p[32] == 13 || p[32] == 18 || (p[32] >= 5 && p[32] <= 9)
            || p[33] > displays || (p[32] == 10 && p[33])
            || (p[32] == PageLayout::memon && (p[33] != 3 || displays != 3))
            || ((p[32] == PageLayout::language || p[32] == PageLayout::time) && p[33] != 2)) return false;
        bool seen[256] = {};
        for (unsigned j = 0; j < displays; ++j) {
            if (p[34 + j] >= displays || seen[p[34 + j]]) return false;
            seen[p[34 + j]] = true;
        }
        for (unsigned j = 0; j < i; ++j)
            if (!std::strcmp(arrangement.name(i), arrangement.name(j))) return false;
    }
    unsigned assigned = 0, minimum = 0;
    bool assigned_pages[PageLayout::max_pages] = {};
    for (unsigned r = 0; r < arrangement.regions(); ++r) {
        const auto *p = arrangement.region(r);
        if (!PageLayout::valid_name(p) || p[32] != assigned || !p[33] || p[33] > page_count - assigned) return false;
        unsigned largest = 0;
        for (unsigned i = 0; i < p[33]; ++i) {
            unsigned page = arrangement.region_page(r,i);
            if (page >= page_count || assigned_pages[page]) return false;
            assigned_pages[page] = true; largest = std::max(largest,arrangement.minimum_displays(page));
        }
        assigned += p[33]; minimum += largest;
        for (unsigned i = 0; i < r; ++i) if (!std::strcmp(arrangement.region_name(r),arrangement.region_name(i))) return false;
    }
    if (assigned != page_count || minimum > displays) return false;
    const unsigned banked_offset = names;
    if (names + 4 <= length && !std::memcmp(bytes + names, "CBPG", 4)) {
        if (!BankedPages::valid(bytes + names, length - names, arrangement)) return false;
        names += u32(bytes + names + 4);
    } else for (unsigned i = 0; i < page_count; ++i) if (arrangement.page(i)[0] == PageLayout::banked) return false;
    if (names + 8 > length || std::memcmp(bytes + names, "CMOV", 4)) return false;
    unsigned movie_count = unsigned(u16(bytes + names + 4)) + u16(bytes + names + 6);
    if (movie_count > (length - names - 8) / 4) return false;
    if (bool(bytes[19] & 1) != bool(u16(bytes + names + 4))) return false;
    names += 8 + movie_count * 4;
    if (names + 6 > length || std::memcmp(bytes + names, "CEND", 4)) return false;
    unsigned endpoints = u16(bytes + names + 4);
    if (endpoints > midi::max_routes || endpoints > (length - names - 6) / 68) return false;
    unsigned routes = 0, output_routes = 0, input_routes = 0;
    for (unsigned i = 0; i < endpoints; ++i) {
        const uint8_t *p = bytes + names + 6 + i * 68;
        if (p[0] >= midi::max_routes || p[1] > 2 || p[2] > 3 || (p[3] > 3 && p[3] != 255)
            || !text_valid(p + 4, 32) || !text_valid(p + 36, 32) || (routes & (1u << p[0]))) return false;
        routes |= 1u << p[0];
        if (p[2] & 1) input_routes |= 1u << p[0];
        if (p[2] & 2) output_routes |= 1u << p[0];
        const auto *connection = hardware.midi_outputs().find(reinterpret_cast<const char *>(p + 4));
        if (!connection || connection->route != p[0] || unsigned(connection->transport) != p[1]
            || (p[3] == 255 ? connection->port != midi::no_port : connection->port != p[3])
            || ((p[2] & 1) && !connection->input) || ((p[2] & 2) && !connection->output)) return false;
        for (unsigned j = 0; j < i; ++j)
            if (!std::strcmp(reinterpret_cast<const char *>(p + 4), reinterpret_cast<const char *>(bytes + names + 6 + j * 68 + 4))) return false;
    }
    if (routes != ((1u << endpoints) - 1) || (right[R::clock_outputs] & ~output_routes)) return false;
    if (bytes[19] & 0x80) {
        unsigned expression = meta + metadata_header_size + ni * 64 + nb * 8 + np * 4;
        for (unsigned i = 0; i < 4; ++i) {
            const uint8_t *p = bytes + expression + i * expression_record_size;
            if (p[32] && (!output_valid(effective_ports, p, hardware, output_routes, flags)
                || (p[37] >> 2 && !output_mask_valid(1u << ((p[37] >> 2) - 1), effective_ports, flags, hardware)))) return false;
        }
    }
    names += 6 + endpoints * 68;
    if (names + 6 > length || std::memcmp(bytes + names, "CINP", 4)) return false;
    unsigned inputs = u16(bytes + names + 4);
    if (inputs > 32 || inputs < hardware.input_count() || inputs > (length - names - 6) / 32) return false;
    for (unsigned i = 0; i < inputs; ++i) {
        const uint8_t *id = bytes + names + 6 + i * 32;
        if (!text_valid(id, 32) || std::strchr(reinterpret_cast<const char *>(id), '+')
            || (i < hardware.input_count() && std::strcmp(reinterpret_cast<const char *>(id), hardware.input_id(i)))) return false;
        for (unsigned j = 0; j < i; ++j)
            if (!std::strcmp(reinterpret_cast<const char *>(id), reinterpret_cast<const char *>(bytes + names + 6 + j * 32))) return false;
    }
    if (inputs > hardware.input_count()) {
        unsigned index = hardware.input_count();
        for (unsigned port = 0; port < 4; ++port) {
            const midi::OutputConnection *connection = nullptr;
            for (const auto &c : hardware.midi_outputs()) if (c.port == port) { connection = &c; break; }
            if (!connection || !hardware.supports_trs_mode(port, midi::TrsMode::aux)) continue;
            for (const char *contact : {"tip", "ring", "both"}) {
                char label[64]; std::snprintf(label, sizeof(label), "%s.%s", connection->name, contact);
                if (index >= inputs || std::strcmp(label, reinterpret_cast<const char *>(bytes + names + 6 + 32 * index++))) return false;
            }
        }
        if (index != inputs) return false;
    }
    names += 6 + inputs * 32;
    unsigned relay_count = 0;
    const uint8_t *relay_records = nullptr;
    if (names + 4 <= length && !std::memcmp(bytes + names, "CREL", 4)) {
        if (names + 6 > length) return false;
        relay_count = u16(bytes + names + 4); relay_records = bytes + names + 6;
        if (!relay_count || relay_count > 32 || relay_count > (length - names - 6) / 33) return false;
        for (unsigned i = 0; i < relay_count; ++i) {
            const uint8_t *p = relay_records + i * 33;
            if (!p[0] || !text_valid(p, 32) || p[32] > 1 || !hardware.supports_relay(reinterpret_cast<const char *>(p))) return false;
            for (unsigned j = 0; j < i; ++j) if (!std::strcmp(reinterpret_cast<const char *>(p), reinterpret_cast<const char *>(relay_records + j * 33))) return false;
        }
        names += 6 + relay_count * 33;
    }
    unsigned counter_count = 0;
    const uint8_t *counter_records = nullptr;
    if (names + 4 <= length && !std::memcmp(bytes + names, "CCNT", 4)) {
        if (length - names < 6) return false;
        counter_count = u16(bytes + names + 4); counter_records = bytes + names + 6;
        if (!counter_count || counter_count > (length - names - 6) / 104) return false;
        for (unsigned i = 0; i < counter_count; ++i) {
            const uint8_t *p = counter_records + i * 104;
            if (!label_valid(p, 64) || !text_valid(p + 64, 32)
                || !output_valid(effective_ports, p + 64, hardware, output_routes, flags)
                || (p[96] >> 4 != 11 && p[96] >> 4 != 12) || p[97] > 127
                || (p[96] >> 4 == 12 && p[97]) || p[99] > p[98] || p[98] > p[100]
                || p[100] > 127 || !u16(p + 101) || u16(p + 101) == 32768 || p[103] > 1) return false;
            for (unsigned j = 0; j < i; ++j)
                if (!std::strcmp(reinterpret_cast<const char *>(p), reinterpret_cast<const char *>(counter_records + j * 104))) return false;
        }
        names += 6 + counter_count * 104;
    }
    unsigned value_count = 0;
    const uint8_t *value_records = nullptr;
    if (names + 4 <= length && !std::memcmp(bytes + names, "CVAL", 4)) {
        if (length - names < 6) return false;
        value_count = u16(bytes + names + 4); value_records = bytes + names + 6;
        if (value_count > (length - names - 6) / value_definition_size) return false;
        for (unsigned i = 0; i < value_count; ++i) {
            const auto *p = value_records + i * value_definition_size;
            const int initial = Values::initial(p);
            const int minimum = Values::minimum(p), maximum = Values::maximum(p);
            const auto *name = reinterpret_cast<const char *>(p);
            if (!label_valid(p, 64) || !std::strcmp(name, "destination") || !std::strcmp(name, "trigger")
                || p[64] > 1 || minimum > initial || initial > maximum
                || (p[64] && (minimum != 0 || maximum != 1))) return false;
            for (unsigned j = 0; j < i; ++j)
                if (!std::strcmp(name, reinterpret_cast<const char *>(value_records + j * value_definition_size))) return false;
        }
        names += 6 + value_count * value_definition_size;
    }
    unsigned streams = 0;
    if (names + 4 <= length && !std::memcmp(bytes + names, "CSTR", 4)) {
        if (length - names < 12) return false;
        unsigned size = u32(bytes + names + 4);
        if (size < 12 || size > length - names) return false;
        streams = names; names += size;
    }
    unsigned pickup = 0;
    if (names + 4 <= length && !std::memcmp(bytes + names, "CPUP", 4)) {
        if (length - names < 9 || bytes[names + 6] > 2) return false;
        unsigned count = u16(bytes + names + 4);
        if (count > length - names - 9) return false;
        for (unsigned i = 0; i < count; ++i) if (bytes[names + 9 + i] > 2) return false;
        pickup = names; names += 9 + count;
    }
    unsigned loop_reset = 0;
    if (names + 4 <= length && !std::memcmp(bytes + names, "CLRS", 4)) {
        if (length - names < 7 || bytes[names + 4] > 1) return false;
        const unsigned count = u16(bytes + names + 5);
        if (count > (length - names - 7) / 7) return false;
        for (unsigned i = 0; i < count; ++i) {
            const auto *p = bytes + names + 7 + i * 7;
            midi::Parameter parameter{p[1],p[2],uint16_t(u16(p + 3)),int32_t(u16(p + 5))};
            if (p[0] >= 16 || !(output_routes & (1u << p[0])) || !parameter.valid()
                || (parameter.kind != midi::Parameter::cc7 && parameter.kind != midi::Parameter::cc14
                    && parameter.kind != midi::Parameter::nrpn7 && parameter.kind != midi::Parameter::nrpn14
                    && parameter.kind != midi::Parameter::rpn14)
                || !output_mask_valid(1u << p[0],effective_ports,flags,hardware)) return false;
            for (unsigned j = 0; j < i; ++j) {
                const auto *other = bytes + names + 7 + j * 7;
                midi::Parameter previous{other[1],other[2],uint16_t(u16(other + 3)),int32_t(u16(other + 5))};
                if (p[0] == other[0] && parameter.overlaps(previous)) return false;
            }
        }
        loop_reset = names; names += 7 + count * 7;
    }
    unsigned looper = 0;
    if (names + 4 <= length && !std::memcmp(bytes + names, "CLOP", 4)) {
        const auto *p = bytes + names;
        if (length - names < 14 || (u16(p + 4) != 1 && u16(p + 4) != 2)
            || (p[4] == 2 && (length - names < 16 || int8_t(p[14]) == -128 || p[15] > 16))
            || !u16(bytes + names + 6)
            || !u16(bytes + names + 8) || (u16(bytes + names + 8) & ~input_routes)
            || !u16(bytes + names + 10) || (u16(bytes + names + 10) & ~output_routes)
            || !u16(bytes + names + 12)) return false;
        unsigned mask = u16(bytes + names + 10);
        if (!output_mask_valid(mask,effective_ports,flags,hardware)
            || hardware.memory_capacity() < hardware.memory_runtime()
            || u32(bytes + meta + scrolling_offset + 8) > hardware.memory_capacity() - hardware.memory_runtime()) return false;
        for (const auto &connection : hardware.midi_outputs()) if (connection.port != midi::no_port
            && (mask & (1u << connection.route)) && !midi::midi_output(midi::TrsMode(effective_ports[connection.port]))) return false;
        // A device-wide USB override can silence a declared input without
        // invalidating the saved capture filters.
        looper = names; names += p[4] == 2 ? 16 : 14;
    }
    unsigned arpeggiator = 0;
    if (names + 4 <= length && !std::memcmp(bytes + names,"CARP",4)) {
        if (length - names < 50) return false;
        const auto *p = bytes + names;
        uint64_t step = uint64_t(u32(p + 18)) | uint64_t(u32(p + 22)) << 32;
        uint64_t gate = uint64_t(u32(p + 26)) | uint64_t(u32(p + 30)) << 32;
        if ((p[4] != 1 && p[4] != 2)
            || (p[4] == 2 && (length - names < 52 || int8_t(p[50]) == -128 || p[51] > 16))
            || p[5] > 1 || p[6] > 8 || p[7] > 15 || !u16(p + 8)
            || !u16(p + 10) || (u16(p + 10) & ~input_routes) || !u16(p + 12) || (u16(p + 12) & ~output_routes)
            || !u16(p + 14) || u16(p + 16) < 2
            || !gate || gate > step || step > (uint64_t(64) << 32)
            || !u32(p + 42) || uint64_t(u32(p + 34)) + u32(p + 38) > u32(p + 42) || !u32(p + 46)
            || !output_mask_valid(u16(p + 12),effective_ports,flags,hardware)) return false;
        unsigned outputs = 0, channels = 0;
        for (unsigned mask = u16(p + 12); mask; mask &= mask - 1) ++outputs;
        for (unsigned mask = u16(p + 8); mask; mask &= mask - 1) ++channels;
        const uint64_t events = u16(p + 14);
        uint64_t required = p[5] ? 104u * outputs
            : 64u * events + 56u * events * outputs + 496u * outputs + 412u * outputs * channels + 16;
        if (u32(bytes + meta + scrolling_offset + 8) < required || hardware.memory_capacity() < hardware.memory_runtime()
            || u32(bytes + meta + scrolling_offset + 8) > hardware.memory_capacity() - hardware.memory_runtime()) return false;
        arpeggiator = names; names += p[4] == 2 ? 52 : 50;
    }
    const bool memon = names + 4 <= length && !std::memcmp(bytes + names, "CMEM", 4);
    if (memon) {
        const auto *p = bytes + names;
        const unsigned size = length - names > 4 ? MemonSettings::record_size(p[4]) : 0;
        if (!size || length - names < size || !MemonSettings::valid(p)
            || !(output_routes & (1u << p[5]))
            || !output_mask_valid(1u << p[5], effective_ports, flags, hardware)) return false;
        bool font = false;
        for (unsigned size = 8; size <= 96 && !font; ++size) font = hardware.supports_font(p[11], size);
        if (!font) return false;
        names += size;
    }
    for (unsigned i = 0; i < page_count; ++i)
    for (unsigned i = 0; i < page_count; ++i)
        if ((arrangement.page(i)[0] == PageLayout::arpeggiator && !arpeggiator)
            || (arrangement.page(i)[0] == PageLayout::memon && !memon)) return false;
    unsigned program_scenes = 0;
    if (names + 4 <= length && !std::memcmp(bytes + names, "CPSC", 4)) {
        if (length - names < 6) return false;
        const unsigned count = u16(bytes + names + 4);
        if (!count || count > (length - names - 6) / 5) return false;
        program_scenes = names;
        names += 6 + count * 5;
    }
    if (names + 4 > length || std::memcmp(bytes + names, "CNAM", 4)) return false;
    unsigned end = names + 4;
    for (unsigned i = 0; i < np * 3; ++i) {
        if (end + 2 > length) return false;
        unsigned size = u16(bytes + end); end += 2;
        if (size == 65535) continue;
        if (end + size > length) return false;
        end += size;
    }
    unsigned graph = end;
    CheckedArray<uint8_t> trigger_reads;
    if (!graph_valid(bytes, length, graph, ni, np, meta, nb, hardware, output_routes, input_routes, inputs,
                     relay_records, relay_count, counter_records, counter_count, looper != 0,
                     value_records, value_count, effective_ports, flags, trigger_reads)) return false;
    if (program_scenes) {
        const auto *section = bytes + program_scenes;
        const unsigned node_count = u16(bytes + graph + 8);
        unsigned previous = 0;
        for (unsigned i = 0; i < u16(section + 4); ++i) {
            const auto *record = section + 6 + i * 5;
            const unsigned key = program_scene_key(record), root = u16(record + 3);
            if (record[0] >= 16 || !(input_routes & (1u << record[0])) || record[1] >= 16
                || record[2] >= 128 || (i && key <= previous) || root >= node_count) return false;
            const auto *node = bytes + graph + u32(bytes + graph + 16 + root * 4);
            if (node[0] == 12) node = bytes + graph + u32(bytes + graph + 16 + u16(node + 4) * 4);
            if (node[0] != 10 || !(node[4 + 67] & 16)) return false;
            previous = key;
        }
    }
    if (!std::memcmp(bytes + banked_offset, "CBPG", 4)) {
        const unsigned views = u16(bytes + banked_offset + 8);
        unsigned definitions = 0;
        for (unsigned n = 0; n < u16(bytes + graph + 8); ++n) definitions += bytes[graph + u32(bytes + graph + 16 + n * 4)] == 17;
        if (definitions != views) return false;
        for (unsigned i = 0; i < views; ++i) {
            const unsigned node = u16(bytes + banked_offset + 12 + i * 4);
            if (node >= u16(bytes + graph + 8)) return false;
            const uint8_t *n = bytes + graph + u32(bytes + graph + 16 + node * 4);
            if (n[0] != 17) return false;
            const uint8_t *p = n + 4;
            for (unsigned b = 0; b < u16(p + 2); ++b) {
                const uint8_t *bank = BankedPages::bank(p, b);
                for (unsigned j = 0; j < u16(bank); ++j) {
                    unsigned patch_node = u16(bank + 2 + j * 2);
                    if (patch_node >= u16(bytes + graph + 8) || bytes[graph + u32(bytes + graph + 16 + patch_node * 4)] != 10) return false;
                }
            }
        }
    }
    if (pickup && u16(bytes + pickup + 4) != u16(bytes + graph + 8)) return false;
    if (streams) {
        CheckedArray<midi::OutputConnection> configured;
        if (!configured.reserve(hardware.midi_outputs().count)) return false;
        for (auto connection : hardware.midi_outputs()) {
            connection.input = bool(input_routes & (1u << connection.route));
            connection.output = bool(output_routes & (1u << connection.route));
            if (connection.port != midi::no_port
                && !midi::midi_output(midi::TrsMode(effective_ports[connection.port])))
                connection.input = connection.output = false;
            if (!configured.append(connection)) return false;
        }
        if (!midi::Streams::valid(bytes + streams, u32(bytes + streams + 4),
            {configured.data(), unsigned(configured.size())}, u16(bytes + graph + 8))) return false;
    }
    unsigned switch_count = u16(bytes + graph + 10);
    unsigned switch_start = graph + 16 + u16(bytes + graph + 8) * 4 + np * 2;
    if (has_hooks) {
        for (unsigned b = 0; b < 5; ++b) {
            const uint8_t *p = bytes + hooks + 4 + b * 5;
            bool switch_assigned = b < switch_count && bytes[switch_start + b * 72] != 255;
            for (unsigned j = 0; j < 2; ++j)
                if (u16(p + j * 2) != 65535 && (!switch_assigned || u16(p + j * 2) >= u16(bytes + graph + 8))) return false;
            if (p[4] > 1 || (p[4] && u16(p) == 65535)) return false;
        }
    }
    if (bytes[19] & 0x40) {
        for (unsigned b = 0; b < 5; ++b) {
            const uint8_t *p = bytes + gestures + b * gesture_record_size;
            bool gesture_assigned = b < switch_count && bytes[switch_start + b * 72] != 255
                && bytes[switch_start + b * 72 + 1] == 0;
            if (!gestures_valid(p, u16(bytes + graph + 8), gesture_assigned)) return false;
        }
    }
    if (has_shifted) {
        for (unsigned b = 0; b < 5; ++b) {
            const uint8_t *p = bytes + shifted + 4 + b * shifted_action_size;
            const uint8_t *record = b < switch_count ? bytes + switch_start + b * 72 : nullptr;
            bool configured = u16(p) != 65535;
            unsigned count = u16(bytes + graph + 8);
            if (configured && (!record || record[0] == 255 || record[1] >= switch_cycle_press || u16(p) >= count
                || (record[1] == 0 ? u16(p + 2) != 65535 : u16(p + 2) >= count))) return false;
            if (!configured && u16(p + 2) != 65535) return false;
            if (!gestures_valid(p + 4, count, configured && record && record[1] == 0)) return false;
        }
    }
    end += u32(bytes + graph + 4);
    if (end + 16 > length || std::memcmp(bytes + end, "CDSP", 4)) return false;
    unsigned styles = end + 16, ns = u16(bytes + end + 4), pages = u16(bytes + end + 6);
    unsigned nt = u16(bytes + end + 8), page_bytes = u16(bytes + end + 10);
    unsigned page_start = styles + ns * 16, texts = page_start + page_bytes;
    if (!pages || texts > length) return false;
    for (unsigned i = 0; i < switch_count; ++i) {
        const auto *record = bytes + switch_start + i * 72;
        if (record[0] == 255 ? u16(record + 70) != 65535 : u16(record + 70) >= pages) return false;
    }
    unsigned contact_style = 0;
    for (unsigned i = 0; i < ns; ++i) {
        const auto *style = bytes + styles + i * 16;
        if (i + 1 == ns && style[3] == contact_style_flag) {
            if (style[0] == 255) return false;
            contact_style = i + 1;
        }
        if (!graphics_valid(style, hardware, false, contact_style ? contact_style_flag : 0)) return false;
    }
    unsigned cursor = page_start;
    bool live_labels = false;
    for (unsigned i = 0; i < pages; ++i) {
        if (cursor >= texts || bytes[cursor] > max_lines) return false;
        unsigned count = bytes[cursor++];
        if (cursor + count * 8 > texts) return false;
        for (unsigned j = 0; j < count; ++j, cursor += 8) {
            const uint8_t *p = bytes + cursor;
            if ((p[0] > 7 && (p[0] < 16 || p[0] > 26) && p[0] != 255)
                || p[1] > 1 || u16(p + 2) >= ns || u16(p + 6) >= nt) return false;
            live_labels |= p[0] == 26;
            if (contact_style == unsigned(u16(p + 2)) + 1) return false;
            const uint8_t *g = bytes + styles + u16(p + 2) * 16;
            if (u16(p + 4) < g[2] || u16(p + 4) >= hardware.display_width() - g[2]) return false;
        }
    }
    if (cursor != texts) return false;
    for (unsigned i = 0; i < nt; ++i) {
        if (cursor + 2 > length) return false;
        unsigned size = u16(bytes + cursor); cursor += 2;
        if (!size || size > 64 || cursor + size > length || !label_valid(bytes + cursor, size)) return false;
        cursor += size;
    }
    if (live_labels) {
        for (unsigned page = page_start; page < texts;) {
            unsigned count = bytes[page++];
            for (unsigned i = 0; i < count; ++i, page += 8) {
                if (bytes[page] != 26) continue;
                unsigned index = u16(bytes + page + 6), position = texts;
                while (index--) position += 2 + u16(bytes + position);
                const auto *label = reinterpret_cast<const char *>(bytes + position + 2);
                uint8_t address[4];
                if (decode_midi_label(label, address) && !label[15]) {
                    if (!(output_routes & (1u << address[0]))
                        || !output_mask_valid(1u << address[0], effective_ports, flags, hardware)) return false;
                } else {
                    if (std::strncmp(label, "{value:", 7)) return false;
                    const char *name = label + 7, *end = std::strchr(name, '}');
                    if (!end || end[1]) return false;
                    bool found = false;
                    for (unsigned j = 0; j < value_count; ++j) {
                        const auto *record = reinterpret_cast<const char *>(value_records + j * value_definition_size);
                        if (std::strlen(record) == unsigned(end - name) && !std::strncmp(record, name, end - name)) {
                            found = true; break;
                        }
                    }
                    if (!found) return false;
                }
            }
        }
    }
    const unsigned source_length = u32(bytes + end + 12);
    if (source_length > length - cursor) return false;
    cursor += source_length;
    unsigned artwork = 0;
    if (cursor != length) {
        if (length - cursor < 20 || std::memcmp(bytes + cursor, "CART", 4)
            || std::memcmp(bytes + length - 8, "AEND", 4) || u32(bytes + length - 4) != length - cursor) return false;
        const unsigned total = u32(bytes + cursor + 4), bindings = u32(bytes + cursor + 8);
        if (bindings > total || total - bindings != ns || total > 65535 || total > (length - cursor - 20) / 8) return false;
        artwork = cursor;
        for (unsigned i = 0; i < total; ++i) {
            const auto *entry = bytes + artwork + 12 + i * 8;
            const unsigned width = u16(entry), height = u16(entry + 2), offset = u32(entry + 4);
            if (!offset) {
                if (width || height) return false;
            } else if (!width || !height || offset < 12 + 8 * total || offset > length - artwork - 8
                || uint64_t(width) * height * 2 > length - artwork - 8 - offset) return false;
        }
    }
    for (unsigned i = 0; i < ni; ++i)
        if (!text_valid(bytes + meta + metadata_header_size + i * 64, 32)
            || !text_valid(bytes + meta + metadata_header_size + 32 + i * 64, 32)) return false;
    for (unsigned b = 0; b < nb; ++b) {
        const uint8_t *m = bytes + meta + metadata_header_size + ni * 64 + b * 8;
        if (u16(m) >= ni || u32(m + 2) == 0xffffffffu
            || (m[6] > 127 && m[6] != 255) || (m[7] > 127 && m[7] != 255)
            || (m[6] == 255 && m[7] == 255)) return false;
        for (unsigned j = 0; j < b; ++j) {
            const uint8_t *other = bytes + meta + metadata_header_size + ni * 64 + j * 8;
            if (u16(m) == u16(other) && u32(m + 2) == u32(other + 2)) return false;
        }
    }
    for (unsigned s = 0; s < 3; ++s) {
        const uint8_t *p = bytes + 28 + s * 16;
        if (!graphics_valid(p, hardware)) return false;
    }
    for (unsigned i = 0; i < ni; ++i) {
        const uint8_t *p = bytes + 76 + i * 68;
        if (!text_valid(p, 32) || !text_valid(p + 32, 32) || p[64] > 15
            || p[65] || p[66] || p[67]
            || !output_valid(effective_ports, p + 32, hardware, output_routes, flags)) return false;
        for (unsigned j = 0; j < i; ++j)
            if (!std::strcmp(reinterpret_cast<const char *>(p),
                             reinterpret_cast<const char *>(bytes + 76 + j * 68))) return false;
    }
    unsigned next = 0;
    for (unsigned c = 0; c < nc; ++c) {
        const uint8_t *p = bytes + 76 + ni * 68 + c * 68;
        unsigned start = u16(p + 64), count = u16(p + 66);
        if (!label_valid(p, 64) || !count || start != next || start + count > np) return false;
        for (unsigned j = start; j < start + count; ++j) {
            const uint8_t *q = bytes + 76 + ni * 68 + nc * 68 + j * 82;
            bool function = u16(q) == 65535;
            if (function ? ((q[9] && (!hardware.supports_function(q[9]) || q[9] != 1 || (!button_pair_valid(q[10]) || unsigned(q[10]) >= (1u << hardware.input_count())))) || (!q[9] && q[10]) || q[11] || q[4] || q[5] != 255 || q[6] != 255 || q[7] != 255 || q[8] != 255 || u16(q + 2) != c || !label_valid(q + 12, 64)) : (u16(q) >= ni || u16(q + 2) != c || q[4] > 127
                || q[9] || q[10] || q[11] || !label_valid(q + 12, 64))) return false;
            for (unsigned k = 5; k < 9; ++k) if (q[k] > 127 && q[k] != 255) return false;
            uint32_t bank = u32(bytes + meta + metadata_header_size + ni * 64 + nb * 8 + j * 4);
            bool mapped = bank == 0xffffffffu && q[5] == 255 && q[6] == 255;
            for (unsigned b = 0; b < nb; ++b) {
                const uint8_t *m = bytes + meta + metadata_header_size + ni * 64 + b * 8;
                if (u16(m) == u16(q) && u32(m + 2) == bank && m[6] == q[5] && m[7] == q[6]) mapped = true;
            }
            if (!mapped) return false;
            for (unsigned s = 0; s < 3; ++s) {
                unsigned page = u16(q + 76 + s * 2);
                if (!function && page == learned_patch_page) continue;
                if (page >= pages) return false;
                const uint8_t *entry = bytes + page_start;
                while (page--) entry += 1 + entry[0] * 8;
                unsigned lines = *entry++, height = 0;
                for (unsigned k = 0; k < lines; ++k, entry += 8) {
                    const uint8_t *g = bytes + styles + u16(entry + 2) * 16;
                    if (g[2] != bytes[30 + s * 16]) return false;
                    height += u16(g + 8);
                }
                if (height + 2u * bytes[30 + s * 16] > hardware.display_height()) return false;
            }
        }
        next += count;
    }
    if (next != np) return false;
    auto patch_list_programs = PatchListPrograms::from_setup(serialized, serialized_length, persistent.offset + length);
    if (!patch_list_programs.valid(ni, u16(bytes + graph + 8), pages)) return false;
    if (!trigger_contexts_valid(bytes + graph, np, trigger_reads,
        bytes[19] & 0x40 ? bytes + gestures : nullptr, has_hooks ? bytes + hooks + 4 : nullptr,
        has_shifted ? bytes + shifted + 4 : nullptr, patch_list_programs)) return false;
    data_ = serialized; length_ = serialized_length; core_ = persistent.offset;
    core_length_ = length; opaque_ = persistent.opaque;
    instruments_ = ni; patch_lists_ = nc; patches_ = np;
    styles_ = styles + core_; pages_ = page_start + core_; texts_ = texts + core_;
    artwork_ = artwork ? artwork + core_ : 0;
    contact_style_ = contact_style;
    graph_ = graph + core_; streams_ = streams ? streams + core_ : 0;
    pickup_ = pickup ? pickup + core_ : 0; looper_ = looper ? looper + core_ : 0;
    loop_reset_ = loop_reset ? loop_reset + core_ : 0;
    live_labels_ = live_labels;
    globals_ = globals; explicit_fields_ = explicit_fields;
    global_mask_offset_ = persistent.auxiliary_record_offset;
    return true;
}

bool Document::gestures_valid(const uint8_t *p, unsigned count, bool assigned) {
    unsigned debounce = u16(p + gesture_debounce_offset);
    if (debounce && (!assigned || debounce > 1000 || u16(p + gesture_debounce_offset + 2) < debounce
        || u16(p + gesture_debounce_offset + 4) < debounce || u16(p + gesture_debounce_offset + 6) < debounce
        || (u16(p + 4) != 65535 && u16(p + 2) == 65535 && u16(p + 10) == 65535)
        || (u16(p + 8) != 65535 && u16(p + 6) == 65535)
        || (u16(p + 14) != 65535 && u16(p + 12) == 65535)
        || (u16(p + 18) != 65535 && u16(p + 16) == 65535)
        || (u16(p + 22) != 65535 && u16(p + 20) == 65535))) return false;
    for (unsigned j = 0; j < gesture_event_count; ++j)
        if (u16(p + j * 2) != 65535 && (!debounce || u16(p + j * 2) >= count)) return false;
    return true;
}

#ifdef CNTRL_FLASH_ROUTINE
CNTRL_FLASH_ROUTINE(document_switch_actions_valid)
#endif
bool Document::switch_actions_valid(const uint8_t *graph, unsigned size, unsigned count, const uint8_t *record) {
    const unsigned mode = record[1], on = u16(record + 2), off = u16(record + 4);
    if (mode > switch_cycle_both || on >= count) return false;
    if (mode == switch_momentary) return off < count;
    if (off != 65535) return false;
    if (mode == switch_press) return true;
    if (mode < switch_cycle_press) return false;
    const unsigned offset = u32(graph + 16 + on * 4);
    return offset <= size && size - offset >= 6 && graph[offset] == 5
        && u16(graph + offset + 4) >= (graph[offset + 1] ? 1 : 2);
}
#ifdef CNTRL_FLASH_ROUTINE
CNTRL_FLASH_ROUTINE(document_trigger_valid)
#endif
bool Document::trigger_valid(const uint8_t *trigger, unsigned mode, unsigned inputs) {
    const unsigned route = trigger[0], kind = trigger[1] >> 4;
    return route == 255 || (route < 16 && (inputs & (1u << route))
        && (kind == 8 || kind == 9 || kind == 11) && trigger[2] < 128
        && (trigger[3] < 128 || trigger[3] == 255) && trigger[4] <= 1
        && !(trigger[4] && kind == 8) && (!mode || mode >= switch_cycle_press));
}
#ifdef CNTRL_FLASH_ROUTINE
CNTRL_FLASH_ROUTINE(document_graph_valid)
#endif
bool Document::graph_valid(const uint8_t *bytes, unsigned document_length, unsigned start,
                        unsigned instruments, unsigned browser_count, unsigned metadata,
                        unsigned mappings, const Hardware &hardware, unsigned output_routes, unsigned input_routes, unsigned input_count,
                        const uint8_t *relay_records, unsigned relay_count,
                        const uint8_t *counter_records, unsigned counter_count, bool looper,
                        const uint8_t *value_records, unsigned value_count,
                        const uint8_t *ports, uint8_t flags, CheckedArray<uint8_t> &trigger_reads) {
    if (start > document_length || document_length - start < 16 || std::memcmp(bytes + start, "CPAT", 4)) return false;
    const uint8_t *g = bytes + start;
    unsigned size = u32(g + 4), count = u16(g + 8), switches = u16(g + 10), named = u16(g + 14);
    unsigned browser = 16 + count * 4, assignments = browser + browser_count * 2;
    unsigned names = assignments + switches * 72, first = names + named * 66;
    if (size > document_length - start || size < first || u16(g + 12) != browser_count || switches > 5) return false;
    for (unsigned i = 0; i < browser_count; ++i) if (u16(g + browser + i * 2) >= count) return false;
    unsigned buttons = 0, physical_switches = 0;
    for (unsigned i = 0; i < switches; ++i) {
        const uint8_t *s = g + assignments + i * 72;
        if (!label_valid(s + 6, 64) || !switch_actions_valid(g, size, count, s)) return false;
        if (s[0] == 255) {
            if (s[1] != switch_press || u16(s + 70) != 65535) return false;
        } else {
            if (s[0] >= input_count || s[0] == hardware.control_input(ControlRole::back) || (buttons & (1u << s[0]))
                || ++physical_switches > hardware.switch_capacity()) return false;
            buttons |= 1u << s[0];
        }
    }
    for (unsigned i = 0; i < named; ++i) {
        const uint8_t *n = g + names + i * 66;
        if (!label_valid(n, 64) || u16(n + 64) >= count) return false;
        for (unsigned j = 0; j < i; ++j) if (!std::strcmp(reinterpret_cast<const char *>(n),
            reinterpret_cast<const char *>(g + names + j * 66))) return false;
    }
    if (count && u32(g + 16) != first) {
        const unsigned length = 4 + switches * 5;
        if (!switches || size - first < length || std::memcmp(g + first, "CTRG", 4)) return false;
        for (unsigned i = 0; i < switches; ++i) {
            const auto *trigger = g + first + 4 + i * 5, *record = g + assignments + i * 72;
            if (!trigger_valid(trigger, record[1], input_routes) || (record[0] == 255 && trigger[0] == 255)) return false;
        }
        first += length;
    } else if (physical_switches != switches) return false;
    auto output = [&](const uint8_t *name) { return output_valid(ports, name, hardware, output_routes, flags); };
    for (unsigned i = 0; i < count; ++i) {
        unsigned offset = u32(g + 16 + i * 4);
        if (offset != first || offset > size || size - offset < 4) return false;
        const uint8_t *n = g + offset, *p = n + 4;
        unsigned length = u16(n + 2);
        bool needs_trigger = false;
        if (length > size - offset - 4) return false;
        first = offset + 4 + length;
        switch (n[0]) {
        case 1:
            if (n[1] || length != 11 || u16(p) >= instruments || p[2] > 127) return false;
            for (unsigned j = 3; j < 7; ++j) if (p[j] > 127 && p[j] != 255) return false;
            {
                uint32_t bank = u32(p + 7);
                bool mapped = bank == 0xffffffffu && p[3] == 255 && p[4] == 255;
                for (unsigned j = 0; j < mappings; ++j) {
                    const uint8_t *m = bytes + metadata + metadata_header_size + instruments * 64 + j * 8;
                    if (u16(m) == u16(p) && u32(m + 2) == bank && m[6] == p[3] && m[7] == p[4]) mapped = true;
                }
                if (!mapped) return false;
            }
            break;
        case 2:
            if ((n[1] != 0 && n[1] != 1 && n[1] != 2 && n[1] != 4 && n[1] != 9 && n[1] != 10)
                || length <= 32 || !text_valid(p, 32)
                || !output_valid(ports, p, hardware, output_routes, flags)
                || !((n[1] == 4 || n[1] == 10) ? midi::stream_valid(p + 32, length - 32) : midi::message_valid(p + 32, length - 32))) return false;
            if (n[1] == 10) {
                midi::Parameter parameter;
                if (!parameter.decode_messages(p + 32, length - 32)) return false;
            }
            if (n[1] == 0 && (length != 35 || p[32] >> 4 != 11)) return false;
            if (n[1] == 2 && (length != 35 || p[32] >> 4 != 14)) return false;
            if (n[1] == 9 && p[32] != 0xf0) return false;
            if (n[1] == 4) {
                if (length != 44 || p[32] >> 4 != 11) return false;
                constexpr unsigned controllers[] = {99, 98, 6, 38};
                for (unsigned j = 0; j < 4; ++j)
                    if (p[32 + j * 3] != p[32] || p[33 + j * 3] != controllers[j]) return false;
            }
            break;
        case 3:
            if (n[1] || length != 5 || p[0] < 1 || p[0] > 19 || p[0] == 9
                || (p[0] >= 11 && p[0] != 19 && !hardware.switch_capacity())
                || (p[0] == 1 && u32(p + 1) > 255) || (p[0] == 2 && u32(p + 1) > 1)
                || (p[0] > 2 && u32(p + 1))) return false;
            break;
        case 4:
            if (n[1] || length != 1 || (!button_pair_valid(p[0]) || unsigned(p[0]) >= (1u << hardware.input_count())) || !hardware.supports_function(1)) return false;
            break;
        case 5: {
            if (length < 2 || length != 2u + u16(p) * (n[1] ? 3u : 2u)) return false;
            for (unsigned j = 0; j < u16(p); ++j) if (u16(p + 2 + j * 2) >= count) return false;
            if (n[1]) {
                if (n[1] > recorder_cycle || !u16(p) || (n[1] == looper_cycle && !looper)) return false;
                const auto *states = p + 2 + u16(p) * 2;
                const unsigned limit = n[1] == looper_cycle ? looper_state_count : recorder_state_count;
                unsigned seen = 0;
                for (unsigned j = 0; j < u16(p); ++j) {
                    if (states[j] >= limit || (seen & (1u << states[j]))) return false;
                    seen |= 1u << states[j];
                }
            }
            break;
        }
        case 21:
            if (!looper || length != 126 || !p[0] || p[0] > 6 || p[1] > 2
                || !u16(p + 122) || !u16(p + 124) || (u16(p + 124) & ~input_routes)) return false;
            [[fallthrough]];
        case 8: {
            const uint8_t *playback = p + (n[0] == 21 ? 2 : 0);
            uint64_t speed = 0;
            if (n[1] || (n[0] == 8 && length != 120)
                || (playback[0] && !text_valid(playback, 96)) || !u16(playback + 96)
                || playback[118] > 33 || int8_t(playback[119]) == -128
                || (u16(playback + 96) & ~output_routes)
                || !output_mask_valid(u16(playback + 96), ports, flags, hardware)) return false;
            for (unsigned j = 0; j < 96 && playback[j]; ++j)
                if (playback[j] == '/' || playback[j] == '\\') return false;
            std::memcpy(&speed, playback + 110, 8);
            if (!positive_finite_binary64(speed)) return false;
            break;
        }
        case 9:
            if (n[1] == 1) {
                if (length) return false;
            } else if (n[1] || length != 4 || !u16(p) || !u16(p + 2) || (u16(p + 2) & ~input_routes)) return false;
            break;
        case 15:
            if (!looper || n[1] || length != 97 || p[0] == 6 || p[0] > 8) return false;
            if (p[0] == 5) {
                if (!text_valid(p + 1,96) || !std::strcmp(reinterpret_cast<const char *>(p + 1),".") || !std::strcmp(reinterpret_cast<const char *>(p + 1),"..")) return false;
                for (unsigned j = 1; j < 97 && p[j]; ++j) if (p[j] == '/' || p[j] == '\\') return false;
            } else for (unsigned j = 1; j < 97; ++j) if (p[j]) return false;
            break;
        case 10: {
            const unsigned style = length >= 220 ? p[67] & 3 : 0;
            if (!hardware.switch_capacity() || n[1] > 3 || length < 220 || u16(p) >= count || !label_valid(p + 2, 64)
                || p[66] > 8 || p[66] > input_count || style > 2
                || ((p[67] & 96) && !(p[67] & 16))
                || length != 220u + binding_record_size * p[66] + (style == 1 ? binding_view_header_size + binding_view_record_size * p[66] : style == 2 ? 16 : 0) + ((p[67] & 4) ? 2 : 0) + ((p[67] & 8) ? 64 : 0) + ((p[67] & 64) ? 2 : 0) + ((p[67] & 128) ? p[66] * 5 : 0)) return false;
            if ((p[67] & 64) && u16(p + length - ((p[67] & 4) ? 2 : 0) - ((p[67] & 8) ? 64 : 0) - 2) >= count) return false;
            if ((p[67] & 8) && !label_valid(p + length - ((p[67] & 4) ? 66 : 64), 64)) return false;
            if (style == 2 && !graphics_valid(p + 220 + binding_record_size * p[66], hardware, true)) return false;
            if (style == 1) {
                const uint8_t *v = p + 220 + binding_record_size * p[66];
                if (p[66] > 6 || v[32] > 3 || !label_valid(v + 33, 64)
                    || !graphics_valid(v, hardware, true) || !graphics_valid(v + 16, hardware, true)) return false;
                for (unsigned j = 0; j < p[66]; ++j) {
                    const uint8_t *s = v + binding_view_header_size + j * binding_view_record_size;
                    if (!graphics_valid(s, hardware, true) || !graphics_valid(s + 16, hardware, true) || !label_valid(s + 32, 64)) return false;
                }
            }
            for (unsigned j = 0; j < 4; ++j) {
                const uint8_t *e = p + 68 + j * expression_record_size;
                if (!e[32]) continue;
                if (e[32] > 16 || e[33] > 127 || e[34] > e[35] || e[35] > 127 || e[36] > 1 || (e[37] & 3) > 2 || (e[37] >> 2) > 16
                    || ports[j] != unsigned(midi::TrsMode::expression)
                    || !output_valid(ports, e, hardware, output_routes, flags)) return false;
                if (e[37] >> 2 && !output_mask_valid(1u << ((e[37] >> 2) - 1), ports, flags, hardware)) return false;
            }
            unsigned assigned = 0;
            const auto *triggers = p + length - ((p[67] & 4) ? 2 : 0)
                - ((p[67] & 8) ? 64 : 0) - ((p[67] & 64) ? 2 : 0)
                - ((p[67] & 128) ? p[66] * 5 : 0);
            for (unsigned j = 0; j < p[66]; ++j) {
                const uint8_t *s = p + 220 + j * binding_record_size;
                if (p[67] & 128) {
                    const auto *t = triggers + j * 5;
                    if (!trigger_valid(t, s[1], input_routes) || (t[0] != 255
                        && (u16(s + 72 + gesture_debounce_offset)
                            || u16(s + binding_shifted_offset) != 65535))) return false;
                }
                if (s[0] >= input_count || (assigned & (1u << s[0])) || !label_valid(s + 6, 64)
                    || !switch_actions_valid(g, size, count, s) || u16(s + 70) < 65534) return false;
                assigned |= 1u << s[0];
                if (!gestures_valid(s + 72, count, !s[1]) || s[binding_hooks_offset + 4] > 1 || (s[binding_hooks_offset + 4] && u16(s + binding_hooks_offset) == 65535)) return false;
                for (unsigned k = 0; k < 2; ++k) if (u16(s + binding_hooks_offset + k * 2) != 65535 && u16(s + binding_hooks_offset + k * 2) >= count) return false;
                for (unsigned k = 0; k < 2 + gesture_event_count; ++k) if (u16(s + binding_shifted_offset + k * 2) != 65535 && u16(s + binding_shifted_offset + k * 2) >= count) return false;
                if (u16(s + binding_shifted_offset) != 65535 && (s[1] >= switch_cycle_press
                    || (s[1] ? u16(s + binding_shifted_offset + 2) == 65535 : u16(s + binding_shifted_offset + 2) != 65535))) return false;
                if (!gestures_valid(s + binding_shifted_offset + 4, count, u16(s + binding_shifted_offset) != 65535 && !s[1])) return false;
            }
            break;
        }
        case 11: {
            if (n[1] || length != 37 || !text_valid(p, 32) || p[32] > 3 || (p[32] == 3 ? !u32(p + 33) || u32(p + 33) > 65535 : u32(p + 33) != 0)) return false;
            bool found = false;
            for (unsigned j = 0; j < relay_count; ++j) if (!std::strcmp(reinterpret_cast<const char *>(p), reinterpret_cast<const char *>(relay_records + j * 33))) found = true;
            if (!found) return false;
            break;
        }
        case 12:
            if (n[1] || length != 2 || u16(p) >= count) return false;
            break;
        case 13:
            if (n[1] || length != 73 || !text_valid(p, 72) || p[72] > 1) return false;
            break;
        case 14:
            if (n[1] || length != 3 || u16(p) >= counter_count || p[2] > 1) return false;
            break;
        case 17: {
            if (n[1] > 4 || length < 8 || !u16(p + 2) || u16(p + 2) > 128 || u16(p + 4) >= u16(p + 2) || u16(p + 6) > 5) return false;
            const uint8_t *r = p + 8, *end = p + length;
            for (unsigned b = 0; b < u16(p + 2); ++b) {
                if (end - r < 2 || !u16(r) || u16(r) > 4 || end - r < 2 + 2 * u16(r)) return false;
                unsigned pages = u16(r); r += 2;
                for (unsigned j = 0; j < pages; ++j, r += 2) if (u16(r) >= count) return false;
            }
            if (end - r != 5 * u16(p + 6) + 66 * u16(p)) return false;
            for (unsigned j = 0; j < u16(p + 6); ++j, r += 5) {
                const unsigned mask = u32(r + 1);
                if ((r[0] != 9 && (r[0] < 14 || r[0] > 17)) || !mask || !(mask & (mask - 1)) || (input_count < 32 && mask >> input_count)) return false;
            }
            for (unsigned j = 0; j < u16(p); ++j, r += 66) if (u16(r) >= count || !text_valid(r + 2, 64)) return false;
            break;
        }
        case 18:
            if (n[1] || length != 6 || p[0] >= GlobalSettings::count || p[1] > 1
                || (p[1] ? u32(p + 2) != 0 : !GlobalSettings::valid(p[0], u32(p + 2)))) return false;
            break;
        case 20:
            if (!hardware.supports_keyboard() || n[1] || length != 8 || p[0] > 1 || !p[2]) return false;
            for (unsigned j = 2; j < 8; ++j) {
                if (p[j] && (p[j] < 4 || p[j] > 115 || (j > 2 && (!p[j - 1] || p[j] <= p[j - 1])))) return false;
            }
            break;
        case 22: {
            if (n[1] > 2 || length != (n[1] ? 2 : 2 + value_read_size) || u16(p) >= value_count) return false;
            const auto *target = value_records + u16(p) * value_definition_size;
            const auto type = target[64] ? ReadType::boolean : ReadType::integer;
            const ValueRange limits{Values::minimum(target), Values::maximum(target)};
            if (n[1] == 1 && type != ReadType::boolean) return false;
            if (!n[1] && operand_valid(p + 2, p + length, value_records, value_count,
                                       counter_records, counter_count, output, 0, &limits, true) != type) return false;
            needs_trigger = !n[1] && p[2] == trigger_value;
            break;
        }
        case 23: {
            const ValueRange limits = n[1] == 0 ? ValueRange{0, 127} : n[1] == 1 ? ValueRange{0, 16383} : ValueRange{1, 128};
            if (n[1] > 2 || length != 34 + value_read_size || !text_valid(p, 32) || !output(p)
                || !value_address_valid(n[1] + midi_cc7, p[32], p[33])
                || operand_valid(p + 34, p + length, value_records, value_count,
                                 counter_records, counter_count, output, n[1] + midi_cc7, &limits) != ReadType::integer) return false;
            needs_trigger = p[34] == trigger_value;
            break;
        }
        case 24: {
            if (n[1] || length < 5 || u16(p) >= count || (u16(p + 2) != 65535 && u16(p + 2) >= count)) return false;
            const uint8_t *condition = p + 4, *end = p + length;
            auto operand = [&](const uint8_t *read, const uint8_t *limit) {
                const auto type = operand_valid(read, limit, value_records, value_count, counter_records, counter_count, output);
                needs_trigger |= type != ReadType::invalid && read[0] == trigger_value;
                return type;
            };
            if (!condition_valid(condition, end, 0, operand) || condition != end) return false;
            break;
        }
        case 19:
            if (n[1] || length != 67 || (p[0] != 0 && p[0] != 2) || u16(p + 65) >= i
                || (p[0] ? !text_valid(p + 1, 64) : p[1] != 0)) return false;
            if (g[u32(g + 16 + u16(p + 65) * 4)] != 10) return false;
            break;
        case 16:
            if (n[1] || length != 37 || u16(p) >= counter_count || !text_valid(p + 2, 32)
                || !p[34] || p[34] > 16 || p[35] > 2 || p[36] > 1
                    || !output_valid(ports, p + 2, hardware, output_routes, flags)) return false;
            break;
        case 7:
            if (n[1] || length != 4 || !u32(p) || u32(p) > 65535) return false;
            break;
        case 6:
            if (n[1] || length != 66 || !label_valid(p + 2, 64)) return false;
            if (u16(p) == 65535) {
                bool found = false;
                for (unsigned j = 0; j < named; ++j)
                    if (!std::strcmp(reinterpret_cast<const char *>(p + 2), reinterpret_cast<const char *>(g + names + j * 66))) found = true;
                if (!found) return false;
            }
            break;
        default: return false;
        }
        if (needs_trigger) {
            if (trigger_reads.empty() && !trigger_reads.resize(count)) return false;
            trigger_reads[i] = 1;
        }
    }
    if (first != size) return false;
    for (unsigned i = 0; i < browser_count; ++i) {
        unsigned root = u16(g + browser + i * 2), visited = 0;
        const uint8_t *node = nullptr;
        while (visited++ <= count) {
            node = g + u32(g + 16 + root * 4);
            if (node[0] == 10 || node[0] == 12) { root = u16(node + 4); continue; }
            if (node[0] != 6 || u16(node + 4) != 65535) break;
            bool found = false;
            for (unsigned j = 0; j < named; ++j)
                if (!std::strcmp(reinterpret_cast<const char *>(node + 6), reinterpret_cast<const char *>(g + names + j * 66))) {
                    root = u16(g + names + j * 66 + 64); found = true; break;
                }
            if (!found) return false;
        }
        if (visited > count + 1) return false;
        const uint8_t *cache = bytes + 76 + instruments * 68 + u16(bytes + 14) * 68 + i * 82;
        if (node[0] == 1) {
            const uint8_t *bank = bytes + metadata + metadata_header_size + instruments * 64 + mappings * 8 + i * 4;
            if (u16(cache) != u16(node + 4) || std::memcmp(cache + 4, node + 6, 5)
                || u32(bank) != u32(node + 11)) return false;
        } else if (node[0] == 4) {
            if (u16(cache) != 65535 || cache[9] != 1 || cache[10] != node[4]) return false;
        } else if (u16(cache) != 65535 || cache[9]) return false;
    }
    return true;
}

} // namespace cntrl
