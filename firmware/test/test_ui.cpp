#define CNTRL_GIT_COMMIT 0x000a1b2
#include <cntrl/ui/renderer.h>
#include <cntrl/ui/pages.h>
#include <cntrl/ui/page_host.h>
#include <cntrl/ui/application_hardware.h>
#include <cntrl/ui/pixel_throb.h>
#include <cassert>
#include <vector>
#include <string>
#include <algorithm>
#include "page_fixture.h"
#include "midi_endpoints.h"

struct Fonts final : cntrl::ui::Fonts {
    const uint8_t bits[2] = {0x80, 0x80};
    mutable unsigned glyph_calls = 0;
    bool supports(unsigned, unsigned, uint32_t = 0) const override { return true; }
    cntrl::ui::Bounds bounds(unsigned, unsigned, uint32_t, const char *s) const override { return {0, 0, int(std::strlen(s) * 2), 2}; }
    bool glyph(unsigned, unsigned, uint32_t, const char *s, unsigned i, cntrl::ui::Glyph &g) const override {
        ++glyph_calls;
        if (i >= std::strlen(s)) return false;
        g = {bits, 1, 2, int(i * 2), 0}; return true;
    }
};
struct Display : cntrl::ui::Display {
    std::vector<uint16_t> pixels = std::vector<uint16_t>(24 * 18, 0);
    bool due = false, pending = false, accept = true;
    const uint8_t *borrowed = nullptr;
    unsigned screen = 0, x = 0, y = 0, width = 0, height = 0, calls = 0, transferred = 0;
    unsigned count() const override { return 1; }
    cntrl::ui::Viewport viewport(unsigned) const override { return {24, 18, 0, 0}; }
    void poll() override {}
    bool ready() const override { return !pending; }
    bool failed() override { return false; }
    bool priority_due() const override { return due; }
    bool submit(unsigned s, unsigned px, unsigned py, unsigned w, unsigned h, const uint8_t *p) override {
        if (!accept || pending) return false;
        screen = s; x = px; y = py; width = w; height = h; borrowed = p; pending = true; ++calls; transferred += w * h; return true;
    }
    void complete() {
        if (!pending) return;
        for (unsigned col = 0; col < width; ++col) for (unsigned row = 0; row < height; ++row) {
            const unsigned i = 2 * (col * height + row);
            pixels[(y + row) * 24 + x + col] = uint16_t(borrowed[i]) << 8 | borrowed[i + 1];
        }
        pending = false;
    }
};
struct RingDisplay final : Display {
    std::vector<uint16_t> ring = std::vector<uint16_t>(26 * 18, 0);
    unsigned offset = 0, reveals = 0;
    bool reject_once = false;
    unsigned scroll_columns(unsigned) const override { return 26; }
    unsigned scroll_quantum(unsigned) const override { return 2; }
    unsigned band_width(unsigned, unsigned column) const override { return std::min(8u, 26u - column); }
    bool ring_column(unsigned s, unsigned col, const uint8_t *p, unsigned h) override {
        return submit(s, col, 0, 1, h, p);
    }
    bool submit(unsigned s, unsigned col, unsigned row, unsigned w, unsigned h, const uint8_t *p) override {
        if (reject_once) { reject_once = false; return false; }
        assert(col + w <= 26);
        return Display::submit(s, col, row, w, h, p);
    }
    void scroll(unsigned, unsigned value) override { offset = value; ++reveals; refresh(); }
    void reset_scroll() override { offset = 0; }
    void refresh() {
        for (unsigned row = 0; row < 18; ++row) for (unsigned col = 0; col < 24; ++col)
            pixels[row * 24 + col] = ring[row * 26 + (offset + col) % 26];
    }
    void complete() {
        if (!pending) return;
        for (unsigned col = 0; col < width; ++col) for (unsigned row = 0; row < height; ++row) {
            const unsigned i = 2 * (col * height + row);
            ring[(y + row) * 26 + x + col] = uint16_t(borrowed[i]) << 8 | borrowed[i + 1];
        }
        pending = false; refresh();
    }
};
static void line_icon_changes_repaint_both_badges_without_text() {
    using cntrl::ui::LineIcon;
    Fonts fonts; Display display;
    uint16_t work[24 * 18] = {};
    cntrl::ui::Renderer renderer(display, fonts, work, 24 * 18);
    cntrl::Pane pane; pane.graphics.pad = 0;
    auto &line = pane.lines[0];
    line.graphics = pane.graphics;
    line.x = 22; line.y = 6;
    for (auto icon : {LineIcon::icon_usb_host_input, LineIcon::icon_usb_device_input, LineIcon::none}) {
        line.leading_icon = icon;
        line.icon = icon == LineIcon::none ? LineIcon::none : LineIcon::icon_timing_clock;
        renderer.show(0, pane);
        for (unsigned i = 0; i < 200 && !renderer.ready(); ++i) { renderer.draw(); display.complete(); }
        assert(renderer.ready());
        auto check = [&](LineIcon expected, unsigned left) {
            const auto &bitmap = cntrl::ui::line_icons[unsigned(expected)];
            for (unsigned y = 0; y < 8; ++y) for (unsigned x = 0; x < 8; ++x)
                assert(display.pixels[(3 + y) * 24 + left + x] == (bitmap[y] & (0x80u >> x) ? 0 : 0xffff));
        };
        check(line.leading_icon, 2);
        check(line.icon, 12);
    }
}
static void ring_transition_preserves_hidden_columns_and_retries() {
    for (unsigned frames : {1u, 2u}) for (bool reverse : {false, true}) {
    Fonts fonts; RingDisplay display;
    uint16_t work[24 * 18] = {};
    cntrl::ui::Renderer renderer(display, fonts, work, 24 * 18);
    assert(renderer.prepare(frames, true)); renderer.finish(true);
    cntrl::Pane pane; pane.graphics.background = 0x1111; pane.graphics.pad = 0;
    pane.rectangles[0] = {4, 1, 3, 2, 0xf800};
    renderer.show(0, pane);
    for (unsigned i = 0; i < 200; ++i) { renderer.draw(i * 100); display.complete(); }
    assert(renderer.ready() && display.calls == 3);
    renderer.transition(reverse, 10, 0, false, false, false);
    pane.graphics.background = 0x2222; renderer.show(0, pane);
    display.reject_once = true;
    for (unsigned i = 0; i < 1000 && !display.reveals; ++i) {
        renderer.draw(i * 100); display.complete();
    }
    assert(!display.reject_once && display.reveals == 1 && display.calls == 4);
    for (unsigned y = 0; y < 18; ++y) for (unsigned x = 0; x < 24; ++x) {
        const unsigned heading_x = reverse ? 2 : 6;
        const bool heading = x >= heading_x && x < heading_x + 3 && y >= 1 && y < 3;
        const bool incoming = reverse ? x >= 22 : x < 2;
        assert(display.pixels[y * 24 + x] == (heading ? 0xf800 : incoming ? 0x2222 : 0x1111));
    }
    for (unsigned i = 1000; i < 3000; ++i) { renderer.draw(i * 100); display.complete(); }
    assert(renderer.ready()); assert(display.reveals == 12);
    for (unsigned y = 0; y < 18; ++y) for (unsigned x = 0; x < 24; ++x)
        assert(display.pixels[y * 24 + x] == (x >= 4 && x < 7 && y >= 1 && y < 3 ? 0xf800 : 0x2222));
    // Partial-height writes must retain the ring offset left by the transition.
    pane.rectangles[1] = {4, 7, 3, 2, 0xffff}; display.transferred = 0; display.calls = 0;
    renderer.show(0, pane);
    for (unsigned i = 0; i < 200; ++i) { renderer.draw(); display.complete(); }
    assert(renderer.ready() && display.transferred == 6 && display.calls == 1);
    for (unsigned y = 0; y < 18; ++y) for (unsigned x = 0; x < 24; ++x) {
        const auto expected = x >= 4 && x < 7 && y >= 7 && y < 9 ? 0xffff : 0x2222;
        assert(display.pixels[y * 24 + x] == (x >= 4 && x < 7 && y >= 1 && y < 3 ? 0xf800 : expected));
    }
    }
}
static void page_scroll_reveals_both_windows_and_finishes_on_the_new_page() {
    struct Panels : cntrl::ui::Display {
        RingDisplay panel[3];
        uint32_t now = 0, ready_at = 0;
        unsigned count() const override { return 3; }
        cntrl::ui::Viewport viewport(unsigned i) const override { return panel[i].viewport(0); }
        void poll() override {}
        bool ready() const override { return now >= ready_at; }
        bool failed() override { return false; }
        bool priority_due() const override { return false; }
        bool submit(unsigned i, unsigned x, unsigned y, unsigned width, unsigned height, const uint8_t *pixels) override {
            assert(ready());
            if (!panel[i].submit(0, x, y, width, height, pixels)) return false;
            panel[i].complete();
            ready_at = now + 512; // Two full columns at the MC6 Pro's 8 MHz SPI rate.
            return true;
        }
        bool ring_column(unsigned i, unsigned column, const uint8_t *pixels, unsigned height) override {
            return submit(i, column, 0, 1, height, pixels);
        }
        unsigned scroll_columns(unsigned i) const override { return panel[i].scroll_columns(0); }
        unsigned scroll_quantum(unsigned i) const override { return panel[i].scroll_quantum(0); }
        unsigned scroll_settle_us() const override { return 500; }
        unsigned band_width(unsigned i, unsigned column) const override { return panel[i].band_width(0, column); }
        void scroll(unsigned i, unsigned offset) override { panel[i].scroll(0, offset); }
    };
    for (unsigned frames : {1u, 2u}) {
        Panels display; Fonts fonts;
        uint16_t work[24 * 18] = {};
        cntrl::ui::Renderer renderer(display, fonts, work, 24 * 18);
        assert(renderer.prepare(frames, true)); renderer.finish(true);
        const unsigned steady_memory = cntrl::memory_used;
        const auto show = [&](unsigned i, uint16_t background) {
            cntrl::Pane pane; pane.graphics.pad = 0; pane.graphics.background = background;
            renderer.show(i, pane);
        };
        const auto draw = [&] { display.now += 100; renderer.draw(display.now); };
        for (unsigned i = 0; i < 3; ++i) show(i, uint16_t(0x1110 + i));
        for (unsigned i = 0; i < 1000 && !renderer.ready(); ++i) draw();
        assert(renderer.ready());
        const auto fixed = display.panel[0].pixels;
        const unsigned fixed_calls = display.panel[0].calls;
        for (bool reverse : {false, true}) {
            const auto prior = display.panel[1].reveals;
            constexpr unsigned duration_ms = 250;
            const uint32_t started = display.now;
            renderer.page_transition(reverse, duration_ms, 1, 2, started);
            for (unsigned i : {1u, 2u}) show(i, uint16_t((reverse ? 0x1110 : 0x2220) + i));
            for (unsigned i = 0; i < 2000 && display.panel[1].reveals == prior; ++i) draw();
            assert(display.panel[1].reveals == prior + 1 && display.panel[2].reveals == prior + 1);
            assert(display.now - started >= duration_ms * 1000 / 12);
            for (unsigned i : {1u, 2u}) {
                const auto &pixels = display.panel[i].pixels;
                const unsigned incoming = reverse ? 23 : 0, outgoing = reverse ? 0 : 23;
                assert(pixels[incoming] == (reverse ? 0x1110 : 0x2220) + i);
                assert(pixels[outgoing] == (reverse ? 0x2220 : 0x1110) + i);
            }
            for (unsigned i = 0; i < 3000 && display.panel[1].reveals != prior + 12; ++i) {
                draw();
                assert(display.panel[1].reveals == display.panel[2].reveals);
            }
            assert(display.now - started == duration_ms * 1000);
            const unsigned last_writes = display.panel[1].calls + display.panel[2].calls;
            for (unsigned i = 0; i < 100 && !renderer.ready(); ++i) draw();
            assert(renderer.ready() && display.panel[1].reveals == prior + 12);
            assert(last_writes == display.panel[1].calls + display.panel[2].calls);
            for (unsigned i : {1u, 2u}) for (auto pixel : display.panel[i].pixels)
                assert(pixel == (reverse ? 0x1110 : 0x2220) + i);
            assert(display.panel[0].pixels == fixed && display.panel[0].calls == fixed_calls);
            assert(cntrl::memory_used == steady_memory);
        }
    }
}
static void time_changes_the_center_and_right_windows_in_both_directions() {
    using Layout = cntrl::PageLayout;
    auto records = page_fixture(3, {Layout::browser, Layout::arpeggiator, Layout::time}, {{0}, {1, 2}});
    const Layout layout{records.data()};
    cntrl::PageAllocation allocation;
    assert(allocation.prepare(layout)); allocation.finish(true); allocation.configure(layout);
    uint32_t arpeggiator[3] = {};
    for (unsigned i = 0; i < 3; ++i) arpeggiator[i] = allocation.display_content(i);
    allocation.select(2);
    assert(allocation.region(1).first == 1 && allocation.region(1).count == 2);
    assert(allocation.display_content(0) == arpeggiator[0]);
    for (unsigned i : {1u, 2u}) assert(allocation.display_content(i) != arpeggiator[i]);
    allocation.select(1);
    for (unsigned i = 0; i < 3; ++i) assert(allocation.display_content(i) == arpeggiator[i]);
}
static void portable_font_bearings_and_character_advances() {
    std::vector<uint8_t> bytes(8 + 23 + 48 + 4);
    std::memcpy(bytes.data(), "CFN2", 4); cntrl::put32(bytes.data() + 4, 1);
    uint8_t *entry = bytes.data() + 8;
    entry[0] = 8; entry[1] = 2; entry[7] = 2; entry[11] = 2; entry[13] = 3; entry[14] = 2;
    cntrl::put32(entry + 15, 48); cntrl::put32(entry + 19, 4);
    uint8_t *data = entry + 23;
    for (unsigned i = 0; i < 2; ++i) {
        cntrl::put32(data + i * 16, 65 + i); data[i * 16 + 4] = 2; data[i * 16 + 6] = 2; data[i * 16 + 10] = 2;
        cntrl::put32(data + i * 16 + 12, i * 2);
        cntrl::put32(data + 32 + i * 8, 65 + i); data[32 + i * 8 + 4] = uint8_t(i); data[32 + i * 8 + 6] = 3;
        data[48 + i * 2] = 0x80; data[49 + i * 2] = 0xc0;
    }
    font_assets::Entry descriptor; std::memcpy(descriptor.bytes, entry, 23);
    assert(font_assets::valid_pixels(descriptor, data));
    cntrl::ui::EmbeddedFont embedded{16, bytes.data(), unsigned(bytes.size())};
    cntrl::ui::AssetFonts fonts(&embedded, 1);
    assert(fonts.supports(16, 8)); assert(!fonts.supports(16, 9));
    const auto bounds = fonts.bounds(16, 8, 0, "AB");
    assert(bounds.left == 0 && bounds.top == 0 && bounds.width == 6 && bounds.height == 2);
    cntrl::ui::Glyph glyph;
    assert(fonts.glyph(16, 8, 0, "AB", 1, glyph)); assert(glyph.x == 3 && glyph.y == 0 && glyph.width == 2);
    assert(!fonts.glyph(16, 8, 0, "AB", 2, glyph)); assert(cntrl::memory_used == 0);
    cntrl::MemoryBuffer staged; assert(staged.resize(52)); std::memcpy(staged.data, data, 52);
    assert(font_assets::cache.begin(1)); assert(font_assets::cache.add(11, descriptor, std::move(staged))); font_assets::cache.finish(true);
    assert(fonts.glyph(255, 8, 11, "AB", 0, glyph)); assert(glyph.y == -2);
    const auto asset_bounds = fonts.bounds(255, 8, 11, "AB");
    assert(asset_bounds.left == 0 && asset_bounds.top == -2 && asset_bounds.width == 6 && asset_bounds.height == 2);
    const auto *active = font_assets::cache.get(11, 8);
    const unsigned budget = cntrl::memory_budget, used = cntrl::memory_used;
    cntrl::memory_budget = used;
    assert(!font_assets::cache.begin(1));
    assert(font_assets::cache.get(11, 8) == active && cntrl::memory_used == used);
    cntrl::memory_budget = budget;
    assert(font_assets::cache.begin(1) && font_assets::cache.reuse(11, 8));
    font_assets::cache.finish(false);
    assert(font_assets::cache.get(11, 8) == active && cntrl::memory_used == used);
    assert(font_assets::cache.begin(33));
    for (unsigned i = 0; i < 33; ++i) {
        cntrl::MemoryBuffer pixels; assert(pixels.resize(52)); std::memcpy(pixels.data, data, 52);
        assert(font_assets::cache.add(100 + i, descriptor, std::move(pixels)));
    }
    assert(!font_assets::cache.fits()); font_assets::cache.finish(true);
    assert(font_assets::cache.get(132, 8) && !font_assets::cache.get(11, 8));
    assert(font_assets::cache.begin(0)); font_assets::cache.finish(true); assert(cntrl::memory_used == 0);
}
static void font_bounds_preserve_bearings_spaces_and_shaped_offsets() {
    std::vector<uint8_t> bytes(8 + 23 + 88 + 6);
    std::memcpy(bytes.data(), "CFN2", 4); cntrl::put32(bytes.data() + 4, 1);
    uint8_t *entry = bytes.data() + 8, *data = entry + 23;
    entry[0] = 8; entry[1] = 2; entry[7] = 3; entry[9] = 1; entry[11] = 3; entry[13] = 8; entry[14] = 4;
    cntrl::put32(entry + 15, 88); cntrl::put32(entry + 19, 6);
    for (unsigned i = 0; i < 3; ++i) {
        const unsigned code = i ? 64 + i : 32;
        cntrl::put32(data + i * 16, code);
        cntrl::put32(data + 48 + i * 8, code);
        data[48 + i * 8 + 4] = uint8_t(i);
        data[48 + i * 8 + 6] = uint8_t(i == 2 ? 5 : i + 2);
    }
    data[20] = data[22] = 2; data[24] = data[25] = 0xff; data[26] = 5;
    data[36] = 3; data[38] = 4; data[40] = 1; data[42] = 1; cntrl::put32(data + 44, 2);
    data[72] = 2; data[74] = 0xfe; data[75] = 0xff; data[76] = 9; data[78] = 1;
    data[80] = 0xc3; data[81] = 0xa9; data[82] = 2;
    data[84] = 0xfd; data[85] = 0xff; data[86] = 0xfe; data[87] = 0xff;
    font_assets::Entry descriptor; std::memcpy(descriptor.bytes, entry, 23);
    assert(font_assets::valid_pixels(descriptor, data));
    const cntrl::ui::EmbeddedFont embedded{16, bytes.data(), unsigned(bytes.size())};
    const cntrl::ui::AssetFonts fonts(&embedded, 1);
    const auto check = [&](const char *text, int left, int top, int width, int height) {
        const auto b = fonts.bounds(16, 8, 0, text);
        assert(b.left == left && b.top == top && b.width == width && b.height == height);
    };
    check("AB ", -1, -1, 11, 8);
    check(" BA", 0, -1, 10, 8);
    check("", 0, 0, 0, 0); check("   ", 0, 0, 6, 0);
    check("AB?", -1, -1, 0, 8);
    check("\xc3\xa9", -2, 1, 9, 4);
    std::string long_text;
    for (unsigned i = 0; i < 100; ++i) long_text += "AB";
    check(long_text.c_str(), -1, -1, 801, 8);
}
struct MixedDisplay final : cntrl::ui::Display {
    unsigned calls = 0;
    const cntrl::ui::Viewport views[5] = {{9, 13, 2, 0}, {17, 7, 0, 0}, {21, 11, 3, 0}, {7, 19, 0, 0}, {15, 5, 0, 0}};
    std::vector<uint16_t> pixels[5];
    MixedDisplay() { for (unsigned i = 0; i < 5; ++i) pixels[i].resize(views[i].width * views[i].height); }
    unsigned count() const override { return 5; }
    cntrl::ui::Viewport viewport(unsigned i) const override { return views[i]; }
    void poll() override {}
    bool ready() const override { return true; }
    bool failed() override { return false; }
    bool priority_due() const override { return false; }
    bool submit(unsigned screen, unsigned x, unsigned y, unsigned width, unsigned height, const uint8_t *data) override {
        assert(screen < 5 && x + width <= views[screen].width && y + height <= views[screen].height);
        ++calls;
        for (unsigned col = 0; col < width; ++col) for (unsigned row = 0; row < height; ++row) {
            const unsigned i = 2 * (col * height + row);
            pixels[screen][(y + row) * views[screen].width + x + col] = uint16_t(data[i]) << 8 | data[i + 1];
        }
        return true;
    }
};
static void moving_shapes_repaint_only_their_damage_and_restore_overlaps() {
    for (unsigned frames : {0u, 1u, 2u}) {
        Fonts fonts; Display display;
        uint16_t work[24 * 18] = {};
        cntrl::ui::Renderer renderer(display, fonts, work, 24 * 18);
        assert(renderer.prepare(frames, true)); renderer.finish(true);
        auto drain = [](cntrl::ui::Renderer &r, Display &d) {
            for (unsigned i = 0; i < 1000 && !r.ready(); ++i) { r.draw(); d.complete(); }
            assert(r.ready());
        };
        cntrl::Pane pane; pane.graphics.background = 0; pane.graphics.pad = 0;
        pane.rectangles[0] = {10, 0, 1, 18, 0x4444, true};
        pane.rectangles[1] = {8, 7, 4, 4, 0xffff};
        pane.lines[0].graphics = pane.graphics; pane.lines[0].graphics.foreground = 0x1234;
        pane.lines[0].x = 8; pane.lines[0].y = 8; std::strcpy(pane.lines[0].text, "ABC");
        renderer.show(0, pane); drain(renderer, display);
        for (int x : {12, 4, -2, 22, 8}) {
            display.transferred = 0;
            pane.rectangles[1].x = int16_t(x); renderer.show(0, pane); drain(renderer, display);
            if (x == 12) assert(display.transferred <= 8 * 4);
            Display reference; uint16_t full[24 * 18] = {};
            cntrl::ui::Renderer repaint(reference, fonts, full, 24 * 18);
            repaint.show(0, pane); drain(repaint, reference);
            assert(display.pixels == reference.pixels);
        }
        // Coalesce updates while an earlier transfer is borrowed, including rejection.
        pane.rectangles[1].x = 12; renderer.show(0, pane);
        for (unsigned i = 0; i < 100 && !display.pending; ++i) renderer.draw();
        assert(display.pending);
        pane.rectangles[1].x = 2; renderer.show(0, pane);
        pane.rectangles[1].x = 18; renderer.show(0, pane);
        display.complete(); display.accept = false;
        for (unsigned i = 0; i < 100; ++i) renderer.draw();
        display.accept = true; drain(renderer, display);
        pane.rectangles[1].width = 0; renderer.show(0, pane); drain(renderer, display);
        // Text outside the damage is not rasterized again.
        const unsigned glyphs = fonts.glyph_calls;
        pane.rectangles[1] = {2, 14, 3, 2, 0xffff};
        renderer.show(0, pane); drain(renderer, display);
        assert(fonts.glyph_calls == glyphs);
        pane.rectangles[1].width = 0; renderer.show(0, pane); drain(renderer, display);
        // Other primitives share damage tracking; removing them restores the court.
        pane.circles[0] = {10, 9, 4, 1, 0x07e0, 0xf800};
        pane.toggle = {8, 7, true, true, false};
        renderer.show(0, pane); drain(renderer, display);
        pane.circles[0].diameter = 0; pane.toggle.visible = false;
        renderer.show(0, pane); drain(renderer, display);
        Display reference; uint16_t full[24 * 18] = {};
        cntrl::ui::Renderer repaint(reference, fonts, full, 24 * 18);
        repaint.show(0, pane); drain(repaint, reference);
        assert(display.pixels == reference.pixels);
    }
}
static void setups_page_shows_its_physical_confirm_label() {
    Fonts fonts; cntrl::ui::Pages pages(fonts, {160, 128, 0, 0});
    constexpr cntrl::ui::ControlBinding bindings[] = {{0,"Previous"},{1,"Next"},{2,"Confirm"}};
    pages.controls({0,1,2,0,1,2,2,0,2,bindings,3});
    cntrl::PageSettings settings;
    settings.words[cntrl::PageSettings::title_height] = 12;
    settings.words[cntrl::PageSettings::title_font] = 16;
    settings.words[cntrl::PageSettings::status_font] = 16;
    pages.configure(settings);
    auto layout = page_fixture(3, {cntrl::PageLayout::browser, cntrl::PageLayout::setups}, {{0},{1}});
    cntrl::PageAllocation allocation;
    assert(allocation.prepare({layout.data()})); allocation.finish(true); allocation.configure({layout.data()});
    assert(allocation.region(1).first == 2 && allocation.region(1).count == 1);
    pages.layout({layout.data()}); pages.select(1);
    const auto pane = pages.view(0, {});
    assert(!std::strcmp(pane.lines[0].text, "Setups"));
    assert(!std::strcmp(pane.lines[1].text, "Confirm OK"));
}
static void pong_motion_only_changes_intersecting_displays() {
    Fonts fonts; cntrl::ui::Pages pages(fonts, {160, 128, 0, 0});
    cntrl::PageSettings settings;
    constexpr uint16_t utility_background = 0xff90;
    settings.words[cntrl::PageSettings::background] = utility_background;
    pages.configure(settings);
    uint8_t layout[12 + 3 * 32 + 37] = {'C', 'P', 'A', 'G', 1, 3, 2, 0};
    layout[12 + 3 * 32 + 32] = unsigned(cntrl::ui::Pages::Page::pong);
    pages.layout(cntrl::PageLayout{layout});
    cntrl::Pane before[3];
    for (unsigned i = 0; i < 3; ++i) before[i] = pages.view(0, {}, {}, {}, i, 3);
    pages.pong.x += 5;
    for (unsigned i = 0; i < 3; ++i) {
        const auto after = pages.view(0, {}, {}, {}, i, 3);
        assert(after.graphics.background == 0);
        const auto &a = before[i].rectangles[3], &b = after.rectangles[3];
        assert((a.x != b.x || a.y != b.y || a.width != b.width || a.height != b.height) == (i == 1));
    }
}
static void panic_keeps_its_caption_visible_and_shows_the_current_phase_when_pressed() {
    Fonts fonts; cntrl::ui::Pages pages(fonts, {160, 128, 0, 0});
    cntrl::PageSettings settings;
    settings.words[cntrl::PageSettings::background] = 0xff90;
    settings.words[cntrl::PageSettings::padding] = 2;
    settings.words[cntrl::PageSettings::annulus] = 5;
    settings.words[cntrl::PageSettings::ring_color] = 0;
    pages.configure(settings);
    auto layout = page_fixture(1, {unsigned(cntrl::ui::Pages::Page::panic)}, {{0}});
    pages.layout({layout.data()});
    const auto idle = pages.view(0, {});
    assert(idle.heading_band && idle.graphics.background == 0xff90);
    assert(!std::strcmp(idle.lines[0].text, "Panic"));
    for (unsigned i = 1; i < cntrl::max_lines; ++i) assert(!idle.lines[i].text[0]);
    const auto &button = idle.circles[0];
    assert(button.diameter == 25 && button.annulus == 5);
    assert(button.x == 140 && button.y == 108 && button.color == 0x6000 && !button.ring_color);
    for (auto phase : {cntrl::Panic::Status::all_off, cntrl::Panic::Status::notes_off}) {
        const auto pressed = pages.view(1, {}, {}, phase);
        assert(pressed.heading_band && !std::strcmp(pressed.lines[0].text, "Panic"));
        assert(!std::strcmp(pressed.lines[1].text, phase == cntrl::Panic::Status::all_off ? "All off" : "Notes off"));
        assert(pressed.graphics.foreground == 0xf800 && pressed.circles[0].color == 0xf800);
        assert(pressed.lines[1].graphics.foreground == 0x07e0 && pressed.lines[1].graphics.size == 24);
        const auto bounds = fonts.bounds(pressed.lines[1].graphics.font, pressed.lines[1].graphics.size, 0, pressed.lines[1].text);
        assert(pressed.lines[1].x + bounds.left + bounds.width / 2 == 80);
        assert(pressed.lines[1].y + bounds.top + bounds.height / 2 == 64);
        for (unsigned i = 2; i < cntrl::max_lines; ++i) assert(!pressed.lines[i].text[0]);
    }
    const auto released = pages.view(2, {}, {}, cntrl::Panic::Status::ready);
    assert(released.heading_band && !std::strcmp(released.lines[0].text, "Panic"));
    for (unsigned i = 1; i < cntrl::max_lines; ++i) assert(!released.lines[i].text[0]);
    assert(released.circles[0].color == button.color && released.circles[0].diameter == 25);
}
static void utility_titles_use_the_status_title_font() {
    using Page = cntrl::ui::Pages::Page;
    using R = cntrl::PageSettings;
    Fonts fonts; cntrl::ui::Pages pages(fonts, {160, 128, 0, 0});
    R settings;
    settings.words[R::title_height] = 18;
    settings.words[R::title_font] = 8;
    settings.words[R::status_font] = 19;
    pages.configure(settings);
    auto layout = page_fixture(3, {unsigned(Page::status)}, {{0}});
    pages.layout({layout.data()});
    auto view = pages.save_view();
    const auto status = pages.view(0, {}).lines[0];
    assert(!std::strcmp(status.text, "Status") && status.graphics.font == 8);
    const auto check_title = [&](Page page, unsigned display = 0, unsigned count = 1) {
        view.page = page; pages.restore_view(view);
        const auto title = pages.view(0, {}, {}, cntrl::Panic::Status::ready, display, count).lines[0];
        assert(title.text[0] && title.graphics.font == status.graphics.font);
    };
    for (auto page : {Page::contact, Page::cable, Page::panic, Page::arpeggiator, Page::midi_monitor,
                      Page::setups, Page::songs, Page::switches, Page::settings})
        check_title(page);
    check_title(Page::time, 0, 2);
    check_title(Page::time, 1, 2);
    check_title(Page::pong, 1, 3);
    assert(pages.view(0, {}, {}, cntrl::Panic::Status::ready, 0, 3).lines[0].graphics.font == 19);
    view.page = Page::memon; pages.restore_view(view);
    cntrl::ui::Memon game;
    cntrl::ui::MemonArtwork artwork;
    const auto memon = pages.memon_view(game, artwork, 0, 2, 0);
    assert(memon.bitmap.source && !std::strcmp(memon.lines[0].text, "High Score"));
    assert(!std::strcmp(memon.lines[1].text, "----"));
    assert(!memon.lines[2].text[0] && memon.lines[1].graphics.foreground == 0xffe0);
    assert(!std::strcmp(memon.lines[3].text, "Memon") && memon.lines[3].graphics.font == 21);
    assert(memon.lines[3].graphics.size == 24);
    const auto scores = pages.memon_view(game, artwork, 0, 0, 0);
    assert(scores.bitmap.source && !std::strcmp(scores.lines[0].text, "0000"));
    assert(!std::strcmp(scores.lines[1].text, "0000/0000") && !scores.lines[2].text[0]);
    assert(scores.lines[0].graphics.font == 12 && scores.lines[0].graphics.size == 32);
    assert(scores.lines[1].graphics.font == 12 && scores.lines[1].graphics.size == 24);
    assert(memon.lines[1].graphics.size == scores.lines[0].graphics.size);
    assert(memon.bitmap.offset == scores.bitmap.offset + 2 * 160 * 128 * 2);
}
static void cable_test_preserves_its_labels_font_and_indicators() {
    Fonts fonts; cntrl::ui::Pages pages(fonts, {160, 128, 0, 0});
    cntrl::PageSettings settings;
    settings.words[cntrl::PageSettings::status_font] = 19;
    settings.words[cntrl::PageSettings::title_font] = 19;
    pages.configure(settings);
    auto layout = page_fixture(1, {unsigned(cntrl::ui::Pages::Page::cable)}, {{0}});
    pages.layout({layout.data()});
    const cntrl::midi::OutputConnection connections[] = {{"din","DIN",0,cntrl::midi::OutputTransport::physical},{"trs","TRS",1,cntrl::midi::OutputTransport::physical}};
    const uint8_t sending[] = {1,1}; const int inputs[] = {1,-1};
    const auto pane = pages.view(0, {}, {true,sending,inputs,2,2,connections});
    assert(!std::strcmp(pane.lines[0].text,"MIDI Cable Test"));
    for (unsigned i = 1; i < 5; ++i) assert(pane.lines[i].graphics.font == 16);
    assert(pane.circles[0].x == 78 && pane.circles[0].diameter == 12);
    assert(pane.circles[0].color == 0x001f && pane.circles[1].color == 0x07e0);
    assert(pane.circles[2].x == 130 && pane.circles[2].color == 0x07e0);
    assert(pane.circles[3].color == 0x8410 && pane.toggle.enabled);
}
static void updating_one_display_does_not_starve_the_others() {
    for (unsigned frames : {0u, 1u, 2u}) {
        Fonts fonts; MixedDisplay display;
        uint16_t work[231] = {};
        cntrl::ui::Renderer renderer(display, fonts, work, 231);
        assert(renderer.prepare(frames, true)); renderer.finish(true);
        for (unsigned screen = 0; screen < display.count(); ++screen) {
            cntrl::Pane pane; pane.graphics.background = uint16_t(screen + 1);
            renderer.show(screen, pane);
        }
        for (unsigned i = 0; i < 2000; ++i) {
            cntrl::Pane pane; pane.graphics.background = uint16_t(10 + i % 2);
            renderer.show(0, pane);
            renderer.draw(i * 1000);
        }
        for (unsigned screen = 1; screen < display.count(); ++screen)
            for (auto pixel : display.pixels[screen]) assert(pixel == screen + 1);
    }
}
static void distinct_geometries_and_reserved_displays() {
    for (unsigned frames : {0u, 1u, 2u}) {
    Fonts fonts; MixedDisplay display;
    uint16_t work[231] = {};
    cntrl::ui::Renderer renderer(display, fonts, work, 231);
    assert(renderer.prepare(frames, true)); renderer.finish(true);
    for (unsigned i = 0; i < 5; ++i) { cntrl::Pane pane; pane.graphics.background = uint16_t(i + 1); renderer.show(i, pane); }
    for (unsigned i = 0; i < 1000; ++i) renderer.draw(i * 1000);
    assert(renderer.ready());
    for (unsigned screen = 0; screen < 5; ++screen) for (auto pixel : display.pixels[screen]) assert(pixel == screen + 1);
    renderer.transition(false, 10, -1, 2, true, false);
    for (unsigned i = 0; i < 3; ++i) { cntrl::Pane pane; pane.graphics.background = uint16_t(i + 11); renderer.show(i, pane); }
    for (unsigned i = 0; i < 3000; ++i) renderer.draw(i * 1000);
    assert(renderer.ready());
    for (unsigned screen = 0; screen < 5; ++screen) for (auto pixel : display.pixels[screen]) assert(pixel == screen + (screen < 3 ? 11 : 1));
    // A panoramic region transition in the middle cannot sample or move its neighbours.
    renderer.transition(false,10,1,0,false,true,2);
    for (unsigned screen = 1; screen < 3; ++screen) {
        cntrl::Pane pane; pane.graphics.background = uint16_t(screen + 21); renderer.show(screen,pane);
    }
    for (unsigned i = 0; i < 3000; ++i) {
        renderer.draw(i * 1000);
        for (unsigned screen : {0u,3u,4u}) for (auto pixel : display.pixels[screen]) assert(pixel == screen + (screen < 3 ? 11 : 1));
    }
    assert(renderer.ready());
    for (unsigned screen = 1; screen < 3; ++screen) for (auto pixel : display.pixels[screen]) assert(pixel == screen + 21);
    renderer.target_brightness(0,3);
    for (unsigned i = 0; i < 3000; ++i) renderer.draw(i * 1000);
    for (auto pixel : display.pixels[3]) assert(pixel == 0);
    for (auto pixel : display.pixels[0]) assert(pixel == 11);
    renderer.target_brightness(128,0);
    for (unsigned i = 0; i < 3000; ++i) renderer.draw(i * 1000);
    for (auto pixel : display.pixels[3]) assert(pixel == 4);
    }
}
static void animations_can_be_disabled_without_disabling_brightness() {
    for (unsigned frames : {0u, 1u, 2u}) {
        Fonts fonts; RingDisplay display; uint16_t work[24 * 18] = {};
        cntrl::ui::Renderer renderer(display, fonts, work, 24 * 18);
        assert(renderer.prepare(frames, false)); renderer.finish(true);
        cntrl::Pane pane; pane.graphics.pad = 0; pane.graphics.background = 0xffff;
        renderer.show(0, pane);
        for (unsigned i = 0; i < 200; ++i) { renderer.draw(i * 1000); display.complete(); }
        assert(renderer.ready()); renderer.transition(false, 10);
        pane.graphics.background = 0x07e0; renderer.show(0, pane);
        for (unsigned i = 0; i < 200; ++i) { renderer.draw(i * 1000); display.complete(); }
        assert(renderer.ready() && display.reveals == 0);
        for (auto pixel : display.pixels) assert(pixel == 0x07e0);
        renderer.target_brightness(0);
        for (unsigned i = 0; i < 200; ++i) { renderer.draw(i * 1000); display.complete(); }
        for (auto pixel : display.pixels) assert(pixel == 0);
        renderer.target_brightness(128);
        for (unsigned i = 0; i < 200; ++i) { renderer.draw(i * 1000); display.complete(); }
        for (auto pixel : display.pixels) assert(pixel == 0x07e0);
    }
}
static std::vector<std::vector<uint16_t>> panoramic_first_frame(unsigned frames, bool reverse) {
    Fonts fonts; MixedDisplay display; uint16_t work[231] = {};
    cntrl::ui::Renderer renderer(display, fonts, work, 231);
    assert(renderer.prepare(frames, true)); renderer.finish(true);
    for (unsigned i = 0; i < 5; ++i) {
        cntrl::Pane pane; pane.graphics.pad = 0; pane.graphics.background = uint16_t(0x1110 + i);
        renderer.show(i, pane);
    }
    for (unsigned i = 0; i < 1000; ++i) renderer.draw(i * 1000);
    assert(renderer.ready()); renderer.transition(reverse, 10, 1, 0, false, true, 2);
    for (unsigned i = 1; i < 3; ++i) {
        cntrl::Pane pane; pane.graphics.pad = 0; pane.graphics.background = uint16_t(0x2220 + i);
        pane.circles[0] = {4, 4, 4, 0, 0xffff, 0}; renderer.show(i, pane);
    }
    const unsigned before = display.calls;
    for (unsigned i = 0; i < 2000 && display.calls < before + 6; ++i) renderer.draw(i * 1000);
    assert(display.calls == before + 6);
    const std::vector<std::vector<uint16_t>> first(display.pixels, display.pixels + 5);
    for (unsigned i = 2000; i < 5000; ++i) renderer.draw(i * 1000);
    assert(renderer.ready());
    for (unsigned i : {0u, 3u, 4u}) for (auto pixel : display.pixels[i]) assert(pixel == 0x1110 + i);
    assert(display.pixels[1].back() == 0x2221 && display.pixels[2].back() == 0x2222);
    return first;
}
static std::vector<uint16_t> software_transition_first_frame(unsigned frames, bool vertical, bool reverse) {
    Fonts fonts; Display display; uint16_t work[24 * 18] = {};
    cntrl::ui::Renderer renderer(display, fonts, work, 24 * 18);
    assert(renderer.prepare(frames, true)); renderer.finish(true);
    cntrl::Pane pane; pane.graphics.pad = 0; pane.graphics.background = 0x1111;
    renderer.show(0, pane);
    for (unsigned i = 0; i < 200; ++i) { renderer.draw(i * 1000); display.complete(); }
    assert(renderer.ready()); renderer.transition(reverse, 10, 0, 0, vertical, false);
    pane.graphics.background = 0x2222; pane.circles[0] = {12, 9, 6, 2, 0x07e0, 0xf800};
    pane.lines[0].graphics = pane.graphics; pane.lines[0].graphics.foreground = 0xffff;
    pane.lines[0].x = 2; pane.lines[0].y = 3; std::strcpy(pane.lines[0].text, "AB");
    renderer.show(0, pane);
    const unsigned before = display.calls;
    for (unsigned i = 0; i < 1000 && display.calls < before + 3; ++i) {
        display.accept = i != 35;
        renderer.draw(i * 1000); display.complete();
    }
    assert(display.calls == before + 3);
    const auto first = display.pixels;
    // Both old and incoming pixels must be visible, not just the final redraw.
    assert(std::find(first.begin(), first.end(), 0x1111) != first.end());
    assert(std::find(first.begin(), first.end(), 0x2222) != first.end());
    for (unsigned i = 1000; i < 4000; ++i) { renderer.draw(i * 1000); display.complete(); }
    assert(renderer.ready());
    assert(display.pixels[9 * 24 + 12] == 0x07e0);
    assert(display.pixels[3 * 24 + 2] == 0xffff);
    return first;
}
static void one_frame_scrolls_match_two_frame_pixels_in_both_axes_and_directions() {
    for (bool vertical : {false, true}) for (bool reverse : {false, true})
        assert(software_transition_first_frame(1, vertical, reverse) == software_transition_first_frame(2, vertical, reverse));
    for (bool reverse : {false, true}) assert(panoramic_first_frame(1, reverse) == panoramic_first_frame(2, reverse));
}
static void frame_preparation_failure_and_rollback_preserve_active_storage() {
    const unsigned initial = cntrl::memory_used;
    Fonts fonts; Display display; uint16_t work[24 * 18] = {};
    cntrl::ui::Renderer renderer(display, fonts, work, 24 * 18);
    assert(renderer.prepare(2, true)); renderer.finish(true);
    const unsigned two = cntrl::memory_used;
    cntrl::memory_fail_after = 0;
    // The one-frame transition descriptions must be admitted before releasing
    // either active frame. A failed change keeps the existing mode intact.
    assert(!renderer.prepare(1, true));
    cntrl::memory_fail_after = -1;
    assert(cntrl::memory_used == two);
    assert(renderer.prepare(0, false)); renderer.finish(false);
    assert(cntrl::memory_used == two);
    cntrl::Pane pane; pane.graphics.pad = 0; pane.graphics.background = 0x1234;
    renderer.show(0, pane);
    for (unsigned i = 0; i < 200; ++i) { renderer.draw(i * 1000); display.complete(); }
    assert(renderer.ready());
    for (auto pixel : display.pixels) assert(pixel == 0x1234);
    assert(renderer.prepare(1, true)); renderer.finish(true);
    const unsigned one = cntrl::memory_used;
    assert(one == initial + cntrl::memory_charge(24 * 18 * 2) + cntrl::memory_charge(sizeof(cntrl::Pane)));
    assert(renderer.prepare(1, false)); renderer.finish(true);
    assert(cntrl::memory_used == initial + cntrl::memory_charge(24 * 18 * 2));
    assert(renderer.prepare(0, true)); renderer.finish(true);
    assert(cntrl::memory_used == initial);
}
static void circles_clip_before_iterating_and_do_not_overflow() {
    Fonts fonts; uint16_t pixels[24 * 18] = {};
    cntrl::ui::Raster raster(fonts, pixels); cntrl::ScreenGraphics graphics; graphics.pad = 0; graphics.background = 0;
    raster.configure({24, 18, 0, 0}, graphics);
    raster.circle({0, 0, 65535, 0, 0xffff, 0});
    for (auto pixel : pixels) assert(pixel == 0xffff);
    raster.circle({65535, 65535, 65535, 65535, 0x1234, 0x1234});
    // This viewport lies entirely within the very large outer annulus.
    for (auto pixel : pixels) assert(pixel == 0x1234);
}
static void display_corners_smooth_the_curve_and_focus_outline() {
    struct RoundedDisplay : Display {
        cntrl::ui::Viewport viewport(unsigned) const override { return {24, 18, 0, 8}; }
    } display;
    Fonts fonts;
    uint16_t work[24 * 18] = {};
    cntrl::ui::Renderer renderer(display, fonts, work, 24 * 18);
    cntrl::Pane pane;
    pane.graphics.background = 0xffff;
    pane.graphics.foreground = 0xf800;
    auto draw = [&] {
        renderer.show(0, pane);
        for (unsigned i = 0; i < 200; ++i) { renderer.draw(i); display.complete(); }
        assert(renderer.ready());
    };
    draw();
    assert(display.pixels[0] == 0 && display.pixels[8] == 0xffff);
    for (unsigned row : {1u, 16u}) for (unsigned col : {3u, 20u})
        assert(display.pixels[row * 24 + col] == 0xbdf7);
    pane.focused = true;
    draw();
    assert(display.pixels[0] == 0 && display.pixels[8] == 0xf800);
    assert(display.pixels[24 + 3] == 0xb800);
    assert(display.pixels[8 * 24 + 8] == 0xffff);
}
static void minimum_viewports_follow_declared_surfaces() {
    struct Geometry : cntrl::ui::Display {
        unsigned count() const override { return 3; }
        cntrl::ui::Viewport viewport(unsigned i) const override {
            constexpr cntrl::ui::Viewport views[] = {{320, 120}, {80, 240}, {160, 160}}; return views[i];
        }
        void poll() override {}
        bool ready() const override { return true; }
        bool failed() override { return false; }
        bool priority_due() const override { return false; }
        bool submit(unsigned, unsigned, unsigned, unsigned, unsigned, const uint8_t *) override { return true; }
    } display;
    assert(cntrl::ui::minimum_display_width(display) == 80);
    assert(cntrl::ui::minimum_display_height(display) == 120);
}
static void automatic_text_survives_background_and_stipple_passes() {
    for (bool bands : {false, true}) for (bool stippled : {false, true}) {
        Fonts fonts; Display display;
        uint16_t work[24 * 18] = {};
        cntrl::ui::Renderer renderer(display, fonts, work, 24 * 18);
        assert(renderer.prepare(2, true)); renderer.finish(true);
        cntrl::Pane pane; pane.graphics.background = 0x1234; pane.graphics.pad = 0;
        pane.three_bands = bands; pane.heading_band = true;
        auto &line = pane.lines[0]; line.graphics = pane.graphics;
        line.graphics.background = 0; line.graphics.foreground = 0xffff;
        line.graphics.line_height = 2; line.graphics.top = 0;
        line.stippled = stippled; std::strcpy(line.text, "AB");
        renderer.show(0, pane);
        for (unsigned i = 0; i < 200; ++i) { renderer.draw(i * 1000); display.complete(); }
        assert(renderer.ready());
        assert(std::count(display.pixels.begin(), display.pixels.end(), 0xffff) == (stippled ? 2 : 4));
    }
}
static void title_text_is_drawn_over_its_indicator() {
    Fonts fonts; Display display;
    uint16_t work[24 * 18] = {};
    cntrl::ui::Renderer renderer(display, fonts, work, 24 * 18);
    assert(renderer.prepare(2, true)); renderer.finish(true);
    cntrl::Pane pane; pane.graphics.pad = 0; pane.three_bands = pane.heading_band = true;
    auto &line = pane.lines[0]; line.graphics = pane.graphics;
    line.graphics.background = 0; line.graphics.foreground = 0xffff;
    line.graphics.line_height = 2; line.graphics.top = 0;
    std::strcpy(line.text, "AB"); pane.circles[0] = {5, 3, 6, 0, 0x07e0, 0};
    renderer.show(0, pane);
    for (unsigned i = 0; i < 200; ++i) { renderer.draw(i * 1000); display.complete(); }
    assert(renderer.ready());
    assert(display.pixels[2 * 24 + 4] == 0xffff && display.pixels[2 * 24 + 6] == 0xffff);
    assert(display.pixels[2 * 24 + 5] == 0x07e0);
}
void messages_restore_the_latest_page_after_replacement_and_expiry() {
    for (unsigned frames : {0u, 1u, 2u}) {
    Fonts fonts; Display display;
    uint16_t work[24 * 18] = {};
    cntrl::ui::Renderer renderer(display, fonts, work, 24 * 18);
    assert(renderer.prepare(frames, true)); renderer.finish(true);
    cntrl::Pane pane; pane.graphics.pad = 0; pane.graphics.background = 0x1234;
    renderer.show(0, pane);
    cntrl::TextMessages messages;
    assert(messages.publish(cntrl::TextMessages::Kind::cue, "Go", 2, 0));
    renderer.message(messages, 0);
    for (unsigned i = 0; i < 500; ++i) { renderer.draw(); display.complete(); }
    assert(display.pixels[8 * 24 + 8] != 0x1234);
    pane.graphics.background = 0x5678; renderer.show(0, pane);
    assert(messages.publish(cntrl::TextMessages::Kind::warning, "Wait", 4, 4999));
    renderer.message(messages, 5000);
    for (unsigned i = 0; i < 500; ++i) { renderer.draw(); display.complete(); }
    assert(display.pixels[8 * 24 + 8] != 0x5678);
    renderer.message(messages, 9999);
    for (unsigned i = 0; i < 500; ++i) { renderer.draw(); display.complete(); }
    assert(std::all_of(display.pixels.begin(), display.pixels.end(), [](uint16_t p) { return p == 0x5678; }));
    }
}

