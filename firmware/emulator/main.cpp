#define CNTRL_SWITCHES 1
#define CNTRL_PANIC 1
#define CNTRL_CABLE_TEST 1
#define CNTRL_ORIGINAL_FIRMWARE 0
#include "target_capabilities.h"
#include "fonts.h"
#include "protocol.h"
#include <cntrl/host/filesystem.h>
#include <cntrl/setup_files.h>
#include <cntrl/bundled_storage.h>
#include <cntrl/global_commands.h>
#include <cntrl/state_history.h>
#include <cntrl/ui/languages.h>
#include <cntrl/slot_storage.h>
#include <cntrl/ui/application_hardware.h>
#include <cntrl/ui/page_host.h>
#include <cntrl/startup_counter.h>
#include <cntrl/ui/input.h>
#include <cntrl/ui/song_sources.h>
#include <cntrl/ui/font_storage.h>
#include <cntrl/midi_runtime.h>
#include <cntrl/cable_test.h>
#include <cntrl/panic.h>
#include <cntrl/expression_pedals.h>
#include <cntrl/auxiliary_switches.h>
#include <cntrl/asset_storage.h>
#include <cntrl/animation/session.h>
#include <cntrl/runtime.h>
#include <deque>
#include <fstream>
#include <iterator>
#include <memory>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif

