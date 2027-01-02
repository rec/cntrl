#include <cntrl/deployment.h>
#include <cntrl/state_history.h>
#include <cntrl/state_transfer.h>
#include <cntrl/setup_names.h>
#include "filesystem.h"
#include <cassert>
#include <string>
#include <vector>

struct Faults : TestFileSystem {
    using TestFileSystem::TestFileSystem;
    int remaining = -1;
    bool sync_ok = true;
    bool hide_songs = false;
    bool make_directory(const char *path) override {
        return !exists(path) && TestFileSystem::make_directory(path);
    }
    bool exists(const char *path) override {
        return !(hide_songs && !std::strncmp(path, "/cntrl/songs/", 13)) && TestFileSystem::exists(path);
    }
    struct Handle : TestFile {
        Faults &owner;
        bool activation = false;
        explicit Handle(Faults &disk) : TestFile(disk), owner(disk) {}
        bool open(const char *path, cntrl::files::Mode mode) override {
            activation = std::strstr(path, "/deploy/") != nullptr;
            return TestFile::open(path, mode);
        }
        bool write(uint32_t offset, const uint8_t *data, unsigned n) override {
            if (!activation) return TestFile::write(offset, data, n);
            unsigned amount = owner.remaining < 0 ? n : std::min(n, unsigned(owner.remaining));
            if (amount && !TestFile::write(offset, data, amount)) return false;
            if (owner.remaining >= 0) owner.remaining -= int(amount);
            return amount == n;
        }
        bool sync() override { return TestFile::sync() && (!activation || owner.sync_ok); }
    };
    std::unique_ptr<cntrl::files::File> file() override { return std::unique_ptr<cntrl::files::File>(new (std::nothrow) Handle(*this)); }
};