void test_time_sources_and_clock_output() {
    using R = cntrl::PageSettings;
    cntrl::PageSettings settings;
    settings.words[R::clock_timeout] = 250; settings.words[R::clocks_per_quarter] = 24; settings.words[R::clock_beats] = 1;
    settings.words[R::tap_intervals] = 4; settings.words[R::minimum_taps] = 2; settings.words[R::minimum_interval] = 100; settings.words[R::reset_gap] = 3000;
    settings.words[R::digits] = 3; settings.words[R::decimals] = 2; settings.words[R::title_height] = 12;
    settings.words[R::diameter] = 40; settings.words[R::annulus] = 5; settings.words[R::padding] = 4;
    settings.words[R::status_font] = 17; settings.words[R::tempo_font] = 8; settings.words[R::clock_outputs] = 1;
    Fonts fonts; cntrl::ui::Pages pages(fonts,{160,128,0,0}); pages.outputs(test_midi_outputs); pages.configure(settings);
    const cntrl::ui::ControlBinding bindings[] = {{0,"Send"}, {1,"Source"}};
    cntrl::ui::Controls controls; controls.next = 0; controls.next_section = 1; controls.bindings = bindings; controls.count = 2;
    pages.controls(controls);
    auto layout = page_fixture(2,{unsigned(cntrl::ui::Pages::Page::time)},{{0}}); pages.layout({layout.data()});
    auto left = pages.view(0, {}, {}, cntrl::Panic::Status::ready,0,2);
    assert(!std::strcmp(left.lines[0].text,"Time"));
    assert(left.toggle.visible && !left.toggle.enabled && left.toggle.x == 67 && left.rectangles[0].color == 0x07e0);
    assert(!std::strcmp(left.lines[1].text,"Send toggles") && !std::strcmp(left.lines[5].text,"Source cycles"));
    assert(left.lines[1].graphics.size == 14 && left.lines[5].graphics.size == 14);
    assert(left.lines[1].y > left.lines[4].y && left.lines[5].y == left.lines[1].y);
    assert(left.lines[1].x == 4 && left.lines[5].x + 2 * std::strlen(left.lines[5].text) == 156);
    assert(left.toggle.y > left.lines[5].y + 2 && left.toggle.y + 14 <= 128);
    const char *names[] = {"Tap:", "DIN:", "TRS:"};
    for (unsigned i = 0; i < 3; ++i) {
        const auto &name = left.lines[2 + i], &tempo = left.lines[6 + i];
        assert(!std::strcmp(name.text,names[i]) && !std::strcmp(tempo.text,"---.--"));
        assert(name.x == left.lines[2].x && tempo.x == left.lines[6].x && name.x < tempo.x);
        assert(!name.centered && !tempo.centered && name.y == tempo.y);
        assert(name.graphics.size == left.lines[2].graphics.size && tempo.graphics.size == name.graphics.size);
    }
    const auto &selected = left.lines[2];
    const auto bounds = fonts.bounds(selected.graphics.font, selected.graphics.size, 0, selected.text);
    assert(selected.x + bounds.left - left.rectangles[0].x == selected.y + bounds.top - left.rectangles[0].y);
    const auto &tempo = left.lines[6];
    const auto tempo_bounds = fonts.bounds(tempo.graphics.font, tempo.graphics.size, 0, tempo.text);
    const int row_width = tempo.x + tempo_bounds.width - selected.x;
    assert(int(left.rectangles[0].width) - row_width == int(left.rectangles[2].height) - bounds.height);
    assert(left.rectangles[0].width < 160 - 2 * settings.words[R::padding]);
    auto right = pages.view(0, {}, {}, cntrl::Panic::Status::ready,1,2);
    assert(!std::strcmp(right.lines[0].text,"Tap Tempo") && std::strstr(right.lines[1].text,"---.--"));
    assert(right.circles[0].diameter > 25);
    assert(right.circles[0].x + (right.circles[0].diameter + 2 * right.circles[0].annulus + 1) / 2 == 156);
    pages.tap(0); pages.tap(500);
    assert(pages.source_period(0) == 500000 && pages.clock_selection() == 0);
    for (unsigned i = 0; i <= 24; ++i) {
        pages.clock_message(0,0xf8,i * 20000); pages.clock_message(1,0xf8,i * 30000);
    }
    assert(pages.source_period(1) == 480000 && pages.source_period(2) == 720000 && pages.clock_selection() == 0);
    const auto measured = pages.view(0, {}, {}, cntrl::Panic::Status::ready,0,2);
    const char *tempos[] = {"120.00", "125.00", "83.33"};
    for (unsigned i = 0; i < 3; ++i) {
        assert(!std::strcmp(measured.lines[6 + i].text,tempos[i]));
        assert(measured.lines[6 + i].x == measured.lines[6].x);
    }
    struct Sink : cntrl::midi::Sink {
        std::vector<uint8_t> messages;
        bool write_packet(unsigned, const cntrl::midi::Packet &packet) override { messages.push_back(packet.bytes[0]); return true; }
    } sink;
    pages.poll_clock(740000,1,sink);
    assert(!pages.source_period(1) && pages.source_period(2) == 720000 && pages.source_period(0) == 500000);
    pages.clear_tap(); assert(pages.clock_selection() == 2 && !pages.source_period(0));
    pages.poll_clock(971000,1,sink);
    assert(pages.clock_selection() == 0 && !pages.source_period(2));
    pages.tap(1000); pages.tap(1500); assert(pages.clock_selection() == 0);
    pages.poll_clock(1500000,1,sink); assert(sink.messages.empty() && pages.beat_position(1500000).running);
    pages.cycle_clock(); pages.poll_clock(1500000,1,sink);
    assert(pages.clock_selection() == 1 && !pages.source_period(1));
    pages.cycle_clock(); pages.poll_clock(1500000,1,sink);
    assert(pages.clock_selection() == 2 && !pages.source_period(2));
    pages.cycle_clock(); pages.poll_clock(1500000,1,sink);
    assert(pages.clock_selection() == 0);
    pages.toggle_clock(); pages.poll_clock(1500000,1,sink); pages.poll_clock(1521000,1,sink);
    assert(sink.messages == std::vector<uint8_t>{0xf8});
    const auto enabled = pages.view(0, {}, {}, cntrl::Panic::Status::ready,0,2).toggle;
    assert(enabled.enabled && enabled.x == left.toggle.x && enabled.y == left.toggle.y);
    pages.toggle_clock(); pages.poll_clock(1542000,1,sink); assert(sink.messages.size() == 1);
    assert(!pages.view(0, {}, {}, cntrl::Panic::Status::ready,0,2).toggle.enabled);
    settings.words[R::clock_options] = 2; pages.configure(settings);
    pages.cycle_clock(); pages.poll_clock(2000000,1,sink);
    assert(pages.clock_selection() == 1 && !pages.source_period(1) && !pages.relay_clock_outputs(0));
    pages.toggle_clock(); assert(pages.relay_clock_outputs(0) == 1 && !pages.relay_clock_outputs(1));
    pages.cycle_clock(); assert(pages.clock_selection() == 2 && pages.relay_clock_outputs(1) == 1);
    pages.cycle_clock(); assert(pages.clock_selection() == 0);
    settings.words[R::clock_options] = 0; pages.configure(settings);
    pages.tap(3000); pages.tap(3500);
    pages.cycle_clock(); pages.poll_clock(3500000,1,sink);
    assert(pages.clock_selection() == 1 && !pages.source_period(1));
    for (unsigned i = 0; i <= 24; ++i) pages.clock_message(0,0xf8,3500000 + i * 20000);
    pages.poll_clock(3980000,1,sink);
    assert(pages.clock_selection() == 1 && pages.source_period(1));
    pages.poll_clock(4240000,1,sink);
    assert(pages.clock_selection() == 0);
}
static void language_prompt_uses_two_right_aligned_rows() {
    struct Languages : cntrl::Hardware {
        bool send(const char *, const uint8_t *, unsigned) override { return false; }
        bool supports(const char *) const override { return false; }
        bool supports_font(unsigned, unsigned) const override { return true; }
        unsigned display_width() const override { return 160; }
        unsigned display_height() const override { return 128; }
        void show(unsigned, const cntrl::Pane &) override {}
        void set_brightness(uint8_t, bool) override {}
        void set_splash(bool, uint32_t) override {}
        void error(const char *) override { assert(false); }
        unsigned language_count() const override { return 2; }
        const char *language_tag(unsigned index) const override { return index ? "fr" : "en"; }
    } languages;
    Fonts fonts;
    cntrl::ui::Pages pages(fonts, {160, 128, 0, 8});
    cntrl::PageSettings settings;
    settings.words[cntrl::PageSettings::title_height] = 12;
    settings.words[cntrl::PageSettings::padding] = 2;
    pages.configure(settings);
    auto layout = page_fixture(2, {cntrl::PageLayout::language}, {{0}});
    pages.layout({layout.data()});
    pages.languages = &languages;
    pages.language.reset(languages.language_count());
    const auto pane = pages.view(0, {}, {}, {}, 1, 2);
    assert(pane.heading_band && !std::strcmp(pane.lines[0].text, "Language"));
    const auto &first = pane.lines[1], &second = pane.lines[2];
    assert(!std::strcmp(first.text, "Select") && !std::strcmp(second.text, "Language"));
    assert(!pane.lines[3].text[0] && first.y > 64 && second.y > first.y);
    for (const auto *row : {&first, &second}) {
        assert(row->graphics.font == 16 && row->graphics.size == 16);
        assert(row->graphics.foreground == 0x8410);
        const auto ink = fonts.bounds(row->graphics.font, row->graphics.size, 0, row->text);
        assert(row->x + ink.left + ink.width == 152);
    }
    assert(pages.language.move(false, 1));
    const auto other = pages.view(1, {}, {}, {}, 1, 2);
    assert(other.lines[1].graphics.foreground == other.graphics.foreground);
    assert(other.lines[2].graphics.foreground == other.graphics.foreground);
}
void test_calibration_table_shows_raw_percentages_and_capture_status() {
    Fonts fonts;
    cntrl::ui::Pages pages(fonts, {160, 128, 0, 0});
    cntrl::PageSettings settings;
    settings.words[cntrl::PageSettings::title_font] = 8;
    settings.words[cntrl::PageSettings::title_height] = 12;
    pages.configure(settings);
    auto layout = page_fixture(1, {cntrl::PageLayout::calibrate}, {{0}});
    pages.layout({layout.data()});
    struct Pedals {
        cntrl::CalibrationCapture candidate;
        bool active = false;
        bool calibrating() const { return active; }
        unsigned count() const { return 4; }
        cntrl::ExpressionCalibration calibration(unsigned jack) const { return jack ? cntrl::ExpressionCalibration{0, 4095} : cntrl::ExpressionCalibration{}; }
        const char *name(unsigned jack) const { return jack ? "Roland" : ""; }
        const cntrl::CalibrationCapture &capture(unsigned) const { return candidate; }
    } pedals;
    auto all = [](unsigned) { return true; };
    auto pane = pages.calibration_view(0, pedals, all);
    assert(pane.heading_band && !std::strcmp(pane.lines[0].text, "Calibrate"));
    assert(pane.lines[0].y == 0 && pane.lines[0].graphics.foreground == 0xffff && pane.lines[0].graphics.background == 0);
    assert(pane.lines[0].graphics.font == 8 && pane.lines[1].graphics.font == cntrl::ui::localized_face);
    assert(!std::strcmp(pane.lines[1].text, "Heel") && !std::strcmp(pane.lines[2].text, "Toe"));
    assert(!std::strcmp(pane.lines[3].text, "--.-"));
    assert(!std::strcmp(pane.lines[6].text, "0.00%") && !std::strcmp(pane.lines[7].text, "100.00%"));
    assert(!std::strcmp(pane.lines[8].text, "Roland"));
    pane = pages.calibration_view(0, pedals, [](unsigned) { return false; });
    assert(!std::strcmp(pane.lines[1].text, "Select expression role") && !pane.lines[2].text[0]);
    pane = pages.calibration_view(0, pedals, all, {160, 128, 0, 8}, "Back");
    assert(pane.lines[14].y < pane.lines[15].y && pane.lines[15].y < 128);
    assert(!std::strcmp(pane.lines[15].text, "Back"));
    pedals.active = true;
    pedals.candidate.sample(484, 0, 2000);
    pedals.candidate.sample(1000, 100, 2000);
    pane = pages.calibration_view(100, pedals, all);
    assert(!std::strcmp(pane.lines[0].text, "Press heel, then toe") && pane.lines[0].graphics.foreground == 0x03e0);
    assert(!std::strcmp(pane.lines[3].text, "--.-") && pane.lines[3].graphics.foreground == 0xf800);
    pedals.candidate.sample(1000, 2100, 2000);
    pane = pages.calibration_view(2100, pedals, all);
    assert(!std::strcmp(pane.lines[3].text, "11.82%"));
    assert(pane.lines[3].graphics.foreground == 0x03e0 && pane.lines[4].graphics.foreground == 0x03e0);
}

