#pragma once
#include "midi_stream_timeline.h"
#include "numeric.h"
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

// Each record begins with little-endian ticks and the MIDI message. RAM packs
// these records consecutively. File slots use wide ticks and carry extension
// fields for reverse metadata and source-file payloads.
struct PhraseRecord {
    static constexpr unsigned slot_size = 32, file_tick_width = 8, next_link = 28;

    static uint64_t read_value(const uint8_t *bytes, unsigned width) {
        const uint64_t low = u32(bytes);
        return width == 4 ? low : low | (uint64_t(u32(bytes + 4)) << 32);
    }

    static void write_value(uint8_t *bytes, unsigned width, uint64_t value) {
        write_word(bytes,uint32_t(value));
        if (width == 8) write_word(bytes + 4,uint32_t(value >> 32));
    }

    static unsigned size(const uint8_t *record, unsigned width) {
        return width + PhraseEvent::message_size(record[width]);
    }

    static void write(uint8_t *record, unsigned width, uint64_t ticks, const uint8_t *message) {
        write_value(record,width,ticks);
        std::memcpy(record + width,message,PhraseEvent::message_size(message[0]));
    }

    static void read(const uint8_t *record, unsigned width, PhraseEvent &event) {
        event.time = read_value(record,width);
        event.status = record[width];
        event.first = record[width + 1];
        event.second = PhraseEvent::message_size(event.status) == 3 ? record[width + 2] : 0;
    }

private:
    static void write_word(uint8_t *bytes,uint32_t value) {
        for (unsigned i = 0; i < 4; ++i) bytes[i] = uint8_t(value >> (8 * i));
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

class PhraseReverseIndex {
public:
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(phrase_index_reverse_value)
#endif
    bool add(PhraseEvent &event, bool require_attack = false) {
        const unsigned kind = event.status >> 4, channel = event.status & 15;
        if (kind == 9 && event.second) {
            if (held_.size() == held_.capacity() && !held_.reserve(held_.size() + 8)) return false;
            return held_.append({uint8_t(channel),event.first,event.second}) != nullptr;
        }
        if (kind == 8 || kind == 9) {
            if (held_.empty()) return !require_attack;
            auto *attack = std::find_if(held_.begin(),held_.end(),[&](const Attack &a) {
                return a.channel == channel && a.pitch == event.first;
            });
            if (attack == held_.end()) return !require_attack;
            event.reverse_value = attack->velocity;
            std::move(attack + 1,held_.end(),attack);
            held_.resize(held_.size() - 1);
        } else if (kind == 11 && event.first >= 64 && event.first <= 69) {
            auto &previous = pedals_[channel][event.first - 64];
            event.reverse_value = previous;
            previous = event.second;
        }
        return true;
    }

    bool finish_note(uint64_t time,PhraseEvent &event) {
        if (held_.empty()) return false;
        const auto last = held_.back();
        event = {};
        event.time = time; event.status = uint8_t(0x80 | last.channel); event.first = last.pitch;
        return add(event);
    }

    bool finish_pedal(uint64_t time,PhraseEvent &event) {
        for (unsigned channel = 0; channel < 16; ++channel) {
            for (unsigned controller = 0; controller < 6; ++controller) {
                if (!pedals_[channel][controller]) continue;
                event = {};
                event.time = time; event.status = uint8_t(0xb0 | channel); event.first = uint8_t(64 + controller);
                return add(event);
            }
        }
        return false;
    }

    void clear() {
        held_.clear();
        std::memset(pedals_,0,sizeof(pedals_));
    }

    unsigned release_storage() {
        const bool allocated = held_.capacity() != 0;
        held_.release();
        return allocated;
    }

private:
    struct Attack { uint8_t channel, pitch, velocity; };
    CheckedArray<Attack> held_;
    uint8_t pedals_[16][6] = {};
};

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
        uint8_t link[4];
        PhraseRecord::write_value(link,sizeof(link),next);
        return index_->write(previous * PhraseRecord::slot_size + PhraseRecord::next_link,link,sizeof(link));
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
        uint8_t record[PhraseRecord::slot_size] = {};
        const uint8_t message[] = {event.status,event.first,event.second};
        PhraseRecord::write(record,PhraseRecord::file_tick_width,event.time,message);
        record[11] = event.reverse_value;
        record[12] = event.complete_sysex;
        PhraseRecord::write_value(record + 16,4,event.offset);
        PhraseRecord::write_value(record + 20,4,event.length);
        PhraseRecord::write_value(record + 24,4,event.previous);
        PhraseRecord::write_value(record + PhraseRecord::next_link,4,event.next);
        return position < UINT32_MAX / sizeof(record) && index.write(position * sizeof(record),record,sizeof(record));
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(midi_file_read_event)
#endif
    static bool read_event(MidiFile &index, uint32_t position, PhraseEvent &event) {
        event = {};
        uint8_t record[PhraseRecord::slot_size];
        if (position >= index.size() / sizeof(record) || !index.read(position * sizeof(record),record,sizeof(record))) return false;
        PhraseRecord::read(record,PhraseRecord::file_tick_width,event);
        event.reverse_value = record[11]; event.complete_sysex = record[12];
        event.offset = uint32_t(PhraseRecord::read_value(record + 16,4));
        event.length = uint32_t(PhraseRecord::read_value(record + 20,4));
        event.previous = uint32_t(PhraseRecord::read_value(record + 24,4));
        event.next = uint32_t(PhraseRecord::read_value(record + PhraseRecord::next_link,4));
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
        return grow(bytes_,byte_capacity + event_capacity * time_width())
            && grow(checkpoints_,((events + 31) / 32) * 4)
            && (!groups || grow(groups_,((groups + 7) / 8) * 8 * sizeof(Group)));
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(midi_phrase_capture)
#endif
    bool append(const Packet *packets, unsigned count, uint64_t time, unsigned terminal = 0, unsigned *first_row = nullptr) {
        if (index_) return false;
        const uint64_t tick = (time >> 8) + ((time & 255) >= 128 && time <= UINT64_MAX - 128);
        if (tick > UINT32_MAX && !wide_times_ && !widen_times()) return false;
        unsigned bytes = 0;
        for (unsigned i = 0; i < count; ++i) bytes += PhraseEvent::message_size(packets[i].bytes[0]);
        const unsigned width = time_width();
        if (!reserve(count_ + count + terminal,used_ - count_ * width + bytes + terminal * 3)
            || (count > 1 && !grow(groups_,((groups_count_ + 8) / 8) * 8 * sizeof(Group)))) return false;
        unsigned row = count_;
        while (row && PhraseRecord::read_value(bytes_.data + byte_offset(row - 1),width) > tick) --row;
        const unsigned offset = byte_offset(row);
        const unsigned total = bytes + count * width;
        const bool at_end = row == count_;
        if (!at_end) std::memmove(bytes_.data + offset + total,bytes_.data + offset,used_ - offset);
        auto *checkpoints = reinterpret_cast<uint32_t *>(checkpoints_.data);
        unsigned cursor = offset;
        for (unsigned i = 0; i < count; ++i) {
            if (at_end) {
                if (!((row + i) % 32)) checkpoints[(row + i) / 32] = cursor;
                last_offset_ = cursor;
            }
            PhraseRecord::write(bytes_.data + cursor,width,tick,packets[i].bytes);
            cursor += PhraseRecord::size(bytes_.data + cursor,width);
        }
        for (unsigned i = 0; i < groups_count_; ++i) if (groups()[i].first >= row) groups()[i].first += uint16_t(count);
        if (count > 1) {
            unsigned at = 0;
            while (at < groups_count_ && groups()[at].first < row) ++at;
            std::memmove(groups() + at + 1,groups() + at,(groups_count_ - at) * sizeof(Group));
            groups()[at] = {uint16_t(row),uint8_t(count),0}; ++groups_count_;
        }
        if (!(row % 32)) checkpoints[row / 32] = offset;
        count_ += count; used_ += total;
        if (!at_end) rebuild_checkpoints(row / 32);
        reverse_.clear();
        if (first_row) *first_row = row;
        return true;
    }
    bool event(unsigned row, PhraseEvent &event) const {
        if (row >= count_) return false;
        if (index_) return read_event(*index_, row, event);
        event = {};
        PhraseRecord::read(bytes_.data + byte_offset(row),time_width(),event);
        event.time <<= 8;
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
        PhraseReverseIndex index;
        for (unsigned i = 0; i < count_; ++i) {
            PhraseEvent event;
            if (!this->event(i,event) || !index.add(event,true)) return false;
            values.data[i] = event.reverse_value;
        }
        reverse_.swap(values); return true;
    }
    void release_reverse() { reverse_.clear(); }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(compact_loop_trim)
#endif
    bool trim() {
        return bytes_.resize(used_)
            && groups_.resize(groups_count_ * sizeof(Group)) && checkpoints_.resize(((count_ + 31) / 32) * 4);
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(midi_phrase_clear)
#endif
    void clear() {
        bytes_.clear(); groups_.clear(); checkpoints_.clear(); reverse_.clear();
        count_ = used_ = groups_count_ = last_offset_ = 0; length = 0;
        index_ = nullptr;
        time_base_ = PhraseTimeBase::beats;
        wide_times_ = false;
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(midi_phrase_swap)
#endif
    void swap(MidiPhrase &other) {
        bytes_.swap(other.bytes_); groups_.swap(other.groups_);
        checkpoints_.swap(other.checkpoints_); reverse_.swap(other.reverse_);
        std::swap(count_,other.count_); std::swap(used_,other.used_); std::swap(groups_count_,other.groups_count_); std::swap(length,other.length);
        std::swap(last_offset_,other.last_offset_);
        std::swap(index_,other.index_); std::swap(time_base_,other.time_base_);
        std::swap(wide_times_,other.wide_times_);
    }
    unsigned count() const { return count_; }
    unsigned payload_bytes() const { return used_; }
    unsigned storage_bytes() const {
        unsigned bytes = 0;
        for (const auto *buffer : {&bytes_,&groups_,&checkpoints_,&reverse_})
            bytes += unsigned(memory_allocation_charge(buffer->data,buffer->size));
        return bytes;
    }
    uint64_t length = 0;
private:
    MidiFile *index_ = nullptr;
    PhraseTimeBase time_base_ = PhraseTimeBase::beats;
    bool wide_times_ = false;
    // Sparse checkpoints bound random access to at most 31 message lengths.
    MemoryBuffer bytes_, groups_, checkpoints_, reverse_;
    unsigned count_ = 0, used_ = 0, groups_count_ = 0, last_offset_ = 0;
    unsigned time_width() const { return wide_times_ ? sizeof(uint64_t) : sizeof(uint32_t); }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(midi_phrase_widen_times)
#endif
    bool widen_times() {
        MemoryBuffer expanded;
        if (!expanded.resize(bytes_.size + count_ * 4)) return false;
        unsigned source = 0, target = 0;
        for (unsigned row = 0; row < count_; ++row) {
            const auto *record = bytes_.data + source;
            PhraseRecord::write(expanded.data + target,8,PhraseRecord::read_value(record,4),record + 4);
            source += PhraseRecord::size(record,4);
            target += PhraseRecord::size(expanded.data + target,8);
        }
        bytes_.swap(expanded);
        used_ = target;
        wide_times_ = true;
        rebuild_checkpoints(0);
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
        if (row + 1 == count_) return last_offset_;
        const auto *checkpoints = reinterpret_cast<const uint32_t *>(checkpoints_.data);
        unsigned first = row / 32 * 32, offset = checkpoints[first / 32];
        const unsigned width = time_width();
        for (unsigned i = first; i < row; ++i) offset += PhraseRecord::size(bytes_.data + offset,width);
        return offset;
    }
    void rebuild_checkpoints(unsigned block) {
        auto *checkpoints = reinterpret_cast<uint32_t *>(checkpoints_.data);
        unsigned first = block * 32, offset = first ? checkpoints[block] : 0;
        const unsigned width = time_width();
        for (unsigned i = first; i < count_; ++i) {
            if (!(i % 32)) checkpoints[i / 32] = offset;
            last_offset_ = offset;
            offset += PhraseRecord::size(bytes_.data + offset,width);
        }
    }
};

} // namespace cntrl::midi