namespace cntrl::emulator {
class Display final : public ui::Display {
public:
    unsigned count() const override { return target::display_count; }
    ui::Viewport viewport(unsigned index) const override { return target::viewports[index]; }
    void poll() override {}
    bool ready() const override { return true; }
    bool failed() override { return false; }
    bool priority_due() const override { return false; }
    bool submit(unsigned screen, unsigned x, unsigned y, unsigned width, unsigned height, const uint8_t *pixels) override {
        // Keep each protocol frame bounded even for unusually tall viewports.
        for (unsigned first = 0; first < height;) {
            unsigned rows = std::min(height - first,(65536u - 11) / (2 * width));
            if (!rows) return false;
            std::vector<uint8_t> bytes{1};
            for (unsigned value : {screen,x,y + first,width,rows}) integer(bytes,value,2);
            for (unsigned column = 0; column < width; ++column) {
                auto *begin = pixels + 2 * (column * height + first);
                bytes.insert(bytes.end(),begin,begin + 2 * rows);
            }
            frame(bytes); first += rows;
        }
        return true;
    }
};

class MovieDisplay final : public animation::Output {
public:
    explicit MovieDisplay(Display &display) : display_(display) {}
    bool begin(unsigned width,unsigned height,unsigned streams) override {
        if (streams != target::animation_stream_count) { error("Movie stream count does not match execution target"); return false; }
        for (unsigned i = 0; i < display_.count(); ++i) {
            const auto viewport = display_.viewport(i);
            if (viewport.width != width || viewport.height != height) { error("Movie geometry does not match execution target"); return false; }
        }
        return true;
    }
    bool ready() const override { return display_.ready(); }
    bool pixels(unsigned stream,unsigned x,unsigned y,const uint8_t *data,unsigned count) override {
        for (unsigned screen = 0; screen < display_.count(); ++screen)
            if (target::animation_display_streams[screen] == stream && !display_.submit(screen,x,y,count,1,data)) return false;
        return true;
    }
private:
    Display &display_;
};

class Board : public ui::ApplicationHardware<Board>, public Replies, public animation::Replies, public KeyboardSink, public PanicOutputs,
              public midi::Sink, public PatchOutputs, public PatchSources,
              public ui::ApplicationServices, public SongResolver, public SongCapture {
public:
    ui::Application *app = nullptr;
    Documents *documents = nullptr;
    GlobalCommands *globals = nullptr;
    GlobalSettings *global_store = nullptr;
    ui::Languages *languages = nullptr;
    LanguagePreparation prepare_language(const char *tag) override { return languages->prepare(tag); }
    void finish_language(bool commit) override {
        if (commit) host->invalidate_language();
        languages->finish(commit);
        if (commit) { app->language_changed(); host->language_changed(); switches->language_changed(); }
    }
    bool capture_corrections = false;
    std::string requested_language;
    bool request_language(const char *tag) override {
        if (!capture_corrections || !std::strcmp(tag, languages->current()))
            return globals->request_language(tag);
        requested_language = tag;
        return true;
    }
    bool language_change_pending() const override { return globals->language_pending(); }
    bool language_available(const char *tag) const override { return languages->available(tag); }
    const char *current_language() const override { return languages->current(); }
    unsigned language_count() const override { return languages->count(); }
    const char *language_tag(unsigned index) const override { return languages->tag(index); }
    const char *language_name(unsigned index) const override { return languages->name(index); }
    const GlobalSettings::Values *global_values() const override { return global_store ? &global_store->values() : nullptr; }
    bool global_setting(unsigned field, uint32_t value, bool clear) override { return globals && globals->request(field, value, clear); }
    bool global_settings_busy() override {
        const auto loop = files->looper.state(); auto &streams = midi_runtime.streams();
        bool claims = false; each_source([&](unsigned) { claims = true; });
        return claims || !output_idle() || files->storage_busy() || files->player.active() || files->player.cleaning()
            || files->recorder.active() || files->looper.unsaved()
            || (loop != midi::MidiLooper::State::empty && loop != midi::MidiLooper::State::stopped)
            || midi_runtime.arpeggiator.state() != midi::MidiArpeggiator::State::stopped || host->pages_.generator.running()
            || streams.pending() || streams.voices() || streams.recovery() || streams.clock_outputs() || streams.lfo_status().running;
    }
    ui::PageHost<Board> *host = nullptr;
    midi::MidiFiles *files = nullptr;
    StartupCounter startup_counter;
    Switches *switches = nullptr;
    ui::SongSources *song_sources = nullptr;
    ExpressionPedals *expression = nullptr;
    font_assets::Storage *font_storage = nullptr;
    const ui::Fonts *fonts = nullptr;
    StoredPatchSources *sources = nullptr;
    animation::Session *animation = nullptr;
    animation::Player *movie_player = nullptr;
    uint64_t time = 0;
    uint64_t accepted_packets = 0;
    bool firmware_exited = false, stock_pending = false;
    BootFirmware simulated_boot_firmware = BootFirmware::cntrl;
    uint8_t held = 0;
    unsigned blocked = 0, connected = 0xffff;
    std::array<uint64_t,16> generations{};
    uint8_t modes[4] = {};
    uint16_t readings[4] = {};
    uint8_t contacts[4] = {};
    ui::RuntimeState runtime;
    midi::Runtime midi_runtime;
    midi::Bridge bridge{target::midi_connections};
    CableTest cable_test{*this,target::cable_connections,target::cable_connections.count};
    Panic panic{*this,*this};
    bool panic_owns_midi = false;
    void leave_panic() {
        panic.leave();
        if (panic_owns_midi) bridge.configure(runtime.interface);
        panic_owns_midi = false;
    }
    bool transmit(const char *output,const uint8_t *bytes) override {
        const auto *connection = midi_outputs().find(output);
        return connection && submit(connection->route,{uint8_t(bytes[0] >> 4),{bytes[0],bytes[1],bytes[2]}});
    }
    void leave_cable_test() {
        if (cable_test.enabled()) bridge.configure(runtime.interface);
        cable_test.leave();
    }
    std::vector<std::deque<midi::InputEvent>> incoming = std::vector<std::deque<midi::InputEvent>>(target::endpoints.size());
    ui::PageHost<Board> &page_host() { return *host; }
    uint32_t microseconds() const { return uint32_t(time); }
    uint32_t milliseconds() const { return uint32_t(time / 1000); }
    uint32_t application_time() const override { return milliseconds(); }
    bool tap_clock() override { host->pages_.tap_clock(milliseconds()); return true; }
    unsigned display_tempo() const override { return host->pages_.display_tempo(); }
    unsigned input_count() const override { return target::button_count; }
    const char *input_label(unsigned i) const override { return i < target::button_count ? target::button_labels[i] : ""; }
    const char *input_id(unsigned i) const override { return i < target::button_count ? target::button_ids[i] : ""; }
    unsigned control_input(ControlRole role) const override {
        const auto &c = target::controls;
        const unsigned indices[] = {c.previous,c.next,c.confirm,c.previous_section,c.next_section,c.back}; return indices[unsigned(role)];
    }
    const char *control_label(ControlRole role) const override { return input_label(control_input(role)); }
    unsigned display_count() const override { return target::display_count; }
    unsigned display_pixels() const override { return ui::count_display_pixels(target::viewports); }
    const char *display_id(unsigned i) const override { return target::display_ids[i]; }
    unsigned display_width() const override { return target::viewports[0].width; }
    unsigned display_height() const override { return target::viewports[0].height; }
    unsigned memory_capacity() const override { return target::memory_capacity; }
    unsigned memory_runtime() const override { return target::memory_runtime; }
    unsigned switch_capacity() const override { return target::max_switches; }
    bool prepare_pages(const Document &d) override {
        if (!host->prepare_display(d)) return false;
        if (!app->prepare_pages(d)) return false;
        if (!midi_runtime.streams().prepare_load(d.midi_streams(),d.midi_streams_size(),midi_outputs(),d.nodes(),time)) {
            app->finish_pages(false); return false;
        }
        if (!midi_runtime.prepare_arpeggiator_configuration(d.arpeggiator_settings(),*this,midi_outputs())) {
            midi_runtime.streams().finish_load(false); app->finish_pages(false); return false;
        }
        return true;
    }
    void finish_pages(bool commit) override { host->finish_display(commit); midi_runtime.streams().finish_load(commit); midi_runtime.finish_arpeggiator_configuration(commit); app->finish_pages(commit); midi_runtime.finish_setup_change(commit); }
    midi::Outputs midi_outputs() const override { return target::midi_connections; }
    bool supports(const char *name) const override { auto *endpoint = midi_outputs().find(name); return endpoint && endpoint->output; }
    bool available(const char *name) const override {
        const auto *endpoint = midi_outputs().find(name);
        return endpoint && endpoint->output && (connected & (1u << endpoint->route))
            && (endpoint->port == midi::no_port || midi::midi_output(port_mode(endpoint->port)));
    }
    bool supports_font(unsigned face,unsigned size) const override;
    bool supports_font_asset(uint32_t asset,unsigned size) const override { return font_storage && font_storage->supports(asset,size); }
    bool begin_fonts(unsigned count) override { return font_assets::cache.begin(count); }
    bool stage_font(uint32_t asset,unsigned size) override { return font_storage && font_storage->stage(asset,size); }
    void finish_fonts(bool commit) override { font_assets::cache.finish(commit); }
    bool supports_keyboard() const override { return target::supports_keyboard; }
    bool supports_function(unsigned function) const override { return function == 1 && target::supports_stock_firmware; }
    BootFirmware boot_firmware() const override {
        return target::supports_stock_firmware ? simulated_boot_firmware : BootFirmware::unavailable;
    }
    const char *save_boot_firmware(BootFirmware firmware) override {
        if (firmware_exited || stock_pending || documents->busy() || app->patch_pending() || !output_idle()) return "busy";
        simulated_boot_firmware = firmware;
        std::vector<uint8_t> bytes{16}; integer(bytes,time,8);
        bytes.push_back(firmware == BootFirmware::stock); frame(bytes);
        return nullptr;
    }
    bool keyboard_connected() const { return supports_keyboard() && !firmware_exited; }
    bool keyboard_report(const KeyboardReport &report) override {
        if (firmware_exited) return false;
        std::vector<uint8_t> bytes{6}; integer(bytes,time,8);
        bytes.push_back(report.modifiers); bytes.push_back(0);
        bytes.insert(bytes.end(),report.keys,report.keys + 6); frame(bytes); return true;
    }
    bool supports_trs_mode(unsigned port,midi::TrsMode mode) const override {
        return port < target::port_count && unsigned(mode) <= unsigned(midi::TrsMode::aux) && (target::trs_mode_masks[port] & (1u << unsigned(mode)));
    }
    bool supports_relay(const char *name) const override { for (const char *relay : target::relay_names) if (!std::strcmp(name,relay)) return true; return false; }
    bool relay_write(const char *name,bool engaged) override {
        if (firmware_exited || !supports_relay(name)) return false;
        std::vector<uint8_t> bytes{4,uint8_t(engaged)}; bytes.insert(bytes.end(),name,name + std::strlen(name)); frame(bytes); return true;
    }
    midi::TrsMode port_mode(unsigned port) const { return port < 4 ? midi::TrsMode(modes[port]) : midi::TrsMode::off; }
    void configure_trs_ports(const uint8_t *value) override { std::memcpy(modes,value,4); }
    void set_midi_interface(bool enabled) override {
        runtime.interface = enabled;
        if (!panic_owns_midi && !cable_test.enabled()) bridge.configure(enabled);
    }
    void set_usb_midi(bool device,bool host_enabled) override { bridge.configure_usb(device,host_enabled,milliseconds()); }
    void blank_performance() override { ui::ApplicationHardware<Board>::blank_performance(); }
    void error(const char *text) override { emulator::error(text); if (host) host->error(text); }
    void reply(const char *text) override { if (!std::strncmp(text,"CNTRL ERROR",11) || !std::strncmp(text,"CNTRL SPLASH ERROR",18)) error(text); }
    void data(const uint8_t *,unsigned) override { error("Unexpected serial data in emulator"); }
    bool output_idle() const override { return bridge.idle(); }
    void finish_state_restore() override { midi_runtime.finish_setup_change(true); }
    bool configuration_handoff() override {
        if (!midi_runtime.changing_setup()) {
            if (switches) switches->stop();
            host->stop_setup();
        }
        return midi_runtime.configuration_handoff(*this);
    }
    bool configuration_locked() const override { return switches && switches->open(); }
    bool song_transfer_busy() const override { return false; }
    bool switch_editor_open() const override { return switches && switches->open(); }
    bool switch_performance_active() const override { return switches && switches->performance(); }
    bool inspect_scene(const Document *document, unsigned node) override {
        return switches && (document ? switches->inspect(*document, node) : switches->inspect_active());
    }
    void finish_scene_inspection() override { if (switches) switches->finish_inspection(); }
    Pane scene_inspection(unsigned window, unsigned windows) const override {
        return switches ? switches->inspection_pane(window, windows) : Pane{};
    }
    bool scene_active() const override { return switches && switches->scene_active(); }
    bool scene_owns_song_navigation() const override { return switches && switches->scene_owns_song_navigation(); }
    uint8_t scene_page_chord(unsigned i) const override { return switches ? switches->page_chord(i) : 0; }
    void refresh_switches() override { if (switches && switches->open()) switches->refresh(); }
    void open_switch_editor(const Document &d,uint64_t held_inputs) override { switches->enter(d,uint32_t(held_inputs)); }
    bool shift_switch_editor(bool reverse) override { return switches->shift(reverse); }
    void display_brightness(uint8_t) {}
    bool display_priority_due() const { return false; }
    bool display_busy() const { return false; }
    void displayed() { midi_runtime.displayed(); }
    animation::Session &animation_session() { return *animation; }
    void set_animation_color_cycle(bool enabled) override { if (!movie_player->set_color_cycle(enabled)) error("Animation color memory unavailable"); }
    midi::Monitor &midi_monitor() { return midi_runtime.monitor(); }
    TextMessages &text_messages() { return midi_runtime.text_messages; }
    midi::Bridge &midi_bridge() { return bridge; }
    ExpressionPedals &expression_controls() { return *expression; }
    ExpressionPedals *expression_calibration() override { return expression; }
    bool expression_available(unsigned port) const override { return port < 4 && port_mode(port) == midi::TrsMode::expression; }
    bool song_navigation_active() const override { return app && app->song_navigation_active(); }
    bool show_switch_performance() const override { return !app || !app->settings_frontmost(); }
    void scene_panels(ScenePanel &scene, ScenePanel &song, ScenePanel &setlist, const Document &document, const uint8_t *binding) const override { app->scene_panels(scene, song, setlist, document, binding); }
    const Document *artwork_document(uint32_t generation) const override { return switches ? switches->artwork_document(generation) : nullptr; }
    const uint8_t *setup_navigation() const override { return app->layout.navigation(); }
    bool song_boundary() const override { return app && app->song_boundary(); }
    bool song_style(ScreenGraphics &style) const override { return app && app->song_style(style); }
    bool looper_storage_ready() const { return true; }
    bool launch_doom() override {
        if (!target::supports_doom || firmware_exited || stock_pending) return false;
        firmware_exited = true;
        std::vector<uint8_t> bytes{15}; integer(bytes,time,8); frame(bytes);
        return true;
    }
    bool switch_firmware() {
        if (!target::supports_stock_firmware || firmware_exited || stock_pending || documents->busy() || documents->dirty() || !output_idle() || !stop_clock()) return false;
        stock_pending = true; return true;
    }
    void finish_firmware_switch() {
        // The clock Stop queued by the request must leave before the simulated handoff.
        if (!stock_pending || !output_idle()) return;
        stock_pending = false;
        firmware_exited = true;
        std::vector<uint8_t> bytes{7}; integer(bytes,time,8); frame(bytes);
    }
    unsigned midi_file_clock_outputs() const { return files->player.clock_outputs(); }
    ui::PerformanceStatus status() const {
        ui::PerformanceStatus value;
        value.ram_used[1] = memory_used;
        value.ram_free[1] = memory_budget > memory_used ? memory_budget - memory_used : 0;
        value.starts = startup_counter.count;
        value.starts_status = ui::StartsStatus(startup_counter.status);
        std::snprintf(value.starts_error, sizeof(value.starts_error), "%s", startup_counter.error);
        return value;
    }
    bool send(const char *name,const uint8_t *bytes,unsigned count) override { auto *endpoint = midi_outputs().find(name); return endpoint && bridge.pedal(endpoint->route,bytes,count); }
    bool send_memon(const char *name, const uint8_t *bytes, unsigned count, bool legato) override {
        if (!send(name, bytes, count)) return false;
        std::vector<uint8_t> local_note{17, uint8_t(legato), bytes[0], bytes[1], bytes[2]};
        integer(local_note, time, 8); frame(local_note);
        return true;
    }
    bool send_patch(unsigned owner,const char *name,const uint8_t *bytes,unsigned count) override { auto *endpoint = midi_outputs().find(name); return endpoint && bridge.owned_stream(owner,endpoint->route,bytes,count); }
    bool prepare_invocation(PatchExecutor &invocation) override {
        if (!bridge.retain_owner(invocation.owner())) return false;
        if (!retain_owner_state(&invocation,invocation.owner())) { bridge.release_owner(invocation.owner()); return false; }
        activate_owner_state(&invocation,invocation.owner()); return true;
    }
    void release_invocation(PatchExecutor &invocation) override { release_owner_state(&invocation); bridge.release_owner(invocation.owner()); }
    bool retain_owner(PatchExecutor &invocation) override {
        if (!bridge.retain_owner(invocation.owner())) return false;
        if (retain_owner_state(&invocation,invocation.owner())) return true;
        bridge.release_owner(invocation.owner()); return false;
    }
    void release_retained_owner(PatchExecutor &invocation) override { release_owner_state(&invocation); bridge.release_owner(invocation.owner()); }
    bool prepare_message(PatchExecutor &invocation,const char *name,const uint8_t *bytes,unsigned length) override {
        auto *output = midi_outputs().find(name); return output && reserve_owner_stream(&invocation,invocation.owner(),output->route,bytes,length);
    }
    bool prepare_owner_cycle(PatchExecutor &invocation) override { activate_owner_state(&invocation,invocation.owner()); return midi::Sink::prepare_owner_cycle(&invocation); }
    midi::Bridge::Delivery patch_delivery(unsigned owner) const override { return bridge.delivery(owner); }
    void cancel_patch(unsigned owner) override { bridge.cancel_owner(owner); }
    const midi::MidiState *midi_state() const override { return &midi::Sink::state(); }
    bool can_read_output(const char *name) const override {
        const auto *output = midi_outputs().find(name);
        return output && bridge.ready_for_patch_read(output->route);
    }
    void value_event(const Document &document, unsigned index, const uint8_t *source, int result) override {
        const auto *node = document.node(index);
        std::string message = "Patch " + std::to_string(index);
        for (unsigned i = 0; i < document.named_patches(); ++i) {
            const auto *patch = document.named_patch(i);
            if (u16(patch + 64) == index) {
                message = reinterpret_cast<const char *>(patch);
                break;
            }
        }
        message += " · ";
        const bool unknown = result == midi::Parameter::unknown;
        if (!source && node[0] == 24) {
            message += unknown ? "condition unknown, skipped"
                : result ? "then" : u16(node + 6) == 65535 ? "condition false, skipped" : "else";
        } else {
            const auto number = source ? u16(source + 2) : u16(node + 4);
            bool flag = false;
            switch (source ? source[0] : named_value) {
            case literal_integer: case literal_boolean: return;
            case named_value:
                message += source ? "read " : "set ";
                message += reinterpret_cast<const char *>(document.value(number));
                flag = document.value(number)[64];
                break;
            case counter_value:
                message += "counter ";
                message += reinterpret_cast<const char *>(document.counter(number));
                break;
            case trigger_value: message += "incoming CC"; break;
            default: {
                const bool destination = source[0] == destination_value;
                const auto *address = destination ? node + 4 : source + 12;
                const unsigned kind = destination ? node[1] + midi_cc7 : source[0];
                message += reinterpret_cast<const char *>(address);
                message += " ch " + std::to_string(address[32]);
                if (kind == midi_program) message += " program";
                else {
                    message += " CC " + std::to_string(address[33]);
                    if (kind == midi_cc14) message += " (14-bit)";
                }
                break;
            }
            }
            message += " = ";
            message += unknown ? "?" : flag ? (result ? "true" : "false") : std::to_string(result);
        }
        std::vector<uint8_t> event{18};
        event.insert(event.end(),message.begin(),message.end());
        frame(event);
    }
    bool state(unsigned operation,uint32_t value) override { return app->state(operation,value,*this); }
    bool banked(const Document &document,unsigned node) override { return app->activate_banked(document,node); }
    bool preview_state(unsigned operation,uint32_t value) override { return app->controller().preview_state(operation,value); }
    bool selection(unsigned operation,const Document *&document,unsigned &node) override { return app->controller().selection(operation,document,node); }
    void selection_complete(unsigned operation) override { app->controller().selection_complete(operation); }
    void validation(bool begin) override { app->controller().validation(begin); }
    bool stock(uint8_t,PatchExecutor &) override { return switch_firmware(); }
    void begin() override { sources->begin(); }
    void end() override { sources->end(); }
    bool acquire(uint16_t index,const Document *&document,uint32_t &revision) override { return sources->acquire(index,document,revision); }
    uint32_t names_signature() const override { return sources ? sources->names_signature() : 0; }
    midi::Bridge::Delivery bind_controls(const Document &d,unsigned node,PatchExecutor &invocation) override { return switches->bind_controls(d,node,invocation); }
    midi::Bridge::Delivery prepare_scene_departure(PatchExecutor &invocation) override { return switches->prepare_scene_departure(invocation); }
    midi::Bridge::Delivery prepare_leave(PatchExecutor &invocation) override {
        if (switches->open()) {
            const auto result = switches->prepare_leave(invocation);
            if (result != midi::Bridge::Delivery::complete) return result;
        }
        return bridge.idle() ? midi::Bridge::Delivery::complete : midi::Bridge::Delivery::pending;
    }
    bool binding_context(const Document *d = nullptr, unsigned song = ~0u) override { return switches->binding_context(d, song); }
    bool gate_midi_stream(const char *name,bool enabled) override { return midi_runtime.streams().gate(name,enabled); }
    bool select_midi_streams(const Document &d,unsigned node) override {
        unsigned scope; if (!d.stream_scope(node,scope)) return false;
        pickup(d.pickup(node),d.pickup_pairing_ms());
        const auto &active = documents->document();
        if (d.midi_streams_size() != active.midi_streams_size()
            || (d.midi_streams_size() && std::memcmp(d.midi_streams(), active.midi_streams(), d.midi_streams_size())))
            return midi_runtime.streams().select_external(d.midi_streams(), d.midi_streams_size(), midi_outputs(), d.nodes(), scope, time);
        midi_runtime.streams().select(scope,time); return true;
    }
    bool select_song_midi_streams(const Document *document, unsigned scope) override {
        auto &streams = midi_runtime.streams();
        if (!document) { streams.clear_song(); return true; }
        return streams.select_external(document->midi_streams(), document->midi_streams_size(),
            midi_outputs(), document->nodes(), scope, time, true);
    }
    void configure_midi_streams(const Document &d) override {
        pickup(d.pickup(),d.pickup_pairing_ms()); midi_runtime.streams().file_provider(files);
    }
    bool play_midi_file(unsigned owner,const midi::PlayMidiFilePatch &settings) override { return files->play(owner,settings); }
    midi::Bridge::Delivery midi_file_delivery(unsigned owner) const override { return files->player.delivery(owner); }
    void cancel_midi_file(unsigned owner) override { if (owner == files->player.owner()) files->player.cancel(); }
    bool record_midi_file(const midi::RecordMidiFilePatch &settings) override {
        return files->record(settings, startup_counter.count, startup_counter.status == StartupCounter::Status::ready, microseconds());
    }
    bool record_midi_scene(const midi::RecordMidiFilePatch &settings) override {
        return files->record(settings, startup_counter.count, startup_counter.status == StartupCounter::Status::ready, microseconds(), true);
    }
    bool finish_midi_file() override { return files->finish_recording(microseconds()); }
    midi::MidiFiles *midi_scene_files() override { return files; }
    bool prepare_midi_scene(const Document &document) override { return host->prepare_midi_scene(document); }
    uint64_t midi_scene_beat() override { return host->looper_position(); }
    bool looper_action(unsigned action,const char *filename) override { return host->looper_action(action,filename); }
    bool activate(const SongSelection &s,const SongContinuation &c,bool resume) override { return song_sources->activate(s,c,resume); }
    SongExecution execution_status() const override { return song_sources->execution_status(); }
    void clear_song_midi_streams() override { song_sources->clear_song_midi_streams(); }
    bool capture_source(const Document *&d) override { return song_sources->capture_source(d); }
    bool revision(const SongSelection &s,uint32_t &crc) override { return song_sources->revision(s,crc); }
    bool capture(Song &s,bool reference) override { return song_sources->capture(s,reference); }
    bool begin_scene_learn(const char *song,unsigned step) override { return song_sources->begin_scene_learn(song,step); }
    const char *learned_scene() const override { return song_sources->learned_scene(); }
    bool insert_learned_scene(const char *song,unsigned step) override { return song_sources->insert_learned_scene(song,step); }
    bool create_learned_song(const char *song) override { return song_sources->create_learned_song(song); }
    bool save_learned_browser_patch(unsigned list, const char *name, uint32_t now) override { return song_sources->save_learned_browser_patch(list,name,now); }
    void cancel_scene_learn() override { if (song_sources) song_sources->cancel_scene_learn(); }
    void recalled() override { song_sources->recalled(); }
    bool write_packet(unsigned route,const midi::Packet &packet) override {
        if (firmware_exited) return false;
        if ((blocked & (1u << route)) || !(connected & (1u << route))) return false;
        // Exercise the tester without forwarding its probes to host MIDI ports.
        if (cable_test.enabled()) { ++accepted_packets; return true; }
        std::vector<uint8_t> bytes{2}; integer(bytes,time,8); integer(bytes,route,1);
        bytes.insert(bytes.end(),packet.bytes,packet.bytes + packet.size()); frame(bytes); ++accepted_packets; return true;
    }
    void packet_sent(unsigned route,const midi::Packet &packet) override { midi_runtime.monitor().packet(midi::Monitor::Direction::outgoing,route,0,packet,microseconds(),cable_test.enabled()); }
    void midi_transport_poll() {}
    bool midi_host_connected() const { return true; }
    bool midi_device_connected() const { return true; }
    bool midi_endpoint_connected(unsigned route) const { return connected & (1u << route); }
    uint64_t midi_endpoint_generation(unsigned route) const { return generations[route]; }
    bool midi_document_valid() const { return documents->document().valid(); }
    auto &runtime_midi_files() { return *files; }
    auto &runtime_pages() { return host->pages_; }
    unsigned midi_source_count() const { return unsigned(incoming.size()); }
    bool midi_trigger(unsigned input, unsigned, const midi::Packet &packet, uint32_t) {
        return switches && switches->midi_trigger(input, packet);
    }
    bool scene_midi(unsigned input, unsigned cable, const midi::Packet &packet) { return song_sources->scene_midi(input, cable, packet); }
    void midi_switch_tick(uint32_t now) {
        switches->tick(now, uint32_t(app->held));
        if (switches->revision() == binding_revision) return;
        binding_revision = switches->revision();
        if (switches->performance()) {
            app->bindings_enter();
            ExpressionAssignment assignments[4];
            for (unsigned i = 0; i < 4; ++i) assignments[i] = switches->expression(i);
            expression->configure(assignments, midi_outputs());
        } else if (documents->document().valid()) expression->configure(documents->document().page_settings().expression, midi_outputs());
    }
    unsigned binding_revision = 0;
    void midi_flush() {}
    bool midi_read_event(unsigned source,midi::InputEvent &event) {
        if (incoming[source].empty()) return false;
        event = incoming[source].front(); incoming[source].pop_front();
        for (unsigned i = 0; i < target::cable_connections.count; ++i)
            if (target::cable_connections.data[i].route == event.input) event.cable_input = i;
        return true;
    }
};

bool Board::supports_font(unsigned face,unsigned size) const { return fonts && fonts->supports(face,size); }

struct NullJob {
    bool output_pending() const { return false; }
    bool resetting() const { return false; }
    bool active() const { return false; }
    bool accepts_input() const { return true; }
    bool processing() const { return false; }
    unsigned input_size() const { return 0; }
    UsbKind input_kind() const { return UsbKind::command; }
    const uint8_t *input_bytes() const { return nullptr; }
    char input() const { return 0; }
    void receive(int,uint32_t) {}
    void receive_data(UsbKind,const uint8_t *,unsigned,uint32_t) {}
    void consumed(unsigned = 1) {}
    void reset_done() {}
    void cancel_transfer() {}
    void cancel() {}
    void keepalive(uint32_t) {}
    void poll(uint32_t) {}
    void poll(uint32_t,Replies &) {}
    void tick(uint32_t) {}
};

struct Actions {
    Board &board;
    bool switches_open() const { return board.switches->open(); }
    void switch_button(unsigned i,bool pressed,uint32_t now) { board.switches->button(i,pressed,now); }
    bool controls_locked() const { return board.app->controls_locked; }
    bool songs_open() const { return !board.app->setups.open() && board.app->song_ui.open(); }
    bool setup_open() const { return board.app->setups.open(); }
    void invoke(ui::Operation operation) { board.app->controller().executor().invoke(StatePatch{unsigned(operation)}); }
    void browse(bool reverse) { board.browse_page(reverse); }
    bool midi_reserved() const { return board.panic_owns_midi; }
    bool time(unsigned i,uint8_t events,uint32_t now) { return board.time_button(i,events,now); }
    bool monitor(unsigned i,bool pressed) { return board.monitor_button(i,pressed); }
    bool page_button(unsigned i,bool pressed) { return board.page_button(i,pressed); }
    bool has_controller() const { return board.app->visible(); }
    void controller(unsigned i,bool pressed,uint32_t now) { board.app->controller().button(i,pressed,now); }
    void tap(uint32_t now) { board.tap_tempo(now); }
    bool leave_switches() { return true; }
    bool abandoned() const { return board.switches->abandoned(); }
    bool patch_pending() const { return board.app->patch_pending(); }
    void error(const char *text) { board.error(text); }
};

class Session {
public:
    Session(const char *directory,const char *setup,PreviewFonts &fonts,bool replace_setup)
        : preview_fonts(fonts), filesystem(std::filesystem::u8path(directory)), movie_reader(filesystem), movie_writer(filesystem), movie_storage(filesystem,movie_reader,movie_writer),
          movie_assets(movie_storage,board),
          movie_output(display), movie_player(movie_assets,movie_output), movie_session(movie_assets,movie_player),
          reader(filesystem), writer(filesystem), deployment(filesystem),
          history(filesystem,deployment,this,[](void *ctx){ return static_cast<Session*>(ctx)->reload_state(); }),
          card(filesystem,reader,writer), storage(card,board), sources(storage.setups()), font_reader(filesystem), font_writer(filesystem), font_storage(filesystem,font_reader,font_writer), primary(board,board,board,Switches::capacity),
          documents(storage,board,primary,board), global_settings(filesystem), global_commands(global_settings,documents,board,board), languages(filesystem), song_writer(filesystem), song_storage(filesystem,song_writer,4,"/cntrl/songs",card.ready),
          songs(song_storage,board), application(board,documents,primary,board,board,songs,board,true),
          song_sources(board,board,board,storage.setups(),documents,application,songs),
          midi_source(filesystem), midi_index(filesystem), recording(filesystem), midi_directory(filesystem),
          midi_files(filesystem,midi_source,midi_index,recording,midi_directory,target::midi_connections.mask(true),"/cntrl/midi","/cntrl/midi/.cntrl-playback-index"),
          expression(target::port_count,filesystem,1,1),
          switches(board,board,board), work(target::maximum_display_area),
          renderer(display,fonts,work.data(),unsigned(work.size())),
          host(board,application,documents,display,fonts,renderer,target::controls),
          input(buttons.data(),target::controls,documents.document(),application,board), action_router{board}, cooperative(target::scan_interval_ms) {
        board.app = &application; board.documents = &documents; board.host = &host;
        board.globals = &global_commands;
        board.global_store = &global_settings;
        board.languages = &languages;
        board.files = &midi_files; board.switches = &switches; board.song_sources = &song_sources; board.expression = &expression; board.font_storage = &font_storage;
        board.sources = &sources; card.ready = true;
        board.fonts = &fonts;
        board.animation = &movie_session; board.movie_player = &movie_player; movie_storage.ready = true;
        movie_assets.boot();
        font_storage.ready = true;
        host.looper_files(midi_files,board); host.arpeggiator(board.midi_runtime.arpeggiator);
        host.memon_scores(filesystem);
        board.bridge.prepare(); board.midi_runtime.prepare(board.midi_outputs());
        if (!auxiliary.prepare(board)) throw std::runtime_error("auxiliary switch memory unavailable");
        filesystem.make_directory("/cntrl"); filesystem.make_directory("/cntrl/midi");
        if (!deployment.boot()) throw std::runtime_error("emulator deployment failed validation");
        host::File starts(filesystem);
        starts.open(StartupCounter::path, files::Mode::create);
        board.startup_counter.start(starts);
        starts.close();
        import(setup,replace_setup); import_movies(); expression.load_calibrations(); midi_files.boot();
        if (!storage.boot()) throw std::runtime_error("emulator setup bundle failed validation");
        if (!global_settings.boot()) throw std::runtime_error("emulator global settings journal is invalid");
        languages.boot(global_settings.values().language);
        documents.bind_globals(global_settings);
        documents.boot(); songs.boot(); documents.bind_history(history);
        application.startup();
        if (!documents.document().valid()) throw std::runtime_error("emulator setup failed validation");
        settle();
    }
    bool reload_state() {
        global_commands.cancel();
        if (!global_settings.boot()) return false;
        host.invalidate_language();
        languages.boot(global_settings.values().language);
        documents.bind_globals(global_settings);
        sources.release_all(); song_storage.close();
        if (!storage.boot() || !songs.boot(false)) return false;
        documents.boot();
        return !storage.setups().total_setup_ram() || documents.document().valid();
    }
    ~Session() {
        for (unsigned i = 0; i < application.layout.controllers(); ++i) application.at(i).executor().cancel();
        primary.executor().cancel(); song_sources.executor.cancel(); switches.close();
    }
    Board board;
    ui::StatusSnapshot status_snapshot;
    PreviewFonts &preview_fonts;
    host::FileSystem filesystem;
    Display display;
    host::File movie_reader,movie_writer;
    AssetStorage movie_storage;
    animation::Receiver movie_assets;
    MovieDisplay movie_output;
    animation::Player movie_player;
    animation::Session movie_session;
    host::File reader,writer;
    Deployment deployment;
    StateHistory history;
    SetupFiles card;
    BundledStorage storage;
    StoredPatchSources sources;
    host::File font_reader,font_writer;
    font_assets::Storage font_storage;
    Controller primary;
    Documents documents;
    GlobalSettings global_settings;
    GlobalCommands global_commands;
    ui::Languages languages;
    host::File song_writer;
    SlotStorage song_storage;
    Songs songs;
    ui::Application application;
    ui::SongSources song_sources;
    host::File midi_source,midi_index,recording;
    host::Directory midi_directory;
    midi::MidiFiles midi_files;
    ExpressionPedals expression;
    Switches switches;
    std::vector<uint16_t> work;
    ui::Renderer renderer;
    ui::PageHost<Board> host;
    std::array<ButtonState,target::button_count> buttons{};
    ui::InputCoordinator input;
    AuxiliarySwitches auxiliary;
    Actions action_router;
    CooperativeRuntime cooperative;
    NullJob unused;
    uint32_t now() const { return board.milliseconds(); }
    void complete_display() {}
    void keyboard() { board.poll_keyboard(); }
    bool scan_available() const { return true; }
    void scan(uint32_t now,uint32_t) {
        auxiliary.scan(board,documents.document(),now,[&](unsigned port) { return board.contacts[port]; },[&](unsigned index) { return debounce(index); });
        input.scan(board.held,now,*this,auxiliary.held());
        for (unsigned i = target::button_count; i < 32; ++i) {
            if (auxiliary.event(i) & press_event) switches.button(i,true,now);
            if (auxiliary.event(i) & release_event) switches.button(i,false,now);
        }
    }
    std::optional<unsigned> debounce(unsigned index) const { return switches.debounce_ms(index); }
    bool panic_open() const { return board.panic.open(); }
    void panic_release(uint32_t) { board.panic.button(false); }
    bool animation_controls(uint8_t pressed,uint32_t now,bool replay) { return movie_session.controls(pressed,now,replay); }
    bool diagnostic_controls(const uint8_t *,uint8_t,uint32_t) { return false; }
    ui::FirmwareVisit *visit() { return nullptr; }
    Actions &actions() { return action_router; }
    void pages(uint32_t now) { if (!board.firmware_exited) { application.tick(now); documents.tick(now); } }
    void midi() { if (!board.firmware_exited) { board.midi_runtime.poll(board); board.relays.tick(now()); } }
    void expression_poll(uint32_t now) {
        expression.poll(now,[&](unsigned i) { return board.expression_available(i); },
            [&](unsigned i,unsigned) { return ExpressionCalibration::from_10_bit(board.readings[i]); },
            [&](const char *output) { return board.available(output); },
            [&](unsigned source,const char *output,const uint8_t *bytes) {
                auto *connection = board.midi_outputs().find(output);
                midi::Packet packet{11,{bytes[0],bytes[1],bytes[2]},uint16_t(0xff00 + source)};
                return connection && board.submit_live(connection->route,packet);
            });
    }
    void navigation() { if (!board.firmware_exited) { input.finish(action_router); global_commands.poll(application.patch_pending()); } }
    void display_poll(uint32_t now) { if (!board.firmware_exited) board.display(now,documents.busy() || application.feature_open(board) || application.patch_pending()); }
    void settle(unsigned budget = 4096) {
        if (board.firmware_exited) return;
        unsigned quiet = 0;
        // Zero-duration looping files may remain productive at one timestamp.
        // Yield the command after a bounded amount of cooperative work.
        for (unsigned iteration = 0; quiet < 16 && iteration < budget && !board.firmware_exited; ++iteration) {
            uint64_t accepted = board.accepted_packets;
            uint32_t preparation = board.midi_runtime.streams().diagnostics().preparation_visits;
            application.tick(board.milliseconds());
            if (!board.firmware_exited) board.midi_runtime.poll(board);
            board.finish_firmware_switch();
            bool incoming = false;
            for (const auto &source : board.incoming) incoming = incoming || !source.empty();
            quiet = incoming || accepted != board.accepted_packets
                || preparation != board.midi_runtime.streams().diagnostics().preparation_visits ? 0 : quiet + 1;
        }
        if (board.firmware_exited) return;
        display_poll(board.milliseconds());
        for (unsigned i = 0; i < 100000; ++i) {
            bool visible = movie_session.poll(board.milliseconds(),renderer.ready(),documents.busy() || application.feature_open(board) || application.patch_pending());
            if (visible ? movie_player.frame_ready() : renderer.ready()) break;
            display_poll(board.milliseconds());
        }
    }
    void advance(uint64_t time, bool finish) {
        if (time < board.time) throw std::runtime_error("virtual time cannot move backward");
        while (board.time < time && !board.firmware_exited) { board.time += std::min(uint64_t(1000),time - board.time); tick(); }
        if (finish) settle();
    }
    void tick();
    void cleanup() {
        if (board.firmware_exited) return;
        board.leave_panic();
        board.leave_cable_test();
        board.release_keyboard();
        board.held = 0; std::fill(std::begin(board.contacts),std::end(board.contacts),uint8_t(0));
        for (unsigned i = 0; i < 32; ++i) if (application.held & (uint64_t(1) << i)) switches.button(i,false,board.milliseconds());
        application.held = 0; std::fill(buttons.begin(),buttons.end(),ButtonState{});
        if (!auxiliary.prepare(board)) throw std::runtime_error("auxiliary switch memory unavailable");
        for (unsigned i = 0; i < application.layout.controllers(); ++i) {
            application.at(i).cancel_gesture(); application.at(i).executor().cancel();
        }
        board.midi_runtime.streams().stop_all(); midi_files.player.cancel(); midi_files.looper.stop();
        board.midi_runtime.arpeggiator.suspend(); host.pages_.generator.stop();
        const unsigned blocked = board.blocked;
        board.blocked = 0;
        for (unsigned i = 0; i < 64; ++i) board.midi_runtime.poll(board);
        // Snapshot source IDs: accepted releases mutate the shared ledger.
        std::vector<unsigned> cleanup_sources;
        board.each_source([&](unsigned source) { cleanup_sources.push_back(source); });
        for (unsigned source : cleanup_sources) while (board.source_cleaning(source)) {
            if (!board.release_source(source)) break;
            board.midi_runtime.poll(board);
        }
        if (!board.relays.reset()) board.error("Relay cleanup failed");
        board.blocked = blocked;
    }
    void command(const std::vector<uint8_t> &bytes);
    void input_state() const {
        frame({8, uint8_t(!board.firmware_exited && !board.stock_pending && application.editing_text())});
        const char *language = board.current_language();
        std::vector<uint8_t> state{9};
        state.insert(state.end(), language, language + std::strlen(language));
        frame(state);
        // The focused page owns button help. Each screen has its own page and
        // one-based display number because the layout can show several pages.
        std::vector<uint8_t> help(2 + 2 * target::display_count, 0);
        help[0] = 11;
        if (!board.firmware_exited && !board.stock_pending && !host.showing_splash()) {
            const uint8_t overlay = application.utility_visible() ? 0
                : application.settings_frontmost() ? PageLayout::settings
                : application.setups.open() ? PageLayout::setups
                : application.song_ui.open() ? PageLayout::songs
                : board.switch_editor_open() ? PageLayout::switches : 0;
            if (overlay) {
                help[1] = overlay;
                for (unsigned i = 0; i < target::display_count; ++i) {
                    help[2 + 2 * i] = overlay;
                    help[3 + 2 * i] = uint8_t(i + 1);
                }
            } else if (application.utility_visible()) {
                const auto type = application.layout.page(application.utility_page)[0];
                help[1] = type;
                for (unsigned i = 0; i < PageLayout::maximum_displays(type, target::display_count); ++i) {
                    help[2 + 2 * i] = type;
                    help[3 + 2 * i] = uint8_t(i + 1);
                }
            } else {
                const auto &layout = application.layout;
                const auto &allocation = application.allocation;
                if (allocation.selected() < layout.pages())
                    help[1] = layout.page(allocation.selected())[0];
                for (unsigned r = 0; r < layout.regions(); ++r) {
                    const auto &region = allocation.region(r);
                    for (unsigned i = 0; i < region.count && region.first + i < target::display_count; ++i) {
                        const unsigned screen = region.first + i;
                        help[2 + 2 * screen] = layout.page(region.selected)[0];
                        help[3 + 2 * screen] = uint8_t(i + 1);
                    }
                }
            }
        }
        frame(help);
        if (!board.requested_language.empty()) {
            std::vector<uint8_t> request{14};
            request.insert(request.end(), board.requested_language.begin(), board.requested_language.end());
            frame(request);
        }
        const auto &regions = renderer.translation_regions();
        if (regions.empty()) return;
        const char *name = languages.current_name();
        std::vector<uint8_t> batch{12};
        batch.insert(batch.end(), name, name + std::strlen(name));
        frame(batch);
        if (board.firmware_exited || board.stock_pending || host.showing_splash()
            || movie_player.active() || !renderer.ready()) return;
        for (unsigned screen = 0; screen < regions.size(); ++screen) {
            for (const auto &region : regions[screen]) {
                if (!region.id || region.bounds.empty()) continue;
                std::vector<uint8_t> field{13, uint8_t(screen), uint8_t(region.short_form)};
                integer(field, region.id - 1, 2);
                for (int coordinate : {region.bounds.left, region.bounds.top, region.bounds.right, region.bounds.bottom})
                    integer(field, unsigned(coordinate), 2);
                const auto message = ui::i18n::Message(region.id - 1);
                integer(field, std::strlen(ui::i18n::short_text(message)), 2);
                field.push_back(region.literal);
                field.push_back(uint8_t(region.glyphs.size()));
                for (const auto &glyph : region.glyphs)
                    for (int coordinate : {glyph.left, glyph.top, glyph.right, glyph.bottom})
                        integer(field, unsigned(std::clamp(coordinate, 0, 65535)), 2);
                const char *value = ui::Languages::original(message, region.short_form);
                field.insert(field.end(), value, value + std::strlen(value));
                frame(field);
            }
        }
    }
private:
    void import_movies() {
        auto directory = filesystem.path("/cntrl/movies");
        if (!std::filesystem::is_directory(directory)) return;
        for (const auto &entry : std::filesystem::directory_iterator(directory)) {
            if (!entry.is_regular_file() || entry.path().extension() != ".cnsa") continue;
            std::ifstream stream(entry.path(),std::ios::binary);
            uint64_t size = entry.file_size();
            if (!stream || size > UINT32_MAX) throw std::runtime_error("cannot read compiled movie asset");
            uint8_t block[usb_block_size]; uint32_t crc = 0xffffffff; uint64_t read = 0;
            while (stream.read(reinterpret_cast<char *>(block),sizeof(block)) || stream.gcount()) {
                crc = animation::crc_update(crc,block,unsigned(stream.gcount())); read += uint64_t(stream.gcount());
            }
            if (!stream.eof() || read != size) throw std::runtime_error("compiled movie asset read failed");
            crc = ~crc;
            if (movie_assets.choose(crc)) continue;
            char command[96]; std::snprintf(command,sizeof(command),"CNTRL SPLASH BEGIN %lu %08lx\n",(unsigned long)size,(unsigned long)crc);
            for (const char *c = command; *c; ++c) movie_assets.receive(uint8_t(*c),0);
            stream.clear(); stream.seekg(0); read = 0;
            while (stream.read(reinterpret_cast<char *>(block),sizeof(block)) || stream.gcount()) {
                movie_assets.receive_data(block,unsigned(stream.gcount()),0); read += uint64_t(stream.gcount());
            }
            if (!stream.eof() || read != size) throw std::runtime_error("compiled movie asset read failed");
            while (movie_assets.busy()) movie_assets.poll(0);
            if (!movie_assets.choose(crc)) throw std::runtime_error("compiled movie asset failed validation");
        }
    }
    void import(const char *setup,bool replace) {
        if (!replace && (filesystem.exists("/cntrl/setups/bundle/0.bin") || filesystem.exists("/cntrl/setups/bundle/1.bin"))) return;
        std::ifstream stream(std::filesystem::u8path(setup),std::ios::binary);
        if (!stream) throw std::runtime_error("cannot read compiled emulator setup");
        std::vector<uint8_t> bytes{std::istreambuf_iterator<char>(stream),{}};
        binary::View envelope;
        if (!binary::open(bytes.data(), unsigned(bytes.size()), binary::Kind::bundle, envelope)
            || envelope.length < 40 || std::memcmp(bytes.data() + envelope.offset,"CSTB",4))
            throw std::runtime_error("emulator requires a compiled setup bundle");
        if (!storage.boot() || !storage.upload_begin(unsigned(bytes.size()),checksum(bytes.data(),unsigned(bytes.size())),0)
            || !storage.upload_write(bytes.data(),unsigned(bytes.size())) || !storage.upload_finish())
            throw std::runtime_error("cannot initialize emulator session storage");
    }
};

// Adapt names where an object and a runtime service share an identifier.
struct RuntimeServices {
    Session &s;
    uint32_t now() const { return s.now(); }
    void complete_display() { s.complete_display(); }
    void keyboard() { s.keyboard(); }
    bool scan_available() const { return true; }
    void scan(uint32_t now,uint32_t gap) { s.scan(now,gap); }
    void pages(uint32_t now) { s.pages(now); }
    void midi() { s.midi(); }
    NullJob &session() { return s.unused; }
    NullJob &commands() { return s.unused; }
    NullJob &song_transfer() { return s.unused; }
    NullJob &bundle_transfer() { return s.unused; }
    NullJob &disk_transfer() { return s.unused; }
    NullJob &midi_transfer() { return s.unused; }
    NullJob &source_transfer() { return s.unused; }
    NullJob &fonts() { return s.unused; }
    ui::SongSources &song_sources() { return s.song_sources; }
    Songs &songs() { return s.songs; }
    Replies &replies() { return s.board; }
    bool serial_available() const { return false; }
    int serial_read() const { return 0; }
    bool reply_ready() const { return true; }
    bool commands_allowed() const { return true; }
    void cancel_listing() {}
    bool expression_allowed() const { return !s.board.firmware_exited; }
    void expression(uint32_t now) { s.expression_poll(now); }
    void navigation() { s.navigation(); }
    void display(uint32_t now) { s.display_poll(now); }
};
void Session::tick() {
    if (!board.firmware_exited) {
        RuntimeServices services{*this}; cooperative.poll(services);
        board.finish_firmware_switch();
    }
}
void Session::command(const std::vector<uint8_t> &bytes) {
    const auto *p = bytes.data(); unsigned length = unsigned(bytes.size());
    if (board.firmware_exited && p[0] != 9 && p[0] != 12) return;
    if (board.stock_pending && p[0] != 1 && p[0] != 4 && p[0] != 9 && p[0] != 12) return;
    if (p[0] == 1 && (length == 9 || (length == 10 && p[9] == 0))) advance(u64(p + 1),length == 9);
    else if (p[0] == 2 && length == 3 && p[1] < target::button_count && p[2] <= 1) {
        board.held = uint8_t((board.held & ~(1u << p[1])) | (unsigned(p[2]) << p[1]));
        tick(); settle();
    } else if (p[0] == 3 && length >= 3 && p[1] < target::endpoints.size() && target::midi_connections.route(p[1])->input) {
        if (!board.midi_endpoint_connected(p[1])) throw std::runtime_error("MIDI input is disconnected");
        if (board.incoming[p[1]].size() + length - 2 > 65536) throw std::runtime_error("emulated MIDI input queue is full");
        for (unsigned i = 2; i < length; ++i) { midi::InputEvent event; event.input = p[1]; event.byte = p[i]; event.clock_source = p[1]; board.incoming[p[1]].push_back(event); }
        // A one-byte real-time message can require its own queued output poll.
        settle(4096 + 2 * (length - 2));
    } else if (p[0] == 4 && length == 3 && p[1] < target::endpoints.size() && p[2] <= 1) {
        board.blocked = (board.blocked & ~(1u << p[1])) | (unsigned(p[2]) << p[1]); settle();
    } else if (p[0] == 5 && length == 4 && p[1] < target::port_count && u16(p + 2) <= 1023) {
        board.readings[p[1]] = u16(p + 2); tick(); settle();
    } else if (p[0] == 6 && length >= 3 && p[1] >= 1 && p[1] <= 2) {
        std::string text(bytes.begin() + 2,bytes.end());
        if (!board.text_messages().publish(TextMessages::Kind(p[1]),text.c_str(),unsigned(text.size()),board.milliseconds())) throw std::runtime_error("invalid text message");
        settle();
    } else if (p[0] == 7 && length == 5) {
        std::srand(u32(p + 1));
        if (const auto *settings = documents.document().arpeggiator_settings()) {
            std::array<uint8_t,52> configuration{};
            std::copy_n(settings,settings[4] == 2 ? configuration.size() : 50,configuration.begin());
            put32(configuration.data() + 46,u32(p + 1));
            board.midi_runtime.arpeggiator.configure(configuration.data());
            settle();
        }
    }
    else if (p[0] == 8 && length == 2 && p[1] <= 1) { board.browse_page(p[1]); settle(); }
    else if (p[0] == 9 && length == 1) cleanup();
    else if (p[0] == 10 && length == 3 && p[1] < target::endpoints.size() && p[2] <= 1) {
        const unsigned mask = 1u << p[1];
        if (bool(board.connected & mask) != bool(p[2])) ++board.generations[p[1]];
        if (!p[2]) board.incoming[p[1]].clear();
        board.connected = (board.connected & ~mask) | (unsigned(p[2]) << p[1]); settle();
    }
    else if (p[0] == 11 && length == 3 && p[1] < target::port_count && p[2] <= 3) {
        if (!board.supports_trs_mode(p[1],midi::TrsMode::aux)) throw std::runtime_error("port does not support auxiliary contacts");
        board.contacts[p[1]] = p[2]; tick(); settle();
    }
    else if (p[0] == 12 && length == 1) {
        std::vector<uint8_t> result{5};
        integer(result,memory_used,4); integer(result,memory_peak,4); integer(result,memory_failures,4); frame(result);
    }
    else if (p[0] == 13 && length > 3 && p[1] >= 8 && p[1] <= 96 && p[2] > 0 && p[2] < 48 && length > 3u + p[2]) {
        const std::string label(bytes.begin() + 3,bytes.begin() + 3 + p[2]);
        preview_fonts.load(p + 3 + p[2],length - 3 - p[2]);
        if (!preview_fonts.supports(254,p[1])) throw std::runtime_error("preview font lacks native size");
        host.font_preview(label.c_str(),p[1]); settle();
    }
    else if (p[0] == 14) {
        if (!status_snapshot.decode(p + 1, length - 1)) throw std::runtime_error("invalid Status snapshot");
        host.pages_.status_snapshot = &status_snapshot; host.pages_.revisit();
        for (auto &view : application.views) view.dirty = true;
        renderer.invalidate(); settle();
    }
    else if (p[0] == 15 && length == 2) {
        if (!application.setups.editing_text() || host.external_keyboard_connected())
            application.text_key(p[1], board.milliseconds());
        settle();
    }
    else if (p[0] == 20 && length == 2 && p[1] <= 1) { host.external_keyboard(p[1]); settle(); }
    else if (p[0] == 18 && length == 2 && p[1] <= 1) {
        board.capture_corrections = p[1];
        renderer.capture_translations(p[1]);
        settle();
    }
    else if (p[0] == 19 && length == 2 && p[1] <= 1) {
        auto language = std::move(board.requested_language);
        board.requested_language.clear();
        if (p[1] && !language.empty()) board.globals->request_language(language.c_str());
        settle();
    }
    else if ((p[0] == 16 && length == 1) || (p[0] == 17 && length >= 4 && p[3] <= 1)) {
        if (p[0] == 16) {
            host.invalidate_language();
            languages.clear_corrections();
        } else {
            const unsigned id = u16(p + 1);
            const auto message = ui::i18n::Message(id);
            const std::string replacement(bytes.begin() + 4, bytes.end());
            const auto short_length = std::strlen(ui::i18n::short_text(message));
            if (id >= ui::i18n::message_count
                || replacement.size() >= 512
                || (!ui::i18n::definitions[id].count && replacement.size() > 63
                    && (p[3] || !short_length || short_length > 63))
                || replacement.find('\0') != std::string::npos
                || !utf8_valid(p + 4, length - 4)
                || (!replacement.empty() && !ui::i18n::valid_template(message, replacement.c_str())))
                throw std::runtime_error("invalid translation correction");
            host.invalidate_language();
            languages.correction(message, p[3], replacement);
        }
        application.language_changed();
        host.language_changed();
        switches.language_changed();
        settle();
    }
    else throw std::runtime_error("unsupported or malformed emulator command");
}
const char *build_git_ref();
#ifdef __EMSCRIPTEN__
struct BrowserSession {
    FontFiles fonts;
    PreviewFonts preview;
    Session session;
    BrowserSession(int argc, char **argv)
        : fonts(argc - 4, argv + 4), preview(*fonts.fonts),
          session(argv[1], argv[2], preview, argv[3][0] == '1') {}
};
std::unique_ptr<BrowserSession> browser_session;
#endif
} // namespace cntrl::emulator

