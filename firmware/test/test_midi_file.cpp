#include <cntrl/midi_file.h>
#include <cassert>
#include <vector>

using Bytes = std::vector<uint8_t>;
struct File : cntrl::midi::MidiFile {
    Bytes data;
    bool writable = true;
    unsigned writes = 0, syncs = 0, reads = 0;
    uint32_t size() const override { return unsigned(data.size()); }
    bool read(uint32_t offset, uint8_t *out, unsigned length) override {
        ++reads;
        if (offset > data.size() || length > data.size() - offset) return false;
        std::memcpy(out, data.data() + offset, length); return true;
    }
    bool write(uint32_t offset, const uint8_t *in, unsigned length) override {
        ++writes;
        if (!writable) return false;
        if (offset + length > data.size()) data.resize(offset + length);
        std::memcpy(data.data() + offset, in, length); return true;
    }
    bool sync() override { ++syncs; return writable; }
};
struct Sink : cntrl::midi::Sink {
    Bytes sent[9];
    bool blocked[9] = {};
    bool write_packet(unsigned route, const cntrl::midi::Packet &p) override {
        if (blocked[route]) return false;
        sent[route].insert(sent[route].end(), p.bytes, p.bytes + p.size()); return true;
    }
};
void append32(Bytes &bytes, unsigned n) { for (int i = 3; i >= 0; --i) bytes.push_back(uint8_t(n >> (8 * i))); }
File smf(std::initializer_list<Bytes> tracks, unsigned division = 480) {
    File file;
    file.data = {'M','T','h','d',0,0,0,6,0,uint8_t(tracks.size() > 1),0,uint8_t(tracks.size()),uint8_t(division >> 8),uint8_t(division)};
    for (const auto &track : tracks) {
        file.data.insert(file.data.end(), {'M','T','r','k'}); append32(file.data, unsigned(track.size()));
        file.data.insert(file.data.end(), track.begin(), track.end());
    }
    return file;
}
void prepare(cntrl::midi::MidiFilePlayer &player, Sink &sink, const cntrl::midi::PlayMidiFilePatch &settings = {}) {
    assert(player.start(settings));
    for (unsigned i = 0; player.status() == cntrl::midi::MidiFilePlayer::Status::indexing && i < 1000; ++i) player.poll(0, 0x17f, sink);
    assert(player.status() == cntrl::midi::MidiFilePlayer::Status::playing);
}
void pump(cntrl::midi::MidiFilePlayer &player, Sink &sink, uint32_t now) { for (unsigned i = 0; i < 20; ++i) player.poll(now, 0x17f, sink); }

