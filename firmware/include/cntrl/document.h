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
constexpr uint16_t learned_patch_page = UINT16_MAX;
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
    bool load(const uint8_t *bytes, unsigned length, const Hardware &hardware);
    bool load(const uint8_t *bytes, unsigned length, const Hardware &hardware, const GlobalSettings::Values *globals);
    bool valid() const { return data_ != nullptr; }
    void bind_globals(const GlobalSettings::Values *values) { globals_ = values; }
    uint64_t explicit_settings() const { return explicit_fields_; }
    unsigned global_mask_offset() const { return global_mask_offset_; }
    uint32_t setting(unsigned field, uint32_t fallback) const { return GlobalSettings::resolve(globals_, explicit_fields_, field, fallback); }
    unsigned switches() const { return u16(data_ + graph_ + 10); }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(document_program_scene)
#endif
    int program_scene(unsigned input, unsigned channel, unsigned program) const {
        const auto *section = program_scene_section();
        if (std::memcmp(section, "CPSC", 4)) return -1;
        const unsigned key = input << 11 | channel << 7 | program;
        const unsigned count = u16(section + 4);
        unsigned begin = 0, end = count;
        while (begin < end) {
            const unsigned middle = begin + (end - begin) / 2;
            if (program_scene_key(section + 6 + middle * 5) < key) begin = middle + 1;
            else end = middle;
        }
        const auto *record = section + 6 + begin * 5;
        return begin < count && program_scene_key(record) == key ? u16(record + 3) : -1;
    }
    unsigned scene_binding_node(unsigned root) const {
        return node(root)[0] == 12 ? u16(node(root) + 4) : root;
    }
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
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(document_page_section_size)
#endif
    unsigned page_section_size() const {
        const uint8_t *end = program_scene_section();
        if (!std::memcmp(end, "CPSC", 4)) end += 6 + u16(end + 4) * 5;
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
        if (page == learned_patch_page) learned_patch_view(view, index, slot, already_sent);
        else page_record(view, page, index, already_sent, "", values);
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
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(document_patch_names)
#endif
    unsigned patch_names(unsigned index) const {
        unsigned offset = unsigned(bank(patches()) - data_) + page_section_size() + 4;
        for (unsigned i = 0; i < index * 3; ++i) {
            const unsigned size = u16(data_ + offset);
            offset += 2 + (size == 65535 ? 0 : size);
        }
        return offset;
    }
private:
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(document_learned_patch_view)
#endif
    void learned_patch_view(Pane &view, unsigned index, unsigned slot, bool already_sent) const {
        const auto *p = patch(index);
        auto &line = view.lines[slot == 0 ? 1 : 0];
        line.graphics = graphics(slot);
        line.graphics.font = 253;
        line.graphics.asset = 0;
        line.graphics.size = line.graphics.line_height = 16;
        line.graphics.top = 0;
        line.centered = line.fit = true;
        line.stippled = already_sent;
        std::snprintf(line.text, sizeof(line.text), "%s", reinterpret_cast<const char *>(p + 12));
        if (slot == 0) {
            auto &heading = view.lines[0];
            heading = line;
            heading.stippled = false;
            std::snprintf(heading.text, sizeof(heading.text), "%s", reinterpret_cast<const char *>(patch_list(u16(p + 2))));
        }
    }
    const uint8_t *endpoint_section() const {
        return movie_section() + 8 + 4 * (movies(false) + movies(true));
    }
    static bool gestures_valid(const uint8_t *p, unsigned count, bool assigned);
    static void read_clock(PageSettings &settings, const uint8_t *p) {
        for (unsigned i = PageSettings::clock_outputs; i < PageSettings::count; ++i, p += 2) settings.words[i] = u16(p);
    }
    static bool switch_actions_valid(const uint8_t *graph, unsigned size, unsigned count, const uint8_t *record);
    static bool trigger_valid(const uint8_t *trigger, unsigned mode, unsigned inputs);
    static bool graph_valid(const uint8_t *bytes, unsigned document_length, unsigned start,
                            unsigned instruments, unsigned browser_count, unsigned metadata,
                            unsigned mappings, const Hardware &hardware, unsigned output_routes, unsigned input_routes, unsigned input_count,
                            const uint8_t *relay_records, unsigned relay_count, unsigned counter_count, bool looper,
                            const uint8_t *ports, uint8_t flags);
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
    static unsigned program_scene_key(const uint8_t *record) {
        return unsigned(record[0]) << 11 | unsigned(record[1]) << 7 | record[2];
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(document_program_scene_section)
#endif
    const uint8_t *program_scene_section() const {
        const uint8_t *end = arpeggiator_section();
        if (!std::memcmp(end, "CARP", 4)) end += end[4] == 2 ? 52 : 50;
        if (!std::memcmp(end, "CMEM", 4)) end += MemonSettings::record_size(end[4]);
        return end;
    }
    unsigned graph_ = 0, streams_ = 0, pickup_ = 0, looper_ = 0, loop_reset_ = 0;
    const GlobalSettings::Values *globals_ = nullptr;
    uint64_t explicit_fields_ = UINT64_MAX;
    unsigned global_mask_offset_ = 0;
    mutable uint8_t effective_ports_[4] = {};
};
} // namespace cntrl
