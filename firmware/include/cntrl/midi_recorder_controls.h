#pragma once
#include "midi_files.h"
#include "patch_executor.h"

namespace cntrl {
class MidiRecorderControls : public CheckedHeapAllocation {
    using Loop = midi::MidiLooper;
    using Files = midi::MidiFiles;
public:
    explicit MidiRecorderControls(const uint8_t *settings) : settings_(settings) {}
    unsigned size() const { return settings_[0]; }
    unsigned mask = 0;
    unsigned count = 0;

    const uint8_t *gesture(unsigned slot) const {
        if (slot != (size() == 1 ? 0u : 1u) || size() >= 3) return nullptr;
        return (size() == 1 ? single_ : held_).data();
    }

#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(midi_recorder_press)
#endif
    void press(unsigned slot, unsigned event, PatchOutputs &out) {
        auto *files = out.midi_scene_files();
        if (!files) return;
        error_ = nullptr;
        if (menu_ != Menu::closed) {
            if (event == 2 || (event == 0 && slot == 2)) {
                directory_.reset(); menu_ = Menu::closed; return;
            }
            if (event == 0 && slot == 0) { advance(*files); return; }
            if ((size() == 1 && event == 4) || (slot == 1 && event == 0)) select(*files, out);
            return;
        }
        if (event == 2 || (event == 0 && slot == 2)) { menu_ = Menu::commands; item_ = 0; return; }
        if (event == 4 || (event == 0 && slot == 1)) { secondary(*files, out); return; }
        if (event != 0) return;
        if (slot == 0) {
            if (job_ == Job::loop) {
                const auto state = files->looper.state();
                loop_action(*files, out, state == Loop::State::recording || state == Loop::State::overdubbing ? 8 : 0);
            }
            else if (job_ == Job::record) record(*files, out);
            else play(*files, out, false);
        } else if (job_ == Job::loop) {
            constexpr unsigned actions[] = {2, 7, 4};
            loop_action(*files, out, actions[slot - 3]);
        }
    }

#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(midi_recorder_caption)
#endif
    const char *caption(unsigned slot, const Files &files) const {
        if (menu_ != Menu::closed) {
            if (!slot) return size() == 1 ? "Next / Select" : "Next";
            if (slot == 1) return "Select";
            return slot == 2 ? "Done" : "";
        }
        if (slot == 2) return "Commands";
        if (slot >= 3) {
            constexpr const char *labels[] = {"Undo overdub", "Toggle direction", "Save loop"};
            return labels[slot - 3];
        }
        if (job_ == Job::record)
            return slot ? "Play latest"
                : (files.recorder.active() ? "Finish file" : "Record file");
        if (job_ == Job::play)
            return slot ? "Record file"
                : (own_playing(files) ? "Stop file" : arp_file_ ? "Arpeggiate file" : "Play file");
        auto state = files.looper.state();
        if (slot && files.arp_source() == Files::ArpSource::loop) return "Stop Mono Arp";
        if (slot) return state == Loop::State::empty || state == Loop::State::stopped ? "Play loop" : "Stop loop";
        if (state == Loop::State::recording) return "Finish take";
        if (state == Loop::State::overdubbing) return "Finish overdub";
        return files.looper.length() ? "Overdub" : "Record loop";
    }
    bool dimmed(unsigned slot, const Files &files) const {
        if (menu_ != Menu::closed || slot == 2) return false;
        if (slot >= 3) return job_ != Job::loop;
        if (job_ == Job::record) return slot == 1 && files.recorder.active();
        if (job_ == Job::play) return slot == 1 && (files.player.active() || files.recorder.active());
        return false;
    }
    static unsigned loop_state(const Files &files) {
        return files.storage_busy() && files.looper.state() != Loop::State::loading
            ? unsigned(Loop::State::loading) + 1 : unsigned(files.looper.state());
    }
    static unsigned recording_state(const Files &files) {
        if (files.looper.file_transport_busy()) return 0;
        return files.recorder.failed() ? 2 : files.recorder.active() ? 1 : 0;
    }
    static const char *loop_status(const Files &files) {
        constexpr const char *states[] = {"Empty", "Waiting for beat", "Recording", "Closing",
            "Playing", "Waiting for overdub", "Overdubbing", "Preparing", "Stopped",
            "Waiting for loop", "Undo pending", "Loading", "Saving"};
        static_assert(std::size(states) == looper_state_count);
        return states[loop_state(files)];
    }
    static const char *recording_status(const Files &files) {
        constexpr const char *states[] = {"Ready", "Recording", "Recording failed"};
        static_assert(std::size(states) == recorder_state_count);
        return states[recording_state(files)];
    }

#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(midi_recorder_status)
#endif
    void status(char *text, unsigned capacity, unsigned window, Files &files,
                PatchOutputs &out, uint32_t now) const {
        if (window == 0) {
            const char *error = error_;
            const char *label = nullptr;
            if (menu_ == Menu::commands) label = item_ == file_timing
                ? (arp_file_ ? "Use original timing" : "Use Mono Arp") : commands_[item_];
            else if (menu_ == Menu::confirm) {
                if (!item_) label = "Cancel";
                else if (confirmation_ == 3) label = "Clear loop?";
                else { std::snprintf(text, capacity, "Load %.50s?", candidate_); return; }
            } else if (menu_ == Menu::files) {
                label = item_ == 0 ? "Done" : item_ == 1 ? "Latest" : candidate_;
            } else if (files.arp_source() != Files::ArpSource::none) {
                label = files.arp_preparing() ? "Preparing Mono Arp" : "Mono Arp";
            } else if (job_ == Job::loop) {
                label = loop_status(files);
                if (!error) error = files.arp_error() ? files.arp_error() : loop_error(files.looper.error());
            } else if (job_ == Job::record) {
                label = files.recorder.active() ? "Recording" : "Ready";
                if (files.recorder.failed()) error = "Recording failed";
            } else {
                label = own_playing(files) ? (files.player.status() == midi::MidiFilePlayer::Status::indexing
                    ? "Preparing" : "Playing") : "Ready";
                if (files.player.owner() == Files::recorder_player_owner
                    && files.player.status() == midi::MidiFilePlayer::Status::failed) error = "Playback failed";
                if (!error && arp_file_) error = files.arp_error();
            }
            if (menu_ != Menu::closed || error) std::snprintf(text, capacity, "%s", error ? error : label);
            else std::snprintf(text, capacity, "%s: %s", job_ == Job::loop ? "Loop" : job_ == Job::record ? "Record" : "Play", label);
        } else if (job_ == Job::loop) {
            if (window == 1) std::snprintf(text, capacity, "%s  Beat %u", files.looper.backward() ? "Backward" : "Forward", unsigned(out.midi_scene_beat() >> 32) + 1);
            else if (files.looper.direction_pending()) std::snprintf(text, capacity, "Direction pending");
            else if (files.looper.state() == Loop::State::overdub_armed) std::snprintf(text, capacity, "Overdub pending");
            else if (files.looper.state() == Loop::State::armed || files.looper.state() == Loop::State::launching) std::snprintf(text, capacity, "Beat pending");
        } else if (job_ == Job::record) {
            if (window == 1) std::snprintf(text, capacity, "%s", files.recording_name());
            else if (files.recorder.active()) std::snprintf(text, capacity, "%u s", files.recording_seconds(now * 1000));
        } else if (window == 1) {
            const char *name = own_playing(files) ? files.playing_name() : filename(files);
            if (own_playing(files)) std::snprintf(text, capacity, "%.48s  #%u", name, files.player.pass());
            else std::snprintf(text, capacity, "%s", *name ? name : "Latest");
        } else if (own_playing(files)) {
            std::snprintf(text, capacity, "%llu s", static_cast<unsigned long long>(files.player.elapsed_seconds()));
        }
    }

private:
    enum class Job { loop, record, play };
    enum class Menu { closed, commands, files, confirm };
    const uint8_t *settings_;
    Job job_ = Job::loop;
    Menu menu_ = Menu::closed;
    unsigned item_ = 0, confirmation_ = 0;
    char candidate_[96] = {}, selected_[96] = {};
    std::unique_ptr<files::Directory> directory_;
    bool selected_file_ = false;
    bool arp_file_ = false;
    const char *error_ = nullptr;

