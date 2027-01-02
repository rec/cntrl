#pragma once
#include "ui/messages.h"
#include "ui/presentation.h"
#include "ui/prompts.h"
#include "ui/fonts.h"
#include "patch_executor.h"
#include "midi_recorder_controls.h"
#include "switch_gestures.h"
#include "control_bindings.h"
#include "memory.h"
#include "checked_list.h"

namespace cntrl {
class Switches : public CheckedHeapAllocation {
public:
    static constexpr unsigned capacity = 8;
    Switches(Hardware &hardware, PatchOutputs &outputs, PatchSources &sources, unsigned page = ~0u, unsigned owner = 0)
        : hardware_(hardware), outputs_(outputs), sources_(sources), page_(page), owner_(owner), rendering_(page == ~0u) {}
    ~Switches() { destroy_states(); unpin(); if (pending_invocation_) sources_.end(); }
    bool open() const { return open_ || pending_invocation_; }
    void language_changed() { if (open_) render(); }
    bool performance() const { return bool(bindings_); }
    bool scene_active() const { return open_ && bindings_.scene(); }
    bool scene_owns_song_navigation() const { return open_ && bindings_.scene_owns_song_navigation(); }
    bool inspecting() const { return bool(inspection_); }
    void finish_inspection() { inspection_.reset(); }
    bool inspect(const Document &document, unsigned node) {
        if (node >= document.nodes() || document.node(node)[0] != 10
            || !ControlBindings{document.node(node) + 4}.scene()) return false;
        std::unique_ptr<Switches> candidate(new (std::nothrow) Switches(hardware_, outputs_, sources_, page_, owner_));
        if (!candidate || !candidate->bound_.resize(document.length())) return false;
        std::memcpy(candidate->bound_.data, document.data(), document.length());
        Document copy;
        if (!copy.load(candidate->bound_.data, candidate->bound_.size, hardware_)) return false;
        if (document.data() == document_.data() && scope_source_) {
            candidate->scope_source_.reset(new (std::nothrow) BindingDocument);
            if (!candidate->scope_source_
                || !candidate->scope_source_->copy(scope_source_->document, hardware_)) return false;
            candidate->context_song_ = scope_song_;
        }
        candidate->initialize(copy, 0, {copy.node(node) + 4}, true);
        if (!candidate->open_) return false;
        inspection_ = std::move(candidate);
        return true;
    }
    bool inspect_active() {
        if (!scene_active()) return false;
        for (unsigned node = 0; node < document_.nodes(); ++node)
            if (document_.node(node) + 4 == bindings_.data) return inspect(document_, node);
        return false;
    }
    Pane inspection_pane(unsigned window, unsigned windows) const {
        Pane pane;
        if (!inspection_ || !windows) return pane;
        const auto &view = *inspection_;
        pane.graphics = view.document_.graphics(1);
        for (auto &line : pane.lines) line.graphics = pane.graphics;
        std::snprintf(pane.lines[0].text, 64, "Inspect: %s", view.bindings_.title());
        unsigned row = 1;
        for (unsigned i = window; i < view.count_; i += windows) {
            const auto &state = view.states_[i];
            if (state.document->node(u16(state.record + 2))[0] == 21) continue;
            char label[48];
            view.switch_text(state, label, sizeof(label), reinterpret_cast<const char *>(state.record + 6));
            const auto *saved = saved_cycle(state);
            if (state.cycle_source()) {
                std::snprintf(pane.lines[row++].text, 64, "%s | %s", label, view.source_caption(state));
            } else if (state.is_cycle()) {
                const unsigned step = state.cycle_offsets.empty() ? (saved ? saved->step : 0) : view.cycle_position(state);
                if (step) std::snprintf(pane.lines[row++].text, 64, "%s | %u/%u", label, step, u16(state.cycle_steps()));
                else std::snprintf(pane.lines[row++].text, 64, "%s | Unknown", label);
            } else {
                const int match = view.match(state.on[0]);
                std::snprintf(pane.lines[row++].text, 64, "%s%s", label,
                    match == 1 ? " | On" : match == 2 ? " | Partial" : match == 0 ? " | Other" : " | Unknown");
            }
        }
        if (!window) if (const auto *files = outputs_.midi_scene_files()) {
            if (files->looper.configured())
                std::snprintf(pane.lines[row++].text, 64, "Loop: %s", MidiRecorderControls::loop_status(*files));
            std::snprintf(pane.lines[row++].text, 64, "File: %s", MidiRecorderControls::recording_status(*files));
        }
        ui::Prompt prompt(hardware_);
        prompt.add(ControlRole::back, ui::i18n::text(ui::i18n::Message::back));
        std::snprintf(pane.lines[row].text, 64, "%s", prompt.text());
        for (unsigned i = 0; i <= row; ++i) {
            pane.lines[i].y = int16_t(i * hardware_.display_height() / (row + 1));
            pane.lines[i].fit = true;
        }
        return pane;
    }
    unsigned revision() const { return revision_; }
    ExpressionAssignment expression(unsigned input) const { return resolved_ ? resolved_->expressions[input] : ExpressionAssignment{}; }
    bool binding_context(const Document *document = nullptr, unsigned song = ~0u) {
        if (!document) { context_.reset(); return true; }
        if (song != ~0u && (song >= document->nodes() || document->node(song)[0] != 10)) return false;
        std::unique_ptr<BindingDocument> candidate(new (std::nothrow) BindingDocument);
        if (!candidate || !candidate->copy(*document, hardware_)) return false;
        context_ = std::move(candidate);
        context_song_ = song;
        return true;
    }
    void refresh() { rendering_ = dirty_ = true; }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(switches_artwork_document)
#endif
    const Document *artwork_document(uint32_t generation) const {
        if (!open_) return nullptr;
        if (document_.valid() && document_.artwork_generation() == generation) return &document_;
        if (scope_source_ && scope_source_->document.artwork_generation() == generation) return &scope_source_->document;
        return nullptr;
    }
    uint8_t page_chord(unsigned direction) const {
        if (!open_ || !bindings_) return 0;
        if (auto mask = bindings_.page_chord(direction)) return mask;
        if (scope_source_ && scope_song_ != ~0u)
            return ControlBindings{scope_source_->document.node(scope_song_) + 4}.page_chord(direction);
        return 0;
    }
    void bank_context(unsigned bank, unsigned page) { bank_ = int(bank); bank_page_ = int(page); dirty_ = true; }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(switches_bind_controls)
#endif
    midi::Bridge::Delivery bind_controls(const Document &document, unsigned node, PatchExecutor &invocation) {
        if (pending_invocation_ && pending_invocation_ != &invocation) return midi::Bridge::Delivery::pending;
        if (!pending_invocation_ && invocation.bindings_only() && scene_active() && !closing_
            && document_.length() == document.length() && node < document_.nodes()
            && document_.node(node) + 4 == bindings_.data
            && !std::memcmp(document_.data(), document.data(), document.length()))
            return midi::Bridge::Delivery::complete;
        if (!pending_invocation_ || pending_node_ != node || pending_source_ != document.data()) {
            prepared_controls_.reset();
            if (!pending_.resize(document.length())) return midi::Bridge::Delivery::cancelled;
            std::memcpy(pending_.data, document.data(), document.length());
            if (!pending_document_.load(pending_.data, pending_.size, hardware_)) { pending_.clear(); return midi::Bridge::Delivery::cancelled; }
            prepared_controls_.reset(new (std::nothrow) Switches(hardware_, outputs_, sources_, page_, owner_));
            if (!prepared_controls_) { pending_.clear(); return midi::Bridge::Delivery::cancelled; }
            const auto *context = owns(invocation) ? scope_source_.get() : context_.get();
            if (context) {
                auto &candidate = *prepared_controls_;
                candidate.scope_source_.reset(new (std::nothrow) BindingDocument);
                if (!candidate.scope_source_ || !candidate.scope_source_->copy(context->document, hardware_)) {
                    prepared_controls_.reset(); pending_.clear(); return midi::Bridge::Delivery::cancelled;
                }
                candidate.context_song_ = owns(invocation) ? scope_song_ : context_song_;
            }
            prepared_controls_->initialize(pending_document_, held_, ControlBindings{pending_document_.node(node) + 4});
            if (!prepared_controls_->open_) { prepared_controls_.reset(); pending_.clear(); return midi::Bridge::Delivery::cancelled; }
            if (invocation.bindings_only())
                if (auto *files = outputs_.midi_scene_files()) files->stop_arpeggio(true);
            if (!pending_invocation_) sources_.begin();
            pending_invocation_ = &invocation; pending_node_ = node; pending_source_ = document.data();
        }
        return prepare_leave(invocation);
    }
    std::optional<uint16_t> debounce_ms(unsigned button) const {
        if (!open_ || closing_) return std::nullopt;
        for (unsigned i = 0; i < count_; ++i)
            if (states_[i].record[0] == button && states_[i].settings
                && (!states_[i].recorder || !unavailable_recorder(*states_[i].recorder)))
                return u16(states_[i].settings + gesture_debounce_offset);
        return std::nullopt;
    }
    bool closing() const { return closing_; }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(switches_shift)
#endif
    bool shift(bool enabled) {
        if (!open_) return false;
        enabled = enabled && !closing_;
        if (shifted_ == enabled) return true;
        shifted_ = enabled; dirty_ = true;
        for (unsigned i = 0; i < count_; ++i) {
            auto &s = states_[i];
            if (!s.shifted) continue;
            if (held_ & (1u << s.record[0])) continue;
            s.input_layer = shifted_ && s.shifted;
            s.settings = s.input_layer ? (u16(s.shifted + 4 + gesture_debounce_offset) ? s.shifted + 4 : nullptr)
                : gestures(s.record[0]);
            s.gesture.reset(s.settings);
        }
        return true;
    }
    bool abandoned() const { return abandoned_; }
    bool owns(const PatchExecutor &executor) const {
        for (unsigned i = 0; i < count_; ++i) if (&states_[i].executor == &executor) return true;
        return false;
    }
    midi::Bridge::Delivery prepare_scene_departure(PatchExecutor &invocation) {
        return !open_ || bindings_.scene_cleanup() == 65535
            ? midi::Bridge::Delivery::complete : prepare_leave(invocation);
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(switches_prepare_leave)
#endif
    midi::Bridge::Delivery prepare_leave(PatchExecutor &invocation) {
        if (!open_) return midi::Bridge::Delivery::complete;
        const bool first = !closing_;
        closing_ = dirty_ = true; shifted_ = false;
        clear_events(); transition_ = 0;
        bool done = true;
        for (unsigned i = 0; i < count_; ++i) {
            auto &s = states_[i];
            if (&s.executor == &invocation) continue;
            s.requested = false;
            if (!s.owned) s.active = false;
            if (first && invocation.bindings_only() && s.executor.playing_file())
                s.executor.cancel();
            if (first) cancel_gestures(s);
            if (s.unknown) return midi::Bridge::Delivery::cancelled;
            if (s.executor.busy() || s.active || s.presses || s.queued) done = false;
        }
        if (!done) return midi::Bridge::Delivery::pending;
        if (bindings_.scene_cleanup() != 65535
            && (!owns(invocation) || !finish_scene_cleanup())) return midi::Bridge::Delivery::pending;
        return midi::Bridge::Delivery::complete;
    }
    // Targets with flash placement keep page setup out of instruction RAM.
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(switches_enter)
#endif
    bool enter(const Document &document, uint32_t held, ControlBindings bindings = {}) {
        Switches candidate(hardware_, outputs_, sources_, page_, owner_);
        candidate.initialize(document, held, bindings);
        if (!candidate.open_) return false;
        adopt(candidate); return true;
    }
private:
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(switches_adopt)
#endif
    void adopt(Switches &candidate) {
        scene_cleanup_.reset();
        destroy_states(); unpin();
        state_storage_.swap(candidate.state_storage_); states_ = candidate.states_; candidate.states_ = nullptr;
        count_ = candidate.count_; candidate.count_ = 0;
        document_ = candidate.document_; bindings_ = candidate.bindings_; ++revision_;
        recorder_refresh_ = 0;
        resolved_ = std::move(candidate.resolved_);
        scope_source_ = std::move(candidate.scope_source_);
        scope_song_ = candidate.context_song_;
        live_tempo_ = candidate.live_tempo_;
        tempo_ = candidate.tempo_;
        for (unsigned i = 0; i < count_; ++i) {
            if (states_[i].document == &candidate.document_) states_[i].document = &document_;
            if (resolved_ && resolved_->switches[i].document == &candidate.document_) resolved_->switches[i].document = &document_;
        }
        pinned_ = candidate.pinned_; candidate.pinned_ = false;
        held_ = disarmed_ = candidate.held_; open_ = dirty_ = true; closing_ = abandoned_ = shifted_ = false;
        selected_ = last_pressed_ = -1; clear_events(); transition_ = 0; hooks_enabled_ = candidate.hooks_enabled_; exit_started_ = false;
        render();
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(switches_initialize)
#endif
    void initialize(const Document &document, uint32_t held, ControlBindings bindings,
                    bool inspection = false) {
        document_ = document;
        resolved_.reset();
        if (bindings) {
            resolved_.reset(new (std::nothrow) ResolvedBindings);
            if (!resolved_) { hardware_.error(ui::i18n::text(ui::i18n::Message::switch_state_memory_exhausted)); return; }
            unsigned inheritance = bindings.data[-3];
            bool merged = true;
            if (scope_source_) {
                const auto &source = scope_source_->document;
                merged = merged && resolved_->scope(source, 0, "", inheritance);
                if (context_song_ != ~0u)
                    merged = merged && resolved_->overlay(source, {source.node(context_song_) + 4}, inheritance & 1, inheritance & 2);
            } else merged = resolved_->scope(document_, 0, "", inheritance);
            if (!merged || !resolved_->overlay(document_, bindings, true, true)) {
                hardware_.error("Too many inherited switch bindings"); return;
            }
            for (unsigned i = 0; !inspection && i < 4; ++i) if (resolved_->expressions[i].channel && !outputs_.expression_available(i)) {
                hardware_.error(ui::i18n::text(ui::i18n::Message::cannot_install_patch_bindings)); return;
            }
        }
        const unsigned count = bindings ? resolved_->count : document.switches();
        if (!state_storage_.resize(count * sizeof(State))) { hardware_.error(ui::i18n::text(ui::i18n::Message::switch_state_memory_exhausted)); return; }
        states_ = reinterpret_cast<State *>(state_storage_.data);
        for (unsigned i = 0; i < count; ++i) new (states_ + i) State(hardware_, outputs_, sources_, owner_ + i);
        count_ = count;
        unpin(); sources_.begin(); pinned_ = true;
        document_ = document; bindings_ = bindings; ++revision_;
        live_tempo_ = false;
        if (const char *status = bindings_.scene_status()) live_tempo_ = std::strstr(status, "\xef\x80\x80") != nullptr;
        count_ = count; held_ = disarmed_ = held;
        open_ = dirty_ = true; closing_ = abandoned_ = false;
        shifted_ = false;
        selected_ = -1; clear_events(); transition_ = 0; hooks_enabled_ = false; exit_started_ = false;
        for (unsigned i = 0; i < count_; ++i) {
            State &s = states_[i]; s.executor.cancel();
            s.document = bindings_ ? resolved_->switches[i].document : &document_;
            s.visual = bindings_ ? resolved_->switches[i].visual : nullptr;
            s.record = bindings_ ? resolved_->switches[i].record : document_.switch_assignment(i);
            const auto *on = s.document->node(u16(s.record + 2));
            if (inspection) {
                if ((on[0] == 21) ||
                    (s.is_cycle() ? prepare_cycle(s, true)
                                  : s.executor.describe(*s.document, u16(s.record + 2)) && capture(s.on[0], s.executor))) continue;
                open_ = false; unpin(); return;
            }
            if (bindings_.scene() && on && on[0] == 21 && bindings_.find(s.record[0]) == s.record) {
                for (unsigned j = 0; j < i; ++j) {
                    const auto &prior = states_[j];
                    if (prior.recorder && prior.document->node(u16(prior.record + 2)) == on) {
                        s.recorder = prior.recorder; break;
                    }
                }
                if (!s.recorder) {
                    s.recorder_owner.reset(new (std::nothrow) MidiRecorderControls(on + 4));
                    if (!s.recorder_owner) { hardware_.error("MIDI recorder memory unavailable"); open_ = false; unpin(); return; }
                    s.recorder = s.recorder_owner.get();
                }
                for (unsigned j = 0; j < bindings_.count() && bindings_.record(j) != s.record; ++j)
                    if (u16(bindings_.record(j) + 2) == u16(s.record + 2)) ++s.recorder_slot;
                ++s.recorder->count;
                s.recorder->mask |= 1u << s.record[0];
                s.settings = s.recorder->gesture(s.recorder_slot);
                s.gesture.reset(s.settings);
                continue;
            }
            if (!s.executor.retain_owner()) { hardware_.error(ui::i18n::text(ui::i18n::Message::switch_delivery_memory_unavailable)); open_ = false; unpin(); return; }
            if (bindings_ && u16(s.record + 70) == 65534)
                live_tempo_ = live_tempo_ || std::strstr(reinterpret_cast<const char *>(s.record + 6), "\xef\x80\x80");
            s.actions = s.record + 2; s.shifted = bindings_ ? (u16(s.record + binding_shifted_offset) != 65535 ? s.record + binding_shifted_offset : nullptr) : document_.switch_shifted(s.record[0]);
            s.layer = s.input_layer = false;
            s.settings = gestures(s.record[0]);
            s.hooks = bindings_ ? (u16(s.record + binding_hooks_offset) != 65535 || u16(s.record + binding_hooks_offset + 2) != 65535 ? s.record + binding_hooks_offset : nullptr) : document_.switch_hooks(s.record[0]);
            if (s.hooks && (u16(s.hooks) != 65535 || u16(s.hooks + 2) != 65535)) hooks_enabled_ = true;
            if (s.shifted || s.is_cycle() || (s.button_mask() && midi_trigger_record(i))) hooks_enabled_ = true;
            for (unsigned layer = 0; layer < 2; ++layer) {
                s.on[layer].count = s.off[layer].count = 0;
                s.on[layer].complete = s.off[layer].complete = false;
            }
            s.gesture.reset(s.settings); clear_queue(s);
            s.requested = s.active = s.unknown = s.failed = s.owned = false; s.presses = 0;
            s.resource_count = 0;
            constexpr unsigned layer_actions = 2 + gesture_event_count;
            for (unsigned branch = 0; branch < 2 * layer_actions + 2; ++branch) {
                unsigned layer = branch / layer_actions, part = branch % layer_actions, node = 65535;
                if (branch < 2 * layer_actions) {
                    const uint8_t *actions = layer ? s.shifted : s.record + 2;
                    const uint8_t *settings = layer ? (s.shifted && u16(s.shifted + 4 + gesture_debounce_offset) ? s.shifted + 4 : nullptr) : s.settings;
                    if (actions && part < 2) node = u16(actions + part * 2);
                    else if (settings) node = u16(settings + (part - 2) * 2);
                } else if (s.hooks) node = u16(s.hooks + (branch - 2 * layer_actions) * 2);
                if (node == 65535) continue;
                if (!s.executor.start(*s.document, node, s.record[1] != 0 || s.settings || s.hooks || s.shifted)) {
                    s.executor.cancel(); open_ = false; unpin(); return;
                }
                unsigned resources_count = s.executor.resource_count();
                if (branch < 2 * layer_actions && part < 2 && !s.is_cycle()) {
                    Pattern &pattern = part ? s.off[layer] : s.on[layer];
                    if (!capture(pattern, s.executor)) {
                        s.executor.cancel(); hardware_.error(ui::i18n::text(ui::i18n::Message::switch_state_memory_exhausted)); open_ = false; unpin(); return;
                    }
                }
                if (!s.resources.resize(s.resource_count + resources_count)) {
                    s.executor.cancel(); hardware_.error(ui::i18n::text(ui::i18n::Message::switch_ownership_memory_exhausted)); open_ = false; unpin(); return;
                }
                if (resources_count) std::memcpy(s.resources.data() + s.resource_count, s.executor.resources(), resources_count * sizeof(PatchExecutor::Resource));
                s.resource_count += resources_count; s.executor.cancel();
            }
            if (s.is_cycle() && !prepare_cycle(s)) {
                hardware_.error(ui::i18n::text(ui::i18n::Message::switch_state_memory_exhausted));
                open_ = false; unpin(); return;
            }
            for (unsigned j = 0; j < i; ++j)
                for (unsigned a = 0; a < s.resource_count; ++a)
                    for (unsigned b = 0; b < states_[j].resource_count; ++b)
                        if ((s.record[1] || states_[j].record[1]) && (s.resources[a].channel == 256 || states_[j].resources[b].channel == 256)
                            && s.resources[a].overlaps(states_[j].resources[b])) {
                            hardware_.error(ui::i18n::text(ui::i18n::Message::switches_overlap)); open_ = false; unpin(); return;
                        }
            s.baseline_resources = s.resource_count;
            synchronize(s);
        }
        if (live_tempo_) tempo_ = outputs_.display_tempo();
    }
public:
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(switches_button)
#endif
    void button(unsigned button, bool down, uint32_t now = 0) {
        if (!open_ || button >= 32 || (!bindings_ && button >= document_.inputs())) return;
        unsigned bit = 1u << button;
        if (bool(held_ & bit) == down) return;
        const bool disarmed = disarmed_ & bit;
        if (bindings_.scene() && !outputs_.song_navigation_active() && button == hardware_.control_input(ControlRole::back)) {
            held_ = down ? held_ | bit : held_ & ~bit;
            if (!down) disarmed_ &= ~bit;
            else if (!(disarmed_ & bit) && !closing_) close();
            return;
        }
        if (down) {
            for (unsigned i = 0; i < count_; ++i) {
                auto &state = states_[i];
                if (!state.recorder && state.record[0] == button && (!state.record[1] || (!state.requested && !state.active))
                    && !outputs_.prepare_owner_cycle(state.executor)) { hardware_.error(ui::i18n::text(ui::i18n::Message::switch_delivery_memory_unavailable)); return; }
            }
            // A tick can recognize three gesture actions. Reserve its release
            // bookkeeping before accepting the edge.
            if (hooks_enabled_ && !events_.reserve(event_count_ + 3)) { hardware_.error(ui::i18n::text(ui::i18n::Message::switch_event_memory_unavailable)); return; }
            for (unsigned i = 0; i < count_; ++i) if (!states_[i].recorder && states_[i].record[0] == button
                && (hooks_enabled_ || states_[i].settings || states_[i].hooks || states_[i].shifted || states_[i].is_cycle()))
                    if (!states_[i].queue.reserve(states_[i].queued + 3)) { hardware_.error(ui::i18n::text(ui::i18n::Message::switch_action_memory_unavailable)); return; }
        }
        held_ = down ? held_ | bit : held_ & ~bit;
        if (!down) disarmed_ &= ~bit;
        if (!bindings_ && button == hardware_.control_input(ControlRole::back) && down) { close(); return; }
        if (closing_) return;
        for (unsigned i = 0; i < count_; ++i) {
            auto &s = states_[i]; if (s.record[0] != button || (disarmed_ & bit)) continue;
            if (s.recorder) {
                if (unavailable_recorder(*s.recorder)) continue;
                if (s.settings) {
                    s.gesture.input(down, now);
                    tick_recorder(s, now);
                } else if (down) {
                    press_recorder(s, 0);
                    dirty_ = true;
                }
                continue;
            }
            if (down && s.shifted) {
                bool layer = shifted_;
                if (s.input_layer != layer) {
                    s.input_layer = layer;
                    s.settings = layer ? (u16(s.shifted + 4 + gesture_debounce_offset) ? s.shifted + 4 : nullptr)
                        : gestures(button);
                    s.gesture.reset(s.settings);
                }
            }
            synchronize(s);
            if (s.settings) {
                if (!s.gesture.configured()) s.gesture.reset(s.settings);
                s.gesture.input(down, now); continue;
            }
            const uint8_t *actions = s.input_layer ? s.shifted : s.record + 2;
            if (s.is_cycle()) {
                if (!disarmed && (s.record[1] == switch_cycle_both || down == (s.record[1] == switch_cycle_press)))
                    action(i, cycle_edge, 0);
            } else if (s.record[1] == switch_press) { if (down) action(i, u16(actions), 0); }
            else action(i, 0, down ? 1 : 2);
            dirty_ = true;
        }
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(switches_stop)
#endif
    void stop() {
        // Setup replacement cancels actions, including repeating release hooks.
        finish_inspection();
        scene_cleanup_.reset();
        if (pending_invocation_) { pending_invocation_ = nullptr; sources_.end(); }
        prepared_controls_.reset(); pending_.clear(); pending_document_ = Document();
        destroy_states(); unpin(); bound_.clear(); bindings_ = {}; scope_source_.reset(); context_.reset(); resolved_ = {};
        clear_events(); held_ = disarmed_ = 0; transition_ = 0;
        cycle_positions_.release();
        open_ = closing_ = shifted_ = hooks_enabled_ = false; ++revision_;
    }
    bool midi_trigger(unsigned input, const midi::Packet &packet) {
        if (!open_ || closing_) return false;
        bool consume = false;
        for (unsigned i = 0; i < count_; ++i) {
            const auto *trigger = midi_trigger_record(i);
            if (!trigger || trigger[0] != input || trigger[1] != packet.bytes[0]
                || trigger[2] != packet.bytes[1] || (trigger[3] != 255 && trigger[3] != packet.bytes[2])) continue;
            auto &state = states_[i];
            if (state.recorder || state.settings || state.shifted) continue;
            if (!outputs_.prepare_owner_cycle(state.executor)) {
                hardware_.error(ui::i18n::text(ui::i18n::Message::switch_delivery_memory_unavailable));
                continue;
            }
            const bool standalone = !state.button_mask();
            if ((!standalone && !events_.reserve(event_count_ + 1)) || !state.queue.reserve(state.queued + 1)) {
                hardware_.error(ui::i18n::text(ui::i18n::Message::switch_event_memory_unavailable));
                continue;
            }
            const uint8_t value = packet.bytes[0] >> 4 == 11 ? packet.bytes[2] : 255;
            const unsigned node = state.is_cycle() ? cycle_edge : u16(state.actions);
            if (standalone) {
                if (!queue_node(state, node, value)) continue;
                dirty_ = true;
            } else action(i, node, 0, value);
            consume = consume || trigger[4];
        }
        return consume;
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(switches_close)
#endif
    void close() {
        if (!open_) return;
        if (closing_) {
            scene_cleanup_.reset();
            for (unsigned i = 0; i < count_; ++i) states_[i].executor.cancel();
            open_ = false; abandoned_ = true; unpin(); return;
        }
        if (transition_ == 1 && selected_ >= 0 && !states_[selected_].queued) selected_ = -1;
        else if (transition_ == 2 && event_count_)
            selected_ = states_[events_[0].index].queued ? -1 : int(events_[0].index);
        closing_ = dirty_ = true; shifted_ = false;
        clear_events(); transition_ = 0;
        for (unsigned i = 0; i < count_; ++i) {
            auto &s = states_[i];
            s.requested = false;
            if (!s.owned) s.active = false;
            cancel_gestures(s);
        }
    }
    void tick(uint32_t now = 0, std::optional<uint32_t> held = std::nullopt) {
        if (held) held_ = *held;
        if (!open_) { install_pending(); return; }
        recorder_now_ = now;
        if (uint32_t(now - recorder_refresh_) >= 200) {
            recorder_refresh_ = now;
            for (unsigned i = 0; i < count_; ++i)
                if (states_[i].recorder_owner || states_[i].cycle_source()) { dirty_ = true; break; }
        }
        bool boundary = outputs_.song_boundary();
        if (boundary != boundary_) { boundary_ = boundary; dirty_ = true; }
        ScreenGraphics song;
        bool styled = outputs_.song_style(song);
        if (styled != song_styled_ || (styled && (song.foreground != song_foreground_ || song.background != song_background_ || song.font != song_font_))) {
            song_styled_ = styled; song_foreground_ = song.foreground; song_background_ = song.background; song_font_ = song.font; dirty_ = true;
        }
        const unsigned value_revision = hardware_.counters.revision() + hardware_.values.revision();
        if (value_revision_ != value_revision) {
            value_revision_ = value_revision; dirty_ = true;
        }
        if (const auto *state = outputs_.midi_state()) {
            if (state->revision() != state_revision_) { state_revision_ = state->revision(); dirty_ = true; }
        }
        if (!closing_ && event_count_) select();
        bool done = true;
        for (unsigned i = 0; i < count_; ++i) {
            auto &s = states_[i];
            if (s.recorder) {
                if (!closing_ && !unavailable_recorder(*s.recorder)) tick_recorder(s, now);
                continue;
            }
            synchronize(s);
            bool overflow = false;
            s.gesture.tick(now, !s.executor.busy() && !s.queued && !event_count_, [&](unsigned event) {
                const uint8_t *actions = s.input_layer ? s.shifted : s.record + 2;
                unsigned node = event ? u16(s.settings + (event - 1) * 2) : u16(actions);
                if (node == 65535) return;
                if (hooks_enabled_ ? event_count_ == events_.capacity() : s.queued == s.queue.capacity()) { overflow = true; return; }
                action(i, node, 0); dirty_ = true;
            });
            if (overflow) {
                s.gesture.reset(); clear_queue(s); s.failed = true; dirty_ = true;
                disarmed_ |= held_ & s.button_mask();
                hardware_.error(ui::i18n::text(ui::i18n::Message::switch_gesture_queue_full));
            }
            bool unavailable = false;
            if (s.settings || s.active || s.requested || s.executor.busy() || s.queued)
                for (unsigned r = 0; r < s.resource_count; ++r)
                    if (!outputs_.available(s.resources[r].output)) unavailable = true;
            if (unavailable) {
                if (event_count_) { clear_events(); transition_ = 0; selected_ = -1; }
                s.executor.cancel(); s.unknown = true; s.failed = false;
                s.active = s.requested = s.owned = false; s.presses = 0;
                disarmed_ |= held_ & s.button_mask(); dirty_ = true;
                s.gesture.reset(); clear_queue(s);
            }
            bool hook = s.hooks && (s.executor.root() == u16(s.hooks) || s.executor.root() == u16(s.hooks + 2));
            if (!hook && s.executor.delaying() && s.record[1] && s.active && !s.requested)
                s.executor.cancel();
            auto before = s.executor.status(); s.executor.tick(now);
            auto status = s.executor.status();
            if (before != status) dirty_ = true;
            if (s.cycle_running && !s.executor.busy()) {
                if (status == PatchExecutor::Status::completed && s.cycle_offsets.empty())
                    s.saved_position->step = s.running_step;
                s.cycle_running = false;
                dirty_ = true;
            }
            if (status == PatchExecutor::Status::completed && !s.active && !s.settings) s.resource_count = s.baseline_resources;
            if (status == PatchExecutor::Status::failed || status == PatchExecutor::Status::unknown) {
                s.executor.cancel(); s.unknown = true; s.active = s.requested = s.owned = false; s.presses = 0;
                s.failed = status == PatchExecutor::Status::failed;
                disarmed_ |= held_ & s.button_mask(); dirty_ = true;
                s.gesture.reset(); clear_queue(s);
            }
            if (!s.executor.busy()) {
                bool press = s.record[1] == switch_press;
                bool baseline = !press && s.unknown && s.requested;
                if (s.queued || (press ? s.presses != 0 : baseline || s.requested != s.active)) {
                    unsigned node = s.queued ? s.queue[0].node : u16(s.actions + (press || (s.requested && !baseline) ? 0 : 2));
                    const uint8_t trigger = s.queued ? s.queue[0].trigger : 255;
                    const bool transition = node == cycle_edge && s.cycle_source();
                    const bool advance_cycle = s.is_cycle() && node == cycle_edge && !transition;
                    if (transition) {
                        node = transition_node(s);
                        if (node == 65535) {
                            s.dequeue();
                            if (s.queued) done = false;
                            dirty_ = true;
                            continue;
                        }
                    } else if (advance_cycle) {
                        if (s.cycle_offsets.empty() && !s.saved_position) {
                            const auto document = u32(s.document->data() + 20);
                            const auto root = u16(s.record + 2);
                            for (auto &position : cycle_positions_)
                                if (position.document == document && position.node == root) { s.saved_position = &position; break; }
                            if (!s.saved_position) s.saved_position = cycle_positions_.append({document, root, 0});
                            if (!s.saved_position) {
                                hardware_.error(ui::i18n::text(ui::i18n::Message::switch_state_memory_exhausted));
                                clear_queue(s); s.failed = dirty_ = true;
                                continue;
                            }
                        }
                        const auto *steps = s.cycle_steps();
                        const unsigned current = cycle_position(s);
                        s.running_step = uint16_t(current % u16(steps) + 1);
                        node = u16(steps + 2 * s.running_step);
                    }
                    if (s.executor.start(*s.document, node, !press || s.settings || s.hooks || s.shifted, false, false, trigger)) {
                        bool captured = true;
                        if (!s.is_cycle() && node == u16(s.actions)) captured = capture(s.on[s.layer], s.executor);
                        if (!s.is_cycle() && node == u16(s.actions + 2)) captured = capture(s.off[s.layer], s.executor) && captured;
                        if (!captured) hardware_.error(ui::i18n::text(ui::i18n::Message::switch_state_memory_exhausted));
                        if (!captured || !reserve(i)) {
                            s.executor.cancel(); s.failed = true;
                            s.requested = s.active; s.presses = 0;
                            s.gesture.reset(); clear_queue(s);
                        } else {
                            if (s.queued) {
                                s.dequeue();
                            } else if (press) --s.presses;
                            else s.owned = s.active = !baseline && s.requested;
                            s.unknown = s.failed = false;
                            s.cycle_running = advance_cycle;
                            s.executor.tick(now);
                        }
                    }
                    dirty_ = true;
                }
            }
            if (s.executor.busy() || s.active || s.requested || s.presses || s.queued) done = false;
        }
        if (scene_cleanup_) scene_cleanup_->tick(now);
        if (closing_ && done) {
            if (!exit_started_ && selected_ >= 0) {
                exit_started_ = true;
                auto &s = states_[selected_];
                if (s.hooks && u16(s.hooks + 2) != 65535) {
                    queue_node(s, u16(s.hooks + 2)); dirty_ = true; return;
                }
            }
            if (!finish_scene_cleanup()) return;
            scene_cleanup_.reset();
            for (unsigned i = 0; i < count_; ++i) if (states_[i].unknown) abandoned_ = true;
            open_ = false; unpin();
            if (bindings_) { bindings_ = {}; ++revision_; }
            install_pending(); return;
        }
        if (live_tempo_) {
            const unsigned tempo = outputs_.display_tempo();
            if (tempo_ != tempo) { tempo_ = tempo; dirty_ = true; }
        }
        if (dirty_) render();
        install_pending();
    }
private:
    // Queue the edge until the earlier step completes and the next node is known.
    static constexpr unsigned cycle_edge = 65535;
    const uint8_t *midi_trigger_record(unsigned index) const {
        return resolved_ ? resolved_->switches[index].trigger : document_.switch_trigger(index);
    }
    struct Pattern {
        CheckedArray<PatchExecutor::Resource> values;
        unsigned count = 0;
        bool complete = false;
    };
    struct CyclePosition { uint32_t document; uint16_t node, step; };
    struct State {
        State(Hardware &hardware, PatchOutputs &outputs, PatchSources &sources, unsigned owner)
            : executor(hardware, outputs, sources, owner) { executor.retain_counter_reservations(); }
        PatchExecutor executor;
        const Document *document = nullptr;
        const uint8_t *visual = nullptr;
        CheckedArray<PatchExecutor::Resource> resources;
        unsigned resource_count = 0, baseline_resources = 0;
        const uint8_t *record = nullptr;
        std::unique_ptr<MidiRecorderControls> recorder_owner;
        MidiRecorderControls *recorder = nullptr;
        unsigned recorder_slot = 0;
        const uint8_t *actions = nullptr, *shifted = nullptr;
        bool layer = false, input_layer = false;
        uint16_t running_step = 0;
        CyclePosition *saved_position = nullptr;
        CheckedArray<PatchExecutor::Resource> cycle_values;
        CheckedArray<unsigned> cycle_offsets;
        unsigned presses = 0;
        Pattern on[2], off[2];
        const uint8_t *hooks = nullptr;
        SwitchGestures gesture;
        const uint8_t *settings = nullptr;
        struct Action { uint16_t node; uint8_t trigger; };
        CheckedList<Action> queue;
        unsigned queued = 0;
        void dequeue() { --queued; queue.erase(queue.begin()); }
        bool requested = false, active = false, unknown = false, failed = false, owned = false, cycle_running = false;
        bool is_cycle() const { return record[1] >= switch_cycle_press; }
        unsigned button_mask() const { return record[0] < 32 ? 1u << record[0] : 0; }
        unsigned cycle_source() const { return is_cycle() ? document->node(u16(record + 2))[1] : 0; }
        const uint8_t *cycle_steps() const { return document->node(u16(record + 2)) + 4; }
    };
#if UINTPTR_MAX == UINT32_MAX
    static_assert(sizeof(State) <= 552, "Update banked.estimate_ram for larger switch state");
#endif
    Hardware &hardware_; PatchOutputs &outputs_; PatchSources &sources_; Document document_;
    MemoryBuffer state_storage_;
    State *states_ = nullptr;
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(switches_destroy_states)
#endif
    void destroy_states() {
        for (unsigned i = count_; i--;) states_[i].~State();
        count_ = 0; states_ = nullptr; state_storage_.clear();
    }
    ControlBindings bindings_;
    std::unique_ptr<ResolvedBindings> resolved_;
    std::unique_ptr<BindingDocument> context_, scope_source_;
    unsigned context_song_ = ~0u, scope_song_ = ~0u;
    MemoryBuffer bound_, pending_;
    std::unique_ptr<Switches> prepared_controls_;
    std::unique_ptr<Switches> inspection_;
    std::unique_ptr<PatchExecutor> scene_cleanup_;
    Document pending_document_;
    PatchExecutor *pending_invocation_ = nullptr;
    const uint8_t *pending_source_ = nullptr;
    unsigned pending_node_ = 0, revision_ = 0, value_revision_ = 0;
    Document::DisplayValues display_values() const {
        return {&hardware_.counters, &hardware_.values, outputs_.midi_state(), hardware_.midi_outputs()};
    }
    struct Event { unsigned index, node, kind; bool layer; uint8_t trigger; };
    CheckedList<Event> events_;
    CheckedList<CyclePosition> cycle_positions_;
    unsigned event_count_ = 0, transition_ = 0, state_revision_ = 0;
    int selected_ = -1;
    int last_pressed_ = -1;
    bool hooks_enabled_ = false, exit_started_ = false;
    unsigned count_ = 0, held_ = 0, disarmed_ = 0;
    bool open_ = false, closing_ = false, dirty_ = false, abandoned_ = false, pinned_ = false;
    bool shifted_ = false;
    bool live_tempo_ = false;
    unsigned tempo_ = 0;
    bool boundary_ = false;
    bool song_styled_ = false;
    uint16_t song_foreground_ = 0, song_background_ = 0xffff;
    uint8_t song_font_ = 17;
    unsigned page_, owner_;
    uint32_t recorder_now_ = 0, recorder_refresh_ = 0;
    bool rendering_;
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(switches_finish_scene_cleanup)
#endif
    bool finish_scene_cleanup() {
        unsigned node = bindings_.scene_cleanup();
        if (node == 65535) return true;
        if (scene_cleanup_) return !scene_cleanup_->busy();
        constexpr unsigned cleanup_owner_base = 0x40000000u;
        scene_cleanup_.reset(new (std::nothrow) PatchExecutor(hardware_, outputs_, sources_, cleanup_owner_base + owner_));
        if (!scene_cleanup_) {
            hardware_.error(ui::i18n::text(ui::i18n::Message::patch_memory_unavailable));
            return true;
        }
        return !scene_cleanup_->start(document_, node, true);
    }
    unsigned unavailable_recorder(const MidiRecorderControls &recorder) const {
        const auto back = hardware_.control_input(ControlRole::back);
        const auto *navigation = hardware_.setup_navigation();
        unsigned reserved = back < 32 ? 1u << back : 0;
        if (outputs_.song_navigation_active()) {
            if (bindings_.scene_owns_song_navigation()) reserved = 0;
            else if (navigation) reserved = (navigation[0] ? navigation[0] : reserved) | navigation[1];
            for (unsigned i = 0; i < 2; ++i) {
                const auto local = page_chord(i);
                reserved |= local ? local : navigation ? navigation[i + 2] : 0;
            }
        }
        return recorder.count != recorder.size() ? recorder.mask : recorder.mask & reserved;
    }
    void tick_recorder(State &state, uint32_t now) {
        state.gesture.tick(now, false, [&](unsigned event) {
            if (event != 0 && event != 2 && event != 4) return;
            press_recorder(state, event);
            dirty_ = true;
        });
    }
    void press_recorder(State &state, unsigned event) {
        if (outputs_.prepare_midi_scene(*state.document)) state.recorder->press(state.recorder_slot, event, outputs_);
        else hardware_.error("MIDI recorder unavailable");
    }
    int bank_ = -1, bank_page_ = -1;
    void clear_events() { events_.clear(); event_count_ = 0; }
    static void clear_queue(State &state) { state.queue.clear(); state.queued = 0; }
    bool queue_node(State &state, unsigned node, uint8_t trigger = 255) {
        if (state.queue.size() == state.queue.capacity() || !state.queue.append({uint16_t(node), trigger})) {
            state.failed = true; hardware_.error(ui::i18n::text(ui::i18n::Message::switch_action_queue_full)); return false;
        }
        ++state.queued; return true;
    }
    void cancel_gestures(State &s) {
        clear_queue(s); s.presses = 0;
        s.gesture.cancel([&](unsigned event) {
            unsigned node = u16(s.settings + (event - 1) * 2);
            if (node != 65535) queue_node(s, node);
        });
    }
    const uint8_t *gestures(unsigned input) const {
        if (!bindings_) return document_.switch_gestures(input);
        const uint8_t *p = nullptr;
        for (unsigned i = 0; i < resolved_->count; ++i)
            if (resolved_->switches[i].record[0] == input) p = resolved_->switches[i].record;
        return p && u16(p + 72 + gesture_debounce_offset) ? p + 72 : nullptr;
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(switches_install_pending)
#endif
    void install_pending() {
        if (!pending_invocation_) { if (!open_) bound_.clear(); return; }
        if (pending_invocation_->busy()) return;
        bool completed = pending_invocation_->status() == PatchExecutor::Status::completed;
        pending_invocation_ = nullptr;
        if (completed) {
            // The invoking executor has returned, so replacing its state is safe.
            if (prepared_controls_) adopt(*prepared_controls_);
            bound_.swap(pending_);
            if (!open_) { bindings_ = {}; ++revision_; }
        }
        prepared_controls_.reset();
        pending_document_ = Document(); pending_.clear(); sources_.end();
        if (!open_) bound_.clear();
    }
    void unpin() { if (pinned_) { pinned_ = false; sources_.end(); } }
    bool capture(Pattern &pattern, const PatchExecutor &executor) {
        unsigned count = executor.resource_count();
        if (!pattern.values.resize(count)) return false;
        if (count) std::memcpy(pattern.values.data(), executor.resources(), count * sizeof(PatchExecutor::Resource));
        pattern.count = count; pattern.complete = executor.state_complete(); return true;
    }
    unsigned transition_node(const State &state) const {
        const auto *files = outputs_.midi_scene_files();
        if (!files) return 65535;
        const unsigned current = state.cycle_source() == looper_cycle
            ? MidiRecorderControls::loop_state(*files) : MidiRecorderControls::recording_state(*files);
        const auto *steps = state.cycle_steps();
        const unsigned count = u16(steps);
        const auto *states = steps + 2 + count * 2;
        for (unsigned i = 0; i < count; ++i)
            if (states[i] == current) return u16(steps + 2 + i * 2);
        return 65535;
    }
    const char *source_caption(const State &state) const {
        const auto *files = outputs_.midi_scene_files();
        if (!files) return ui::i18n::text(ui::i18n::Message::unknown_title);
        return state.cycle_source() == looper_cycle
            ? MidiRecorderControls::loop_status(*files) : MidiRecorderControls::recording_status(*files);
    }
    bool prepare_cycle(State &state, bool inspection = false) {
        if (state.cycle_source()) return true;
        const auto *steps = state.cycle_steps();
        const unsigned count = u16(steps);
        state.cycle_values.clear();
        if (!state.cycle_offsets.resize(count + 1)) return false;
        state.cycle_offsets[0] = 0;
        for (unsigned step = 0; step < count; ++step) {
            const auto node = u16(steps + 2 + 2 * step);
            if (!(inspection ? state.executor.describe(*state.document, node)
                             : state.executor.start(*state.document, node, true))) {
                state.executor.cancel();
                return false;
            }
            const auto *resources = state.executor.resources();
            const unsigned total = state.executor.resource_count();
            const unsigned offset = state.cycle_offsets[step];
            unsigned end = offset;
            for (unsigned i = 0; i < total; ++i)
                if (resources[i].value >= 0) ++end;
            if (!state.executor.state_complete() || end == offset) {
                state.executor.cancel();
                state.cycle_values.clear();
                state.cycle_offsets.clear();
                return true;
            }
            if (!state.cycle_values.resize(end)) {
                state.executor.cancel();
                return false;
            }
            unsigned next = offset;
            for (unsigned i = 0; i < total; ++i)
                if (resources[i].value >= 0) state.cycle_values[next++] = resources[i];
            state.cycle_offsets[step + 1] = end;
            state.executor.cancel();
        }
        return true;
    }
    void perform(const Event &event) {
        auto &s = states_[event.index]; synchronize(s);
        if (event.kind == 0) {
            if (!queue_node(s, event.node, event.trigger)) return;
        } else s.requested = event.kind == 1;
        dirty_ = true;
    }
    void action(unsigned index, unsigned node, unsigned kind, uint8_t trigger = 255) {
        Event event{index, node, kind, states_[index].input_layer, trigger};
        if (kind != 2) last_pressed_ = int(index);
        if (!hooks_enabled_) {
            auto &s = states_[index];
            if (kind == 0 && !s.settings && node == u16(s.record + 2)) { ++s.presses; dirty_ = true; }
            else perform(event);
            return;
        }
        if (event_count_ == events_.capacity()) {
            hardware_.error(ui::i18n::text(ui::i18n::Message::switch_selection_queue_full)); states_[index].failed = true; return;
        }
        if (!events_.append(event)) { hardware_.error(ui::i18n::text(ui::i18n::Message::switch_event_memory_unavailable)); return; }
        ++event_count_; dirty_ = true;
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(switches_select)
#endif
    void select() {
        for (unsigned i = 0; i < count_; ++i)
            if (states_[i].executor.busy() || states_[i].queued || states_[i].presses
                || states_[i].requested != states_[i].active) return;
        const Event event = events_[0];
        auto &next = states_[event.index];
        if (next.shifted && next.layer != event.layer) {
            if (next.active && next.owned) { next.requested = false; dirty_ = true; return; }
            next.active = next.requested = next.owned = false;
            next.layer = event.layer;
            next.actions = next.layer ? next.shifted : next.record + 2;
            synchronize(next); dirty_ = true;
        }
        bool changed = event.kind != 2 && selected_ != int(event.index);
        if (changed && transition_ == 0) {
            transition_ = 1;
            if (selected_ >= 0) {
                auto &previous = states_[selected_];
                if (previous.hooks && u16(previous.hooks + 2) != 65535) {
                    previous.failed = previous.unknown = false;
                    queue_node(previous, u16(previous.hooks + 2)); return;
                }
            }
        }
        if (changed && transition_ == 1) {
            if (selected_ >= 0 && states_[selected_].hooks && u16(states_[selected_].hooks + 2) != 65535
                && (states_[selected_].failed || states_[selected_].unknown)) {
                clear_events(); transition_ = 0; selected_ = -1; dirty_ = true; return;
            }
            transition_ = 2;
            if (next.hooks && u16(next.hooks) != 65535) {
                next.failed = next.unknown = false;
                queue_node(next, u16(next.hooks)); return;
            }
        }
        if (changed && next.hooks && u16(next.hooks) != 65535 && (next.failed || next.unknown)) {
            clear_events(); transition_ = 0; selected_ = -1; dirty_ = true; return;
        }
        if (event.kind != 2) selected_ = int(event.index);
        transition_ = 0;
        bool override = changed && next.hooks && next.hooks[4];
        if (!override) perform(event);
        --event_count_;
        events_.erase(events_.begin());
        dirty_ = true;
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(switches_match)
#endif
    int match(const Pattern &pattern) const {
        return pattern.complete ? match(pattern.values.data(), pattern.count) : -2;
    }
    int match(const PatchExecutor::Resource *values, unsigned count) const {
        const auto *state = outputs_.midi_state();
        if (!state) return -2;
        unsigned known = 0, matched = 0, total = 0;
        for (unsigned i = 0; i < count; ++i) {
            const auto &v = values[i]; if (v.value < 0) continue;
            const auto *connection = hardware_.midi_outputs().find(v.output);
            if (!connection) return -2;
            ++total;
            int value = outputs_.available(v.output) ? state->value(connection->route, v.channel, v.control) : -1;
            if (value >= 0) ++known;
            if (value == v.value) ++matched;
        }
        if (!total) return -2;
        if (matched == total) return 1;
        if (matched) return 2;
        return known == total ? 0 : -1;
    }
    const CyclePosition *saved_cycle(const State &state) const {
        const auto document = u32(state.document->data() + 20);
        const auto node = u16(state.record + 2);
        for (const auto &position : cycle_positions_)
            if (position.document == document && position.node == node) return &position;
        return nullptr;
    }
    unsigned cycle_position(const State &state, int *feedback = nullptr) const {
        if (state.cycle_offsets.empty()) {
            const auto *position = saved_cycle(state);
            return position ? position->step : 0;
        }
        unsigned matched = 0;
        for (unsigned i = 1; i < state.cycle_offsets.size(); ++i) {
            const unsigned start = state.cycle_offsets[i - 1];
            const int result = match(state.cycle_values.data() + start, state.cycle_offsets[i] - start);
            if (feedback && (result == 2 || (*feedback != 2 && result == -1))) *feedback = result;
            if (result != 1) continue;
            if (matched) return 0;
            matched = i;
        }
        return matched;
    }
    const char *cycle_caption(const State &state, char *text, unsigned length) const {
        if (state.cycle_source()) return source_caption(state);
        int feedback = 0;
        const unsigned position = cycle_position(state, &feedback);
        if (position) std::snprintf(text, length, "%u/%u", position, u16(state.cycle_steps()));
        else if (feedback == 2) return ui::i18n::text(ui::i18n::Message::partial_match);
        else if (feedback == -1) return ui::i18n::text(ui::i18n::Message::unknown_remote_state);
        return text;
    }
    void synchronize(State &s) {
        if (closing_ || !s.record[1] || s.is_cycle() || s.executor.busy() || s.requested != s.active || s.unknown || s.queued) return;
        int observed = match(s.on[s.layer]);
        if (observed == -2) return;
        bool active = observed == 1;
        if (s.active != active) {
            s.active = s.requested = active;
            if (!active) s.owned = false;
            dirty_ = true;
        }
    }
    bool reserve(unsigned index) {
        State &state = states_[index];
        for (unsigned i = 0; i < state.executor.resource_count(); ++i) {
            const auto &resource = state.executor.resources()[i];
            for (unsigned j = 0; j < count_; ++j) {
                if (j == index || (!state.record[1] && !states_[j].record[1])) continue;
                for (unsigned r = 0; r < states_[j].resource_count; ++r)
                    if ((resource.channel == 256 || states_[j].resources[r].channel == 256) && resource.overlaps(states_[j].resources[r])) {
                        hardware_.error(ui::i18n::text(ui::i18n::Message::selected_patch_overlap)); return false;
                    }
            }
        }
        for (unsigned i = 0; i < state.executor.resource_count(); ++i) {
            const auto &resource = state.executor.resources()[i]; bool known = false;
            for (unsigned j = 0; j < state.resource_count; ++j)
                if (resource.channel == state.resources[j].channel && resource.control == state.resources[j].control
                    && !std::strcmp(resource.output, state.resources[j].output)) known = true;
            if (known) continue;
            if (!state.resources.resize(state.resource_count + 1)) { hardware_.error(ui::i18n::text(ui::i18n::Message::switch_ownership_memory_exhausted)); return false; }
            state.resources[state.resource_count++] = resource;
        }
        return true;
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(switches_render)
#endif
    void render() {
        if (!rendering_) return;
        if (outputs_.song_boundary() || (bindings_ && !outputs_.show_switch_performance())) { dirty_ = false; return; }
        if (bindings_) {
            const bool song_active = outputs_.song_navigation_active();
            if (song_active || bindings_.scene()) { render_scene(song_active); dirty_ = false; return; }
            Pane panes[3];
            if (const uint8_t *view = count_ <= 6 ? bindings_.view() : nullptr) {
                for (auto &pane : panes) {
                    pane.three_bands = true;
                    pane.graphics.background = 0;
                    pane.graphics.pad = 0;
                    pane.lines[1].graphics = styled_graphics(view);
                    ScreenGraphics song;
                    if (outputs_.song_style(song)) pane.graphics.background = pane.lines[1].graphics.background;
                    std::strcpy(pane.lines[1].text, " ");
                }
                auto &title = panes[1].lines[1];
                style_line(title, document_, view);
                title.centered = true;
                std::snprintf(title.text, sizeof(title.text), "%s", bindings_.title());
                auto &status = panes[2].lines[1];
                style_line(status, document_, view + 16);
                status.x = 2;
                status.y = int16_t(hardware_.display_height() * 2 / 3 - status.graphics.line_height);
                document_.value_text(status.text, sizeof(status.text), view[33] ? reinterpret_cast<const char *>(view + 33) : " ", display_values(), bank_, bank_page_);
                for (unsigned i = 0; i < count_; ++i) {
                    const auto &s = states_[i];
                    const uint8_t *visual = s.visual;
                    auto &line = panes[i % 3].lines[i < 3 ? 2 : 0];
                    style_line(line, visual ? *s.document : document_, visual ? visual : view);
                    line.x = 4;
                    line.centered = view[32] & 1;
                    char label[64];
                    switch_text(s, label, sizeof(label), reinterpret_cast<const char *>(s.record + 6));
                    const char *caption = s.record[0] < hardware_.input_count() ? hardware_.input_label(s.record[0]) : s.document->input_label(s.record[0]);
                    if (view[32] & 2) std::snprintf(line.text, sizeof(line.text), "%s: %.56s", caption, label);
                    else std::snprintf(line.text, sizeof(line.text), "%s", label);
                    if (last_pressed_ == int(i)) {
                        auto &detail = panes[0].lines[1];
                        style_line(detail, visual ? *s.document : document_, visual ? visual + 16 : view);
                        detail.centered = true;
                        switch_text(s, detail.text, sizeof(detail.text), visual ? reinterpret_cast<const char *>(visual + 32) : label);
                    }
                }
                present(panes); dirty_ = false; return;
            }
            for (auto &pane : panes) {
                pane.graphics = bindings_.style() ? styled_graphics(bindings_.style()) : document_.graphics(1);
                ScreenGraphics song;
                if (!bindings_.style() && outputs_.song_style(song)) pane.graphics = song;
                for (auto &line : pane.lines) line.graphics = pane.graphics;
            }
            std::snprintf(panes[1].lines[0].text, 64, "%s", bindings_.title());
            if (bindings_.style()) style_line(panes[1].lines[0], document_, bindings_.style());
            for (unsigned i = 0; i < count_; ++i) {
                const auto &s = states_[i];
                auto &pane = panes[i % 3];
                const unsigned row = 2 + i / 3;
                char cycle[16] = {};
                const char *state = s.unknown ? ui::i18n::text(ui::i18n::Message::unknown_title) : s.executor.busy() || s.queued ? ui::i18n::text(ui::i18n::Message::pending) : s.is_cycle() ? cycle_caption(s, cycle, sizeof(cycle)) : s.record[1] ? (s.active ? ui::i18n::text(ui::i18n::Message::on) : ui::i18n::text(ui::i18n::Message::off)) : "";
                char label[64];
                switch_text(s, label, sizeof(label), reinterpret_cast<const char *>(s.record + 6));
                const char *input = s.record[0] < hardware_.input_count() ? hardware_.input_label(s.record[0]) : s.document->input_label(s.record[0]);
                std::snprintf(pane.lines[row].text, 64, "%s: %.40s%s%s", input, label, state[0] ? " | " : "", state);
                if (ui::i18n::translated_ui) pane.lines[row].graphics.font = 253;
            }
            present(panes); dirty_ = false; return;
        }
        ui::Prompt prompt(hardware_);
        using Role = ControlRole;
        Pane panes[3];
        unsigned visible = 0;
        for (unsigned i = 0; i < count_; ++i) {
            const auto &s = states_[i]; Pane view; view.graphics = document_.graphics(1);
            if (s.record[0] == 255) continue;
            bool pending = false;
            for (unsigned e = 0; e < event_count_; ++e) if (events_[e].index == i) pending = true;
            int on = match(s.on[s.layer]), off = match(s.off[s.layer]);
            char cycle[16] = {};
            const char *state = s.failed ? ui::i18n::text(ui::i18n::Message::failed_unknown) : s.unknown ? ui::i18n::text(ui::i18n::Message::unknown_remote_state) : pending || s.executor.busy() || s.presses || s.queued || s.requested != s.active
                ? ui::i18n::text(ui::i18n::Message::pending) : s.is_cycle() ? cycle_caption(s, cycle, sizeof(cycle)) : on == 1 ? ui::i18n::text(ui::i18n::Message::on) : off == 1 ? ui::i18n::text(ui::i18n::Message::off) : on == 2 || off == 2 ? ui::i18n::text(ui::i18n::Message::partial_match)
                : on == -1 || off == -1 ? ui::i18n::text(ui::i18n::Message::unknown_remote_state) : on == 0 ? ui::i18n::text(ui::i18n::Message::other_values)
                : s.record[1] == 0 ? ui::i18n::text(ui::i18n::Message::completed_locally) : s.active ? ui::i18n::text(ui::i18n::Message::on) : ui::i18n::text(ui::i18n::Message::off);
            document_.page_record(view, u16(s.record + 70), 0, false, state, display_values());
            unsigned pane = visible % 3, group = visible / 3;
            ++visible;
            panes[pane].graphics = view.graphics;
            for (unsigned j = 0; j < 3; ++j) {
                panes[pane].lines[group * 3 + j] = view.lines[j];
                panes[pane].lines[group * 3 + j].y = int16_t(4 + group * 58 + j * 18);
            }
        }
        auto &back = panes[2].lines[15]; back.graphics.size = 8; back.graphics.line_height = 8;
        if (ui::i18n::translated_ui) back.graphics.font = 253;
        back.y = int16_t(hardware_.display_height() - 12);
        std::snprintf(back.text, 64, "%s%.52s", closing_ ? ui::i18n::text(ui::i18n::Message::closing_prefix) : shifted_ ? ui::i18n::text(ui::i18n::Message::shifted_prefix) : "", prompt.add(Role::back, closing_ ? ui::i18n::text(ui::i18n::Message::abandon) : ui::i18n::text(ui::i18n::Message::back_title)).text());
        if (!visible) ui::copy_caption(panes[1].lines[0], ui::i18n::text(ui::i18n::Message::no_switches));
        present(panes);
        dirty_ = false;
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(switches_render_scene)
#endif
    void render_scene(bool song_active) {
        const unsigned displays = hardware_.display_count();
        const auto *view = bindings_.view();
        auto base = bindings_.style() ? styled_graphics(bindings_.style()) : document_.graphics(1);
        if (!bindings_.style()) outputs_.song_style(base);
        ScenePanel scene, song, setlist;
        std::snprintf(scene.title.text, sizeof(scene.title.text), "%s", bindings_.title());
        if (song_active) outputs_.scene_panels(scene, song, setlist, document_, bindings_.data - 4);
        char status[64] = {};
        if (const char *text = bindings_.scene_status())
            document_.value_text(status, sizeof(status), text, display_values(), -1, -1, int(tempo_));
        const auto *navigation = hardware_.setup_navigation();
        const unsigned columns = (hardware_.input_count() + 1) / 2;
        for (unsigned w = 0; w < displays; ++w) {
            Pane pane;
            pane.scene = pane.three_bands = true;
            if (displays > 1) {
                if (!w) pane.switch_label_alignment = SwitchLabelAlignment::left;
                else if (w == displays - 1) pane.switch_label_alignment = SwitchLabelAlignment::right;
            }
            pane.graphics = base;
            pane.graphics.pad = 0;
            auto &middle = pane.lines[1];
            if (!w) {
                middle = scene.title; pane.bitmap = scene.bitmap;
                if (displays == 1 && song_active) {
                    pane.split_middle = true; pane.second_bitmap = song.bitmap; pane.lines[3] = song.title;
                    if (*status) {
                        char title[sizeof(middle.text)];
                        ui::utf8::copy(title, 29, middle.text);
                        ui::utf8::copy(middle.text, sizeof(middle.text), title);
                        const unsigned end = unsigned(std::strlen(middle.text));
                        if (end) middle.text[end] = ' ';
                        ui::utf8::copy(middle.text + end + bool(end), sizeof(middle.text) - end - bool(end), status);
                    }
                } else if (*status) {
                    pane.split_middle = true;
                    auto &caption = pane.lines[3];
                    std::snprintf(caption.text, sizeof(caption.text), "%s", status);
                }
            } else if (song_active && w == 1) { middle = song.title; pane.bitmap = song.bitmap; }
            else if (song_active && w == displays - 1) { middle = setlist.title; pane.bitmap = setlist.bitmap; }
            for (auto &line : pane.lines) {
                const auto graphics = line.graphics;
                line.graphics = base; line.centered = true;
                if (line.artwork_foreground) line.graphics.foreground = graphics.foreground;
                if (line.artwork_background) line.graphics.background = graphics.background;
            }
            if (!w && displays > 1 && *status) {
                auto &caption = pane.lines[3];
                caption.graphics.font = ui::localized_face;
                caption.graphics.size = caption.graphics.line_height = 20;
            }
            for (unsigned i = 0; i < count_; ++i) {
                const auto &state = states_[i];
                const unsigned input = state.record[0];
                if (!columns || input >= hardware_.input_count() || input % columns != w) continue;
                auto &line = pane.lines[input < columns ? 2 : 0];
                if (state.visual) style_line(line, *state.document, state.visual);
                char label[64];
                if (state.recorder) {
                    if (auto *files = outputs_.midi_scene_files()) {
                        std::snprintf(label, sizeof(label), "%s", unavailable_recorder(*state.recorder)
                            ? "" : state.recorder->caption(state.recorder_slot, *files));
                        if (state.recorder->dimmed(state.recorder_slot, *files)) {
                            const auto a = line.graphics.foreground, b = line.graphics.background;
                            line.graphics.background = uint16_t(((a & 0xf7de) >> 1) + ((b & 0xf7de) >> 1));
                        }
                    } else std::snprintf(label, sizeof(label), "MIDI unavailable");
                } else switch_text(state, label, sizeof(label), reinterpret_cast<const char *>(state.record + 6));
                if (view && (view[32] & 2)) std::snprintf(line.text, sizeof(line.text), "%s: %.56s", hardware_.input_label(input), label);
                else std::snprintf(line.text, sizeof(line.text), "%s", label);
                if (!state.recorder && state.is_cycle()) {
                    bool pending = state.executor.busy() || state.queued;
                    for (unsigned e = 0; e < event_count_ && !pending; ++e)
                        pending = events_[e].index == i;
                    char cycle[16] = {};
                    const char *status = pending ? ui::i18n::text(ui::i18n::Message::pending)
                        : cycle_caption(state, cycle, sizeof(cycle));
                    const auto length = std::strlen(line.text);
                    if (*status) std::snprintf(line.text + length, sizeof(line.text) - length, " | %s", status);
                }
            }
            recorder_window(pane, w, columns, displays, song_active);
            for (unsigned row = 0; row < 2 && w < columns; ++row) {
                const unsigned input = w + row * columns;
                if (input >= hardware_.input_count()) continue;
                auto &line = pane.lines[row ? 0 : 2];
                const auto back = hardware_.control_input(ControlRole::back);
                if (!song_active) {
                    if (input == back) ui::copy_caption(line, ui::i18n::text(ui::i18n::Message::back));
                } else if (!navigation && input == back && !bindings_.scene_owns_song_navigation()) {
                    ui::copy_caption(line, ui::i18n::text(ui::i18n::Message::next));
                } else {
                    unsigned masks[4] = {back < 8 ? 1u << back : 0, 0, page_chord(0), page_chord(1)};
                    if (navigation) for (unsigned i = 0; i < 4; ++i)
                        if (navigation[i] && (i < 2 || !masks[i])) masks[i] = navigation[i];
                    if (bindings_.scene_owns_song_navigation()) masks[0] = masks[1] = 0;
                    const ui::i18n::Message labels[] = {ui::i18n::Message::next_action, ui::i18n::Message::back, ui::i18n::Message::next_action, ui::i18n::Message::back};
                    for (unsigned i = 0; i < 4; ++i) if (masks[i] == (1u << input)) {
                        std::snprintf(line.text, sizeof(line.text), "%s %s", hardware_.input_label(input), ui::i18n::text(labels[i])); break;
                    }
                }
            }
            for (unsigned field : {0u, 1u, 2u, 3u}) {
                auto &line = pane.lines[field];
                const bool button = field == 0 || field == 2;
                if (button) std::swap(line.graphics.foreground, line.graphics.background);
                line.graphics.font = ui::localized_face;
                line.graphics.asset = line.graphics.top = line.graphics.flag = 0;
                line.graphics.size = line.graphics.line_height = button || pane.split_middle ? 16 : 20;
                line.fit = true;
            }
            if (!w && !pane.bitmap.source && bindings_.style()) {
                middle.artwork_index = uint16_t(u32(bindings_.style() + 12));
                middle.artwork_generation = document_.artwork_generation();
            }
            hardware_.show(w, pane);
        }
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(switches_recorder_window)
#endif
    void recorder_window(Pane &pane, unsigned window, unsigned columns, unsigned displays, bool song_active) {
        auto *files = outputs_.midi_scene_files();
        if (!files || !columns) return;
        const auto parent_owns = [&](unsigned w) {
            return song_active && (displays == 1 || w == 1 || w == displays - 1);
        };
        bool band_used = false;
        for (unsigned i = 0; i < count_; ++i) {
            const auto &anchor = states_[i];
            if (!anchor.recorder || anchor.recorder_slot) continue;
            const auto &recorder = *anchor.recorder;
            unsigned windows[3] = {displays, displays, displays};
            for (unsigned j = 0; j < count_; ++j) {
                const auto &state = states_[j];
                if (state.recorder == &recorder && state.recorder_slot < 6)
                    windows[state.recorder_slot / 2] = state.record[0] % columns;
            }
            unsigned primary = 0;
            while (primary < 3 && (windows[primary] >= displays || parent_owns(windows[primary]))) ++primary;
            const unsigned conflict = unavailable_recorder(recorder);
            if (primary == 3 && conflict && displays > 1) {
                if (!window && !band_used) {
                    unsigned input = 0;
                    while (!(conflict & (1u << input))) ++input;
                    pane.split_middle = true;
                    std::snprintf(pane.lines[3].text, sizeof(pane.lines[3].text), "%s reserved", hardware_.input_label(input));
                    band_used = true;
                }
                continue;
            }
            if (primary == 3 && window != windows[0]) continue;
            unsigned detail = 0;
            while (detail < 3 && windows[detail] != window) ++detail;
            if (detail == 3 || (primary < 3 && parent_owns(window))) continue;
            char status[64] = {};
            if (conflict) {
                if (detail != (primary == 3 ? 0 : primary)) continue;
                unsigned input = 0;
                while (!(conflict & (1u << input))) ++input;
                std::snprintf(status, sizeof(status), "%s reserved", hardware_.input_label(input));
            } else {
                const unsigned role = primary == 3 || detail == primary ? 0 : detail < primary ? detail + 1 : detail;
                recorder.status(status, sizeof(status), role, *files, outputs_, recorder_now_);
            }
            if (!*status) continue;
            if (primary == 3 || band_used) {
                if (window != windows[0]) continue;
                unsigned input = anchor.record[0];
                if (conflict & (1u << input)) {
                    const unsigned partner = input < columns ? input + columns : input - columns;
                    if (!(recorder.mask & (1u << partner)) || (conflict & (1u << partner))) continue;
                    input = partner;
                }
                ui::copy_caption(pane.lines[input < columns ? 2 : 0], status);
            } else {
                if (!window) {
                    pane.split_middle = true;
                    ui::copy_caption(pane.lines[3], status);
                } else ui::copy_caption(pane.lines[1], status);
                band_used = true;
            }
        }
    }
    void switch_text(const State &state, char *text, unsigned size, const char *source) const {
        const int tempo = u16(state.record + 70) == 65534 ? int(tempo_) : -1;
        state.document->value_text(text, size, source, display_values(), -1, -1, tempo);
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(switches_present)
#endif
    void present(Pane (&panes)[3]) {
        ScreenGraphics song;
        if (bindings_ && ((bindings_.data[67] & 3) == 2 || outputs_.song_style(song))) for (auto &pane : panes) for (auto &line : pane.lines) if (line.text[0]) line.fit = true;
        if (page_ == ~0u) ui::present(hardware_, panes, 1);
        else for (unsigned i = 0; i < 3; ++i) { panes[i].page = page_; hardware_.show(i, panes[i]); }
    }
    ScreenGraphics styled_graphics(const uint8_t *bytes) const {
        auto result = Document::read_graphics(bytes);
        result.asset = 0;
        ScreenGraphics song;
        if (outputs_.song_style(song)) {
            const unsigned authored = bytes[3] & 8 ? bytes[3] & 7 : 7;
            if (!(authored & 1)) result.foreground = song.foreground;
            if (!(authored & 2)) result.background = song.background;
            if (!(authored & 4)) result.font = song.font;
        }
        return result;
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(switches_style_line)
#endif
    void style_line(TextLine &line, const Document &document, const uint8_t *style) const {
        line.graphics = styled_graphics(style);
        line.artwork_index = uint16_t(u32(style + 12));
        if (line.artwork_index) line.artwork_generation = document.artwork_generation();
    }
};
} // namespace cntrl