void picker_moves_the_highlight_over_a_fixed_list_and_scrolls_at_the_edges() {
    cntrl::ui::Picker picker;
    const cntrl::Rectangle bounds{7, 12, 100, 30};
    auto frame = [&](uint32_t now, std::optional<bool> fixed = std::nullopt, unsigned first_line = 0) {
        cntrl::Pane pane;
        picker.paint(pane, bounds, 10, now, pane.rectangles[0], first_line,
            [](unsigned index, cntrl::TextLine &line, int top) {
                line.text[0] = char('A' + index);
                line.y = int16_t(top);
            }, fixed);
        return pane;
    };

    picker.reset(3);
    auto pane = frame(0);
    assert(pane.lines[0].y == 12 && pane.lines[2].y == 32);
    assert(pane.rectangles[0].x == 7 && pane.rectangles[0].width == 100);
    assert(pane.rectangles[0].y == 12 && pane.rectangles[0].height == 10);
    assert(picker.move(false, 100));
    pane = frame(170);
    assert(pane.lines[0].y == 12 && pane.rectangles[0].y == 17);
    assert(frame(240).rectangles[0].y == 22);
    pane = frame(170, false);
    assert(pane.lines[0].y == 17 && pane.rectangles[0].y == 22);

    picker.reset(6, 2);
    pane = frame(0);
    assert(pane.lines[0].text[0] == 'B' && pane.lines[0].y == 12);
    assert(pane.rectangles[0].y == 22);
    pane = frame(0, true);
    assert(pane.lines[0].text[0] == 'A' && pane.lines[0].y == 12);
    assert(pane.rectangles[0].y == 32);
    assert(picker.move(false, 100));
    pane = frame(170, true);
    assert(pane.lines[0].y == 7 && pane.rectangles[0].y == 32);
    pane = frame(240, true);
    assert(pane.lines[0].text[0] == 'B' && pane.lines[0].y == 12);
    assert(picker.move(true, 300));
    pane = frame(370, true);
    assert(pane.lines[0].text[0] == 'B' && pane.lines[0].y == 12);
    assert(pane.rectangles[0].y == 27);

    picker.reset(3, 2);
    pane = frame(0, true, cntrl::max_lines - 1);
    assert(pane.lines[cntrl::max_lines - 1].text[0] == 'C');
    assert(pane.rectangles[0].y == 12);
}

