#include <cntrl/setup_table.h>
#include <cntrl/bundled_storage.h>
#include <cntrl/patch_sources.h>
#include "patch_hardware.h"
#include "storage.h"
#include <fstream>
#include <iterator>
#include <vector>

struct Board : TestPatchHardware, cntrl::Replies {
    unsigned sent = 0;
    bool locked = false, handoff_ready = true;
    unsigned handoffs = 0;
    bool configuration_locked() const override { return locked; }
    bool output_idle() const override { return handoff_ready; }
    bool configuration_handoff() override { ++handoffs; return handoff_ready; }
    void reply(const char *) override {}
    void data(const uint8_t *, unsigned) override { assert(false); }
    bool send(const char *, const uint8_t *, unsigned) override { ++sent; return true; }
    bool supports(const char *) const override { return true; }
    bool supports_font(unsigned, unsigned) const override { return true; }
    unsigned display_width() const override { return 160; }
    unsigned display_height() const override { return 128; }
    unsigned display_count() const override { return 3; }
    const char *control_label(cntrl::ControlRole role) const override {
        const char *labels[] = {"A", "B", "C", "D", "E", "F"}; return labels[unsigned(role)];
    }
    void show(unsigned, const cntrl::Pane &) override {}
    void set_brightness(uint8_t, bool = false) override {}
    void set_splash(bool, uint32_t) override {}
    void error(const char *) override {}
};


struct File : cntrl::SetupBundleFile {
    std::vector<uint8_t> bytes;
    unsigned reads = 0;
    explicit File(const char *path) {
        std::ifstream input(path, std::ios::binary);
        bytes.assign(std::istreambuf_iterator<char>(input), {});
    }
    uint32_t size() const override { return uint32_t(bytes.size()); }
    bool read(uint32_t offset, uint8_t *data, unsigned length) override {
        ++reads;
        if (offset > size() || length > size() - offset) return false;
        std::memcpy(data, bytes.data() + offset, length); return true;
    }
};

void upload(cntrl::BundledStorage &storage, File &file) {
    assert(storage.upload_begin(file.size(), cntrl::checksum(file.bytes.data(), file.size()), 1));
    for (unsigned offset = 0; offset < file.size();) {
        unsigned n = std::min(128u, file.size() - offset);
        assert(storage.upload_write(file.bytes.data() + offset, n)); offset += n;
    }
    assert(storage.upload_finish());
}