int main(int argc, char **argv) {
    assert(argc == 2); cntrl::memory_budget = 1024 * 1024;
    Faults disk(argv[1]); cntrl::Deployment initial(disk);
    assert(initial.boot() && initial.root() == 0 && !initial.pending());
    assert(disk.make_directory("/cntrl/songs"));
    auto library = disk.file(); assert(library->open("/cntrl/songs/0.bin", cntrl::files::Mode::truncate));
    const uint8_t content[] = {'l', 'i', 'b'};
    assert(library->write(0, content, sizeof(content)) && library->sync()); library->close();
    assert(initial.prepare_runtime(true));
    assert(!initial.stores_complete(true, false));
    disk.hide_songs = true;
    cntrl::Deployment missing_library(disk); assert(!missing_library.boot() && !missing_library.ready());
    disk.hide_songs = false;
    assert(initial.begin(1));
    char path[224];
    assert(cntrl::persistent_path("/cntrl/setups/bundle/0.bin", path));
    assert(!std::strcmp(path, "/cntrl/generations/00000001/setups/bundle/0.bin"));
    for (const char *shared : {"/cntrl/midi/255-3.mid", "/cntrl/starts.toml", "/cntrl/fonts/123.cfont", "/cntrl/movies/123.bin"}) {
        assert(cntrl::persistent_path(shared, path) && !std::strcmp(path, shared));
    }
    // Losing power during staging must select the committed legacy root.
    cntrl::Deployment before_commit(disk);
    assert(before_commit.boot() && before_commit.root() == 0);
    assert(!before_commit.recover(1)); // An abandoned stage is not a recovery root.
    assert(before_commit.begin(2) && before_commit.commit() && before_commit.root() == 2);
    assert(!before_commit.begin(2)); // A retained generation is never overwritten.
    // Interrupt each byte of the inactive activation record.
    for (unsigned length = 0; length < 24; ++length) {
        cntrl::Deployment staged(disk); assert(staged.boot() && staged.root() == 2);
        assert(staged.begin(100 + length)); disk.remaining = int(length);
        assert(!staged.commit()); disk.remaining = -1;
        cntrl::Deployment reboot(disk); assert(reboot.boot() && reboot.root() == 2);
    }
    cntrl::Deployment failed_sync(disk); assert(failed_sync.boot());
    assert(failed_sync.begin(200)); disk.sync_ok = false;
    assert(!failed_sync.commit()); disk.sync_ok = true;
    cntrl::Deployment uncertain(disk);
    // A complete record may survive a failed sync acknowledgement. Either
    // complete generation is safe; never resume the partially staged one.
    assert(uncertain.boot() && (uncertain.root() == 2 || uncertain.root() == 200));
    assert(uncertain.begin(201)); uncertain.abort();
    assert(!uncertain.pending() && cntrl::persistent_root == uncertain.root());
    {
        auto raw = disk.file(); assert(raw->open("/cntrl/opaque.bin", cntrl::files::Mode::truncate));
        const uint8_t bytes[] = {'N', 'E', 'W', '!', 255};
        assert(raw->write(0, bytes, sizeof(bytes)) && raw->sync()); raw->close();
        struct Replies {
            std::string text; std::vector<uint8_t> bytes;
            void reply(const char *value) { text = value; }
            void data(const uint8_t *data, unsigned n) { bytes.assign(data, data + n); }
        } replies;
        cntrl::StateTransfer transfer(disk); char hex[128], command[192];
        cntrl::hex_text("/cntrl/opaque.bin", hex);
        std::snprintf(command, sizeof(command), "CNTRL STATE SIZE %s", hex);
        assert(transfer.command(command, replies) && replies.text == "CNTRL STATE 5");
        std::snprintf(command, sizeof(command), "CNTRL STATE READ %s 0", hex);
        assert(transfer.command(command, replies) && replies.bytes == std::vector<uint8_t>(bytes, bytes + 5));
        cntrl::hex_text("/cntrl/../private", hex);
        std::snprintf(command, sizeof(command), "CNTRL STATE SIZE %s", hex);
        assert(transfer.command(command, replies) && replies.text == "CNTRL ERROR state-path");
    }
    // An unsupported committed format requires recovery, rather than guessing.
    auto file = disk.file();
    assert(file->open("/cntrl/deploy/0.bin", cntrl::files::Mode::read));
    uint8_t record[24]; assert(file->read(0, record, 24)); file->close();
    cntrl::binary::write32(record + 4, 0xfffffffeu); record[12] = 3; record[13] = 0;
    cntrl::binary::write32(record + 16, cntrl::binary::crc(record, 16));
    assert(file->open("/cntrl/deploy/0.bin", cntrl::files::Mode::truncate));
    assert(file->write(0, record, 24) && file->sync()); file->close();
    cntrl::Deployment unsupported(disk); assert(!unsupported.boot() && !unsupported.ready());
    assert(unsupported.begin(300) && unsupported.pending());
    cntrl::Deployment interrupted_recovery(disk);
    assert(!interrupted_recovery.boot() && !interrupted_recovery.ready());
    unsupported.abort(); assert(!unsupported.ready());
    assert(unsupported.recover(2) && unsupported.pending() && unsupported.commit());
    cntrl::Deployment repaired(disk); assert(repaired.boot() && repaired.root() == 2);
    assert(!repaired.prepare_runtime(false) && !repaired.ready());

    Faults card(std::filesystem::path(argv[1]) / "history");
    cntrl::Deployment deployment(card);
    assert(deployment.boot());
    assert(card.make_directory("/cntrl/setups/bundle"));
    assert(card.make_directory("/cntrl/selection"));
    assert(card.make_directory("/cntrl/songs"));
    assert(card.make_directory("/cntrl/global"));
    assert(card.make_directory("/cntrl/languages"));
    auto write = [&](const char *name, uint8_t value) {
        auto slot = card.file();
        assert(slot->open(name, cntrl::files::Mode::truncate));
        assert(slot->write(0, &value, 1) && slot->sync());
    };
    auto populate = [&](uint8_t value) {
        for (auto path : {"/cntrl/setups/bundle/0.bin", "/cntrl/selection/0.bin",
                          "/cntrl/songs/0.bin", "/cntrl/global/0.bin", "/cntrl/languages/fr.bin"})
            write(path, value);
    };
    populate(1);
    assert(deployment.prepare_runtime(true));
    bool reject = false;
    cntrl::StateHistory history(card, deployment, &reject, [](void *ctx) {
        bool &fail = *static_cast<bool *>(ctx);
        if (!fail) return true;
        fail = false; return false;
    });
    assert(history.save("First", 123));
    cntrl::Revision revision;
    assert(history.next(UINT64_MAX, revision) && revision.number == 1 && revision.modified == 123);
    assert(!std::strcmp(revision.label, "First"));
    populate(2);
    cntrl::StateComparison diff;
    assert(history.compare(1, diff) && diff.setups && diff.songs && diff.selection && diff.languages && diff.preferences);
    assert(history.restore(1, 456));
    assert(history.compare(1, diff) && !diff.setups && !diff.songs && !diff.selection && !diff.languages && !diff.preferences);
    assert(history.next(UINT64_MAX, revision) && revision.number == 2 && revision.modified == 456);
    assert(!std::strcmp(revision.label, "Before restore"));
    cntrl::Deployment reboot(card);
    assert(reboot.boot() && reboot.root() == deployment.root());
    reject = true;
    assert(!history.restore(2) && !deployment.pending() && history.compare(1, diff) && !diff.songs);
    card.remaining = 5;
    assert(!history.restore(2) && reboot.boot() && reboot.root() == deployment.root());
    card.remaining = -1;
    assert(history.restore(2) && history.compare(2, diff) && !diff.songs);
    write("/cntrl/states/0000000000000001.rev", 0);
    assert(!history.restore(1) && history.compare(2, diff) && !diff.songs);
    assert(history.erase(1) && history.erase(0));
    assert(history.next(UINT64_MAX, revision) && !revision.number);
    assert(history.save("New", 789) && history.next(UINT64_MAX, revision) && revision.number == 6);
}
