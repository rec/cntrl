#pragma once
#include "ui/messages.h"
#include "document.h"
#include "midi_file.h"
#include "checked_array.h"

namespace cntrl {
namespace midi { class MidiFiles; }
class PatchExecutor;
struct StatePatch { unsigned operation; uint32_t value = 0; };

struct PatchSources {
    virtual ~PatchSources() = default;
    virtual void begin() {}
    virtual void end() {}
    virtual uint32_t names_signature() const = 0;
    virtual bool acquire(uint16_t index, const Document *&document, uint32_t &revision) = 0;
};

struct PatchOutputs {
    virtual ~PatchOutputs() = default;
    virtual bool available(const char *output) const = 0;
    // Borrowed bytes remain pinned until delivery completes or cancellation.
    virtual bool send_patch(unsigned owner, const char *output, const uint8_t *bytes, unsigned length) = 0;
    virtual midi::Bridge::Delivery patch_delivery(unsigned owner) const = 0;
    virtual void cancel_patch(unsigned owner) = 0;
    virtual const midi::MidiState *midi_state() const { return nullptr; }
    virtual unsigned display_tempo() const { return 0; }
    virtual bool state(unsigned operation, uint32_t value) = 0;
    virtual bool banked(const Document &, unsigned) { return false; }
    virtual bool play_midi_file(unsigned, const midi::PlayMidiFilePatch &) { return false; }
    virtual midi::Bridge::Delivery midi_file_delivery(unsigned) const { return midi::Bridge::Delivery::cancelled; }
    virtual void cancel_midi_file(unsigned) {}
    virtual bool record_midi_file(const midi::RecordMidiFilePatch &) { return false; }
    virtual bool finish_midi_file() { return false; }
    virtual bool record_midi_scene(const midi::RecordMidiFilePatch &) { return false; }
    virtual midi::MidiFiles *midi_scene_files() { return nullptr; }
    virtual bool prepare_midi_scene(const Document &) { return false; }
    virtual uint64_t midi_scene_beat() { return 0; }
    virtual bool looper_action(unsigned, const char *) { return false; }
    virtual bool select_midi_streams(const Document &, unsigned) { return true; }
    virtual bool select_song_midi_streams(const Document *, unsigned) { return true; }
    virtual bool gate_midi_stream(const char *, bool) { return false; }
    virtual void validation(bool) {}
    virtual void validation_context(PatchExecutor &, bool enabled) { validation(enabled); }
    virtual bool prepare_invocation(PatchExecutor &) { return true; }
    virtual void release_invocation(PatchExecutor &) {}
    virtual bool retain_owner(PatchExecutor &) { return true; }
    virtual void release_retained_owner(PatchExecutor &) {}
    virtual bool prepare_message(PatchExecutor &, const char *, const uint8_t *, unsigned) { return true; }
    virtual bool prepare_owner_cycle(PatchExecutor &) { return true; }
    virtual bool preview_state(unsigned, uint32_t) { return true; }
    virtual bool selection(unsigned, const Document *&, unsigned &) { return false; }
    virtual void selection_complete(unsigned) {}
    virtual midi::Bridge::Delivery prepare_leave(PatchExecutor &) { return midi::Bridge::Delivery::complete; }
    virtual midi::Bridge::Delivery prepare_scene_departure(PatchExecutor &) { return midi::Bridge::Delivery::complete; }
    virtual midi::Bridge::Delivery bind_controls(const Document &, unsigned, PatchExecutor &) { return midi::Bridge::Delivery::cancelled; }
    virtual bool binding_context(const Document * = nullptr, unsigned = ~0u) { return true; }
    virtual bool expression_available(unsigned) const { return true; }
    virtual bool song_navigation_active() const { return false; }
    virtual bool show_switch_performance() const { return true; }
    virtual void scene_panels(ScenePanel &, ScenePanel &, ScenePanel &, const Document &, const uint8_t *) const {}
    virtual const Document *artwork_document(uint32_t) const { return nullptr; }
    virtual bool song_boundary() const { return false; }
    virtual bool song_style(ScreenGraphics &) const { return false; }
    virtual bool stock(uint8_t buttons, PatchExecutor &invocation) = 0;
};

class PatchExecutor {
public:
    struct Resource {
        char output[32]; unsigned channel, control;
        int value = -1;
        // Channel/control 256 reserves the entire destination output.
        bool overlaps(const Resource &other) const {
            return !std::strcmp(output, other.output) && (channel == 256 || other.channel == 256
                || (channel == other.channel && control == other.control));
        }
    };
    enum class Status { idle, pending, completed, failed, unknown, suspended };
    PatchExecutor(Hardware &hardware, PatchOutputs &outputs, PatchSources &sources, unsigned owner)
        : hardware_(hardware), outputs_(outputs), sources_(sources), owner_(owner) {}
    ~PatchExecutor() { retain_counters_ = false; cancel(); if (retained_owner_) outputs_.release_retained_owner(*this); }
    PatchExecutor(const PatchExecutor &) = delete;
    PatchExecutor &operator=(const PatchExecutor &) = delete;