#ifdef __EMSCRIPTEN__
extern "C" EMSCRIPTEN_KEEPALIVE void cntrl_request(const uint8_t *data, unsigned size) {
    using namespace cntrl::emulator;
    if (!browser_session || !size || size > 65536) return;
    auto &session = browser_session->session;
    try { session.command({data, data + size}); }
    catch (const std::runtime_error &failure) { error(failure.what(), 10); }
    session.input_state(); ack();
}
#endif

int main(int argc,char **argv) {
    if (argc == 2 && !std::strcmp(argv[1], "--build-gitref")) {
        std::cout << cntrl::emulator::build_git_ref() << '\n';
        return 0;
    }
#ifdef _WIN32
    _setmode(_fileno(stdin),_O_BINARY); _setmode(_fileno(stdout),_O_BINARY);
#endif
    std::ios::sync_with_stdio(false);
    try {
        if (argc < 6 || (argc - 4) % 2 || (std::strcmp(argv[3],"0") && std::strcmp(argv[3],"1")))
            throw std::runtime_error("usage: emulator SESSION_DIR COMPILED_SETUP REPLACE_SETUP FONT_ID FONT_FILE [...]");
        cntrl::memory_budget = 32u * 1024 * 1024;
#ifdef __EMSCRIPTEN__
        auto &browser = cntrl::emulator::browser_session;
        if (browser) throw std::runtime_error("emulator session already started");
        browser = std::make_unique<cntrl::emulator::BrowserSession>(argc, argv);
        browser->session.input_state(); cntrl::emulator::ack();
#else
        cntrl::emulator::FontFiles fonts(argc - 4,argv + 4);
        cntrl::emulator::PreviewFonts preview(*fonts.fonts);
        cntrl::emulator::Session session(argv[1],argv[2],preview,argv[3][0] == '1'); session.input_state(); cntrl::emulator::ack();
        std::vector<uint8_t> bytes;
        while (cntrl::emulator::request(bytes)) {
            try { session.command(bytes); }
            catch (const std::runtime_error &error) { cntrl::emulator::error(error.what(), 10); }
            session.input_state();
            cntrl::emulator::ack();
        }
#endif
        return 0;
    } catch (const std::runtime_error &error) { cntrl::emulator::error(error.what()); cntrl::emulator::ack(); return 1; }
}