    static constexpr auto gesture_settings(bool twice) {
        std::array<uint8_t, gesture_record_size> settings{};
        for (unsigned i = 0; i < gesture_debounce_offset; ++i) settings[i] = 255;
        settings[2] = 0;
        if (twice) settings[6] = 0;
        settings[gesture_debounce_offset] = 20;
        settings[gesture_debounce_offset + 2] = 500 & 255;
        settings[gesture_debounce_offset + 3] = 500 >> 8;
        settings[gesture_debounce_offset + 4] = 300 & 255;
        settings[gesture_debounce_offset + 5] = 300 >> 8;
        return settings;
    }
    static const std::array<uint8_t, gesture_record_size> single_, held_;
    static constexpr unsigned file_timing = 12, arp_loop = 13;
    static constexpr const char *commands_[] = {
        "Done", "Loop", "Record file", "Play file", "Select MIDI file", "Record / overdub",
        "Play / stop loop", "Undo overdub", "Toggle direction", "Save loop", "Clear loop", "Load loop",
        "Use Mono Arp", "Arpeggiate loop"
    };

    static bool own_playing(const Files &files) {
        return files.arp_source() == Files::ArpSource::file
            || (files.player.owner() == Files::recorder_player_owner && files.player.active());
    }
    const char *selection() const {
        return selected_file_ ? selected_ : reinterpret_cast<const char *>(settings_ + 2);
    }
    const char *filename(const Files &files) const { return *selection() ? selection() : files.latest(); }
    static const char *loop_error(Loop::Error error) {
        constexpr const char *messages[] = {nullptr, "Busy", "Start MIDI clock", "Loop capacity",
            "Loop memory", "Missed beat", "MIDI output lost", "Loop file failed", "MIDI input lost"};
        return messages[unsigned(error)];
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(midi_recorder_menu_advance)
#endif
    void advance(Files &files) {
        if (menu_ == Menu::commands) item_ = (item_ + 1) % std::size(commands_);
        else if (menu_ == Menu::confirm) item_ ^= 1;
        else if (item_ == 0) item_ = 1;
        else {
            if (item_ == 1) directory_ = files.browse();
            if (directory_ && files.next_file(*directory_, candidate_)) item_ = 2;
            else {
                if (!directory_ || directory_->failed()) error_ = "Cannot list MIDI files";
                directory_.reset();
                item_ = 0;
            }
        }
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(midi_recorder_menu_select)
#endif
    void select(Files &files, PatchOutputs &out) {
        const auto menu = menu_;
        menu_ = Menu::closed;
        if (menu == Menu::files) {
            if (item_) { selected_file_ = true; std::strcpy(selected_, item_ == 1 ? "" : candidate_); }
            directory_.reset();
        } else if (menu == Menu::confirm) {
            if (item_) loop_action(files, out, confirmation_, candidate_);
        } else if (item_ >= 1 && item_ <= 3) job_ = Job(item_ - 1);
        else if (item_ == 4) { menu_ = Menu::files; item_ = 0; }
        else if (item_ == file_timing) {
            if (own_playing(files)) error_ = "Stop file first";
            else { arp_file_ = !arp_file_; job_ = Job::play; }
        } else if (item_ == arp_loop) {
            job_ = Job::loop;
            if (files.arp_source() == Files::ArpSource::loop) files.stop_arpeggio();
            else if (!files.start_arpeggio(Files::ArpSource::loop,"")) error_ = files.arp_error();
        } else if (item_ >= 5) {
            constexpr unsigned actions[] = {0, 1, 2, 7, 4, 3, 5};
            const unsigned action = actions[item_ - 5];
            if (action == 3 || action == 5) {
                if (action == 5) {
                    if (!*filename(files)) { error_ = "No MIDI file selected"; return; }
                    std::strcpy(candidate_, filename(files));
                }
                confirmation_ = action; menu_ = Menu::confirm; item_ = 0;
            } else loop_action(files, out, action);
        }
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(midi_recorder_loop_action)
#endif
    void loop_action(Files &files, PatchOutputs &out, unsigned action, const char *name = "") {
        if (action == 1 && files.arp_source() == Files::ArpSource::loop) { files.stop_arpeggio(); return; }
        if (files.arp_busy() || files.recorder.active() || (!files.looper.file_transport_busy() && (files.player.active() || files.player.cleaning()))) {
            error_ = "Busy"; return;
        }
        if (!out.looper_action(action, name)) {
            error_ = loop_error(files.looper.error());
            if (!error_) error_ = action == 5 ? "Cannot load MIDI file" : "Loop command unavailable";
        }
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(midi_recorder_record)
#endif
    bool record(Files &files, PatchOutputs &out) {
        if (files.arp_busy() || files.looper.file_transport_busy() || files.storage_busy() || files.player.active() || files.player.cleaning()) {
            error_ = "Busy"; return false;
        }
        if (files.recorder.active() ? out.finish_midi_file()
            : out.record_midi_scene({u16(settings_ + 122), u16(settings_ + 124)})) return true;
        error_ = "Recording failed"; return false;
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(midi_recorder_play)
#endif
    bool play(Files &files, PatchOutputs &out, bool latest) {
        if (!latest && own_playing(files)) {
            if (files.arp_source() == Files::ArpSource::file) files.stop_arpeggio();
            else files.player.cancel();
            return true;
        }
        if (files.arp_busy() || files.looper.file_transport_busy() || files.storage_busy() || files.recorder.active()
            || files.player.active() || files.player.cleaning()) { error_ = "Busy"; return false; }
        midi::PlayMidiFilePatch settings;
        std::strcpy(settings.filename, latest ? "" : selection());
        const uint8_t *p = settings_ + 2;
        settings.playback_flags(p[118]); settings.transpose = int8_t(p[119]);
        if (arp_file_) {
            if (!files.start_arpeggio(Files::ArpSource::file,settings.filename,{settings.transpose,settings.output_channel},settings.reverse)) {
                error_ = files.arp_error(); return false;
            }
            if (latest) { selected_file_ = true; selected_[0] = 0; }
            return true;
        }
        settings.outputs = u16(p + 96); settings.loops = u32(p + 98);
        settings.pre_delay = u32(p + 102); settings.post_delay = u32(p + 106);
        std::memcpy(&settings.speed, p + 110, 8);
        if (out.play_midi_file(Files::recorder_player_owner, settings)) {
            if (latest) { selected_file_ = true; selected_[0] = 0; }
            return true;
        }
        error_ = "Cannot play MIDI file"; return false;
    }
    void secondary(Files &files, PatchOutputs &out) {
        if (job_ == Job::loop) loop_action(files, out, 1);
        else if (job_ == Job::record) { if (play(files, out, true)) job_ = Job::play; }
        else if (files.recorder.active()) error_ = "Busy";
        else if (record(files, out)) job_ = Job::record;
    }
};

inline constexpr std::array<uint8_t, gesture_record_size> MidiRecorderControls::single_ = gesture_settings(true);
inline constexpr std::array<uint8_t, gesture_record_size> MidiRecorderControls::held_ = gesture_settings(false);
} // namespace cntrl