void test_tempo_changes_multitrack_and_speed() {
    auto source = smf({{0,0xff,0x51,3,7,0xa1,0x20, 0x83,0x60,0xff,0x51,3,15,0x42,0x40, 0x83,0x60,0xff,0x2f,0},
                       {0,0x90,60,100, 0x83,0x60,0x80,60,0, 0x83,0x60,0xc0,12, 0,0xff,0x2f,0}});
    File index; Sink sink; cntrl::midi::MidiFilePlayer player(source,index);
    cntrl::midi::PlayMidiFilePatch settings; settings.speed = 2; settings.outputs = 3;
    prepare(player,sink,settings); pump(player,sink,0);
    assert((sink.sent[0] == Bytes{0x90,60,100}));
    pump(player,sink,249999); assert(sink.sent[0].size() == 3);
    pump(player,sink,250000); assert(sink.sent[0].size() == 6);
    pump(player,sink,749999); assert(sink.sent[0].size() == 6);
    pump(player,sink,750000);
    assert((sink.sent[0] == Bytes{0x90,60,100,0x80,60,0,0xc0,12}));
    assert(sink.sent[0] == sink.sent[1]);
    assert(player.status() == cntrl::midi::MidiFilePlayer::Status::complete);
}
void test_reverse_preserves_velocity_and_transposes() {
    auto source = smf({{0,0x90,60,103, 0x83,0x60,0x90,60,0, 0,0xff,0x2f,0}});
    File index; Sink sink; cntrl::midi::MidiFilePlayer player(source,index);
    cntrl::midi::PlayMidiFilePatch settings; settings.reverse = true; settings.transpose = 12;
    settings.output_channel = 5;
    prepare(player,sink,settings); pump(player,sink,0);
    assert((sink.sent[0] == Bytes{0x94,72,103}));
    pump(player,sink,500000);
    assert((sink.sent[0] == Bytes{0x94,72,103,0x84,72,0}));
}
void test_reverse_pairs_first_release_with_oldest_matching_attack() {
    auto source = smf({{0,0x90,60,30, 96,0x90,60,90, 96,0x80,60,0,
                       96,0x80,60,0, 0,0xff,0x2f,0}});
    File index; Sink sink; cntrl::midi::MidiFilePlayer player(source,index);
    cntrl::midi::PlayMidiFilePatch settings; settings.reverse = true;
    prepare(player,sink,settings);
    pump(player,sink,0);
    assert((sink.sent[0] == Bytes{0x90,60,90}));
    pump(player,sink,100000);
    assert((sink.sent[0] == Bytes{0x90,60,90,0x90,60,30}));
}
void test_fractional_speed_keeps_microsecond_precision_after_an_hour() {
    cntrl::memory_budget = 65536;
    // 3,600,000 ticks at 1 ms, followed by one tick at 1 us.
    auto source = smf({{0,0xff,0x51,3,15,0x42,0x40,
                       0x81,0xdb,0xdd,0,0xff,0x51,3,0,3,0xe8,
                       1,0xc0,12,0,0xff,0x2f,0}},1000);
    File index; Sink sink; cntrl::midi::MidiFilePlayer player(source,index);
    cntrl::midi::PlayMidiFilePatch settings; settings.speed = 1.5;
    prepare(player,sink,settings);
    uint32_t start = 0xffff0000;
    pump(player,sink,start);
    pump(player,sink,start + 2400000000u); assert(sink.sent[0].empty());
    pump(player,sink,start + 2400000001u);
    assert((sink.sent[0] == Bytes{0xc0,12}));
    assert(player.status() == cntrl::midi::MidiFilePlayer::Status::complete);
}
void test_loop_delays_rollover_and_independent_outputs() {
    auto source = smf({{0,0xc0,12, 0,0xff,0x2f,0}});
    File index; Sink sink; cntrl::midi::MidiFilePlayer player(source,index);
    cntrl::midi::PlayMidiFilePatch settings; settings.pre_delay = 1; settings.post_delay = 2; settings.loops = 2; settings.outputs = 3;
    prepare(player,sink,settings); uint32_t start = 0xffff0000;
    pump(player,sink,start); assert(sink.sent[0].empty());
    sink.blocked[1] = true;
    pump(player,sink,start + 1000000); assert(sink.sent[0].size() == 2 && sink.sent[1].empty());
    pump(player,sink,start + 1500000); assert(sink.sent[0].size() == 2);
    sink.blocked[1] = false; pump(player,sink,start + 2000000); assert(sink.sent[0] == sink.sent[1]);
    pump(player,sink,start + 4000000); pump(player,sink,start + 5000000); assert(sink.sent[0].size() == 4);
    pump(player,sink,start + 7000000); assert(player.status() == cntrl::midi::MidiFilePlayer::Status::complete);
    settings.pre_delay = settings.post_delay = settings.loops = 0;
    prepare(player,sink,settings); pump(player,sink,0); assert(player.active()); player.cancel();
}
void test_recording_filters_and_playback_round_trip() {
    File recorded; cntrl::midi::MidiFileRecorder recorder(recorded);
    assert(recorder.start({2,1},0xffffff00));
    recorder.receive(1,{9,{0x91,60,100}},0xffffff00);
    recorder.receive(0,{9,{0x90,60,100}},0xffffff00);
    recorder.receive(0,{9,{0x91,60,109}},0xffffff00);
    recorder.poll(0xffffff00);
    recorder.receive(0,{8,{0x81,60,0}},uint32_t(0xffffff00 + 500000u));
    assert(recorder.finish(uint32_t(0xffffff00 + 500000u)));
    File index; Sink sink; cntrl::midi::MidiFilePlayer player(recorded,index);
    prepare(player,sink); pump(player,sink,0); pump(player,sink,500000);
    assert((sink.sent[0] == Bytes{0x91,60,109,0x81,60,0}));
}
void test_cancel_releases_notes_and_bad_files_fail() {
    auto source = smf({{0,0x90,60,100, 0x83,0x60,0x80,60,0, 0,0xff,0x2f,0}});
    File index; Sink sink; cntrl::midi::MidiFilePlayer player(source,index);
    prepare(player,sink); pump(player,sink,0); player.cancel(); pump(player,sink,0);
    assert((sink.sent[0] == Bytes{0x90,60,100,0x80,60,0}));
    source.data.pop_back(); assert(!player.start({}));
    File failed; failed.writable = false; cntrl::midi::MidiFileRecorder recorder(failed);
    assert(!recorder.start({},0) && recorder.failed());
}
void test_recorded_sysex_plays_in_both_directions() {
    File source; cntrl::midi::MidiFileRecorder recorder(source);
    assert(recorder.start({1,1},0));
    recorder.receive(0,{4,{0xf0,1,2}},0);
    recorder.receive(0,{4,{3,4,5}},50000);
    recorder.receive(0,{6,{6,0xf7,0}},100000);
    assert(recorder.finish(100000));
    for (bool reverse : {false,true}) {
        File index; Sink sink; cntrl::midi::MidiFilePlayer player(source,index);
        cntrl::midi::PlayMidiFilePatch settings; settings.reverse = reverse;
        prepare(player,sink,settings); pump(player,sink,0); pump(player,sink,50000); pump(player,sink,100000);
        assert((sink.sent[0] == Bytes{0xf0,1,2,3,4,5,6,0xf7}));
    }
}

