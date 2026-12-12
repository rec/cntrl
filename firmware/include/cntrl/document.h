#pragma once
#include "ui/messages.h"
#include "hardware.h"
#include "midi_bridge.h"
#include "midi_processing.h"
#include "memon_settings.h"
#include "numeric.h"
#include "binary_format.h"
#include "patch_list_programs.h"
#include "global_settings.h"
#include "banked_pages.h"
#include <cstring>
#include <cstdio>

namespace cntrl {
constexpr unsigned pages_offset = 16;
constexpr unsigned trs_modes_offset = pages_offset + 2 * PageSettings::clock_outputs;
constexpr unsigned scrolling_offset = trs_modes_offset + 4;
constexpr unsigned metadata_header_size = scrolling_offset + 16;
constexpr unsigned clock_section_size = 2 * (PageSettings::count - PageSettings::clock_outputs);
constexpr unsigned document_version = 48;
constexpr unsigned gesture_event_count = 12;
constexpr unsigned gesture_debounce_offset = gesture_event_count * 2;
constexpr unsigned gesture_record_size = gesture_debounce_offset + 8;
constexpr unsigned shifted_action_size = 4 + gesture_record_size;
constexpr unsigned binding_hooks_offset = 72 + gesture_record_size;
constexpr unsigned binding_shifted_offset = binding_hooks_offset + 5;
constexpr unsigned binding_record_size = binding_shifted_offset + shifted_action_size;
enum SwitchMode : uint8_t { switch_press, switch_momentary,
                            switch_cycle_press = 3, switch_cycle_release, switch_cycle_both };
enum CycleSource : uint8_t { independent_cycle, looper_cycle, recorder_cycle };
constexpr unsigned looper_state_count = 13, recorder_state_count = 3;
// Optional binding view: title/status graphics, flags and status text;
// then short/detail graphics and detail text for each switch.
constexpr unsigned binding_view_header_size = 2 * 16 + 1 + 64;
constexpr unsigned binding_view_record_size = 2 * 16 + 64;
inline void put32(uint8_t *p, uint32_t n) {
    for (unsigned i = 0; i < 4; ++i) p[i] = uint8_t(n >> (8 * i));
}
inline uint32_t checksum(const uint8_t *p, unsigned length) {
    uint32_t crc = 0xffffffff;
    for (unsigned i = 0; i < length; ++i) {
        crc ^= p[i];
        for (unsigned b = 0; b < 8; ++b) crc = (crc >> 1) ^ (0xedb88320u & (0u - (crc & 1)));
    }
    return ~crc;
}
inline bool text_valid(const uint8_t *p, unsigned length) {
    if (!p[0]) return false;
    bool ended = false;
    for (unsigned i = 0; i < length; ++i) {
        if (p[i] == 0) ended = true;
        else if (ended || p[i] < 32 || p[i] > 126) return false;
    }
    return ended;
}

inline bool utf8_valid(const uint8_t *p, unsigned length) {
    for (unsigned i = 0; i < length;) {
        uint32_t c = p[i++];
        if (c < 128) { if (c < 32 || c == 127) return false; continue; }
        unsigned n; uint32_t minimum;
        if (c >= 0xc2 && c <= 0xdf) { n = 1; c &= 31; minimum = 128; }
        else if (c >= 0xe0 && c <= 0xef) { n = 2; c &= 15; minimum = 2048; }
        else if (c >= 0xf0 && c <= 0xf4) { n = 3; c &= 7; minimum = 65536; }
        else return false;
        if (n > length - i) return false;
        while (n--) { unsigned b = p[i++]; if ((b & 0xc0) != 0x80) return false; c = (c << 6) | (b & 63); }
        if (c < minimum || c > 0x10ffff || (c >= 0xd800 && c <= 0xdfff)) return false;
    }
    return true;
}
inline bool label_valid(const uint8_t *p, unsigned length) {
    unsigned end = 0;
    while (end < length && p[end]) ++end;
    if (!end || end == length || !utf8_valid(p, end)) return false;
    for (unsigned i = end; i < length; ++i) if (p[i]) return false;
    return true;
}

class Document {
public:
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(document_load)
#endif
    bool load(const uint8_t *bytes, unsigned length, const Hardware &hardware) {
        return load(bytes, length, hardware, hardware.global_values());
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(document_load_global)
#endif
    bool load(const uint8_t *bytes, unsigned length, const Hardware &hardware, const GlobalSettings::Values *globals) {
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
        if (names + 4 <= length && !std::memcmp(bytes + names, "CCNT", 4)) {
            if (length - names < 6) return false;
            counter_count = u16(bytes + names + 4);
            if (!counter_count || counter_count > (length - names - 6) / 104) return false;
            for (unsigned i = 0; i < counter_count; ++i) {
                const uint8_t *p = bytes + names + 6 + i * 104;
                if (!label_valid(p, 64) || !text_valid(p + 64, 32)
                    || !output_valid(effective_ports, p + 64, hardware, output_routes, flags)
                    || (p[96] >> 4 != 11 && p[96] >> 4 != 12) || p[97] > 127
                    || (p[96] >> 4 == 12 && p[97]) || p[99] > p[98] || p[98] > p[100]
                    || p[100] > 127 || !u16(p + 101) || u16(p + 101) == 32768 || p[103] > 1) return false;
                for (unsigned j = 0; j < i; ++j)
                    if (!std::strcmp(reinterpret_cast<const char *>(p), reinterpret_cast<const char *>(bytes + names + 6 + j * 104))) return false;
            }
            names += 6 + counter_count * 104;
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
            if (length - names < MemonSettings::record_size || !MemonSettings::valid(p)
                || !(output_routes & (1u << p[5]))
                || !output_mask_valid(1u << p[5], effective_ports, flags, hardware)) return false;
            bool font = false;
            for (unsigned size = 8; size <= 96 && !font; ++size) font = hardware.supports_font(p[11], size);
            if (!font) return false;
            names += MemonSettings::record_size;
        }
        for (unsigned i = 0; i < page_count; ++i)
        for (unsigned i = 0; i < page_count; ++i)
            if ((arrangement.page(i)[0] == PageLayout::arpeggiator && !arpeggiator)
                || (arrangement.page(i)[0] == PageLayout::memon && !memon)) return false;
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
        if (!graph_valid(bytes, length, graph, ni, np, meta, nb, hardware, output_routes, input_routes, inputs, relay_records, relay_count, counter_count,looper != 0,effective_ports,flags)) return false;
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
                bool switch_assigned = b < switch_count;
                for (unsigned j = 0; j < 2; ++j)
                    if (u16(p + j * 2) != 65535 && (!switch_assigned || u16(p + j * 2) >= u16(bytes + graph + 8))) return false;
                if (p[4] > 1 || (p[4] && u16(p) == 65535)) return false;
            }
        }
        if (bytes[19] & 0x40) {
            for (unsigned b = 0; b < 5; ++b) {
                const uint8_t *p = bytes + gestures + b * gesture_record_size;
                bool gesture_assigned = b < switch_count && bytes[switch_start + b * 72 + 1] == 0;
                if (!gestures_valid(p, u16(bytes + graph + 8), gesture_assigned)) return false;
            }
        }
        if (has_shifted) {
            for (unsigned b = 0; b < 5; ++b) {
                const uint8_t *p = bytes + shifted + 4 + b * shifted_action_size;
                const uint8_t *record = b < switch_count ? bytes + switch_start + b * 72 : nullptr;
                bool configured = u16(p) != 65535;
                unsigned count = u16(bytes + graph + 8);
                if (configured && (!record || record[1] >= switch_cycle_press || u16(p) >= count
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
        for (unsigned i = 0; i < switch_count; ++i) if (u16(bytes + switch_start + i * 72 + 70) >= pages) return false;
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
        for (unsigned i = 0; i < pages; ++i) {
            if (cursor >= texts || bytes[cursor] > max_lines) return false;
            unsigned count = bytes[cursor++];
            if (cursor + count * 8 > texts) return false;
            for (unsigned j = 0; j < count; ++j, cursor += 8) {
                const uint8_t *p = bytes + cursor;
                if ((p[0] > 7 && (p[0] < 16 || p[0] > 25) && p[0] != 255)
                    || p[1] > 1 || u16(p + 2) >= ns || u16(p + 6) >= nt) return false;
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
        data_ = serialized; length_ = serialized_length; core_ = persistent.offset;
        core_length_ = length; opaque_ = persistent.opaque;
        instruments_ = ni; patch_lists_ = nc; patches_ = np;
        styles_ = styles + core_; pages_ = page_start + core_; texts_ = texts + core_;
        artwork_ = artwork ? artwork + core_ : 0;
        contact_style_ = contact_style;
        graph_ = graph + core_; streams_ = streams ? streams + core_ : 0;
        pickup_ = pickup ? pickup + core_ : 0; looper_ = looper ? looper + core_ : 0;
        loop_reset_ = loop_reset ? loop_reset + core_ : 0;
        globals_ = globals; explicit_fields_ = explicit_fields;
        global_mask_offset_ = persistent.auxiliary_record_offset;
        return true;
    }
    bool valid() const { return data_ != nullptr; }
    void bind_globals(const GlobalSettings::Values *values) { globals_ = values; }
    uint64_t explicit_settings() const { return explicit_fields_; }
    unsigned global_mask_offset() const { return global_mask_offset_; }
    uint32_t setting(unsigned field, uint32_t fallback) const { return GlobalSettings::resolve(globals_, explicit_fields_, field, fallback); }
    unsigned switches() const { return u16(data_ + graph_ + 10); }
    const uint8_t *midi_streams() const { return streams_ ? data_ + streams_ : nullptr; }
    unsigned midi_streams_size() const { return streams_ ? u32(data_ + streams_ + 4) : 0; }
    const uint8_t *looper_settings() const { return looper_ ? data_ + looper_ : nullptr; }
    const uint8_t *loop_stop_settings() const { return loop_reset_ ? data_ + loop_reset_ : nullptr; }
    bool loop_stop_reset_controls() const { return setting(33, loop_reset_ && data_[loop_reset_ + 4]); }
    const uint8_t *arpeggiator_settings() const {
        const auto *p = arpeggiator_section();
        return !std::memcmp(p,"CARP",4) ? p : nullptr;
    }
    const uint8_t *memon_settings() const {
        const auto *p = arpeggiator_section();
        if (!std::memcmp(p, "CARP", 4)) p += p[4] == 2 ? 52 : 50;
        return !std::memcmp(p, "CMEM", 4) ? p : nullptr;
    }
    bool pickup(unsigned root = 65535) const {
        unsigned policy = pickup_ ? data_[pickup_ + 6] : 0;
        if (pickup_ && root < nodes() && data_[pickup_ + 9 + root]) return data_[pickup_ + 9 + root] != 1;
        return setting(10, policy != 1);
    }
    unsigned pickup_pairing_ms() const { return setting(11, pickup_ ? u16(data_ + pickup_ + 7) : 2); }
    bool stream_scope(unsigned root, unsigned &scope) const {
        unsigned edges = 1;
        for (unsigned i = 0; i < nodes(); ++i) {
            const uint8_t *record = node(i);
            if (record[0] == 5) edges += u16(record + 4);
            else if (record[0] == 10 || (record[0] == 6 && u16(record + 4) == 65535)) ++edges;
        }
        CheckedArray<unsigned> pending;
        CheckedArray<uint8_t> visited;
        if (!pending.reserve(edges) || !visited.resize(nodes()) || !pending.append(root)) return false;
        while (!pending.empty()) {
            unsigned index = pending.back(); pending.resize(pending.size() - 1);
            if (index >= nodes() || visited[index]) continue;
            visited[index] = true;
            const uint8_t *record = node(index), *p = record + 4;
            if (record[0] == 12) { scope = index; return true; }
            if (record[0] == 10) { if (!pending.append(u16(p))) return false; }
            else if (record[0] == 5) {
                for (unsigned i = u16(p); i; --i) if (!pending.append(u16(p + 2 + (i - 1) * 2))) return false;
            } else if (record[0] == 6 && u16(p) == 65535) {
                int child = named_patch(reinterpret_cast<const char *>(p + 2));
                if (child >= 0 && !pending.append(unsigned(child))) return false;
            }
        }
        scope = midi::Streams::system_scope; return true;
    }
    const uint8_t *switch_assignment(unsigned i) const { return data_ + graph_ + 16 + nodes() * 4 + patches_ * 2 + i * 72; }
    const uint8_t *switch_trigger(unsigned slot) const {
        const auto *table = named_patch(named_patches());
        if (!nodes() || table == node(0)) return nullptr;
        const auto *entry = table + 4 + slot * 5;
        return entry[0] == 255 ? nullptr : entry;
    }
    unsigned nodes() const { return u16(data_ + graph_ + 8); }
    int binding_scope(unsigned kind, const char *name = "") const {
        for (unsigned i = 0; i < nodes(); ++i) {
            const auto *p = node(i);
            if (p[0] == 19 && p[4] == kind && !std::strcmp(reinterpret_cast<const char *>(p + 5), name)) return u16(p + 69);
        }
        return -1;
    }
    unsigned graph_metadata() const { return graph_; }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(document_patch_list_programs)
#endif
    PatchListPrograms patch_list_programs() const {
        return PatchListPrograms::from_setup(data_, length_, core_ + core_length_);
    }
    const uint8_t *pickup_record() const { return pickup_ ? data_ + pickup_ : nullptr; }
    const uint8_t *node(unsigned i) const { return data_ + graph_ + u32(data_ + graph_ + 16 + i * 4); }
    unsigned browser_root(unsigned i) const { return u16(data_ + graph_ + 16 + nodes() * 4 + i * 2); }
    unsigned named_patches() const { return u16(data_ + graph_ + 14); }
    const uint8_t *named_patch(unsigned i) const { return switch_assignment(switches()) + i * 66; }
    int named_patch(const char *key) const {
        for (unsigned i = 0; i < named_patches(); ++i)
            if (!std::strcmp(key, reinterpret_cast<const char *>(named_patch(i)))) return int(u16(named_patch(i) + 64));
        return -1;
    }
    unsigned display_metadata() const { return graph_ + u32(data_ + graph_ + 4); }
    unsigned length() const { return length_; }
    const uint8_t *data() const { return data_; }
    unsigned core_offset() const { return core_; }
    unsigned core_length() const { return core_length_; }
    uint32_t artwork_generation() const { return artwork_ ? u32(data_ + core_ + 20) : 0; }
    const uint8_t *contact_style() const { return contact_style_ ? data_ + styles_ + (contact_style_ - 1) * 16 : nullptr; }
    const uint8_t *artwork_section() const { return artwork_ ? data_ + artwork_ : nullptr; }
    Bitmap contact_artwork(const BitmapSource *source) const {
        return contact_style_ && artwork_ ? bitmap_for(source, u32(data_ + artwork_ + 8) + contact_style_) : Bitmap{};
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(document_bitmap_for)
#endif
    Bitmap bitmap_for(const BitmapSource *source, unsigned index) const {
        if (!artwork_ || !index || index > u32(data_ + artwork_ + 4)) return {};
        const auto *entry = data_ + artwork_ + 4 + index * 8;
        if (!u32(entry + 4)) return {};
        return {source, artwork_generation(), artwork_ + u32(entry + 4), u16(entry), u16(entry + 2)};
    }
    bool has_opaque_metadata() const { return opaque_; }
    unsigned patch_lists() const { return patch_lists_; }
    unsigned instruments() const { return instruments_; }
    unsigned patches() const { return patches_; }
    unsigned navigation_hold_ms() const { return setting(17, u16(data_ + core_ + 6)); }
    bool fast_debounce() const { return setting(6, data_[metadata() + scrolling_offset + 5] & 1); }
    bool forward_device_to_host() const { return setting(5, !(data_[metadata() + scrolling_offset + 5] & 2)); }
    bool auxiliary_combined(unsigned port) const { return setting(23 + port, (data_[metadata() + scrolling_offset + 5] & (4u << port)) != 0); }
    const uint8_t *input_section() const {
        const auto *endpoints = endpoint_section();
        return endpoints + 6 + 68 * u16(endpoints + 4);
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(document_has_output)
#endif
    bool has_output(const Hardware &hardware, const char *name) const {
        const auto *endpoints = endpoint_section();
        unsigned allowed = 0;
        for (unsigned i = 0; i < u16(endpoints + 4); ++i) {
            const auto *endpoint = endpoints + 6 + 68 * i;
            if (endpoint[2] & 2) allowed |= 1u << endpoint[0];
        }
        const uint8_t flags = (usb_device_midi() ? 8 : 0) | (usb_host_midi() ? 16 : 0);
        return output_valid(trs_modes(), reinterpret_cast<const uint8_t *>(name), hardware, allowed, flags);
    }
    unsigned inputs() const { return u16(input_section() + 4); }
    const char *input_label(unsigned index) const { return reinterpret_cast<const char *>(input_section() + 6 + 32 * index); }
    const uint8_t *relay_section() const { return input_section() + 6 + inputs() * 32; }
    unsigned relay_count() const { return !std::memcmp(relay_section(), "CREL", 4) ? u16(relay_section() + 4) : 0; }
    const uint8_t *relay_records() const { return relay_section() + 6; }
    const uint8_t *counter_section() const { return relay_section() + (relay_count() ? 6 + relay_count() * 33 : 0); }
    unsigned counters() const { return !std::memcmp(counter_section(), "CCNT", 4) ? u16(counter_section() + 4) : 0; }
    const uint8_t *counter(unsigned index) const { return counter_section() + 6 + index * 104; }
    unsigned page_ram2() const { return u32(data_ + metadata() + scrolling_offset + 8); }
    uint32_t names_signature() const { return u32(data_ + metadata() + scrolling_offset + 12); }
    uint8_t brightness() const { return uint8_t(setting(0, data_[core_ + 18])); }
    unsigned pulse_delay_ms() const { return setting(32, u16(data_ + metadata() + 14)); }
    unsigned pulse_period_ms() const { return setting(29, u16(data_ + metadata() + 8)); }
    uint8_t pulse_minimum() const { return uint8_t(setting(30, data_[metadata() + 10])); }
    uint8_t pulse_maximum() const { return uint8_t(setting(31, data_[metadata() + 11])); }
    unsigned navigation_repeat_ms() const { return setting(18, u16(data_ + metadata() + 12)); }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(document_page_settings)
#endif
    PageSettings page_settings() const {
        PageSettings settings;
        for (unsigned i = 0; i < PageSettings::clock_outputs; ++i) settings.words[i] = u16(data_ + metadata() + pages_offset + 2 * i);
        if (data_[core_ + 19] & 0x80) for (unsigned i = 0; i < 4; ++i) {
            const uint8_t *p = bank(patches()) + i * expression_record_size;
            auto &a = settings.expression[i];
            std::memcpy(a.output, p, sizeof(a.output));
            a.channel = p[32]; a.controller = p[33]; a.minimum = p[34]; a.maximum = p[35];
            a.reverse = p[36]; a.curve = ExpressionCurve(p[37] & 3);
            a.mirror_route = p[37] >> 2 ? (p[37] >> 2) - 1 : 255;
        }
        settings.words[PageSettings::slot1] = 120;
        if (data_[core_ + 19] & 0x20) read_clock(settings, bank(patches()) + ((data_[core_ + 19] & 0x80) ? expression_section_size : 0));
        settings.words[PageSettings::clock_outputs] = uint16_t(setting(28, settings[PageSettings::clock_outputs]));
        return settings;
    }
    bool splash() const { return data_[core_ + 19] & 1; }
    bool animation_color_cycle() const { return setting(9, (data_[core_ + 19] & 4) != 0); }
    bool usb_device_midi() const { return setting(3, (data_[core_ + 19] & 8) != 0); }
    const uint8_t *switch_hook_section() const {
        return bank(patches()) + ((data_[core_ + 19] & 0x80) ? expression_section_size : 0) + ((data_[core_ + 19] & 0x20) ? clock_section_size : 0) + ((data_[core_ + 19] & 0x40) ? 5 * gesture_record_size : 0);
    }
    const uint8_t *switch_hooks(unsigned button) const {
        const uint8_t *p = switch_hook_section();
        if (std::memcmp(p, "CHOK", 4)) return nullptr;
        unsigned slot = switch_slot(button); if (slot == switches()) return nullptr;
        p += 4 + slot * 5;
        return u16(p) != 65535 || u16(p + 2) != 65535 ? p : nullptr;
    }
    const uint8_t *switch_shifted(unsigned button) const {
        const uint8_t *p = switch_hook_section();
        if (!std::memcmp(p, "CHOK", 4)) p += 29;
        if (std::memcmp(p, "CSHF", 4)) return nullptr;
        unsigned slot = switch_slot(button); if (slot == switches()) return nullptr;
        p += 4 + slot * shifted_action_size;
        return u16(p) != 65535 ? p : nullptr;
    }
    const uint8_t *pickup_section() const {
        const uint8_t *end = counter_section() + (counters() ? 6 + counters() * 104 : 0);
        if (!std::memcmp(end, "CSTR", 4)) end += u32(end + 4);
        return end;
    }
    const uint8_t *loop_stop_section() const {
        return pickup_ ? data_ + pickup_ + 9 + nodes() : pickup_section();
    }
    const uint8_t *arpeggiator_section() const {
        const uint8_t *end = pickup_section();
        if (!std::memcmp(end, "CPUP", 4)) end += 9 + u16(end + 4);
        if (!std::memcmp(end, "CLRS", 4)) end += 7 + u16(end + 5) * 7;
        if (!std::memcmp(end, "CLOP", 4)) end += end[4] == 2 ? 16 : 14;
        return end;
    }
    unsigned page_section_size() const {
        const uint8_t *end = arpeggiator_section();
        if (!std::memcmp(end,"CARP",4)) end += end[4] == 2 ? 52 : 50;
        if (!std::memcmp(end, "CMEM", 4)) end += MemonSettings::record_size;
        return unsigned(end - bank(patches()));
    }
    const uint8_t *movie_section() const {
        const auto layout = page_layout();
        const uint8_t *end = layout.records + layout.length();
        return !std::memcmp(end, "CBPG", 4) ? end + u32(end + 4) : end;
    }
    BankedPages banked_pages() const {
        const auto layout = page_layout();
        const uint8_t *p = layout.records + layout.length();
        return {std::memcmp(p, "CBPG", 4) ? nullptr : p};
    }
    unsigned movies(bool idle) const { return u16(movie_section() + (idle ? 6 : 4)); }
    const uint8_t *movie_keys(bool idle) const { return movie_section() + 8 + (idle ? 4 * movies(false) : 0); }
    PageLayout page_layout() const {
        const uint8_t *p = switch_hook_section();
        if (!std::memcmp(p, "CHOK", 4)) p += 29;
        if (!std::memcmp(p, "CSHF", 4)) p += 4 + 5 * shifted_action_size;
        return PageLayout{p};
    }
    unsigned switch_slot(unsigned button) const {
        for (unsigned i = 0; i < switches(); ++i) if (switch_assignment(i)[0] == button) return i;
        return switches();
    }
    const uint8_t *switch_gestures(unsigned button) const {
        if (!(data_[core_ + 19] & 0x40)) return nullptr;
        unsigned slot = switch_slot(button); if (slot == switches()) return nullptr;
        const uint8_t *p = switch_hook_section() - 5 * gesture_record_size + slot * gesture_record_size;
        return u16(p + gesture_debounce_offset) ? p : nullptr;
    }
    const uint8_t *trs_modes() const {
        for (unsigned i = 0; i < 4; ++i) effective_ports_[i] = uint8_t(setting(19 + i, data_[metadata() + trs_modes_offset + i]));
        return effective_ports_;
    }
    bool usb_host_midi() const { return setting(4, (data_[core_ + 19] & 16) != 0); }
    bool is_midi_interface() const { return setting(2, (data_[core_ + 19] & 2) != 0); }
    uint32_t screensaver_timeout() const { return setting(1, u32(data_ + core_ + 24) / 1000) * 1000; }
    unsigned scroll_ms(bool vertical = false) const { return setting(vertical ? 13 : 12, u16(data_ + metadata() + (vertical ? scrolling_offset : 6))); }
    unsigned frame_buffers() const { return setting(7, data_[metadata() + scrolling_offset + 6]); }
    bool use_animations() const { return setting(8, data_[metadata() + scrolling_offset + 7]); }
    unsigned scroll_direction(unsigned action) const { return setting(14 + action, data_[metadata() + scrolling_offset + 2 + action]); }
    ScreenGraphics graphics(unsigned slot) const {
        const uint8_t *p = data_ + core_ + 28 + slot * 16;
        return read_graphics(p);
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(document_prepare_fonts)
#endif
    bool prepare_fonts(Hardware &hardware) const {
        const unsigned styles = 3u + u16(data_ + styles_ - 12);
        auto style = [&](unsigned i) { return i < 3 ? data_ + core_ + 28 + i * 16 : data_ + styles_ + (i - 3) * 16; };
        unsigned fonts = 0;
        for (unsigned i = 0; i < styles; ++i) {
            const auto *p = style(i);
            if (p[0] != 255) continue;
            bool duplicate = false;
            for (unsigned j = 0; j < i; ++j) {
                const auto *previous = style(j);
                if (previous[0] == 255 && previous[1] == p[1] && u32(previous + 12) == u32(p + 12)) { duplicate = true; break; }
            }
            fonts += !duplicate;
        }
        if (!hardware.begin_fonts(fonts)) return false;
        for (unsigned i = 0; i < styles; ++i) {
            const uint8_t *p = style(i);
            if (p[0] == 255 && !hardware.stage_font(u32(p + 12), p[1])) {
                hardware.finish_fonts(false); return false;
            }
        }
        return true;
    }
    void page(Pane &view, unsigned index, unsigned slot, bool already_sent, const Counters *values = nullptr) const {
        unsigned page = u16(patch(index) + 76 + slot * 2);
        page_record(view, page, index, already_sent, "", values);
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(document_counter_text)
#endif
    void counter_text(char *text, unsigned size, const char *source, const Counters &values, int bank = -1, int page = -1, int tempo = -1) const {
        unsigned used = 0;
        while (*source && used + 1 < size) {
            if (tempo >= 0 && !std::strncmp(source, "\xef\x80\x80", 3)) {
                char number[12] = "--";
                if (tempo) std::snprintf(number, sizeof(number), "%d", tempo);
                for (const char *p = number; *p && used + 1 < size; ++p) text[used++] = *p;
                source += 3;
                continue;
            }
            bool substituted = false;
            if ((bank >= 0 && !std::strncmp(source, "{bank:03d}", 10)) || (page >= 0 && !std::strncmp(source, "{page}", 6))) {
                const bool is_bank = source[1] == 'b';
                char number[12]; std::snprintf(number, sizeof(number), is_bank ? "%03d" : "%d", (is_bank ? bank : page) + 1);
                for (const char *p = number; *p && used + 1 < size; ++p) text[used++] = *p;
                source += is_bank ? 10 : 6; substituted = true;
            }
            if (!std::strncmp(source, "{counters.", 10)) {
                const char *end = std::strchr(source + 10, '}');
                if (end) for (unsigned i = 0; i < counters(); ++i) {
                    const uint8_t *c = counter(i);
                    if (std::strlen(reinterpret_cast<const char *>(c)) != unsigned(end - source - 10)
                        || std::strncmp(reinterpret_cast<const char *>(c), source + 10, end - source - 10)) continue;
                    char number[8];
                    std::snprintf(number, sizeof(number), "%u", values.value(u32(data_ + core_ + 20), i, c[98]) + (c[96] >> 4 == 12));
                    for (const char *p = number; *p && used + 1 < size; ++p) text[used++] = *p;
                    source = end + 1; substituted = true; break;
                }
            }
            if (!substituted) text[used++] = *source++;
        }
        if (size) text[used] = 0;
    }
    static ScreenGraphics read_graphics(const uint8_t *p) {
        return {p[0], p[1], p[2], 0, u16(p + 4), u16(p + 6), u16(p + 8), u16(p + 10), u32(p + 12)};
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(document_page_record)
#endif
    void page_record(Pane &view, unsigned page, unsigned index, bool already_sent, const char *state = "", const Counters *values = nullptr) const {
        const uint8_t *p = data_ + pages_;
        while (page--) p += 1 + p[0] * 8;
        unsigned count = *p++;
        for (unsigned i = 0; i < count; ++i, p += 8) {
            TextLine &line = view.lines[i];
            line.graphics = read_graphics(data_ + styles_ + u16(p + 2) * 16);
            if (artwork_) {
                const unsigned index = u32(data_ + artwork_ + 8) + u16(p + 2);
                if (u32(data_ + artwork_ + 16 + index * 8)) {
                    line.artwork_index = uint16_t(index + 1);
                    line.artwork_generation = artwork_generation();
                }
            }
            line.x = u16(p + 4);
            line.centered = (p[0] >= 2 && p[0] <= 5) || (p[0] >= 16 && p[0] <= 24);
            line.stippled = already_sent && p[1];
            if (p[0] == 22) std::snprintf(line.text, sizeof(line.text), "%s", state);
            else field_text(line.text, sizeof(line.text), p[0], index, u16(p + 6), values);
            if (ui::i18n::translated_ui && (p[0] == 17 || p[0] == 18 || p[0] == 22)) {
                // Reserved localized UI face; authored labels retain their font.
                line.graphics.font = 253; line.graphics.asset = 0;
            }
            if (p[0] == 25) {
                line.centered = line.fit = true;
                line.graphics.font = 253; line.graphics.asset = 0;
            }
        }
    }
    const uint8_t *instrument(unsigned i) const { return data_ + core_ + 76 + i * 68; }
    const uint8_t *patch_list(unsigned i) const { return data_ + core_ + 76 + instruments_ * 68 + i * 68; }
    const uint8_t *patch(unsigned i) const { return data_ + core_ + 76 + instruments_ * 68 + patch_lists_ * 68 + i * 82; }
    unsigned metadata() const { return core_ + 76 + instruments_ * 68 + patch_lists_ * 68 + patches_ * 82; }
    unsigned mappings() const { return u16(data_ + metadata() + 4); }
    const uint8_t *mapping(unsigned i) const { return data_ + metadata() + metadata_header_size + instruments_ * 64 + i * 8; }
    const uint8_t *bank(unsigned i) const { return mapping(mappings()) + i * 4; }
private:
    const uint8_t *endpoint_section() const {
        return movie_section() + 8 + 4 * (movies(false) + movies(true));
    }
    static bool gestures_valid(const uint8_t *p, unsigned count, bool assigned) {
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
    static void read_clock(PageSettings &settings, const uint8_t *p) {
        for (unsigned i = PageSettings::clock_outputs; i < PageSettings::count; ++i, p += 2) settings.words[i] = u16(p);
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(document_switch_actions_valid)
#endif
    static bool switch_actions_valid(const uint8_t *graph, unsigned size, unsigned count, const uint8_t *record) {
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
    static bool trigger_valid(const uint8_t *trigger, unsigned mode, unsigned inputs) {
        const unsigned route = trigger[0], kind = trigger[1] >> 4;
        return route == 255 || (route < 16 && (inputs & (1u << route))
            && (kind == 8 || kind == 9 || kind == 11) && trigger[2] < 128
            && (trigger[3] < 128 || trigger[3] == 255) && trigger[4] <= 1
            && !(trigger[4] && kind == 8) && (!mode || mode >= switch_cycle_press));
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(document_graph_valid)
#endif
    static bool graph_valid(const uint8_t *bytes, unsigned document_length, unsigned start,
                            unsigned instruments, unsigned browser_count, unsigned metadata,
                            unsigned mappings, const Hardware &hardware, unsigned output_routes, unsigned input_routes, unsigned input_count,
                            const uint8_t *relay_records, unsigned relay_count, unsigned counter_count, bool looper,
                            const uint8_t *ports, uint8_t flags) {
        if (start > document_length || document_length - start < 16 || std::memcmp(bytes + start, "CPAT", 4)) return false;
        const uint8_t *g = bytes + start;
        unsigned size = u32(g + 4), count = u16(g + 8), switches = u16(g + 10), named = u16(g + 14);
        unsigned browser = 16 + count * 4, assignments = browser + browser_count * 2;
        unsigned names = assignments + switches * 72, first = names + named * 66;
        if (size > document_length - start || size < first || u16(g + 12) != browser_count
            || switches > 5 || switches > hardware.switch_capacity()) return false;
        for (unsigned i = 0; i < browser_count; ++i) if (u16(g + browser + i * 2) >= count) return false;
        unsigned buttons = 0;
        for (unsigned i = 0; i < switches; ++i) {
            const uint8_t *s = g + assignments + i * 72;
            if (s[0] >= input_count || s[0] == hardware.control_input(ControlRole::back) || (buttons & (1u << s[0]))
                || !label_valid(s + 6, 64) || !switch_actions_valid(g, size, count, s)) return false;
            buttons |= 1u << s[0];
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
            for (unsigned i = 0; i < switches; ++i)
                if (!trigger_valid(g + first + 4 + i * 5, g[assignments + i * 72 + 1], input_routes)) return false;
            first += length;
        }
        for (unsigned i = 0; i < count; ++i) {
            unsigned offset = u32(g + 16 + i * 4);
            if (offset != first || offset > size || size - offset < 4) return false;
            const uint8_t *n = g + offset, *p = n + 4;
            unsigned length = u16(n + 2);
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
    static bool output_valid(const uint8_t *modes, const uint8_t *output, const Hardware &hardware, unsigned allowed = 0xffff, uint8_t flags = 255) {
        auto name = reinterpret_cast<const char *>(output);
        auto *route = hardware.midi_outputs().find(name);
        return route && route->output && (allowed & (1u << route->route)) && hardware.supports(name)
            && transport_enabled(name, flags, hardware)
            && (route->port == midi::no_port || midi::midi_output(midi::TrsMode(modes[route->port])));
    }
    static bool transport_enabled(const char *name, uint8_t flags, const Hardware &hardware) {
        const auto *connection = hardware.midi_outputs().find(name);
        return connection && (connection->transport != midi::OutputTransport::usb_device || (flags & 8))
            && (connection->transport != midi::OutputTransport::usb_host || (flags & 16));
    }
    static bool output_mask_valid(unsigned mask, const uint8_t *modes, uint8_t flags, const Hardware &hardware) {
        if (mask & ~hardware.midi_outputs().mask()) return false;
        for (const auto &port : hardware.midi_outputs()) if (mask & (1u << port.route)) {
            if (!output_valid(modes, reinterpret_cast<const uint8_t *>(port.name), hardware)
                || (port.transport == midi::OutputTransport::usb_device && !(flags & 8))
                || (port.transport == midi::OutputTransport::usb_host && !(flags & 16))) return false;
        }
        return true;
    }
    static bool graphics_valid(const uint8_t *p, const Hardware &hardware, bool binding = false, unsigned flags = 0) {
        return (p[0] == 255 ? u32(p + 12) && hardware.supports_font_asset(u32(p + 12), p[1])
                           : (binding ? u32(p + 12) <= 65535 : !u32(p + 12)) && hardware.supports_font(p[0], p[1])) && !(p[3] & ~(binding ? 15u : flags))
            && 2u * p[2] < hardware.display_width()
            && 2u * p[2] + u16(p + 8) <= hardware.display_height()
            && u16(p + 8) && u16(p + 10) < u16(p + 8);
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(document_field_text)
#endif
    void field_text(char *text, unsigned size, unsigned code, unsigned index, unsigned literal, const Counters *values) const {
        const uint8_t *p = patch(index);
        const uint8_t *source = data_ + texts_;
        while (literal--) source += 2 + u16(source);
        source += 2;
        if (code == 24) {
            for (unsigned i = 0; i < counters(); ++i) {
                const uint8_t *c = counter(i);
                if (std::strcmp(reinterpret_cast<const char *>(c), reinterpret_cast<const char *>(source))) continue;
                unsigned value = values ? values->value(u32(data_ + core_ + 20), i, c[98]) : c[98];
                std::snprintf(text, size, "%u", value + (c[96] >> 4 == 12)); return;
            }
            return;
        }
        if (u16(p) == 65535 && code >= 2 && code <= 6) return;
        switch (code) {
        case 0: case 25: source = patch_list(u16(p + 2)); break;
        case 1: source = p + 12; break;
        case 6: if (u16(p) == 65535) return; source = instrument(u16(p)); break;
        case 2: std::snprintf(text, size, "%u", unsigned(p[4]) + 1); return;
        case 3: if (u32(bank(index)) == 0xffffffffu) return; std::snprintf(text, size, "%lu", (unsigned long)u32(bank(index))); return;
        case 4: if (p[7] == 255) return; std::snprintf(text, size, "%u", unsigned(p[7])); return;
        case 5: if (p[8] == 255) return; std::snprintf(text, size, "%d", int(p[8]) - 64); return;
        case 16: std::snprintf(text, size, "%u", unsigned(brightness())); return;
        case 17: case 18: std::snprintf(text, size, "%s", (code == 17 ? splash() : is_midi_interface()) ? ui::i18n::text(ui::i18n::Message::true_value) : ui::i18n::text(ui::i18n::Message::false_value)); return;
        case 19: std::snprintf(text, size, "%lu", (unsigned long)(screensaver_timeout() / 1000)); return;
        case 20: case 21: case 23: {
            unsigned ms = code == 20 ? navigation_hold_ms() : scroll_ms(code == 23);
            if (ms % 1000) {
                std::snprintf(text, size, "%u.%03u", ms / 1000, ms % 1000);
                unsigned end = unsigned(std::strlen(text));
                while (end && text[end - 1] == '0') text[--end] = 0;
            } else std::snprintf(text, size, "%u", ms / 1000);
            return;
        }
        }
        std::snprintf(text, size, "%s", reinterpret_cast<const char *>(source));
    }
    const uint8_t *data_ = nullptr;
    unsigned length_ = 0, instruments_ = 0, patch_lists_ = 0, patches_ = 0;
    unsigned core_ = 0, core_length_ = 0;
    bool opaque_ = false;
    uint16_t contact_style_ = 0;
    static constexpr unsigned contact_style_flag = 0x80;
    unsigned styles_ = 0, pages_ = 0, texts_ = 0, artwork_ = 0;
    unsigned graph_ = 0, streams_ = 0, pickup_ = 0, looper_ = 0, loop_reset_ = 0;
    const GlobalSettings::Values *globals_ = nullptr;
    uint64_t explicit_fields_ = UINT64_MAX;
    unsigned global_mask_offset_ = 0;
    mutable uint8_t effective_ports_[4] = {};
};
} // namespace cntrl