int main() {
    picker_moves_the_highlight_over_a_fixed_list_and_scrolls_at_the_edges();
    language_prompt_uses_two_right_aligned_rows();
    test_calibration_table_shows_raw_percentages_and_capture_status();
    test_time_sources_and_clock_output();
    utility_titles_use_the_status_title_font();
    cable_test_preserves_its_labels_font_and_indicators();
    panic_keeps_its_caption_visible_and_shows_the_current_phase_when_pressed();
    cntrl::memory_budget = 192 * 1024;
    line_icon_changes_repaint_both_badges_without_text();
    setups_page_shows_its_physical_confirm_label();
    moving_shapes_repaint_only_their_damage_and_restore_overlaps();
    pong_motion_only_changes_intersecting_displays();
    updating_one_display_does_not_starve_the_others();
    frame_preparation_failure_and_rollback_preserve_active_storage();
    one_frame_scrolls_match_two_frame_pixels_in_both_axes_and_directions();
    animations_can_be_disabled_without_disabling_brightness();
    messages_restore_the_latest_page_after_replacement_and_expiry();
    automatic_text_survives_background_and_stipple_passes();
    title_text_is_drawn_over_its_indicator();
    minimum_viewports_follow_declared_surfaces();
    circles_clip_before_iterating_and_do_not_overflow();
    display_corners_smooth_the_curve_and_focus_outline();
    distinct_geometries_and_reserved_displays();
    portable_font_bearings_and_character_advances();
    font_bounds_preserve_bearings_spaces_and_shaped_offsets();
    ring_transition_preserves_hidden_columns_and_retries();
    page_scroll_reveals_both_windows_and_finishes_on_the_new_page();
    time_changes_the_center_and_right_windows_in_both_directions();
    Fonts fonts; Display display;
    uint16_t work[24 * 18] = {};
    cntrl::ui::Renderer renderer(display, fonts, work, 24 * 18);
    assert(renderer.prepare(2, true)); renderer.finish(true);
    cntrl::Pane pane; pane.graphics.background = 0x1234; pane.graphics.pad = 0;
    pane.lines[0].graphics = pane.graphics; pane.lines[0].graphics.foreground = 0xffff; pane.lines[0].y = 2; pane.lines[0].graphics.top = 3; pane.lines[0].x = 3;
    std::strcpy(pane.lines[0].text, "AB"); renderer.show(0, pane);
    for (unsigned i = 0; i < 200; ++i) { renderer.draw(i * 1000); display.complete(); }
    assert(renderer.ready()); assert(display.pixels[5 * 24 + 3] == 0xffff); assert(display.pixels.back() == 0x1234);
    const unsigned calls = display.calls;
    renderer.show(0, pane);
    for (unsigned i = 0; i < 200; ++i) { renderer.draw(i * 1000); display.complete(); }
    assert(display.calls == calls);
    pane.graphics.background = pane.lines[0].graphics.background = 0xabcd; renderer.show(0, pane); display.due = true;
    for (unsigned i = 0; i < 100; ++i) renderer.draw();
    assert(display.calls == calls); display.due = false;
    // A transfer borrows the renderer buffer until explicit completion.
    for (unsigned i = 0; i < 100 && !display.pending; ++i) renderer.draw();
    assert(display.pending); std::vector<uint8_t> before(display.borrowed, display.borrowed + display.height * display.width * 2);
    for (unsigned i = 0; i < 100; ++i) renderer.draw();
    assert(std::equal(before.begin(), before.end(), display.borrowed)); display.complete();
    for (unsigned i = 0; i < 200; ++i) { renderer.draw(i * 1000); display.complete(); }
    assert(renderer.ready());
    renderer.transition(false, 10, 0, false, true, false);
    pane.graphics.background = pane.lines[0].graphics.background = 0x4567; renderer.show(0, pane);
    for (unsigned i = 0; i < 2000; ++i) { renderer.draw(i * 1000); display.complete(); }
    assert(renderer.ready()); assert(display.pixels.back() == 0x4567);
    cntrl::ui::Pages pages(fonts, display.viewport(0));
    cntrl::PageSettings settings; settings.words[cntrl::PageSettings::title_height] = 20; pages.configure(settings);
    cntrl::ui::PerformanceStatus status; status.starts_status = cntrl::ui::StartsStatus::ready; status.starts = 42;
    constexpr cntrl::ui::ControlBinding controls[] = {{0, "Less"}, {1, "More"}, {2, "Yes"}, {3, "Back"}};
    pages.controls({0, 1, 2, 0, 3, 3, 3, 0, 2, controls, 4});
    const auto view = pages.view(0, status);
    assert(std::strcmp(view.lines[0].text, "Status") == 0);
    assert(view.lines[0].graphics.background == 0 && view.lines[0].graphics.foreground == 0xffff);
    assert(view.lines[0].y == 0 && view.lines[0].graphics.top > 0);
    renderer.show(0, view);
    for (unsigned i = 0; i < 300; ++i) { renderer.draw(i * 1000); display.complete(); }
    const auto title_x = (24 - std::strlen(view.lines[0].text) * 2) / 2;
    assert(display.pixels[view.lines[0].graphics.top * 24 + title_x] == 0xffff);
    pages.viewport({200, 128, 0, 0});
    const auto status_view = pages.view(0, status);
    assert(std::strcmp(status_view.lines[2].text, "Tempo:---.--  CPU:--.-%") == 0);
    assert(std::strcmp(status_view.lines[6].text, "Starts:42") == 0);
    assert(std::strcmp(status_view.lines[7].text, "Up:0:00:00") == 0);
    assert(std::strcmp(status_view.lines[8].text, "Git:000a1b2") == 0);
    for (unsigned i : {7u, 8u}) {
        const auto &line = status_view.lines[i];
        const auto bounds = fonts.bounds(line.graphics.font, line.graphics.size, 0, line.text);
        assert(line.x + bounds.left + bounds.width == 200);
        assert(line.y == status_view.lines[i - 2].y);
        const unsigned value = unsigned(std::strchr(line.text, ':') - line.text) + 1;
        assert(line.color_mask == ((uint64_t(1) << std::strlen(line.text)) - 1) - ((uint64_t(1) << value) - 1));
    }
    {
        auto captured_status = status;
        captured_status.disk_valid = true;
        captured_status.disk_used = 3ull << 30; captured_status.disk_free = 27ull << 30;
        captured_status.ram_used[0] = 400 * 1024; captured_status.ram_free[0] = 112 * 1024;
        captured_status.ram_used[1] = 250 * 1024; captured_status.ram_free[1] = 262 * 1024;
        captured_status.patch_lists = 4; captured_status.patches = 32; captured_status.starts = 118;
        captured_status.cpu_basis_points = 1234;
        pages.time(123456789, 0, false);
        const auto original = pages.view(123456789, captured_status);
        const auto snapshot = pages.capture_status(captured_status);
        uint8_t bytes[cntrl::ui::StatusSnapshot::wire_size]; snapshot.encode(bytes);
        cntrl::ui::StatusSnapshot decoded;
        assert(!decoded.decode(bytes, sizeof(bytes) - 1));
        assert(decoded.decode(bytes, sizeof(bytes)));
        assert(decoded.performance.disk_used == captured_status.disk_used);
        assert(decoded.performance.disk_free == captured_status.disk_free);
        assert(decoded.performance.starts == 118 && decoded.git_commit == CNTRL_GIT_COMMIT);
        assert(decoded.performance.cpu_basis_points == 1234);
        assert(decoded.uptime_ms == 123456789);
        pages.status_snapshot = &decoded;
        pages.time(987654321, 0, false);
        const auto captured = pages.view(987654321, {});
        for (unsigned i = 0; i < cntrl::max_lines; ++i) {
            assert(!std::strcmp(captured.lines[i].text, original.lines[i].text));
            assert(captured.lines[i].x == original.lines[i].x && captured.lines[i].y == original.lines[i].y);
            assert(captured.lines[i].color_mask == original.lines[i].color_mask);
        }
        bytes[0] = 'X'; assert(!decoded.decode(bytes, sizeof(bytes)));
        uint8_t legacy[111] = {'C', 'S', 'S', '1'};
        assert(decoded.decode(legacy, sizeof(legacy)));
        assert(decoded.tempo_period_us == 0 && decoded.performance.cpu_basis_points == cntrl::ui::PerformanceStatus::cpu_unavailable);
        pages.status_snapshot = nullptr;
    }
    {
        auto localized_settings = settings;
        localized_settings.words[cntrl::PageSettings::status_font] = cntrl::ui::status_face;
        pages.configure(localized_settings);
        cntrl::ui::i18n::translated_ui = true;
        const auto localized = pages.view(0, status);
        assert(localized.lines[0].graphics.font == cntrl::ui::localized_face);
        for (unsigned i = 1; i <= 8; ++i)
            if (localized.lines[i].text[0])
                assert(localized.lines[i].graphics.font == cntrl::ui::status_face);
        cntrl::ui::i18n::translated_ui = false;
        pages.configure(settings);
    }
    for (unsigned i = 1; i <= 6; ++i) assert(!std::strstr(status_view.lines[i].text,": "));
    for (const auto *label : {"Starts:"}) {
        const auto &line = status_view.lines[6];
        const unsigned first = unsigned(std::strstr(line.text,label) - line.text);
        for (unsigned i = first; i < first + std::strlen(label); ++i)
            assert(!(line.color_mask & (uint64_t(1) << i)));
        assert(line.color_mask & (uint64_t(1) << (first + std::strlen(label))));
    }
    {
        auto tempo_settings = settings;
        tempo_settings.words[cntrl::PageSettings::digits] = 3;
        tempo_settings.words[cntrl::PageSettings::clocks_per_quarter] = 24;
        tempo_settings.words[cntrl::PageSettings::clock_beats] = 1;
        tempo_settings.words[cntrl::PageSettings::clock_timeout] = 2000;
        tempo_settings.words[cntrl::PageSettings::tap_intervals] = 4;
        tempo_settings.words[cntrl::PageSettings::minimum_taps] = 2;
        tempo_settings.words[cntrl::PageSettings::reset_gap] = 2000;
        cntrl::ui::Pages tempo(fonts,{200,128,0,0}); tempo.outputs(test_midi_outputs); tempo.configure(tempo_settings);
        auto tempo_layout = page_fixture(1,{unsigned(cntrl::ui::Pages::Page::time),unsigned(cntrl::ui::Pages::Page::status)},{{0,1}});
        tempo.layout({tempo_layout.data()}); tempo.tap(0); tempo.tap(1000); tempo.select(1);
        for (unsigned i = 0; i <= 24; ++i) tempo.clock(0, i * 20833);
        auto loaded = status;
        loaded.cpu_basis_points = 1234;
        const auto tap = tempo.view(1001, loaded);
        assert(std::strcmp(tap.lines[2].text, "Tempo:60.00  CPU:12.3%") == 0);
        assert(tap.lines[2].color_mask == 0x3e07c0);
        tempo.cycle_clock();
        const auto din = tempo.view(1001, loaded);
        assert(std::strcmp(din.lines[2].text, "Tempo:120.00  CPU:12.3%") == 0);
        uint8_t bytes[cntrl::ui::StatusSnapshot::wire_size];
        tempo.capture_status(loaded).encode(bytes);
        cntrl::ui::StatusSnapshot captured;
        assert(captured.decode(bytes, sizeof(bytes)));
        tempo.cycle_clock();
        const auto missing = tempo.view(1001, loaded);
        assert(std::strcmp(missing.lines[2].text, "Tempo:---.--  CPU:12.3%") == 0);
        tempo.status_snapshot = &captured;
        const auto mirror = tempo.view(1001, {});
        assert(std::strcmp(mirror.lines[2].text, din.lines[2].text) == 0);
    }
    {
        cntrl::ui::Pages preview(fonts,{24,128,0,0});
        auto sample_settings = settings; sample_settings.words[cntrl::PageSettings::padding] = 2;
        preview.configure(sample_settings); preview.font_preview("UW ttyp0 R 6x12",12);
        const auto sample = preview.view(0, status);
        assert(std::strncmp(sample.lines[0].text,"UW ttyp",7) == 0);
        assert(!sample.lines[6].text[0]);
        assert(std::strcmp(sample.lines[8].text,"Git:000a1b") == 0);
        const auto previous_lookup = cntrl::ui::i18n::lookup;
        cntrl::ui::i18n::lookup = [](cntrl::ui::i18n::Message id, bool) -> const char * {
            return id == cntrl::ui::i18n::Message::lists_patches ? "123456789é{lists:u}{patches:u}" : nullptr;
        };
        assert(std::strcmp(preview.view(0, status).lines[1].text, "123456789") == 0);
        cntrl::ui::i18n::lookup = [](cntrl::ui::i18n::Message id, bool) -> const char * {
            return id == cntrl::ui::i18n::Message::lists_patches ? "123456789e\xcc\x81{lists:u}{patches:u}" : nullptr;
        };
        assert(std::strcmp(preview.view(0, status).lines[1].text, "123456789") == 0);
        cntrl::ui::i18n::lookup = previous_lookup;
        for (unsigned i = 1; i <= 8; ++i) {
            if (i == 3) continue;
            assert(sample.lines[i].graphics.font == 254);
            assert(sample.lines[i].graphics.size == 12);
        }
    }
    uint8_t layout[12 + 3 * 32 + 37] = {'C', 'P', 'A', 'G', 1, 3, 2, 0};
    layout[12 + 3 * 32 + 33] = 1;

    settings.words[cntrl::PageSettings::diameter] = 18;
    settings.words[cntrl::PageSettings::annulus] = 5;
    settings.words[cntrl::PageSettings::tempo_height] = 40;
    pages.configure(settings); pages.viewport({320, 256, 0, 0});
    layout[12 + 3 * 32 + 32] = unsigned(cntrl::ui::Pages::Page::time); pages.layout(cntrl::PageLayout{layout});
    const auto large_tap = pages.view(0, status, {}, cntrl::Panic::Status::ready, 1, 2);
    assert(large_tap.circles[0].x + 14 == 320 - settings.words[cntrl::PageSettings::padding]);
    assert(large_tap.circles[0].y + 14 == 256 - settings.words[cntrl::PageSettings::padding]);
    assert(large_tap.circles[0].diameter == 18 && large_tap.circles[0].annulus == 5);
    assert(large_tap.lines[1].graphics.line_height == 40 && large_tap.lines[0].graphics.line_height == 34);

}
