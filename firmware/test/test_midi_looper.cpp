#include <cntrl/midi_looper.h>
#include <cassert>
#include <cstdio>
#include <vector>
#include <string>

using namespace cntrl::midi;
struct RecordingSink : cntrl::midi::Sink {
    std::vector<Packet> sent[2];
    unsigned blocked = 0;
    unsigned allowance = UINT32_MAX;
    unsigned capture_contexts(unsigned inputs, unsigned channels) const override {
        return cntrl::midi::Sink::capture_contexts(inputs & 3,channels) / 16;
    }
    bool write_packet(unsigned output, const Packet &packet) override {
        if ((blocked & (1u << output)) || !allowance) return false;
        --allowance;
        sent[output].push_back(packet); return true;
    }
};
struct Session {
    LoopFile source, index;
    MidiFilePlayer player{source,index};
    MidiFileRecorder recorder{source};
    MidiLooper loop{player,recorder};
    RecordingSink sink;
    uint64_t position = 0;
    unsigned per_poll = UINT32_MAX;
    Session(unsigned events = 512, unsigned outputs = 1, cntrl::midi::PlaybackTransform transform = {}) {
        assert(source.reserve(128) && index.reserve(128));
        LooperSettings settings; settings.events = events; settings.outputs = uint16_t(outputs); settings.transform = transform;
        assert(loop.configure(settings,sink));
    }
    BeatPosition clock() const { return {position,1,true}; }
    void poll(uint64_t value, unsigned count = 1) {
        position = value;
        for (unsigned i = 0; i < count; ++i) { sink.allowance = per_poll; loop.poll(clock(),true,3,sink); }
    }
    void note(unsigned key, bool on) { loop.receive(0,0,{uint8_t(on ? 9 : 8),{uint8_t(on ? 0x90 : 0x80),uint8_t(key),uint8_t(on ? 100 : 0)}},clock()); }
    void take() {
        assert(loop.record(clock(),500000)); poll(MidiLooper::beat); note(60,true);
        poll(MidiLooper::beat + MidiLooper::beat / 2); note(60,false);
        assert(loop.record(clock(),500000)); poll(MidiLooper::beat * 2);
        assert(loop.state() == MidiLooper::State::playing);
    }
};
void a_loop_transposes_and_remaps_releases_with_its_attacks() {
    Session s(512,1,{-12,5});
    s.take();
    assert(s.sink.sent[0].size() == 1 && s.sink.sent[0][0].bytes[0] == 0x94 && s.sink.sent[0][0].bytes[1] == 48);
    s.poll(MidiLooper::beat * 2 + MidiLooper::beat / 2);
    assert(s.sink.sent[0].size() == 2 && s.sink.sent[0][1].bytes[0] == 0x84 && s.sink.sent[0][1].bytes[1] == 48);
}
void status_preserves_long_duration_and_following_fields() {
    Session s; s.take();
    struct Replies {
        std::string text;
        void reply(const char *value) { text = value; }
    } replies;
    s.loop.status(replies);
    assert(replies.text.find("length=4294967296 late=0 max_late_us=0 failed=0 discarded=0 backward=0 direction_pending=0") != std::string::npos);
}
void first_wrap_and_thousands_of_irregular_cycles_keep_absolute_phase() {
    Session s; s.take();
    assert(s.loop.length() == MidiLooper::beat && s.sink.sent[0].size() == 1);
    for (unsigned i = 2; i < 4002; ++i) {
        s.poll(MidiLooper::beat * i + MidiLooper::beat / 2);
        s.poll(MidiLooper::beat * (i + 1) + (i % 17) * MidiLooper::beat / 16384);
    }
    assert(s.loop.late_boundaries() == 0 && s.loop.failed_outputs() == 0);
    assert(s.loop.maximum_boundary_late_us() <= 489);
    assert(s.sink.sent[0].size() == 8001);
    s.loop.stop(); s.loop.poll(s.clock(),true,3,s.sink);
    assert(!s.sink.loop_cleaning());
}
void a_silent_take_has_a_positive_length_and_can_be_stopped() {
    Session s;
    assert(!s.loop.finish_take(s.clock()));
    assert(s.loop.state() == MidiLooper::State::empty);
    assert(s.loop.record(s.clock(),500000)); s.poll(MidiLooper::beat);
    assert(s.loop.finish_take(s.clock()));
    assert(s.loop.finish_take({MidiLooper::beat * 2,1,true}));
    s.poll(MidiLooper::beat * 2);
    assert(s.loop.state() == MidiLooper::State::playing && s.loop.events() == 0);
    assert(!s.loop.finish_take(s.clock()));
    assert(s.loop.state() == MidiLooper::State::playing);
    assert(s.sink.sent[0].empty()); s.loop.stop();
    assert(s.loop.state() == MidiLooper::State::stopped);
    assert(s.loop.direction({0,1,false}));
    assert(s.loop.state() == MidiLooper::State::stopped && s.loop.length() == MidiLooper::beat && !s.loop.events());
    assert(s.loop.backward());
}
void overdub_is_published_at_a_boundary_and_undo_has_one_level() {
    Session s; s.take(); assert(s.loop.record(s.clock(),500000));
    s.poll(MidiLooper::beat * 2 + MidiLooper::beat / 2);
    s.poll(MidiLooper::beat * 3); assert(s.loop.state() == MidiLooper::State::overdubbing);
    s.note(64,true); s.poll(MidiLooper::beat * 3 + MidiLooper::beat / 2); s.note(64,false);
    assert(s.loop.record(s.clock(),500000)); s.poll(MidiLooper::beat * 4,16);
    assert(s.loop.state() == MidiLooper::State::preparing);
    s.poll(MidiLooper::beat * 4 + MidiLooper::beat / 2);
    s.poll(MidiLooper::beat * 5,8); assert(s.loop.events() == 4 && s.loop.undo_available());
    assert(s.loop.undo(s.clock())); s.poll(MidiLooper::beat * 5 + MidiLooper::beat / 2,8);
    s.poll(MidiLooper::beat * 6,8); assert(s.loop.events() == 2 && !s.loop.undo_available());
}
void stopping_an_unowned_session_does_not_cancel_an_ordinary_recording() {
    Session s; assert(s.recorder.start({},0)); s.loop.stop(); assert(s.recorder.active());
    assert(!s.loop.record(s.clock(),500000)); assert(s.recorder.active());
}
void stopped_loop_retains_its_take_during_file_recording() {
    Session s; s.take();
    assert(s.loop.file_transport_busy());
    s.loop.stop(); s.poll(s.position);
    assert(s.loop.owned() && !s.loop.file_transport_busy());
    assert(s.recorder.start({},0));
    assert(!s.loop.play_stop(s.clock()));
    assert(!s.loop.record(s.clock(),500000));
    s.loop.stop();
    assert(s.recorder.active() && s.loop.length() == MidiLooper::beat);
    s.recorder.cancel();
    assert(s.loop.play_stop(s.clock()));
    s.poll(MidiLooper::beat * 3);
    assert(s.loop.playing());
}
void a_blocked_destination_retires_without_stalling_a_healthy_destination() {
    Session s(512,3); s.take(); s.sink.blocked = 2;
    s.poll(MidiLooper::beat * 2 + MidiLooper::beat / 2);
    s.poll(MidiLooper::beat * 3);
    assert(s.loop.failed_outputs() == 2 && s.sink.sent[0].size() == 3);
    unsigned failed_count = unsigned(s.sink.sent[1].size());
    s.sink.blocked = 0; s.poll(MidiLooper::beat * 3 + MidiLooper::beat / 2);
    assert(s.sink.sent[1].size() == failed_count + 1 && !s.sink.loop_cleaning(2));
    s.poll(MidiLooper::beat * 4);
    assert(s.sink.sent[1].size() == failed_count + 1 && s.sink.sent[0].size() == 5);
}
void capacity_failure_discards_only_the_candidate() {
    Session s(4); s.take(); assert(s.loop.record(s.clock(),500000));
    s.poll(MidiLooper::beat * 2 + MidiLooper::beat / 2); s.poll(MidiLooper::beat * 3);
    s.note(64,true); s.note(67,true);
    assert(s.loop.error() == MidiLooper::Error::capacity && s.loop.state() == MidiLooper::State::playing);
    assert(s.loop.events() == 2 && !s.loop.undo_available());
}
void fine_controls_and_parameters_are_complete_atomic_transactions() {
    Session s; assert(s.loop.record(s.clock(),500000)); s.poll(MidiLooper::beat);
    auto cc = [&](unsigned input, unsigned cable, unsigned control, unsigned value) {
        s.loop.receive(input,cable,{11,{0xb0,uint8_t(control),uint8_t(value)}},s.clock());
    };
    cc(0,0,1,65); s.position += MidiLooper::beat / MidiLooper::ppqn * 4;
    s.loop.receive(1,3,{9,{0x90,62,101}},s.clock());
    s.position += MidiLooper::beat / MidiLooper::ppqn * 4; cc(0,0,33,17);
    cc(2,1,99,4); cc(2,1,98,5); cc(2,1,6,6); cc(2,1,38,7);
    cc(3,0,101,0); // Incomplete selector never reaches playback.
    assert(s.loop.record(s.clock(),500000)); s.poll(MidiLooper::beat * 2);
    assert(s.loop.discarded_groups() == 1);
    s.per_poll = 1;
    s.position = MidiLooper::beat * 2 + MidiLooper::beat / 4;
    unsigned locked = 0;
    for (unsigned i = 0; i < 16; ++i) {
        s.poll(s.position);
        if (s.sink.parameter_locked(0)) { ++locked; assert(!s.sink.submit(0,{11,{0xb0,7,99}})); }
    }
    assert(locked == 6);
    assert(s.sink.sent[0].size() == 9);
    const unsigned controls[] = {1,33,99,98,6,38,101,100};
    for (unsigned i = 0; i < 8; ++i) assert(s.sink.sent[0][i + 1].bytes[1] == controls[i]);
    s.loop.stop(); s.loop.poll(s.clock(),true,3,s.sink);
    assert(!s.sink.parameter_locked(0) && !s.sink.loop_cleaning());
}
void loading_preserves_fractional_beats_and_rejects_system_events() {
    Session s; s.take(); s.loop.stop(); s.loop.poll(s.clock(),true,3,s.sink);
    LoopFile source, index; assert(source.reserve(512) && index.reserve(512));
    MidiFileRecorder recorder(source); assert(recorder.start_prepared({},index,480,500000,2));
    recorder.receive_tick(0,{9,{0x90,67,99}},0); recorder.poll(0);
    recorder.receive_tick(0,{8,{0x80,67,0}},240); recorder.poll(0);
    assert(recorder.request_finish_tick(720)); for (unsigned i = 0; i < 8; ++i) recorder.poll(0);
    assert(recorder.complete());
    LoopFile validation_index; assert(validation_index.reserve(512));
    MidiFilePlayer validation(source,validation_index);
    assert(validation.start({},0,true));
    for (unsigned i = 0; i < 64 && validation.status() == MidiFilePlayer::Status::indexing; ++i) validation.poll(0,0,s.sink);
    if (validation.status() != MidiFilePlayer::Status::playing || validation.duration() != MidiLooper::beat * 3 / 2) {
        std::fprintf(stderr,"musical SMF status=%u duration=%llu bytes=%u\n",unsigned(validation.status()),(unsigned long long)validation.duration(),unsigned(source.size()));
        for (unsigned i = 0; i < source.size(); ++i) { uint8_t b; assert(source.read(i,&b,1)); std::fprintf(stderr,"%02x ",unsigned(b)); }
        std::fprintf(stderr,"\n");
    }
    assert(validation.status() == MidiFilePlayer::Status::playing && validation.duration() == MidiLooper::beat * 3 / 2);
    validation.cancel();
    assert(s.loop.load_begin(source));
    for (unsigned i = 0; i < 64 && s.loop.state() == MidiLooper::State::loading; ++i) s.loop.poll({0,1,false},true,3,s.sink);
    if (s.loop.state() != MidiLooper::State::stopped || s.loop.length() != MidiLooper::beat * 3 / 2 || s.loop.events() != 2)
        std::fprintf(stderr,"import state=%u error=%u length=%llu events=%u player=%u recorder_failed=%u recorded=%u\n",unsigned(s.loop.state()),unsigned(s.loop.error()),(unsigned long long)s.loop.length(),s.loop.events(),unsigned(s.player.status()),unsigned(s.recorder.failed()),s.recorder.prepared_count());
    assert(s.loop.state() == MidiLooper::State::stopped && s.loop.length() == MidiLooper::beat * 3 / 2 && s.loop.events() == 2);
    source.reset(); assert(recorder.start({},0)); recorder.receive(0,{15,{0xf8,0,0}},0); assert(recorder.finish(500000));
    assert(s.loop.load_begin(source));
    for (unsigned i = 0; i < 64 && s.loop.state() == MidiLooper::State::loading; ++i) s.loop.poll({0,1,false},true,3,s.sink);
    assert(s.loop.error() == MidiLooper::Error::file && s.loop.state() == MidiLooper::State::stopped);
    assert(s.loop.length() == MidiLooper::beat * 3 / 2 && s.loop.events() == 2);
}
void transport_pause_continue_and_clock_loss_have_distinct_restart_behavior() {
    Session s; s.take();
    s.loop.poll({s.position,1,false},true,3,s.sink);
    assert(s.loop.state() == MidiLooper::State::stopped && !s.sink.loop_cleaning());
    s.poll(MidiLooper::beat * 2 + MidiLooper::beat / 2);
    assert(s.loop.state() == MidiLooper::State::launching);
    s.poll(MidiLooper::beat * 3); assert(s.loop.state() == MidiLooper::State::playing);
    s.loop.poll(s.clock(),false,3,s.sink);
    assert(s.loop.state() == MidiLooper::State::stopped && s.loop.error() == MidiLooper::Error::clock);
    s.poll(MidiLooper::beat * 4);
    assert(s.loop.state() == MidiLooper::State::stopped);
}
void a_missed_first_wrap_is_rejected_and_hold_sources_are_forwarded() {
    Session late; assert(late.loop.record(late.clock(),500000)); late.poll(MidiLooper::beat);
    late.note(60,true); assert(late.loop.record(late.clock(),500000)); late.poll(MidiLooper::beat * 2 + MidiLooper::beat / 10);
    assert(late.loop.error() == MidiLooper::Error::late && late.loop.state() == MidiLooper::State::empty && late.sink.sent[0].empty());
    Session s; assert(s.loop.record(s.clock(),500000)); s.poll(MidiLooper::beat);
    auto hold = [&](unsigned cable, unsigned value) { s.loop.receive(0,cable,{11,{0xb0,64,uint8_t(value)}},s.clock()); };
    hold(0,80); s.position += MidiLooper::beat / 8; hold(1,100);
    s.position += MidiLooper::beat / 8; hold(0,0);
    s.position += MidiLooper::beat / 8; hold(1,0);
    assert(s.loop.record(s.clock(),500000)); s.poll(MidiLooper::beat * 2);
    s.poll(MidiLooper::beat * 2 + MidiLooper::beat / 4); assert(s.sink.sent[0].size() == 3);
    assert(s.sink.sent[0][0].bytes[2] == 80 && s.sink.sent[0][1].bytes[2] == 100);
    assert(s.sink.sent[0][2].bytes[2] == 0);
    s.poll(MidiLooper::beat * 2 + MidiLooper::beat / 2); assert(s.sink.sent[0].size() == 4 && s.sink.sent[0][3].bytes[2] == 0);
}
void a_full_take_and_multiple_overdub_passes_preserve_events() {
    {
    Session full; assert(full.loop.record(full.clock(),500000)); full.poll(MidiLooper::beat);
    for (unsigned i = 0; i < 256; ++i) {
        full.position = MidiLooper::beat + i * MidiLooper::beat / 512;
        full.note(60,true); full.note(60,false);
    }
    assert(full.loop.record(full.clock(),500000)); full.poll(MidiLooper::beat * 2);
    assert(full.loop.error() == MidiLooper::Error::none && full.loop.events() == 512);
    for (unsigned i = 1; i <= 512; ++i) full.poll(MidiLooper::beat * 2 + i * MidiLooper::beat / 1024);
    assert(full.loop.state() == MidiLooper::State::playing && full.sink.sent[0].size() == 512);
    full.loop.stop(); full.loop.poll(full.clock(),true,3,full.sink);
    assert(full.loop.direction({0,1,false}) && full.loop.backward());
    assert(full.loop.state() == MidiLooper::State::stopped && full.loop.events() == 512 && !full.loop.undo_available());
    }

    Session s; s.take(); assert(s.loop.record(s.clock(),500000));
    s.poll(MidiLooper::beat * 2 + MidiLooper::beat / 2); s.poll(MidiLooper::beat * 3);
    s.note(64,true); // The first pass closes this held note at its boundary.
    s.poll(MidiLooper::beat * 3 + MidiLooper::beat / 2);
    s.poll(MidiLooper::beat * 4); s.note(67,true);
    s.poll(MidiLooper::beat * 4 + MidiLooper::beat / 2); s.note(67,false);
    assert(s.loop.record(s.clock(),500000)); s.poll(MidiLooper::beat * 5,16);
    s.poll(MidiLooper::beat * 5 + MidiLooper::beat / 2); s.poll(MidiLooper::beat * 6);
    assert(s.loop.events() == 6 && s.loop.undo_available());
    s.poll(MidiLooper::beat * 6 + MidiLooper::beat / 2);
    s.loop.poll({MidiLooper::beat * 7,2,true},true,3,s.sink,250000);
    assert(s.loop.state() == MidiLooper::State::playing && !s.loop.failed_outputs());
    s.loop.stop(); s.loop.poll({MidiLooper::beat * 7,2,true},true,3,s.sink);
    assert(!s.sink.loop_cleaning());
}
void parameter_selection_survives_complete_overdub_passes() {
    Session s; s.take(); assert(s.loop.record(s.clock(),500000));
    s.poll(MidiLooper::beat * 2 + MidiLooper::beat / 2); s.poll(MidiLooper::beat * 3);
    auto cc = [&](unsigned control, unsigned value) {
        s.loop.receive(0,0,{11,{0xb0,uint8_t(control),uint8_t(value)}},s.clock());
    };
    s.position += MidiLooper::beat / 4; cc(99,4); cc(98,5); cc(6,6);
    s.poll(MidiLooper::beat * 3 + MidiLooper::beat / 2);
    s.poll(MidiLooper::beat * 4);
    s.position += MidiLooper::beat / 4; cc(6,7);
    s.poll(MidiLooper::beat * 4 + MidiLooper::beat / 2);
    assert(s.loop.record(s.clock(),500000)); s.poll(MidiLooper::beat * 5,16);
    s.poll(MidiLooper::beat * 5 + MidiLooper::beat / 2); s.poll(MidiLooper::beat * 6);
    assert(s.loop.events() == 12 && s.loop.discarded_groups() == 0);
    unsigned values = 0;
    s.poll(MidiLooper::beat * 6 + MidiLooper::beat / 2);
    for (const auto &p : s.sink.sent[0]) if (p.bytes[0] == 0xb0 && p.bytes[1] == 6) {
        assert(p.bytes[2] == 6 || p.bytes[2] == 7); ++values;
    }
    assert(values == 2);
}
void direction_switches_at_boundaries_and_preserves_the_saved_phrase() {
    Session s; s.take();
    auto *file = s.loop.save_begin(); assert(file);
    std::vector<uint8_t> before(file->size()); assert(file->read(0,before.data(),unsigned(before.size())));
    s.loop.save_complete(true);
    unsigned memory = cntrl::memory_used;
    assert(s.loop.direction(s.clock()) && s.loop.direction_pending() && !s.loop.backward());
    assert(!s.loop.record(s.clock(),500000));
    s.poll(MidiLooper::beat * 2 + MidiLooper::beat / 2);
    s.poll(MidiLooper::beat * 3);
    assert(s.loop.backward() && !s.loop.direction_pending() && !s.loop.unsaved());
    assert(s.sink.sent[0].size() == 2);
    s.poll(MidiLooper::beat * 3 + MidiLooper::beat / 4);
    assert(s.loop.position(s.clock()) == MidiLooper::beat * 3 / 4);
    s.poll(MidiLooper::beat * 3 + MidiLooper::beat / 2);
    assert(s.sink.sent[0].size() == 3 && s.sink.sent[0].back().bytes[2] == 100);
    file = s.loop.save_begin(); assert(file);
    std::vector<uint8_t> after(file->size()); assert(file->read(0,after.data(),unsigned(after.size())));
    assert(before == after); s.loop.save_complete(true);
    assert(s.loop.direction(s.clock()) && s.loop.direction(s.clock()));
    assert(!s.loop.direction_pending());
    s.poll(MidiLooper::beat * 4);
    assert(s.loop.backward() && !s.sink.loop_cleaning());
    s.loop.stop(); s.loop.poll(s.clock(),true,3,s.sink);
    assert(s.loop.direction({0,1,false}) && !s.loop.backward());
    assert(cntrl::memory_used <= memory);
}
void backward_playback_preserves_the_saved_phrase() {
    Session s; constexpr uint64_t beat = MidiLooper::beat;
    assert(s.loop.record(s.clock(),500000)); s.poll(beat);
    s.position += beat / 8; s.note(60,true);
    s.position = beat + beat / 4; s.loop.receive(0,0,{11,{0xb0,64,127}},s.clock());
    s.position = beat + beat * 3 / 8; s.note(60,false);
    s.position = beat + beat / 2; s.note(64,true);
    s.position = beat + beat * 3 / 4; s.loop.receive(0,0,{11,{0xb0,64,0}},s.clock());
    assert(s.loop.record(s.clock(),500000)); s.poll(beat * 2);
    s.loop.stop(); s.loop.poll(s.clock(),true,3,s.sink);
    assert(s.loop.direction({beat * 2,1,false}));
    assert(s.loop.state() == MidiLooper::State::stopped && !s.loop.undo_available());
    assert(s.loop.length() == beat && s.loop.events() == 6 && s.loop.backward());
    auto *file = s.loop.save_begin(); assert(file);
    LoopFile index; assert(index.reserve(512)); MidiFilePlayer saved(*file,index);
    assert(saved.start({},0,true));
    for (unsigned i = 0; i < 16 && saved.status() == MidiFilePlayer::Status::indexing; ++i) saved.poll(0,0,s.sink);
    assert(saved.duration() == beat && saved.event_count() == 6);
    PhraseEvent first; assert(MidiPhrase::read_event(index,0,first));
    assert(first.time == beat / 8 && first.status == 0x90 && first.first == 60 && first.second == 100);
    saved.cancel(); s.loop.save_complete(true);
    assert(s.loop.play_stop(s.clock())); s.poll(beat * 3);
    assert(s.sink.sent[0].size() == 1 && s.sink.sent[0][0].bytes[1] == 64);
    s.poll(beat * 3 + beat / 4);
    assert(s.sink.sent[0].back().bytes[1] == 64 && s.sink.sent[0].back().bytes[2] == 127);
    s.poll(beat * 3 + beat / 2);
    s.poll(beat * 3 + beat * 5 / 8);
    assert(s.sink.sent[0].back().bytes[1] == 60 && s.sink.sent[0].back().bytes[2] == 100);
    s.poll(beat * 3 + beat * 3 / 4);
    s.poll(beat * 3 + beat * 7 / 8);
    assert(s.sink.sent[0].size() == 6 && !s.sink.loop_cleaning());
    s.loop.stop(); s.loop.poll(s.clock(),true,3,s.sink);
}
void backward_playback_preserves_fine_and_parameter_transaction_order() {
    Session s; constexpr uint64_t beat = MidiLooper::beat;
    assert(s.loop.record(s.clock(),500000)); s.poll(beat);
    auto cc = [&](unsigned control, unsigned value) { s.loop.receive(0,0,{11,{0xb0,uint8_t(control),uint8_t(value)}},s.clock()); };
    s.position += beat / 4; cc(99,4); cc(98,5); cc(6,6); cc(38,7);
    s.position += beat / 4; cc(1,65); cc(33,17);
    s.position += beat / 4; s.loop.receive(0,0,{12,{0xc0,12,0}},s.clock());
    assert(s.loop.record(s.clock(),500000)); s.poll(beat * 2);
    s.loop.stop(); s.loop.poll(s.clock(),true,3,s.sink);
    assert(s.loop.direction({0,1,false})); assert(s.loop.play_stop(s.clock())); s.poll(beat * 3);
    s.per_poll = 1;
    s.poll(beat * 3 + beat / 4,16); assert(s.sink.sent[0].size() == 1 && s.sink.sent[0][0].bytes[0] == 0xc0);
    s.poll(beat * 3 + beat / 2,16);
    s.poll(beat * 3 + beat * 3 / 4,16);
    const unsigned controls[] = {1,33,99,98,6,38,101,100};
    assert(s.sink.sent[0].size() == 9);
    for (unsigned i = 0; i < 8; ++i) assert(s.sink.sent[0][i + 1].bytes[1] == controls[i]);
    assert(!s.sink.parameter_locked(0));
}
void pedal_intervals_survive_backward_playback() {
    for (uint8_t control = 64; control <= 69; ++control) {
        Session s; constexpr uint64_t beat = MidiLooper::beat;
        assert(s.loop.record(s.clock(),500000)); s.poll(beat);
        s.poll(beat + beat / 4); s.loop.receive(0,0,{11,{0xb0,control,96}},s.clock());
        s.poll(beat + beat / 2); s.loop.receive(0,0,{11,{0xb0,control,0}},s.clock());
        assert(s.loop.record(s.clock(),500000)); s.poll(beat * 2);
        s.loop.stop(); s.loop.poll(s.clock(),true,3,s.sink);
        assert(s.loop.direction({0,1,false}));
        s.sink.sent[0].clear();
        assert(s.loop.play_stop(s.clock())); s.poll(beat * 3);
        s.poll(beat * 3 + beat / 2 - 1); assert(s.sink.sent[0].empty());
        s.poll(beat * 3 + beat / 2);
        assert(s.sink.sent[0].size() == 1 && s.sink.sent[0][0].bytes[1] == control && s.sink.sent[0][0].bytes[2] == 96);
        s.poll(beat * 3 + beat * 3 / 4);
        assert(s.sink.sent[0].size() == 2 && !s.sink.sent[0].back().bytes[2]);
        s.loop.stop(); s.loop.poll(s.clock(),true,3,s.sink);
        assert(!s.sink.loop_cleaning());
    }
}
void direction_switches_retire_blocked_outputs_and_stop_retains_direction() {
    Session s(512,3); s.take(); assert(s.loop.direction(s.clock()));
    s.sink.blocked = 2;
    s.poll(MidiLooper::beat * 2 + MidiLooper::beat / 2); s.poll(MidiLooper::beat * 3);
    assert(s.loop.backward() && s.loop.failed_outputs() == 2);
    unsigned sent = unsigned(s.sink.sent[1].size()); s.sink.blocked = 0;
    s.poll(MidiLooper::beat * 3 + MidiLooper::beat / 2);
    assert(s.sink.sent[1].size() == sent + 1 && s.sink.sent[1].back().bytes[0] == 0x80);
    assert(s.sink.sent[0].size() == 3 && !s.sink.loop_cleaning(2));
    s.loop.stop(); s.loop.poll(s.clock(),true,3,s.sink);
    assert(!s.sink.loop_cleaning());
    assert(s.loop.state() == MidiLooper::State::stopped && !s.loop.undo_available());
    assert(s.loop.backward());
    assert(s.loop.clear()); s.loop.poll({0,1,false},true,3,s.sink);
    assert(!s.loop.backward() && !s.loop.direction_pending() && !s.loop.owned());
}
void idle_configuration_and_failed_arm_preserve_available_memory() {
    Session s(32);
    const unsigned idle = cntrl::memory_used, budget = cntrl::memory_budget;
    cntrl::memory_budget = idle;
    assert(!s.loop.record(s.clock(),500000));
    assert(s.loop.configured() && s.loop.state() == MidiLooper::State::empty);
    assert(s.loop.error() == MidiLooper::Error::memory && cntrl::memory_used == idle);
    cntrl::memory_budget = budget;
    assert(s.loop.record(s.clock(),500000));
    s.loop.stop(); s.loop.poll(s.clock(),true,3,s.sink);
    for (unsigned i = 0; i < 256; ++i) s.loop.poll(s.clock(),true,3,s.sink);
    assert(cntrl::memory_used == idle);
}
void capture_growth_failure_preserves_the_committed_take() {
    Session s; s.take();
    assert(s.loop.record(s.clock(),500000));
    s.poll(MidiLooper::beat * 3);
    cntrl::memory_fail_after = 0;
    for (unsigned i = 0; i < 9; ++i) s.note(60 + i,true);
    assert(s.loop.state() == MidiLooper::State::playing && s.loop.events() == 2);
    assert(s.loop.error() == MidiLooper::Error::memory);
    cntrl::memory_fail_after = -1;
    s.poll(MidiLooper::beat * 3 + MidiLooper::beat / 2);
    s.loop.stop(); s.loop.poll(s.clock(),true,3,s.sink);
    assert(!s.sink.loop_cleaning());
}
void reverse_index_allocation_failure_keeps_the_stopped_take_playable() {
    Session s;
    s.take();
    s.loop.stop(); s.poll(s.position);
    const unsigned retained = cntrl::memory_used;
    cntrl::memory_fail_after = 1;
    assert(!s.loop.direction({0,1,false}));
    cntrl::memory_fail_after = -1;
    assert(!s.loop.backward() && !s.loop.direction_pending() && s.loop.error() == MidiLooper::Error::memory);
    assert(s.loop.state() == MidiLooper::State::stopped && s.loop.events() == 2);
    assert(cntrl::memory_used == retained);
    s.sink.sent[0].clear();
    assert(s.loop.play_stop(s.clock())); s.poll(MidiLooper::beat * 3);
    s.poll(MidiLooper::beat * 3 + MidiLooper::beat / 2);
    assert(s.sink.sent[0].size() == 2);
    assert(s.sink.sent[0][0].bytes[0] == 0x90 && s.sink.sent[0][0].bytes[1] == 60);
    assert(s.sink.sent[0][1].bytes[0] == 0x80 && s.sink.sent[0][1].bytes[1] == 60);
}
void event_and_decoder_growth_failures_report_memory_without_replacing_the_take() {
    for (bool decoder : {false,true}) {
        Session s; s.take();
        assert(s.loop.record(s.clock(),500000)); s.poll(MidiLooper::beat * 3);
        if (!decoder) for (unsigned i = 0; i < 16; ++i) { s.note(60,true); s.note(60,false); }
        cntrl::memory_fail_after = 0;
        if (decoder) s.loop.receive(0,0,{11,{0xb0,1,64}},s.clock());
        else s.note(60,true);
        cntrl::memory_fail_after = -1;
        assert(s.loop.state() == MidiLooper::State::playing && s.loop.events() == 2);
        assert(s.loop.error() == MidiLooper::Error::memory);
        s.loop.stop(); s.loop.poll(s.clock(),true,3,s.sink);
        assert(!s.sink.loop_cleaning());
    }
}
void compact_payload_uses_message_lengths_and_four_byte_times() {
    for (unsigned count : {24u,512u}) {
        MidiPhrase loop;
        for (unsigned i = 0; i < count; ++i) {
            Packet packet{uint8_t(i & 1 ? 8 : 9),{uint8_t(i & 1 ? 0x80 : 0x90),60,uint8_t(i & 1 ? 0 : 100)}};
            assert(loop.append(&packet,1,uint64_t(i) * 256));
        }
        assert(loop.payload_bytes() == count * 7 && loop.trim());
        assert(loop.storage_bytes() <= loop.payload_bytes() + 128);
    }
    MidiPhrase short_messages;
    const Packet program{12,{0xc0,7,0}}, pressure{13,{0xd0,51,0}};
    assert(short_messages.append(&program,1,0) && short_messages.append(&pressure,1,256));
    assert(short_messages.payload_bytes() == 12);
    PhraseEvent event;
    assert(short_messages.event(1,event) && event.time == 256 && event.status == 0xd0 && event.first == 51 && !event.second);
}
void compact_insertion_preserves_checkpoints_groups_and_terminal_reservations() {
    MidiPhrase loop;
    for (unsigned i = 0; i < 70; ++i) {
        Packet packet{9,{0x90,uint8_t(i),100}};
        assert(loop.append(&packet,1,(i + 1) * 1024));
    }
    const Packet pair[] = {{11,{0xb0,1,65}},{11,{0xb0,33,17}}};
    assert(loop.append(pair,2,16 * 1024 + 512));
    for (unsigned i = 0; i < 72; ++i) {
        PhraseEvent event; assert(loop.event(i,event));
        if (i == 16 || i == 17) assert(event.previous == 17 && event.next == 19 && event.first == (i == 16 ? 1 : 33));
        else assert(event.status == 0x90 && event.first == (i < 16 ? i : i - 2));
    }
    loop.length = 72 * 1024;
    assert(loop.prepare_reverse());
    for (unsigned row : {54u,55u}) {
        PhraseEvent event;
        assert(loop.reversed(row,event));
        assert(event.time == loop.length - (16 * 1024 + 512));
        assert(event.previous == 55 && event.next == 57 && event.first == (row == 54 ? 1 : 33));
    }
    MidiPhrase terminal;
    Packet on{9,{0x90,60,100}}, off{8,{0x80,60,0}};
    assert(terminal.append(&on,1,0,1));
    cntrl::memory_fail_after = 0;
    assert(terminal.append(&off,1,MidiPhrase::beat));
    cntrl::memory_fail_after = -1;
}
void exported_phrase_matches_ram_in_both_directions() {
    MidiPhrase loop;
    const Packet messages[] = {{9,{0x90,60,30}}, {9,{0x90,60,90}}, {8,{0x80,60,0}},
                               {11,{0xb1,64,127}}, {8,{0x80,60,0}}, {11,{0xb1,64,0}}};
    for (unsigned row = 0; row < 6; ++row)
        assert(loop.append(&messages[row],1,row * MidiPhrase::beat / 2));
    assert(loop.finish(4 * MidiPhrase::beat) && loop.prepare_reverse());
    CompactLoopSmf source;
    source.bind(loop);
    LoopFile index;
    assert(index.reserve(512));
    MidiFilePlayer player(source,index);
    PlayMidiFilePatch settings;
    settings.reverse = true;
    assert(player.start(settings,0,true,true));
    Session session;
    for (unsigned i = 0; i < 16 && player.status() == MidiFilePlayer::Status::indexing; ++i)
        player.poll(0,0,session.sink);
    assert(player.status() == MidiFilePlayer::Status::playing);
    assert(player.phrase().time_base() == PhraseTimeBase::beats);
    assert(player.phrase().duration() == loop.duration() && player.phrase().count() == loop.count());
    for (bool reverse : {false,true}) {
        for (unsigned row = 0; row < loop.count(); ++row) {
            PhraseEvent ram, file;
            const auto direction = reverse ? PhraseDirection::reverse : PhraseDirection::forward;
            assert(player.phrase().at(row,direction,file));
            if (reverse) assert(file.reverse_message() && loop.reversed(row,ram));
            else assert(loop.event(row,ram));
            assert(ram.time == file.time && ram.status == file.status && ram.first == file.first && ram.second == file.second);
        }
    }
}
void wide_records_keep_their_checkpoints_after_late_insertion() {
    MidiPhrase phrase;
    for (unsigned row = 0; row < 64; ++row) {
        const Packet pressure{13,{0xd0,uint8_t(row),0}};
        assert(phrase.append(&pressure,1,row * MidiPhrase::beat));
    }
    const Packet last{12,{0xc0,10,0}};
    assert(phrase.append(&last,1,300 * MidiPhrase::beat));
    const Packet pair[] = {{11,{0xb0,1,65}},{11,{0xb0,33,17}}};
    assert(phrase.append(pair,2,31 * MidiPhrase::beat + MidiPhrase::beat / 2));
    PhraseEvent event;
    assert(phrase.event(31,event) && event.time == 31 * MidiPhrase::beat && event.first == 31);
    assert(phrase.event(32,event) && event.first == 1 && event.previous == 33 && event.next == 35);
    assert(phrase.event(33,event) && event.first == 33 && event.previous == 33 && event.next == 35);
    assert(phrase.event(34,event) && event.time == 32 * MidiPhrase::beat && event.first == 32);
    assert(phrase.event(66,event) && event.time == 300 * MidiPhrase::beat && event.first == 10);
}
void repeated_attacks_keep_fifo_velocities_and_receive_individual_stop_releases() {
    Session s;
    assert(s.loop.record(s.clock(),500000)); s.poll(MidiLooper::beat);
    s.note(60,true);
    s.position += MidiLooper::beat / 8;
    s.loop.receive(0,0,{9,{0x90,60,70}},s.clock());
    assert(s.loop.record(s.clock(),500000)); s.poll(MidiLooper::beat * 2);
    s.poll(MidiLooper::beat * 2 + MidiLooper::beat / 4);
    assert(s.sink.sent[0].size() == 2);
    s.loop.stop(); s.loop.poll(s.clock(),true,3,s.sink);
    assert(s.sink.sent[0].size() == 4 && !s.sink.loop_cleaning());
    assert(s.sink.sent[0][2].bytes[0] == 0x80 && s.sink.sent[0][3].bytes[0] == 0x80);
    assert(s.loop.direction({0,1,false}));
    assert(s.loop.play_stop(s.clock())); s.poll(MidiLooper::beat * 3);
    assert(s.sink.sent[0].size() == 6);
    assert(s.sink.sent[0][4].bytes[2] == 70 && s.sink.sent[0][5].bytes[2] == 100);
}
void imported_fractional_terminal_time_uses_the_same_rounding_as_duration() {
    Session s;
    LoopFile source, index;
    assert(source.reserve(128) && index.reserve(128));
    MidiFileRecorder recorder(source);
    assert(recorder.start_prepared({},index,3,500000,2));
    recorder.receive_tick(0,{9,{0x90,60,100}},0); recorder.poll(0);
    recorder.receive_tick(0,{8,{0x80,60,0}},1); recorder.poll(0);
    assert(recorder.request_finish_tick(1));
    for (unsigned i = 0; i < 16; ++i) recorder.poll(0);
    assert(recorder.complete() && s.loop.load_begin(source));
    for (unsigned i = 0; i < 64 && s.loop.state() == MidiLooper::State::loading; ++i) s.loop.poll({0,1,false},true,3,s.sink);
    assert(s.loop.state() == MidiLooper::State::stopped && s.loop.events() == 2);
    const uint64_t expected = ((MidiLooper::beat / 3 + 128) >> 8) << 8;
    assert(s.loop.length() == expected);
    MidiFile *saved = s.loop.save_begin(); assert(saved && saved->size() < 64);
    std::vector<uint8_t> bytes(saved->size());
    assert(saved->read(0,bytes.data(),unsigned(bytes.size())));
    s.loop.save_complete(true);
    assert(s.loop.direction({0,1,false}));
    assert(s.loop.state() == MidiLooper::State::stopped && s.loop.error() == MidiLooper::Error::none);
}
void clear_retains_ownership_until_continuous_control_resets_are_delivered() {
    Session s;
    const uint8_t settings[] = {'C','L','R','S',1,0,0};
    s.sink.configure_loop_controls(settings);
    assert(s.loop.record(s.clock(),500000)); s.poll(MidiLooper::beat);
    s.loop.receive(0,0,{14,{0xe0,0,96}},s.clock());
    s.loop.receive(0,0,{13,{0xd0,70,0}},s.clock());
    assert(s.loop.record(s.clock(),500000)); s.poll(MidiLooper::beat * 2);
    assert(s.sink.sent[0].size() == 2 && s.loop.clear());
    s.loop.poll({0,1,false},true,3,s.sink);
    assert(s.loop.owned() && s.sink.loop_control_reset_pending());
    assert(!s.loop.configure({},s.sink));
    for (unsigned i = 0; i < 8; ++i) s.loop.poll({0,1,false},true,3,s.sink);
    assert(!s.loop.owned() && !s.sink.loop_control_reset_pending());
    assert(s.sink.sent[0].size() == 4);
    assert(s.sink.sent[0][2].bytes[0] == 0xe0 && s.sink.sent[0][2].bytes[1] == 0 && s.sink.sent[0][2].bytes[2] == 64);
    assert(s.sink.sent[0][3].bytes[0] == 0xd0 && s.sink.sent[0][3].bytes[1] == 0);
    assert(s.loop.configure({},s.sink));
}
void importing_a_short_file_does_not_reserve_the_configured_maximum() {
    Session s(65535);
    LoopFile source, index;
    MidiFileRecorder recorder(source);
    assert(recorder.start_prepared({},index,3840,500000,2));
    recorder.receive_tick(0,{9,{0x90,60,100}},0); recorder.poll(0);
    recorder.receive_tick(0,{8,{0x80,60,0}},1920); recorder.poll(0);
    assert(recorder.request_finish_tick(3840));
    for (unsigned i = 0; i < 16; ++i) recorder.poll(0);
    assert(recorder.complete());
    const unsigned budget = cntrl::memory_budget, initial = cntrl::memory_used;
    cntrl::memory_budget = initial + 8192; cntrl::memory_peak = initial;
    assert(s.loop.load_begin(source));
    for (unsigned i = 0; i < 64 && s.loop.state() == MidiLooper::State::loading; ++i) s.loop.poll({0,1,false},true,3,s.sink);
    assert(s.loop.state() == MidiLooper::State::stopped && s.loop.events() == 2);
    const unsigned imported = cntrl::memory_used;
    s.loop.poll({0,1,false},true,3,s.sink);
    assert(cntrl::memory_used + 512 <= imported);
    assert(cntrl::memory_peak <= initial + 8192);
    cntrl::memory_budget = budget;
}
int main() {
    cntrl::memory_budget = 524288;
    a_loop_transposes_and_remaps_releases_with_its_attacks();
    compact_payload_uses_message_lengths_and_four_byte_times();
    compact_insertion_preserves_checkpoints_groups_and_terminal_reservations();
    exported_phrase_matches_ram_in_both_directions();
    wide_records_keep_their_checkpoints_after_late_insertion();
    repeated_attacks_keep_fifo_velocities_and_receive_individual_stop_releases();
    imported_fractional_terminal_time_uses_the_same_rounding_as_duration();
    clear_retains_ownership_until_continuous_control_resets_are_delivered();
    importing_a_short_file_does_not_reserve_the_configured_maximum();
    pedal_intervals_survive_backward_playback();
    status_preserves_long_duration_and_following_fields();
    idle_configuration_and_failed_arm_preserve_available_memory();
    capture_growth_failure_preserves_the_committed_take();
    reverse_index_allocation_failure_keeps_the_stopped_take_playable();
    event_and_decoder_growth_failures_report_memory_without_replacing_the_take();
    first_wrap_and_thousands_of_irregular_cycles_keep_absolute_phase();
    a_silent_take_has_a_positive_length_and_can_be_stopped();
    overdub_is_published_at_a_boundary_and_undo_has_one_level();
    stopping_an_unowned_session_does_not_cancel_an_ordinary_recording();
    stopped_loop_retains_its_take_during_file_recording();
    a_blocked_destination_retires_without_stalling_a_healthy_destination();
    capacity_failure_discards_only_the_candidate();
    fine_controls_and_parameters_are_complete_atomic_transactions();
    loading_preserves_fractional_beats_and_rejects_system_events();
    transport_pause_continue_and_clock_loss_have_distinct_restart_behavior();
    a_missed_first_wrap_is_rejected_and_hold_sources_are_forwarded();
    a_full_take_and_multiple_overdub_passes_preserve_events();
    parameter_selection_survives_complete_overdub_passes();
    direction_switches_at_boundaries_and_preserves_the_saved_phrase();
    backward_playback_preserves_the_saved_phrase();
    backward_playback_preserves_fine_and_parameter_transaction_order();
    direction_switches_retire_blocked_outputs_and_stop_retains_direction();
    assert(cntrl::memory_used == 0);
}
