#include "patch_hardware.h"
#include <cassert>
#include <fstream>
#include <iterator>
#include <string>
#include <vector>
#include <cntrl/switches.h>

namespace {
using Bytes = std::vector<uint8_t>;

struct Board : TestPatchHardware, cntrl::midi::Sink {
    cntrl::midi::Bridge bridge{test_midi_outputs};
    Bytes wire;
    std::vector<int> mutations;
    std::string last_error;
    bool writable = true;
    unsigned now = 0;

    bool send(const char *, const uint8_t *, unsigned) override { return false; }
    bool supports(const char *name) const override { return midi_outputs().find(name) != nullptr; }
    bool supports_font(unsigned, unsigned) const override { return true; }
    unsigned display_width() const override { return 240; }
    unsigned display_height() const override { return 240; }
    void show(unsigned, const cntrl::Pane &) override {}
    void set_brightness(uint8_t, bool = false) override {}
    void set_splash(bool, uint32_t) override {}
    unsigned switch_capacity() const override { return 8; }
    const cntrl::midi::MidiState *midi_state() const override { return &cntrl::midi::Sink::state(); }
    bool can_read_output(const char *name) const override {
        return bridge.ready_for_patch_read(midi_outputs().find(name)->route);
    }
    bool send_patch(unsigned owner, const char *name, const uint8_t *bytes, unsigned size) override {
        return bridge.owned_stream(owner, midi_outputs().find(name)->route, bytes, size);
    }
    cntrl::midi::Bridge::Delivery patch_delivery(unsigned owner) const override { return bridge.delivery(owner); }
    void cancel_patch(unsigned owner) override { bridge.cancel_owner(owner); }
    bool prepare_invocation(cntrl::PatchExecutor &invocation) override {
        if (!bridge.retain_owner(invocation.owner())) return false;
        if (!retain_owner_state(&invocation, invocation.owner())) {
            bridge.release_owner(invocation.owner());
            return false;
        }
        activate_owner_state(&invocation, invocation.owner());
        return true;
    }
    void release_invocation(cntrl::PatchExecutor &invocation) override {
        release_owner_state(&invocation);
        bridge.release_owner(invocation.owner());
    }
    bool prepare_message(cntrl::PatchExecutor &invocation, const char *name, const uint8_t *bytes, unsigned size) override {
        return reserve_owner_stream(&invocation, invocation.owner(), midi_outputs().find(name)->route, bytes, size);
    }
    bool write_packet(unsigned, const cntrl::midi::Packet &packet) override {
        if (!writable) return false;
        wire.insert(wire.end(), packet.bytes, packet.bytes + packet.size());
        return true;
    }
    void value_event(const cntrl::Document &document, unsigned node, const uint8_t *source, int result) override {
        if (!source && document.node(node)[0] == 22) mutations.push_back(result);
    }
    void error(const char *message) override { last_error = message; }
    void cc(uint8_t controller, uint8_t value) { assert(submit(0, {11, {0xb0, controller, value}})); }
    void program(uint8_t value) { assert(submit(0, {12, {0xc0, value, 0}})); }
    void service() { bridge.service(*this, ++now); }
};

unsigned node(const cntrl::Document &document, const char *name) {
    const int result = document.named_patch(name);
    assert(result >= 0);
    return unsigned(result);
}

void run(Board &board, const cntrl::Document &document, const char *name) {
    cntrl::PatchExecutor executor(board, board, board, 0);
    assert(executor.start(document, node(document, name)));
    for (unsigned i = 0; i < 80 && executor.busy(); ++i) {
        executor.tick(board.now);
        board.service();
    }
    assert(executor.status() == cntrl::PatchExecutor::Status::completed);
}

void test_relative_changes_follow_the_wire(const cntrl::Document &document) {
    Board board;
    run(board, document, "louder");
    assert(board.wire.empty() && board.last_error.find("unknown value") != std::string::npos);
    run(board, document, "fallback");
    assert((board.wire == Bytes{0xb0, 7, 75}));
    board.cc(7, 83);
    run(board, document, "louder");
    assert(board.wire.back() == 88);
    board.cc(7, 108);
    run(board, document, "louder");
    assert(board.wire.back() == 110);
    board.cc(7, 112);
    board.wire.clear();
    run(board, document, "louder");
    assert(board.wire.empty());
    board.cc(7, 21);
    run(board, document, "quieter");
    assert(board.wire.back() == 20);
    board.wire.clear();
    run(board, document, "quieter");
    assert(board.wire.empty());

    board.cc(7, 70);
    board.wire.clear();
    cntrl::PatchExecutor first(board, board, board, 1), second(board, board, board, 2);
    const auto louder = node(document, "louder");
    assert(first.start(document, louder));
    assert(second.start(document, louder));
    board.writable = false;
    first.tick();
    second.tick();
    board.service();
    assert(board.wire.empty() && board.midi_state()->value(0, 0, 7) == 70);
    board.writable = true;
    for (unsigned i = 0; i < 10 && (first.busy() || second.busy()); ++i) {
        first.tick();
        second.tick();
        board.service();
    }
    assert((board.wire == Bytes{0xb0, 7, 75, 0xb0, 7, 80}));
    assert(first.status() == cntrl::PatchExecutor::Status::completed);
    assert(second.status() == cntrl::PatchExecutor::Status::completed);
}

void test_conditions_share_values_counters_and_midi_state(const cntrl::Document &document) {
    Board board;
    run(board, document, "restore");
    assert(board.wire.back() == 80);
    board.cc(7, 88);
    run(board, document, "remember");
    assert(board.mutations.back() == 88);
    board.cc(7, 110);
    run(board, document, "restore");
    assert(board.wire.back() == 88);
    board.cc(7, 110);
    run(board, document, "remember");
    run(board, document, "restore");
    assert(board.wire.back() == 100);

    board.cc(7, 42);
    run(board, document, "catch_up");
    assert(board.wire.back() == 95);
    assert(!board.counters.state(document.setup_identity(), 0));
    board.cc(7, 100);
    board.wire.clear();
    run(board, document, "catch_up");
    assert(board.wire.empty());

    board.program(0);
    board.wire.clear();
    const auto mutations = board.mutations.size();
    run(board, document, "unknown");
    assert(board.wire.empty() && board.mutations.size() == mutations);
    run(board, document, "known");
    assert(board.mutations.back() == 0);
    board.cc(7, 0);
    run(board, document, "known");
    assert(board.mutations.back() == 1);
    run(board, document, "remember");
    run(board, document, "restore");
    assert(board.wire.back() == 0);

    cntrl::Controller controller(board, board, board);
    controller.activate(document);
    run(board, document, "restore");
    assert(board.wire.back() == 80);
}

void test_paired_controller_and_program_reads(const cntrl::Document &document) {
    Board board;
    board.cc(1, 1);
    board.wire.clear();
    run(board, document, "pair");
    assert(board.wire.empty());
    board.cc(33, 125);
    board.wire.clear();
    run(board, document, "pair");
    assert((board.wire == Bytes{0xb0, 1, 2, 0xb0, 33, 2}));

    board.program(127);
    board.wire.clear();
    run(board, document, "current_program");
    assert((board.wire == Bytes{0xc0, 127}));
    board.wire.clear();
    run(board, document, "part");
    run(board, document, "part");
    assert((board.wire == Bytes{0xc0, 1, 0xc0, 0}));
}

void test_branch_stays_selected_while_reads_after_delay_are_live(const cntrl::Document &document) {
    Board board;
    board.cc(7, 42);
    cntrl::PatchExecutor executor(board, board, board, 0);
    assert(executor.start(document, node(document, "delayed_choice")));
    executor.tick();
    assert(executor.delaying());
    board.cc(7, 110);
    executor.tick(10);
    assert(board.mutations.empty());
    executor.tick(20);
    executor.tick(21);
    assert(executor.status() == cntrl::PatchExecutor::Status::completed);
    assert((board.mutations == std::vector<int>{110}));

    board.program(0);
    run(board, document, "unknown_or_true");
    assert(board.mutations.back() == 1 && board.last_error.empty());
}

void test_each_queued_trigger_retains_its_own_value(const cntrl::Document &document) {
    Board board;
    cntrl::Switches switches(board, board, board);
    switches.enter(document, 0);
    assert(switches.open());
    switches.button(1, true);
    for (unsigned i = 0; i < 10; ++i) switches.tick(i);
    switches.button(1, false);
    assert((board.mutations == std::vector<int>{1}));
    board.mutations.clear();
    assert(switches.midi_trigger(0, {11, {0xb0, 11, 42}}));
    switches.tick(11);
    assert(switches.midi_trigger(0, {11, {0xb0, 11, 74}}));
    assert(board.mutations.empty());
    for (unsigned i = 12; i < 80; ++i) {
        switches.tick(i);
        board.bridge.service(board, i);
    }
    assert((board.mutations == std::vector<int>{42, 74}));
    assert(board.wire.empty() && board.last_error.empty());
    switches.button(3, true);
    for (unsigned i = 80; i < 90; ++i) switches.tick(i);
    assert((board.mutations == std::vector<int>{42, 74, 2, 0}));
}

void test_browser_navigation_only_blocks_a_dependent_selection(const cntrl::Document &document) {
    Board board;
    cntrl::Controller controller(board, board, board);
    board.controller = &controller;
    assert(controller.activate(document));
    const auto selected = controller.selected_patch();
    cntrl::PatchExecutor executor(board, board, board, 0);
    assert(!executor.start(document, node(document, "ambiguous_selection")));
    assert(controller.selected_patch() == selected);
    assert(board.last_error.find("conditional navigation") != std::string::npos);
    run(board, document, "conditional_navigation");
    assert(controller.selected_patch() != selected);
}

void test_values_storage_isolated_and_fails_before_writes(const cntrl::Document &document) {
    Board board;
    const auto setup = document.setup_identity();
    const unsigned budget = cntrl::memory_budget, before = cntrl::memory_used;
    cntrl::memory_budget = before;
    assert(!board.values.prepare(document));
    assert(board.values.read(setup, 0, 80) == 80);
    cntrl::memory_budget = budget;
    assert(board.values.prepare(document));
    unsigned index = 0;
    while (index < document.value_count()
           && std::strcmp(reinterpret_cast<const char *>(document.value(index)), "saved")) ++index;
    assert(index < document.value_count());
    assert(board.values.write(setup, index, 90));
    assert(board.values.read(setup, index, 80) == 90);
    assert(board.values.read(setup ^ 1, index, 80) == 80);
    board.values.reset();
    assert(board.values.read(setup, index, 80) == 80);
    assert(cntrl::memory_used == before);
}
} // namespace

int main(int argc, char **argv) {
    assert(argc == 2);
    std::ifstream file(argv[1], std::ios::binary);
    const Bytes bytes(std::istreambuf_iterator<char>{file}, {});
    Board board;
    cntrl::Document document;
    assert(document.load(bytes.data(), unsigned(bytes.size()), board));
    test_relative_changes_follow_the_wire(document);
    test_conditions_share_values_counters_and_midi_state(document);
    test_paired_controller_and_program_reads(document);
    test_branch_stays_selected_while_reads_after_delay_are_live(document);
    test_each_queued_trigger_retains_its_own_value(document);
    test_browser_navigation_only_blocks_a_dependent_selection(document);
    test_values_storage_isolated_and_fails_before_writes(document);
}
