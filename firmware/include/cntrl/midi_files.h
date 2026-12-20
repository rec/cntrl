#pragma once
#include <vector>
#include <cstdio>
#include <charconv>
#include <cntrl/filesystem.h>
#include <cntrl/midi_looper.h>
#include <cntrl/midi_arpeggiator.h>

namespace cntrl::midi {
class CachedMidiFile : public cntrl::midi::MidiFile {
public:
    explicit CachedMidiFile(files::File &file) : file_(file) {}
    void close() { file_.close(); invalidate(); cache_.clear(); }
    bool open(const char *path, files::Mode mode) {
        invalidate();
        return cache_.resize(512) && file_.open(path, mode);
    }
    bool opened() const { return file_.opened(); }
    void invalidate() { cached_ = false; }
    uint32_t size() const override { return file_.size(); }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(cached_midi_read)
#endif
    bool read(uint32_t offset, uint8_t *data, unsigned length) override {
        if (!file_.opened() || cache_.size != 512 || offset > size() || length > size() - offset) return false;
        while (length) {
            uint32_t block = offset & ~511u;
            if (!cached_ || block != cached_offset_) {
                invalidate();
                unsigned n = std::min(uint32_t(512), size() - block);
                if (!file_.read(block, cache_.data, n)) return false;
                cached_offset_ = block;
                cached_ = true;
            }
            unsigned start = offset - block, n = std::min(length, 512u - start);
            std::memcpy(data, cache_.data + start, n);
            offset += n; data += n; length -= n;
        }
        return true;
    }
    bool write(uint32_t offset, const uint8_t *data, unsigned length) override {
        cached_ = false;
        return file_.write(offset, data, length);
    }
    bool sync() override { return file_.sync(); }
private:
    files::File &file_;
    MemoryBuffer cache_;
    uint32_t cached_offset_ = 0;
    bool cached_ = false;
};

class StreamFilePlayer : public StreamFileSource, public CheckedHeapAllocation {
public:
    StreamFilePlayer(files::FileSystem &filesystem, std::unique_ptr<files::File> source,
                     std::unique_ptr<files::File> index, const char *index_path)
        : filesystem_(filesystem), source_file_(std::move(source)), index_file_(std::move(index)),
          source_(*source_file_), index_(*index_file_), player_(source_, index_) {
        std::snprintf(index_path_, sizeof(index_path_), "%s", index_path);
    }
    ~StreamFilePlayer() override {
        player_.cancel(); source_.close(); index_.close();
        if (opened_index_) filesystem_.remove(index_path_);
    }
    bool start(const char *path, PlayMidiFilePatch settings) {
        finished_ = false;
        settings.outputs = 1;
        if (!source_.open(path, files::Mode::read)) return false;
        opened_index_ = index_.open(index_path_, files::Mode::truncate);
        return opened_index_ && player_.start(settings);
    }
    void poll(uint32_t now, Sink &sink) override {
        player_.poll(now, 1, sink);
        // Generator sinks may expire as soon as this service call returns.
        finished_ = player_.status() == MidiFilePlayer::Status::complete && !player_.cleaning();
    }
    bool failed() const override { return player_.status() == MidiFilePlayer::Status::failed; }
    bool finished() const override { return finished_; }
    bool clock() const override { return player_.clock_outputs() != 0; }
private:
    files::FileSystem &filesystem_;
    std::unique_ptr<files::File> source_file_, index_file_;
    CachedMidiFile source_, index_;
    MidiFilePlayer player_;
    char index_path_[160] = {};
    bool opened_index_ = false, finished_ = false;
};

class MidiFiles : public StreamFileProvider {
    CachedMidiFile source_, index_, recording_;
public:
    MidiFiles(files::FileSystem &filesystem, files::File &source, files::File &index,
              files::File &recording, files::Directory &entries, unsigned inputs,
              const char *directory, const char *index_path)
        : source_(source), index_(index), recording_(recording), filesystem_(filesystem),
          entries_(entries), parsers_(inputs), directory_(directory), index_path_(index_path) {}
    cntrl::midi::MidiFilePlayer player{source_, index_};
    cntrl::midi::MidiFileRecorder recorder{recording_};
    MidiLooper looper{player,recorder};
    // Outside the controller and banked-switch owner ranges. File playback
    // adds 0xe000 to the owner to identify its notes during cleanup.
    static constexpr unsigned recorder_player_owner = 0xfff;
    enum class ArpSource { none, file, loop };
    bool arp_busy() const {
        return arp_source_ != ArpSource::none && (arp_->importing() || arp_->imported_playing() || arp_->cleaning());
    }
    ArpSource arp_source() const { return arp_busy() ? arp_source_ : ArpSource::none; }
    bool arp_preparing() const { return arp_busy() && arp_->importing(); }
    const char *arp_error() const { return arp_error_; }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(files_stop_arpeggio)
#endif
    void stop_arpeggio(bool include_live = false) {
        if (!arp_ || (!include_live && arp_source_ == ArpSource::none)) return;
        if (arp_->importing() && arp_source_ == ArpSource::file) player.cancel();
        if (include_live || arp_->importing() || arp_->imported_playing()) arp_->stop();
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(files_start_arpeggio)
#endif
    bool start_arpeggio(ArpSource source, const char *filename, PlaybackTransform transform = {}, bool reverse = false) {
        arp_error_ = nullptr;
        if (source == ArpSource::file && filename[0] && !basename(filename)) { arp_error_ = "Invalid MIDI filename"; return false; }
        if (!arp_ || !arp_->configured() || !arp_->mono()) { arp_error_ = "Configure Mono Arp"; return false; }
        if (arp_busy() || looper.file_transport_busy() || storage_busy() || recorder.active()
            || player.active() || player.cleaning()) { arp_error_ = "Busy"; return false; }
        if (source == ArpSource::loop && !looper.stopped_take()) { arp_error_ = "No stopped loop"; return false; }
        arp_source_ = ArpSource::none;
        if (source == ArpSource::loop) reverse = looper.backward();
        const auto direction = reverse ? PhraseDirection::reverse : PhraseDirection::forward;
        if (!arp_->begin_import(transform,direction)) { arp_error_ = "Mono Arp unavailable"; return false; }
        if (source == ArpSource::file) {
            PlayMidiFilePatch settings;
            std::strcpy(settings.filename, filename);
            settings.reverse = reverse;
            if (!play(recorder_player_owner,settings,true)) {
                arp_->stop(); arp_error_ = "Cannot open MIDI file"; return false;
            }
        }
        arp_position_ = 0; arp_source_ = source; return true;
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(files_service_arpeggio)
#endif
    bool service_arpeggio(MidiArpeggiator &arp, BeatPosition clock, uint32_t now, Sink &sink) {
        arp_ = &arp;
        if (arp_source_ == ArpSource::none) return false;
        if (!arp.importing()) {
            if (arp_source_ == ArpSource::file && player.indexing_only()) player.cancel();
            if (!arp_busy()) arp_source_ = ArpSource::none;
            return false;
        }
        const bool file = arp_source_ == ArpSource::file;
        if (file && player.status() == MidiFilePlayer::Status::indexing) {
            player.poll(now,0,sink); return true;
        }
        const auto *phrase = file ? &player.phrase() : looper.stopped_take();
        bool valid = phrase && (!file || player.status() == MidiFilePlayer::Status::playing);
        const unsigned count = valid ? phrase->count() : 0;
        for (unsigned work = 0; valid && arp_position_ < count && work < 32; ++work, ++arp_position_)
            valid = arp.import_event(*phrase,arp_position_);
        if (valid && arp_position_ < count) return true;
        if (file) player.cancel();
        if (!valid || !arp.finish_import(clock)) {
            arp.stop(); arp_source_ = ArpSource::none; arp_error_ = "Cannot prepare Mono Arp";
        }
        return true;
    }
    bool storage_busy() const { return saving_ || loading_; }
    const char *latest() const { return latest_; }
    const char *recording_name() const { return recording_name_; }
    const char *playing_name() const { return playing_name_; }
    unsigned recording_seconds(uint32_t now) const { return uint32_t(now - recording_started_) / 1000000; }
    std::unique_ptr<files::Directory> browse() {
        auto directory = filesystem_.directory();
        if (directory && !directory->open(directory_)) directory.reset();
        return directory;
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(midi_files_next_file)
#endif
    bool next_file(files::Directory &directory, char (&name)[96]) const {
        bool is_directory = false;
        while (directory.next(name, sizeof(name), is_directory)) {
            const auto length = std::strlen(name);
            if (is_directory || length < 5 || name[0] == '.' || !basename(name)
                || !midi_extension(name + length - 4)
                || ((recorder.active() || saving_) && !std::strcmp(name, recording_name_))) continue;
            return true;
        }
        name[0] = 0;
        return false;
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(files_stop_setup)
#endif
    bool stop_setup(uint32_t now) {
        stop_arpeggio(); arp_source_ = ArpSource::none; arp_error_ = nullptr;
        player.cancel();
        if (saving_) { loop_storage_poll(); return false; }
        const bool loop_recording = looper.file_transport_busy();
        looper.disable();
        if (!loop_recording && recorder.active()) {
            recorder.request_finish(now); recorder.poll(now);
            if (recorder.active()) return false;
            recording_.close();
            if (recorder.complete()) std::strcpy(latest_, recording_name_);
        }
        if (loading_) { source_.close(); loading_ = false; }
        for (auto &parser : parsers_) parser.reset();
        source_.close(); index_.close(); recording_.close();
        return true;
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(files_save_loop)
#endif
    bool save_loop(unsigned tempo, uint64_t start_count, bool counter_ready) {
        if (storage_busy() || !tempo || tempo > 0xffffff) return false;
        auto *snapshot = looper.save_begin();
        if (!snapshot) return false;
        if (!open_recording(start_count,counter_ready)) { looper.save_complete(false); return false; }
        saving_ = snapshot; save_offset_ = save_stage_ = 0; save_tempo_ = tempo; return true;
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(files_load_loop)
#endif
    bool load_loop(const char *filename) {
        if (storage_busy() || !basename(filename)) return false;
        if (!looper.file_transport_busy() && (player.active() || player.cleaning() || recorder.active())) return false;
        char path[128];
        int n = std::snprintf(path,sizeof(path),"%s/%s",directory_,filename);
        if (n < 0 || unsigned(n) >= sizeof(path) || !source_.open(path,files::Mode::read)) return false;
        if (!looper.load_begin(source_)) { source_.close(); return false; }
        loading_ = true; return true;
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(files_loop_storage)
#endif
    void loop_storage_poll() {
        if (index_.opened() && !player.active() && !player.cleaning()) {
            index_.close();
            if (!loading_) source_.close();
        }
        if (recording_.opened() && !saving_ && !recorder.active()) recording_.close();
        if (loading_ && looper.state() != MidiLooper::State::loading) { source_.close(); loading_ = false; }
        if (!saving_) return;
        bool ok = filesystem_.available();
        if (ok && save_offset_ < saving_->size()) {
            uint8_t data[512];
            unsigned n = std::min(uint32_t(sizeof(data)),saving_->size() - save_offset_);
            ok = saving_->read(save_offset_,data,n);
            // Keep the incomplete file undiscoverable by ordinary boot checks.
            if (!save_offset_ && n >= 29) {
                std::memset(data + 18,0,4);
                data[26] = uint8_t(save_tempo_ >> 16); data[27] = uint8_t(save_tempo_ >> 8); data[28] = uint8_t(save_tempo_);
            }
            if (ok) ok = recording_.write(save_offset_,data,n);
            if (ok) { save_offset_ += n; return; }
        } else if (ok && save_stage_ == 0) { ok = recording_.sync(); if (ok) { ++save_stage_; return; } }
        else if (ok && save_stage_ == 1) {
            uint8_t length[4]; ok = saving_->read(18,length,4) && recording_.write(18,length,4);
            if (ok) { ++save_stage_; return; }
        } else if (ok) ok = recording_.sync();
        recording_.close();
        if (ok) std::strcpy(latest_,recording_name_);
        else { char path[128]; std::snprintf(path,sizeof(path),"%s/%s",directory_,recording_name_); filesystem_.remove(path); }
        looper.save_complete(ok); saving_ = nullptr;
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(files_open_stream)
#endif
    std::unique_ptr<StreamFileSource> open_stream(const PlayMidiFilePatch &settings, unsigned route) override {
        const char *filename = settings.filename[0] ? settings.filename : latest_;
        if (!filename[0] || ((recorder.active() || saving_) && !std::strcmp(filename, recording_name_))) return {};
        auto source = filesystem_.file(), index = filesystem_.file();
        if (!source || !index) return {};
        char path[128], index_path[160];
        int source_size = std::snprintf(path, sizeof(path), "%s/%s", directory_, filename);
        int index_size = std::snprintf(index_path, sizeof(index_path), "%s.stream-%u", index_path_, route);
        if (source_size < 0 || unsigned(source_size) >= sizeof(path)
            || index_size < 0 || unsigned(index_size) >= sizeof(index_path)) return {};
        std::unique_ptr<StreamFilePlayer> stream(new (std::nothrow) StreamFilePlayer(filesystem_, std::move(source), std::move(index), index_path));
        if (!stream) return {};
        if (!stream->start(path, settings)) return {};
        return stream;
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(files_play)
#endif
    bool play(unsigned invocation, const cntrl::midi::PlayMidiFilePatch &settings, bool index_only = false) {
        if ((invocation == recorder_player_owner ? looper.file_transport_busy() || recorder.active() : looper.owned())
            || storage_busy() || arp_busy() || player.active() || player.cleaning()) return false;
        const char *filename = settings.filename[0] ? settings.filename : latest_;
        if (!filename[0] || (recorder.active() && !std::strcmp(filename, recording_name_))) return false;
        char path[128]; std::snprintf(path, sizeof(path), "%s/%s", directory_, filename);
        source_.close(); index_.close();
        if (!source_.open(path, files::Mode::read)) return false;
        if (!index_.open(index_path_, files::Mode::truncate) || !player.bind(source_,index_)
            || !player.start(settings,invocation,false,index_only)) {
            source_.close(); index_.close(); return false;
        }
        std::strcpy(playing_name_, filename);
        return true;
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(files_record)
#endif
    bool record(const cntrl::midi::RecordMidiFilePatch &settings, uint64_t start_count, bool start_counter_ready, uint32_t now, bool combined = false) {
        if ((combined ? looper.file_transport_busy() || player.active() || player.cleaning() : looper.owned())
            || storage_busy() || arp_busy()) return false;
        if (recorder.active()) return finish_recording(now);
        if (!open_recording(start_count,start_counter_ready)) return false;
        for (auto &parser : parsers_) parser.reset();
        recording_started_ = now;
        if (recorder.bind(recording_) && recorder.start(settings, now)) return true;
        recording_.close(); return false;
    }
    bool finish_recording(uint32_t now) {
        if (looper.file_transport_busy() || !recorder.active()) return false;
        const bool ok = recorder.finish(now);
        recording_.close();
        if (ok) std::strcpy(latest_, recording_name_);
        return ok;
    }
    void receive(unsigned input, const cntrl::midi::Packet &packet, uint32_t now, BeatPosition clock = {}) {
        if (looper.configured()) looper.receive(input,packet.source < 256 ? packet.source % 16 : 0,packet,clock);
        if (looper.file_transport_busy() || !recorder.active()) return;
        for (unsigned i = 0; i < packet.size(); ++i) receive(input, packet.bytes[i], now, clock);
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(files_receive)
#endif
    void receive(unsigned input, uint8_t byte, uint32_t now, BeatPosition clock = {}) {
        if ((!recorder.active() && !looper.configured()) || input >= parsers_.size()) return;
        cntrl::midi::Packet packet;
        if (parsers_[input].receive(byte, packet)) {
            if (looper.configured()) looper.receive(input,0,packet,clock);
            if (!looper.file_transport_busy()) recorder.receive(input,packet,now);
        }
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(files_forget_input)
#endif
    void forget_input(unsigned input) {
        if (input < parsers_.size()) parsers_[input].reset();
        looper.input_connection(input);
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(files_boot)
#endif
    void boot() {
        latest_[0] = 0;
        if (!entries_.open(directory_)) return;
        uint64_t latest_start = 0; unsigned latest_count = 0;
        char name[96] = {};
        bool is_directory = false;
        while (entries_.next(name, sizeof(name), is_directory)) {
            uint64_t start = 0; unsigned count = 0;
            if (!recording_identity(name,start,count) || start < latest_start || (start == latest_start && count <= latest_count)) continue;
            if (is_directory) continue;
            if (completed_file(name)) {
                latest_start = start; latest_count = count; std::strcpy(latest_, name);
            }
        }
        entries_.close();
    }
private:
    char playing_name_[96] = {};
    uint32_t recording_started_ = 0;
    static bool midi_extension(const char *text) {
        return text[0] == '.' && (text[1] == 'M' || text[1] == 'm')
            && (text[2] == 'I' || text[2] == 'i') && (text[3] == 'D' || text[3] == 'd');
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(files_recording_identity)
#endif
    static bool recording_identity(const char *name, uint64_t &start, unsigned &count) {
        const char *end = name + std::strlen(name);
        auto first = std::from_chars(name,end,start);
        if (first.ec != std::errc{} || first.ptr == end || *first.ptr != '-' || !start) return false;
        auto second = std::from_chars(first.ptr + 1,end,count);
        return second.ec == std::errc{} && !std::strcmp(second.ptr,".mid") && count;
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(files_completed_file)
#endif
    bool completed_file(const char *name) {
        char path[128]; std::snprintf(path,sizeof(path),"%s/%s",directory_,name);
        if (!source_.open(path,files::Mode::read)) return false;
        uint8_t header[22], tail[3]; uint64_t size = source_.size();
        bool valid = size >= 26 && source_.read(0,header,sizeof(header))
            && !std::memcmp(header,"MThd",4) && !std::memcmp(header + 14,"MTrk",4)
            && (uint32_t(header[18]) << 24 | uint32_t(header[19]) << 16 | uint32_t(header[20]) << 8 | header[21]) == size - 22
            && source_.read(uint32_t(size - 3),tail,3) && tail[0] == 0xff && tail[1] == 0x2f && !tail[2];
        source_.close(); return valid;
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(files_open_recording)
#endif
    bool open_recording(uint64_t start_count, bool ready) {
        if (!ready || (!filesystem_.exists(directory_) && !filesystem_.make_directory(directory_)) || count_ == UINT32_MAX) return false;
        char number[21]; *std::to_chars(number,number + 20,start_count).ptr = 0;
        std::snprintf(recording_name_,sizeof(recording_name_),"%s-%lu.mid",number,(unsigned long)++count_);
        char path[128]; std::snprintf(path,sizeof(path),"%s/%s",directory_,recording_name_);
        recording_.close(); return recording_.open(path,files::Mode::exclusive);
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(files_basename)
#endif
    static bool basename(const char *name) {
        if (!*name || !std::strcmp(name,".") || !std::strcmp(name,"..") || std::strlen(name) > 95) return false;
        for (const unsigned char *p = reinterpret_cast<const unsigned char *>(name); *p; ++p)
            if (*p < 32 || *p > 126 || *p == '/' || *p == '\\') return false;
        return true;
    }
    MidiFile *saving_ = nullptr;
    uint32_t save_offset_ = 0;
    unsigned save_tempo_ = 500000, save_stage_ = 0;
    bool loading_ = false;
    files::FileSystem &filesystem_;
    files::Directory &entries_;
    std::vector<cntrl::midi::Parser> parsers_;
    MidiArpeggiator *arp_ = nullptr;
    ArpSource arp_source_ = ArpSource::none;
    unsigned arp_position_ = 0;
    const char *arp_error_ = nullptr;
    char latest_[96] = {}, recording_name_[96] = {};
    uint32_t count_ = 0;
    const char *directory_;
    const char *index_path_;
};

} // namespace cntrl::midi