void test_reverse_releases_a_note_held_at_recording_stop() {
    File source; cntrl::midi::MidiFileRecorder recorder(source);
    assert(recorder.start({},0)); recorder.receive(0,{9,{0x90,60,117}},0);
    assert(recorder.finish(500000));
    File index; Sink sink; cntrl::midi::MidiFilePlayer player(source,index);
    cntrl::midi::PlayMidiFilePatch settings; settings.reverse = true;
    prepare(player,sink,settings); pump(player,sink,0);
    assert((sink.sent[0] == Bytes{0x90,60,117}));
    pump(player,sink,500000);
    assert((sink.sent[0] == Bytes{0x90,60,117,0x80,60,0}));
}

void test_playback_releases_held_sustain() {
    auto source = smf({{0,0xb0,64,127, 0,0x90,60,100, 0x83,0x60,0x80,60,0, 0,0xff,0x2f,0}});
    File index; Sink sink; cntrl::midi::MidiFilePlayer player(source,index);
    prepare(player,sink); pump(player,sink,0); pump(player,sink,500000);
    assert((sink.sent[0] == Bytes{0xb0,64,127,0x90,60,100,0x80,60,0,0xb0,64,0}));
}

void test_reverse_pedal_pairs_preserve_their_intervals() {
    for (uint8_t cc = 64; cc <= 69; ++cc) {
        auto source = smf({{0,0xb3,cc,0, 120,0xb3,cc,96, 120,0xb3,cc,0, 120,0xff,0x2f,0}});
        File index; Sink sink; cntrl::midi::MidiFilePlayer player(source,index);
        cntrl::midi::PlayMidiFilePatch settings; settings.reverse = true;
        prepare(player,sink,settings); pump(player,sink,0);
        assert(sink.sent[0].empty());
        pump(player,sink,124999); assert(sink.sent[0].empty());
        pump(player,sink,125000); assert((sink.sent[0] == Bytes{0xb3,cc,96}));
        pump(player,sink,249999); assert(sink.sent[0].size() == 3);
        pump(player,sink,250000); assert((sink.sent[0] == Bytes{0xb3,cc,96,0xb3,cc,0}));
        pump(player,sink,375000);
        assert((sink.sent[0] == Bytes{0xb3,cc,96,0xb3,cc,0,0xb3,cc,0}));
        assert(player.status() == cntrl::midi::MidiFilePlayer::Status::complete);
    }
}

