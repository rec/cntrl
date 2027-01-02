#pragma once
#include "ui/messages.h"
#include <cntrl/usb_config.h>
#include "controller.h"
#include "program_edit.h"
#include "setup_names.h"
#include "state_history.h"

namespace cntrl {
struct Replies {
    virtual ~Replies() = default;
    virtual bool reply_ready() const { return true; }
    virtual void reply(const char *text) = 0;
    virtual void data(const uint8_t *bytes, unsigned length) = 0;
};

class Documents {
    friend class Songs;
public:
    Documents(SetupStorage &storage, Hardware &hardware, Controller &controller, Replies &replies, GlobalSettings *globals = nullptr)
        : storage_(storage), hardware_(hardware), controller_(controller), replies_(replies), globals_(globals) {}
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(documents_boot)
#endif
    void boot() {
        empty();
        if (globals_ && !globals_->ready()) { std::strcpy(boot_error_, "global-settings-invalid"); return; }
        if (!storage_.available()) { std::strcpy(boot_error_, "storage-unavailable"); return; }
        int stored = read_selection();
        if (stored < 0) { std::strcpy(boot_error_, "selection-record-invalid"); return; }
        if (stored && selected_[0]) {
            if (!select(selected_)) std::strcpy(boot_error_, "selected-setup-invalid");
        } else if (!stored) {
            char first[64];
            if (next_valid("", first)) {
                if (!select(first)) std::strcpy(boot_error_, "selection-write");
            } else if (present_ && !generation_) std::strcpy(boot_error_, "invalid-setups");
        }
    }
    const Document &document() const { return document_; }
    const char *selected() const { return selected_; }
    bool busy() const { return browse_phase_ != BrowsePhase::idle || receiving_ || writing_ || erasing_ || download_ || listing_; }
    bool dirty() const { return dirty_; }
    void bind_history(StateHistory &history) { history_ = &history; }
    StateHistory *state_history() const { return storage_.available() ? history_ : nullptr; }
    uint32_t timestamp(uint32_t now) const { return epoch_ ? epoch_ + uint32_t(now - clock_) / 1000 : 0; }
    void bind_globals(GlobalSettings &globals) { globals_ = &globals; document_.bind_globals(&globals.values()); }
    const GlobalSettings::Values *global_preferences() const {
        return globals_ && globals_->ready() ? &globals_->values() : nullptr;
    }
    const char *startup_set() const { return globals_ ? globals_->values().startup_set : ""; }
    const char *name_and_contact() const { return globals_ ? globals_->values().name_and_contact : ""; }
    bool startup_set(const char *name) {
        if (!globals_ || busy() || dirty_) return false;
        auto values = globals_->values();
        if (std::strlen(name) >= sizeof(values.startup_set)) return false;
        std::snprintf(values.startup_set, sizeof(values.startup_set), "%s", name);
        return global_replace(values, false);
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(documents_global_change)
#endif
    bool global_change(unsigned field, uint32_t value, bool clear, bool activity_busy) {
        GlobalSettings *target = globals_;
        GlobalSettings::Values candidate;
        if (!target || !target->candidate(field, value, clear, candidate)) return global_error("global-value");
        return global_replace(candidate, activity_busy);
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(documents_global_replace)
#endif
    bool global_replace(const GlobalSettings::Values &values, bool activity_busy) {
        GlobalSettings *target = globals_;
        if (!target || !target->ready()) return global_error("global-unavailable");
        if (!GlobalSettings::valid(values)) return global_error("global-value");
        uint64_t changed = target->values().known ^ values.known;
        for (unsigned i = 0; i < GlobalSettings::count; ++i)
            if (target->values().values[i] != values.values[i]) changed |= uint64_t(1) << i;
        const bool language_changed = std::strcmp(target->values().language, values.language) != 0;
        const bool startup_changed = std::strcmp(target->values().startup_set, values.startup_set) != 0;
        const bool contact_changed = std::strcmp(target->values().name_and_contact, values.name_and_contact) != 0;
        if (!changed && !language_changed && !startup_changed && !contact_changed) { last_error_[0] = 0; return true; }
        if (startup_changed && (busy() || dirty_ || activity_busy)) return global_error("global-busy");
        if (contact_changed && busy()) return global_error("global-busy");
        if (changed && (busy() || dirty_ || ((changed & ~uint64_t(3)) && activity_busy))) return global_error("global-busy");
        if (changed & ~uint64_t(7)) {
            if (!validate_globals(values)) return false;
        }
        Document prepared;
        bool reload = document_.valid() && bool(changed & ~document_.explicit_settings() & ~uint64_t(7));
        const GlobalSettings::Values previous = target->values();
        if (reload) {
            // Prepared pages retain Document copies. All copies must point at
            // stable store memory, never the caller's proposed Values object.
            target->values_ = values;
            if (!prepared.load(active_.data, document_.length(), hardware_, &target->values()) || !prepare_resources(prepared)) {
                target->values_ = previous;
                return global_error("global-resources");
            }
        }
        if (language_changed && hardware_.prepare_language(values.language[0] ? values.language : "en") != LanguagePreparation::ready) {
            if (reload) { target->values_ = previous; finish_resources(false); }
            return global_error("global-language");
        }
        if (!target->commit(values)) {
            if (reload) target->values_ = previous;
            if (reload) finish_resources(false);
            if (language_changed) hardware_.finish_language(false);
            return global_error("global-write");
        }
        if (language_changed) hardware_.finish_language(true);
        if (document_.valid()) {
            const uint64_t affected = changed & ~document_.explicit_settings();
            if (reload) {
                prepared.bind_globals(&target->values()); document_ = prepared;
                finish_resources(true); controller_.activate(document_);
            } else {
                document_.bind_globals(&target->values());
                if (affected & 1) { hardware_.set_brightness(document_.brightness()); controller_.runtime_brightness(document_.brightness()); }
                if (affected & 2) hardware_.set_splash(document_.splash(), document_.screensaver_timeout());
                if (affected & 4) hardware_.set_midi_interface(document_.is_midi_interface());
            }
        }
        last_error_[0] = 0; return true;
    }
    const char *last_error() const { return last_error_; }
    bool next_valid(const char *after, char *name) {
        char cursor[64]; std::snprintf(cursor, sizeof(cursor), "%s", after);
        while (storage_.next(cursor, name)) {
            std::snprintf(cursor, sizeof(cursor), "%s", name);
            if (load(name)) { std::snprintf(name, 64, "%s", record_name_); return true; }
        }
        return false;
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(documents_select)
#endif
    bool select(const char *name) {
        if (busy() || dirty_ || !setup_name(name) || !load(name)) return false;
        Document candidate;
        if (!candidate.load(staging_.data, length_, hardware_, global_values())) return false;
        last_error_[0] = 0; browse_ = Browse(); browse_.select = true;
        quiet_ = true; browse_phase_ = BrowsePhase::activate;
        browse_step();
        return !last_error_[0];
    }
    bool browse(const char *after, bool backward, bool select_result = false) {
        if (busy() || dirty_ || !storage_.available()) return false;
        browse_ = Browse(); std::snprintf(browse_.reference, 64, "%s", after);
        browse_.backward = backward; browse_.select = select_result;
        last_error_[0] = 0; quiet_ = !select_result;
        storage_.catalogue_begin(); browse_phase_ = BrowsePhase::scan; return true;
    }
    const char *browse_result() const { return browse_.result; }
    bool rotate(bool backward) { return browse(selected_, backward, true); }
    void redraw() { if (document_.valid()) { if (!hardware_.refresh_pages()) controller_.refresh(); } else empty(); }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(documents_edit_begin)
#endif
    bool edit_begin(const char *name = nullptr) {
        if (busy() || dirty_ || hardware_.configuration_locked()) return false;
        if (name && name_compare(name, selected_)) {
            if (!setup_name(name) || !storage_.available()) return false;
            browse_ = Browse();
            std::strcpy(browse_.candidate, name);
            browse_.loading = browse_.edit = true;
            last_error_[0] = 0;
            quiet_ = true;
            storage_.choose(name);
            browse_phase_ = BrowsePhase::header;
            return true;
        }
        if (!document_.valid() || !allocate(staging_, document_.length())) return false;
        std::memcpy(staging_.data, active_.data, document_.length());
        std::strcpy(edit_name_, selected_);
        dirty_ = true;
        return true;
    }
    const char *edit_name() const { return edit_name_; }
    bool edit_reloads() const { return !name_compare(edit_name_, selected_); }
    bool edit_document(Document &draft) const {
        return dirty_ && draft.load(staging_.data, staging_.size, hardware_, global_values());
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(documents_edit_instrument_channel)
#endif
    bool edit_instrument_channel(unsigned index, unsigned channel) {
        Document draft;
        if (busy() || hardware_.configuration_locked() || channel < 1 || channel > 16
            || !edit_document(draft) || index >= draft.instruments() || !allocate(scratch_, draft.length())) return false;
        auto *bytes = scratch_.data;
        std::memcpy(bytes, draft.data(), draft.length());
        bytes[draft.instrument(index) - draft.data() + 64] = uint8_t(channel - 1);
        return accept_setup_draft();
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(documents_edit_add_browser_program)
#endif
    bool edit_add_browser_program(unsigned list, const char *name, const char *label, LearnedProgram program) {
        if (busy() || dirty_ || hardware_.configuration_locked() || !document_.valid()
            || document_.has_opaque_metadata() || !selected_[0]) return false;
        const auto catalogue = document_.patch_list_programs();
        if (document_.patches() >= catalogue.patch_limit()) return false;
        if (list == document_.patch_lists()) {
            if (list >= catalogue.patch_list_limit() || !name || !*name) return false;
            for (unsigned i = 0; i < list; ++i)
                if (!name_compare(reinterpret_cast<const char *>(document_.patch_list(i)), name)) return false;
        }
        if (!append_learned_program(scratch_, document_, program, list, name, label)
            || scratch_.size > memory_budget || !accept_setup_draft()) return false;
        std::strcpy(edit_name_, selected_);
        dirty_ = true;
        return true;
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(documents_save_trs_mode)
#endif
    bool save_trs_mode(unsigned jack, midi::TrsMode mode, uint32_t now) {
        if (jack >= 4 || dirty_ || !edit_begin()) return false;
        staging_.data[document_.metadata() + trs_modes_offset + jack] = uint8_t(mode);
        if (mode != midi::TrsMode::aux) staging_.data[document_.metadata() + scrolling_offset + 5] &= ~(4u << jack);
        if (document_.global_mask_offset()) {
            uint64_t mask = document_.explicit_settings() | (uint64_t(1) << (19 + jack));
            if (mode != midi::TrsMode::aux) mask |= uint64_t(1) << (23 + jack);
            for (unsigned i = 0; i < 8; ++i) staging_.data[document_.global_mask_offset() + i] = uint8_t(mask >> (i * 8));
        }
        binary::seal_setup(staging_.data, document_.length());
        Document candidate;
        if (candidate.load(staging_.data, document_.length(), hardware_, global_values()) && edit_save(now)) return true;
        edit_cancel(); return false;
    }
    void edit_cancel() { dirty_ = false; staging_.clear(); scratch_.clear(); }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(documents_edit_save)
#endif
    bool edit_save(uint32_t now) {
        if (!dirty_ || busy() || hardware_.configuration_locked()) return false;
        std::strcpy(record_name_, edit_name_);
        expected_ = staging_.size; expected_crc_ = checksum(staging_.data, expected_); quiet_ = true;
        if (!start_write(now)) return false;
        return true;
    }
    bool accepts_input() const { return browse_phase_ == BrowsePhase::idle && !writing_ && !erasing_; }
    void keepalive(uint32_t now) { last_byte_ = now; }
    void cancel_transfer() { receiving_ = listing_ = overflow_ = false; download_ = used_ = 0; }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(document_data)
#endif
    void receive_data(const uint8_t *bytes, unsigned length, uint32_t now) {
        if (!receiving_ || !length || length > expected_ - received_) { error("unexpected-binary-data"); return; }
        last_byte_ = now; std::memcpy(staging_.data + received_, bytes, length); received_ += length;
        if (received_ == expected_) { receiving_ = false; received(now); }
    }
    void receive(uint8_t byte, uint32_t now) {
        if (browse_phase_ != BrowsePhase::idle || writing_ || erasing_) return;
        last_byte_ = now;
        if (receiving_) {
            receive_data(&byte, 1, now);
            return;
        }
        if (byte == '\n') {
            line_[used_] = 0;
            if (!overflow_) command(now); else error("command-too-long");
            used_ = 0; overflow_ = false;
        } else if (byte != '\r') {
            if (used_ < sizeof(line_) - 1) line_[used_++] = char(byte); else overflow_ = true;
        }
    }
    void tick(uint32_t now) {
        if (epoch_) { unsigned seconds = uint32_t(now - clock_) / 1000; epoch_ += seconds; clock_ += seconds * 1000; }
        if ((receiving_ || used_ || overflow_ || listing_ || download_) && uint32_t(now - last_byte_) > 10000) {
            receiving_ = false; listing_ = false; download_ = 0; used_ = 0; overflow_ = false; error("transfer-timeout");
        }
        if (browse_phase_ != BrowsePhase::idle) { browse_tick(now); return; }
        if (erasing_) { erase_step(now); return; }
        if (!writing_) {
            if (!dirty_ && !receiving_ && !download_ && !listing_) {
                staging_.clear(); scratch_.clear();
            }
            return;
        }
        unsigned n = expected_ - written_; if (n > 512) n = 512;
        if (n && !storage_.write(staging_.data + written_, n)) { storage_.finish(); writing_ = false; error("storage-write"); return; }
        written_ += n; if (written_ != expected_) return;
        if (!name_compare(record_name_,selected_)) {
            if (!hardware_.configuration_handoff()) return;
        } else if (!hardware_.output_idle() || hardware_.configuration_locked()) return;
        bool done = storage_.write(reinterpret_cast<const uint8_t *>("DONE"), 4);
        done = storage_.finish() && done; writing_ = false;
        char name[64]; std::snprintf(name, sizeof(name), "%s", record_name_);
        uint32_t generation = generation_ + 1;
        // Read-back reuses staging. Keep editable bytes if verification fails.
        if (dirty_) std::memcpy(scratch_.data, staging_.data, expected_);
        if (!done || !load(name) || generation_ != generation || length_ != expected_ || checksum(staging_.data, length_) != expected_crc_) {
            if (dirty_) staging_.swap(scratch_);
            error("storage-verify"); return;
        }
        if (!name_compare(name, selected_)) {
            Document candidate;
            if (!candidate.load(staging_.data, length_, hardware_, global_values()) || !prepare_resources(candidate)) { error("setup-resources"); return; }
            finish_resources(true); activate(candidate);
        }
        if (!quiet_) replies_.reply("CNTRL OK");
        quiet_ = false; dirty_ = false;
    }
private:
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(documents_accept_setup_draft)
#endif
    bool accept_setup_draft() {
        binary::seal_setup(scratch_.data, scratch_.size);
        Document candidate;
        if (!candidate.load(scratch_.data, scratch_.size, hardware_, nullptr)
            || !candidate.load(scratch_.data, scratch_.size, hardware_, global_values())) return false;
        staging_.swap(scratch_);
        return true;
    }
    enum class BrowsePhase { idle, scan, header, body, trailer, activate };
    struct Browse {
        char reference[64] = {}, candidate[64] = {}, canonical[64] = {}, result[64] = {};
        char first[64] = {}, last[64] = {}, before[64] = {}, after[64] = {};
        unsigned slot = 0, best_slot = 0, length = 0, position = 0, best_length = 0, count = 0;
        uint32_t generation = 0, best_generation = 0, crc = 0xffffffff, expected_crc = 0, progress = 0;
        bool valid = false, backward = false, select = false, loading = false, final = false, edit = false;
    } browse_;
    BrowsePhase browse_phase_ = BrowsePhase::idle;
    void browse_fail() { browse_phase_ = BrowsePhase::idle; error("catalogue-failed"); }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(documents_browse_next_slot)
#endif
    void browse_next_slot() {
        if (browse_.final) { browse_fail(); return; }
        if (++browse_.slot < 2) { browse_phase_ = BrowsePhase::header; return; }
        if (browse_.loading) {
            if (!browse_.valid || !browse_.best_length) { browse_fail(); return; }
            browse_.slot = browse_.best_slot; browse_.final = true; browse_phase_ = BrowsePhase::header; return;
        }
        if (browse_.valid && browse_.best_length) {
            const char *name = browse_.canonical;
            auto copy = [&](char *destination) { std::snprintf(destination, 64, "%s", name); };
            if (!browse_.first[0] || name_compare(name, browse_.first) < 0) copy(browse_.first);
            if (!browse_.last[0] || name_compare(name, browse_.last) > 0) copy(browse_.last);
            if (name_compare(name, browse_.reference) < 0 && (!browse_.before[0] || name_compare(name, browse_.before) > 0)) copy(browse_.before);
            if (name_compare(name, browse_.reference) > 0 && (!browse_.after[0] || name_compare(name, browse_.after) < 0)) copy(browse_.after);
            ++browse_.count;
        }
        browse_phase_ = BrowsePhase::scan;
    }
    void browse_tick(uint32_t now) {
        browse_step();
        if (!quiet_ && browse_phase_ != BrowsePhase::idle && browse_.select && uint32_t(now - browse_.progress) >= 500) {
            replies_.reply("CNTRL WAIT"); browse_.progress = now;
        }
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(documents_browse_step)
#endif
    void browse_step() {
        switch (browse_phase_) {
        case BrowsePhase::idle: return;
        case BrowsePhase::scan:
            if (storage_.catalogue_step(browse_.candidate)) {
                if (!storage_.available()) { browse_fail(); return; }
                const char *result = browse_.backward ? (browse_.before[0] ? browse_.before : browse_.last)
                    : (browse_.after[0] ? browse_.after : browse_.first);
                std::snprintf(browse_.result, 64, "%s", result);
                if (!browse_.select) { browse_phase_ = BrowsePhase::idle; quiet_ = false; return; }
                if (browse_.count < 2) { browse_phase_ = BrowsePhase::idle; error("rotation-failed"); return; }
                std::snprintf(browse_.candidate, 64, "%s", result); browse_.loading = true;
            } else if (!browse_.candidate[0]) return;
            storage_.choose(browse_.candidate);
            browse_.slot = 0; browse_.valid = false; browse_phase_ = BrowsePhase::header; return;
        case BrowsePhase::header:
            if (!storage_.read(browse_.slot, 0, header_, 96) || !header_valid(header_)
                || name_compare(browse_.candidate, reinterpret_cast<const char *>(header_ + 20))) { browse_next_slot(); return; }
            browse_.length = u32(header_ + 8); browse_.generation = u32(header_ + 4);
            if (storage_.size(browse_.slot) != browse_.length + 100
                || (browse_.final && (browse_.length != browse_.best_length || browse_.generation != browse_.best_generation))) { browse_next_slot(); return; }
            if (!allocate(scratch_, browse_.length)) { browse_fail(); return; }
            browse_.expected_crc = u32(header_ + 12); browse_.crc = 0xffffffff; browse_.position = 0;
            browse_phase_ = browse_.length ? BrowsePhase::body : BrowsePhase::trailer; return;
        case BrowsePhase::body: {
            unsigned n = browse_.length - browse_.position; if (n > 512) n = 512;
            uint8_t *p = scratch_.data + browse_.position;
            if (!storage_.read(browse_.slot, 96 + browse_.position, p, n)) { browse_next_slot(); return; }
            for (unsigned i = 0; i < n; ++i) {
                browse_.crc ^= p[i];
                for (unsigned b = 0; b < 8; ++b) browse_.crc = (browse_.crc >> 1) ^ (0xedb88320u & (0u - (browse_.crc & 1)));
            }
            browse_.position += n;
            if (browse_.position == browse_.length) browse_phase_ = BrowsePhase::trailer;
            return;
        }
        case BrowsePhase::trailer: {
            uint8_t trailer[4]; Document candidate;
            if (!storage_.read(browse_.slot, 96 + browse_.length, trailer, 4) || std::memcmp(trailer, "DONE", 4)
                || ~browse_.crc != browse_.expected_crc || (browse_.length && !candidate.load(scratch_.data, browse_.length, hardware_, global_values()))) {
                browse_next_slot(); return;
            }
            if (browse_.final) {
                staging_.swap(scratch_);
                if (browse_.edit) {
                    std::strcpy(edit_name_, reinterpret_cast<const char *>(header_ + 20));
                    dirty_ = true; quiet_ = false;
                    browse_phase_ = BrowsePhase::idle;
                    return;
                }
                length_ = browse_.length; generation_ = browse_.generation; slot_ = 1 - browse_.slot;
                std::snprintf(record_name_, 64, "%s", header_ + 20);
                browse_phase_ = BrowsePhase::activate; return;
            }
            if (!browse_.valid || int32_t(browse_.generation - browse_.best_generation) > 0) {
                browse_.valid = true; browse_.best_generation = browse_.generation; browse_.best_length = browse_.length; browse_.best_slot = browse_.slot;
                std::snprintf(browse_.canonical, 64, "%s", header_ + 20);
            }
            browse_next_slot(); return;
        }
        case BrowsePhase::activate: {
            Document candidate;
            if (!candidate.load(staging_.data, length_, hardware_, global_values())) { browse_fail(); return; }
            if (document_.valid() && !hardware_.configuration_handoff()) return;
            if (!prepare_resources(candidate)) { browse_fail(); return; }
            if (std::strcmp(selected_, record_name_) && !persist_selection(record_name_)) {
                finish_resources(false); browse_fail(); return;
            }
            finish_resources(true); std::snprintf(selected_, 64, "%s", record_name_);
            activate(candidate); browse_phase_ = BrowsePhase::idle;
            if (!quiet_) replies_.reply("CNTRL OK");
            quiet_ = false; return;
        }
        }
    }
    StateHistory *history_ = nullptr;
    MemoryBuffer scratch_;
    SetupStorage &storage_; Hardware &hardware_; Controller &controller_; Replies &replies_;
    MemoryBuffer active_, staging_;
    uint8_t header_[96] = {};
    Document document_;
    GlobalSettings *globals_ = nullptr;
    char selected_[64] = {}, record_name_[64] = {}, edit_name_[64] = {}, cursor_[64] = {}, line_[256] = {}, last_error_[64] = {}, boot_error_[64] = {};
    unsigned used_ = 0, received_ = 0, expected_ = 0, written_ = 0, slot_ = 0, length_ = 0, download_ = 0;
    unsigned delete_length_ = 0, delete_offset_ = 0;
    uint32_t expected_crc_ = 0, generation_ = 0, modified_ = 0, last_byte_ = 0, epoch_ = 0, clock_ = 0;
    uint32_t selection_generation_ = 0;
    int selection_slot_ = -1;
    bool receiving_ = false, writing_ = false, overflow_ = false, dirty_ = false, quiet_ = false, listing_ = false, deleting_ = false, erasing_ = false, present_ = false;
    inline static const uint8_t zero_[64] = {};
    bool allocation_failed_ = false;
    const GlobalSettings::Values *global_values() const { return globals_ ? &globals_->values() : nullptr; }
    bool global_error(const char *message) { std::snprintf(last_error_, sizeof(last_error_), "%s", message); return false; }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(documents_validate_globals)
#endif
    bool validate_globals(const GlobalSettings::Values &values) {
        char cursor[64] = {}, name[64]; MemoryBuffer bytes;
        while (storage_.next(cursor, name)) {
            std::snprintf(cursor, sizeof(cursor), "%s", name); storage_.choose(name);
            int best = -1; uint32_t generation = 0;
            for (unsigned slot = 0; slot < 2; ++slot) {
                uint8_t header[96], trailer[4];
                if (!storage_.read(slot, 0, header, sizeof(header)) || !header_valid(header)
                    || name_compare(name, reinterpret_cast<const char *>(header + 20))) continue;
                unsigned length = u32(header + 8);
                if (storage_.size(slot) != length + 100 || !storage_.read(slot, 96 + length, trailer, 4)
                    || std::memcmp(trailer, "DONE", 4)) continue;
                if (!bytes.resize(length)) { storage_.choose(selected_); return global_error("global-memory"); }
                if (length && (!storage_.read(slot, 96, bytes.data, length) || checksum(bytes.data, length) != u32(header + 12))) continue;
                Document raw;
                if (length && !raw.load(bytes.data, length, hardware_, nullptr)) continue;
                if (best < 0 || int32_t(u32(header + 4) - generation) > 0) { best = int(slot); generation = u32(header + 4); }
            }
            if (best < 0) { storage_.choose(selected_); return global_error("global-invalid-setup"); }
            uint8_t header[96];
            if (!storage_.read(unsigned(best), 0, header, sizeof(header))) { storage_.choose(selected_); return global_error("global-read"); }
            unsigned length = u32(header + 8);
            if (!bytes.resize(length) || (length && !storage_.read(unsigned(best), 96, bytes.data, length))) { storage_.choose(selected_); return global_error("global-read"); }
            Document candidate;
            if (length && !candidate.load(bytes.data, length, hardware_, &values)) { storage_.choose(selected_); return global_error("global-invalid-setup"); }
        }
        storage_.choose(selected_); return true;
    }
    bool allocate(MemoryBuffer &buffer, unsigned length) {
        allocation_failed_ = !buffer.resize(length);
        return !allocation_failed_;
    }
    void error(const char *message) {
        if (allocation_failed_) { message = "document-memory"; allocation_failed_ = false; }
        std::snprintf(last_error_, sizeof(last_error_), "%s", message);
        char response[128]; std::snprintf(response, sizeof(response), "CNTRL ERROR %s", message);
        if (quiet_) { hardware_.error(message); quiet_ = false; } else replies_.reply(response);
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(documents_empty)
#endif
    void empty() {
        document_ = Document(); controller_.deactivate();
        if (!hardware_.relays.reset()) hardware_.error(ui::i18n::text(ui::i18n::Message::relay_reset_failed));
        hardware_.configure_pages(document_);
        active_.clear();
        constexpr uint8_t off[4] = {}; hardware_.configure_trs_ports(off);
        hardware_.begin_fonts(0); hardware_.finish_fonts(true);
        hardware_.set_movies(nullptr, 0, nullptr, 0);
        hardware_.set_brightness(192); hardware_.set_splash(false, 0);
        hardware_.set_midi_interface(false);
        hardware_.set_animation_color_cycle(false);
        Pane view; view.lines[1].centered = true;
        view.lines[1].graphics.line_height = view.lines[1].graphics.size = 16;
        std::snprintf(view.lines[1].text, sizeof(view.lines[1].text), "%s", ui::i18n::text(ui::i18n::Message::no_setups));
        view.lines[1].graphics.font = 253;
        for (unsigned i = 0; i < 3; ++i) hardware_.show(i, view);
    }
    void activate(const Document &candidate) {
        boot_error_[0] = 0;
        active_.swap(staging_);
        document_ = candidate; controller_.activate(document_);
        staging_.clear();
    }
    bool prepare_resources(const Document &document) {
        if (!document.prepare_fonts(hardware_)) return false;
        if (hardware_.prepare_pages(document)) return true;
        finish_resources(false); return false;
    }
    void finish_resources(bool commit) {
        hardware_.finish_pages(commit);
        hardware_.finish_fonts(commit);
    }
    bool header_valid(const uint8_t *h) const {
        return !std::memcmp(h, "CNST", 4) && checksum(h, 92) == u32(h + 92)
            && u32(h + 8) <= memory_budget && text_valid(h + 20, 64)
            && setup_name(reinterpret_cast<const char *>(h + 20)) && !u32(h + 84) && !u32(h + 88);
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(documents_read_slot)
#endif
    bool read_slot(unsigned slot) {
        uint8_t trailer[4];
        if (!storage_.read(slot, 0, header_, 96) || !header_valid(header_)) return false;
        unsigned length = u32(header_ + 8);
        if (!allocate(staging_, length)) return false;
        if (storage_.size(slot) != length + 100 || !storage_.read(slot, 96 + length, trailer, 4)
            || std::memcmp(trailer, "DONE", 4) || (length && !storage_.read(slot, 96, staging_.data, length))
            || checksum(staging_.data, length) != u32(header_ + 12)) return false;
        Document candidate; return !length || candidate.load(staging_.data, length, hardware_, global_values());
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(documents_load)
#endif
    bool load(const char *name) {
        allocation_failed_ = false;
        storage_.choose(name); int best = -1; uint32_t gen = 0;
        present_ = storage_.size(0) || storage_.size(1);
        for (unsigned i = 0; i < 2; ++i) {
            if (read_slot(i) && !name_compare(name, reinterpret_cast<const char *>(header_ + 20))
                && (best < 0 || int32_t(u32(header_ + 4) - gen) > 0)) { best = int(i); gen = u32(header_ + 4); }
            if (allocation_failed_) return false;
        }
        generation_ = gen; slot_ = best == 0 ? 1 : 0; length_ = 0;
        if (best < 0 || !read_slot(unsigned(best))) return false;
        length_ = u32(header_ + 8); modified_ = u32(header_ + 16);
        std::snprintf(record_name_, sizeof(record_name_), "%s", header_ + 20);
        return length_ != 0;
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(documents_read_selection)
#endif
    int read_selection() {
        storage_.choose(""); uint8_t bytes[84]; bool found = false;
        bool present = storage_.size(0) || storage_.size(1);
        for (unsigned i = 0; i < 2; ++i) {
            if (storage_.size(i) != sizeof(bytes) || !storage_.read(i, 0, bytes, sizeof(bytes))
                || std::memcmp(bytes, "CSEL", 4) || std::memcmp(bytes + 80, "DONE", 4)
                || u32(bytes + 76) != checksum(bytes, 76) || u32(bytes + 72)
                || (bytes[8] ? !text_valid(bytes + 8, 64) || !setup_name(reinterpret_cast<const char *>(bytes + 8)) : std::memcmp(bytes + 8, zero_, 64))) continue;
            if (!found || int32_t(u32(bytes + 4) - selection_generation_) > 0) {
                found = true; selection_slot_ = int(i); selection_generation_ = u32(bytes + 4);
                std::snprintf(selected_, sizeof(selected_), "%.63s", bytes + 8);
            }
        }
        return found ? 1 : present ? -1 : 0;
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(documents_persist_selection)
#endif
    bool persist_selection(const char *name) {
        uint8_t bytes[84] = {}, verify[84];
        std::memcpy(bytes, "CSEL", 4); put32(bytes + 4, selection_generation_ + 1);
        std::snprintf(reinterpret_cast<char *>(bytes + 8), 64, "%s", name);
        put32(bytes + 76, checksum(bytes, 76)); std::memcpy(bytes + 80, "DONE", 4);
        storage_.choose(""); unsigned slot = selection_slot_ == 0 ? 1 : 0;
        if (!storage_.begin(slot)) return false;
        bool good = storage_.write(bytes, sizeof(bytes)); good = storage_.finish() && good;
        if (!good || storage_.size(slot) != sizeof(bytes) || !storage_.read(slot, 0, verify, sizeof(verify)) || std::memcmp(bytes, verify, sizeof(bytes))) return false;
        selection_slot_ = int(slot); ++selection_generation_; return true;
    }
    bool snapshot_before_write(uint32_t now) {
        if (!history_ || history_->save("", timestamp(now))) return true;
        error("state-snapshot-failed");
        return false;
    }
    bool start_write(uint32_t now) {
        // Find the latest committed slot for the edited setup without losing the draft.
        char name[64];
        std::strcpy(name, record_name_);
        staging_.swap(scratch_);
        const bool exists = load(name);
        staging_.swap(scratch_);
        std::strcpy(record_name_, name);
        if (allocation_failed_) { error("document-memory"); return false; }
        const bool changed = length_ != expected_ || std::memcmp(staging_.data, scratch_.data, expected_);
        return (!exists || !changed || snapshot_before_write(now)) && begin_write(now);
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(documents_begin_write)
#endif
    bool begin_write(uint32_t now) {
        Document prepared;
        if (expected_ && !prepared.load(staging_.data, expected_, hardware_, global_values())) return false;
        storage_.prepare_document(prepared);
        if (dirty_ && !allocate(scratch_, expected_)) { error("document-memory"); return false; }
        last_error_[0] = 0;
        std::memset(header_, 0, sizeof(header_)); std::memcpy(header_, "CNST", 4);
        put32(header_ + 4, generation_ + 1); put32(header_ + 8, expected_); put32(header_ + 12, expected_crc_);
        put32(header_ + 16, timestamp(now));
        std::snprintf(reinterpret_cast<char *>(header_ + 20), 64, "%s", record_name_);
        put32(header_ + 92, checksum(header_, 92)); storage_.choose(record_name_);
        if (!storage_.begin(slot_)) { error("storage-unavailable"); return false; }
        if (!storage_.write(header_, 96)) { storage_.finish(); error("storage-write"); return false; }
        written_ = 0; writing_ = true; return true;
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(documents_erase_batch)
#endif
    void erase_batch(uint32_t now) {
        if (!expected_ || staging_.data[expected_ - 1]) { error("invalid-delete-list"); return; }
        if (!allocate(scratch_, expected_)) { error("document-memory"); return; }
        unsigned names_length = expected_; std::memcpy(scratch_.data, staging_.data, names_length);
        for (unsigned i = 0; i < names_length;) {
            const char *n = reinterpret_cast<const char *>(scratch_.data + i);
            if (!setup_name(n) || !load(n)) { error("missing-setup"); return; }
            for (unsigned j = 0; j < i; j += unsigned(std::strlen(reinterpret_cast<const char *>(scratch_.data + j))) + 1)
                if (!name_compare(n, reinterpret_cast<const char *>(scratch_.data + j))) { error("duplicate-setup"); return; }
            i += unsigned(std::strlen(n)) + 1;
        }
        auto deleting = [&](const char *name) {
            for (unsigned i = 0; i < names_length; i += unsigned(std::strlen(reinterpret_cast<const char *>(scratch_.data + i))) + 1)
                if (!name_compare(name, reinterpret_cast<const char *>(scratch_.data + i))) return true;
            return false;
        };
        if (!snapshot_before_write(now)) return;
        if (deleting(selected_)) {
            char cursor[64] = {}, name[64] = {}; bool found = false;
            while (next_valid(cursor, name)) {
                if (!deleting(name)) { found = true; break; }
                std::snprintf(cursor, sizeof(cursor), "%s", name);
            }
            if (found) { if (!select(name)) { error("selection-write"); return; } }
            else {
                if (!persist_selection("")) { error("selection-write"); return; }
                selected_[0] = 0; empty();
            }
        }
        delete_length_ = names_length; delete_offset_ = 0; erasing_ = true;
    }
    void erase_step(uint32_t now) {
        erasing_ = false;
        const char *name = reinterpret_cast<const char *>(scratch_.data + delete_offset_);
        if (!load(name)) { error("missing-setup"); return; }
        expected_ = 0; expected_crc_ = checksum(staging_.data, 0);
        if (!begin_write(now)) return;
        bool ok = storage_.write(reinterpret_cast<const uint8_t *>("DONE"), 4);
        ok = storage_.finish() && ok; writing_ = false;
        unsigned tombstone = slot_;
        if (!ok || !read_slot(tombstone) || u32(header_ + 8)) { error("delete-verify"); return; }
        delete_offset_ += unsigned(std::strlen(name)) + 1;
        if (delete_offset_ < delete_length_) erasing_ = true;
        else replies_.reply("CNTRL OK");
    }
    void received(uint32_t now) {
        if (checksum(staging_.data, expected_) != expected_crc_) { error("checksum"); return; }
        if (deleting_) { erase_batch(now); return; }
        Document candidate;
        if (!candidate.load(staging_.data, expected_, hardware_, global_values())) { error("invalid-document"); return; }
        if (!candidate.prepare_fonts(hardware_)) { error("font-load"); return; }
        hardware_.finish_fonts(false);
        start_write(now);
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(documents_listing)
#endif
    void listing() {
        char name[64], hex[127], response[224];
        length_ = 0;
        while (storage_.next(cursor_, name)) {
            std::snprintf(cursor_, sizeof(cursor_), "%s", name);
            if (load(name)) break;
            if (present_ && !generation_) {
                hex_text(name, hex); std::snprintf(response, sizeof(response), "CNTRL INVALID %s", hex); replies_.reply(response); return;
            }
        }
        if (!length_) { listing_ = false; replies_.reply("CNTRL END"); return; }
        hex_text(record_name_, hex);
        std::snprintf(response, sizeof(response), "CNTRL ENTRY %s %lu %u %08lx", hex,
            (unsigned long)modified_, length_, (unsigned long)checksum(staging_.data, length_));
        replies_.reply(response);
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(documents_command)
#endif
    void command(uint32_t now) {
        char hex[127] = {}, name[64] = {}; unsigned length = 0, overwrite = 0; unsigned long crc = 0, epoch = 0; int end = 0;
        if (!std::strcmp(line_, "CNTRL VALUES")) {
            replies_.reply("CNTRL VALUES 1"); return;
        }
        if (!std::strcmp(line_, "CNTRL FORMAT")) {
            char response[64]; std::snprintf(response, sizeof(response), "CNTRL FORMAT %u %u %u %u", binary::development_format,
                unsigned(binary::Kind::setup), unsigned(binary::Kind::bundle), unsigned(binary::Kind::songs));
            replies_.reply(response); return;
        }
        if (!std::strcmp(line_, "CNTRL STATUS")) {
            if (boot_error_[0]) { error(boot_error_); return; }
            char response[112]; std::snprintf(response, sizeof(response), "CNTRL READY %u %u %08lx%s", document_version, document_.length(),
                document_.valid() ? (unsigned long)checksum(active_.data, document_.length()) : 0ul, globals_ && globals_->ready() ? " device_globals=1 language=1 name_and_contact=1" : "");
            replies_.reply(response); return;
        }
        if (!std::strcmp(line_, "CNTRL SETUP CURRENT")) {
            if (!std::strcmp(boot_error_, "selection-record-invalid")) { error(boot_error_); return; }
            char response[160]; hex_text(selected_, hex); std::snprintf(response, sizeof(response), "CNTRL CURRENT %s", hex);
            replies_.reply(response); return;
        }
        if (std::sscanf(line_, "CNTRL SETUP SET %126s%n", hex, &end) == 1 && end && !line_[end] && unhex_name(hex, name)) {
            if (dirty_) { error("unsaved-edits"); return; }
            if (!select(name)) error("selection-failed");
            else if (busy()) quiet_ = false;
            else replies_.reply("CNTRL OK");
            return;
        }
        if (!std::strcmp(line_, "CNTRL SETUP FORWARD") || !std::strcmp(line_, "CNTRL SETUP BACKWARD")) {
            if (dirty_) { error("unsaved-edits"); return; }
            if (!rotate(!std::strcmp(line_, "CNTRL SETUP BACKWARD"))) error("rotation-failed");
            return;
        }
        if (!storage_.available()) { error("storage-unavailable"); return; }
        if (!std::strcmp(line_, "CNTRL SETUP LIST")) { if (dirty_) { error("unsaved-edits"); return; } download_ = 0; cursor_[0] = 0; listing_ = true; listing(); return; }
        if (!std::strcmp(line_, "CNTRL NEXT")) {
            if (listing_) { listing(); return; }
            if (download_) {
                unsigned n = length_ - (download_ - 1); if (n > usb_block_size) n = usb_block_size;
                replies_.data(staging_.data + download_ - 1, n);
                download_ += n; if (download_ - 1 == length_) download_ = 0;
                return;
            }
            error("no-transfer"); return;
        }
        if (hardware_.configuration_locked()) { error("configuration-locked"); return; }
        if (dirty_) { error("unsaved-edits"); return; }
        listing_ = false; download_ = 0;
        if (std::sscanf(line_, "CNTRL TIME %lu%n", &epoch, &end) == 1 && end && !line_[end] && epoch && epoch <= 0xfffffffful) { epoch_ = uint32_t(epoch); clock_ = now; replies_.reply("CNTRL OK"); return; }
        if (!std::strcmp(line_, "CNTRL SETUP FINISH")) {
            char first[64]; if (!selected_[0] && next_valid("", first) && !select(first)) { error("selection-failed"); return; }
            replies_.reply("CNTRL OK"); return;
        }
        if (std::sscanf(line_, "CNTRL SETUP GET %126s%n", hex, &end) == 1 && end && !line_[end] && unhex_name(hex, name)) {
            if (!load(name)) { error("missing-setup"); return; }
            char response[80]; std::snprintf(response, sizeof(response), "CNTRL FILE %u %08lx", length_, (unsigned long)checksum(staging_.data, length_));
            download_ = 1; replies_.reply(response); return;
        }
        if (std::sscanf(line_, "CNTRL SETUP PUT %126s %u %lx %u%n", hex, &length, &crc, &overwrite, &end) == 4
            && end && !line_[end] && unhex_name(hex, name) && overwrite <= 1 && length >= 116 && length <= memory_budget && crc <= 0xfffffffful) {
            bool exists = load(name);
            if (allocation_failed_) { error("document-memory"); return; }
            if ((exists && (!overwrite || std::strcmp(record_name_, name))) || (present_ && !generation_ && !overwrite)) { error("setup-exists"); return; }
            if (!allocate(staging_, length)) { error("document-memory"); return; }
            std::snprintf(record_name_, sizeof(record_name_), "%s", name);
            expected_ = length; expected_crc_ = uint32_t(crc); received_ = 0; deleting_ = false;
            receiving_ = true; replies_.reply("CNTRL SEND"); return;
        }
        if (std::sscanf(line_, "CNTRL SETUP DELETE %u %lx%n", &length, &crc, &end) == 2
            && end && !line_[end] && length && length <= memory_budget && crc <= 0xfffffffful) {
            if (!allocate(staging_, length)) { error("document-memory"); return; }
            expected_ = length; expected_crc_ = uint32_t(crc); received_ = 0; deleting_ = true;
            receiving_ = true; replies_.reply("CNTRL SEND"); return;
        }
        error("invalid-command");
    }
};
}