void test_saving_and_history(File &file, Board &board) {
    TestStorage disk;
    cntrl::BundledStorage storage(disk, board);
    assert(storage.boot()); upload(storage, file);
    TestController controller(board);
    cntrl::Documents documents(storage, board, controller, board);
    documents.boot();
    assert(!std::strcmp(documents.selected(), "a") && documents.document().brightness() == 100);
    const auto &before = documents.document();
    const unsigned tail = before.core_offset() + before.core_length();
    std::vector<uint8_t> metadata(before.data() + tail, before.data() + before.length());
    assert(documents.edit_begin() && documents.edit_instrument_channel(0, 5) && documents.edit_save(0));
    for (unsigned i = 0; i < 10000 && documents.busy(); ++i) documents.tick(i);
    assert(!documents.busy() && !documents.dirty() && documents.document().instrument(0)[64] == 4);
    const auto &after = documents.document();
    assert(after.length() - after.core_offset() - after.core_length() == metadata.size());
    assert(std::equal(metadata.begin(), metadata.end(), after.data() + after.core_offset() + after.core_length()));
    cntrl::binary::View original;
    assert(cntrl::binary::open(file.bytes.data(), file.size(), cntrl::binary::Kind::bundle, original));
    unsigned extension = original.offset + original.length;
    std::vector<uint8_t> saved(storage.bundle_size());
    assert(storage.bundle_read(0, saved.data(), unsigned(saved.size())));
    cntrl::binary::View edited;
    assert(cntrl::binary::open(saved.data(), unsigned(saved.size()), cntrl::binary::Kind::bundle, edited));
    assert(saved.size() - edited.offset - edited.length == file.size() - extension);
    assert(std::equal(file.bytes.begin() + extension, file.bytes.end(), saved.begin() + edited.offset + edited.length));
    assert(documents.history_restore("a", 1, 0));
    for (unsigned i = 0; i < 10000 && documents.busy(); ++i) documents.tick(i);
    assert(!documents.busy() && documents.document().instrument(0)[64] == 0);
    assert(documents.select("b") && documents.document().brightness() == 101);
    board.locked = true; board.handoff_ready = false;
    const auto handoffs = board.handoffs;
    assert(documents.select("a") && documents.busy());
    for (unsigned i = 0; i < 4; ++i) documents.tick(i);
    assert(board.handoffs > handoffs && !std::strcmp(documents.selected(), "b"));
    board.handoff_ready = true;
    documents.tick(5);
    assert(!documents.busy() && !std::strcmp(documents.selected(), "a"));
    board.locked = false;
    const auto *pinned = storage.setups().get(0); storage.setups().pin(0);
    assert(storage.upload_begin(file.size(), cntrl::checksum(file.bytes.data(), file.size()), 2));
    assert(storage.upload_write(file.bytes.data(), file.size()));
    assert(!storage.upload_finish());
    assert(storage.setups().get(0) == pinned);
    storage.setups().unpin(0);
    // A partially written replacement must leave the previous bundle bootable.
    disk.remaining = 110;
    assert(storage.upload_begin(file.size(), cntrl::checksum(file.bytes.data(), file.size()), 2));
    assert(!storage.upload_write(file.bytes.data(), file.size())); storage.upload_cancel();
    disk.remaining = -1;
    cntrl::BundledStorage rebooted(disk, board);
    assert(rebooted.boot());
    assert(rebooted.setups().get(0)->brightness() == 100);
}

void test_history_after_reindex(File &first, File &second, Board &board) {
    TestStorage disk; cntrl::BundledStorage storage(disk, board);
    assert(storage.boot()); upload(storage, first);
    TestController controller(board); cntrl::Documents documents(storage, board, controller, board);
    documents.boot();
    assert(documents.history_save("a", "before-table-change"));
    for (unsigned i = 0; i < 10000 && documents.busy(); ++i) documents.tick(i);
    assert(!documents.busy()); upload(storage, second); documents.boot();
    assert(documents.history_restore("a", 1, 0));
    for (unsigned i = 0; i < 10000 && documents.busy(); ++i) documents.tick(i);
    assert(!documents.busy());
    const auto &document = documents.document(); int root = document.named_patch("borrowed");
    assert(root >= 0 && document.node(unsigned(root))[0] == 6);
    assert(cntrl::u16(document.node(unsigned(root)) + 4) == 2);
    cntrl::StoredPatchSources sources(storage.setups());
    cntrl::PatchExecutor executor(board, board, sources, 0);
    assert(executor.start(document, unsigned(root)));
    for (unsigned i = 0; i < 100 && executor.busy(); ++i) executor.tick(i);
    assert(executor.status() == cntrl::PatchExecutor::Status::completed);
    // An old captured source must not reinterpret index 1 as the new setup 'a'.
    cntrl::binary::View view;
    assert(cntrl::binary::open(first.bytes.data(), first.size(), cntrl::binary::Kind::bundle, view));
    unsigned start = view.offset + 40 + 2 * 76 + 6, length = cntrl::u32(first.bytes.data() + view.offset + 40 + 64);
    cntrl::Document stale; assert(stale.load(first.bytes.data() + start, length, board));
    cntrl::PatchExecutor blocked(board, board, sources, 1); unsigned sent = board.sent;
    assert(!blocked.start(stale, unsigned(stale.named_patch("borrowed"))));
    assert(board.sent == sent);
}

