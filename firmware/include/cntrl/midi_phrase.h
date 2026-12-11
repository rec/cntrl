#pragma once
#include "midi_stream_timeline.h"
#include <cstring>

namespace cntrl::midi {

struct MidiFile {
    virtual ~MidiFile() = default;
    virtual uint32_t size() const = 0;
    virtual bool read(uint32_t offset, uint8_t *data, unsigned length) = 0;
    virtual bool write(uint32_t offset, const uint8_t *data, unsigned length) = 0;
    virtual bool sync() = 0;
};

struct PhraseEvent {
    uint64_t time = 0;
    uint32_t offset = 0, length = 0, previous = 0, next = 0;
    uint8_t status = 0, first = 0, second = 0, reverse_value = 0;
    bool complete_sysex = false, meta = false;

    static unsigned message_size(uint8_t status) {
        return (status >> 4 == 12 || status >> 4 == 13) ? 2 : 3;
    }

    void read_message(const uint8_t *bytes) {
        status = bytes[0];
        first = bytes[1];
        second = message_size(status) == 3 ? bytes[2] : 0;
    }

    bool reverse_time(uint64_t duration) {
        if (time > duration) return false;
        time = duration - time;
        return true;
    }

    bool reverse_message() {
        if (status >= 0xf0) return true;
        Packet packet{uint8_t(status >> 4), {status, first, second}};
        if (!reverse_note(packet, reverse_value)) return false;
        status = packet.bytes[0];
        second = packet.bytes[2];
        if (packet.cin == 11 && first >= 64 && first <= 69)
            std::swap(second, reverse_value);
        return true;
    }
};

enum class PhraseDirection { forward, reverse };

// Short-message groups occupy a contiguous range. Streamed payloads keep
// their source links so the sender can deliver their bytes in original order.
template<class ReadEvent>
bool read_phrase_event(ReadEvent read, unsigned count, uint64_t duration,
                       unsigned position, PhraseDirection direction, PhraseEvent &event) {
    if (position >= count) return false;
    if (direction == PhraseDirection::forward) return read(position, event);

    const unsigned source = count - position - 1;
    if (!read(source, event)) return false;
    if (event.status < 0xf0 && event.previous) {
        const unsigned first = event.previous - 1, end = event.next - 1;
        if (end > count || source < first || source >= end) return false;
        if (!read(first + end - source - 1, event)) return false;
        event.previous = count - end + 1;
        event.next = count - first + 1;
    }
    return event.reverse_time(duration);
}

enum class PhraseTimeBase { beats, microseconds };

class MidiPhrase {
public:
    void begin_file(MidiFile &index, PhraseTimeBase time_base) {
        clear();
        index_ = &index;
        time_base_ = time_base;
    }

    PhraseTimeBase time_base() const { return time_base_; }
    uint64_t duration() const { return length; }

    bool append(const PhraseEvent &event) {
        if (!index_ || !write_event(*index_, count_, event)) return false;
        ++count_;
        return true;
    }

    bool link_payload(unsigned previous, unsigned next) {
        if (!index_ || previous >= count_) return false;
        const uint8_t link[] = {uint8_t(next), uint8_t(next >> 8), uint8_t(next >> 16), uint8_t(next >> 24)};
        return index_->write(previous * 32 + 28, link, sizeof(link));
    }

    bool finish(uint64_t duration) {
        if (index_ && !index_->sync()) return false;
        length = duration;
        return true;
    }

