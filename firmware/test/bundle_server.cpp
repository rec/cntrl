#include "patch_hardware.h"
#include "storage.h"
#include "usb_peer.h"
#include "filesystem.h"
#include <cntrl/bundle_transfer.h>
#include <cntrl/state_history.h>
#include <cntrl/setup_files.h>
#include <cntrl/slot_storage.h>
#include <chrono>
#include <cntrl/file_transfer.h>
#include <cntrl/songs_transfer.h>
#include <cntrl/global_commands.h>
#include <cntrl/ui/languages.h>

struct Peer : TestPatchHardware, cntrl::SongResolver, cntrl::Replies {
    cntrl::UsbSession usb;
    cntrl::GlobalCommands *globals = nullptr;
    cntrl::GlobalSettings *global_store = nullptr;
    cntrl::ui::Languages *languages = nullptr;
    cntrl::LanguagePreparation prepare_language(const char *tag) override { return languages->prepare(tag); }
    void finish_language(bool commit) override { languages->finish(commit); }
    const cntrl::GlobalSettings::Values *global_values() const override { return global_store ? &global_store->values() : nullptr; }
    bool global_setting(unsigned field, uint32_t value, bool clear) override { return globals && globals->request(field, value, clear); }
    bool reply_ready() const override { return usb.reply_ready(); }
    bool send(const char *, const uint8_t *, unsigned) override { return true; }
    bool supports(const char *) const override { return true; }
    bool supports_trs_mode(unsigned jack, cntrl::midi::TrsMode mode) const override {
        return jack < 4 && mode <= cntrl::midi::TrsMode::aux;
    }
    bool supports_font(unsigned, unsigned) const override { return true; }
    unsigned switch_capacity() const override { return 5; }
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
    bool revision(const cntrl::SongSelection &, uint32_t &crc) override { crc = 1; return true; }
    bool activate(const cntrl::SongSelection &, const cntrl::SongContinuation &, bool) override { return false; }
    cntrl::SongExecution execution_status() const override { return cntrl::SongExecution::completed; }
    bool capture_source(const cntrl::Document *&) override { return false; }
    void reply(const char *text) override { usb.reply(text); }
    void data(const uint8_t *bytes, unsigned n) override { usb.data(bytes, n); }
};

