#include <cntrl/midi_files.h>
#include <cntrl/midi_processing.h>
#include <cassert>
#include <map>
#include <string>

using Bytes = std::vector<uint8_t>;
struct Storage;
struct File : cntrl::files::File {
    Storage &storage;
    Bytes *data = nullptr;
    bool writable = true, readable = true, syncable = true;
    unsigned writes = 0, reads = 0, maximum_write = 0;
    explicit File(Storage &owner) : storage(owner) {}
    bool open(const char *path, cntrl::files::Mode mode) override;
    void close() override { data = nullptr; }
    bool opened() const override { return data != nullptr; }
    uint32_t size() const override { return data ? unsigned(data->size()) : 0; }
    bool read(uint32_t offset, uint8_t *out, unsigned length) override {
        ++reads;
        if (!readable) return false;
        if (!data || offset > data->size() || length > data->size() - offset) return false;
        std::memcpy(out, data->data() + offset, length); return true;
    }
    bool write(uint32_t offset, const uint8_t *in, unsigned length) override {
        ++writes; maximum_write = std::max(maximum_write,length);
        if (!data || !writable) return false;
        if (offset + length > data->size()) data->resize(offset + length);
        std::memcpy(data->data() + offset, in, length); return true;
    }
    bool sync() override { return data != nullptr && syncable; }
};
struct Directory : cntrl::files::Directory {
    Storage *storage;
    std::string prefix, cursor;
    explicit Directory(Storage *owner = nullptr) : storage(owner) {}
    bool open(const char *path) override { prefix = std::string(path) + "/"; cursor.clear(); return storage != nullptr; }
    bool next(char *, unsigned, bool &) override;
    void close() override { prefix.clear(); }
};
struct Storage : cntrl::files::FileSystem {
    std::map<std::string, Bytes> files;
    bool exists(const char *path) override { return files.count(path); }
    bool make_directory(const char *) override { return true; }
    bool rename(const char *from, const char *to) override {
        if (!exists(from)) return false;
        files[to] = std::move(files[from]); files.erase(from); return true;
    }
    bool remove(const char *path) override { return files.erase(path) != 0; }
    std::unique_ptr<cntrl::files::File> file() override { return std::make_unique<File>(*this); }
};
bool File::open(const char *path, cntrl::files::Mode mode) {
    close();
    if (mode == cntrl::files::Mode::read && !storage.exists(path)) return false;
    if (mode == cntrl::files::Mode::exclusive && storage.exists(path)) return false;
    data = &storage.files[path];
    if (mode == cntrl::files::Mode::truncate) data->clear();
    return true;
}
bool Directory::next(char *name, unsigned capacity, bool &directory) {
    if (!storage || prefix.empty()) return false;
    auto i = cursor.empty() ? storage->files.lower_bound(prefix) : storage->files.upper_bound(cursor);
    if (i == storage->files.end() || i->first.compare(0,prefix.size(),prefix)) return false;
    cursor = i->first; std::string value = cursor.substr(prefix.size());
    directory = value.find('/') != std::string::npos;
    std::snprintf(name,capacity,"%s",value.c_str()); return true;
}
struct Sink : cntrl::midi::Sink {
    Bytes bytes;
    bool write_packet(unsigned route, const cntrl::midi::Packet &packet) override {
        assert(route == 0);
        bytes.insert(bytes.end(), packet.bytes, packet.bytes + packet.size()); return true;
    }
};
constexpr uint64_t arp_step = uint64_t(1) << 30;
std::array<uint8_t,50> mono_arp_settings() {
    std::array<uint8_t,50> settings{};
    settings[5] = 1; settings[6] = 2; settings[7] = 8; // Played, reverse.
    settings[8] = settings[10] = settings[12] = 1;
    settings[14] = 32; settings[16] = 2;
    cntrl::put32(settings.data() + 18,arp_step);
    cntrl::put32(settings.data() + 26,arp_step / 2);
    cntrl::put32(settings.data() + 42,2);
    cntrl::put32(settings.data() + 46,42);
    return settings;
}
void a_file_arpeggiates_overlapping_notes_on_the_shared_grid() {
    using cntrl::midi::MidiArpeggiator;
    using cntrl::midi::MidiFiles;
    using cntrl::midi::PlayMidiFilePatch;
    Storage storage;
    const Bytes original = {'M','T','h','d',0,0,0,6,0,0,0,1,1,0xe0,
        'M','T','r','k',0,0,0,32,
        0,0xe0,0,64, 0,0x90,60,90, 0,0x90,64,99, 0,0x91,67,100,
        120,0xe0,0,96, 120,0x80,60,17, 0,0x80,64,23, 0,0xff,0x2f,0};
    storage.files["/midi/chord.mid"] = original;
    File source(storage), index(storage), recording(storage); Directory directory;
    MidiFiles files(storage,source,index,recording,directory,1,"/midi","/index");
    Sink sink; MidiArpeggiator arp;
    constexpr uint64_t step = arp_step;
    std::array<uint8_t,52> settings{};
    const auto base = mono_arp_settings();
    std::copy(base.begin(),base.end(),settings.begin());
    settings[4] = 2; settings[50] = uint8_t(-12); settings[51] = 5;
    arp.configure(settings.data()); arp.poll({0,1,true},1,0,sink);
    files.service_arpeggio(arp,{0,1,true},0,sink);
    assert(files.start_arpeggio(MidiFiles::ArpSource::file,"chord.mid",{2,7}));
    for (unsigned i = 0; i < 10 && files.arp_preparing(); ++i)
        assert(files.service_arpeggio(arp,{0,1,true},0,sink));
    assert(arp.imported_playing() && arp.size() == 2 && sink.bytes.empty());
    arp.poll({step,1,true},1,0,sink);
    arp.poll({step + step / 4,1,true},1,0,sink);
    arp.poll({step + step / 2,1,true},1,0,sink);
    arp.poll({2 * step,1,true},1,0,sink);
    assert((sink.bytes == Bytes{0xe6,0,64,0x96,54,99,0xe6,0,96,0x86,54,23,0xe6,0,64,0x96,50,90}));
    files.stop_arpeggio(); arp.poll({2 * step,1,true},1,0,sink);
    assert(!files.arp_busy() && sink.bytes.back() == 17);
    sink.bytes.clear();
    assert(files.start_arpeggio(MidiFiles::ArpSource::file,"chord.mid",{2,7},true));
    for (unsigned i = 0; i < 10 && files.arp_preparing(); ++i)
        assert(files.service_arpeggio(arp,{2 * step,1,true},0,sink));
    assert(arp.imported_playing() && arp.size() == 2);
    arp.poll({3 * step,1,true},1,0,sink);
    assert((sink.bytes == Bytes{0x96,50,90}));
    arp.poll({3 * step + step / 4,1,true},1,0,sink);
    assert((sink.bytes == Bytes{0x96,50,90,0xe6,0,96}));
    files.stop_arpeggio(); arp.poll({4 * step,1,true},1,0,sink);
    assert(!files.arp_busy());
    assert(storage.files["/midi/chord.mid"] == original);
    PlayMidiFilePatch normal;
    std::strcpy(normal.filename,"chord.mid");
    assert(files.play(MidiFiles::recorder_player_owner,normal));
    assert(!files.service_arpeggio(arp,{4 * step,1,true},0,sink));
    assert(files.player.active());
}
void independent_file_generators_do_not_share_position_or_indexes() {
    Storage storage;
    storage.files["/midi/a.mid"] = {'M','T','h','d',0,0,0,6,0,0,0,1,1,0xe0,
        'M','T','r','k',0,0,0,13,0,0x90,60,97,0x83,0x60,0x80,60,0,0,0xff,0x2f,0};
    File source(storage), index(storage), recording(storage); Directory directory;
    cntrl::midi::MidiFiles files(storage, source, index, recording, directory, 1, "/midi", "/index");
    cntrl::midi::PlayMidiFilePatch settings;
    std::strcpy(settings.filename, "a.mid");
    auto first = files.open_stream(settings, 0), second = files.open_stream(settings, 1);
    assert(first && second && storage.exists("/index.stream-0") && storage.exists("/index.stream-1"));
    auto first_sink = std::make_unique<Sink>();
    Sink second_sink;
    for (unsigned i = 0; i < 32; ++i) first->poll(0, *first_sink);
    assert((first_sink->bytes == Bytes{0x90,60,97}));
    assert(second_sink.bytes.empty());
    for (unsigned i = 0; i < 32; ++i) second->poll(1000000, second_sink);
    assert(first_sink->bytes == second_sink.bytes);
    for (unsigned i = 0; i < 32; ++i) first->poll(500000, *first_sink);
    assert(first->finished() && !first->failed());
    first_sink.reset();
    assert(first->finished());
    assert(!second->finished());
    first.reset();
    assert(!storage.exists("/index.stream-0") && storage.exists("/index.stream-1"));
    std::strcpy(settings.filename, "missing.mid");
    assert(!files.open_stream(settings, 2));
    assert(!storage.exists("/index.stream-2"));
}
void file_generator_runs_through_finite_reverse(bool defer_completion = false, bool panic_stop = false, unsigned generators = 1) {
    Storage storage;
    storage.files["/midi/a.mid"] = {'M','T','h','d',0,0,0,6,0,0,0,1,1,0xe0,
        'M','T','r','k',0,0,0,13,0,0x90,60,97,0x83,0x60,0x80,60,0,0,0xff,0x2f,0};
    File source(storage), index(storage), recording(storage); Directory directory;
    cntrl::midi::MidiFiles files(storage, source, index, recording, directory, 1, "/midi", "/index");
    Bytes section{'C','S','T','R',0,0,0,0,1,0,1,0,0xff,0xff,0,0,1,0,2,0};
    section.push_back('a'); section.insert(section.end(), 63, 0);
    section.insert(section.end(), {9,0,126,0});
    const char filename[] = "a.mid";
    section.insert(section.end(), filename, filename + 5); section.insert(section.end(), 91, 0);
    section.insert(section.end(), {uint8_t(panic_stop ? 0 : 1),0,0,0});
    section.insert(section.end(), 16, 0);
    double speed = 1; const auto *bytes = reinterpret_cast<const uint8_t *>(&speed);
    section.insert(section.end(), bytes, bytes + sizeof(speed));
    section.insert(section.end(), {0,0,7,0,8,0}); section.insert(section.end(), 8, 0);
    if (generators > 1) {
        Bytes route(section.begin() + 12, section.end());
        section[8] = uint8_t(generators);
        for (unsigned i = 1; i < generators; ++i) {
            std::snprintf(reinterpret_cast<char *>(route.data() + 8), 64, "route%u", i);
            char name[16];
            std::snprintf(name, sizeof(name), "%u.mid", i);
            std::strcpy(reinterpret_cast<char *>(route.data() + 76), name);
            auto &clip = storage.files[std::string("/midi/") + name];
            clip = storage.files["/midi/a.mid"];
            clip[24] = clip[29] = uint8_t(60 + i);
            section.insert(section.end(), route.begin(), route.end());
        }
    }
    for (unsigned i = 0; i < 4; ++i) section[4 + i] = uint8_t(section.size() >> (i * 8));
    const cntrl::midi::OutputConnection endpoint{"din", "DIN", 0, cntrl::midi::OutputTransport::physical, false, true};
    cntrl::midi::Streams streams; Sink sink;
    streams.file_provider(&files);
    assert(streams.load(section.data(), unsigned(section.size()), {&endpoint,1}, 0));
    if (generators > 1) {
        for (unsigned i = 0; i < 512; ++i) streams.service(sink, (i / 128) * 500000, ~0u, 0, generators);
        assert(unsigned(std::count(sink.bytes.begin(), sink.bytes.end(), uint8_t(0x90))) == generators);
        assert(unsigned(std::count(sink.bytes.begin(), sink.bytes.end(), uint8_t(0x80))) == generators);
        assert(!streams.voices());
        return;
    }
    for (unsigned i = 0; i < 32; ++i) streams.service(sink, 0);
    assert(sink.bytes.empty());
    if (defer_completion) {
        for (unsigned i = 0; i < 4; ++i) streams.service(sink, 500000, ~0u, 0, 1);
        for (unsigned i = 0; i < 128; ++i) streams.service(sink, 1000000, ~0u, 0, 1);
        assert((sink.bytes == Bytes{0x90,60,97,0x80,60,0}));
        assert(!streams.voices());
        return;
    }
    for (unsigned i = 0; i < 32; ++i) streams.service(sink, 500000);
    if (panic_stop) {
        assert(streams.file_sources_open());
        const auto note_ons = std::count(sink.bytes.begin(), sink.bytes.end(), uint8_t(0x90));
        streams.stop_file_playback(); streams.stop_all();
        for (unsigned i = 0; i < 128; ++i) streams.service(sink, 1000000 + i * 10000);
        assert(std::count(sink.bytes.begin(), sink.bytes.end(), uint8_t(0x90)) == note_ons);
        assert(!streams.voices() && !streams.file_sources_open());
        return;
    }
    assert((sink.bytes == Bytes{0x90,60,97}));
    for (unsigned i = 0; i < 32; ++i) streams.service(sink, 1000000);
    assert((sink.bytes == Bytes{0x90,60,97,0x80,60,0}));
    assert(!streams.voices());
}
void loop_save_is_exclusive_bounded_and_load_never_autoplays() {
    Storage storage;
    Bytes existing{'M','T','h','d',0,0,0,6,0,0,0,1,1,0xe0,'M','T','r','k',0,0,0,8,0,0xc0,12,0x83,0x60,0xff,0x2f,0};
    storage.files["/midi/42-1.mid"] = existing;
    File source(storage), index(storage), recording(storage); Directory directory(&storage);
    cntrl::midi::MidiFiles files(storage,source,index,recording,directory,1,"/midi","/index"); Sink sink;
    assert(files.looper.configure({},sink));
    constexpr uint64_t beat = cntrl::midi::MidiLooper::beat;
    assert(files.looper.record({0,1,true},500000)); files.looper.poll({beat,1,true},true,1,sink);
    files.looper.receive(0,0,{9,{0x90,60,99}},{beat,1,true});
    files.looper.receive(0,0,{8,{0x80,60,0}},{beat + beat / 2,1,true});
    assert(files.looper.record({beat + beat / 2,1,true},500000)); files.looper.poll({beat * 2,1,true},true,1,sink);
    assert(recording.writes == 0 && source.reads == 0 && index.writes == 0);
    assert(!files.play(0,{}) && !files.record({},42,true,0));
    assert(!files.save_loop(750000,42,true));
    assert(storage.files["/midi/42-1.mid"] == existing);
    assert(files.save_loop(750000,42,true));
    assert(!files.looper.record({beat * 2,1,true},500000));
    for (unsigned i = 0; i < 20 && files.storage_busy(); ++i) {
        files.looper.poll({beat * 2 + beat / 2,1,true},true,1,sink);
        unsigned before = recording.writes; files.loop_storage_poll(); assert(recording.writes - before <= 1);
    }
    assert(!files.storage_busy() && !files.looper.unsaved() && files.looper.playing());
    const auto saved = storage.files["/midi/42-2.mid"];
    assert(saved[26] == 11 && saved[27] == 113 && saved[28] == 176 && recording.maximum_write <= 512);
    recording.syncable = false;
    assert(files.save_loop(500000,42,true));
    for (unsigned i = 0; i < 20 && files.storage_busy(); ++i) files.loop_storage_poll();
    assert(!storage.exists("/midi/42-3.mid") && storage.files["/midi/42-2.mid"] == saved);
    recording.syncable = true;
    files.looper.stop(); files.looper.poll({beat * 2 + beat / 2,1,true},true,1,sink);
    unsigned sent = unsigned(sink.bytes.size());
    assert(files.looper.direction({0,1,false}) && files.looper.backward());
    assert(files.load_loop("42-2.mid"));
    for (unsigned i = 0; i < 64 && files.storage_busy(); ++i) {
        files.looper.poll({0,1,false},true,1,sink); files.loop_storage_poll();
    }
    assert(!files.storage_busy() && files.looper.state() == cntrl::midi::MidiLooper::State::stopped && !files.looper.backward());
    assert(files.looper.length() == beat && sink.bytes.size() == sent);
    files.looper.poll({0,1,false},true,1,sink);
    cntrl::midi::MidiArpeggiator arp;
    const auto settings = mono_arp_settings();
    arp.configure(settings.data()); arp.poll({0,1,true},1,0,sink);
    files.service_arpeggio(arp,{0,1,true},0,sink);
    assert(files.looper.direction({0,1,false}) && files.looper.backward());
    assert(files.start_arpeggio(cntrl::midi::MidiFiles::ArpSource::loop,""));
    assert(files.service_arpeggio(arp,{0,1,true},0,sink));
    arp.poll({arp_step,1,true},1,0,sink);
    assert(sink.bytes.size() == sent + 3 && sink.bytes.back() == 99);
    files.stop_arpeggio(); arp.poll({arp_step,1,true},1,0,sink);
    assert(files.looper.state() == cntrl::midi::MidiLooper::State::stopped && files.looper.length() == beat && files.looper.backward());
    assert(storage.files["/midi/42-2.mid"] == saved);
}
void loop_capture_keeps_running_status_and_usb_cables_separate() {
    Storage storage; File source(storage), index(storage), recording(storage); Directory directory;
    cntrl::midi::MidiFiles files(storage,source,index,recording,directory,1,"/midi","/index"); Sink sink;
    assert(files.looper.configure({},sink));
    constexpr uint64_t beat = cntrl::midi::MidiLooper::beat;
    for (uint8_t byte : {uint8_t(0x90),uint8_t(60),uint8_t(100)}) files.receive(0,byte,0,{0,1,true});
    assert(files.looper.record({0,1,true},500000)); files.looper.poll({beat,1,true},true,1,sink);
    files.receive(0,uint8_t(62),1,{beat,1,true}); files.receive(0,uint8_t(101),1,{beat,1,true});
    files.receive(0,uint8_t(60),2,{beat + beat / 4,1,true}); files.receive(0,uint8_t(0),2,{beat + beat / 4,1,true});
    files.receive(0,uint8_t(62),3,{beat + beat / 2,1,true}); files.receive(0,uint8_t(0),3,{beat + beat / 2,1,true});
    assert(files.looper.record({beat + beat / 2,1,true},500000)); files.looper.poll({beat * 2,1,true},true,1,sink);
    assert((sink.bytes == Bytes{0x90,62,101}) && files.looper.events() == 2);
    assert(files.looper.clear()); files.looper.poll({beat * 2,1,true},true,1,sink);
    sink.bytes.clear();
    assert(files.looper.record({beat * 2,1,true},500000)); files.looper.poll({beat * 3,1,true},true,1,sink);
    files.receive(0,cntrl::midi::Packet{9,{0x90,60,99},0},0,{beat * 3,1,true});
    files.receive(0,cntrl::midi::Packet{8,{0x80,60,0},1},0,{beat * 3 + beat / 4,1,true});
    files.receive(0,cntrl::midi::Packet{8,{0x80,60,0},0},0,{beat * 3 + beat / 2,1,true});
    assert(files.looper.record({beat * 3 + beat / 2,1,true},500000)); files.looper.poll({beat * 4,1,true},true,1,sink);
    assert(files.looper.events() == 2);
    files.looper.poll({beat * 4 + beat / 4,1,true},true,1,sink);
    assert(sink.bytes.size() == 3);
    files.looper.poll({beat * 4 + beat / 2,1,true},true,1,sink);
    assert(sink.bytes.size() == 6);
}
void setup_change_finishes_recording_and_retains_latest_file() {
    Storage storage;
    File source(storage), index(storage), recording(storage); Directory directory(&storage);
    cntrl::midi::MidiFiles files(storage,source,index,recording,directory,1,"/midi","/index");
    assert(files.record({},12,true,0));
    files.receive(0, {9,{0x90,60,99}}, 10000);
    for (unsigned i = 0; i < 32 && !files.stop_setup(100000); ++i) {}
    assert(!files.recorder.active() && files.recorder.complete());
    assert(storage.exists("/midi/12-1.mid"));
    // Empty filename must resolve to the recording completed by the handoff.
    assert(files.play(9, {}));
    assert(files.stop_setup(200000) && !files.player.active());
}
void finish_recording_only_closes_an_active_file() {
    Storage storage;
    File source(storage), index(storage), recording(storage); Directory directory(&storage);
    cntrl::midi::MidiFiles files(storage,source,index,recording,directory,1,"/midi","/index");
    assert(!files.finish_recording(0));
    assert(files.record({},12,true,0));
    files.receive(0, {9,{0x90,60,99}}, 10000);
    assert(files.finish_recording(100000));
    assert(!files.finish_recording(200000));
    assert(!files.recorder.active() && storage.exists("/midi/12-1.mid"));
    assert(files.play(9, {}));
}
void failed_refill_never_publishes_stale_bytes() {
    Storage storage;
    storage.files["/clip"] = Bytes(514, 1);
    storage.files["/clip"][512] = 2;
    File file(storage);
    cntrl::midi::CachedMidiFile cache(file);
    assert(cache.open("/clip", cntrl::files::Mode::read));
    uint8_t bytes[2];
    assert(cache.read(511, bytes, 1));
    file.readable = false;
    assert(!cache.read(511, bytes, 2));
    file.readable = true;
    assert(cache.read(512, bytes, 1) && bytes[0] == 2);
    assert(cache.read(511, bytes, 2) && bytes[0] == 1 && bytes[1] == 2);
}
void playback_releases_idle_handles() {
    Storage storage;
    File source(storage), index(storage), recording(storage); Directory directory;
    cntrl::midi::MidiFiles files(storage, source, index, recording, directory, 1, "/midi", "/index");
    cntrl::midi::PlayMidiFilePatch settings;
    std::strcpy(settings.filename, "clip.mid");
    assert(!files.play(1, settings) && !index.opened());
    storage.files["/midi/clip.mid"] = {1};
    assert(!files.play(1, settings) && !index.opened() && !source.opened());
    storage.files["/midi/clip.mid"] = {'M','T','h','d',0,0,0,6,0,0,0,1,1,0xe0,
        'M','T','r','k',0,0,0,7,0,0xc0,12,0,0xff,0x2f,0};
    Sink sink;
    assert(files.play(1, settings));
    files.player.cancel();
    files.loop_storage_poll();
    assert(!source.opened() && !index.opened());
    assert(files.play(1, settings));
    for (unsigned i = 0; i < 32; ++i) files.player.poll(i * 50000, 1, sink);
    files.loop_storage_poll();
    assert(!source.opened() && !index.opened() && !sink.bytes.empty());
}
int main() {
    cntrl::memory_budget = 524288;
    failed_refill_never_publishes_stale_bytes();
    playback_releases_idle_handles();
    a_file_arpeggiates_overlapping_notes_on_the_shared_grid();
    independent_file_generators_do_not_share_position_or_indexes();
    file_generator_runs_through_finite_reverse();
    file_generator_runs_through_finite_reverse(true);
    file_generator_runs_through_finite_reverse(false, false, 2);
    file_generator_runs_through_finite_reverse(false, false, 64);
    file_generator_runs_through_finite_reverse(false, true);
    loop_save_is_exclusive_bounded_and_load_never_autoplays();
    loop_capture_keeps_running_status_and_usb_cables_separate();
    setup_change_finishes_recording_and_retains_latest_file();
    finish_recording_only_closes_an_active_file();
    assert(cntrl::memory_used == 0);
}
