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
        if (!songs_.patch_at(song, after, step)) return false;
        if (!step.document[0]) {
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
                learn_input_ = din->route;
                return true;
            }
        }
        cancel_scene_learn();
        return false;
    }
    void scene_midi(unsigned input, unsigned cable, const midi::Packet &packet) {
        if (input != learn_input_ || cable || learned_label_[0]) return;
        capture_scene_message(packet);
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(song_sources_learned_scene)
#endif
    const char *learned_scene() const override { return learned_label_; }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(song_sources_insert_learned_scene)
#endif
    bool insert_learned_scene(const char *song, unsigned after) override {
        if (!learned_label_[0] || saving_learned_) return false;
        SongSelection selection;
        selection.source = 0xfffffffe;
        selection.node = learned_document_.nodes();
        std::snprintf(selection.label, sizeof(selection.label), "%s", learned_label_);
        if (!append_learned_program() || !songs_.insert_patch(song, after, selection, &learned_document_)) return false;
        saving_learned_ = true;
        learn_input_ = midi::no_port;
        return true;
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(song_sources_cancel_scene_learn)
#endif
    void cancel_scene_learn() override {
        if (saving_learned_) return;
        learn_input_ = midi::no_port;
        learned_label_[0] = 0;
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
    CNTRL_FLASH_ROUTINE(song_sources_append_learned_program)
#endif
    bool append_learned_program() {
        // Embed the new program in a copy of the mapping's source document.
        // Appending preserves every existing node index and the song wire format.
        const auto &doc = learned_document_;
        const unsigned count = doc.nodes();
        if (count >= 65535) return false;
        const auto *mapping = doc.mapping(learned_mapping_);
        uint8_t node[] = {1, 0, 11, 0, mapping[0], mapping[1], learned_program_,
                          mapping[6], mapping[7], 255, 255, mapping[2], mapping[3], mapping[4], mapping[5]};
        const unsigned graph = doc.graph_metadata(), display = doc.display_metadata();
        const unsigned length = doc.length(), core = doc.core_offset(), core_size = doc.core_length();
        const auto *pickup = doc.pickup_record();
        const unsigned pickup_offset = pickup ? unsigned(pickup - doc.data()) : 0;
        const unsigned added = 4 + sizeof(node) + unsigned(bool(pickup));
        if (length > binary::maximum_payload - added || !learned_source_.resize(length + added)) return false;
        auto *bytes = learned_source_.data;
        const unsigned table_end = graph + 16 + 4 * count;
        std::memmove(bytes + display + 4 + sizeof(node), bytes + display, length - display);
        std::memmove(bytes + table_end + 4, bytes + table_end, display - table_end);
        for (unsigned i = 0; i < count; ++i) {
            auto *offset = bytes + graph + 16 + 4 * i;
            put32(offset, u32(offset) + 4);
        }
        put32(bytes + table_end, display - graph + 4);
        std::memcpy(bytes + display + 4, node, sizeof(node));
        put32(bytes + graph + 4, display - graph + 4 + sizeof(node));
        bytes[graph + 8] = uint8_t(count + 1); bytes[graph + 9] = uint8_t((count + 1) >> 8);
        if (pickup_offset) {
            const unsigned end = pickup_offset + 9 + count;
            std::memmove(bytes + end + 1, bytes + end, length + added - 1 - end);
            bytes[end] = 0; // Inherit pickup settings for the new node.
            bytes[pickup_offset + 4] = uint8_t(count + 1); bytes[pickup_offset + 5] = uint8_t((count + 1) >> 8);
        }
        put32(bytes + core + 8, core_size + added);
        if (core) {
            put32(bytes + 12, length + added - binary::header_size);
            put32(bytes + 24, core_size + added);
        }
        return binary::seal_setup(bytes, length + added)
            && learned_document_.load(bytes, length + added, hardware_);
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
    bool saving_learned_ = false;
};
} // namespace cntrl::ui
