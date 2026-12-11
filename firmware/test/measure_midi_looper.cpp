// Standalone checked-allocation and service timing measurement for the host.
#include <cntrl/midi_looper.h>
#include <cassert>
#include <chrono>
#include <cstdio>

namespace {
using namespace cntrl::midi;
using Clock = std::chrono::steady_clock;
long long elapsed_ns(Clock::time_point start) {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() - start).count();
}
struct Output : Sink {
    unsigned capture_contexts(unsigned inputs, unsigned channels) const override {
        return Sink::capture_contexts(inputs & 1, channels) / 16;
    }
    bool write_packet(unsigned, const Packet &) override { return true; }
};

void measure(unsigned count, unsigned outputs, bool controllers, bool together = false) {
    assert(cntrl::memory_used == 0);
    {
        LoopFile source, index;
        MidiFilePlayer player(source,index);
        MidiFileRecorder recorder(source);
        MidiLooper loop(player,recorder);
        Output output;
        LooperSettings settings;
        settings.inputs = 1; settings.outputs = uint16_t(outputs); settings.events = 512;
        assert(loop.configure(settings,output));
        long long worst_poll = 0, worst_receive = 0;
        const auto poll = [&](uint64_t time,bool running = true) {
            const auto start = Clock::now();
            loop.poll({time,1,running},running,outputs,output);
            worst_poll = std::max(worst_poll,elapsed_ns(start));
        };
        const unsigned idle = cntrl::memory_used;
        cntrl::memory_peak = idle;
        assert(loop.record({0,1,true},500000));
        const unsigned armed = cntrl::memory_used;
        poll(MidiLooper::beat);
        for (unsigned i = 0; i < count; ++i) {
            const uint64_t position = MidiLooper::beat + MidiLooper::beat * i / (count + 1);
            const bool on = together ? i < count / 2 : !(i & 1);
            const unsigned key = together ? i % (count / 2) : (i / 2) % 128;
            const Packet packet = controllers
                ? Packet{11,{uint8_t(0xb0 | ((i / 10) % 16)),uint8_t(70 + i % 10),uint8_t(i % 128)}}
                : Packet{uint8_t(on ? 9 : 8),{uint8_t(on ? 0x90 : 0x80),uint8_t(key),uint8_t(on ? 100 : 0)}};
            const auto start = Clock::now();
            loop.receive(0,0,packet,{position,1,true});
            worst_receive = std::max(worst_receive,elapsed_ns(start));
            poll(position);
        }
        const unsigned captured = cntrl::memory_used;
        assert(loop.record({MidiLooper::beat * 2 - 1,1,true},500000));
        for (unsigned i = 0; i < 256; ++i) poll(MidiLooper::beat * 2);
        assert(loop.state() == MidiLooper::State::playing && loop.events() == count);
        const unsigned playing = cntrl::memory_used;
        for (unsigned i = 1; i <= count + 1; ++i)
            poll(MidiLooper::beat * 2 + MidiLooper::beat * i / (count + 1));
        loop.stop();
        for (unsigned i = 0; i < 256; ++i) poll(MidiLooper::beat * 3);
        assert(!output.loop_cleaning());
        std::printf("events=%u output_mask=%u kind=%s idle=%u armed=%u captured=%u playing=%u stopped=%u peak=%u\n",
            count,outputs,controllers ? "controllers" : together ? "chord" : "notes",
            idle,armed,captured,playing,cntrl::memory_used,cntrl::memory_peak);
        std::printf("  payload=%u generation_storage=%u\n",loop.payload_bytes(),loop.storage_bytes());
        cntrl::memory_peak = cntrl::memory_used;
        const auto start_reverse = Clock::now();
        assert(loop.direction({0,1,false}));
        const auto reverse_ns = elapsed_ns(start_reverse);
        for (unsigned i = 0; i < 256; ++i) poll(0,false);
        assert(loop.state() == MidiLooper::State::stopped && loop.events() == count);
        std::printf("  reverse_retained=%u reverse_peak=%u generation_storage=%u payload=%u\n",
            cntrl::memory_used,cntrl::memory_peak,loop.storage_bytes(),loop.payload_bytes());
        cntrl::memory_peak = cntrl::memory_used;
        assert(loop.direction({0,1,false}));
        MidiFile *saved = loop.save_begin(); assert(saved);
        uint8_t bytes[64];
        for (unsigned offset = 0; offset < saved->size();) {
            const unsigned length = std::min(unsigned(sizeof(bytes)),saved->size() - offset);
            assert(saved->read(offset,bytes,length)); offset += length;
        }
        loop.save_complete(true);
        std::printf("  direction_and_save_retained=%u direction_and_save_peak=%u\n",cntrl::memory_used,cntrl::memory_peak);
        std::printf("  receive_max_ns=%lld poll_max_ns=%lld reverse_prepare_ns=%lld\n",worst_receive,worst_poll,reverse_ns);
    }
    assert(cntrl::memory_used == 0);
}
}

int main() {
    cntrl::memory_budget = 16 * 1024 * 1024;
    std::printf("pointer_bytes=%zu allocation_model=align8_plus8\n",sizeof(void *));
    for (unsigned outputs : {1u,3u}) for (unsigned count : {0u,24u,512u}) {
        measure(count,outputs,false);
        if (count) measure(count,outputs,true);
    }
    measure(128,1,false,true);
}