void test_reverse_pedals_restore_previous_values_per_channel_across_tracks() {
    auto source = smf({{0,0xb0,64,80, 120,0xb0,64,110, 120,0xb0,64,0, 0,0xff,0x2f,0},
                       {0,0xb1,64,90, 120,0xb1,64,0, 120,0xb0,1,45, 0,0xff,0x2f,0}});
    File index; Sink sink; cntrl::midi::MidiFilePlayer player(source,index);
    cntrl::midi::PlayMidiFilePatch settings; settings.reverse = true;
    prepare(player,sink,settings); pump(player,sink,0);
    assert((sink.sent[0] == Bytes{0xb0,1,45,0xb0,64,110}));
    pump(player,sink,125000);
    assert((sink.sent[0] == Bytes{0xb0,1,45,0xb0,64,110,0xb1,64,90,0xb0,64,80}));
    pump(player,sink,250000);
    assert((sink.sent[0] == Bytes{0xb0,1,45,0xb0,64,110,0xb1,64,90,0xb0,64,80,0xb1,64,0,0xb0,64,0}));
}

void test_reverse_pedals_held_at_file_end_and_cancellation() {
    for (uint8_t cc = 64; cc <= 69; ++cc) {
        auto source = smf({{0,0xb0,cc,100, 120,0xff,0x2f,0}});
        File index; Sink sink; cntrl::midi::MidiFilePlayer player(source,index);
        cntrl::midi::PlayMidiFilePatch settings; settings.reverse = true; settings.loops = 2;
        prepare(player,sink,settings); pump(player,sink,0);
        assert((sink.sent[0] == Bytes{0xb0,cc,100}));
        pump(player,sink,125000);
        assert((sink.sent[0] == Bytes{0xb0,cc,100,0xb0,cc,0,0xb0,cc,100}));
        player.cancel(); pump(player,sink,125000);
        assert((sink.sent[0] == Bytes{0xb0,cc,100,0xb0,cc,0,0xb0,cc,100,0xb0,cc,0}));
        prepare(player,sink,settings); pump(player,sink,0); pump(player,sink,125000); pump(player,sink,250000);
        assert(player.status() == cntrl::midi::MidiFilePlayer::Status::complete);
        assert(!player.cleaning());
    }
}

void test_forward_pedal_values_are_unchanged_and_cancelled() {
    for (uint8_t cc = 64; cc <= 69; ++cc) {
        auto source = smf({{0,0xb0,cc,100, 120,0xb0,cc,0, 0,0xff,0x2f,0}});
        File index; Sink sink; cntrl::midi::MidiFilePlayer player(source,index);
        prepare(player,sink); pump(player,sink,0); pump(player,sink,125000);
        assert((sink.sent[0] == Bytes{0xb0,cc,100,0xb0,cc,0}));
        prepare(player,sink); pump(player,sink,0); player.cancel(); pump(player,sink,0);
        assert((sink.sent[0] == Bytes{0xb0,cc,100,0xb0,cc,0,0xb0,cc,100,0xb0,cc,0}));
    }
}

