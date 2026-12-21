#pragma once
#include "raster.h"
#include "messages.h"
#include "line_icons.h"
#include <cntrl/text_messages.h>
#include <cntrl/checked_array.h>
#include <optional>
#include <vector>
#include <cstdio>

namespace cntrl::ui {
// One glyph or a bounded region per poll. The target's checked allocator decides
// where frame storage lives; DMA transfer storage remains separate.
class Renderer {
public:
#if UINTPTR_MAX == UINT32_MAX && !defined(CNTRL_EMULATOR)
    static_assert(sizeof(Pane) == pane_arm_bytes, "Update display.estimate_frame_ram for changed transition snapshots");
#endif
    Renderer(Display &display, const Fonts &fonts, uint16_t *work, unsigned work_capacity)
        : display_(display), fonts_(fonts), raster_(fonts, work), screens_(display.count()) {
        unsigned offset = 0, maximum = 0, transfer = 0;
        for (unsigned i = 0; i < display.count(); ++i) {
            const auto v = display.viewport(i); const unsigned area = v.width * v.height;
            screens_[i] = {v, offset, Pane{}, true, false, 0, {}}; offset += area; maximum = std::max(maximum, area);
            transfer = std::max(transfer, unsigned(v.height * 8 * 2));
        }
        transfer_.resize(transfer);
        area_ = offset;
        usable_ = maximum <= work_capacity && !screens_.empty();
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(renderer_prepare)
#endif
    bool prepare(unsigned count, bool animations) {
        finish(false);
        if (count > 2 || !usable_) return false;
        for (unsigned i = 0; i < count; ++i) if (!frames_[i].size) {
            ++memory_frame_operations;
            const bool ready = pending_frames_[i].resize(area_ * sizeof(uint16_t));
            --memory_frame_operations;
            if (!ready) { finish(false); return false; }
        }
        if (count == 1 && animations && incoming_.empty() && !pending_incoming_.resize(unsigned(screens_.size()))) {
            finish(false); return false;
        }
        pending_count_ = count; pending_animations_ = animations; prepared_ = true;
        return true;
    }
    void artwork_source(const BitmapLookup &source) { artwork_source_ = &source; }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(renderer_finish)
#endif
    void finish(bool commit) {
        if (commit && prepared_) {
            invalidate();
            for (unsigned i = 0; i < 2; ++i) {
                if (pending_frames_[i].size) frames_[i].swap(pending_frames_[i]);
                if (i >= pending_count_) frames_[i].clear();
            }
            if (!pending_incoming_.empty()) incoming_.swap(pending_incoming_);
            if (pending_count_ != 1 || !pending_animations_) incoming_.release();
            frame_count_ = pending_count_; animations_ = pending_animations_;
            cache_ = reinterpret_cast<uint16_t *>(frames_[0].data);
            previous_ = frame_count_ == 2 ? reinterpret_cast<uint16_t *>(frames_[1].data) : cache_;
        }
        for (auto &frame : pending_frames_) frame.clear();
        pending_incoming_.release(); prepared_ = false;
    }
    void target_brightness(uint8_t value,unsigned screen = 0) {
        requested_brightness_ = std::min(value,uint8_t(128));
        if (screen < screens_.size() && screen != brightness_screen_) {
            screens_[brightness_screen_].dirty = true; screens_[brightness_screen_].valid = false;
            brightness_screen_ = screen; dim_column_ = 0;
            screens_[screen].dirty = true; screens_[screen].valid = false;
        }
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(renderer_message)
#endif
    void message(const TextMessages &message, uint32_t now) {
        if (!message.active(now)) {
            if (message_) { message_.reset(); invalidate(); }
            return;
        }
        if (message_ && message_revision_ == message.revision()) return;
        Pane pane;
        pane.graphics.size = 8; pane.graphics.line_height = 10;
        const auto viewport = display_.viewport(0);
        const int width = std::max(0, int(viewport.width) - 2 * pane.graphics.pad);
        const unsigned rows = std::min(max_lines, viewport.height > 8 ? (viewport.height - 8) / 10 : 0);
        const char *text = message.text();
        for (unsigned row = 0; row < rows; ++row) {
            auto &line = pane.lines[row]; line.graphics = pane.graphics;
            if (!row) {
                line.graphics.font = localized_face;
                const auto heading = message.kind() == TextMessages::Kind::cue ? i18n::Message::cue : i18n::Message::warning;
                utf8::copy(line.text, sizeof(line.text), i18n::text(heading));
#ifdef CNTRL_EMULATOR
                line.translation_id = uint16_t(unsigned(heading) + 1);
#endif
            }
            else {
                unsigned used = 0;
                while (*text && used + 1 < sizeof(line.text)) {
                    line.text[used] = *text; line.text[used + 1] = 0;
                    if (fonts_.bounds(17, 8, 0, line.text).width > width) { line.text[used] = 0; break; }
                    ++used; ++text;
                }
                if (row + 1 == rows && *text) {
                    used = std::min(used, unsigned(sizeof(line.text) - 4));
                    do {
                        std::memcpy(line.text + used, "...", 4);
                        if (fonts_.bounds(17, 8, 0, line.text).width <= width || !used) break;
                        --used;
                    } while (true);
                }
            }
            line.y = int16_t(4 + row * 10 - fonts_.bounds(line.graphics.font, 8, 0, line.text).top);
        }
        message_revision_ = message.revision();
        message_ = pane; invalidate();
    }
    bool ready() const {
        if (!usable_ || !display_.ready() || preparing_ || animating_ || drawing_ >= 0) return false;
        for (const auto &screen : screens_) if (screen.dirty) return false;
        return true;
    }
    void invalidate() {
        drawing_ = -1; preparing_ = animating_ = false;
        finish_page_scroll();
        incoming_screen_ = -1;
        for (auto &screen : screens_) { screen.dirty = true; screen.valid = false; screen.ring = 0; }
        reset_scroll_ = true;
    }
    void invalidate_language() { message_.reset(); message_revision_ = 0; invalidate(); }
#ifdef CNTRL_EMULATOR
    struct TranslationRegion {
        Region bounds;
        uint16_t id = 0;
        bool short_form = false;
        uint8_t literal = 255;
        std::vector<Region> glyphs;
    };
    using TranslationRegions = std::vector<TranslationRegion>;
    void capture_translations(bool enabled) {
        if (enabled) translation_regions_.resize(screens_.size());
        else translation_regions_.clear();
        invalidate();
    }
    const std::vector<TranslationRegions> &translation_regions() const { return translation_regions_; }
#endif
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(renderer_show)
#endif
    void show(unsigned pane, const Pane &content) {
        if (pane >= screens_.size()) return;
        auto &screen = screens_[pane];
        if (!std::memcmp(&screen.requested, &content, sizeof(content))) return;
        damage(screen, content);
        for (const auto &line : content.lines) if (line.text[0] && line.graphics.font == localized_face) {
            screen.valid = false; break;
        }
        screen.requested = content; screen.dirty = true;
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(renderer_error)
#endif
    void error(const char *message) {
        if (screens_.empty()) return;
        const unsigned screen = unsigned(screens_.size() / 2);
        Pane pane; pane.graphics = screens_[screen].requested.graphics;
        pane.graphics.font = localized_face; pane.graphics.size = 8; pane.graphics.asset = 0;
        auto &line = pane.lines[0]; line.graphics = pane.graphics; line.wrap = true;
        line.graphics.asset = i18n::identity(message);
#ifdef CNTRL_EMULATOR
        line.translation_id = uint16_t(line.graphics.asset);
#endif
        if (line.graphics.asset && std::strlen(message) >= sizeof(line.text)) {
            const char *shorter = i18n::short_text(i18n::Message(line.graphics.asset - 1));
            if (shorter && *shorter) {
                message = shorter;
#ifdef CNTRL_EMULATOR
                line.translation_short = true;
#endif
            }
        }
        if (!utf8::copy(line.text, sizeof(line.text), message)) {
            while (std::strlen(line.text) > sizeof(line.text) - 4) utf8::erase_last(line.text);
            std::strcat(line.text, "...");
        }
        show(screen, pane);
    }
    void page_transition(bool undo, unsigned duration, unsigned first, unsigned count, uint32_t now) {
        begin_transition(undo, duration, int(first), 0, false, false, count, true, now);
    }
    void transition(bool undo, std::optional<unsigned> duration, int pane = -1, unsigned reserved = 0, bool vertical = false, bool panorama = true, unsigned pane_count = 1) {
        begin_transition(undo, duration, pane, reserved, vertical, panorama, pane_count, false, 0);
    }
private:
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(renderer_begin_transition)
#endif
    void begin_transition(bool undo, std::optional<unsigned> duration, int pane, unsigned reserved, bool vertical, bool panorama, unsigned pane_count, bool page_scroll, uint32_t now) {
        if (message_) return;
        if (!frame_count_ || !animations_ || !usable_ || preparing_ || animating_) return;
        if (!page_scroll && !display_.ready()) return;
        for (const auto &screen : screens_) if (!screen.valid) return;
        if (page_scroll && frame_count_ == 1) {
            bool ring = true;
            for (unsigned i = unsigned(pane); i < screens_.size() && i - unsigned(pane) < pane_count; ++i)
                ring = ring && ring_compatible(i);
            // Hardware scroll retains the outgoing frames in the displays' RAM.
            if (!ring) {
                if (!page_previous_.resize(area_ * sizeof(uint16_t))) return;
                previous_ = reinterpret_cast<uint16_t *>(page_previous_.data);
                std::copy_n(cache_, area_, previous_);
            }
        }
        if (frame_count_ == 2) for (const auto &screen : screens_) std::copy(cache_ + screen.offset, cache_ + screen.offset + screen.viewport.width * screen.viewport.height, previous_ + screen.offset);
        drawing_ = -1; undo_ = undo; selected_ = pane; reserved_ = std::min(reserved, unsigned(screens_.size())); vertical_ = vertical; panorama_ = panorama;
        selected_count_ = pane_count;
        duration_ = duration.value_or(vertical ? 200 : 500); preparing_ = true;
        if (page_scroll) {
            page_scroll_ = true;
            prepare_screen_ = unsigned(pane);
            started_ = now;
            return;
        }
        for (auto &screen : screens_) screen.dirty = true;
    }
public:
    void draw(uint32_t now = 0) {
        display_.poll();
        if (!usable_ || display_.priority_due()) return;
        if (display_.failed()) { invalidate(); error(i18n::text(i18n::Message::display_transfer_failed)); }
        if (!display_.ready()) return;
        if (reset_scroll_) { display_.reset_scroll(); reset_scroll_ = false; }
        if (preparing_ && page_scroll_) { prepare_page_scroll(now); return; }
        if (preparing_ && frame_count_ == 1) {
            for (unsigned i = 0; i < screens_.size(); ++i) { incoming_[i] = screens_[i].requested; screens_[i].dirty = false; }
            start_animation(now); return;
        }
        if (animating_) {
            if (frame_count_ == 1 && !page_scroll_ && !prepare_incoming()) return;
            animate(now); return;
        }
        if (drawing_ < 0) {
            for (unsigned i = 0; i < screens_.size(); ++i) {
                const unsigned screen = (next_screen_ + i) % screens_.size();
                if (!screens_[screen].dirty) continue;
                screens_[screen].dirty = false;
                next_screen_ = (screen + 1) % screens_.size();
                begin_paint(screen, screen == 0 && message_ ? *message_ : screens_[screen].requested); break;
            }
        }
        if (drawing_ < 0) {
            if (preparing_) start_animation(now);
            else dim();
            return;
        }
        if (rendering_) { paint_step(); return; }
        flush_paint();
    }
private:
    struct Screen { Viewport viewport; unsigned offset; Pane requested; bool dirty = true, valid = false; unsigned ring = 0; Region damage; };
    Display &display_;
    const Fonts &fonts_;
    Raster raster_;
    uint16_t *cache_ = nullptr, *previous_ = nullptr;
    MemoryBuffer frames_[2], pending_frames_[2];
    MemoryBuffer page_previous_;
    CheckedArray<Pane> incoming_, pending_incoming_;
    unsigned area_ = 0, frame_count_ = 0, pending_count_ = 0;
    bool animations_ = true, pending_animations_ = true, prepared_ = false;
    int incoming_screen_ = -1;
    std::vector<Screen> screens_;
    std::vector<uint8_t> transfer_;
    Pane painting_;
    Region painting_region_;
    std::optional<Pane> message_;
    uint32_t message_revision_ = 0;
    bool usable_ = false, preparing_ = false, animating_ = false, rendering_ = false, undo_ = false, vertical_ = false, panorama_ = true;
    bool reset_scroll_ = true, ring_scroll_ = false, ring_step_ = false, reveal_ = false, settling_ = false, settle_anchor_ = false;
    unsigned reveal_screen_ = 0;
    unsigned ring_width_ = 0;
    unsigned prepare_screen_ = 0;
    bool page_scroll_ = false;
    uint32_t settled_ = 0;
    unsigned reserved_ = 0;
    unsigned selected_count_ = 1, brightness_screen_ = 0, next_screen_ = 0;
    int drawing_ = -1, selected_ = -1;
#ifdef CNTRL_EMULATOR
    std::vector<TranslationRegions> translation_regions_;
#endif
    unsigned column_ = 0, field_ = 0, letter_ = 0, progress_ = 0, duration_ = 0, animation_screen_ = 0, animation_column_ = 0, dim_column_ = 0;
    uint32_t started_ = 0;
    uint8_t brightness_ = 128, requested_brightness_ = 128;
    unsigned bitmap_row_ = 0;
    const BitmapLookup *artwork_source_ = nullptr;
    Bitmap line_bitmap_;
    unsigned line_bitmap_row_ = 0;
    bool line_bitmap_loaded_ = false;
    bool second_bitmap_ = false;
    bool outline_painted_ = false;
    void finish_page_scroll() {
        page_scroll_ = false;
        if (page_previous_.size) {
            previous_ = cache_;
            page_previous_.clear();
        }
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(renderer_prepare_page_scroll)
#endif
    void prepare_page_scroll(uint32_t now) {
        if (prepare_screen_ >= screens_.size() || !moving(prepare_screen_)) {
            start_animation(now);
            return;
        }
        if (drawing_ < 0) {
            auto &screen = screens_[prepare_screen_];
            screen.dirty = false;
            begin_paint(prepare_screen_, screen.requested);
        }
        if (rendering_) paint_step();
        else {
            flush_paint();
            if (drawing_ < 0) ++prepare_screen_;
        }
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(renderer_flush_paint)
#endif
    void flush_paint() {
        const unsigned index = unsigned(drawing_);
        auto &screen = screens_[index];
        const unsigned physical = physical_column(index, column_);
        const unsigned width = std::min({8u, unsigned(painting_region_.right) - column_,
                                        display_.band_width(index, physical)});
        const unsigned end = column_ + width, stride = screen.viewport.width;
        const auto *pixels = raster_.pixels();
        if (!preparing_) {
            Region changed{int(column_), painting_region_.top, int(end), painting_region_.bottom};
            if (frame_count_ && screen.valid) {
                changed = {};
                for (int y = painting_region_.top; y < painting_region_.bottom; ++y) {
                    const unsigned offset = unsigned(y) * stride;
                    const auto *current = pixels + offset;
                    const auto *cached = cache_ + screen.offset + offset;
                    unsigned left = column_, right = end;
                    while (left < right && current[left] == cached[left]) ++left;
                    if (left == right) continue;
                    while (right > left + 1 && current[right - 1] == cached[right - 1]) --right;
                    changed.include(int(left), y, right - left, 1);
                }
            }
            if (!changed.empty()) {
                const unsigned height = unsigned(changed.bottom - changed.top);
                for (int x = changed.left; x < changed.right; ++x)
                    for (int y = changed.top; y < changed.bottom; ++y)
                        encode(unsigned(x - changed.left) * height + unsigned(y - changed.top),
                               dim_pixel(index, pixels[unsigned(y) * stride + unsigned(x)]));
                const unsigned span = unsigned(changed.right - changed.left);
                if (!submit_band(index, unsigned(changed.left), unsigned(changed.top), span, height)) return;
            }
        }
        if (frame_count_)
            for (int y = painting_region_.top; y < painting_region_.bottom; ++y) {
                const unsigned offset = unsigned(y) * stride + column_;
                std::copy_n(pixels + offset, width, cache_ + screen.offset + offset);
            }
        column_ = end;
        if (end == unsigned(painting_region_.right)) { screen.valid = true; drawing_ = -1; }
    }
    void damage(Screen &screen, const Pane &content) {
        const auto &before = screen.requested;
        const auto &old_clip = before.text_clip, &clip = content.text_clip;
        bool full = before.three_bands != content.three_bands || before.split_middle != content.split_middle || before.scene != content.scene || before.heading_band != content.heading_band || before.focused != content.focused
            || before.switch_label_alignment != content.switch_label_alignment || before.styled_body != content.styled_body
            || before.first_clipped_line != content.first_clipped_line || before.clipped_lines != content.clipped_lines
            || old_clip.x != clip.x || old_clip.y != clip.y || old_clip.width != clip.width || old_clip.height != clip.height
            || before.bitmap.source != content.bitmap.source || before.bitmap.offset != content.bitmap.offset
            || before.second_bitmap.source != content.second_bitmap.source || before.second_bitmap.offset != content.second_bitmap.offset
            || before.second_bitmap.generation != content.second_bitmap.generation
            || before.bitmap.generation != content.bitmap.generation || std::memcmp(&before.graphics, &content.graphics, sizeof(content.graphics));
        // Compare values, not TextLine/Rectangle padding, when deciding damage.
        for (unsigned i = 0; i < max_lines && !full; ++i) {
            const auto &a = before.lines[i], &b = content.lines[i];
            bool changed = std::strcmp(a.text, b.text) || std::memcmp(&a.graphics, &b.graphics, sizeof(a.graphics))
                || a.x != b.x || a.y != b.y || a.centered != b.centered || a.wrap != b.wrap || a.fit != b.fit || a.stippled != b.stippled
                || a.color_mask != b.color_mask || a.alternate_color != b.alternate_color || a.outline != b.outline
                || a.artwork_index != b.artwork_index || a.artwork_generation != b.artwork_generation
                || a.flag_marked != b.flag_marked || a.auto_contrast != b.auto_contrast
                || a.icon != b.icon || a.leading_icon != b.leading_icon;
#ifdef CNTRL_EMULATOR
            if (!translation_regions_.empty())
                changed = changed || a.translation_id != b.translation_id || a.translation_short != b.translation_short
                    || std::memcmp(a.translation_literals, b.translation_literals, sizeof(a.translation_literals));
#endif
            if (changed && content.clips_text(i)) screen.damage.include(clip.x, clip.y, clip.width, clip.height);
            else full = changed;
        }
        if (full) {
            screen.damage = {0, 0, int(screen.viewport.width), int(screen.viewport.height)};
            return;
        }
        for (unsigned i = 0; i < 4; ++i) {
            const auto &a = before.rectangles[i], &b = content.rectangles[i];
            if (a.x != b.x || a.y != b.y || a.width != b.width || a.height != b.height || a.color != b.color || a.stippled != b.stippled) {
                for (const auto *r : {&before.rectangles[i], &content.rectangles[i]}) screen.damage.include(r->x, r->y, r->width, r->height);
            }
            if (std::memcmp(&before.circles[i], &content.circles[i], sizeof(Circle))) {
                for (const auto *c : {&before.circles[i], &content.circles[i]}) if (c->diameter) {
                    const unsigned span = c->diameter + 2 * c->annulus;
                    screen.damage.include(int(c->x) - int(span) / 2, int(c->y) - int(span) / 2, span, span);
                }
            }
        }
        const auto &a = before.toggle, &b = content.toggle;
        if (a.x != b.x || a.y != b.y || a.visible != b.visible || a.enabled != b.enabled || a.disabled != b.disabled) {
            const unsigned height = std::max(4u, screen.viewport.height * 7 / 64);
            for (const auto *t : {&before.toggle, &content.toggle}) if (t->visible) screen.damage.include(t->x, t->y, height * 13 / 7, height);
        }
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(renderer_begin_paint)
#endif
    void begin_paint(unsigned screen, const Pane &content) {
        drawing_ = int(screen); painting_ = content;
        auto &s = screens_[screen]; const auto v = s.viewport;
        fit_text(painting_, v);
        if (painting_.switch_label_alignment != SwitchLabelAlignment::center) {
            for (unsigned index : {0u, 2u}) {
                auto &line = painting_.lines[index];
                if (!line.text[0]) continue;
                const auto ink = fonts_.bounds(line.graphics.font, line.graphics.size, line.graphics.asset, line.text);
                const int inset = line.x;
                // The heavier switch-label stroke extends one pixel to the right.
                const int left = painting_.switch_label_alignment == SwitchLabelAlignment::right
                    ? int(v.width) - inset - ink.width - 1 : inset;
                line.centered = false;
                line.x = uint16_t(std::max(0, left - ink.left));
            }
        }
        painting_region_ = !s.valid || preparing_ || animating_ ? Region{0, 0, int(v.width), int(v.height)} : s.damage;
        s.damage = {};
        painting_region_ = {std::max(0, painting_region_.left), std::max(0, painting_region_.top), std::min(int(v.width), painting_region_.right), std::min(int(v.height), painting_region_.bottom)};
        if (painting_region_.empty()) { drawing_ = -1; return; }
        column_ = unsigned(painting_region_.left); field_ = letter_ = 0;
        raster_.configure(v, painting_.graphics, painting_region_); backgrounds();
        bitmap_row_ = 0;
        line_bitmap_loaded_ = false;
        second_bitmap_ = false;
        outline_painted_ = false;
#ifdef CNTRL_EMULATOR
        if (!translation_regions_.empty()) {
            auto &regions = translation_regions_[screen];
            regions.clear();
            for (unsigned i = 0; i < max_lines; ++i) {
                const auto &line = painting_.lines[i];
                if (!line.translation_id) continue;
                auto add = [&](uint8_t literal, unsigned first, unsigned end) {
                    TranslationRegion region;
                    region.id = line.translation_id;
                    region.short_form = line.translation_short;
                    region.literal = literal;
                    region.bounds = raster_.text_region(line, text_y(i), region.glyphs, first, end);
                    if (!region.bounds.empty()) regions.push_back(std::move(region));
                };
                const unsigned count = i18n::definitions[line.translation_id - 1].count;
                if (!count) { add(255, 0, UINT_MAX); continue; }
                const unsigned length = unsigned(std::strlen(line.text));
                for (unsigned literal = 0; literal <= count; ++literal) {
                    unsigned begin = std::min(length, unsigned(line.translation_literals[literal][0]));
                    unsigned end = std::min(length, unsigned(line.translation_literals[literal][1]));
                    while (begin < end && line.text[begin] == ' ') ++begin;
                    while (end > begin && line.text[end - 1] == ' ') --end;
                    if (begin == end) continue;
                    unsigned first = 0, last = 0;
                    const char *cursor = line.text;
                    for (uint32_t code; cursor < line.text + end;) {
                        if (cursor < line.text + begin) ++first;
                        if (!utf8::next(cursor, code)) break;
                        ++last;
                    }
                    add(uint8_t(literal), first, last);
                }
            }
        }
#endif
        for (const auto &circle : painting_.circles) raster_.circle(circle);
        for (const auto &r : painting_.rectangles) raster_.rectangle(r.x, r.y, r.width, r.height, r.color, r.stippled);
        raster_.toggle(painting_.toggle); rendering_ = true; incoming_screen_ = -1;
        for (unsigned i = 0; i < max_lines; ++i) {
            const auto &line = painting_.lines[i];
            const bool show_flag = line.text[0] && (line.graphics.flag || line.flag_marked);
            if (!show_flag && line.icon == LineIcon::none && line.leading_icon == LineIcon::none) continue;
            raster_.clip(text_clip(i));
            const auto bounds = fonts_.bounds(line.graphics.font, line.graphics.size, line.graphics.asset, line.text);
            auto draw_icon = [&](LineIcon icon, unsigned column) {
                if (icon == LineIcon::none) return;
                const int left = int(line.x) - int(column * (line_icon_size + line_icon_gap));
                const int top = text_y(i) + bounds.top + (bounds.height - int(line_icon_size)) / 2;
                const auto &bitmap = line_icons[unsigned(icon)];
                for (unsigned row = 0; row < line_icon_size; ++row)
                    for (unsigned col = 0; col < line_icon_size; ++col)
                        if (bitmap[row] & (0x80u >> col))
                            raster_.pixel(left + int(col), top + int(row), line.graphics.foreground);
            };
            draw_icon(line.leading_icon, 2);
            draw_icon(line.icon, 1);
            if (!show_flag) continue;
            const int x = int(line.x) - int(flags::width + flags::label_gap);
            const int row_height = line.graphics.line_height;
            const int center = text_y(i) + bounds.top - (row_height - bounds.height) / 2 + row_height / 2;
            raster_.flag(line.graphics.flag, x, center - int(flags::height / 2));
            if (line.flag_marked)
                raster_.circle({uint16_t(x - int(flags::marker_after + flags::height / 2)), 0, flags::height - 2, 0, 0x05a0, 0}, center);
        }
        raster_.clip(painting_region_);
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(renderer_fit_text)
#endif
    void fit_text(Pane &pane, Viewport viewport) const {
        unsigned count = 0;
        for (const auto &line : pane.lines) if (line.text[0]) ++count;
        const unsigned pad = pane.graphics.pad;
        const unsigned available_height = viewport.height > 2 * pad ? viewport.height - 2 * pad : 0;
        for (unsigned index = 0; index < max_lines; ++index) {
            auto &line = pane.lines[index];
            if (!line.text[0] || (line.graphics.font != localized_face && !line.fit)) continue;
            const unsigned face = line.graphics.font, asset = face == localized_face ? 0 : line.graphics.asset;
            unsigned maximum = std::min(96u, unsigned(line.graphics.size));
            if (line.fit && !pane.scene) for (unsigned size = 8; size <= 96; ++size) if (fonts_.supports(face, size, asset)) { maximum = std::max(maximum, size); break; }
            const unsigned height = pane.three_bands ? band_edge(pane, index, viewport.height, true) - band_edge(pane, index, viewport.height, false)
                : line.y < 0 ? available_height / std::max(1u, count) : line.graphics.line_height;
            const int left = line.centered ? int(pad) : std::max(int(pad), int(line.x));
            const int width = std::max(0, int(viewport.width) - (pane.scene ? 8 : int(pad) + left));
            const auto original = fonts_.bounds(face, line.graphics.size, asset, line.text);
            auto choose = [&]() {
                for (unsigned size = maximum; size >= (pane.scene ? 16u : 8u); size -= pane.scene ? 4 : 1) {
                    if (!fonts_.supports(face, size, asset)) continue;
                    const auto bounds = fonts_.bounds(face, size, asset, line.text);
                    unsigned rows = 1;
                    const unsigned line_height = std::max(size, unsigned(std::max(0, bounds.height)));
                    if (line.wrap) {
                        TextLine candidate = line; candidate.graphics.size = uint8_t(size);
                        rows = Raster::localized_position(fonts_, candidate, UINT_MAX, width).row + 1;
                    }
                    if ((!line.wrap && bounds.width > width) || rows * line_height > height) continue;
                    line.graphics.size = uint8_t(size);
                    if (line.y < 0) {
                        line.graphics.line_height = uint16_t(line_height);
                        line.graphics.top = uint16_t(std::max(0, -bounds.top));
                    } else if (line.fit && pane.three_bands) {
                        line.y = int16_t(int((index + 1) * viewport.height / 3) - bounds.height - bounds.top);
                    } else if (size != maximum) {
                        line.y = int16_t(int(line.y) + original.top + (int(height) - bounds.height) / 2 - bounds.top);
                    }
                    return true;
                }
                return false;
            };
            if (choose()) continue;
            if (face == localized_face && line.graphics.asset) {
                const char *shorter = i18n::short_text(static_cast<i18n::Message>(line.graphics.asset - 1));
                if (shorter && *shorter) {
                    utf8::copy(line.text, sizeof(line.text), shorter);
#ifdef CNTRL_EMULATOR
                    line.translation_short = true;
#endif
                    if (choose()) continue;
                }
            }
            char prefix[sizeof(line.text)]; utf8::copy(prefix, sizeof(prefix), line.text);
            while (*prefix) {
                utf8::erase_last(prefix);
                if (std::strlen(prefix) + 3 >= sizeof(line.text)) continue;
                std::snprintf(line.text, sizeof(line.text), "%s...", prefix);
                if (choose()) break;
            }
        }
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(renderer_paint_step)
#endif
    void paint_step() {
        const auto &bitmap = second_bitmap_ ? painting_.second_bitmap : painting_.bitmap;
        const auto v = screens_[unsigned(drawing_)].viewport;
        const unsigned bitmap_top = painting_.styled_body ? painting_.lines[0].graphics.line_height + 2 : 0;
        if (bitmap.source && !painting_.three_bands && bitmap_top + bitmap_row_ < v.height) {
            const unsigned y = bitmap_top + bitmap_row_;
            const unsigned offset = bitmap.offset + (bitmap_row_++ * bitmap.height / (v.height - bitmap_top)) * bitmap.width * 2;
            auto *row = raster_.pixels() + y * v.width;
            if (bitmap.width == v.width) bitmap.source->read_bitmap(bitmap.generation, offset, row, v.width);
            else for (unsigned x = 0; x < v.width; ++x)
                bitmap.source->read_bitmap(bitmap.generation, offset + (x * bitmap.width / v.width) * 2, row + x, 1);
            return;
        }
        const unsigned field = second_bitmap_ ? 3 : 1;
        const unsigned start = band_edge(painting_, field, v.height, false);
        const unsigned height = band_edge(painting_, field, v.height, true) - start;
        const unsigned bitmap_height = std::min(height, unsigned(bitmap.height));
        if (painting_.three_bands && bitmap.source && bitmap.width == v.width && bitmap_row_ < bitmap_height) {
            const unsigned top = start + (height - bitmap_height) / 2;
            const unsigned row = bitmap_row_++;
            const unsigned source_row = row * bitmap.height / bitmap_height;
            bitmap.source->read_bitmap(bitmap.generation, bitmap.offset + source_row * bitmap.width * 2,
                                       raster_.pixels() + (top + row) * v.width, bitmap.width);
            return;
        }
        if (!second_bitmap_ && painting_.split_middle) {
            second_bitmap_ = true; bitmap_row_ = 0;
            return;
        }
        auto &line = painting_.lines[field_];
        const int y = text_y(field_);
        if ((line.auto_contrast || (field_ && painting_.styled_body)) && !letter_ && !outline_painted_ && line.text[0])
            raster_.artwork_contrast(line, y);
        if (line.artwork_index && paint_line_artwork(line, v, y)) return;
        const bool heavier = painting_.scene && (field_ == 0 || field_ == 2);
        raster_.clip(text_clip(field_));
        if (!outline_painted_ && line.text[0] && line.outline != TextOutline::none) {
            if (raster_.letter(line, letter_, y, false, true)) ++letter_;
            else { outline_painted_ = true; letter_ = 0; }
            raster_.clip(painting_region_);
            return;
        }
        const bool painted = (letter_ || raster_.intersects(line, y, heavier)) && raster_.letter(line, letter_, y, heavier);
        raster_.clip(painting_region_);
        if (painted) ++letter_;
        else { letter_ = 0; outline_painted_ = false; line_bitmap_loaded_ = false; if (++field_ == max_lines) {
            backgrounds(true);
            raster_.corners(painting_.focused); rendering_ = false;
        } }
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(renderer_line_artwork)
#endif
    bool paint_line_artwork(const TextLine &line, Viewport viewport, int y) {
        if (!line_bitmap_loaded_) {
            line_bitmap_ = artwork_source_ ? artwork_source_->bitmap_for(line.artwork_generation, line.artwork_index) : Bitmap{};
            line_bitmap_loaded_ = true;
            line_bitmap_row_ = 0;
        }
        if (!line_bitmap_.source || line_bitmap_.width != viewport.width) return false;
        const unsigned top = painting_.three_bands
            ? band_edge(painting_, field_, viewport.height, false)
            : unsigned(std::max(0, y - int(line.graphics.top)));
        const unsigned bottom = std::min(viewport.height, painting_.three_bands
            ? band_edge(painting_, field_, viewport.height, true)
            : top + line.graphics.line_height);
        if (top >= bottom) return false;
        const unsigned height = std::min(unsigned(line_bitmap_.height), bottom - top);
        if (line_bitmap_row_ >= height) return false;
        const unsigned row = line_bitmap_row_++;
        const unsigned source_row = (line_bitmap_.height - height) / 2 + row;
        const unsigned target_row = top + (bottom - top - height) / 2 + row;
        line_bitmap_.source->read_bitmap(line_bitmap_.generation,
            line_bitmap_.offset + source_row * viewport.width * 2,
            raster_.pixels() + target_row * viewport.width, viewport.width);
        return true;
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(renderer_start_animation)
#endif
    void start_animation(uint32_t now) {
        preparing_ = false; animating_ = true; progress_ = 0;
        if (!page_scroll_) started_ = now;
        animation_screen_ = animation_column_ = 0; incoming_screen_ = -1;
        ring_scroll_ = !vertical_; ring_step_ = false; reveal_ = settling_ = settle_anchor_ = false;
        for (unsigned i = 0; i < screens_.size(); ++i)
            if (moving(i) && !ring_compatible(i)) ring_scroll_ = false;
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(renderer_ring_compatible)
#endif
    bool ring_compatible(unsigned i) const {
        const auto v = screens_[i].viewport;
        return display_.scroll_columns(i) > v.width && v.width == screens_[0].viewport.width
            && v.gap == screens_[0].viewport.gap;
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(renderer_prepare_incoming)
#endif
    bool prepare_incoming() {
        unsigned screen = animation_screen_;
        while (screen < screens_.size() && !moving(screen)) ++screen;
        if (screen == screens_.size()) return true;
        if (!vertical_ && panoramic()) {
            const unsigned first = selected_ >= 0 ? unsigned(selected_) : 0;
            const unsigned end = selected_ >= 0 ? std::min(unsigned(screens_.size()), first + selected_count_)
                : unsigned(screens_.size()) - reserved_;
            screen = undo_ ? end - 1 : first;
        }
        if (incoming_screen_ == int(screen)) return true;
        if (drawing_ < 0) begin_paint(screen, incoming_[screen]);
        if (rendering_) { paint_step(); return false; }
        incoming_screen_ = int(screen); drawing_ = -1; return true;
    }
    uint16_t incoming_pixel(unsigned screen, unsigned x, unsigned y) const {
        const auto &s = screens_[screen];
        return frame_count_ == 1 && !page_scroll_ ? raster_.pixels()[y * s.viewport.width + x]
            : cache_[s.offset + y * s.viewport.width + x];
    }
    void encode(unsigned index, uint16_t pixel) { transfer_[2 * index] = uint8_t(pixel >> 8); transfer_[2 * index + 1] = uint8_t(pixel); }
    uint16_t dim_pixel(unsigned screen, uint16_t pixel) const {
        if (screen != brightness_screen_ || brightness_ == 128) return pixel;
        return uint16_t((((pixel >> 11) * brightness_ + 64) / 128) << 11 |
            (((((pixel >> 5) & 63) * brightness_ + 64) / 128) << 5) | (((pixel & 31) * brightness_ + 64) / 128));
    }
    void dim() {
        auto &screen = screens_[brightness_screen_]; if (!screen.valid) return;
        if (!frame_count_) {
            if (brightness_ != requested_brightness_) {
                brightness_ = requested_brightness_; screen.dirty = true; screen.valid = false;
            }
            return;
        }
        if (!dim_column_) { if (brightness_ == requested_brightness_) return; brightness_ = requested_brightness_; }
        for (unsigned y = 0; y < screen.viewport.height; ++y) encode(y, dim_pixel(brightness_screen_, cache_[screen.offset + y * screen.viewport.width + dim_column_]));
        if (submit_column(brightness_screen_, dim_column_, screen.viewport.height)) dim_column_ = (dim_column_ + 1) % screen.viewport.width;
    }
    static unsigned band_edge(const Pane &pane, unsigned field, unsigned height, bool end) {
        if (pane.scene) {
            if (pane.split_middle && field == 1) return end ? height / 2 : height / 4;
            if (pane.split_middle && field == 3) return end ? height * 3 / 4 : height / 2;
            const unsigned edge = field + unsigned(end);
            return edge == 0 ? 0 : edge == 1 ? height / 4 : edge == 2 ? height * 3 / 4 : height;
        }
        if (pane.split_middle && (field == 1 || field == 3)) {
            if (field == 1) return end ? height / 2 : height / 3;
            return end ? 2 * height / 3 : height / 2;
        }
        return (field + unsigned(end)) * height / 3;
    }
    Region text_clip(unsigned field) const {
        if (!painting_.clips_text(field)) return painting_region_;
        const auto &box = painting_.text_clip;
        return {std::max(painting_region_.left, int(box.x)), std::max(painting_region_.top, int(box.y)),
                std::min(painting_region_.right, box.x + box.width), std::min(painting_region_.bottom, box.y + box.height)};
    }
    int text_y(unsigned field) const {
        const auto &line = painting_.lines[field];
        if (line.y >= 0 || painting_.clips_text(field)) return line.y + line.graphics.top;
        const unsigned height = screens_[unsigned(drawing_)].viewport.height;
        if (painting_.three_bands) {
            const unsigned start = band_edge(painting_, field, height, false), end = band_edge(painting_, field, height, true), used = raster_.rows(line) * line.graphics.line_height;
            const int baseline_offset = painting_.scene && (field == 1 || field == 3) ? 2 : 0;
            return int(start + (used < end - start ? (end - start - used) / 2 : 0) + line.graphics.top) + baseline_offset;
        }
        unsigned count = 0, used = 0, preceding = 0, index = 0;
        for (unsigned i = 0; i < max_lines; ++i) if (painting_.lines[i].text[0] && !painting_.clips_text(i)) {
            const auto &item = painting_.lines[i]; unsigned rows = raster_.rows(item);
            if (i < field) { preceding += rows * item.graphics.line_height; index += rows; }
            count += rows; used += rows * item.graphics.line_height;
        }
        const unsigned pad = painting_.graphics.pad, available = height > 2 * pad ? height - 2 * pad : 0;
        return int(pad + preceding + (used < available && count ? (available - used) * (2 * index + 1) / (2 * count) : 0) + line.graphics.top);
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(renderer_backgrounds)
#endif
    void backgrounds(bool preserve = false) {
        const auto v = screens_[unsigned(drawing_)].viewport;
        unsigned start = painting_.heading_band ? 0 : painting_.graphics.pad;
        for (unsigned i = 0; i < max_lines; ++i) {
            if (painting_.clips_text(i)) continue;
            const auto &line = painting_.lines[i];
            if (!line.text[0] && !(painting_.scene && !preserve && (i == 0 || i == 2))) continue;
            if (preserve && line.y >= 0) {
                if (line.stippled) {
                    auto b = fonts_.bounds(line.graphics.font, line.graphics.size, line.graphics.asset, line.text);
                    const int x = line.centered ? (int(v.width) - b.width) / 2 : line.x + b.left;
                    raster_.rectangle(x, text_y(i) + b.top, b.width, b.height, line.graphics.background, true);
                }
                continue;
            }
            unsigned end = v.height > painting_.graphics.pad ? v.height - painting_.graphics.pad : 0;
            if (painting_.three_bands) { start = band_edge(painting_, i, v.height, false); end = band_edge(painting_, i, v.height, true); }
            else for (unsigned j = i + 1; j < max_lines; ++j) if (painting_.lines[j].text[0] && !painting_.clips_text(j)) {
                const int bottom = text_y(i) - line.graphics.top + raster_.rows(line) * line.graphics.line_height;
                end = unsigned(std::max(0, (bottom + text_y(j) - painting_.lines[j].graphics.top) / 2)); break;
            }
            const bool heading = painting_.heading_band && i == 0;
            if (heading && !painting_.three_bands) end = unsigned(std::max(0, text_y(i) - line.graphics.top + line.graphics.line_height + 2));
            const unsigned inset = heading ? 0 : painting_.graphics.pad;
            end = std::min(end, v.height > inset ? v.height - inset : 0);
            if ((!preserve || line.stippled) && end > start && v.width > 2 * inset)
                raster_.rectangle(inset, start, v.width - 2 * inset, end - start, line.graphics.background, preserve);
            start = end;
        }
    }
    bool moving(unsigned screen) const { return selected_ >= 0 ? screen >= unsigned(selected_) && screen - unsigned(selected_) < selected_count_ : screen + reserved_ < screens_.size(); }
    bool panoramic() const { return panorama_ && (selected_ < 0 || selected_count_ > 1); }
    unsigned distance() const {
        unsigned result = 1;
        for (unsigned i = 0; i < screens_.size(); ++i) if (moving(i)) result = std::max(result, vertical_ ? screens_[i].viewport.height : screens_[i].viewport.width + (panoramic() ? screens_[i].viewport.gap : 0));
        return result;
    }
    unsigned screen_shift(Viewport v) const {
        return progress_ * (vertical_ ? v.height : v.width + (panoramic() ? v.gap : 0)) / distance();
    }
    uint16_t sample(unsigned screen, unsigned x, unsigned y, unsigned shift) const {
        const auto &s = screens_[screen]; const auto v = s.viewport;
        const unsigned height = v.height;
        if (vertical_) {
            int source = int(y) + (undo_ ? -int(shift) : int(shift)); const bool incoming = source < 0 || source >= int(height);
            source = (source + int(height)) % int(height);
            return incoming ? incoming_pixel(screen, x, unsigned(source)) : previous_[s.offset + unsigned(source) * v.width + x];
        }
        int source = int(x) + (undo_ ? int(shift) : -int(shift));
        if (!panoramic()) {
            const bool incoming = source < 0 || source >= int(v.width); source = (source + int(v.width)) % int(v.width);
            return incoming ? incoming_pixel(screen, unsigned(source), y) : previous_[s.offset + y * v.width + unsigned(source)];
        }
        int pane = int(screen);
        int first = selected_ >= 0 ? selected_ : 0;
        int end = selected_ >= 0 ? std::min(int(screens_.size()),selected_ + int(selected_count_)) : int(screens_.size());
        while (source < 0 && pane > first) { --pane; source += int(screens_[unsigned(pane)].viewport.width + screens_[unsigned(pane)].viewport.gap); }
        while (pane + 1 < end && source >= int(screens_[unsigned(pane)].viewport.width + screens_[unsigned(pane)].viewport.gap)) { source -= int(screens_[unsigned(pane)].viewport.width + screens_[unsigned(pane)].viewport.gap); ++pane; }
        const auto &p = screens_[unsigned(pane)];
        if (source < 0 || (pane + 1 == end && source >= int(p.viewport.width + p.viewport.gap))) {
            source += source < 0 ? int(p.viewport.width + p.viewport.gap) : -int(p.viewport.width + p.viewport.gap);
            if (source < 0 || source >= int(p.viewport.width)) return 0;
            return incoming_pixel(unsigned(pane), unsigned(source), std::min(y, p.viewport.height - 1));
        }
        if (source >= int(p.viewport.width) || y >= p.viewport.height) return 0;
        if (reserved_ && undo_ && unsigned(pane) >= screens_.size() - reserved_ && screens_.size() > reserved_) { const auto &left = screens_[screens_.size() - reserved_ - 1]; return incoming_pixel(unsigned(screens_.size()) - reserved_ - 1, std::min(unsigned(source), left.viewport.width - 1), std::min(y, left.viewport.height - 1)); }
        return previous_[p.offset + y * p.viewport.width + unsigned(source)];
    }
    unsigned physical_column(unsigned screen, unsigned column) const {
        const unsigned columns = display_.scroll_columns(screen);
        return columns ? (screens_[screen].ring + column) % columns : column;
    }
    bool submit_band(unsigned screen, unsigned column, unsigned top, unsigned width, unsigned height) {
        const unsigned physical = physical_column(screen, column);
        if (width == 1 && !top && display_.scroll_columns(screen))
            return display_.ring_column(screen, physical, transfer_.data(), height);
        return display_.submit(screen, physical, top, width, height, transfer_.data());
    }
    bool submit_column(unsigned screen, unsigned column, unsigned height) {
        return submit_band(screen, column, 0, 1, height);
    }
    unsigned ring_quantum() const {
        unsigned quantum = 1, hidden = 8;
        for (unsigned i = 0; i < screens_.size(); ++i) if (moving(i)) {
            quantum = std::max(quantum, display_.scroll_quantum(i));
            hidden = std::min(hidden, display_.scroll_columns(i) - screens_[i].viewport.width);
        }
        return std::min(quantum, hidden);
    }
    bool scroll_due(uint32_t now, unsigned progress) const {
        return uint64_t(uint32_t(now - started_)) >= uint64_t(progress) * duration_ * 1000 / distance();
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(renderer_animate_ring)
#endif
    void animate_ring(uint32_t now) {
        if (settle_anchor_) {
            settled_ = now; settle_anchor_ = false; settling_ = true; return;
        }
        if (settling_) {
            if (uint32_t(now - settled_) < display_.scroll_settle_us()) return;
            settling_ = false;
        }
        if (reveal_) {
            // Fill the hidden columns during the interval between visible steps.
            if (page_scroll_ && !scroll_due(now, progress_)) return;
            if (!reveal_screen_ && moving(0) && moving(unsigned(screens_.size() - 1))) {
                bool same = true;
                for (const auto &s : screens_) if (s.ring != screens_[0].ring) same = false;
                if (same && display_.scroll_all(screens_[0].ring)) { reveal_ = false; settle_anchor_ = true; return; }
            }
            while (reveal_screen_ < screens_.size() && !moving(reveal_screen_)) ++reveal_screen_;
            if (reveal_screen_ < screens_.size()) {
                do {
                    if (moving(reveal_screen_)) display_.scroll(reveal_screen_, screens_[reveal_screen_].ring);
                    ++reveal_screen_;
                } while (page_scroll_ && reveal_screen_ < screens_.size());
                if (!page_scroll_) return;
            }
            reveal_ = false; settle_anchor_ = true; return;
        }
        if (!ring_step_) {
            if (progress_ == distance()) {
                if (page_scroll_) { animating_ = false; finish_page_scroll(); return; }
                if (frame_count_ == 2) for (unsigned i = 0; i < screens_.size(); ++i) if (moving(i)) {
                    const auto &s = screens_[i];
                    const unsigned shift = screen_shift(s.viewport);
                    for (unsigned y = 0; y < s.viewport.height; ++y) for (unsigned x = 0; x < s.viewport.width; ++x)
                        raster_.pixels()[y * s.viewport.width + x] = sample(i, x, y, shift);
                    std::copy(raster_.pixels(), raster_.pixels() + s.viewport.width * s.viewport.height, cache_ + s.offset);
                }
                animating_ = false;
                for (unsigned i = 0; i < screens_.size(); ++i) {
                    screens_[i].dirty = true;
                    if (frame_count_ == 1 && moving(i)) screens_[i].valid = false;
                }
                return;
            }
            const unsigned deadline = std::min(distance(), progress_ + ring_quantum());
            if (!page_scroll_ && !scroll_due(now, deadline)) return;
            ring_width_ = deadline - progress_; progress_ = deadline; ring_step_ = true;
        }
        while (animation_screen_ < screens_.size() && !moving(animation_screen_)) ++animation_screen_;
        if (animation_screen_ == screens_.size()) { animating_ = false; return; }
        auto &screen = screens_[animation_screen_];
        const auto v = screen.viewport; const unsigned columns = display_.scroll_columns(animation_screen_);
        const unsigned ring = (screen.ring + (undo_ ? ring_width_ : columns - ring_width_)) % columns;
        const unsigned x = (undo_ ? v.width - ring_width_ : 0) + animation_column_;
        const unsigned physical = (ring + x) % columns;
        const unsigned width = std::min(ring_width_ - animation_column_, display_.band_width(animation_screen_, physical));
        const unsigned shift = page_scroll_ ? progress_ : screen_shift(v);
        for (unsigned col = 0; col < width; ++col) {
            if (page_scroll_) {
                const unsigned incoming_x = undo_ ? x + col + shift - v.width : x + col + v.width - shift;
                const auto *pixels = cache_ + screen.offset + incoming_x;
                for (unsigned y = 0; y < v.height; ++y)
                    encode(col * v.height + y, dim_pixel(animation_screen_, pixels[y * v.width]));
            } else {
                for (unsigned y = 0; y < v.height; ++y)
                    encode(col * v.height + y, dim_pixel(animation_screen_, sample(animation_screen_, x + col, y, shift)));
            }
        }
        const bool sent = width == 1
            ? display_.ring_column(animation_screen_, physical, transfer_.data(), v.height)
            : display_.submit(animation_screen_, physical, 0, width, v.height, transfer_.data());
        if (!sent) return;
        animation_column_ += width;
        if (animation_column_ < ring_width_) return;
        animation_column_ = 0;
        screen.ring = ring;
        do { ++animation_screen_; } while (animation_screen_ < screens_.size() && !moving(animation_screen_));
        if (animation_screen_ == screens_.size()) {
            animation_screen_ = 0; ring_step_ = false;
            reveal_ = true; reveal_screen_ = 0;
        }
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(renderer_animate)
#endif
    void animate(uint32_t now) {
        if (ring_scroll_) { animate_ring(now); return; }
        if (!animation_screen_ && !animation_column_) {
            const unsigned next = std::min(distance(), progress_ + std::max(1u, distance() / 4));
            if (!scroll_due(now, next)) return;
            progress_ = next;
        }
        while (animation_screen_ < screens_.size() && !moving(animation_screen_)) ++animation_screen_;
        if (animation_screen_ == screens_.size()) { animating_ = false; return; }
        auto &screen = screens_[animation_screen_]; const auto v = screen.viewport;
        const unsigned height = v.height;
        const unsigned width = display_.scroll_columns(animation_screen_) ? 1u : std::min(8u, v.width - animation_column_);
        const unsigned shift = screen_shift(v);
        for (unsigned x = 0; x < width; ++x) for (unsigned y = 0; y < height; ++y) encode(x * height + y, dim_pixel(animation_screen_, sample(animation_screen_, animation_column_ + x, y, shift)));
        if (!(width == 1 ? submit_column(animation_screen_, animation_column_, height) : display_.submit(animation_screen_, animation_column_, 0, width, height, transfer_.data()))) return;
        animation_column_ += width;
        if (animation_column_ == v.width) { animation_column_ = 0; do { ++animation_screen_; } while (animation_screen_ < screens_.size() && !moving(animation_screen_)); }
        if (animation_screen_ == screens_.size()) {
            animation_screen_ = 0;
            if (progress_ == distance()) {
                animating_ = false;
                if (page_scroll_) finish_page_scroll();
                else for (auto &s : screens_) { s.valid = false; s.dirty = true; }
            }
        }
    }
};
} // namespace cntrl::ui
