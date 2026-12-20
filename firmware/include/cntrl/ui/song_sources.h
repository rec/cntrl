#pragma once
#include "application.h"
#include <cntrl/patch_sources.h>

namespace cntrl::ui {
class SongSources : public cntrl::SongResolver, public cntrl::SongCapture {
public:
    SongSources(Hardware &hardware, PatchOutputs &outputs, PatchSources &sources, SetupTable &setups,
                Documents &documents, Application &application, Songs &songs, unsigned owner = 8)
        : executor(hardware, outputs, sources, owner), hardware_(hardware), outputs_(outputs), sources_(sources), setups_(setups),
          documents_(documents), application_(application), songs_(songs) {}
    cntrl::PatchExecutor executor;
    ~SongSources() override { executor.cancel(); }
    void tick(uint32_t now) {
        executor.tick(now);
        if (saving_learned_ && !songs_.busy()) {
            saving_learned_ = false;
            cancel_scene_learn();
        }
        if (embedded_.data && !executor.busy()) {
            embedded_.clear(); embedded_document_ = cntrl::Document();
        }
    }
    const cntrl::SongContinuation &context() const { return context_; }
    void clear_song_midi_streams() override { outputs_.select_song_midi_streams(nullptr, midi::Streams::system_scope); }
    midi::Bridge::Delivery leave() override { return outputs_.prepare_leave(executor); }
    void recalled() override { application_.controller().cancel_gesture(); }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(song_sources_capture)
#endif
    bool capture(cntrl::Song &song, bool reference) override {
        const auto &d = documents_.document();
        if (!d.valid() || !application_.layout.controllers() || !d.patches() || documents_.busy() || documents_.dirty() || application_.patch_pending()) return false;
        unsigned index = application_.controller().selected_patch();
        const uint8_t *p = d.patch(index);
        std::snprintf(song.name, 64, "%s", reinterpret_cast<const char *>(p + 12));
        std::snprintf(song.label, 64, "%s", song.name);
        song.node = d.browser_root(index);
        if (reference) {
            const char *key = nullptr;
            const uint8_t *node = d.node(song.node);
            if (node[0] == 6 && cntrl::u16(node + 4) == 65535) key = reinterpret_cast<const char *>(node + 6);
            for (unsigned i = 0; !key && i < d.named_patches(); ++i)
                if (cntrl::u16(d.named_patch(i) + 64) == song.node) key = reinterpret_cast<const char *>(d.named_patch(i));
            if (!key) return false;
            std::snprintf(song.document, 64, "%s", documents_.selected());
            std::snprintf(song.key, 64, "%s", key); song.source = 0xffffffff;
        } else song.source = 0xfffffffe;
        return true;
    }
    bool capture_source(const cntrl::Document *&source) override {
        if (documents_.busy() || documents_.dirty() || application_.busy() || songs_.executing()) return false;
        source = &documents_.document(); return source->valid();
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(song_sources_begin_scene_learn)
#endif
    bool begin_scene_learn(const char *song, unsigned after) override {
        cancel_scene_learn();
        const auto *din = hardware_.midi_outputs().find("din");
        if (!din || !din->input || songs_.busy() || songs_.executing()) return false;
        SongSelection step;
        if (song && !songs_.patch_at(song, after, step)) return false;
        if (song && !step.document[0]) {
            const unsigned size = songs_.source_size(step.source);
            if (!size || !learned_source_.resize(size)
                || !songs_.read_source(step.source, 0, learned_source_.data, size)
                || !learned_document_.load(learned_source_.data, size, hardware_)) {
                cancel_scene_learn();
                return false;
            }
            if (learned_document_.mappings()) {
                learn_input_ = din->route;
                return true;
            }
        }
        const auto &active = documents_.document();
        if (active.valid() && active.mappings() && learned_source_.resize(active.length())) {
            std::memcpy(learned_source_.data, active.data(), active.length());
            if (learned_document_.load(learned_source_.data, learned_source_.size, hardware_)) {
                std::strcpy(learned_setup_, documents_.selected());
                learn_input_ = din->route;
                return true;
            }
        }
        cancel_scene_learn();
        return false;
    }
    bool scene_midi(unsigned input, unsigned cable, const midi::Packet &packet) {
        if (input == learn_input_ && !cable && !learned_label_[0])
            capture_scene_message(packet);
        return packet.cin == 12 && application_.program_scene(input, packet);
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(song_sources_learned_scene)
#endif
    const char *learned_scene() const override { return learned_label_; }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(song_sources_insert_learned_scene)
#endif
    bool insert_learned_scene(const char *song, unsigned after) override {
        return save_learned_song(song, &after);
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(song_sources_create_learned_song)
#endif
    bool create_learned_song(const char *song) override {
        if (!*song || songs_.song(song)) return false;
        return save_learned_song(song, nullptr);
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(song_sources_save_learned_browser_patch)
#endif
    bool save_learned_browser_patch(unsigned list, const char *name, uint32_t now) override {
        const auto &active = documents_.document();
        if (!learned_label_[0] || saving_learned_ || !active.valid()
            || std::strcmp(documents_.selected(), learned_setup_)
            || active.length() != learned_document_.length()
            || std::memcmp(active.data(), learned_document_.data(), active.length())) return false;
        if (!documents_.edit_add_browser_program(list, name, learned_label_, learned_program())) return false;
        cancel_scene_learn();
        if (documents_.edit_save(now)) return true;
        documents_.edit_cancel();
        return false;
    }
private:
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(song_sources_save_learned_song)
#endif
    bool save_learned_song(const char *song, const unsigned *after) {
        if (!learned_label_[0] || saving_learned_) return false;
        SongSelection selection;
        selection.source = 0xfffffffe;
        selection.node = learned_document_.nodes();
        std::snprintf(selection.label, sizeof(selection.label), "%s", learned_label_);
        if (!append_learned_program(learned_source_, learned_document_, learned_program())
            || !learned_document_.load(learned_source_.data, learned_source_.size, hardware_)) return false;
        if (!(after ? songs_.insert_patch(song, *after, selection, &learned_document_)
                    : songs_.save_song(song, selection, &learned_document_))) return false;
        saving_learned_ = true;
        learn_input_ = midi::no_port;
        return true;
    }
public:
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(song_sources_cancel_scene_learn)
#endif
    void cancel_scene_learn() override {
        if (saving_learned_) return;
        learn_input_ = midi::no_port;
        learned_label_[0] = 0;
        learned_setup_[0] = 0;
        for (auto &bank : learned_banks_) bank = {};
        learned_document_ = Document();
        learned_source_.clear();
    }
private:
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(song_sources_capture_scene_message)
#endif
    void capture_scene_message(const midi::Packet &packet) {
        auto &bank = learned_banks_[packet.bytes[0] & 15];
        if (packet.cin == 11) {
            if (packet.bytes[1] == 0) bank.msb = packet.bytes[2];
            else if (packet.bytes[1] == 32) bank.lsb = packet.bytes[2];
            return;
        }
        if (packet.cin != 12) return;
        unsigned match = learned_document_.mappings();
        for (unsigned i = 0; i < learned_document_.mappings(); ++i) {
            const auto *mapping = learned_document_.mapping(i);
            if (learned_document_.instrument(u16(mapping))[64] != (packet.bytes[0] & 15)
                || mapping[6] != bank.msb || mapping[7] != bank.lsb) continue;
            if (match != learned_document_.mappings()) { bank = {}; return; }
            match = i;
        }
        bank = {};
        if (match == learned_document_.mappings()) return;
        learned_mapping_ = match;
        learned_program_ = packet.bytes[1];
        std::snprintf(learned_label_, sizeof(learned_label_), "Bank %lu / PC %u",
                      (unsigned long)u32(learned_document_.mapping(match) + 2), unsigned(learned_program_) + 1);
    }
public:
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(song_sources_revision)
#endif
    bool revision(const cntrl::SongSelection &song, uint32_t &crc) override {
        sources_.begin();
        const cntrl::Document *source = nullptr;
        int index = setups_.index(song.document);
        bool valid = song.document[0] && index >= 0 && sources_.acquire(uint16_t(index), source, crc);
        sources_.end(); return valid;
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(song_sources_activate)
#endif
    bool activate(const cntrl::SongSelection &song, const cntrl::SongContinuation &context, bool resume) override {
        if (application_.busy() || executor.busy() || documents_.busy() || documents_.dirty()) return false;
        embedded_.clear();
        sources_.begin();
        const cntrl::Document *source = nullptr;
        unsigned node = song.node;
        uint32_t revision = 0;
        bool valid = false;
        if (song.document[0]) {
            int index = setups_.index(song.document);
            valid = index >= 0 && sources_.acquire(uint16_t(index), source, revision);
            if (valid) {
                int root = source->named_patch(song.key);
                valid = root >= 0; node = valid ? unsigned(root) : 0;
            }
        } else {
            unsigned size = songs_.source_size(song.source);
            if (size && embedded_.resize(size) && songs_.read_source(song.source, 0, embedded_.data, size)
                && embedded_document_.load(embedded_.data, size, hardware_)) {
                source = &embedded_document_; valid = true;
            }
        }
        context_ = context;
        if (valid) {
            MemoryBuffer scope_bytes;
            Document scope_document;
            unsigned size = songs_.source_size(0);
            const Document *scope_source = song.source == 0 && !song.document[0] ? source : nullptr;
            const auto *current_song = songs_.song(context.song);
            unsigned song_bindings = current_song ? current_song->bindings : ~0u;
            if (!scope_source && size) {
                if (!scope_bytes.resize(size) || !songs_.read_source(0, 0, scope_bytes.data, size)
                    || !scope_document.load(scope_bytes.data, size, hardware_)) { sources_.end(); return false; }
                scope_source = &scope_document;
            }
            if (scope_source && song_bindings == ~0u && scope_source->binding_scope(0) < 0) scope_source = nullptr;
            if (!scope_source && song_bindings != ~0u) { sources_.end(); return false; }
            auto previous = application_.controller().navigation();
            if (!resume) application_.controller().external_selection();
            valid = resume ? node == context.node && executor.resume(*source, node, context.completed, context.sources_crc)
                           : executor.start(*source, node, false, false, true);
            if (valid) valid = outputs_.binding_context(scope_source, song_bindings);
            const bool entering = context.caller == 1 && (resume || songs_.boundary());
            if (valid && entering && song_bindings != ~0u) {
                unsigned scope;
                valid = scope_source->stream_scope(song_bindings, scope)
                    && outputs_.select_song_midi_streams(scope_source, scope);
            }
            if (valid && !resume) valid = outputs_.select_midi_streams(*source, node);
            if (!valid) {
                executor.cancel();
                if (entering) clear_song_midi_streams();
            }
            if (!valid && !resume) application_.controller().navigation(previous);
        }
        sources_.end(); return valid;
    }
    cntrl::SongExecution execution_status() const override {
        switch (executor.status()) {
        case cntrl::PatchExecutor::Status::pending: return cntrl::SongExecution::pending;
        case cntrl::PatchExecutor::Status::failed: return cntrl::SongExecution::failed;
        case cntrl::PatchExecutor::Status::unknown: return cntrl::SongExecution::unknown;
        case cntrl::PatchExecutor::Status::suspended: return cntrl::SongExecution::suspended;
        default: return cntrl::SongExecution::completed;
        }
    }
private:
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(song_sources_learned_program)
#endif
    LearnedProgram learned_program() const {
        const auto *mapping = learned_document_.mapping(learned_mapping_);
        return {u16(mapping), u32(mapping + 2), learned_program_, mapping[6], mapping[7]};
    }
    Hardware &hardware_;
    PatchOutputs &outputs_;
    PatchSources &sources_;
    SetupTable &setups_;
    Documents &documents_;
    Application &application_;
    Songs &songs_;
    cntrl::SongContinuation context_;
    cntrl::Document embedded_document_;
    cntrl::MemoryBuffer embedded_;
    cntrl::Document learned_document_;
    cntrl::MemoryBuffer learned_source_;
    struct BankSelect { uint8_t msb = 255, lsb = 255; } learned_banks_[16];
    unsigned learn_input_ = midi::no_port, learned_mapping_ = 0;
    uint8_t learned_program_ = 0;
    char learned_label_[32] = {};
    char learned_setup_[64] = {};
    bool saving_learned_ = false;
};
} // namespace cntrl::ui