void test_recorded_system_messages_and_clock_are_preserved() {
    File source; cntrl::midi::MidiFileRecorder recorder(source);
    assert(recorder.start({},0));
    recorder.receive(0,{15,{0xfa,0,0}},0);
    recorder.receive(0,{15,{0xf8,0,0}},20000);
    recorder.receive(0,{2,{0xf3,0x12,0}},30000);
    recorder.receive(0,{3,{0xf2,1,2}},40000);
    recorder.receive(0,{5,{0xf6,0,0}},50000);
    recorder.receive(0,{15,{0xff,0,0}},60000);
    recorder.receive(0,{15,{0xfc,0,0}},70000);
    assert(recorder.finish(70000));
    File index; Sink sink; cntrl::midi::MidiFilePlayer player(source,index);
    prepare(player,sink); assert(player.clock_outputs() == 1);
    pump(player,sink,0); for (unsigned t = 10000; t <= 70000; t += 10000) pump(player,sink,t);
    assert((sink.sent[0] == Bytes{0xfa,0xf8,0xf3,0x12,0xf2,1,2,0xf6,0xff,0xfc}));
}

void test_reverse_playback_skips_unsupported_system_common_escape() {
    auto source = smf({{0,0xf7,2,0xf1,0x12, 0,0xc0,12, 0,0xff,0x2f,0}});
    File index; Sink sink; cntrl::midi::MidiFilePlayer player(source,index);
    cntrl::midi::PlayMidiFilePatch settings; settings.reverse = true;
    prepare(player,sink,settings);
    pump(player,sink,0);
    assert((sink.sent[0] == Bytes{0xc0,12}));
    assert(player.status() == cntrl::midi::MidiFilePlayer::Status::complete);
}

void test_recording_serializes_independent_input_sysex_streams() {
    File source; cntrl::midi::MidiFileRecorder recorder(source);
    assert(recorder.start({},0));
    recorder.receive(0,{4,{0xf0,1,2}},0);
    recorder.receive(1,{9,{0x90,72,90}},1000);
    recorder.receive(1,{4,{0xf0,3,4}},2000);
    recorder.receive(0,{5,{0xf7,0,0}},3000);
    recorder.receive(1,{5,{0xf7,0,0}},4000);
    assert(recorder.finish(5000));
    File index; Sink sink; cntrl::midi::MidiFilePlayer player(source,index);
    prepare(player,sink); for (unsigned t = 0; t <= 5000; t += 1000) pump(player,sink,t);
    assert((sink.sent[0] == Bytes{0xf0,1,2,0xf7,0x90,72,90,0xf0,3,4,0xf7,0x80,72,0}));
    // Stopping during a message closes it before deferred input is drained.
    File partial; cntrl::midi::MidiFileRecorder incomplete(partial);
    assert(incomplete.start({},0));
    incomplete.receive(0,{4,{0xf0,1,2}},0); incomplete.receive(1,{12,{0xc0,12,0}},1000);
    assert(incomplete.finish(2000));
    File partial_index; Sink partial_sink; cntrl::midi::MidiFilePlayer partial_player(partial,partial_index);
    prepare(partial_player,partial_sink); pump(partial_player,partial_sink,0); pump(partial_player,partial_sink,2000);
    assert((partial_sink.sent[0] == Bytes{0xf0,1,2,0xf7,0xc0,12}));
}

void test_a_new_invocation_keeps_the_previous_delivery_result() {
    auto source = smf({{0,0xc0,12,0,0xff,0x2f,0}});
    File index; Sink sink; cntrl::midi::MidiFilePlayer player(source,index);
    assert(player.start({},5));
    for (unsigned i = 0; i < 50; ++i) player.poll(0,1,sink);
    assert(player.delivery(5) == cntrl::midi::Bridge::Delivery::complete);
    assert(player.start({},0,true));
    assert(player.delivery(5) == cntrl::midi::Bridge::Delivery::complete);
    player.cancel();
    assert(player.start({},0));
    assert(player.delivery(5) == cntrl::midi::Bridge::Delivery::complete);
    assert(player.delivery(0) == cntrl::midi::Bridge::Delivery::pending);
    player.cancel(); assert(player.start({},1));
    assert(player.delivery(0) == cntrl::midi::Bridge::Delivery::cancelled);
    assert(player.delivery(5) == cntrl::midi::Bridge::Delivery::complete);
}