int main(int argc, char **argv) {
    assert(argc == 3 || argc == 4);
    Board board; File file(argv[1]); cntrl::SetupTable table;
    if (argc == 4) { File second(argv[3]); test_history_after_reindex(file, second, board); return 0; }
    {
        File incompatible(argv[1]); cntrl::SetupTable rejected;
        cntrl::put32(incompatible.bytes.data() + 36, cntrl::u32(incompatible.bytes.data() + 36) + 1);
        assert(!rejected.open(incompatible, board));
    }
    {
        struct DifferentRuntime : Board {
            unsigned memory_runtime() const override { return Board::memory_runtime() + 1; }
        } changed;
        assert(changed.memory_capacity() == board.memory_capacity());
        File same_capacity(argv[1]); cntrl::SetupTable rejected;
        assert(!rejected.open(same_capacity, changed));
    }
    test_saving_and_history(file, board);
    unsigned initial_budget = cntrl::memory_budget;
    assert(cntrl::memory_used == 0);
    cntrl::binary::View view;
    assert(cntrl::binary::open(file.bytes.data(), file.size(), cntrl::binary::Kind::bundle, view));
    unsigned setup_length = cntrl::u32(file.bytes.data() + view.offset + 40 + 64);
    if (argv[2][0] == '0') {
        cntrl::memory_peak = cntrl::memory_used;
        assert(table.open(file, board));
        // A roomy heap must not override the bundle's active-resource reserve.
        const unsigned allowance = cntrl::u32(file.bytes.data() + view.offset + 36);
        assert(!table.all_resident() && table.resident_bytes() == 2 * setup_length);
        assert(table.resident_bytes() <= allowance);
        // On-demand sources still use actual checked allocation admission.
        // The initial prefill allowance is not a permanent cap on get().
        assert(table.get(2) && table.resident_bytes() == 3 * setup_length);
        assert(table.resident_bytes() > allowance);
        const unsigned metadata = cntrl::memory_used - table.resident_bytes();
        const unsigned validation_slack = cntrl::memory_peak - cntrl::memory_used;
        table.clear();
        cntrl::memory_budget = 2 * unsigned(cntrl::memory_charge(setup_length)) + metadata + validation_slack;
    }
    assert(table.open(file, board));
    assert(cntrl::memory_used >= table.resident_bytes());
    cntrl::MemoryBuffer competing;
    assert(!competing.resize(cntrl::memory_budget - cntrl::memory_used + 1));
    assert(table.count() == 3 && table.index("B") == 1 && table.index("missing") == -1);
    assert(!std::strcmp(table.name(0), "a") && !std::strcmp(table.name(2), "c"));
    assert(table.all_resident() == (argv[2][0] == '1'));
    const auto *first = table.get(0); assert(first && first->brightness() == 100);
    unsigned length = first->length(), reads = file.reads;
    assert(table.get(0) == first && file.reads == reads);
    table.pin(0);
    if (table.all_resident()) {
        assert(table.total_setup_ram() == table.resident_bytes());
        assert(table.get(1)->brightness() == 101 && table.get(2)->brightness() == 102);
        assert(file.reads == reads);
    } else {
        assert(table.total_free_ram2() >= 2 * length);
        assert(table.resident_bytes() == 2 * length);
        assert(table.get(2)->brightness() == 102 && file.reads > reads);
        assert(table.get(0) == first); // Eviction did not invalidate a pinned view.
        table.pin(2); reads = file.reads;
        assert(!table.get(1) && file.reads == reads); // No evictable entry fits.
        table.unpin(0);
        assert(table.get(1)->brightness() == 101 && file.reads > reads);
        table.unpin(2);
        assert(table.resident_bytes() <= table.total_free_ram2());
        table.clear();
        assert(cntrl::memory_used == 0);
        cntrl::memory_budget = initial_budget;
        return 0;
    }
    table.unpin(0);
    table.clear();
    assert(cntrl::memory_used == 0);
    cntrl::memory_budget = initial_budget;
}
