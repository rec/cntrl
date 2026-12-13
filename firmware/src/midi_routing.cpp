#include <cntrl/midi_processing.h>

namespace cntrl::midi {

template<class ProcessingPolicy>
#ifdef CNTRL_NOINLINE
CNTRL_NOINLINE
#endif
void Routing<ProcessingPolicy>::service(
    Sink &sink, uint64_t now, unsigned available, unsigned busy,
    unsigned budget, unsigned exclusive) {
    current_time_ = now;
    sink_ = &sink; sink.parameter_observer(this);
    refresh_output_divisor();
    unsigned used = 0;
    bool modulation = false;
    if constexpr (ProcessingPolicy::advanced) modulation = ProcessingPolicy::modulation(*this);
    unsigned work_budget = modulation ? budget - std::min(budget / 2, unsigned(outputs_.size())) : budget;
    service_lfos(now, used, work_budget);
    if (cleanup_cursor_ == cleanup_.end()) cleanup_cursor_ = cleanup_.begin();
    unsigned cleanup_visits = 0;
    for (auto cleanup = cleanup_cursor_; cleanup != cleanup_.end() && used < budget && cleanup_visits < budget; cleanup = cleanup_cursor_) {
        ++cleanup_visits; ++diagnostics_.delivery_visits;
        cleanup_cursor_ = cleanup; ++cleanup_cursor_;
        unsigned bit = 1u << cleanup->output;
        if (!(available & bit) || (busy & bit) || !outputs_[cleanup->output].present) continue;
        ++used;
        Packet packet = cleanup->packet;
        if (packet.cin == 8 || packet.cin == 9 || is_hold(packet)) packet.source = 65533;
        if (!sink.submit(cleanup->output, packet)) continue;
        ++diagnostics_.transmitted;
        if (cleanup->packet.bytes[0] == 0xf7) {
            sysex_outputs_ &= ~(1u << cleanup->output);
            output_counts_[cleanup->output].cursor = output_counts_[cleanup->output].first;
        }
        --output_counts_[cleanup->output].cleanup;
        cleanup_.erase(cleanup);
    }
    if constexpr (ProcessingPolicy::advanced) ProcessingPolicy::service_generators(*this, now, used, work_budget);
    service_event_preparation(budget);
    unsigned delivered = 0;
    unsigned attempted = 0;
    unsigned inspected = 0;
    const unsigned first_output = delivery_output_cursor_;
    for (unsigned scanned = 0; scanned < outputs_.size() && used < work_budget && inspected < budget; ++scanned) {
        const unsigned output = (first_output + scanned) % outputs_.size();
        delivery_output_cursor_ = (output + 1) % outputs_.size();
        auto &queue = output_counts_[output];
        if (queue.cursor == events_.end()) queue.cursor = queue.first;
        auto event = queue.cursor;
        if (event == events_.end()) continue;
        ++inspected; ++diagnostics_.delivery_visits;
        if (event->due > now) continue;
        // Preserve causal MIDI order across inputs. A partially prepared
        // earlier ingress may still produce sustain or processor state
        // affecting this delivery, even on another input's route.
        const auto *preparing = preparation_minimum_.first();
        const auto *staged = pending_minimum_.first();
        if ((preparing && event->due >= preparing->minimum_time())
            || (staged && (event->due > staged->due || (event->due == staged->due && event->sequence > staged->sequence)))) {
            continue;
        }
        if (event->parameter.kind) {
            accept_parameter(*event);
            event = erase_event(event); ++used; continue;
        }
        unsigned bit = 1u << event->output;
        if (((delivered | attempted) & bit) || !(available & bit) || (busy & bit) || recovering(event->output) || !outputs_[event->output].present) continue;
        bool realtime = event->packet.cin == 15;
        if ((sysex_outputs_ & bit) && !realtime && (!same_owner(sysex_owners_[event->output], event->owner) || sysex_sources_[event->output] != event->input)) { queue.cursor = event->next_output; continue; }
        ++used;
        Voice *voice = nullptr;
        for (auto &entry : voices_) if (entry.id == event->voice) { voice = &entry; break; }
        bool onset = event->packet.bytes[0] >> 4 == 9 && event->packet.bytes[2];
        bool release = event->packet.bytes[0] >> 4 == 8;
        bool write = true;
        bool clock = event->packet.bytes[0] == 0xf8 || (event->packet.bytes[0] >= 0xfa && event->packet.bytes[0] <= 0xfc);
        if (clock && (external_clock_ & bit)) write = false;
        if (clock && clock_claimed_[event->output] && (clock_sources_[event->output] != event->input || !same_owner(clock_owners_[event->output], event->owner))) write = false;
        if (voice && onset) {
            for (const auto &other : voices_) if (other.id != voice->id && other.sounding && same_key(other, *voice) && (!same_owner(other.owner, voice->owner) || other.input != voice->input)) write = false;
        }
        if (voice && release) {
            if (!voice->sounding) write = false;
            for (const auto &other : voices_) if (other.id != voice->id && other.sounding && same_key(other, *voice) && (!same_owner(other.owner, voice->owner) || other.input != voice->input)) write = false;
        }
        bool hold = is_hold(event->packet);
        bool holding = hold && event->packet.bytes[2] >= 64;
        bool own_hold = false;
        if (hold) for (const auto &claim : holds_)
            if (claim.output == event->output && claim.channel == (event->packet.bytes[0] & 15) && claim.controller == event->packet.bytes[1] && same_owner(claim.owner, event->owner) && claim.input == event->input) own_hold = true;
        if (holding && !own_hold && (holds_.size() >= limits_.voices || !holds_.reserve(holds_.size() + 1)
            || !reserve_events(queued_events() + voices_.size() + holds_.size() + 1)
            || !cleanup_.reserve(cleanup_.size() + voices_.size() + holds_.size() + outputs_.size() + 1))) { write = false; ++diagnostics_.dropped; }
        if (hold && !holding && !own_hold) write = false;
        if (hold && !holding) {
            for (const auto &claim : holds_)
                if (claim.output == event->output && claim.channel == (event->packet.bytes[0] & 15) && claim.controller == event->packet.bytes[1]
                    && (!same_owner(claim.owner, event->owner) || claim.input != event->input)) write = false;
        }
        bool live = event->input < max_routes && event->packet.source != 65535;
        Packet delivered_packet = event->packet;
        // Routing already merges its logical owners. The physical ledger
        // sees that aggregate, including a last release from another route.
        if (onset || release || hold) delivered_packet.source = 65533;
        const unsigned allocation_failures = memory_failures;
        if (write && !(live ? sink.submit_live(event->output, delivered_packet, &diagnostics_.transmitted) : sink.submit(event->output, delivered_packet))) {
            const bool memory_refused = sink.memory_refused() || memory_failures != allocation_failures;
            if (memory_refused && onset && voice && !voice->sounding) {
                // An onset refused before its first byte must not block
                // releases already owed by other accepted voices.
                const uint64_t id = voice->id;
                erase_if(voices_, [id](const Voice &entry) { return entry.id == id; });
                event = erase_event(event);
                erase_if(events_, [id](const Event &entry) { return entry.voice == id; });
                erase_if(pending_events_, [id](const Event &entry) { return entry.voice == id; });
                ++diagnostics_.dropped;
                continue;
            }
            const bool sysex = event->packet.cin >= 4 && event->packet.cin <= 7 && event->packet.bytes[0] != 0xf6;
            if (memory_refused && !release_credit(*event) && !sysex) {
                event = erase_event(event); ++diagnostics_.dropped; continue;
            }
            attempted |= bit; continue;
        }
        if (write) { if (!live) ++diagnostics_.transmitted; delivered |= bit; }
        if (write && clock) { clock_claimed_[event->output] = true; clock_sources_[event->output] = event->input; clock_owners_[event->output] = event->owner; }
        if (voice && onset) voice->sounding = true;
        if (write && (event->packet.bytes[0] == 0xff || (event->packet.bytes[0] >> 4 == 11 && event->packet.bytes[1] >= 120))) {
            for (auto &entry : voices_)
                if (entry.output == event->output && (event->packet.bytes[0] == 0xff || (entry.packet.bytes[0] & 15) == (event->packet.bytes[0] & 15))) entry.sounding = false;
            if (event->packet.bytes[0] == 0xff || event->packet.bytes[1] == 121)
                erase_if(holds_, [&](const Hold &claim) { return claim.output == event->output && (event->packet.bytes[0] == 0xff || claim.channel == (event->packet.bytes[0] & 15)); });
        }
        if (hold) {
            auto claim = std::find_if(holds_.begin(), holds_.end(), [&](const Hold &entry) { return entry.output == event->output && entry.input == event->input && same_owner(entry.owner, event->owner) && entry.channel == (event->packet.bytes[0] & 15) && entry.controller == event->packet.bytes[1]; });
            if (holding && write && claim == holds_.end()) {
                if (!holds_.append({event->input, event->output, event->owner, uint8_t(event->packet.bytes[0] & 15), event->packet.bytes[1]})) ++diagnostics_.dropped;
            } else if (!holding && claim != holds_.end()) holds_.erase(claim);
        }
        if (event->packet.cin == 4) { sysex_outputs_ |= bit; sysex_owners_[event->output] = event->owner; sysex_sources_[event->output] = event->input; }
        else if (event->packet.cin >= 5 && event->packet.cin <= 7 && event->packet.bytes[event->packet.size() - 1] == 0xf7) { sysex_outputs_ &= ~bit; queue.cursor = queue.first; }
        if (voice && release) { auto id = voice->id; erase_if(voices_, [id](const Voice &entry) { return entry.id == id; }); }
        event = erase_event(event);
    }
    service_parameters(sink, available, busy, exclusive, used, budget, delivered);
    service_preparation(budget);
    if constexpr (ProcessingPolicy::advanced) ProcessingPolicy::finish_parameters(*this);
    reclaim_owner_generation();
    // After allocation pressure, retire at most four unused nodes per call
    // so downstream metadata and other services can make progress. Preserve
    // one terminal event slot per voice (including unsent) and pedal claim.
    if (memory_failures != observed_memory_failures_) {
        reclaim_events_ = true; observed_memory_failures_ = memory_failures;
    }
    const unsigned event_credits = queued_events() + voices_.size() + holds_.size();
    const unsigned event_capacity = events_.capacity() + pending_events_.capacity();
    if (reclaim_events_ && event_capacity > event_credits) {
        const unsigned reclaim_budget = std::min(4u, event_capacity - event_credits);
        const unsigned retired = events_.trim(reclaim_budget);
        pending_events_.trim(reclaim_budget - retired);
    }
    if (!queued_events() && events_.capacity() + pending_events_.capacity() <= event_credits) reclaim_events_ = false;
}

template<class Core>
void AdvancedProcessing::reverse_group(
    Core &core, unsigned route, unsigned step, uint64_t now, bool finite) {
    using Work = typename Core::Work;
    using Preparation = typename Core::Preparation;
    using Capture = typename Core::Capture;

    uint64_t window = core.routes_[route].steps[step].time;
    uint64_t begin = finite ? core.routes_[route].next : UINT64_MAX;
    for (const auto &capture : core.extension_.captures_) if (capture.route == route && capture.step == step) {
        uint64_t time = capture.frame ? capture.end : capture.start;
        if (capture.frame && !capture.closed) continue;
        if (!finite) begin = std::min(begin, time / window * window);
    }
    if (begin == UINT64_MAX || now < begin) return;
    uint64_t boundary = finite ? now : begin + window;
    if (now < boundary) return;
    // A service stall cannot turn into an unbounded burst of old windows.
    if (!finite && now - boundary >= window) { core.overload_route(route); return; }
    CheckedArray<TimelinePacket> sequence;
    struct Token { uint64_t old, fresh; };
    CheckedList<Token> tokens;
    unsigned selected = 0;
    auto eligible = [&](const Capture &capture) {
        if (capture.route != route || capture.step != step || (capture.frame && !capture.closed)) return false;
        const uint64_t time = capture.frame ? capture.end : capture.start;
        return time >= begin && (finite || time < boundary);
    };
    for (const auto &capture : core.extension_.captures_) if (eligible(capture)) ++selected;
    if (selected > UINT32_MAX / 2 || !sequence.reserve(selected * 2)
        || !tokens.reserve(selected) || !core.extension_.reverse_parameters_.reserve(selected)) { ++core.diagnostics_.dropped; return; }
    core.extension_.reverse_parameters_.clear();
    for (auto capture = core.extension_.captures_.begin(); capture != core.extension_.captures_.end(); ++capture) {
        if (!eligible(*capture)) continue;
        uint64_t time = capture->frame ? capture->end : capture->start;
        if (capture->work.parameter.kind) {
            Work reversed = capture->work;
            reversed.due = boundary + boundary - capture->start;
            reversed.delay = 0;
            if (!core.extension_.reverse_parameters_.append(reversed)) { ++core.diagnostics_.dropped; return; }
            continue;
        }
        TimelinePacket onset{time - begin, capture->work.packet, capture->work.input,
            capture->work.token, capture->work.owner};
        onset.order = sequence.size();
        if (!sequence.append(onset)) return;
        bool note = onset.packet.bytes[0] >> 4 == 9 && onset.token;
        if (note) {
            uint64_t end = capture->closed ? std::min(capture->end, boundary) : boundary;
            TimelinePacket release = onset; release.time = end - begin;
            release.packet.cin = 8;
            release.packet.bytes[0] = uint8_t(0x80 | (onset.packet.bytes[0] & 15));
            release.packet.bytes[2] = 0;
            release.order = sequence.size();
            if (!sequence.append(release)) return;
        }
    }
    std::sort(sequence.begin(), sequence.end(), [](const TimelinePacket &a, const TimelinePacket &b) {
        return a.time == b.time ? a.order < b.order : a.time < b.time;
    });
    if (!reverse_sequence(sequence, boundary - begin)) { ++core.diagnostics_.dropped; return; }
    if (!core.processing_.reserve(core.processing_.size() + core.terminal_credits() + sequence.size() + core.extension_.reverse_parameters_.size())) {
        ++core.diagnostics_.dropped; return;
    }
    for (auto capture = core.extension_.captures_.begin(); capture != core.extension_.captures_.end();) {
        if (!eligible(*capture)) { ++capture; continue; }
        bool note = capture->work.packet.bytes[0] >> 4 == 9 && capture->work.token;
        // Carry only the last held value into the next capture window.
        bool pedal = core.is_hold(capture->work.packet) && capture->work.packet.bytes[2] >= 64;
        bool following = false;
        if (pedal) for (const auto &later : core.extension_.captures_) {
            if (&later == &*capture) { following = true; continue; }
            if (eligible(later) && core.is_hold(later.work.packet)
                && later.work.input == capture->work.input
                && core.same_owner(later.work.owner, capture->work.owner)
                && later.work.packet.source == capture->work.packet.source
                && later.work.packet.bytes[0] == capture->work.packet.bytes[0]
                && later.work.packet.bytes[1] == capture->work.packet.bytes[1]
                && (later.start > capture->start || (later.start == capture->start && following))) {
                pedal = false; break;
            }
        }
        if (!finite && ((note && (!capture->closed || capture->end > boundary)) || pedal)) {
            capture->start = boundary; ++capture;
        } else {
            if (capture == core.extension_.release_capture_cursor_) ++core.extension_.release_capture_cursor_;
            if (capture == core.extension_.pressure_capture_cursor_) ++core.extension_.pressure_capture_cursor_;
            capture = core.extension_.captures_.erase(capture);
        }
    }
    for (const auto &value : core.extension_.reverse_parameters_) core.process(route, step + 1, value);
    for (const auto &event : sequence) {
        Work reversed{event.packet, boundary + event.time, event.token, event.source, event.owner};
        reversed.packet.source = 65535;
        unsigned kind = event.packet.bytes[0] >> 4;
        if (kind == 9 && event.token) {
            reversed.token = ++core.serial_;
            if (!tokens.append({event.token, reversed.token})) return;
        } else if (kind == 8 && event.token) {
            auto token = std::find_if(tokens.begin(), tokens.end(), [&](const Token &entry) { return entry.old == event.token; });
            if (token == tokens.end()) continue;
            reversed.token = token->fresh;
            core.prepare({0, 0, reversed, Preparation::release});
            tokens.erase(token); continue;
        }
        auto previous = core.current_time_; core.current_time_ = reversed.due;
        core.process(route, step + 1, reversed);
        core.current_time_ = previous;
    }
}

template<class Core>
void AdvancedProcessing::service_generators(
    Core &core, uint64_t now, unsigned &used, unsigned work_budget) {
    using Work = typename Core::Work;
    using Reader = typename Core::Reader;
    constexpr auto system_scope = Core::system_scope;
    auto &state = core.extension_;
    // Resume at the first unvisited step. Leave one slot for output,
    // alternating generation and delivery when only one slot is available.
    if (work_budget > used && core.queued_events()) {
        if (work_budget - used > 1 || state.delivery_turn) --work_budget;
        state.delivery_turn = !state.delivery_turn;
    }
    const unsigned count = core.routes_.size();
    const unsigned first = state.generator_route < count ? state.generator_route : 0;
    const unsigned start = std::min(state.generator_step, count ? core.routes_[first].steps.size() : 0u);
    for (unsigned visit = 0; visit < count + unsigned(start != 0); ++visit) {
        unsigned i = (first + visit) % count;
        auto &route = core.routes_[i];
        if (!core.active(i)) continue;
        unsigned end = visit == count ? start : route.steps.size();
        for (unsigned position = visit ? 0 : start; position < end; ++position) {
            auto &step = route.steps[position];
            if (!step.processor && (position || (step.kind != 8 && step.kind != 9))) continue;
            if (used >= work_budget) {
                state.generator_route = i; state.generator_step = position;
                core.flush_reverse(now);
                return;
            }
            if (step.processor) {
                Work work{{}, now, 0, Core::max_routes * (position + 1) + i, core.extend_owner(0, i)};
                ProcessorOutput<Core> output(core, i, position + 1, work, work_budget - used);
                step.processor->service(now, work_budget - used, output); ++used;
            } else if (step.kind == 8) {
                if (!route.started) { route.clock.start(now, route.steps[0].bpm_milli); route.started = true; }
                if (route.clock.poll(now)) {
                    Work work{{15, {0xf8, 0, 0}}, now, 0, system_scope, 0};
                    core.process(i, 1, work); ++used;
                }
            } else {
                if (!route.started) {
                    route.started = true;
                    route.file_finished_at = UINT64_MAX;
                    const auto &bytes = route.steps[0].parameters;
                    PlayMidiFilePatch settings;
                    std::memcpy(settings.filename, bytes.data(), 96);
                    Reader reader{bytes.data() + 96, bytes.data() + bytes.size()};
                    settings.loops = uint32_t(reader.integer(4));
                    settings.pre_delay = uint32_t(reader.integer(8) / 1000000); settings.post_delay = uint32_t(reader.integer(8) / 1000000);
                    uint64_t speed = reader.integer(8); std::memcpy(&settings.speed, &speed, 8);
                    settings.playback_flags(reader.byte()); settings.transpose = int8_t(reader.byte()); settings.outputs = 1;
                    if (core.extension_.file_provider_) route.file = core.extension_.file_provider_->open_stream(settings, i);
                    if (!route.file) { route.failed = true; ++core.diagnostics_.failed; continue; }
                }
                if (route.file) {
                    GeneratedSink<Core> output(core, i, now);
                    if (!route.file->finished()) route.file->poll(uint32_t(now), output);
                    ++used;
                    if (route.file->failed()) { core.retire(i); route.failed = true; ++core.diagnostics_.failed; }
                    else if (route.file->finished()) {
                        if (route.file_finished_at == UINT64_MAX) route.file_finished_at = now;
                        bool preparing = false;
                        for (const auto &work : core.processing_) if (work.work.input == Core::max_routes + i) preparing = true;
                        if (!preparing) { core.finish_reverse(i, route.file_finished_at); route.file.reset(); }
                    }
                }
            }
        }
    }
    state.generator_route = state.generator_step = 0;
    core.flush_reverse(now);
}

template<class Core>
void AdvancedProcessing::process_step(Core &core, typename Core::Processing next) {
    using Work = typename Core::Work;
    using Preparation = typename Core::Preparation;
    using Capture = typename Core::Capture;
    using Visit = typename Core::Visit;

    const unsigned route = next.route, position = next.position;
    Work work = next.work;
    auto &entry = core.routes_[route];
    if (next.phase == Preparation::echo) {
        const auto &step = entry.steps[position];
        const unsigned copy = next.cursor;
        if (copy > step.repeats) return;
        ++next.cursor;
        Work echo = work; echo.due += step.time * copy; echo.delay += step.time * copy;
        if (echo.packet.bytes[0] >> 4 == 9) {
            const int velocity = int(std::lround(echo.packet.bytes[2] * std::pow(step.feedback, float(copy))));
            if (velocity <= 0) { core.prepare(next); return; }
            echo.packet.bytes[2] = uint8_t(std::min(127, velocity));
        }
        core.process(route, position + 1, echo); core.prepare(next); return;
    }
    if (next.phase == Preparation::steps && position < entry.steps.size()) {
        const unsigned i = position;
        auto &step = entry.steps[i];
        if (step.processor) {
            if (work.token && work.packet.bytes[0] >> 4 == 9) {
                auto visit = std::find_if(core.extension_.visits_.begin(), core.extension_.visits_.end(), [&](const Visit &entry) { return entry.token == work.token && entry.route == route && entry.step == i; });
                if (visit == core.extension_.visits_.end()) {
                    if (core.extension_.visits_.size() >= core.limits_.voices) { core.overload_route(route); return; }
                    if (!core.extension_.visits_.append({work.token, work.owner, route, i, work.input, work.packet})) { ++core.diagnostics_.dropped; return; }
                }
            }
            ProcessorOutput<Core> output(core, route, i + 1, work, core.preparation_emit_budget_);
            if (!step.processor->push(work.packet, work.input, output)) { ++core.diagnostics_.failed; core.overload(work.owner); }
            return;
        }
        bool match = core.matches(step, work);
        if ((step.kind == 0 && !match) || (step.kind == 1 && match)) return;
        if ((step.kind == 2 || step.kind == 3) && core.field(work.packet, 2, work.input) >= 0) {
            if (work.parameter.kind) {
                if (!core.numeric_fields(step, work)) return;
                core.process(route, i + 1, work); return;
            }
            int pitch = work.packet.bytes[1];
            pitch = step.kind == 2 ? pitch + step.value : 2 * step.value - pitch;
            if (pitch < 0 || pitch > 127) return;
            work.packet.bytes[1] = uint8_t(pitch);
        } else if (step.kind == 4 || step.kind == 5) {
            if (!core.numeric_fields(step, work)) return;
        } else if (step.kind == 6) {
            core.prepare({route, i, work, Preparation::echo, 1});
            return;
        } else if (step.kind == 7) {
            if (core.extension_.captures_.size() >= core.limits_.captures) { core.overload(work.owner); return; }
            Capture capture{work, route, i, work.due};
            capture.delay = work.delay;
            bool note = work.packet.bytes[0] >> 4 == 9 && work.token;
            unsigned cin = work.packet.cin;
            bool sysex = cin == 4 || (cin >= 5 && cin <= 7
                && work.packet.bytes[work.packet.size() - 1] == 0xf7);
            capture.closed = !note && !sysex;
            capture.end = capture.closed ? work.due : 0;
            if (sysex) {
                for (const auto &previous : core.extension_.captures_)
                    if (previous.route == route && previous.step == i
                        && previous.work.input == work.input && previous.frame && !previous.closed)
                        capture.frame = previous.frame;
                if (work.packet.bytes[0] == 0xf0) {
                    if (capture.frame) { core.overload(work.owner); return; }
                    capture.frame = ++core.serial_;
                }
                if (!capture.frame) { ++core.diagnostics_.dropped; return; }
                if (cin != 4) {
                    capture.closed = true; capture.end = work.due;
                    for (auto &previous : core.extension_.captures_) if (previous.frame == capture.frame) {
                        previous.closed = true; previous.end = work.due;
                    }
                }
            }
            if (!core.extension_.captures_.append(capture)) ++core.diagnostics_.dropped;
            return;
        }
        core.process(route, i + 1, work); return;
    }
}

template<class Core>
bool AdvancedProcessing::decode_step(
    Core &, typename Core::Route &route, typename Core::Step &step,
    typename Core::Reader &payload, unsigned length, unsigned reserved,
    unsigned j, unsigned inputs) {
    using Reader = typename Core::Reader;

    if (step.kind >= 128) {
        for (const auto &registration : registry()) if (registration.opcode == step.kind && registration.version == reserved) {
            if (registration.generator != (j == 0 && !inputs)) return false;
            step.processor = registration.factory(payload.cursor, length);
        }
        if (!step.processor) return false;
        payload.cursor = payload.end;
    } else if (step.kind == 0 || step.kind == 1) { if (!payload.match(step)) return false; }
    else if (step.kind == 2 || step.kind == 3) {
        step.value = int32_t(payload.integer(4));
        if (step.value < (step.kind == 2 ? -127 : 0) || step.value > 127) return false;
    }
    else if (step.kind == 4) {
        if (!payload.match(step)) return false;
        step.field = uint8_t(payload.byte()); step.input_low = int32_t(payload.integer(4)); step.input_high = int32_t(payload.integer(4));
        step.output_low = int32_t(payload.integer(4)); step.output_high = int32_t(payload.integer(4));
        int minimum = step.field == 6 ? 1 : step.field == 5 ? -8192 : 0, maximum = step.field == 6 ? 128 : step.field == 5 ? 16383 : 127;
        bool implicit = step.input_low == -1 && step.input_high == -1;
        if ((step.field != 2 && step.field != 3 && step.field != 5 && step.field != 6 && step.field != 7)
            || (!implicit && (step.input_low < minimum || step.input_high > maximum || step.input_low >= step.input_high))
            || step.output_low < minimum || step.output_high < minimum || step.output_low > maximum || step.output_high > maximum) return false;
    } else if (step.kind == 5) {
        if (!payload.match(step)) return false;
        unsigned assignments = payload.byte();
        if (!assignments || assignments > 8) return false;
        if (!step.assignments.reserve(assignments)) return false;
        for (unsigned k = 0; k < assignments; ++k) {
            Assignment assignment; assignment.field = uint8_t(payload.byte()); assignment.source = uint8_t(payload.byte()); assignment.value = int32_t(payload.integer(4));
            if (assignment.field > 9 || assignment.field == 8 || (assignment.source > 7 && assignment.source != 9 && assignment.source != 255)) return false;
            if (assignment.value < -16383 || assignment.value > 16383) return false;
            if (assignment.source != 255 && (!assignment.source || assignment.field == 0)) return false;
            if (assignment.source == 255) {
                int minimum = assignment.field == 1 || assignment.field == 6 ? 1 : assignment.field == 5 ? -8192 : 0;
                int maximum = assignment.field == 1 ? 16 : assignment.field == 6 ? 128 : assignment.field == 5 || assignment.field == 9 ? 16383 : 127;
                if (assignment.field == 0) {
                    int type = assignment.value;
                    if (!((type >= 8 && type <= 14) || type == 16 || type == 17 || type == 0xf2 || type == 0xf3 || type == 0xf6 || type == 0xf8 || type == 0xfa || type == 0xfb || type == 0xfc || type == 0xfe || type == 0xff)) return false;
                } else if (assignment.value < minimum || assignment.value > maximum) return false;
            }
            if (!step.assignments.append(assignment)) return false;
        }
    } else if (step.kind == 6) {
        step.time = payload.integer(8); step.repeats = unsigned(payload.integer(2)); uint32_t bits = uint32_t(payload.integer(4)); float feedback; std::memcpy(&feedback, &bits, 4); step.feedback = feedback;
        if (!step.time || step.time > 3600000000ull || !step.repeats || step.repeats > 64 || !std::isfinite(feedback) || feedback < 0 || feedback > 1) return false;
    } else if (step.kind == 7) { step.time = payload.integer(8); if (step.time > 3600000000ull) return false; }
    else if (step.kind == 8) {
        uint64_t bits = payload.integer(8);
        if (!positive_finite_binary64(bits) || bits > 0x408f400000000000ull /* 1000 BPM */ || j || inputs) return false;
        step.bpm_milli = unsigned(scale_binary64(1000,bits,true));
    } else if (step.kind == 10) {
        if (j || inputs) return false;
        if (!route.lfo.create()) return false;
        if (!route.lfo->config.decode(payload.cursor, length)) return false;
        payload.cursor = payload.end;
    } else {
        if (!step.parameters.resize(length)) return false;
        std::memcpy(step.parameters.data(), payload.cursor, length); payload.cursor = payload.end;
        if (j || inputs || length != 126 || !std::memchr(step.parameters.data(), 0, 96)) return false;
        bool ended = false;
        for (unsigned k = 0; k < 96; ++k) {
            unsigned c = step.parameters[k];
            if (!c) ended = true;
            else if (ended || c < 32 || c > 126 || c == '/' || c == '\\') return false;
        }
        if (!std::strcmp(reinterpret_cast<const char *>(step.parameters.data()), ".") || !std::strcmp(reinterpret_cast<const char *>(step.parameters.data()), "..")) return false;
        Reader settings{step.parameters.data() + 96, step.parameters.data() + step.parameters.size()};
        settings.integer(4);
        uint64_t pre = settings.integer(8), post = settings.integer(8), bits = settings.integer(8);
        if (pre % 1000000 || post % 1000000 || pre / 1000000 > UINT32_MAX || post / 1000000 > UINT32_MAX || !positive_finite_binary64(bits) || settings.byte() > 33) return false;
        int transpose = int8_t(settings.byte()); if (transpose == -128) return false;
    }
    return true;
}

#ifndef CNTRL_ADVANCED_ROUTING_ONLY
template void Routing<BasicProcessing>::service(
    Sink &, uint64_t, unsigned, unsigned, unsigned, unsigned);
#endif
template void Routing<AdvancedProcessing>::service(
    Sink &, uint64_t, unsigned, unsigned, unsigned, unsigned);
template void AdvancedProcessing::reverse_group<Streams>(
    Streams &, unsigned, unsigned, uint64_t, bool);
template void AdvancedProcessing::service_generators<Streams>(
    Streams &, uint64_t, unsigned &, unsigned);
template void AdvancedProcessing::process_step<Streams>(
    Streams &, Streams::Processing);
template bool AdvancedProcessing::decode_step<Streams>(
    Streams &, Streams::Route &, Streams::Step &, Streams::Reader &, unsigned, unsigned, unsigned, unsigned);

} // namespace cntrl::midi