    bool at(unsigned position, PhraseDirection direction, PhraseEvent &result) const {
        return read_phrase_event([this](unsigned row, PhraseEvent &value) { return event(row, value); },
                                 count_, length, position, direction, result);
    }

#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(midi_file_write_event)
#endif
    static bool write_event(MidiFile &index, uint32_t position, const PhraseEvent &event) {
        uint8_t record[32] = {};
        for (unsigned i = 0; i < 8; ++i) record[i] = uint8_t(event.time >> (i * 8));
        for (unsigned i = 0; i < 4; ++i) { record[8 + i] = uint8_t(event.offset >> (i * 8)); record[12 + i] = uint8_t(event.length >> (i * 8)); }
        record[16] = event.status; record[17] = event.first; record[18] = event.second; record[19] = event.reverse_value; record[20] = event.complete_sysex;
        for (unsigned i = 0; i < 4; ++i) record[24 + i] = uint8_t(event.previous >> (i * 8));
        for (unsigned i = 0; i < 4; ++i) record[28 + i] = uint8_t(event.next >> (i * 8));
        return position < UINT32_MAX / 32 && index.write(position * 32, record, 32);
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(midi_file_read_event)
#endif
    static bool read_event(MidiFile &index, uint32_t position, PhraseEvent &event) {
        event = {};
        uint8_t record[32];
        if (position >= index.size() / 32 || !index.read(position * 32, record, 32)) return false;
        for (unsigned i = 0; i < 8; ++i) event.time |= uint64_t(record[i]) << (i * 8);
        for (unsigned i = 0; i < 4; ++i) { event.offset |= uint32_t(record[8 + i]) << (i * 8); event.length |= uint32_t(record[12 + i]) << (i * 8); }
        for (unsigned i = 0; i < 4; ++i) { event.previous |= uint32_t(record[24 + i]) << (i * 8); event.next |= uint32_t(record[28 + i]) << (i * 8); }
        event.read_message(record + 16);
        event.reverse_value = record[19]; event.complete_sysex = record[20];
        return true;
    }

    static constexpr uint64_t beat = uint64_t(1) << 32;
    static constexpr unsigned ticks_per_beat = 1u << 24;
    struct Group { uint16_t first; uint8_t count, reserved = 0; };
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(midi_phrase_reserve)
#endif
    bool reserve(unsigned events, unsigned bytes, unsigned groups = 0) {
        const unsigned event_capacity = (events + 31) / 32 * 32;
        const unsigned byte_capacity = (bytes + 95) / 96 * 96;
        return grow(times_,event_capacity * time_width()) && grow(bytes_,byte_capacity)
            && grow(checkpoints_,((events + 31) / 32) * 4)
            && (!groups || grow(groups_,((groups + 7) / 8) * 8 * sizeof(Group)));
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(midi_phrase_capture)
#endif
    bool append(const Packet *packets, unsigned count, uint64_t time, unsigned terminal = 0) {
        if (index_) return false;
        const uint64_t tick = (time >> 8) + ((time & 255) >= 128 && time <= UINT64_MAX - 128);
        if (tick > UINT32_MAX && !wide_times_ && !widen_times()) return false;
        unsigned bytes = 0;
        for (unsigned i = 0; i < count; ++i) bytes += packets[i].size();
        if (!reserve(count_ + count + terminal,used_ + bytes + terminal * 3)
            || (count > 1 && !grow(groups_,((groups_count_ + 8) / 8) * 8 * sizeof(Group)))) return false;
        unsigned row = count_;
        while (row && tick_at(row - 1) > tick) --row;
        const unsigned offset = byte_offset(row);
        std::memmove(bytes_.data + offset + bytes,bytes_.data + offset,used_ - offset);
        const unsigned width = time_width();
        std::memmove(times_.data + (row + count) * width,times_.data + row * width,(count_ - row) * width);
        unsigned cursor = offset;
        for (unsigned i = 0; i < count; ++i) {
            std::memcpy(bytes_.data + cursor,packets[i].bytes,packets[i].size()); cursor += packets[i].size();
            set_tick(row + i,tick);
        }
        for (unsigned i = 0; i < groups_count_; ++i) if (groups()[i].first >= row) groups()[i].first += uint16_t(count);
        if (count > 1) {
            unsigned at = 0;
            while (at < groups_count_ && groups()[at].first < row) ++at;
            std::memmove(groups() + at + 1,groups() + at,(groups_count_ - at) * sizeof(Group));
            groups()[at] = {uint16_t(row),uint8_t(count),0}; ++groups_count_;
        }
        if (!(row % 32)) reinterpret_cast<uint32_t *>(checkpoints_.data)[row / 32] = offset;
        count_ += count; used_ += bytes;
        rebuild_checkpoints(row / 32);
        reverse_.clear();
        return true;
    }
    bool event(unsigned row, PhraseEvent &event) const {
        if (row >= count_) return false;
        if (index_) return read_event(*index_, row, event);
        event = {};
        event.time = tick_at(row) << 8;
        event.read_message(bytes_.data + byte_offset(row));
        if (reverse_.size) event.reverse_value = reverse_.data[row];
        unsigned first = 0, end = groups_count_;
        while (first < end) {
            unsigned middle = first + (end - first) / 2;
            if (groups()[middle].first <= row) first = middle + 1;
            else end = middle;
        }
        if (first) {
            const auto &group = groups()[first - 1];
            if (row < unsigned(group.first) + group.count) {
                event.previous = unsigned(group.first) + 1; event.next = unsigned(group.first) + group.count + 1;
            }
        }
        return true;
    }
    bool reversed(unsigned row, PhraseEvent &result) const {
        return at(row, PhraseDirection::reverse, result) && result.reverse_message();
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(compact_loop_prepare_reverse)
#endif
    bool prepare_reverse() {
        if (index_) return true;
        if (!count_) return true;
        if (reverse_.size == count_) return true;
        MemoryBuffer values;
        if (!values.resize(count_)) return false;
        std::memset(values.data,0,count_);
        struct Onset { uint8_t channel, note, velocity, padding; };
        CheckedArray<Onset> onsets;
        uint8_t holds[16][6] = {};
        for (unsigned i = 0; i < count_; ++i) {
            PhraseEvent e; if (!event(i,e)) return false;
            unsigned kind = e.status >> 4, channel = e.status & 15;
            if (kind == 9 && e.second) {
                if (onsets.size() == onsets.capacity() && !onsets.reserve(onsets.size() + 8)) return false;
                if (!onsets.append({uint8_t(channel),e.first,e.second,0})) return false;
            } else if (kind == 8 || (kind == 9 && !e.second)) {
                unsigned j = 0;
                while (j < onsets.size() && (onsets[j].channel != channel || onsets[j].note != e.first)) ++j;
                if (j == onsets.size()) return false;
                values.data[i] = onsets[j].velocity;
                for (unsigned k = j + 1; k < onsets.size(); ++k) onsets[k - 1] = onsets[k];
                onsets.resize(onsets.size() - 1);
            } else if (kind == 11 && e.first >= 64 && e.first <= 69) {
                values.data[i] = holds[channel][e.first - 64]; holds[channel][e.first - 64] = e.second;
            }
        }
        reverse_.swap(values); return true;
    }
    void release_reverse() { reverse_.clear(); }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(compact_loop_trim)
#endif
    bool trim() {
        return times_.resize(count_ * time_width()) && bytes_.resize(used_)
            && groups_.resize(groups_count_ * sizeof(Group)) && checkpoints_.resize(((count_ + 31) / 32) * 4);
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(midi_phrase_clear)
#endif
    void clear() {
        times_.clear(); bytes_.clear(); groups_.clear(); checkpoints_.clear(); reverse_.clear();
        count_ = used_ = groups_count_ = 0; length = 0;
        index_ = nullptr;
        time_base_ = PhraseTimeBase::beats;
        wide_times_ = false;
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(midi_phrase_swap)
#endif
    void swap(MidiPhrase &other) {
        times_.swap(other.times_); bytes_.swap(other.bytes_); groups_.swap(other.groups_);
        checkpoints_.swap(other.checkpoints_); reverse_.swap(other.reverse_);
        std::swap(count_,other.count_); std::swap(used_,other.used_); std::swap(groups_count_,other.groups_count_); std::swap(length,other.length);
        std::swap(index_,other.index_); std::swap(time_base_,other.time_base_);
        std::swap(wide_times_,other.wide_times_);
    }
    unsigned count() const { return count_; }
    unsigned payload_bytes() const { return used_ + count_ * time_width(); }
    unsigned storage_bytes() const {
        unsigned bytes = 0;
        for (const auto *buffer : {&times_,&bytes_,&groups_,&checkpoints_,&reverse_})
            bytes += unsigned(memory_allocation_charge(buffer->data,buffer->size));
        return bytes;
    }
    uint64_t length = 0;
private:
    MidiFile *index_ = nullptr;
    PhraseTimeBase time_base_ = PhraseTimeBase::beats;
    bool wide_times_ = false;
    // RAM stores short messages separately from their quantized beat positions.
    // Sparse checkpoints bound random access to at most 31 message lengths.
    MemoryBuffer times_, bytes_, groups_, checkpoints_, reverse_;
    unsigned count_ = 0, used_ = 0, groups_count_ = 0;
    unsigned time_width() const { return wide_times_ ? sizeof(uint64_t) : sizeof(uint32_t); }
    uint64_t tick_at(unsigned row) const {
        if (wide_times_) return reinterpret_cast<const uint64_t *>(times_.data)[row];
        return reinterpret_cast<const uint32_t *>(times_.data)[row];
    }
    void set_tick(unsigned row, uint64_t tick) {
        if (wide_times_) reinterpret_cast<uint64_t *>(times_.data)[row] = tick;
        else reinterpret_cast<uint32_t *>(times_.data)[row] = uint32_t(tick);
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(midi_phrase_widen_times)
#endif
    bool widen_times() {
        MemoryBuffer expanded;
        if (!expanded.resize(times_.size * 2)) return false;
        auto *ticks = reinterpret_cast<uint64_t *>(expanded.data);
        for (unsigned row = 0; row < count_; ++row) ticks[row] = tick_at(row);
        times_.swap(expanded);
        wide_times_ = true;
        return true;
    }
    Group *groups() { return reinterpret_cast<Group *>(groups_.data); }
    const Group *groups() const { return reinterpret_cast<const Group *>(groups_.data); }
    static bool grow(MemoryBuffer &storage, unsigned size) { return size <= storage.size || allocate(storage,size); }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(compact_loop_allocate)
#endif
    static bool allocate(MemoryBuffer &storage, unsigned size) { return storage.resize(size); }
    unsigned byte_offset(unsigned row) const {
        if (row == count_) return used_;
        const auto *checkpoints = reinterpret_cast<const uint32_t *>(checkpoints_.data);
        unsigned first = row / 32 * 32, offset = checkpoints[first / 32];
        for (unsigned i = first; i < row; ++i) offset += PhraseEvent::message_size(bytes_.data[offset]);
        return offset;
    }
    void rebuild_checkpoints(unsigned block) {
        auto *checkpoints = reinterpret_cast<uint32_t *>(checkpoints_.data);
        unsigned first = block * 32, offset = first ? checkpoints[block] : 0;
        for (unsigned i = first; i < count_; ++i) {
            if (!(i % 32)) checkpoints[i / 32] = offset;
            offset += PhraseEvent::message_size(bytes_.data[offset]);
        }
    }
};

} // namespace cntrl::midi