int main(int argc, char **argv) {
    Peer peer;
    const auto root = argc > 1 ? std::filesystem::path(argv[1]) : std::filesystem::path(argv[0]).parent_path() /
        ("device-" + std::to_string(std::chrono::steady_clock::now().time_since_epoch().count()));
    std::filesystem::create_directories(root / "cntrl");
    TestFileSystem filesystem(root);
    cntrl::Deployment deployment(filesystem); assert(deployment.boot());
    TestFile setup_reader(filesystem), setup_writer(filesystem);
    cntrl::SetupFiles disk(filesystem, setup_reader, setup_writer); disk.ready = true;
    cntrl::BundledStorage storage(disk, peer);
    assert(storage.boot()); TestController controller(peer);
    cntrl::Documents documents(storage, peer, controller, peer);
    cntrl::BundleTransfer transfer(storage, documents, peer, peer);
    cntrl::GlobalSettings global_settings(filesystem); assert(global_settings.boot());
    cntrl::ui::Languages languages(filesystem); peer.languages = &languages; languages.boot(global_settings.values().language);
    documents.bind_globals(global_settings); documents.boot();
    cntrl::GlobalCommands global_commands(global_settings, documents, peer, peer); peer.globals = &global_commands; peer.global_store = &global_settings;
    TestFile reader(filesystem), writer(filesystem);
    cntrl::FileTransfer midi(filesystem, reader, writer, peer);
    TestFile source_reader(filesystem), source_writer(filesystem);
    cntrl::FileTransfer source(filesystem, source_reader, source_writer, peer, cntrl::FileTransfer::Namespace::source);
    TestFile language_reader(filesystem), language_writer(filesystem);
    cntrl::FileTransfer language(filesystem, language_reader, language_writer, peer, cntrl::FileTransfer::Namespace::language);
    TestFile song_writer(filesystem);
    cntrl::SlotStorage song_storage(filesystem, song_writer, 4, "/cntrl/songs", disk.ready);
    cntrl::Songs songs(song_storage, peer); assert(songs.boot());
    cntrl::SongsTransfer song_transfer(songs, peer);
    auto reload = [&](bool initialize_empty = false) {
        global_commands.cancel(); song_storage.close();
        if (!global_settings.boot() || !storage.boot() || !songs.boot(initialize_empty)) return false;
        languages.boot(global_settings.values().language);
        documents.bind_globals(global_settings); documents.boot();
        return !storage.setups().total_setup_ram() || documents.document().valid();
    };
    cntrl::StateHistory history(filesystem, deployment, &reload,
        [](void *ctx) { return (*static_cast<decltype(reload)*>(ctx))(); });
    documents.bind_history(history);
    char line[cntrl::usb_text_size] = {}; unsigned used = 0;
    return usb_peer(peer.usb, [&](uint8_t byte) {
        if (documents.busy()) { documents.receive(byte, 0); return; }
        if (byte == '\n') {
            line[used] = 0;
            if (!std::strcmp(line, "CNTRL MEMORY")) {
                char response[64]; std::snprintf(response, sizeof(response), "CNTRL MEMORY %u %u", peer.memory_capacity(), peer.memory_runtime());
                peer.reply(response);
            } else if (!std::strncmp(line, "CNTRL DEPLOY ", 13)) {
                unsigned long generation, bundle, library;
                if (!std::strcmp(line, "CNTRL DEPLOY STATUS")) {
                    char response[96];
                    std::snprintf(response, sizeof(response), "CNTRL DEPLOY %lu %u %u",
                        (unsigned long)deployment.root(), unsigned(deployment.pending()), unsigned(deployment.ready()));
                    peer.reply(response);
                } else if (std::sscanf(line, "CNTRL DEPLOY BEGIN %lx", &generation) == 1) {
                    peer.reply(deployment.begin(uint32_t(generation)) && reload(true) ? "CNTRL OK" : "CNTRL ERROR deployment-begin");
                } else if (std::sscanf(line, "CNTRL DEPLOY COMMIT %lx %lx", &bundle, &library) == 2) {
                    peer.reply(storage.bundle_crc() == bundle && songs.continuation().crc == library && deployment.commit()
                        ? "CNTRL OK" : "CNTRL ERROR deployment-commit");
                } else if (!std::strcmp(line, "CNTRL DEPLOY ABORT")) {
                    deployment.abort();
                    peer.reply(reload() ? "CNTRL OK" : "CNTRL ERROR deployment-recovery");
                } else peer.reply("CNTRL ERROR deployment");
            } else if (!global_commands.command(line, deployment.pending()) && !language.command(line, 0) && !song_transfer.command(line) && !source.command(line, 0) && !midi.command(line, 0) && !history.command(line, peer) && !transfer.command(line, 0)) {
                for (unsigned i = 0; i < used; ++i) documents.receive(uint8_t(line[i]), 0);
                documents.receive('\n', 0);
            }
            used = 0;
        } else if (used + 1 < sizeof(line)) line[used++] = char(byte);
    }, [&]() { documents.tick(0); transfer.poll(0); midi.poll(0); source.poll(0); language.poll(0); songs.tick(); song_transfer.poll(0); global_commands.poll(controller.executor().busy()); },
       [&]() { return documents.accepts_input() && !song_transfer.processing(); },
       [&]() { documents.cancel_transfer(); transfer.cancel(); midi.cancel(); source.cancel(); language.cancel(); global_commands.cancel(); song_transfer.cancel_transfer(); },
       [&](cntrl::UsbKind kind, const uint8_t *bytes, unsigned n) {
           if (kind == cntrl::UsbKind::bundle) transfer.data(bytes, n, 0);
           else if (kind == cntrl::UsbKind::midi_file) midi.data(bytes, n, 0);
           else if (kind == cntrl::UsbKind::source) source.data(bytes, n, 0);
           else if (kind == cntrl::UsbKind::language) language.data(bytes, n, 0);
           else if (kind == cntrl::UsbKind::songs) song_transfer.data(bytes, n, 0);
           else { assert(kind == cntrl::UsbKind::setup); documents.receive_data(bytes, n, 0); }
       });
}
