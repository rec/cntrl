#pragma once
#include "midi_file.h"
#include <cstring>

namespace cntrl::midi {
// A read-only SMF view is used only for explicit Save. It streams conversion
// without retaining a second copy of the phrase in file representation.
class CompactLoopSmf final : public MidiFile {
public:
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(compact_loop_smf_bind)
#endif
    void bind(const MidiPhrase &loop) {
        loop_ = &loop; size_ = 29; uint64_t previous = 0;
        for (unsigned i = 0; i < loop.count(); ++i) {
            PhraseEvent event; loop.event(i,event);
            uint64_t now = ticks(event.time);
            size_ += variable_size(now - previous) + (event.status >> 4 == 12 || event.status >> 4 == 13 ? 2 : 3); previous = now;
        }
        size_ += variable_size(ticks(loop.length) - previous) + 3;
        reset();
    }
    uint32_t size() const override { return size_; }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(compact_loop_smf_read)
#endif
    bool read(uint32_t offset, uint8_t *data, unsigned count) override {
        if (!loop_ || offset > size_ || count > size_ - offset) return false;
        if (offset < offset_) reset();
        while (count) {
            if (offset >= offset_ + part_size_) { if (!next()) return false; continue; }
            unsigned start = offset - offset_, n = std::min(count,part_size_ - start);
            std::memcpy(data,part_ + start,n); data += n; offset += n; count -= n;
        }
        return true;
    }
    bool write(uint32_t, const uint8_t *, unsigned) override { return false; }
    bool sync() override { return true; }
private:
    const MidiPhrase *loop_ = nullptr;
    unsigned size_ = 0, row_ = 0, offset_ = 0, part_size_ = 0;
    uint64_t previous_ = 0;
    uint8_t part_[32] = {};
    static uint64_t ticks(uint64_t time) { return time / MidiPhrase::beat * 3840 + (time % MidiPhrase::beat * 3840 + MidiPhrase::beat - 1) / MidiPhrase::beat; }
    static unsigned variable_size(uint64_t value) { unsigned size = 1; while (value >>= 7) ++size; return size; }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(compact_loop_smf_variable)
#endif
    static unsigned variable(uint8_t *data, uint64_t value) {
        unsigned size = variable_size(value);
        for (unsigned i = 0; i < size; ++i) data[i] = uint8_t((value >> (7 * (size - i - 1))) & 127) | uint8_t(i + 1 < size ? 128 : 0);
        return size;
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(compact_loop_smf_reset)
#endif
    void reset() {
        const uint8_t header[] = {'M','T','h','d',0,0,0,6,0,0,0,1,15,0,'M','T','r','k',0,0,0,0,0,255,81,3,7,161,32};
        std::memcpy(part_,header,sizeof(header));
        unsigned track = size_ - 22;
        for (unsigned i = 0; i < 4; ++i) part_[18 + i] = uint8_t(track >> (24 - i * 8));
        row_ = offset_ = 0; previous_ = 0; part_size_ = sizeof(header);
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(compact_loop_smf_next)
#endif
    bool next() {
        offset_ += part_size_; part_size_ = 0;
        if (row_ < loop_->count()) {
            PhraseEvent event; if (!loop_->event(row_++,event)) return false;
            uint64_t now = ticks(event.time);
            part_size_ = variable(part_,now - previous_); previous_ = now;
            part_[part_size_++] = event.status; part_[part_size_++] = event.first;
            if (event.status >> 4 != 12 && event.status >> 4 != 13) part_[part_size_++] = event.second;
        } else if (row_ == loop_->count()) {
            ++row_; part_size_ = variable(part_,ticks(loop_->length) - previous_);
            part_[part_size_++] = 255; part_[part_size_++] = 47; part_[part_size_++] = 0;
        } else return false;
        return true;
    }
};

class CompactLoopPlayback {
public:
    bool bind(MidiPhrase &loop, bool reverse, PlaybackTransform transform = {}) {
        if (reverse && !loop.prepare_reverse()) return false;
        if (!reverse) loop.release_reverse();
        loop_ = &loop; reverse_ = reverse; transform_ = transform; rewind(); return true;
    }
    void rewind() { std::fill(std::begin(positions_),std::end(positions_),0); }
    void release(Sink &sink, unsigned outputs = 0xffff) {
        for (unsigned i = 0; i < 16; ++i) if (outputs & (1u << i)) {
            if (tokens_[i]) sink.abandon_group(i,tokens_[i]);
            tokens_[i] = 0;
        }
    }
    bool done(unsigned output) const { return !loop_ || positions_[output] >= loop_->count(); }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(compact_loop_playback_finish)
#endif
    bool finish(unsigned output, Sink &sink) {
        if (!loop_) return true;
        for (unsigned row = positions_[output]; row < loop_->count(); ++row) {
            PhraseEvent event; if (!at(row,event)) return false;
            Packet packet{uint8_t(event.status >> 4),{event.status,event.first,event.second}};
            if (!transform_.apply(packet)) continue;
            unsigned kind = event.status >> 4;
            if (event.time < loop_->length && kind != 8 && !(kind == 9 && !event.second)
                && !(kind == 11 && event.first >= 64 && event.first <= 69 && event.second < 64)) return false;
        }
        poll(loop_->length,1u << output,sink); return done(output);
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(compact_loop_playback_poll)
#endif
    void poll(uint64_t time, unsigned outputs, Sink &sink) {
        if (!loop_) return;
        unsigned blocked = 0;
        for (unsigned work = 0; work < 64;) {
            bool progress = false;
            for (unsigned output = 0; output < 16 && work < 64; ++output) if ((outputs & ~blocked) & (1u << output)) {
                ++work; auto &row = positions_[output];
                if (row == loop_->count()) { blocked |= 1u << output; continue; }
                PhraseEvent event;
                if (!at(row,event) || event.time > time) { blocked |= 1u << output; continue; }
                Packet packet{uint8_t(event.status >> 4),{event.status,event.first,event.second}};
                if (!transform_.apply(packet)) { ++row; progress = true; continue; }
                bool accepted = false;
                if (!event.previous) accepted = sink.submit_loop(output,packet);
                else {
                    unsigned first = event.previous - 1, end = event.next - 1;
                    PhraseEvent a, b;
                    if (!at(first,a) || !at(first + 1,b)) return;
                    Parameter parameter; parameter.channel = packet.bytes[0] & 15;
                    parameter.kind = end - first == 2 ? Parameter::cc14 : a.first == 99 ? (end - first == 5 ? Parameter::nrpn7 : Parameter::nrpn14) : Parameter::rpn14;
                    parameter.address = uint16_t(end - first == 2 ? a.first : a.second * 128 + b.second);
                    auto &token = tokens_[output];
                    if (!token) token = (uint64_t(1) << 63) | ++serial_;
                    accepted = sink.submit_group(output,packet,parameter,token,row == first,row + 1 == end,0);
                    if (accepted && row + 1 == end) token = 0;
                }
                if (accepted) { ++row; progress = true; } else blocked |= 1u << output;
            }
            if (!progress) break;
        }
    }
private:
    MidiPhrase *loop_ = nullptr;
    bool reverse_ = false;
    PlaybackTransform transform_;
    unsigned positions_[16] = {};
    uint64_t tokens_[16] = {}, serial_ = 0;
    bool at(unsigned row, PhraseEvent &event) const { return reverse_ ? loop_->reversed(row,event) : loop_->event(row,event); }
};
}
