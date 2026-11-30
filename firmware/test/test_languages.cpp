#include <cntrl/ui/languages.h>
#include <cntrl/ui/renderer.h>
#include "filesystem.h"
#include <algorithm>
#include <array>
#include <cassert>
#include <filesystem>
#include <fstream>
#include <iterator>
#include <vector>

namespace {
class QueuedDisplay final : public cntrl::ui::Display {
public:
    static constexpr unsigned width = 96, height = 48;
    using Frame = std::array<uint8_t, width * height * 2>;
    Frame frame{};

    unsigned count() const override { return 1; }
    cntrl::ui::Viewport viewport(unsigned) const override { return {width, height}; }
    void poll() override {}
    bool ready() const override { return pixels_ == nullptr; }
    bool failed() override { return false; }
    bool priority_due() const override { return false; }
    bool queued_ink() const {
        return !ready() && std::any_of(submitted_.begin(), submitted_.end(),
                                      [](uint8_t byte) { return byte != 0; });
    }
    bool submit(unsigned screen, unsigned x, unsigned y, unsigned w, unsigned h,
                const uint8_t *pixels) override {
        assert(screen == 0 && ready() && x + w <= width && y + h <= height);
        pixels_ = pixels;
        x_ = x; y_ = y; columns_ = w; rows_ = h;
        submitted_.assign(pixels, pixels + w * h * 2);
        return true;
    }
    void finish_transfer() {
        if (ready()) return;
        // Model the Display contract by reading the borrowed bytes at completion.
        assert(std::equal(submitted_.begin(), submitted_.end(), pixels_));
        for (unsigned column = 0; column < columns_; ++column)
            for (unsigned row = 0; row < rows_; ++row)
                std::copy_n(pixels_ + 2 * (column * rows_ + row), 2,
                            frame.begin() + 2 * ((x_ + column) * height + y_ + row));
        pixels_ = nullptr;
    }

private:
    const uint8_t *pixels_ = nullptr;
    unsigned x_ = 0, y_ = 0, columns_ = 0, rows_ = 0;
    std::vector<uint8_t> submitted_;
};

void language_switch_during_redraw(cntrl::ui::Languages &languages,
                                   const cntrl::ui::Fonts &fonts) {
    QueuedDisplay display;
    std::array<uint16_t, QueuedDisplay::width * QueuedDisplay::height> work{};
    cntrl::ui::Renderer renderer(display, fonts, work.data(), unsigned(work.size()));
    cntrl::TextMessages message;
    assert(message.publish(cntrl::TextMessages::Kind::warning, "Test", 4, 0));
    auto finish_frame = [&] {
        for (unsigned step = 0; !renderer.ready(); ++step) {
            assert(step < 4096);
            renderer.draw();
            display.finish_transfer();
        }
    };
    auto switch_language = [&](const char *locale) {
        auto result = languages.prepare(locale);
        for (unsigned step = 0; result == cntrl::LanguagePreparation::pending; ++step) {
            assert(step < 4096);
            result = languages.prepare(locale);
        }
        assert(result == cntrl::LanguagePreparation::ready);
        // Match the hardware and emulator's invalidation-before-release order.
        renderer.invalidate_language();
        languages.finish(true);
        renderer.message(message, 0);
    };

    assert(!std::strcmp(languages.current(), "en"));
    renderer.message(message, 0);
    finish_frame();
    const auto english = display.frame;
    switch_language("fr");
    finish_frame();
    assert(display.frame != english);

    for (bool wait_for_transfer : {false, true}) {
        switch_language("fr");
        renderer.draw();
        assert(!renderer.ready() && display.ready());
        if (wait_for_transfer) {
            for (unsigned step = 0; !display.queued_ink(); ++step) {
                assert(step < 4096);
                display.finish_transfer();
                renderer.draw();
            }
        }
        switch_language("en");
        if (wait_for_transfer) {
            renderer.draw();
            assert(!display.ready());
            display.finish_transfer();
        }
        finish_frame();
        assert(display.frame == english);
    }
}
} // namespace

