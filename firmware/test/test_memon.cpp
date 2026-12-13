#include <cntrl/ui/memon.h>
#include "patch_hardware.h"
#include <cassert>

using cntrl::MemonSettings;
using cntrl::ui::Memon;

struct MemonHardware : TestPatchHardware {
    std::vector<std::vector<uint8_t>> packets;
    bool blocked = false;
    bool send(const char *, const uint8_t *bytes, unsigned size) override {
        if (blocked) return false;
        packets.emplace_back(bytes, bytes + size);
        return true;
    }
    bool supports(const char *) const override { return true; }
    bool supports_font(unsigned, unsigned) const override { return true; }
    unsigned display_width() const override { return 160; }
    unsigned display_height() const override { return 128; }
    void show(unsigned, const cntrl::Pane &) override {}
    void set_brightness(uint8_t, bool) override {}
    void set_splash(bool, uint32_t) override {}
    void error(const char *) override { assert(false); }
};

int main() {
    using Bytes = std::vector<uint8_t>;
    using Packets = std::vector<Bytes>;
    MemonHardware hardware;
    Memon game;
    MemonSettings settings;
    game.start(0, 1, hardware);
    game.press(1, 1000, hardware);
    game.tick(1999, hardware);
    assert(game.phase() == Memon::Phase::starting && !game.lit());
    assert(hardware.packets.empty() && game.remaining_ms(1999) == 0);
    game.tick(2000, hardware);
    assert(game.phase() == Memon::Phase::cue && game.lit() == 2);
    assert(hardware.packets.size() == 1);
    game.leave(2000, hardware);
    hardware.packets.clear();
    game.start(3000, 1, hardware);
    game.leave(4000, hardware);
    game.tick(5000, hardware);
    assert(game.phase() == Memon::Phase::ready && hardware.packets.empty());

    settings.start_delay_ms = 0;
    settings.flags |= MemonSettings::repeat;
    game.configure(settings);
    game.start(0, 1, hardware);
    const unsigned first = 1; // Seed 1 starts with the second tile.
    assert(game.lit() == (1u << first));
    assert(hardware.packets.back() == Bytes({0x90, 64, 100, 0xb0, 2, 100}));
    game.tick(500, hardware);
    assert(hardware.packets.back() == Bytes({0x80, 64, 0, 0xb0, 2, 0}));
    assert(game.remaining_ms(500) == 5000 && game.round() == 1 && game.position() == 1);
    game.press(first, 5200, hardware);
    game.press(first, 5600, hardware);
    assert(game.phase() == Memon::Phase::replay_wait && game.score() == 0);
    game.tick(7599, hardware);
    assert(!game.lit());
    game.tick(7600, hardware);
    assert(game.lit() == (1u << first));
    game.tick(8100, hardware);
    assert(game.remaining_ms(8100) == 5000);
    game.press(first, 13000, hardware);
    game.tick(13500, hardware);
    assert(game.score() == 1 && game.phase() == Memon::Phase::next_round);
    game.tick(15499, hardware);
    assert(game.phase() == Memon::Phase::next_round && !game.lit());
    game.tick(15500, hardware);
    assert(game.phase() == Memon::Phase::cue && game.round() == 2);
    game.tick(16000, hardware);
    game.tick(16500, hardware);
    game.tick(17000, hardware);
    game.tick(21999, hardware);
    assert(game.phase() == Memon::Phase::answer);
    game.tick(22000, hardware);
    assert(game.result() == Memon::Result::timeout && game.score() == 1 && game.lit() == 15);
    assert(hardware.packets.back() == Bytes({0x90, 60, 100, 0xb0, 2, 100}));
    hardware.packets.clear();
    game.tick(22999, hardware);
    assert(hardware.packets.empty());
    game.tick(23000, hardware);
    game.tick(24000, hardware);
    game.tick(25000, hardware);
    assert(hardware.packets == Packets({{0x90, 64, 100}, {0x90, 67, 100}, {0x90, 70, 100}}));
    hardware.packets.clear();
    game.tick(26000, hardware);
    assert(hardware.packets == Packets({{0x80, 60, 0}, {0x80, 64, 0}, {0x80, 67, 0}, {0x80, 70, 0, 0xb0, 2, 0}}));

    game.start(42000, 1, hardware);
    game.tick(42500, hardware);
    game.press(0, 42600, hardware);
    game.tick(43100, hardware);
    game.tick(44100, hardware);
    hardware.blocked = true;
    game.leave(44140, hardware);
    hardware.blocked = false;
    hardware.packets.clear();
    game.tick(44180, hardware);
    assert(hardware.packets == Packets({{0x80, 60, 0}, {0x80, 64, 0, 0xb0, 2, 0}}));

    settings.flags = MemonSettings::cooperative | MemonSettings::polyphonic;
    settings.start_delay_ms = 2000;
    settings.round_delay_ms = 250;
    game.configure(settings);
    game.start(46000, 1, hardware);
    assert(game.phase() == Memon::Phase::starting && !game.countdown_visible());
    game.tick(50000, hardware);
    assert(game.phase() == Memon::Phase::add);
    game.press(2, 50000, hardware);
    assert(game.score() == 0 && game.lit() == 4);
    game.tick(51000, hardware);
    assert(game.phase() == Memon::Phase::next_round && !game.lit());
    game.tick(51250, hardware);
    assert(game.round() == 2 && game.lit() == 4);
    game.tick(51750, hardware);
    game.tick(52250, hardware);
    assert(game.lit() == 2);
    game.tick(52750, hardware);
    game.press(2, 52750, hardware);
    game.press(1, 52800, hardware);
    assert(game.score() == 2 && game.phase() == Memon::Phase::add);
    game.press(0, 53000, hardware);
    assert(game.score() == 2 && game.phase() == Memon::Phase::next_round);

    game.leave(53200, hardware);
    settings.flags = MemonSettings::polyphonic;
    settings.start_delay_ms = 0;
    game.configure(settings);
    game.start(54000, 1, hardware);
    game.tick(54500, hardware);
    hardware.packets.clear();
    game.press(0, 54600, hardware);
    assert(hardware.packets.size() == 4);
    assert(hardware.packets.back() == Bytes({0x90, 70, 100, 0xb0, 2, 100}));
    hardware.packets.clear();
    game.tick(58600, hardware);
    assert(hardware.packets.size() == 4);
    assert(hardware.packets.back() == Bytes({0x80, 70, 0, 0xb0, 2, 0}));
}
