#include "patch_hardware.h"
#include <cassert>
#include <fstream>
#include <iterator>
#include <vector>

namespace {
struct Board : TestPatchHardware, cntrl::midi::Sink {
    cntrl::Pane panes[3];
    std::vector<unsigned> scopes;
    bool send(const char *, const uint8_t *, unsigned) override { return false; }
    bool supports(const char *) const override { return true; }
    bool supports_font(unsigned, unsigned) const override { return true; }
    unsigned display_width() const override { return 160; }
    unsigned display_height() const override { return 128; }
    unsigned switch_capacity() const override { return 5; }
    void show(unsigned pane, const cntrl::Pane &content) override { panes[pane] = content; }
    void set_brightness(uint8_t, bool = false) override {}
    void set_splash(bool, uint32_t = 0) override {}
    void error(const char *) override {}
    const cntrl::midi::MidiState *midi_state() const override { return &cntrl::midi::Sink::state(); }
    bool select_midi_streams(const cntrl::Document &document, unsigned node) override {
        unsigned scope;
        if (!document.stream_scope(node, scope)) return false;
        scopes.push_back(scope);
        return true;
    }
    bool write_packet(unsigned, const cntrl::midi::Packet &) override { return true; }
};

void test_labels_follow_initial_values_live_writes_and_invalidation(const cntrl::Document &document, Board &board) {
    cntrl::Controller controller(board, board, board);
    assert(controller.activate(document));
    assert(!std::strcmp(board.panes[0].lines[0].text, "-7"));
    assert(!std::strcmp(board.panes[0].lines[1].text, "?"));

    assert(board.values.prepare(document));
    assert(board.values.write(document.setup_identity(), 0, 76));
    assert(board.submit(0, {11, {0xb0, 7, 0}}));
    controller.tick(1);
    assert(!std::strcmp(board.panes[0].lines[0].text, "76"));
    assert(!std::strcmp(board.panes[0].lines[1].text, "0"));

    assert(board.submit(0, {12, {0xc0, 127}}));
    controller.tick(2);
    assert(!std::strcmp(board.panes[0].lines[1].text, "?"));
    char text[64];
    document.value_text(text, sizeof(text), "Saved {value:saved}, program {midi:00010006}",
                        {&board.counters, &board.values, board.midi_state(), board.midi_outputs()});
    assert(!std::strcmp(text, "Saved 76, program 128"));

    assert(controller.activate(document));
    assert(!std::strcmp(board.panes[0].lines[0].text, "-7"));
}

void test_only_selected_branch_activates_midi_stream_scope(const cntrl::Document &document, Board &board) {
    const int root = document.named_patch("choose_scope");
    const int second = document.named_patch("scope_second");
    assert(root >= 0 && second >= 0);
    unsigned scope;
    assert(document.stream_scope(unsigned(second), scope) && scope != cntrl::midi::Streams::system_scope);
    cntrl::PatchExecutor executor(board, board, board, 0);
    assert(executor.start(document, unsigned(root), false, true));
    for (unsigned i = 0; i < 10 && executor.busy(); ++i) executor.tick(i);
    assert(executor.status() == cntrl::PatchExecutor::Status::completed);
    assert((board.scopes == std::vector<unsigned>{cntrl::midi::Streams::system_scope, scope}));
}
}

int main(int argc, char **argv) {
    assert(argc == 2);
    std::ifstream file(argv[1], std::ios::binary);
    const std::vector<uint8_t> bytes((std::istreambuf_iterator<char>(file)), {});
    Board board;
    cntrl::Document document;
    assert(document.load(bytes.data(), unsigned(bytes.size()), board));
    test_labels_follow_initial_values_live_writes_and_invalidation(document, board);
    test_only_selected_branch_activates_midi_stream_scope(document, board);

    auto reject = [&](std::vector<uint8_t> invalid) {
        assert(cntrl::binary::seal_setup(invalid.data(), unsigned(invalid.size())));
        cntrl::Document parsed;
        assert(!parsed.load(invalid.data(), unsigned(invalid.size()), board));
    };
    auto reject_byte = [&](unsigned offset, uint8_t value) {
        auto invalid = bytes;
        assert(offset < invalid.size());
        invalid[offset] = value;
        reject(std::move(invalid));
    };
    const unsigned definition = unsigned(document.value(0) - bytes.data());
    reject_byte(definition + 64, 2);
    auto node_offset = [&](const char *name) {
        int node = document.named_patch(name);
        assert(node >= 0);
        return unsigned(document.node(unsigned(node)) - bytes.data());
    };
    const unsigned save = node_offset("save");
    reject_byte(save + 4, 2);
    reject_byte(save + 6 + 44, 17);
    auto invalid_trigger = bytes;
    std::memset(invalid_trigger.data() + save + 6, 0, 48);
    invalid_trigger[save + 6] = 7; // A Browser action cannot read a MIDI trigger.
    reject(std::move(invalid_trigger));
    const unsigned assignment = unsigned(document.switch_assignment(0) - bytes.data());
    auto physical_trigger = bytes;
    physical_trigger[assignment] = 0;
    cntrl::binary::write16(physical_trigger.data() + assignment + 70, 0);
    reject(std::move(physical_trigger));
    auto invalid_step = bytes;
    invalid_step[save + 6 + 1] = 3;    // Add with a lower limit.
    invalid_step[save + 6 + 6] = 128;  // Higher than the target's maximum.
    reject(std::move(invalid_step));
    const unsigned conditional = node_offset("conditional");
    reject_byte(conditional + 4, 255);
    reject_byte(conditional + 8, 10);
    // Nine nested negations overrun the supported depth before any operand.
    auto nested = bytes;
    for (unsigned i = 0; i < 9; ++i) nested[conditional + 8 + i] = 7;
    reject(std::move(nested));
}