int main(int argc, char **argv) {
    assert(argc == 8); cntrl::memory_budget = 4 * 1024 * 1024;
    std::ifstream status_input(argv[4], std::ios::binary);
    std::vector<uint8_t> status(std::istreambuf_iterator<char>(status_input), {});
    const cntrl::ui::EmbeddedFont embedded[] = {{cntrl::ui::status_face, status.data(), unsigned(status.size())}};
    cntrl::ui::AssetFonts fonts(embedded, 1); cntrl::ui::Glyph glyph;
    TestFileSystem filesystem(argv[1]);
    std::filesystem::create_directories(filesystem.path("/cntrl/languages"));
    cntrl::ui::Languages languages(filesystem);
    using Result = cntrl::LanguagePreparation;
    using Message = cntrl::ui::i18n::Message;
    assert(languages.boot("en"));
    assert(fonts.glyph(cntrl::ui::status_face, 13, 0, "é", 0, glyph));
    assert(fonts.glyph(cntrl::ui::status_face, 13, 0, "’", 0, glyph));
    assert(!std::strcmp(cntrl::ui::i18n::text(Message::setups), "Setups"));
    assert(languages.prepare("fr") == Result::failed);
    languages.finish(false);
    std::filesystem::copy_file(argv[5], filesystem.path("/cntrl/languages/fr.bin"));
    assert(languages.prepare("fr") == Result::failed);
    languages.finish(false);
    assert(!std::strcmp(languages.current(), "en"));
    assert(fonts.glyph(cntrl::ui::status_face, 13, 0, "’", 0, glyph));
    std::filesystem::copy_file(argv[2], filesystem.path("/cntrl/languages/fr.bin"), std::filesystem::copy_options::overwrite_existing);
    std::filesystem::copy_file(argv[3], filesystem.path("/cntrl/languages/en.bin"));
    unsigned work = 0;
    auto result = languages.prepare("fr");
    while (result == Result::pending) {
    assert(fonts.glyph(cntrl::ui::status_face, 13, 0, "’", 0, glyph));
        assert(!std::strcmp(cntrl::ui::i18n::text(Message::setups), "Setups"));
        result = languages.prepare("fr"); assert(++work < 4096);
    }
    assert(result == Result::ready && work > 10);
    languages.finish(true);
    assert(fonts.glyph(cntrl::ui::status_face, 13, 0, "’", 0, glyph));
    assert(!std::strcmp(languages.current(), "fr"));
    assert(std::strcmp(cntrl::ui::i18n::text(Message::setups), "Setups"));
    result = languages.prepare("en");
    while (result == Result::pending) result = languages.prepare("en");
    assert(result == Result::ready); languages.finish(false);
    assert(fonts.glyph(cntrl::ui::status_face, 13, 0, "’", 0, glyph));
    assert(!std::strcmp(languages.current(), "fr"));
    std::ifstream input(argv[2], std::ios::binary);
    std::vector<uint8_t> bytes(std::istreambuf_iterator<char>(input), {});
    bytes[bytes.size() - 1] ^= 1;
    std::ofstream corrupt(filesystem.path("/cntrl/languages/fr.bin"), std::ios::binary | std::ios::trunc);
    corrupt.write(reinterpret_cast<const char *>(bytes.data()), bytes.size()); corrupt.close();
    // A changed checksum is observed when switching from another locale.
    result = languages.prepare("en");
    while (result == Result::pending) result = languages.prepare("en");
    assert(result == Result::ready); languages.finish(true);
    assert(fonts.glyph(cntrl::ui::status_face, 13, 0, "’", 0, glyph));
    assert(fonts.glyph(cntrl::ui::status_face, 13, 0, "é", 0, glyph));
    result = languages.prepare("fr");
    while (result == Result::pending) result = languages.prepare("fr");
    assert(result == Result::failed); languages.finish(false);
    assert(!std::strcmp(languages.current(), "en"));
    assert(!languages.boot("fr") && !std::strcmp(languages.current(), "en"));
    std::filesystem::copy_file(argv[7], filesystem.path("/cntrl/languages/fr.bin"),
                               std::filesystem::copy_options::overwrite_existing);
    std::ifstream ui_input(argv[6], std::ios::binary);
    std::vector<uint8_t> ui(std::istreambuf_iterator<char>(ui_input), {});
    const cntrl::ui::EmbeddedFont display_font = {17, ui.data(), unsigned(ui.size())};
    cntrl::ui::AssetFonts display_fonts(&display_font, 1);
    language_switch_during_redraw(languages, display_fonts);
}