void test_recording_close_is_bounded_and_freezes_its_end_time() {
    File source; cntrl::midi::MidiFileRecorder recorder(source);
    assert(recorder.start({}, 0));
    for (unsigned i = 0; i < 40; ++i) recorder.receive(0, {12,{0xc0,uint8_t(i),0}}, i * 1000);
    unsigned initial = source.writes;
    assert(recorder.request_finish(50000));
    assert(recorder.request_finish(100000));
    assert(source.writes == initial && source.syncs == 0 && recorder.finishing());
    recorder.receive(0, {12,{0xc0,99,0}}, 100000);
    unsigned polls = 0;
    while (recorder.active() && polls++ < 16) {
        unsigned before = source.writes;
        recorder.poll(200000);
        assert(source.writes - before <= 16);
    }
    assert(recorder.complete() && !recorder.failed() && !recorder.finishing());
    assert(source.syncs == 1 && polls <= 8);
    assert((Bytes(source.data.end() - 4, source.data.end()) == Bytes{11,0xff,0x2f,0}));
    File index; Sink sink; cntrl::midi::MidiFilePlayer player(source,index);
    prepare(player,sink); pump(player,sink,0);
    for (unsigned i = 0; i < 60; ++i) pump(player,sink,50000);
    assert(sink.sent[0].size() == 80 && sink.sent[0].back() == 39);
    assert(player.status() == cntrl::midi::MidiFilePlayer::Status::complete);
}

void test_loop_cleanup_balances_its_attacks_without_suppressing_live_messages() {
    Sink sink;
    cntrl::memory_budget = 65536;
    assert(sink.reserve_loop_ownership(128));
    cntrl::midi::Packet on{9,{0x90,60,100},1}, off{8,{0x80,60,0},1};
    assert(sink.submit(0,on));
    assert(sink.submit_loop(0,on));
    assert(sink.sent[0].size() == 6);
    sink.release_loop(1);
    assert(!sink.loop_cleaning() && sink.sent[0].size() == 9);
    assert(sink.source_cleaning(1));
    assert(sink.submit(0,off) && sink.sent[0].size() == 12);
    assert(sink.submit(0,on) && sink.submit(0,on));
    assert(sink.submit_loop(0,on));
    assert(sink.submit_loop(0,on));
    assert(sink.submit(0,off) && sink.submit(0,off));
    unsigned before = unsigned(sink.sent[0].size());
    sink.blocked[0] = true; sink.release_loop(1);
    assert(sink.loop_cleaning() && sink.sent[0].size() == before);
    sink.blocked[0] = false; sink.release_loop(1);
    assert(sink.loop_cleaning() && sink.sent[0].size() == before + 3);
    sink.release_loop(1);
    assert(!sink.loop_cleaning() && sink.sent[0].size() == before + 6);
    assert(sink.submit_loop(0,on));
    assert(sink.submit(0,{11,{0xb0,122,0}}));
    assert(sink.loop_cleaning()); // Local Control does not release notes.
    sink.release_loop(1);
    assert(!sink.loop_cleaning());
}

