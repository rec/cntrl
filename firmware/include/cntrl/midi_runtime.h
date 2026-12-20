#pragma once
#ifndef CNTRL_RUNTIME_TRACE
#define CNTRL_RUNTIME_TRACE(name) ((void)0)
#endif
#ifndef CNTRL_RUNTIME_PACKET
#define CNTRL_RUNTIME_PACKET(route, packet) ((void)0)
#endif
#include "document.h"
#include "midi_bridge.h"
#include "midi_monitor.h"
#include "text_messages.h"
#include "midi_arpeggiator.h"
#include "checked_array.h"
#include "checked_list.h"
#include <cstdio>
#include <charconv>
#include <limits>

namespace cntrl::midi {
struct InputEvent {
    static constexpr unsigned absent = std::numeric_limits<unsigned>::max();
    unsigned input = 0, forward = absent, clock_source = 0, cable_input = absent;
    unsigned cable = 0;
    Packet packet{};
    uint8_t byte = 0;
    bool packetized = false, relay = false;
};

// Platform services supply nonblocking raw events, time and physical delivery.
// This class owns fairness, musical service order and diagnostics policy.
class Runtime {
public:
    TextMessages text_messages;
    MidiArpeggiator arpeggiator;
    Monitor &monitor() { return monitor_; }
    Streams &streams() { return streams_; }
    bool changing_setup() const { return changing_setup_; }
    void finish_setup_change(bool commit) { if (commit) changing_setup_ = setup_ready_ = false; }
    template<class Services>
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(midi_setup_handoff)
#endif
    bool configuration_handoff(Services &s) {
        if (!changing_setup_) {
            changing_setup_ = true; setup_ready_ = false; setup_started_ = s.milliseconds();
            std::memset(setup_channels_, 0, sizeof(setup_channels_)); setup_step_ = 0;
            for (const auto &output : static_cast<Sink &>(s).state().outputs) if (output.output < 16)
                for (const auto &channel : output.channels) setup_channels_[output.output] |= uint16_t(1u << channel.channel);
            s.each_note([&](unsigned output,unsigned channel,unsigned,unsigned,unsigned) {
                setup_channels_[output] |= uint16_t(1u << channel);
            });
            streams_.deactivate(); arpeggiator.suspend(); arpeggiator_parsers_.clear();
            for (auto &parser : trigger_parsers_) parser.reset();
            s.runtime_midi_files().player.cancel();
            s.runtime_pages().generator.stop(); s.midi_bridge().stop();
            monitor_.close(); text_messages = TextMessages();
        }
        if (!setup_ready_) poll_setup_change(s);
        return setup_ready_;
    }
    uint64_t stream_time(uint32_t now) { return extend(now); }
    bool prepare(Outputs outputs) {
        const unsigned count = outputs.route_count();
        if (generations_.size() == count) return true;
        CheckedArray<uint64_t> candidate;
        if (!candidate.resize(count)) return false;
        for (unsigned i = 0; i < std::min(count,generations_.size()); ++i) candidate[i] = generations_[i];
        generations_.swap(candidate); return true;
    }
    unsigned parser_memory_failures() const { return parser_memory_failures_; }
    bool prepare_arpeggiator_configuration(const uint8_t *settings,Sink &sink,Outputs outputs) {
        const unsigned capacity = arpeggiator_parsers_.capacity();
        unsigned count = arpeggiator_parsers_.size();
        const unsigned inputs = settings ? u16(settings + 10) : 0;
        for (const auto &endpoint : outputs) {
            if (!endpoint.input || endpoint.transport != OutputTransport::physical || !(inputs & (1u << endpoint.route))) continue;
            bool present = false;
            for (const auto &entry : arpeggiator_parsers_) if (entry.input == endpoint.route && !entry.cable) present = true;
            if (!present) ++count;
        }
        if (!arpeggiator_parsers_.reserve(count)) return false;
        if (arpeggiator.prepare_configuration(settings,sink)) {
            prepared_parser_capacity_ = capacity; parser_configuration_prepared_ = true;
            return true;
        }
        arpeggiator_parsers_.trim(arpeggiator_parsers_.capacity() - capacity);
        return false;
    }
    void finish_arpeggiator_configuration(bool commit) {
        if (!parser_configuration_prepared_) return;
        if (commit) arpeggiator.finish_configuration();
        else {
            arpeggiator.discard_prepared_configuration();
            if (parser_configuration_prepared_)
                arpeggiator_parsers_.trim(arpeggiator_parsers_.capacity() - prepared_parser_capacity_);
        }
        parser_configuration_prepared_ = false;
    }
#ifdef CNTRL_NOINLINE
    CNTRL_NOINLINE
#endif
    Runtime(unsigned source_items = 64, unsigned input_budget_us = 180)
        : source_items_(source_items), input_budget_us_(input_budget_us) {}
    template<class Services>
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(midi_runtime_poll)
#endif
    void poll(Services &s) {
        const uint32_t poll_time = s.microseconds();
        if (polled_) max_service_gap_us_ = std::max(max_service_gap_us_, uint32_t(poll_time - previous_poll_us_));
        previous_poll_us_ = poll_time; polled_ = true;
        s.midi_transport_poll();
        if (changing_setup_) { poll_setup_change(s); return; }
        auto &bridge = s.midi_bridge();
        auto &files = s.runtime_midi_files();
        auto &pages = s.runtime_pages();
        const bool topology_ready = prepare(s.midi_outputs());
        if (!topology_ready && !topology_memory_failed_) { ++parser_memory_failures_; s.error(ui::i18n::text(ui::i18n::Message::midi_input_memory_unavailable)); }
        topology_memory_failed_ = !topology_ready;
        s.note_routing = &arpeggiator;
        bridge.host_connected(s.midi_host_connected());
        uint32_t begin = s.microseconds(), now = s.milliseconds();
        text_messages.poll(now);
        s.pickup_time(begin);
        bridge.connected(s.midi_device_connected(), now);
        uint64_t stream_time = extend(s.microseconds());
        for (const auto &endpoint : s.midi_outputs()) {
            if (endpoint.route >= generations_.size()) continue;
            bool present = endpoint_connected(s,endpoint,0);
            uint64_t identity = endpoint_identity(s, endpoint.route, 0);
            uint64_t generation = endpoint_generation(s, endpoint.route, 0);
            if (!present || generation != generations_[endpoint.route] || !bridge.usb_enabled(endpoint.route)) text_messages.forget(endpoint.route);
            if (!bridge.usb_enabled(endpoint.route)) {
                arpeggiator.disconnect(endpoint.route);
                if (endpoint.route < 16) trigger_parsers_[endpoint.route].reset();
            }
            if (!present || generation != generations_[endpoint.route]) s.forget_pickup_source(endpoint.route);
            if (!present || generation != generations_[endpoint.route]) {
                if (endpoint.route < 16) trigger_parsers_[endpoint.route].reset();
                arpeggiator.disconnect(endpoint.route);
                arpeggiator_parsers_.erase_if([&](const ArpeggiatorParser &entry) { return entry.input == endpoint.route; });
                files.looper.connection(endpoint.route); files.forget_input(endpoint.route); s.forget_output(endpoint.route);
            }
            if (monitor_.active()) monitor_.connection(endpoint.route, present, identity, generation, s.microseconds());
            if (generation != generations_[endpoint.route]) {
                streams_.connection(endpoint.route, false, identity, stream_time);
                streams_.output_connection(endpoint.route, false, identity);
                generations_[endpoint.route] = generation;
            }
            streams_.connection(endpoint.route, present, identity, stream_time);
            streams_.output_connection(endpoint.route, present, identity);
        }
        if (!s.midi_document_valid()) streams_.stop_all();
        if (!s.midi_document_valid()) pages.generator.stop();
        if (!s.midi_document_valid()) files.looper.clear();
        if (!s.midi_document_valid()) arpeggiator.stop();
        unsigned available = s.clock_available();
        bool reserved = false;
#if CNTRL_PANIC
        reserved = s.panic_owns_midi || s.panic.active();
        if (reserved) { files.player.cancel(); streams_.stop_file_playback(); streams_.stop_all(); }
#endif
#if CNTRL_CABLE_TEST
        reserved = reserved || s.cable_test.enabled();
#endif
        if (reserved) files.looper.stop();
        if (reserved) arpeggiator.suspend();
        unsigned stream_clocks = streams_.clock_outputs();
        streams_.clock_owner(files.player.clock_outputs() | (pages.clock_owner() & ~stream_clocks));
        bridge.clock_owner(pages.clock_owner() | files.player.clock_outputs() | stream_clocks);
        pages.poll_clock(s.microseconds(), reserved ? 0 : available & ~files.player.clock_outputs() & ~stream_clocks, s);
        unsigned count = s.midi_source_count();
        CNTRL_RUNTIME_TRACE(midi_inputs);
        for (unsigned i = 0; i < count && uint32_t(s.microseconds() - begin) < input_budget_us_; ++i) {
            unsigned source = (source_cursor_ + i) % count;
            for (unsigned item = 0; item < source_items_ && uint32_t(s.microseconds() - begin) < input_budget_us_; ++item) {
                InputEvent event;
                if (!s.midi_read_event(source, event)) break;
                CNTRL_RUNTIME_TRACE(midi_ingress);
                CNTRL_RUNTIME_PACKET(event.input, event.packetized ? event.packet.packed(event.input) : uint32_t(event.byte) << 8);
                event.packet.source = uint16_t(event.input * 16 + event.cable);
                uint32_t timestamp = s.microseconds();
                bool diagnostic_traffic = false;
#if CNTRL_CABLE_TEST
                diagnostic_traffic = s.cable_test.enabled();
#endif
                if (event.packetized) monitor_.packet(Monitor::Direction::incoming, event.input, event.cable, event.packet, timestamp, diagnostic_traffic);
                else monitor_.byte(Monitor::Direction::incoming, event.input, event.cable, event.byte, timestamp, diagnostic_traffic);
                if (!bridge.usb_enabled(event.input)) continue;
                if (event.packetized) {
                    for (unsigned b = 0; b < event.packet.size(); ++b)
                        text_messages.byte(event.input, event.cable, event.packet.bytes[b], now);
                } else text_messages.byte(event.input, event.cable, event.byte, now);
                uint8_t status = event.packetized ? event.packet.bytes[0] : event.byte;
                if (status == 0xf8 || (status >= 0xfa && status <= 0xfc))
                    pages.clock_message(event.input, status, timestamp);
                if (status == 0xf8 && !reserved) {
                    unsigned outputs = pages.relay_clock_outputs(event.input) & available & ~files.player.clock_outputs() & ~stream_clocks;
                    for (unsigned route = 0; outputs; ++route, outputs >>= 1)
                        if (outputs & 1) s.submit(route, {15, {0xf8, 0, 0}});
                }
                if (event.input >= generations_.size()) continue;
                auto position = pages.beat_position(timestamp);
                if (!reserved) {
                    auto arp_position = pages.arpeggiator_beat_position(timestamp);
                    arpeggiator.poll(arp_position,available,bridge.busy_outputs() | files.player.sysex_outputs() | streams_.sysex_outputs(),s,pages.clock_period());
                    prepare_arpeggiator_inputs(s.midi_outputs());
                    if (event.packetized) arpeggiator.receive(event.input,event.cable,event.packet,arp_position);
                    else if (arpeggiator.input_selected(event.input) && event.cable < 16) {
                        Packet packet;
                        auto *parser = arpeggiator_parser(event.input,event.cable,event.byte);
                        if (parser && parser->receive(event.byte,packet)) arpeggiator.receive(event.input,event.cable,packet,arp_position);
                    }
                }
                if (!reserved) files.looper.poll(position,pages.clock_ready(),available,s,pages.clock_period());
                if (event.packetized) files.receive(event.input,event.packet,timestamp,reserved ? BeatPosition{} : position);
                else files.receive(event.input,event.byte,timestamp,reserved ? BeatPosition{} : position);
#if CNTRL_CABLE_TEST
                if (s.cable_test.enabled()) {
                    if (event.input < 16) trigger_parsers_[event.input].reset();
                    if (!event.packetized && event.cable_input != InputEvent::absent)
                        s.cable_test.receive(event.cable_input, event.byte, now);
                    continue;
                }
#endif
#if CNTRL_PANIC
                if (s.panic_owns_midi) {
                    if (event.input < 16) trigger_parsers_[event.input].reset();
                    continue;
                }
#endif
                const bool consumed = trigger(s, event, now, 0);
                const unsigned input_pending = streams_.pending();
                const uint32_t input_started = s.microseconds();
                if (event.packetized) {
                    if (!consumed) streams_.receive(event.input, event.packet, extend(timestamp));
                } else streams_.byte(event.input, event.byte, extend(timestamp), event.cable, consumed);
                const uint32_t input_elapsed = s.microseconds() - input_started;
                if (input_elapsed > max_stream_input_us_) {
                    max_stream_input_us_ = input_elapsed; max_stream_input_pending_ = input_pending;
                }
                if (streams_.explicit_system()) continue;
                if (event.forward == InputEvent::absent) continue;
                if (consumed && event.packetized) continue;
                if (event.relay) {
                    bridge.relay_packet(event.forward, event.packet, now);
                    continue;
                }
                if (event.packetized) {
                    const auto *output = s.midi_outputs().route(event.forward);
                    if (output && s.available(output->name)) bridge.forward_packet(event.forward, event.packet, now);
                } else bridge.receive(event.forward, event.byte, now, event.input * 16 + event.cable, consumed);
            }
        }
        source_cursor_ = count ? (source_cursor_ + 1) % count : 0;
        CNTRL_RUNTIME_TRACE(midi_derived);
        files.looper.poll(pages.beat_position(s.microseconds()),pages.clock_ready(),available,s,pages.clock_period());
        const auto arp_clock = pages.arpeggiator_beat_position(s.microseconds());
        arpeggiator.poll(arp_clock,available,bridge.busy_outputs() | files.player.sysex_outputs() | streams_.sysex_outputs(),s,pages.clock_period());
        prepare_arpeggiator_inputs(s.midi_outputs());
#if CNTRL_SWITCHES
        s.midi_switch_tick(now);
#endif
#if CNTRL_PANIC
        if (s.panic_owns_midi) {
            if (!s.loop_cleaning() && !s.loop_control_reset_pending()) s.panic.tick(now, bridge.handoff(s));
            if (!s.panic.active()) { bridge.configure(s.runtime.interface); s.panic_owns_midi = false; }
        } else
#endif
        CNTRL_RUNTIME_TRACE(midi_bridge);
#if CNTRL_CABLE_TEST
        if (s.cable_test.enabled()) { if (!s.loop_cleaning() && !s.loop_control_reset_pending() && bridge.handoff(s)) s.cable_test.tick(now); }
        else
#endif
        bridge.service(s, now, files.player.sysex_outputs() | streams_.sysex_outputs());
        bool exclusive = false;
#if CNTRL_PANIC
        exclusive = s.panic_owns_midi;
#endif
#if CNTRL_CABLE_TEST
        exclusive = exclusive || s.cable_test.enabled();
#endif
        CNTRL_RUNTIME_TRACE(midi_streams);
        if (exclusive) streams_.stop_all();
        else {
            streams_.beat_position(pages.beat_position(s.microseconds()));
            const unsigned service_pending = streams_.pending();
            const uint32_t service_started = s.microseconds();
            streams_.service(s, extend(service_started), available,
                bridge.busy_outputs() | files.player.sysex_outputs(), 64, files.player.sysex_outputs());
            const uint32_t service_elapsed = s.microseconds() - service_started;
            if (service_elapsed > max_stream_service_us_) {
                max_stream_service_us_ = service_elapsed; max_stream_service_pending_ = service_pending;
            }
        }
        CNTRL_RUNTIME_TRACE(midi_reclaim);
        if (!exclusive) s.pickup_poll(s.microseconds(), bridge.destinations(),
            available & ~bridge.busy_outputs() & ~files.player.sysex_outputs() & ~streams_.sysex_outputs());
        CNTRL_RUNTIME_TRACE(midi_flush);
        s.midi_flush();
        if (monitor_.active()) monitor_.poll(s.microseconds());
        CNTRL_RUNTIME_TRACE(midi_files);
        files.recorder.poll(s.microseconds());
        if (files.recorder.failed() && !recording_failed_) s.error(ui::i18n::text(ui::i18n::Message::midi_recording_write_failed));
        recording_failed_ = files.recorder.failed();
        const uint32_t file_now = s.microseconds();
        if (!files.service_arpeggio(arpeggiator,arp_clock,file_now,s)
            && !files.looper.file_transport_busy() && bridge.sysex_ready(files.player.sysex_outputs()))
            files.player.poll(file_now,s.clock_available(),s);
        files.loop_storage_poll();
        s.midi_flush();
        uint32_t elapsed = s.microseconds() - begin;
        if (elapsed > max_midi_us_) max_midi_us_ = elapsed;
    }
    void scanned(uint32_t gap) { if (gap > max_scan_gap_) max_scan_gap_ = gap; ++scan_count_; }
    void displayed() { ++display_count_; }
    template<class Replies>
    void stream_status(Replies &replies) const {
        const auto &counts = streams_.diagnostics();
        const auto lfos = streams_.lfo_status();
        char response[512];
        char failed[17];
        *std::to_chars(failed,failed + sizeof(failed) - 1,lfos.failed,16).ptr = 0;
        std::snprintf(response, sizeof(response), "CNTRL MIDI STREAMS %u %u %u %u %lu %lu %lu %lu lfos=%u pending=%u stopping=%u waiting=%u missing=%u failed=%s failed_count=%u coalesced=%lu skipped=%lu bytes=%lu heap_used=%u heap_peak=%u heap_budget=%u allocations=%u allocation_failures=%u",
            streams_.selected(), streams_.pending(), streams_.voices(), streams_.recovery(),
            (unsigned long)counts.transmitted, (unsigned long)counts.dropped,
            (unsigned long)counts.overloaded, (unsigned long)counts.failed,
            lfos.running, lfos.pending, lfos.stopping, lfos.waiting, lfos.missing,
            failed, lfos.failed_count, (unsigned long)counts.coalesced, (unsigned long)counts.skipped,
            (unsigned long)streams_.retained_bytes(), memory_used, memory_peak, memory_budget, memory_allocations, memory_failures);
        replies.reply(response);
    }
    template<class Replies>
    void reset(Replies &replies) {
        max_midi_us_ = max_scan_gap_ = max_service_gap_us_ = 0;
        max_stream_input_us_ = max_stream_service_us_ = 0;
        max_stream_input_pending_ = max_stream_service_pending_ = 0;
        polled_ = false; replies.reply("CNTRL OK");
    }
    template<class Services>
    void status(const Bridge &bridge, unsigned route, const Document &document, Services &s) const {
        if (route >= bridge.destinations()) { s.reply("CNTRL ERROR midi-route"); return; }
        unsigned errors = 0;
        if (document.valid()) for (const auto &endpoint : s.midi_outputs())
            if (endpoint.port != no_port && uint8_t(s.port_mode(endpoint.port)) != document.trs_modes()[endpoint.port])
                errors |= 1u << endpoint.port;
        const auto &counts = bridge.counters(route);
        unsigned quarantine = 0;
        for (unsigned cable = 0; cable < 16; ++cable) if (bridge.input_quarantined(route, cable)) quarantine |= 1u << cable;
        uint32_t uart_drops = 0, uart_overrun_latches = 0;
        uart_counters(s, route, uart_drops, uart_overrun_latches, 0);
        char response[512];
        std::snprintf(response, sizeof(response), "CNTRL MIDI %u %u %lu %lu %lu %lu %u %lu %lu %lu %lu %u bridge_quarantine=%x stream_quarantine=%x pedal_quarantine=%u service_gap_us=%lu stream_input_us=%lu stream_input_pending=%u stream_service_us=%lu stream_service_pending=%u uart_rx_drops=%lu uart_overrun_latches=%lu",
            unsigned(bridge.enabled()), route, (unsigned long)counts.received,
            (unsigned long)counts.transmitted, (unsigned long)counts.dropped, (unsigned long)counts.aborted,
            counts.high_water, (unsigned long)max_midi_us_, (unsigned long)max_scan_gap_,
            (unsigned long)scan_count_, (unsigned long)display_count_, errors, quarantine,
            streams_.input_quarantine(route), unsigned(bridge.pedal_quarantined(route)), (unsigned long)max_service_gap_us_,
            (unsigned long)max_stream_input_us_, max_stream_input_pending_,
            (unsigned long)max_stream_service_us_, max_stream_service_pending_,
            (unsigned long)uart_drops, (unsigned long)uart_overrun_latches);
        s.reply(response);
    }
private:
    bool changing_setup_ = false, setup_ready_ = false;
    uint32_t setup_started_ = 0;
    uint16_t setup_channels_[16] = {};
    unsigned setup_step_ = 0;
    template<class Services>
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(midi_setup_cleanup)
#endif
    void poll_setup_change(Services &s) {
        const uint32_t now = s.microseconds();
        for (unsigned source = 0; source < s.midi_source_count(); ++source) {
            InputEvent ignored;
            for (unsigned i = 0; i < 64 && s.midi_read_event(source, ignored); ++i) {}
        }
        if (setup_ready_) return;
        auto &files = s.runtime_midi_files(); auto &pages = s.runtime_pages(); auto &bridge = s.midi_bridge();
        const unsigned available = s.clock_available();
        const bool stored = files.stop_setup(now);
        if (files.recorder.failed() && !recording_failed_) s.error(ui::i18n::text(ui::i18n::Message::midi_recording_write_failed));
        recording_failed_ = files.recorder.failed();
        pages.generator.poll(now, available, s);
        arpeggiator.poll(pages.arpeggiator_beat_position(now), available, 0, s, pages.clock_period());
        streams_.service(s, extend(now), available, 0, 64);
        files.looper.poll(pages.beat_position(now), false, available, s, pages.clock_period());
        files.player.poll(now, available, s);
        bridge.service(s, s.milliseconds());
        const bool timed_out = uint32_t(s.milliseconds() - setup_started_) >= 1000;
        bool reset = true;
        if (!s.loop_control_reset_pending() && bridge.handoff(s)) {
            for (unsigned output = 0; output < 16; ++output) {
                if (!(available & (1u << output))) {
                    if (setup_channels_[output]) setup_step_ = 0;
                    setup_channels_[output] = 0; continue;
                }
                if (!setup_channels_[output]) continue;
                unsigned channel = 0; while (!(setup_channels_[output] & (1u << channel))) ++channel;
                if (s.reset_channel(output, channel, setup_step_) && ++setup_step_ == 9) {
                    setup_channels_[output] &= uint16_t(~(1u << channel)); setup_step_ = 0;
                }
                reset = false; break;
            }
        } else reset = false;
        s.midi_flush();
        const bool drained = reset && !files.player.cleaning() && !s.loop_cleaning() && !s.loop_control_reset_pending()
            && !streams_.recovery() && !streams_.lfo_status().stopping && !arpeggiator.cleaning()
            && !pages.generator.stopping() && s.output_idle();
        if (!stored || (!drained && !timed_out)) return;
        if (timed_out && !drained) s.error(ui::i18n::text(ui::i18n::Message::midi_cleanup_incomplete));
        streams_.discard_cleanup(); arpeggiator.discard_cleanup();
        files.player.discard_cleanup(); pages.generator.discard_cleanup();
        for (unsigned output = 0; output < 16; ++output) s.forget_output(output);
        // Retire the looper's final ownership after physical state was released.
        files.looper.poll(pages.beat_position(now), false, available, s, pages.clock_period());
        setup_ready_ = true;
    }
    Monitor monitor_;
    Parser trigger_parsers_[16];
    struct ArpeggiatorParser { unsigned input, cable; Parser parser; };
    CheckedList<ArpeggiatorParser> arpeggiator_parsers_;
    unsigned prepared_parser_capacity_ = 0;
    bool parser_configuration_prepared_ = false;
    Streams streams_;
    CheckedArray<uint64_t> generations_;
    unsigned parser_memory_failures_ = 0;
    bool topology_memory_failed_ = false;
    void prepare_arpeggiator_inputs(Outputs outputs) {
        if (!arpeggiator.configured()) { arpeggiator_parsers_.release(); arpeggiator.input_memory_ready(true); return; }
        unsigned count = 0;
        for (const auto &endpoint : outputs)
            if (endpoint.input && endpoint.transport == OutputTransport::physical && arpeggiator.input_selected(endpoint.route)) ++count;
        arpeggiator_parsers_.erase_if([&](const ArpeggiatorParser &entry) { return !arpeggiator.input_selected(entry.input); });
        const bool ready = arpeggiator_parsers_.reserve(std::max(count,arpeggiator_parsers_.size()));
        arpeggiator.input_memory_ready(ready);
        if (!ready) ++parser_memory_failures_;
    }
    Parser *arpeggiator_parser(unsigned input, unsigned cable, uint8_t byte) {
        for (auto &entry : arpeggiator_parsers_) if (entry.input == input && entry.cable == cable) return &entry.parser;
        if (byte < 0x80 || byte >= 0xf0) return nullptr;
        auto *entry = arpeggiator_parsers_.append({input,cable,{}});
        if (!entry) { ++parser_memory_failures_; arpeggiator.input_memory_ready(false); return nullptr; }
        return &entry->parser;
    }
    uint64_t stream_time_ = 0;
    uint32_t previous_time_ = 0;
    uint64_t extend(uint32_t now) {
        stream_time_ += uint32_t(now - previous_time_); previous_time_ = now;
        return stream_time_;
    }
    template<class Services>
    auto trigger(Services &s, const InputEvent &event, uint32_t now, int)
        -> decltype(s.midi_trigger(event.input, event.cable, event.packet, now)) {
        Packet packet = event.packet;
        if (!event.packetized) {
            if (event.input >= 16 || !trigger_parsers_[event.input].receive(event.byte, packet)) return false;
            packet.source = uint16_t(event.input * 16 + event.cable);
        }
        const unsigned kind = packet.bytes[0] >> 4;
        if (packet.cin != kind || packet.bytes[1] >= 128) return false;
        if (kind == 12) return scene_midi(s, event.input, event.cable, packet, 0);
        if ((kind != 8 && kind != 9 && kind != 11) || packet.bytes[2] >= 128) return false;
        if (kind == 11) scene_midi(s, event.input, event.cable, packet, 0);
        if (kind == 9 && !packet.bytes[2]) {
            packet.cin = 8;
            packet.bytes[0] -= 16;
        }
        return s.midi_trigger(event.input, event.cable, packet, now);
    }
    template<class Services>
    static bool trigger(Services &, const InputEvent &, uint32_t, long) { return false; }
    template<class Services>
    static auto scene_midi(Services &s, unsigned input, unsigned cable, const Packet &packet, int)
        -> decltype(s.scene_midi(input, cable, packet)) { return s.scene_midi(input, cable, packet); }
    template<class Services>
    static bool scene_midi(Services &, unsigned, unsigned, const Packet &, long) { return false; }
    template<class Services>
    static auto endpoint_connected(Services &s, const OutputConnection &endpoint, int) -> decltype(s.midi_endpoint_connected(endpoint.route)) {
        return s.midi_endpoint_connected(endpoint.route);
    }
    template<class Services>
    static bool endpoint_connected(Services &s, const OutputConnection &endpoint, long) {
        return endpoint.transport == OutputTransport::physical
            || (endpoint.transport == OutputTransport::usb_host ? s.midi_host_connected() : s.midi_device_connected());
    }
    template<class Services>
    static auto endpoint_identity(Services &s, unsigned route, int) -> decltype(s.midi_endpoint_identity(route)) {
        return s.midi_endpoint_identity(route);
    }
    template<class Services>
    static uint64_t endpoint_identity(Services &, unsigned route, long) { return route + 1; }
    template<class Services>
    static auto endpoint_generation(Services &s, unsigned route, int) -> decltype(s.midi_endpoint_generation(route)) {
        return s.midi_endpoint_generation(route);
    }
    template<class Services>
    static uint64_t endpoint_generation(Services &, unsigned, long) { return 0; }
    template<class Services>
    static auto uart_counters(Services &s, unsigned route, uint32_t &drops, uint32_t &latches, int)
        -> decltype(s.midi_uart_counters(route, drops, latches)) { return s.midi_uart_counters(route, drops, latches); }
    template<class Services>
    static void uart_counters(Services &, unsigned, uint32_t &, uint32_t &, long) {}
    unsigned source_items_, input_budget_us_, source_cursor_ = 0;
    uint32_t max_midi_us_ = 0, max_scan_gap_ = 0, scan_count_ = 0, display_count_ = 0;
    uint32_t previous_poll_us_ = 0, max_service_gap_us_ = 0;
    // Queue sizes are captured at entry to the call which sets each maximum.
    uint32_t max_stream_input_us_ = 0, max_stream_service_us_ = 0;
    unsigned max_stream_input_pending_ = 0, max_stream_service_pending_ = 0;
    bool polled_ = false;
    bool recording_failed_ = false;
};
} // namespace cntrl::midi