    Status status() const { return status_; }
    bool busy() const { return status_ == Status::pending || status_ == Status::suspended; }
    unsigned root() const { return root_; }
    unsigned owner() const { return owner_; }
    unsigned completed() const { return completed_; }
    uint32_t fingerprint() const { return fingerprint_; }
    const Document &document() const { return document_; }
    const char *error() const { return ui::i18n::text(error_); }
    bool reconstructing() const { return reconstructing_; }
    bool persistent() const { return persistent_; }
    void retain_counter_reservations() { retain_counters_ = true; }
    bool retain_owner() { return retained_owner_ || (retained_owner_ = outputs_.retain_owner(*this)); }
    bool started() const { return started_; }
    bool bindings_only() const { return bindings_only_; }
    unsigned resource_count() const { return resource_count_; }
    const Resource *resources() const { return resources_.data(); }
    bool state_complete() const { return state_complete_; }
    bool invoke(const StatePatch &patch) {
        return outputs_.state(patch.operation, patch.value);
    }

    bool start(const Document &document, unsigned node, bool persistent = false, bool selection = false,
               bool leave_scene = false) {
        if (!resume(document, node, 0, 0, persistent)) return false;
        leaving_scene_ = leave_scene || selection;
        if (selection && !outputs_.select_midi_streams(document_, root_))
            return fail(ui::i18n::Message::cannot_select_midi_streams);
        return true;
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(patch_start_scene)
#endif
    bool start_scene(const Document &document, unsigned root) {
        if (!resume(document, document.scene_binding_node(root), 0, 0, false, true)) return false;
        if (!outputs_.select_midi_streams(document_, root))
            return fail(ui::i18n::Message::cannot_select_midi_streams);
        return true;
    }
    bool describe(const Document &document, unsigned node) {
        if (busy() || !document.valid()) return false;
        reset();
        document_ = document;
        describing_ = validating_ = true;
        sources_.begin(); pinned_ = true;
        bool ok = push(&document_, node);
        while (ok && depth_ && state_complete_) {
            const auto *leaf = next_leaf(true);
            if (!leaf) { ok = status_ != Status::failed; break; }
            ok = collect(leaf, *frames_[depth_ - 1].document);
            if (ok) advance_leaf();
        }
        finish(ok ? Status::idle : Status::failed);
        describing_ = false;
        return ok;
    }
    // Reconstruct the traversal without replaying completed effects. The caller
    // consumes its durable continuation before this method dispatches anything.
    bool resume(const Document &document, unsigned node, unsigned completed, uint32_t fingerprint,
                bool persistent = false, bool bindings_only = false) {
        if (busy()) return false;
        Document source = document;
        reset(); document_ = source; root_ = node; persistent_ = persistent;
        bindings_only_ = bindings_only;
        if (!outputs_.prepare_invocation(*this)) return fail(ui::i18n::Message::patch_memory_unavailable);
        invocation_prepared_ = true;
        sources_.begin(); pinned_ = true;
        outputs_.validation_context(*this, true); validating_ = true;
        fingerprint_ = 2166136261u;
        if (!document_.valid()) return fail(ui::i18n::Message::invalid_patch_root);
        hash(checksum(document_.data(), document_.length()));
        if (!push(&document_, node)) return false;
        unsigned leaves = 0;
        while (depth_) {
            const uint8_t *n = next_leaf(true);
            if (!n) { if (status_ == Status::failed) return false; break; }
            if (persistent && (n[0] == 4 || n[0] == 10 || n[0] == 12 || n[0] == 17 || (n[0] == 3 && (n[4] == 9 || n[4] == 10 || n[4] == 13))))
                return fail(ui::i18n::Message::persistent_switch_context);
            if (!collect(n, *frames_[depth_ - 1].document)) return false;
            ++leaves; advance_leaf();
        }
        if (completed > leaves || (fingerprint && fingerprint != fingerprint_))
            return fail(ui::i18n::Message::patch_sources_changed);
        outputs_.validation_context(*this, false); validating_ = false;
        if (!push(&document_, root_)) return false;
        binding_cursor_ = 0;
        completed_ = 0;
        uint32_t expected_fingerprint = fingerprint_;
        reconstructing_ = completed != 0;
        if (reconstructing_) { outputs_.validation_context(*this, true); validating_ = true; }
        while (completed_ < completed) {
            if (!next_leaf(true)) return fail(ui::i18n::Message::invalid_patch_continuation);
            advance_leaf(); ++completed_;
        }
        if (validating_) { outputs_.validation_context(*this, false); validating_ = false; }
        reconstructing_ = false; fingerprint_ = expected_fingerprint;
        status_ = Status::pending;
        return true;
    }
    bool delaying() const { return delaying_; }
    bool playing_file() const { return file_waiting_; }
    void tick(uint32_t now = 0) {
        if (status_ != Status::pending) return;
        if (leaving_scene_) {
            const auto delivery = outputs_.prepare_scene_departure(*this);
            if (delivery == midi::Bridge::Delivery::pending) return;
            leaving_scene_ = false;
            if (delivery != midi::Bridge::Delivery::complete) { fail(ui::i18n::Message::switch_cleanup_unknown); return; }
        }
        if (file_waiting_) {
            auto delivery = outputs_.midi_file_delivery(owner_);
            if (delivery == midi::Bridge::Delivery::pending) return;
            file_waiting_ = false;
            if (delivery != midi::Bridge::Delivery::complete) { fail(ui::i18n::Message::midi_file_playback_failed); return; }
            complete_leaf();
        }
        if (waiting_) {
            if (!outputs_.available(waiting_output_)) {
                outputs_.cancel_patch(owner_); waiting_ = false; finish(Status::unknown); return;
            }
            auto delivered = outputs_.patch_delivery(owner_);
            if (delivered == midi::Bridge::Delivery::cancelled) { finish(Status::unknown); return; }
            if (delivered != midi::Bridge::Delivery::complete) return;
            waiting_ = false; complete_leaf();
        }
        if (delaying_) {
            if (uint32_t(now - delay_started_) < delay_duration_) return;
            delaying_ = false; complete_leaf();
        }
        const uint8_t *n = next_leaf(false);
        if (!n) {
            if (status_ != Status::failed) finish(Status::completed);
            return;
        }
        const uint8_t *p = n + 4;
        const char *output = nullptr;
        const uint8_t *bytes = nullptr; unsigned length = 0;
        switch (n[0]) {
        case 20: {
            KeyboardKeys keys;
            keys.modifiers = p[1]; std::memcpy(keys.keys, p + 2, 6);
            const auto delivery = hardware_.keyboard_action(keys, p[0]);
            if (delivery == KeyboardDelivery::pending) return;
            if (delivery == KeyboardDelivery::failed) { fail(ui::i18n::Message::application_operation_failed); return; }
            started_ = true; complete_leaf(); return;
        }
        case 18:
            if (!hardware_.global_setting(p[0], u32(p + 2), p[1] != 0)) { fail(ui::i18n::Message::global_setting_rejected); return; }
            started_ = true; complete_leaf(); return;
        case 17: {
            if (!leaving()) return;
            const auto &frame = frames_[depth_ - 1];
            if (!outputs_.banked(*frame.document, frame.node)) { fail(ui::i18n::Message::banked_patch_no_page); return; }
            started_ = true; complete_leaf(); return;
        }
        case 16: {
            const auto &document = *frames_[depth_ - 1].document;
            const uint8_t *definition = document.counter(u16(p));
            output = reinterpret_cast<const char *>(p + 2);
            if (!outputs_.available(output)) { fail(ui::i18n::Message::midi_output_unavailable); return; }
            auto *state = hardware_.counters.state(u32(document.data() + document.core_offset() + 20), u16(p));
            if (!state) { fail(ui::i18n::Message::counter_memory_unavailable); return; }
            int value = state->value + (p[35] == 1 ? 1 : p[35] == 2 ? -1 : 0);
            const int minimum = definition[99], maximum = definition[100];
            if (p[35]) value = p[36] ? (value > maximum ? minimum : value < minimum ? maximum : value) : std::clamp(value, minimum, maximum);
            program_[0] = (definition[96] & 0xf0) | (p[34] - 1);
            length = definition[96] >> 4 == 12 ? 2 : 3;
            program_[1] = length == 2 ? uint8_t(value) : definition[97]; program_[2] = uint8_t(value);
            if (outputs_.send_patch(owner_, output, program_, length)) {
                hardware_.counters.accepted(*state, {uint8_t(value), state->reversed});
                waiting_ = started_ = true; waiting_output_ = output;
            }
            return;
        }
        case 14: {
            const auto &document = *frames_[depth_ - 1].document;
            const uint8_t *definition = document.counter(u16(p));
            output = reinterpret_cast<const char *>(definition + 64);
            if (!outputs_.available(output)) { fail(ui::i18n::Message::midi_output_unavailable); return; }
            auto *state = hardware_.counters.state(u32(document.data() + document.core_offset() + 20), u16(p));
            if (!state) { fail(ui::i18n::Message::counter_memory_unavailable); return; }
            auto step = Counters::next(*state, definition, p[2]);
            program_[0] = definition[96];
            length = definition[96] >> 4 == 12 ? 2 : 3;
            program_[1] = length == 2 ? step.value : definition[97]; program_[2] = step.value;
            if (outputs_.send_patch(owner_, output, program_, length)) {
                hardware_.counters.accepted(*state, step);
                waiting_ = started_ = true; waiting_output_ = output;
            }
            return;
        }
        case 13:
            if (!outputs_.gate_midi_stream(reinterpret_cast<const char *>(p), p[72])) {
                fail(ui::i18n::Message::cannot_change_midi_gate); return;
            }
            started_ = true; complete_leaf(); return;
        case 12: {
            const auto &frame = frames_[depth_ - 1];
            if (!outputs_.select_midi_streams(*frame.document, frame.node)) {
                fail(ui::i18n::Message::cannot_select_midi_streams); return;
            }
            started_ = true; complete_leaf(); return;
        }
        case 11:
            if (!hardware_.relays.execute(reinterpret_cast<const char *>(p), p[32], u32(p + 33), now)) { fail(ui::i18n::Message::relay_operation_failed); return; }
            started_ = true; complete_leaf(); return;
        case 10: {
            const auto &frame = frames_[depth_ - 1];
            auto delivery = outputs_.bind_controls(*frame.document, frame.node, *this);
            if (delivery == midi::Bridge::Delivery::pending) return;
            if (delivery != midi::Bridge::Delivery::complete) { fail(ui::i18n::Message::cannot_install_patch_bindings); return; }
            started_ = true; complete_leaf(); return;
        }
        case 1: {
            const uint8_t *instrument = frames_[depth_ - 1].document->instrument(u16(p));
            output = reinterpret_cast<const char *>(instrument + 32);
            length = program_message(instrument, p); bytes = program_;
            break;
        }
        case 2: output = reinterpret_cast<const char *>(p); bytes = p + 32; length = u16(n + 2) - 32; break;
        case 3:
            if ((p[0] == 9 || p[0] == 10) && !leaving()) return;
            if (!invoke(StatePatch{p[0], u32(p + 1)})) { fail(ui::i18n::Message::application_operation_failed); return; }
            started_ = true;
            complete_leaf(); return;
        case 8: {
            midi::PlayMidiFilePatch settings;
            std::memcpy(settings.filename, p, 96); settings.outputs = u16(p + 96);
            settings.loops = u32(p + 98); settings.pre_delay = u32(p + 102); settings.post_delay = u32(p + 106);
            std::memcpy(&settings.speed, p + 110, 8); settings.playback_flags(p[118]); settings.transpose = int8_t(p[119]);
            if (!outputs_.play_midi_file(owner_, settings)) { fail(ui::i18n::Message::cannot_open_midi_file); return; }
            file_waiting_ = started_ = true; return;
        }
        case 9:
            if (!(n[1] ? outputs_.finish_midi_file() : outputs_.record_midi_file({u16(p), u16(p + 2)}))) {
                fail(ui::i18n::Message::midi_recording_failed); return;
            }
            started_ = true; complete_leaf(); return;
        case 15:
            if (!outputs_.looper_action(p[0],reinterpret_cast<const char *>(p + 1))) { fail(ui::i18n::Message::looper_command_rejected); return; }
            started_ = true; complete_leaf(); return;
        case 7:
            delay_started_ = now; delay_duration_ = u32(p);
            delaying_ = started_ = true;
            return;
        case 4:
            dispatch_stock(p[0]);
            return;
        default: fail(ui::i18n::Message::invalid_executable_patch); return;
        }
        if (!outputs_.available(output)) { fail(ui::i18n::Message::midi_output_unavailable); return; }
        if (outputs_.send_patch(owner_, output, bytes, length)) { waiting_ = started_ = true; waiting_output_ = output; }
    }
    void cancel() {
        if (file_waiting_) outputs_.cancel_midi_file(owner_);
        file_waiting_ = false;
        if (waiting_) outputs_.cancel_patch(owner_);
        waiting_ = delaying_ = false; depth_ = 0;
        finish(Status::idle);
    }
private:
    struct Frame { const Document *document; unsigned node, child; };
    struct Binding { const Document *document; unsigned node, operation; };
    Hardware &hardware_; PatchOutputs &outputs_; PatchSources &sources_;
    unsigned owner_; Document document_;
    CheckedArray<Frame> frames_;
    CheckedArray<Binding> bindings_;
    unsigned binding_count_ = 0, binding_cursor_ = 0;
    CheckedArray<Resource> resources_;
    struct CounterPin { Counters::State *state = nullptr; uint64_t generation = 0; };
    CheckedArray<CounterPin> counter_pins_;
    unsigned resource_count_ = 0;
    unsigned depth_ = 0, root_ = 0, completed_ = 0;
    uint32_t fingerprint_ = 0;
    uint32_t delay_started_ = 0, delay_duration_ = 0;
    bool delaying_ = false;
    uint8_t program_[14] = {};
    Status status_ = Status::idle;
    ui::i18n::Message error_ = ui::i18n::Message(ui::i18n::message_count);
    const char *waiting_output_ = nullptr;
    bool file_waiting_ = false;
    bool waiting_ = false, pinned_ = false, persistent_ = false, validating_ = false, reconstructing_ = false, started_ = false;
    bool invocation_prepared_ = false;
    bool leaving_scene_ = false;
    bool bindings_only_ = false;
    bool state_complete_ = true;
    bool describing_ = false;
    bool retain_counters_ = false;
    bool retained_owner_ = false;

    void reset() {
        leaving_scene_ = false;
        bindings_only_ = false;
        cancel(); error_ = ui::i18n::Message(ui::i18n::message_count); root_ = completed_ = resource_count_ = binding_count_ = binding_cursor_ = 0; started_ = false; state_complete_ = true;
    }
    void finish(Status status) {
        status_ = status;
        if (validating_) {
            validating_ = false;
            if (!describing_) outputs_.validation_context(*this, false);
        }
        if (status != Status::pending && status != Status::suspended) { document_ = Document(); depth_ = 0; }
        if (pinned_) { pinned_ = false; sources_.end(); }
        if (status != Status::pending && status != Status::suspended && invocation_prepared_) {
            invocation_prepared_ = false; outputs_.release_invocation(*this);
        }
        if (status != Status::pending && status != Status::suspended && !retain_counters_) {
            for (auto pin : counter_pins_) if (pin.state && pin.generation == hardware_.counters.generation()) hardware_.counters.release(pin.state);
            counter_pins_.clear();
        }
    }
    bool fail(ui::i18n::Message message) {
        if (file_waiting_) outputs_.cancel_midi_file(owner_);
        file_waiting_ = false;
        if (waiting_) outputs_.cancel_patch(owner_);
        waiting_ = false; error_ = message; hardware_.error(ui::i18n::text(message));
        finish(Status::failed); return false;
    }
    bool push(const Document *document, unsigned node) {
        if (node >= document->nodes()) return fail(ui::i18n::Message::invalid_patch_node);
        for (unsigned i = 0; i < depth_; ++i)
            if (frames_[i].document->data() == document->data() && frames_[i].node == node)
                return fail(ui::i18n::Message::patch_reference_cycle);
        if (depth_ == frames_.size()) {
            if (!validating_ && !reconstructing_) return fail(ui::i18n::Message::patch_traversal_not_prepared);
            if (!frames_.resize(depth_ + 1)) return fail(ui::i18n::Message::patch_traversal_memory_exhausted);
        }
        frames_[depth_++] = {document, node, 0};
        return true;
    }
    void hash(uint32_t value) { fingerprint_ = (fingerprint_ ^ value) * 16777619u; }
    const uint8_t *next_leaf(bool validating) {
        while (depth_) {
            Frame &f = frames_[depth_ - 1];
            const Document *document = f.document;
            const uint8_t *n = document->node(f.node), *p = n + 4;
            if (!f.child && validating) { hash(u32(document->data() + document->core_offset() + 20)); hash(f.node); }
            if (!describing_ && n[0] == 3 && (p[0] == 7 || p[0] == 8)) {
                if (f.child) { if (!validating) outputs_.selection_complete(p[0]); --depth_; continue; }
                ++f.child; unsigned node = 0;
                if (!bind_selection(validating, p[0], document, node)) return nullptr;
                if (node == 65535) { if (!validating) outputs_.selection_complete(p[0]); --depth_; continue; }
                if (!push(document, node)) return nullptr;
            } else if (n[0] == 10 || n[0] == 12) {
                if (!f.child) return n;
                if (f.child == 2 || bindings_only_) { --depth_; continue; }
                ++f.child;
                if (!push(document, u16(p))) return nullptr;
            } else if (n[0] == 5) {
                unsigned count = u16(p);
                if (f.child == count) { --depth_; continue; }
                unsigned node = u16(p + 2 + f.child++ * 2);
                if (!push(document, node)) return nullptr;
            } else if (n[0] == 6) {
                if (f.child) { --depth_; continue; }
                ++f.child;
                uint32_t revision = 0;
                if (u16(p) != 65535 && document->names_signature() != sources_.names_signature()) {
                    fail(ui::i18n::Message::setup_table_changed); return nullptr;
                }
                if (u16(p) != 65535 && !sources_.acquire(u16(p), document, revision)) {
                    fail(ui::i18n::Message::referenced_setup_missing); return nullptr;
                }
                if (validating) hash(revision);
                int node = document->named_patch(reinterpret_cast<const char *>(p + 2));
                if (node < 0) { fail(ui::i18n::Message::referenced_patch_missing); return nullptr; }
                if (!push(document, unsigned(node))) return nullptr;
            } else {
                if (validating && !describing_ && n[0] == 3 && !outputs_.preview_state(p[0], u32(p + 1))) {
                    fail(ui::i18n::Message::invalid_application_operation); return nullptr;
                }
                return n;
            }
        }
        return nullptr;
    }
    void advance_leaf() {
        auto &frame = frames_[depth_ - 1];
        const auto kind = frame.document->node(frame.node)[0];
        if (kind == 10 || kind == 12) ++frame.child;
        else --depth_;
    }
    void complete_leaf() { advance_leaf(); ++completed_; }
    bool bind_selection(bool validating, unsigned operation, const Document *&document, unsigned &node) {
        if (!validating || reconstructing_) {
            if (binding_cursor_ >= binding_count_ || bindings_[binding_cursor_].operation != operation)
                return fail(ui::i18n::Message::invalid_selected_patch_binding);
            const Binding &binding = bindings_[binding_cursor_++];
            document = binding.document; node = binding.node; return true;
        }
        if (!outputs_.selection(operation, document, node)) return fail(ui::i18n::Message::no_patch_selected);
        if (binding_count_ == bindings_.size() && !bindings_.resize(binding_count_ + 1)) return fail(ui::i18n::Message::patch_binding_memory_exhausted);
        bindings_[binding_count_++] = {document, node, operation};
        if (node != 65535) hash(checksum(document->data(), document->length()));
        return true;
    }
    void dispatch_stock(uint8_t buttons) {
        if (!leaving()) return;
        if (!hardware_.release_keyboard()) return;
        // Count the visit before checkpointing, so a return resumes after it.
        ++completed_; if (depth_) --depth_;
        started_ = true; status_ = Status::suspended;
        if (!outputs_.stock(buttons, *this)) fail(ui::i18n::Message::firmware_switch_failed);
    }
    bool resource(const char *output, unsigned channel, unsigned control, int expected = -1) {
        Resource value = {}; std::snprintf(value.output, sizeof(value.output), "%s", output); value.channel = channel; value.control = control;
        for (unsigned i = 0; i < resource_count_; ++i)
            if (resources_[i].channel == channel && resources_[i].control == control && !std::strcmp(resources_[i].output, output)) {
                resources_[i].value = expected; return true;
            }
        if (resource_count_ == resources_.size() && !resources_.resize(resource_count_ + 1)) return fail(ui::i18n::Message::patch_ownership_memory_exhausted);
        value.value = expected; resources_[resource_count_++] = value; return true;
    }
    unsigned program_message(const uint8_t *instrument, const uint8_t *patch) {
        unsigned length = 0;
        auto cc = [&](uint8_t controller, uint8_t value) {
            if (value != 255) { program_[length++] = 0xb0 | instrument[64]; program_[length++] = controller; program_[length++] = value; }
        };
        cc(0, patch[3]); cc(32, patch[4]);
        program_[length++] = 0xc0 | instrument[64]; program_[length++] = patch[2];
        cc(7, patch[5]); cc(10, patch[6]); return length;
    }
    bool prepare_message(const char *output, const uint8_t *bytes, unsigned length) {
        return describing_ || outputs_.prepare_message(*this, output, bytes, length)
            || fail(ui::i18n::Message::midi_state_memory_unavailable);
    }
    bool program_resources(const char *output, unsigned channel, uint8_t program) {
        int msb = -1, lsb = -1;
        for (unsigned i = 0; i < resource_count_; ++i) {
            auto &value = resources_[i];
            if (value.channel != channel || std::strcmp(value.output, output)) continue;
            if (value.control == 0) msb = value.value;
            else if (value.control == 32) lsb = value.value;
            else value.value = -1;
        }
        return resource(output, channel, 128, program)
            && (msb < 0 || resource(output, channel, 130, msb))
            && (lsb < 0 || resource(output, channel, 131, lsb));
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(patch_collect)
#endif
    bool collect(const uint8_t *node, const Document &document) {
        const uint8_t *p = node + 4;
        if (node[0] == 1) {
            const uint8_t *instrument = document.instrument(u16(p));
            const char *output = reinterpret_cast<const char *>(instrument + 32);
            if (!prepare_message(output, program_, program_message(instrument, p))) return false;
            unsigned channel = instrument[64];
            if (p[3] != 255 && !resource(output, channel, 0, p[3])) return false;
            if (p[4] != 255 && !resource(output, channel, 32, p[4])) return false;
            if (!program_resources(output, channel, p[2])) return false;
            if (p[5] != 255 && !resource(output, channel, 7, p[5])) return false;
            if (p[6] != 255 && !resource(output, channel, 10, p[6])) return false;
        } else if (node[0] == 2) {
            const char *output = reinterpret_cast<const char *>(p);
            if (!prepare_message(output, p + 32, u16(node + 2) - 32)) return false;
            if (node[1] & 1) {
                if (u16(node + 2) == 34 && p[32] >> 4 == 12)
                    return program_resources(output, p[32] & 15, p[33]);
                state_complete_ = false; return resource(output, 256, 256);
            }
            if (node[1] == 4) {
                if (!resource(output, p[32] & 15, 256 + (p[34] << 7) + p[37], (p[40] << 7) + p[43])) return false;
                for (unsigned c : {99u, 98u, 6u, 38u}) if (!resource(output, p[32] & 15, c)) return false;
                return true;
            }
            if (node[1] == 10) {
                midi::Parameter parameter;
                if (!parameter.decode_messages(p + 32, u16(node + 2) - 32)) return false;
                if (parameter.kind == midi::Parameter::cc14)
                    return resource(output, parameter.channel, parameter.address, parameter.value >> 7)
                        && resource(output, parameter.channel, parameter.address + 32, parameter.value & 127);
                unsigned base = parameter.kind == midi::Parameter::nrpn7 ? 16640 : parameter.kind == midi::Parameter::rpn14 ? 33024 : 256;
                if (!resource(output, parameter.channel, base + parameter.address, parameter.value)) return false;
                for (unsigned i = 0; i < parameter.messages(); ++i)
                    if (!resource(output, parameter.channel, p[33 + i * 3])) return false;
                return true;
            }
            for (unsigned offset = 32; offset < u16(node + 2); offset += 3) {
                unsigned status = p[offset], control = status >> 4 == 14 ? 129 : p[offset + 1];
                int expected = status >> 4 == 14 ? p[offset + 1] | (p[offset + 2] << 7) : p[offset + 2];
                if ((control == 6 || control == 38 || control >= 96) && status >> 4 == 11) state_complete_ = false;
                if (!resource(output, status & 15, control, expected)) return false;
            }
        } else if (node[0] == 14 || node[0] == 16) {
            if (describing_) { state_complete_ = false; return true; }
            const uint8_t *definition = document.counter(u16(p));
            const char *output = reinterpret_cast<const char *>(node[0] == 16 ? p + 2 : definition + 64);
            const uint8_t status = node[0] == 16 ? uint8_t((definition[96] & 0xf0) | (p[34] - 1)) : definition[96];
            const uint8_t message[] = {status, uint8_t(definition[96] >> 4 == 12 ? 0 : definition[97]), 0};
            if (!prepare_message(output, message, definition[96] >> 4 == 12 ? 2 : 3)) return false;
            const auto generation = hardware_.counters.generation();
            if (!counter_pins_.empty() && counter_pins_[0].generation != generation) counter_pins_.clear();
            auto *state = hardware_.counters.state(u32(document.data() + document.core_offset() + 20), u16(p));
            if (!state || std::none_of(counter_pins_.begin(), counter_pins_.end(), [state](const CounterPin &pin) { return pin.state == state; })) {
                if (!counter_pins_.resize(counter_pins_.size() + 1)) return fail(ui::i18n::Message::counter_reservation_memory_unavailable);
                state = hardware_.counters.acquire(u32(document.data() + document.core_offset() + 20), u16(p), definition[98]);
                if (!state) { counter_pins_.resize(counter_pins_.size() - 1); return fail(ui::i18n::Message::counter_memory_unavailable); }
                counter_pins_.back() = {state, generation};
            }
            state_complete_ = false;
            return resource(output, status & 15,
                definition[96] >> 4 == 12 ? 128 : definition[97]);
        } else if (node[0] == 8) {
            state_complete_ = false;
            unsigned mask = u16(p + 96);
            for (const auto &out : hardware_.midi_outputs()) if ((mask & (1u << out.route)) && !resource(out.name, 256, 256)) return false;
        } else if (node[0] != 7) state_complete_ = false;
        return true;
    }
    bool leaving() {
        auto delivery = outputs_.prepare_leave(*this);
        if (delivery == midi::Bridge::Delivery::pending) return false;
        if (delivery != midi::Bridge::Delivery::complete) { fail(ui::i18n::Message::switch_cleanup_unknown); return false; }
        return true;
    }
};
} // namespace cntrl