void test_source_counts_ignore_orphan_releases_and_pedals_are_switches() {
    cntrl::memory_budget = 65536;
    Sink sink;
    const cntrl::midi::Packet on{9,{0x90,60,100},7};
    assert(sink.submit(0,on) && sink.submit(0,on));
    assert(sink.submit(0,{8,{0x80,60,0},8}));
    assert(!sink.source_cleaning(8) && sink.source_cleaning(7));
    unsigned outstanding = 0;
    sink.each_note([&](unsigned,unsigned,unsigned,unsigned count,unsigned) { outstanding += count; });
    assert(outstanding == 2 && sink.sent[0].size() == 9);
    assert(sink.submit(0,{9,{0x90,60,0},7}));
    sink.blocked[0] = true;
    assert(!sink.release_source(7,1) && sink.source_cleaning(7));
    sink.blocked[0] = false;
    assert(sink.release_source(7,1) && !sink.source_cleaning(7));
    assert(sink.submit(0,{11,{0xb0,64,127},7}));
    assert(sink.submit(0,{11,{0xb0,64,100},7}));
    assert(sink.submit(0,{11,{0xb0,64,127},8}));
    const unsigned before = unsigned(sink.sent[0].size());
    assert(sink.release_source(7,1) && !sink.source_cleaning(7));
    assert(sink.sent[0].size() == before + 3 && sink.source_cleaning(8));
    assert(sink.submit(0,{11,{0xb0,121,0}}));
    assert(!sink.source_cleaning(8));
}

void test_large_phrase_indexes_and_plays_with_bounded_checked_memory() {
    constexpr unsigned pairs = 8192;
    Bytes track;
    for (unsigned i = 0; i < pairs; ++i)
        track.insert(track.end(),{0,0x90,60,90,1,0x80,60,0});
    track.insert(track.end(),{0,0xff,0x2f,0});
    auto source = smf({track});
    File index; Sink sink; cntrl::midi::MidiFilePlayer player(source,index);
    const unsigned original_budget = cntrl::memory_budget;
    assert(cntrl::memory_used == 0);
    cntrl::memory_budget = 4096;
    cntrl::memory_peak = 0;
    cntrl::midi::PlayMidiFilePatch settings;
    assert(player.start(settings));
    for (unsigned i = 0; i <= pairs && player.status() == cntrl::midi::MidiFilePlayer::Status::indexing; ++i) {
        const unsigned before = index.writes;
        player.poll(0,1,sink);
        assert(index.writes - before <= 32);
    }
    assert(player.status() == cntrl::midi::MidiFilePlayer::Status::playing);
    assert(player.phrase().count() == pairs * 2);
    player.poll(0,1,sink);
    for (unsigned i = 0; i <= pairs * 4 && player.active(); ++i) player.poll(10000000,1,sink);
    assert(player.status() == cntrl::midi::MidiFilePlayer::Status::complete);
    assert(sink.sent[0].size() == pairs * 6 && cntrl::memory_peak <= 4096);
    cntrl::memory_budget = original_budget;
}
int main() {
    test_source_counts_ignore_orphan_releases_and_pedals_are_switches();
    test_fractional_speed_keeps_microsecond_precision_after_an_hour();
    test_loop_cleanup_balances_its_attacks_without_suppressing_live_messages();
    test_recording_close_is_bounded_and_freezes_its_end_time();
    test_reverse_pedal_pairs_preserve_their_intervals();
    test_reverse_pedals_restore_previous_values_per_channel_across_tracks();
    test_reverse_pedals_held_at_file_end_and_cancellation();
    test_forward_pedal_values_are_unchanged_and_cancelled();
    test_a_new_invocation_keeps_the_previous_delivery_result();
    test_recording_serializes_independent_input_sysex_streams();
    test_recorded_system_messages_and_clock_are_preserved();
    test_reverse_playback_skips_unsupported_system_common_escape();
    test_playback_releases_held_sustain();
    test_reverse_releases_a_note_held_at_recording_stop();
    test_recorded_sysex_plays_in_both_directions();
    test_tempo_changes_multitrack_and_speed();
    test_reverse_preserves_velocity_and_transposes();
    test_reverse_pairs_first_release_with_oldest_matching_attack();
    test_large_phrase_indexes_and_plays_with_bounded_checked_memory();
    test_loop_delays_rollover_and_independent_outputs();
    test_recording_filters_and_playback_round_trip();
    test_cancel_releases_notes_and_bad_files_fail();
}
