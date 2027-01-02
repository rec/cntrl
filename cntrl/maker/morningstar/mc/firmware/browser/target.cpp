#include "target.h"
#include <cntrl/build_revision.h>
#include "heap_trace.h"
#include "factory.h"
#include "qualification.h"
// Capability declarations include shared UI headers, so placement comes first.
#include "flash_routine.h"
#include "target_capabilities.h"
#if CNTRL_ORIGINAL_FIRMWARE
#include "../boot_switch/selection.h"
extern "C" void eepromemu_flash_write(void *, const void *, uint32_t);
#endif
#include <Arduino.h>
#include "cpu_load.h"
#if defined(CNTRL_MEMORY_QUALIFICATION) && CNTRL_MEMORY_QUALIFICATION
#define CNTRL_RUNTIME_TRACE(name) cntrl::device::qualification_phase(cntrl::device::QualificationPhase::name)
#define CNTRL_RUNTIME_PACKET(route, packet) cntrl::device::qualification_packet(route, packet)
#endif
#include <cntrl/runtime.h>
#include <cntrl/ui/controls.h>
#include <cntrl/ui/application.h>
#include <cntrl/ui/page_host.h>
#include <cntrl/ui/application_hardware.h>
#include <cntrl/ui/song_sources.h>
#include <cntrl/ui/firmware_visit.h>
#include <cntrl/ui/input.h>
#include <usb_keyboard.h>
#include <SD.h>
#if CNTRL_DOOM
#include "../../doom/asset_path.h"
#endif
#include "expression_pedals.h"
#include "midi_files.h"
#include <cntrl/startup_counter.h>
#include <cntrl/setup_files.h>
#include <cntrl/state_history.h>
#include <cntrl/asset_commands.h>
#include <cntrl/disk_speed.h>
#include <cntrl/file_transfer.h>
#include <USBHost_t36.h>
#include <charconv>
#include <new>
extern "C" char _ebss;
extern "C" char cntrl_memory_budget;
#include <cntrl/documents.h>
#include <cntrl/patch_sources.h>
#include <cntrl/bundle_transfer.h>
#include <cntrl/setup_ui.h>
#include <cntrl/midi_bridge.h>
#include <cntrl/midi_outputs.h>
#include "midi_binding.h"
#include "usb_forward_device.h"
#include <cntrl/usb_midi_forward.h>
#include <cntrl/midi_runtime.h>
#include <cntrl/ui/languages.h>
#if CNTRL_SWITCHES
#include <cntrl/switches.h>
#include <cntrl/auxiliary_switches.h>
#endif
#if CNTRL_PANIC
#include <cntrl/panic.h>
#endif
#include <cntrl/songs_ui.h>
#include <cntrl/keyboard_input.h>
#include <cntrl/songs_transfer.h>
#include <cntrl/usb_session.h>
#if CNTRL_CABLE_TEST
#include <cntrl/cable_test.h>
#endif
#include "buttons.h"
#include <cntrl/ui/pixel_throb.h>
#include "displays.h"
#include "switches.h"
#include "renderer.h"
#include <cntrl/ui/pages.h>
#include <cntrl/ui/controls.h>
#include "embedded_fonts.h"
#include "trs_ports.h"
#ifdef CNTRL_DIAGNOSTICS
#include "scroll_timing.h"
#endif
#include <cntrl/storage_listing.h>
#include <cntrl/slot_storage.h>
#include <cntrl/state_transfer.h>
#include <cntrl/global_commands.h>
#include "font_storage.h"
#include "../../splash/board.h"
#include <cntrl/animation/router.h>
// Keep the routing helpers together for the pedal's instruction RAM budget.
#define CNTRL_ADVANCED_ROUTING_ONLY
#include <midi_routing.cpp>
#undef CNTRL_ADVANCED_ROUTING_ONLY

// Library graphics draw into RAM; only our bounded driver touches panel pins.

namespace {
using cntrl::ui::Pages;
using cntrl::ui::PerformanceStatus;
using cntrl::ui::PixelThrob;
using cntrl::CpuWork;
using cntrl::device::cpu_load;
using cntrl::device::CpuWorkScope;

FLASHMEM void append_cpu_status(char *text, unsigned capacity) {
    const auto load = cpu_load.reading();
    const unsigned size = std::strlen(text);
    std::snprintf(text + size, capacity - size,
        " cpu_bp=%u cpu_midi_bp=%u cpu_display_bp=%u cpu_input_bp=%u cpu_storage_bp=%u cpu_window_ms=%lu cpu_scan_gap_ms=%lu dma_switch_scans=%u",
        load.total_basis_points, load.work(CpuWork::midi), load.work(CpuWork::display),
        load.work(CpuWork::input), load.work(CpuWork::storage),
        (unsigned long)load.window_ms, (unsigned long)load.max_scan_gap_ms, display_switch_scan_count());
}

cntrl::ui::AssetFonts fonts(embedded_fonts, sizeof(embedded_fonts) / sizeof(*embedded_fonts));
#ifdef CNTRL_DIAGNOSTICS
ScrollTimingProbe scroll_timing;
#endif
extern cntrl::Documents documents;
extern cntrl::GlobalCommands global_commands;
extern cntrl::GlobalSettings global_settings;
extern cntrl::ui::Languages languages;
extern cntrl::SongsTransfer songs_transfer;
extern cntrl::animation::Session splash_session;
extern cntrl::animation::Player splash_player;
extern cntrl::splash::Panels splash_panels;
font_assets::Files font_files;
TrsPorts trs_ports;
USBHost host;
USBHIDParser host_keyboard_parser(host);
KeyboardController host_keyboard(host);
cntrl::KeyboardInput keyboard_input;
void keyboard_press(int key) { keyboard_input.press(unsigned(key), host_keyboard.getModifiers()); }
class HostedMidi : public MIDIDevice {
public:
    explicit HostedMidi(USBHost &host) : MIDIDevice(host) {}
    uint32_t generation = 0;
protected:
    bool claim(Device_t *device, int type, const uint8_t *descriptors, uint32_t length) override {
        if (!MIDIDevice::claim(device, type, descriptors, length)) return false;
        ++generation; return true;
    }
} host_midi(host);
extern cntrl::StoredPatchSources patch_sources;
extern cntrl::Deployment deployment;
using UiOperation = cntrl::ui::Operation;
extern cntrl::ui::Application application;
extern cntrl::ui::SongSources song_sources;
PerformanceStatus performance_status();
bool midi_storage_idle();
void capture_disk_space();
cntrl::StartupCounter startup_counter;
MidiFileStorage midi_storage;
cntrl::midi::MidiFiles midi_files(midi_storage.filesystem, midi_storage.source,
    midi_storage.index, midi_storage.recording, midi_storage.entries, cntrl::target::midi_connections.count,
    "/cntrl/midi", "/cntrl/midi/.cntrl-playback-index");
cntrl::NavigationSnapshots invocation_navigation;
bool restoring_invocation = false;
cntrl::PatchExecutor *visiting_invocation = nullptr;

#if CNTRL_ORIGINAL_FIRMWARE
extern cntrl::ui::FirmwareVisit firmware_visit;
bool append_boot_record(uint32_t value);
#endif
DMAMEM cntrl::UsbSession usb_session;
DMAMEM uint16_t render_work[cntrl::target::maximum_display_area];
static_assert(cntrl::target::button_count == sizeof(button_bits), "Button declaration must match the input wiring");


class Board : public cntrl::KeyboardSink, public cntrl::ui::ApplicationHardware<Board>, public cntrl::Replies, public cntrl::animation::Replies, public cntrl::midi::Sink, public cntrl::PatchOutputs, public cntrl::ui::ApplicationServices
#if CNTRL_PANIC
    , public cntrl::PanicOutputs
#endif
#if CNTRL_ORIGINAL_FIRMWARE
    , public cntrl::ui::FirmwareVisitServices
#endif
{
public:
    auto &page_host() { return ui_; }
    void blank_performance() override { cntrl::ui::ApplicationHardware<Board>::blank_performance(); }
    bool stop_clock() { return cntrl::ui::ApplicationHardware<Board>::stop_clock(); }
    uint32_t milliseconds() const { return millis(); }
    uint32_t microseconds() const { return micros(); }
    unsigned midi_file_clock_outputs() const { return midi_files.player.clock_outputs(); }
    bool keyboard_connected() const { return usb_configuration != 0; }
    cntrl::midi::Bridge &midi_bridge() { return bridge_; }
    bool gate_midi_stream(const char *name, bool enabled) override {
        return midi_runtime_.streams().gate(name, enabled);
    }
    void configure_midi_streams(const cntrl::Document &document) override {
        pickup(document.pickup(), document.pickup_pairing_ms());
        midi_runtime_.streams().file_provider(&midi_files);
    }
    bool select_midi_streams(const cntrl::Document &document, unsigned node) override {
        unsigned scope;
        if (!document.stream_scope(node, scope)) return false;
        pickup(document.pickup(node), document.pickup_pairing_ms());
        if (document.midi_streams_size() != documents.document().midi_streams_size()
            || (document.midi_streams_size() && std::memcmp(document.midi_streams(), documents.document().midi_streams(), document.midi_streams_size())))
            return midi_runtime_.streams().select_external(document.midi_streams(), document.midi_streams_size(),
                midi_outputs(), document.nodes(), scope, midi_runtime_.stream_time(micros()));
        midi_runtime_.streams().select(scope, midi_runtime_.stream_time(micros()));
        return true;
    }
    bool select_song_midi_streams(const cntrl::Document *document, unsigned scope) override {
        auto &streams = midi_runtime_.streams();
        if (!document) { streams.clear_song(); return true; }
        return streams.select_external(document->midi_streams(), document->midi_streams_size(),
            midi_outputs(), document->nodes(), scope, midi_runtime_.stream_time(micros()), true);
    }
    cntrl::midi::TrsMode port_mode(unsigned jack) const { return trs_ports.mode(jack); }
    unsigned port_count() const { return cntrl::target::port_count; }
    auto &expression_controls() { return expression_.controls(); }
    cntrl::ExpressionPedals *expression_calibration() override { return &expression_controls(); }
    bool expression_available(unsigned jack) const override { return trs_ports.expression_pin(jack) >= 0; }
    auto &animation_session() { return splash_session; }
    bool display_priority_due() const { return switch_scan_due(); }
    bool display_busy() const { return display_dma_pending(); }
    PerformanceStatus status() const { return performance_status(); }
    void display_brightness(uint8_t value) { analogWrite(6, value); }
    void displayed() { midi_runtime_.displayed(); }
#if CNTRL_ORIGINAL_FIRMWARE
    cntrl::ui::FirmwareSelection firmware_selection() const override {
        const auto state = inspect_boot_selection(reinterpret_cast<const volatile uint32_t *>(0x60084000));
        return {state.next, state.returned, can_enter_stock(state)};
    }
    bool valid_exit(uint8_t pair) const override { return valid_exit_pair(pair); }
    bool storage_available() const override { return midi_storage.filesystem.available(); }
    bool configure_return(uint8_t pair, uint32_t token) override { return append_boot_record(visit_config | pair | (token ? 0x8000 : 0)); }
    bool consume_return(uint32_t token) override { return append_boot_record(visit_consumed | token); }
    void handoff_firmware() override { reboot_into(request_stock); }
    cntrl::BootFirmware boot_firmware() const override {
        const auto state = inspect_boot_selection(reinterpret_cast<const volatile uint32_t *>(0x60084000));
        return state.choice == BootChoice::stock ? cntrl::BootFirmware::stock : cntrl::BootFirmware::cntrl;
    }
    const char *save_boot_firmware(cntrl::BootFirmware firmware) override;
    CNTRL_FLASH_ROUTINE(board_doom_available)
    static bool doom_available() {
#if CNTRL_DOOM
        return doom_startup(reinterpret_cast<const volatile uint32_t *>(doom_origin + 0x1000));
#else
        return false;
#endif
    }
    CNTRL_FLASH_ROUTINE(board_launch_doom)
    bool launch_doom() override {
        if (!doom_available() ||
#if CNTRL_DOOM
            usb_session.active() || !SD.exists(cntrl::doom_asset_path) ||
#endif
            inspect_boot_selection(reinterpret_cast<const volatile uint32_t *>(0x60084000)).choice != BootChoice::cntrl) return false;
        reboot_into(request_doom);
    }
    [[noreturn]] CNTRL_FLASH_ROUTINE(board_reboot_into)
    static void reboot_into(uint32_t request) {
        USB1_USBCMD = 2; USBPHY1_CTRL_SET = 0x80000000;
        delay(100); __disable_irq();
        *reinterpret_cast<volatile uint32_t *>(boot_request_register) = request;
        __asm__ volatile("dsb" ::: "memory");
        SCB_AIRCR = 0x05fa0004;
        __asm__ volatile("dsb" ::: "memory");
        while (true) __asm__ volatile("wfi");
    }
    bool switch_invocation(cntrl::PatchExecutor &execution) const override {
#if CNTRL_SWITCHES
        return switches.owns(execution);
#else
        (void)execution; return false;
#endif
    }
#endif
    unsigned display_count() const override { return display_.count(); }
    unsigned display_pixels() const override { return cntrl::ui::count_display_pixels(cntrl::target::viewports); }
    const char *display_id(unsigned index) const override {
        return index < cntrl::target::display_count ? cntrl::target::display_ids[index] : nullptr;
    }
    unsigned input_count() const override { return cntrl::target::button_count; }
    const char *input_label(unsigned index) const override {
        return index < cntrl::target::button_count ? cntrl::target::button_labels[index] : "";
    }
    unsigned control_input(cntrl::ControlRole role) const override {
        const auto &controls = cntrl::target::controls;
        const unsigned indices[] = {controls.previous, controls.next, controls.confirm,
            controls.previous_section, controls.next_section, controls.back};
        return indices[unsigned(role)];
    }
    const char *control_label(cntrl::ControlRole role) const override { return input_label(control_input(role)); }

    cntrl::midi::Outputs midi_outputs() const override { return cntrl::target::midi_connections; }
    unsigned memory_capacity() const override { return cntrl::target::memory_capacity; }
    unsigned memory_runtime() const override { return cntrl::target::memory_runtime; }
    uint32_t application_time() const override { return millis(); }
    bool tap_clock() override { ui_.pages_.tap_clock(millis()); return true; }
    unsigned display_tempo() const override { return ui_.pages_.display_tempo(); }
    bool song_transfer_busy() const override { return songs_transfer.busy(); }
    bool switch_editor_open() const override {
#if CNTRL_SWITCHES
        return switches.open();
#else
        return false;
#endif
    }
    bool switch_performance_active() const override {
#if CNTRL_SWITCHES
        return switches.performance();
#else
        return false;
#endif
    }
    bool scene_active() const override {
#if CNTRL_SWITCHES
        return switches.scene_active();
#else
        return false;
#endif
    }
    bool scene_owns_song_navigation() const override {
#if CNTRL_SWITCHES
        return switches.scene_owns_song_navigation();
#else
        return false;
#endif
    }
    uint8_t scene_page_chord(unsigned i) const override {
#if CNTRL_SWITCHES
        return switches.page_chord(i);
#else
        (void)i; return 0;
#endif
    }
    void refresh_switches() override {
#if CNTRL_SWITCHES
        if (switches.open()) switches.refresh();
#endif
    }
    void open_switch_editor(const cntrl::Document &document, uint64_t held) override {
#if CNTRL_SWITCHES
        enter_switches(document, uint32_t(held));
#else
        (void)document; (void)held;
#endif
    }
    bool shift_switch_editor(bool backwards) override {
#if CNTRL_SWITCHES
        return switches.shift(backwards);
#else
        (void)backwards; return false;
#endif
    }
    using RuntimeState = cntrl::ui::RuntimeState;
    RuntimeState runtime;
#if CNTRL_ORIGINAL_FIRMWARE
    bool supports_function(unsigned function) const override { return function == 1; }
    bool stock_firmware(uint8_t pair, const cntrl::SongContinuation *continuation = nullptr) override { return firmware_visit.request(pair, continuation); }
#endif
#if CNTRL_SWITCHES
    cntrl::Switches switches{*this, *this, patch_sources};
    unsigned switch_capacity() const override { return cntrl::target::max_switches; }
#endif
    bool configuration_locked() const override { return application.patch_pending()
        || midi_files.storage_busy()
#if CNTRL_SWITCHES
        || switches.open()
#endif
        ; }
    bool send_patch(unsigned owner, const char *output, const uint8_t *bytes, unsigned n) override {
        const auto *connection = midi_outputs().find(output);
        return connection && available(output) && bridge_.owned_stream(owner, connection->route, bytes, n);
    }
    cntrl::midi::Bridge::Delivery patch_delivery(unsigned owner) const override { return bridge_.delivery(owner); }
    void cancel_patch(unsigned owner) override { bridge_.cancel_owner(owner); }
    const cntrl::midi::MidiState *midi_state() const override { return &cntrl::midi::Sink::state(); }
    bool can_read_output(const char *name) const override {
        const auto *output = midi_outputs().find(name);
        return output && bridge_.ready_for_patch_read(output->route);
    }
    bool play_midi_file(unsigned owner, const cntrl::midi::PlayMidiFilePatch &settings) override {
        return midi_files.play(owner, settings);
    }
    cntrl::midi::Bridge::Delivery midi_file_delivery(unsigned owner) const override { return midi_files.player.delivery(owner); }
    void cancel_midi_file(unsigned owner) override { if (!midi_files.looper.owned() && owner == midi_files.player.owner()) midi_files.player.cancel(); }
    bool record_midi_file(const cntrl::midi::RecordMidiFilePatch &settings) override {
        return midi_files.record(settings, startup_counter.count,
            startup_counter.status == cntrl::StartupCounter::Status::ready, micros());
    }
    bool looper_action(unsigned action, const char *filename) override { return ui_.looper_action(action,filename); }
    bool finish_midi_file() override { return midi_files.finish_recording(micros()); }
    bool record_midi_scene(const cntrl::midi::RecordMidiFilePatch &settings) override {
        return midi_files.record(settings, startup_counter.count,
            startup_counter.status == cntrl::StartupCounter::Status::ready, micros(), true);
    }
    cntrl::midi::MidiFiles *midi_scene_files() override { return &midi_files; }
    bool prepare_midi_scene(const cntrl::Document &document) override { return ui_.prepare_midi_scene(document); }
    uint64_t midi_scene_beat() override { return ui_.looper_position(); }
    bool looper_storage_ready() const { return midi_storage_idle(); }
    FLASHMEM bool state(unsigned operation, uint32_t value) override { return application.state(operation, value, *this); }
    bool song_navigation_active() const override { return application.song_navigation_active(); }
    bool show_switch_performance() const override { return !application.settings_frontmost(); }
    void scene_panels(cntrl::ScenePanel &scene, cntrl::ScenePanel &song, cntrl::ScenePanel &setlist, const cntrl::Document &document, const uint8_t *binding) const override { application.scene_panels(scene, song, setlist, document, binding); }
    const cntrl::Document *artwork_document(uint32_t generation) const override {
#if CNTRL_SWITCHES
        return switches.artwork_document(generation);
#else
        (void)generation; return nullptr;
#endif
    }
    const uint8_t *setup_navigation() const override { return application.layout.navigation(); }
    bool song_boundary() const override { return application.song_boundary(); }
    bool song_style(cntrl::ScreenGraphics &style) const override { return application.song_style(style); }
    FLASHMEM bool banked(const cntrl::Document &document, unsigned node) override { return application.activate_banked(document, node); }
    cntrl::midi::Bridge::Delivery bind_controls(const cntrl::Document &document, unsigned node, cntrl::PatchExecutor &invocation) override {
#if CNTRL_SWITCHES
        return switches.bind_controls(document, node, invocation);
#else
        (void)document; (void)node; (void)invocation;
        return cntrl::midi::Bridge::Delivery::cancelled;
#endif
    }
    bool binding_context(const cntrl::Document *document = nullptr, unsigned song = ~0u) override {
        return switches.binding_context(document, song);
    }
    bool stock(uint8_t pair, cntrl::PatchExecutor &invocation) override {
#if CNTRL_ORIGINAL_FIRMWARE
        return firmware_visit.stock(pair, invocation);
#else
        (void)pair; (void)invocation; return false;
#endif
    }
    void validation(bool begin) override { application.controller().validation(begin); }
    void validation_context(cntrl::PatchExecutor &invocation, bool begin) override {
        (void)invocation;
        application.controller().validation(begin);
    }
    bool prepare_invocation(cntrl::PatchExecutor &invocation) override {
        if (!bridge_.retain_owner(invocation.owner())) return false;
        if (!retain_owner_state(&invocation, invocation.owner())) { bridge_.release_owner(invocation.owner()); return false; }
        activate_owner_state(&invocation, invocation.owner());
        if (invocation.persistent()) return true;
        if (invocation_navigation.put(invocation, application.controller().navigation())) return true;
        release_owner_state(&invocation);
        bridge_.release_owner(invocation.owner()); return false;
    }
    void release_invocation(cntrl::PatchExecutor &invocation) override {
        invocation_navigation.erase(invocation); bridge_.release_owner(invocation.owner());
        release_owner_state(&invocation);
    }
    bool retain_owner(cntrl::PatchExecutor &invocation) override {
        if (!bridge_.retain_owner(invocation.owner())) return false;
        if (retain_owner_state(&invocation, invocation.owner())) return true;
        bridge_.release_owner(invocation.owner()); return false;
    }
    void release_retained_owner(cntrl::PatchExecutor &invocation) override {
        release_owner_state(&invocation); bridge_.release_owner(invocation.owner());
    }
    bool prepare_message(cntrl::PatchExecutor &invocation, const char *name, const uint8_t *bytes, unsigned length) override {
        const auto *output = midi_outputs().find(name);
        return output && reserve_owner_stream(&invocation, invocation.owner(), output->route, bytes, length);
    }
    bool prepare_owner_cycle(cntrl::PatchExecutor &invocation) override {
        activate_owner_state(&invocation, invocation.owner());
        return cntrl::midi::Sink::prepare_owner_cycle(&invocation);
    }
    bool preview_state(unsigned operation, uint32_t value) override {
#if CNTRL_SWITCHES
        if (operation == 11 || operation == 12) return switches.open();
#endif
        return application.controller().preview_state(operation, value);
    }
    bool selection(unsigned operation, const cntrl::Document *&document, unsigned &node) override {
        if (!documents.document().valid() || !documents.document().page_layout().controllers()) return false;
        return application.controller().selection(operation, document, node);
    }
    void selection_complete(unsigned operation) override { application.controller().selection_complete(operation); }
    CNTRL_FLASH_ROUTINE(board_prepare_scene_departure)
    cntrl::midi::Bridge::Delivery prepare_scene_departure(cntrl::PatchExecutor &invocation) override {
#if CNTRL_SWITCHES
        return switches.prepare_scene_departure(invocation);
#else
        return cntrl::PatchOutputs::prepare_scene_departure(invocation);
#endif
    }
    cntrl::midi::Bridge::Delivery prepare_leave(cntrl::PatchExecutor &invocation) override {
#if CNTRL_SWITCHES
        if (switches.open()) {
            auto result = switches.prepare_leave(invocation);
            if (result != cntrl::midi::Bridge::Delivery::complete) return result;
        }
#else
        (void)invocation;
#endif
        return bridge_.idle() ? cntrl::midi::Bridge::Delivery::complete : cntrl::midi::Bridge::Delivery::pending;
    }
#if CNTRL_SWITCHES
    void enter_switches(const cntrl::Document &document, uint32_t held) { bridge_.configure(false); switches.enter(document, held); }
    bool leave_switches() {
        bridge_.configure(runtime.interface);
        const bool performance = performance_switches_; performance_switches_ = false; return performance;
    }
#endif
#if CNTRL_PANIC
    cntrl::Panic panic{*this, *this};
    bool panic_owns_midi = false;
    void leave_panic() {
        panic.leave();
        if (panic_owns_midi) bridge_.configure(runtime.interface);
        panic_owns_midi = false;
    }
    bool transmit(const char *output, const uint8_t *bytes) override {
        const auto *connection = midi_outputs().find(output);
        return connection && submit(connection->route, {uint8_t(bytes[0] >> 4), {bytes[0], bytes[1], bytes[2]}});
    }
#endif
#if CNTRL_CABLE_TEST
    cntrl::CableTest cable_test{*this, cntrl::target::cable_connections, cntrl::target::cable_connections.count};
    void leave_cable_test() {
        if (cable_test.enabled()) bridge_.configure(runtime.interface);
        cable_test.leave();
    }
#endif
    bool supports_keyboard() const override { return true; }
    bool keyboard_report(const cntrl::KeyboardReport &report) override {
        keyboard_modifier_keys = report.modifiers;
        std::memcpy(keyboard_keys, report.keys, 6);
        return usb_keyboard_send() == 0;
    }
    bool supports_trs_mode(unsigned jack, cntrl::midi::TrsMode mode) const override {
        return jack < cntrl::target::port_count && mode <= cntrl::midi::TrsMode::aux;
    }
    void configure_trs_ports(const uint8_t *modes) override {
        for (const auto &endpoint : midi_outputs()) {
            const auto binding = cntrl::device::midi_binding(endpoint);
            if (binding.driver == cntrl::device::MidiDriver::configurable &&
                uint8_t(trs_ports.mode(binding.index)) != modes[binding.index]) {
                bridge_.disconnect_output(endpoint.route);
                forget_output(endpoint.route);
                midi_files.forget_input(endpoint.route);
            }
        }
        trs_ports.configure(modes);
    }
    void begin() {
        if (!bridge_.prepare() || !midi_runtime_.prepare(midi_outputs())) error(cntrl::ui::i18n::text(cntrl::ui::i18n::Message::target_midi_memory_unavailable));
        Serial1.begin(31250);
        Serial2.begin(31250);
        host.begin();
    }
    bool supports(const char *output) const override { const auto *endpoint = midi_outputs().find(output); return endpoint && endpoint->output; }
    bool available(const char *output) const {
        const auto *connection = midi_outputs().find(output);
        if (!connection || !connection->output) return false;
        switch (connection->transport) {
        case cntrl::midi::OutputTransport::physical:
            {
                const auto binding = cntrl::device::midi_binding(*connection);
                if (binding.driver == cntrl::device::MidiDriver::missing) return false;
                if (binding.driver == cntrl::device::MidiDriver::configurable &&
                    !cntrl::midi::midi_output(trs_ports.mode(binding.index))) return false;
            }
#if CNTRL_CABLE_TEST
            return !cable_test.enabled();
#else
            return true;
#endif
        case cntrl::midi::OutputTransport::usb_device: return bridge_.usb_enabled(connection->route) && usb_configuration != 0;
        case cntrl::midi::OutputTransport::usb_host: return bridge_.usb_enabled(connection->route) && bool(host_midi);
        }
        return false;
    }
    bool supports_font(unsigned font, unsigned size) const override {
        return fonts.supports(font, size);
    }
    bool supports_font_asset(uint32_t key, unsigned size) const override { return font_files.supports(key, size); }
    bool begin_fonts(unsigned count) override { return font_assets::cache.begin(count); }
    CNTRL_FLASH_ROUTINE(board_prepare_pages)
    bool prepare_pages(const cntrl::Document &document) override {
        if (!ui_.prepare_display(document)) return false;
        if (!application.prepare_pages(document)) return false;
        if (!midi_runtime_.streams().prepare_load(document.midi_streams(), document.midi_streams_size(),
            midi_outputs(), document.nodes(), midi_runtime_.stream_time(micros()))) {
            application.finish_pages(false);
            return false;
        }
        if (!midi_runtime_.prepare_arpeggiator_configuration(document.arpeggiator_settings(),*this,midi_outputs())) {
            midi_runtime_.streams().finish_load(false);
            application.finish_pages(false);
            return false;
        }
        return true;
    }
    unsigned capture_contexts(unsigned inputs, unsigned channels) const override {
        unsigned selected_channels = 0, count = 0;
        for (unsigned i = 0; i < 16; ++i) selected_channels += bool(channels & (1u << i));
        for (const auto &connection : midi_outputs()) if (connection.input && (inputs & (1u << connection.route))) {
            const unsigned cables = connection.transport == cntrl::midi::OutputTransport::physical ? 1
                : connection.transport == cntrl::midi::OutputTransport::usb_device ? MIDI_NUM_CABLES : 16;
            count += cables * selected_channels;
        }
        return count;
    }
    CNTRL_FLASH_ROUTINE(board_finish_pages)
    void finish_pages(bool commit) override {
        ui_.finish_display(commit);
        midi_runtime_.streams().finish_load(commit);
        midi_runtime_.finish_arpeggiator_configuration(commit);
        application.finish_pages(commit);
        midi_runtime_.finish_setup_change(commit);
    }
    bool stage_font(uint32_t key, unsigned size) override { return font_files.stage(key, size); }
    void finish_fonts(bool commit) override {
        if (commit) renderer_.invalidate();
        font_assets::cache.finish(commit);
    }
    bool output_idle() const override { return bridge_.idle() && trs_ports.idle(); }
    void finish_state_restore() override { midi_runtime_.finish_setup_change(true); }
    CNTRL_FLASH_ROUTINE(board_configuration_handoff)
    bool configuration_handoff() override {
        if (!midi_runtime_.changing_setup()) {
#if CNTRL_SWITCHES
            switches.stop(); performance_switches_ = false;
#endif
            page_host().stop_setup();
        }
        return midi_runtime_.configuration_handoff(*this) && !song_transfer_busy();
    }
    void set_usb_midi(bool device, bool host) override {
        bridge_.configure_usb(device, host, millis());
    }
    void set_midi_interface(bool enabled) override {
        runtime.interface = enabled;
#if CNTRL_SWITCHES
        if (switches.open() && !switches.performance()) return;
#endif
#if CNTRL_PANIC
        if (panic_owns_midi) return;
#endif
#if CNTRL_CABLE_TEST
        if (cable_test.enabled()) return;
#endif
        bridge_.configure(enabled);
    }
    unsigned display_width() const override { return cntrl::ui::minimum_display_width(display_); }
    unsigned display_height() const override { return cntrl::ui::minimum_display_height(display_); }
    bool send(const char *output, const uint8_t *data, unsigned length) override {
        const auto *connection = midi_outputs().find(output);
        if (!connection || length > 14 || !available(output)) return false;
        return bridge_.pedal(connection->route, data, length);
    }
    // Keep the transport backend in flash to leave RAM1 for runtime state.
    FLASHMEM bool write_packet(unsigned route, const cntrl::midi::Packet &p) override {
        CNTRL_RUNTIME_TRACE(midi_write);
        CNTRL_RUNTIME_PACKET(route, p.packed(route));
        if (!bridge_.usb_enabled(route)) return false;
        const auto *connection = midi_outputs().route(route);
        if (!connection) return false;
        const auto binding = cntrl::device::midi_binding(*connection);
        const unsigned n = p.size();
        HardwareSerial *serial;
        switch (binding.driver) {
        case cntrl::device::MidiDriver::usb_device:
            if (binding.index == 2 && !hosted_forward_active()) return false;
            return usb_midi_try_write_packed(p.packed(binding.index));
        case cntrl::device::MidiDriver::usb_host: return host_midi.try_write_packed(p.packed(binding.index));
        case cntrl::device::MidiDriver::configurable: return trs_ports.send(binding.index, p.bytes, n);
        case cntrl::device::MidiDriver::din: serial = &Serial1; break;
        case cntrl::device::MidiDriver::trs: serial = &Serial2; break;
        default: return false;
        }
        return unsigned(serial->availableForWrite()) >= n && serial->write(p.bytes, n) == n;
    }
    void packet_sent(unsigned route, const cntrl::midi::Packet &packet) override {
        if (!midi_runtime_.monitor().active()) return;
        const auto *connection = midi_outputs().route(route);
        const auto binding = cntrl::device::midi_binding(*connection);
        bool diagnostic_traffic = false;
#if CNTRL_CABLE_TEST
        diagnostic_traffic = cable_test.enabled();
#endif
        midi_runtime_.monitor().packet(cntrl::midi::Monitor::Direction::outgoing, route,
            connection->transport == cntrl::midi::OutputTransport::physical ? 0 : binding.index, packet, micros(), diagnostic_traffic);
    }
    cntrl::midi::Monitor &midi_monitor() { return midi_runtime_.monitor(); }
    cntrl::midi::MidiArpeggiator &arpeggiator() { return midi_runtime_.arpeggiator; }
    cntrl::TextMessages &text_messages() { return midi_runtime_.text_messages; }
    void midi_reset() { midi_runtime_.reset(*this); }
    void midi_status(unsigned route) { midi_runtime_.status(bridge_, route, documents.document(), *this); }
    void midi_uart_counters(unsigned route, uint32_t &drops, uint32_t &latches) {
        const auto *connection = midi_outputs().route(route);
        if (!connection) return;
        const auto driver = cntrl::device::midi_binding(*connection).driver;
        auto *serial = driver == cntrl::device::MidiDriver::din ? &Serial1
            : driver == cntrl::device::MidiDriver::trs ? &Serial2 : nullptr;
        if (serial) { drops = serial->rxSoftwareDrops(); latches = serial->rxOverrunLatches(); }
    }
    void midi_stream_status() { midi_runtime_.stream_status(*this); }
    bool midi_file_assets_busy() {
        return midi_files.storage_busy() || midi_files.player.active() || midi_files.player.cleaning()
            || midi_files.recorder.active() || midi_runtime_.streams().file_sources_open();
    }
    bool global_setting(unsigned field, uint32_t value, bool clear) override { return global_commands.request(field, value, clear); }
    const cntrl::GlobalSettings::Values *global_values() const override { return &global_settings.values(); }
    FLASHMEM cntrl::LanguagePreparation prepare_language(const char *tag) override { return languages.prepare(tag); }
    void finish_language(bool commit) override;
    bool request_language(const char *tag) override { return global_commands.request_language(tag); }
    bool language_change_pending() const override { return global_commands.language_pending(); }
    bool language_available(const char *tag) const override { return languages.available(tag); }
    const char *current_language() const override { return languages.current(); }
    FLASHMEM unsigned language_count() const override { return languages.count(); }
    const char *language_tag(unsigned index) const override { return languages.tag(index); }
    const char *language_name(unsigned index) const override { return languages.name(index); }
    FLASHMEM bool global_settings_busy() override {
        const auto loop = midi_files.looper.state();
        auto &streams = midi_runtime_.streams();
        bool claims = false; each_source([&](unsigned) { claims = true; });
        return claims || !output_idle() || midi_files.storage_busy() || midi_files.player.active() || midi_files.player.cleaning()
            || midi_files.recorder.active() || midi_files.looper.unsaved()
            || (loop != cntrl::midi::MidiLooper::State::empty && loop != cntrl::midi::MidiLooper::State::stopped)
            || arpeggiator().state() != cntrl::midi::MidiArpeggiator::State::stopped || ui_.pages_.generator.running()
            || streams.pending() || streams.voices() || streams.recovery() || streams.clock_outputs() || streams.lfo_status().running;
    }
    FLASHMEM bool heap_diagnostic_ready() {
        auto &streams = midi_runtime_.streams();
        const auto loop = midi_files.looper.state();
        if (configuration_locked() || documents.busy() || !output_idle() || loop_cleaning() || loop_control_reset_pending()
            || midi_files.player.active() || midi_files.player.cleaning() || midi_files.recorder.active()
            || (loop != cntrl::midi::MidiLooper::State::empty && loop != cntrl::midi::MidiLooper::State::stopped)
            || arpeggiator().state() != cntrl::midi::MidiArpeggiator::State::stopped
            || ui_.pages_.generator.running() || streams.pending() || streams.voices() || streams.recovery()
            || streams.clock_outputs() || streams.lfo_status().running) return false;
        bool active = false;
        each_source([&](unsigned) { active = true; });
        return !active;
    }
    void scanned(uint32_t gap) { midi_runtime_.scanned(gap); }
#ifdef CNTRL_DIAGNOSTICS
    void timing_mode(bool enabled) {
        if (enabled) {
            scroll_timing.arm();
            analogWrite(6, runtime.brightness);
        }
        else {
            scroll_timing.stop(); renderer_.invalidate();
            documents.redraw();
            analogWrite(6, ui_.hardware_brightness());
        }
    }

#endif
    void set_animation_color_cycle(bool enabled) override {
        if (!splash_player.set_color_cycle(enabled)) error(cntrl::ui::i18n::text(cntrl::ui::i18n::Message::target_animation_color_memory));
    }
    bool reply_ready() const override { return usb_session.reply_ready(); }
    void reply(const char *text) override {
        if (!std::strncmp(text, "CNTRL READY ", 12)) {
            char response[448];
            if (!deployment.ready()) {
                std::snprintf(response, sizeof(response), "CNTRL ERROR deployment-recovery model=mc6-pro git=%07x",
                    unsigned(cntrl_build_revision));
                usb_session.reply(response);
                return;
            }
            char status[192]; startup_counter.usb_status(text, status, sizeof(status));
            std::snprintf(response, sizeof(response), "%s persistent_format=%u persistent_root=%lu model=mc6-pro git=%07x", status,
                cntrl::binary::development_format, (unsigned long)deployment.root(), unsigned(cntrl_build_revision));
            append_cpu_status(response, sizeof(response));
            usb_session.reply(response);
        } else usb_session.reply(text);
    }
    void data(const uint8_t *bytes, unsigned length) override { usb_session.data(bytes, length); }
    void detach() {
        cntrl::device::detach_usb_device();
        for (const auto &endpoint : midi_outputs())
            if (endpoint.transport == cntrl::midi::OutputTransport::usb_device) bridge_.disconnect_output(endpoint.route);
            else if (endpoint.transport == cntrl::midi::OutputTransport::usb_host) bridge_.discard_forwarded(endpoint.route);
    }
    void publish(const char *name) {
        if (!cntrl::device::publish_hosted_midi(name)) error(cntrl::ui::i18n::text(cntrl::ui::i18n::Message::target_usb_descriptor_failed));
    }
    void attach() { cntrl::device::attach_usb_device(); }
    void clear_device() {
        for (const auto &endpoint : midi_outputs())
            if (endpoint.transport == cntrl::midi::OutputTransport::usb_host
                || !std::strcmp(endpoint.name, "usb-host-return")) bridge_.disconnect_output(endpoint.route);
    }
    void stop_forwarding() {
        for (const auto &endpoint : midi_outputs())
            if (endpoint.transport == cntrl::midi::OutputTransport::usb_host
                || !std::strcmp(endpoint.name, "usb-host-return")) bridge_.discard_forwarded(endpoint.route);
    }
    bool hosted_forward_active() const {
        const auto &setup = documents.document();
        return hosted_forward_.active(host_midi.generation) && cntrl::device::hosted_midi_visible() && host_midi
            && setup.valid() && setup.forward_device_to_host() && setup.usb_device_midi() && setup.usb_host_midi();
    }
    void midi_transport_poll() {
        host.Task();
        const auto &setup = documents.document();
        bool enabled = setup.valid() && setup.forward_device_to_host() && setup.usb_device_midi() && setup.usb_host_midi();
        const auto *product = host_midi.product();
        const char *name = product && product[0] ? reinterpret_cast<const char *>(product) : "USB MIDI"; // i18n: preserve USB descriptor identity
        hosted_forward_.poll(enabled, bool(host_midi), host_midi.generation, name, millis(),
            documents.busy() || usb_session.active() || usb_session.output_pending(), *this);
    }
    bool midi_host_connected() const { return bool(host_midi); }
    bool midi_device_connected() const { return usb_configuration != 0; }
    uint64_t midi_endpoint_identity(unsigned route) {
        const auto *endpoint = midi_outputs().route(route);
        if (!endpoint) return 0;
        if (endpoint->transport == cntrl::midi::OutputTransport::physical) return route + 1;
        if (endpoint->transport == cntrl::midi::OutputTransport::usb_host) {
            if (host_midi) {
                const auto *serial = host_midi.serialNumber();
                uint64_t identity = uint64_t(host_midi.idVendor()) << 32 | uint64_t(host_midi.idProduct()) << 16;
                if (serial && *serial) {
                    for (; *serial; ++serial) identity = (identity ^ *serial) * 1099511628211ull;
                } else identity = (identity ^ host_midi.generation) * 1099511628211ull;
                stream_identities_[route] = identity;
            }
        } else {
            bool connected = usb_configuration != 0;
            if (connected && !stream_device_connected_) ++stream_device_generation_;
            stream_device_connected_ = connected;
            stream_identities_[route] = uint64_t(stream_device_generation_) << 32 | (route + 1);
        }
        return stream_identities_[route];
    }
    uint64_t midi_endpoint_generation(unsigned route) {
        const auto *endpoint = midi_outputs().route(route);
        if (!endpoint || endpoint->transport == cntrl::midi::OutputTransport::physical) return 0;
        return endpoint->transport == cntrl::midi::OutputTransport::usb_host ? host_midi.generation : stream_device_generation_;
    }
    bool midi_document_valid() const { return !deployment.pending() && deployment.ready() && documents.document().valid(); }
    unsigned midi_source_count() const { return 4; }
    cntrl::midi::MidiFiles &runtime_midi_files() { return midi_files; }
    cntrl::ui::Pages &runtime_pages() { return ui_.pages_; }
    void midi_flush() { cntrl::device::flush_usb_midi(); }
#if CNTRL_SWITCHES
    bool midi_trigger(unsigned input, unsigned, const cntrl::midi::Packet &packet, uint32_t) {
        return switches.midi_trigger(input, packet);
    }
    bool scene_midi(unsigned input, unsigned cable, const cntrl::midi::Packet &packet) { return song_sources.scene_midi(input, cable, packet); }
    bool inspect_scene(const cntrl::Document *document, unsigned node) override {
        return document ? switches.inspect(*document, node) : switches.inspect_active();
    }
    void finish_scene_inspection() override { switches.finish_inspection(); }
    cntrl::Pane scene_inspection(unsigned window, unsigned windows) const override {
        return switches.inspection_pane(window, windows);
    }
    void midi_switch_tick(uint32_t now) {
        switches.tick(now, uint32_t(application.held));
        if (switches.revision() == binding_revision_) return;
        binding_revision_ = switches.revision();
        if (switches.performance()) {
            performance_switches_ = true; application.bindings_enter();
            animation_session().stop();
            bridge_.configure(runtime.interface);
            cntrl::ExpressionAssignment assignments[4];
            for (unsigned i = 0; i < 4; ++i) assignments[i] = switches.expression(i);
            expression_.controls().configure(assignments, midi_outputs());
        } else if (documents.document().valid()) expression_.controls().configure(documents.document().page_settings().expression, midi_outputs());
    }
    unsigned binding_revision_ = 0;
    bool performance_switches_ = false;
#endif
    bool midi_read_event(unsigned source, cntrl::midi::InputEvent &event) {
        if (source == 0) {
            if (!usb_configuration) return false;
            uint32_t packet = usb_midi_read_message();
            if (!packet) return false;
            const auto *input = cntrl::device::midi_endpoint(midi_outputs(), cntrl::device::MidiDriver::usb_device);
            event.input = input ? input->route : cntrl::midi::InputEvent::absent;
            event.clock_source = (packet >> 4) & 15;
            event.cable = event.clock_source;
            event.packetized = true;
            event.packet = {uint8_t(packet & 15), {uint8_t(packet >> 8), uint8_t(packet >> 16), uint8_t(packet >> 24)}};
            if (event.clock_source == 6) {
                const auto *hosted = cntrl::device::midi_endpoint(midi_outputs(), cntrl::device::MidiDriver::usb_host);
                if (hosted_forward_active() && hosted) {
                    event.forward = hosted->route; event.relay = true;
                }
                return true;
            }
            const auto *output = event.clock_source < 2 ?
                cntrl::device::midi_endpoint(midi_outputs(), event.clock_source ? cntrl::device::MidiDriver::trs : cntrl::device::MidiDriver::din) :
                cntrl::device::midi_endpoint(midi_outputs(), cntrl::device::MidiDriver::configurable, event.clock_source - 2);
            if (output) event.forward = output->route;
            return true;
        }
        if (source < 3) {
            HardwareSerial &serial = source == 1 ? Serial1 : Serial2;
            int byte = serial.read(); if (byte < 0) return false;
            const auto *input = cntrl::device::midi_endpoint(midi_outputs(), source == 1 ? cntrl::device::MidiDriver::din : cntrl::device::MidiDriver::trs);
            const auto *output = cntrl::device::midi_endpoint(midi_outputs(), cntrl::device::MidiDriver::usb_device, source - 1);
            event.input = input ? input->route : cntrl::midi::InputEvent::absent; event.byte = uint8_t(byte);
            event.forward = output ? output->route : cntrl::midi::InputEvent::absent; event.clock_source = source + 15;
            event.cable_input = source - 1;
            return true;
        }
        const auto *input = cntrl::device::midi_endpoint(midi_outputs(), cntrl::device::MidiDriver::usb_host);
        event.input = input ? input->route : cntrl::midi::InputEvent::absent;
        uint32_t packet = host_midi.read_packed();
        if (!packet) return false;
        unsigned cable = (packet >> 4) & 15;
        event.cable = cable;
        event.clock_source = 18 + cable;
        event.packetized = true;
        event.packet = {uint8_t(packet & 15), {uint8_t(packet >> 8), uint8_t(packet >> 16), uint8_t(packet >> 24)}};
        const auto *output = cntrl::device::midi_endpoint(midi_outputs(), cntrl::device::MidiDriver::usb_device, 2);
        if (!cable && hosted_forward_active() && output) {
            event.forward = output->route; event.relay = true;
        }
        return true;
    }
    void poll() {
        if (deployment.pending() || !deployment.ready()) {
            // Keep recovery USB commands responsive without queuing musical
            // input to replay against the newly selected collection.
            host.Task();
            const uint32_t begin = micros();
            for (unsigned source = 0; source < midi_source_count(); ++source) {
                for (unsigned i = 0; i < 64 && uint32_t(micros() - begin) < 250; ++i) {
                    cntrl::midi::InputEvent ignored;
                    if (!midi_read_event(source, ignored)) break;
                }
            }
        } else {
            const CpuWorkScope work(cpu_load, CpuWork::midi);
            midi_runtime_.poll(*this);
        }
        if (usb_session.output_pending() && Serial.availableForWrite() > 0) {
            unsigned n = usb_session.output_size();
            unsigned room = Serial.availableForWrite();
            if (n > room) n = room;
            usb_session.sent(Serial.write(usb_session.output(), n));
        }
    }
    void load_expression_calibrations() { expression_.controls().load_calibrations(); }
    void poll_expression(uint32_t now) {
        if (!documents.document().valid()) return;
        expression_.poll(now, [](unsigned i) { return trs_ports.expression_pin(i); },
            [this](const char *out) {
#if CNTRL_PANIC
                if (panic_owns_midi) return false;
#endif
#if CNTRL_CABLE_TEST
                if (cable_test.enabled()) return false;
#endif
                return available(out) && !documents.busy() && !documents.dirty();
            },
            [this](unsigned input, const char *out, const uint8_t *bytes) {
                const auto *connection = midi_outputs().find(out);
                return connection && !application.patch_pending() && output_idle()
                    && bridge_.pedal(connection->route, bytes, 3, 256 + input);
            });
    }
    void display(uint32_t now, bool transfer_busy) {
#ifdef CNTRL_DIAGNOSTICS
        if (scroll_timing.active()) { if (!display_dma_pending()) scroll_timing.poll(micros()); return; }
#endif
        cntrl::ui::ApplicationHardware<Board>::display(now, transfer_busy);
    }
private:

    ExpressionPedals expression_;
    BoardDisplay display_;
    cntrl::midi::Bridge bridge_{cntrl::target::midi_connections};
    cntrl::midi::Runtime midi_runtime_;
    uint64_t stream_identities_[cntrl::midi::max_routes] = {};
    uint32_t stream_device_generation_ = 0;
    bool stream_device_connected_ = false;
    cntrl::midi::UsbMidiForward hosted_forward_;
    cntrl::ui::Renderer renderer_{display_, fonts, render_work, cntrl::target::maximum_display_area};
    cntrl::ui::PageHost<Board> ui_{*this, application, documents, display_, fonts, renderer_, cntrl::target::controls};
};

Board board;
cntrl::device::SdFileSystem setup_filesystem;
cntrl::Deployment deployment(setup_filesystem);
cntrl::StateTransfer state_transfer(setup_filesystem);
cntrl::device::SdFile setup_reader, setup_writer;
cntrl::SetupFiles card(setup_filesystem, setup_reader, setup_writer);
cntrl::BundledStorage setup_storage(card, board);
cntrl::Controller primary_controller(board, board, patch_sources, cntrl::Switches::capacity);
// Document bytes are allocated from RAM2's heap as needed.
DMAMEM cntrl::Documents documents(setup_storage, board, primary_controller, board);
cntrl::GlobalSettings global_settings(setup_filesystem);
cntrl::ui::Languages languages(setup_filesystem);
cntrl::GlobalCommands global_commands(global_settings, documents, board, board);
cntrl::StoredPatchSources patch_sources(setup_storage.setups());
cntrl::BundleTransfer bundle_transfer(setup_storage, documents, board, board);
extern cntrl::Songs songs;

cntrl::device::SdFile song_writer;
cntrl::SlotStorage song_files(setup_filesystem, song_writer, 4, "/cntrl/songs", card.ready);
cntrl::ui::SongSources song_sources(board, board, patch_sources, setup_storage.setups(), documents, application, songs, UINT_MAX - 1);
DMAMEM cntrl::Songs songs(song_files, song_sources);
DMAMEM cntrl::SongsTransfer songs_transfer(songs, board);
cntrl::ui::Application application(board, documents, primary_controller, board, patch_sources, songs, song_sources, CNTRL_SWITCHES);
FLASHMEM void Board::finish_language(bool commit) {
    if (commit) ui_.invalidate_language();
    languages.finish(commit);
    if (commit) {
        application.language_changed(); ui_.language_changed();
#if CNTRL_SWITCHES
        switches.language_changed();
#endif
    }
}
#if CNTRL_ORIGINAL_FIRMWARE
cntrl::ui::FirmwareVisitRecord firmware_visit_record;
cntrl::device::SdFile firmware_visit_file;
cntrl::ui::FirmwareVisit firmware_visit(firmware_visit_record, firmware_visit_file, board, board,
    documents, application, songs, song_sources, board.runtime, invocation_navigation,
    visiting_invocation, restoring_invocation);
bool append_boot_record(uint32_t value) {
    auto words = reinterpret_cast<const volatile uint32_t *>(0x60084000);
    auto state = inspect_boot_selection(words);
    if (!state.next) return false;
    uint32_t record[] = {value, ~value};
    eepromemu_flash_write(reinterpret_cast<void *>(0x60084000 + state.next * 8), record, sizeof(record));
    return words[state.next * 2] == value && words[state.next * 2 + 1] == ~value;
}
#endif

cntrl::splash::SdSlots splash_card;
DMAMEM cntrl::animation::Receiver splash_assets(splash_card, board);
cntrl::splash::Panels splash_panels;
cntrl::animation::Player splash_player(splash_assets, splash_panels);
unsigned random_movie(unsigned count) { return unsigned(random(count)); }
cntrl::animation::Session splash_session(splash_assets, splash_player, random_movie);

cntrl::StorageListing storage_listing(setup_filesystem);
FLASHMEM void storage_info(bool scan) {
    // Recovery still needs a physical listing when the selected format cannot run.
    if (!setup_filesystem.available()) { board.reply("CNTRL ERROR storage-unavailable"); return; }
    auto *device = SD.sdfs.card();
    cid_t cid;
    uint32_t sectors = device->sectorCount();
    if (!sectors || !device->readCID(&cid)) {
        board.reply("CNTRL ERROR storage-read"); return;
    }
    const uint8_t *bytes = reinterpret_cast<const uint8_t *>(&cid);
    const uint64_t capacity = uint64_t(sectors) * 512;
    const uint32_t unit = SD.sdfs.bytesPerCluster();
    const uint64_t usable = uint64_t(SD.sdfs.clusterCount()) * unit;
    char free[24] = "-";
    if (scan) {
        // Explicit opt-in: this library call can scan the FAT/allocation bitmap.
        uint32_t count = SD.sdfs.freeClusterCount();
        if (count > SD.sdfs.clusterCount() || device->errorCode()) {
            board.reply("CNTRL ERROR storage-scan"); return;
        }
        auto end = std::to_chars(free, free + sizeof(free) - 1, uint64_t(count) * unit).ptr; *end = 0;
    }
    // Identification registers and filesystem classification belong to this driver.
    static char values[9][40];
    static const cntrl::StorageListing::Detail details[] = {
        {"card_type", values[0]}, {"manufacturer_id", values[1]}, {"oem_id", values[2]},
        {"product", values[3]}, {"revision", values[4]}, {"serial_number", values[5]},
        {"manufactured", values[6]}, {"filesystem", values[7]}, {"identity", values[8]},
    };
    unsigned kind = device->type();
    std::snprintf(values[0], sizeof(values[0]), "%s", kind == 1 ? "SD v1" : kind == 2 ? "SD v2" : capacity > (uint64_t(32) << 30) ? "SDXC" : "SDHC");
    std::snprintf(values[1], sizeof(values[1]), "0x%02X", bytes[0]);
    std::memcpy(values[2], bytes + 1, 2); values[2][2] = 0;
    std::memcpy(values[3], bytes + 3, 5); values[3][5] = 0;
    std::snprintf(values[4], sizeof(values[4]), "%u.%u", bytes[8] >> 4, bytes[8] & 15);
    uint32_t serial = uint32_t(bytes[9]) << 24 | uint32_t(bytes[10]) << 16 | uint32_t(bytes[11]) << 8 | bytes[12];
    std::snprintf(values[5], sizeof(values[5]), "0x%08lX", (unsigned long)serial);
    std::snprintf(values[6], sizeof(values[6]), "%u-%02u", 2000 + ((bytes[13] & 15) << 4) + (bytes[14] >> 4), bytes[14] & 15);
    unsigned fat = SD.sdfs.fatType();
    std::snprintf(values[7], sizeof(values[7]), "%s", fat == 16 ? "FAT16" : fat == 32 ? "FAT32" : "exFAT");
    for (unsigned i = 0; i < 16; ++i) std::snprintf(values[8] + 2 * i, 3, "%02x", bytes[i]);
    char capacity_text[24], usable_text[24];
    *std::to_chars(capacity_text, capacity_text + sizeof(capacity_text) - 1, capacity).ptr = 0;
    *std::to_chars(usable_text, usable_text + sizeof(usable_text) - 1, usable).ptr = 0;
    char response[128];
    std::snprintf(response, sizeof(response), "CNTRL STORAGE %s %s %s %lu",
        capacity_text, usable_text, free, (unsigned long)unit);
    if (scan && !storage_listing.begin(details, sizeof(details) / sizeof(*details))) { board.reply("CNTRL ERROR storage-list"); return; }
    board.reply(response);
}

PerformanceStatus cached_disk;
void capture_disk_space() {
    if (!card.ready) return;
    uint32_t clusters = SD.sdfs.clusterCount();
    uint32_t free = SD.sdfs.freeClusterCount();
    if (!clusters || free > clusters || SD.sdfs.card()->errorCode()) return;
    cached_disk.disk_free = uint64_t(free) * SD.sdfs.bytesPerCluster();
    cached_disk.disk_used = uint64_t(clusters - free) * SD.sdfs.bytesPerCluster();
    cached_disk.disk_valid = true;
}

FLASHMEM PerformanceStatus performance_status() {
    PerformanceStatus result = cached_disk;
    const auto load = cpu_load.reading();
    if (load.window_ms) result.cpu_basis_points = uint16_t(load.total_basis_points);
    result.starts = startup_counter.count; result.starts_status = cntrl::ui::StartsStatus(startup_counter.status);
    std::snprintf(result.starts_error, sizeof(result.starts_error), "%s", startup_counter.error);
    uintptr_t stack;
    __asm__ volatile("mov %0, sp" : "=r"(stack));
    uintptr_t end = reinterpret_cast<uintptr_t>(&_ebss);
    const auto heap = cntrl::device::heap_snapshot();
    result.ram_free[0] = (stack > end ? uint32_t(stack - end) : 0) + heap.ram1_unallocated;
    result.ram_used[0] = 512 * 1024 - result.ram_free[0];
    result.ram_free[1] = heap.ram2_unallocated;
    result.ram_used[1] = 512 * 1024 - result.ram_free[1];
    result.patch_lists = documents.document().patch_lists(); result.patches = documents.document().patches();
    return result;
}

void midi_status(unsigned route) { board.midi_status(route); }
void midi_reset() { board.midi_reset(); }
FLASHMEM bool native_asset_command(const char *line) {
    if (!std::strcmp(line, "CNTRL MIRROR GENERATION")) {
        if (!setup_filesystem.available()) { board.reply("CNTRL ERROR storage-unavailable"); return true; }
        if (deployment.pending() || documents.busy() || documents.dirty() || cntrl::device::sd_open_writers) {
            board.reply("CNTRL ERROR mirror-storage-busy"); return true;
        }
        char response[48] = "CNTRL MIRROR ";
        *std::to_chars(response + 13, response + sizeof(response) - 1, cntrl::device::sd_write_generation).ptr = 0;
        board.reply(response); return true;
    }
    if (!std::strcmp(line, "CNTRL STATUS SNAPSHOT")) {
        const auto snapshot = board.runtime_pages().capture_status(performance_status());
        uint8_t bytes[cntrl::ui::StatusSnapshot::wire_size];
        snapshot.encode(bytes); board.data(bytes, sizeof(bytes)); return true;
    }
#if defined(CNTRL_MEMORY_QUALIFICATION) && CNTRL_MEMORY_QUALIFICATION
    if (!std::strcmp(line, "CNTRL QUAL STATUS")) {
        char response[640]; cntrl::device::qualification_status(response, sizeof(response)); board.reply(response); return true;
    }
    if (!std::strcmp(line, "CNTRL QUAL START")) {
        if (!board.heap_diagnostic_ready()) { board.reply("CNTRL ERROR busy"); return true; }
        if ((SRC_SCR & SRC_SCR_MASK_WDOG_RST(15)) != SRC_SCR_MASK_WDOG_RST(10)) {
            board.reply("CNTRL ERROR qualification-watchdog-reset-masked"); return true;
        }
        board.reply(cntrl::device::qualification_start() ? "CNTRL OK" : "CNTRL ERROR qualification-watchdog-busy"); return true;
    }
    if (!std::strcmp(line, "CNTRL QUAL HANG")) {
        if (!board.heap_diagnostic_ready()) { board.reply("CNTRL ERROR busy"); return true; }
        board.reply(cntrl::device::qualification_request_hang() ? "CNTRL OK" : "CNTRL ERROR qualification-watchdog-not-armed"); return true;
    }
    if (!std::strcmp(line, "CNTRL QUAL STOP")) {
        cntrl::device::qualification_stop(); board.reply("CNTRL OK"); return true;
    }
#endif
    if (!std::strcmp(line, "CNTRL HEAP")) {
        if (!board.heap_diagnostic_ready()) { board.reply("CNTRL ERROR busy"); return true; }
        const auto heap = cntrl::device::heap_snapshot(true);
        char response[640];
        std::snprintf(response, sizeof(response),
            "CNTRL HEAP actual=%u checked=%u sdk=%u sdk_growth=%u largest=%u free_blocks=%u unallocated=%u peak=%u allocations=%u frees=%u failures=%u max_alloc_cycles=%u max_free_cycles=%u interrupt_allocations=%u valid=%u allocatable=%u boot_checked=%u sdk_peak=%u sdk_caller=%lx sdk_request=%u sdk_phase=%u",
            heap.actual_used, heap.checked_actual, heap.sdk_used, heap.sdk_growth, heap.largest_free,
            heap.free_blocks, heap.unallocated, heap.trace.peak, heap.trace.allocations, heap.trace.frees,
            heap.trace.failures, heap.trace.max_allocation_cycles, heap.trace.max_free_cycles,
            heap.trace.interrupt_allocations, heap.valid, heap.allocatable, heap.boot_checked,
            heap.trace.sdk_peak, (unsigned long)heap.trace.sdk_caller, heap.trace.sdk_request, heap.trace.sdk_phase);
        board.reply(response); return true;
    }
    if (!std::strcmp(line,"CNTRL MIDI LOOPER")) { midi_files.looper.status(board); return true; }
    if (!std::strcmp(line, "CNTRL MIDI STREAMS")) {
        board.midi_stream_status(); return true;
    }
#ifdef CNTRL_DIAGNOSTICS
    if (!std::strcmp(line, "CNTRL DISPLAY EDGE")) {
        if (application.feature_open(board) || documents.busy()) { board.reply("CNTRL ERROR busy"); return true; }
        if (documents.document().valid() && (!documents.document().use_animations() || !documents.document().frame_buffers())) {
            board.reply("CNTRL ERROR animations-disabled"); return true;
        }
        board.timing_mode(true); board.reply("CNTRL EDGE ARMED"); return true;
    }
    if (!std::strcmp(line, "CNTRL DISPLAY EDGE END")) {
        board.timing_mode(false); board.reply("CNTRL OK"); return true;
    }

#else
    (void)line;
#endif
    return false;
}
cntrl::device::SdFile counter_command_file, disk_speed_file, midi_asset_reader, midi_asset_writer;
cntrl::DiskSpeedTransfer disk_speed_transfer(setup_filesystem, disk_speed_file, board);
cntrl::FileTransfer midi_asset_transfer(setup_filesystem, midi_asset_reader, midi_asset_writer, board);
cntrl::device::SdFile source_reader, source_writer;
cntrl::FileTransfer source_transfer(setup_filesystem, source_reader, source_writer, board, cntrl::FileTransfer::Namespace::source);
cntrl::device::SdFile language_reader, language_writer;
cntrl::FileTransfer language_transfer(setup_filesystem, language_reader, language_writer, board, cntrl::FileTransfer::Namespace::language);
#if CNTRL_DOOM
DMAMEM cntrl::device::SdFile doom_reader, doom_writer;
DMAMEM cntrl::FileTransfer doom_transfer(setup_filesystem, doom_reader, doom_writer, board, cntrl::FileTransfer::Namespace::doom);
#endif
struct AssetServices {
    Board &hardware, &replies;
    cntrl::StartupCounter &counter;
    cntrl::files::File &counter_file;
    cntrl::midi::MidiFileRecorder &recorder;
    decltype(bundle_transfer) &bundle;
    cntrl::StorageListing &listing;
    cntrl::DiskSpeedTransfer &disk;
    cntrl::SongsUi &song_editor;
    decltype(songs_transfer) &songs;
    font_assets::Storage &fonts;
    cntrl::FileTransfer &midi_assets, &sources;
    bool (*native_extension)(const char *);
} asset_services{board, board, startup_counter, counter_command_file, midi_files.recorder,
    bundle_transfer, storage_listing, disk_speed_transfer, application.song_ui, songs_transfer,
    font_files, midi_asset_transfer, source_transfer, native_asset_command};
cntrl::AssetCommands<AssetServices> asset_commands(asset_services);
FLASHMEM bool reload_collection(bool initialize_empty = false) {
    global_commands.cancel();
    if (!global_settings.boot()) return false;
    board.page_host().invalidate_language();
    languages.boot(global_settings.values().language);
    documents.bind_globals(global_settings);
    patch_sources.release_all(); song_files.close();
    if (!setup_storage.boot() || !deployment.stores_complete(setup_storage.bundle_size() != 0, true)
        || !songs.boot(initialize_empty)) return false;
    documents.boot();
    return !setup_storage.setups().total_setup_ram() || documents.document().valid();
}
cntrl::StateHistory state_history(setup_filesystem, deployment, nullptr,
    [](void *) { return reload_collection(); });
// A restore may need several scans to release active notes and drain MIDI.
uint64_t pending_restore = 0;
FLASHMEM bool abort_deployment() {
    deployment.abort(); card.ready = deployment.ready() && setup_filesystem.available();
    if (!card.ready) return false;
    if (!deployment.prepare_runtime(reload_collection())) { card.ready = false; return false; }
    return true;
}
#if CNTRL_ORIGINAL_FIRMWARE
FLASHMEM const char *Board::save_boot_firmware(cntrl::BootFirmware firmware) {
    if (deployment.pending() || documents.busy() || application.patch_pending()
        || firmware_visit.busy() || !output_idle()) return "busy";
    const auto state = inspect_boot_selection(reinterpret_cast<const volatile uint32_t *>(0x60084000));
    const auto choice = firmware == cntrl::BootFirmware::stock ? BootChoice::stock : BootChoice::cntrl;
    if (choice == state.choice) return nullptr;
    if (!state.next) return "boot-default-journal-unavailable";
    return append_boot_record(uint32_t(choice)) ? nullptr : "boot-default-write";
}
#endif

FLASHMEM bool asset_command(const char *line) {
#if CNTRL_ORIGINAL_FIRMWARE
    if (!std::strcmp(line, "CNTRL FACTORY STATUS")) {
        if (cntrl::device::sd_open_writers) { board.reply("CNTRL ERROR factory-busy"); return true; }
        char status[80];
        int n = std::snprintf(status, sizeof(status), "CNTRL FACTORY %s model=mc6-pro ",
            cntrl::device::sd_factory_cleanup ? "CLEANING" : "READY");
        *std::to_chars(status + n, status + sizeof(status) - 1, cntrl::device::sd_write_generation).ptr = 0;
        board.reply(status);
        return true;
    }
    const auto request = cntrl::device::cleanup_request(line,
        cntrl::device::sd_write_generation, cntrl::device::sd_factory_cleanup);
    if (request == cntrl::device::CleanupRequest::changed) {
        board.reply("CNTRL ERROR storage-changed");
        return true;
    }
    if (request == cntrl::device::CleanupRequest::allowed) {
        if (!cntrl::device::sd_factory_cleanup &&
            (deployment.pending() || documents.busy() || documents.dirty()
            || application.busy() || application.patch_pending()
            || songs.busy() || songs.executing() || midi_files.storage_busy()
            || firmware_visit.busy() || cntrl::device::sd_open_writers)) {
            board.reply("CNTRL ERROR factory-busy");
            return true;
        }
        board.reply(setup_filesystem.clear_cntrl() ? "CNTRL OK" : "CNTRL ERROR factory-disk-cleanup");
        return true;
    }
    if (cntrl::device::sd_factory_cleanup) {
        board.reply("CNTRL ERROR factory-cleanup");
        return true;
    }
    constexpr char boot_default[] = "CNTRL BOOT DEFAULT";
    if (!std::strcmp(line, boot_default) || !std::strncmp(line, "CNTRL BOOT DEFAULT ", sizeof(boot_default))) {
        if (!line[sizeof(boot_default) - 1]) {
            board.reply(board.boot_firmware() == cntrl::BootFirmware::stock ? "CNTRL BOOT DEFAULT stock" : "CNTRL BOOT DEFAULT cntrl");
            return true;
        }
        const char *value = line + sizeof(boot_default);
        cntrl::BootFirmware choice;
        if (!std::strcmp(value, "stock")) choice = cntrl::BootFirmware::stock;
        else if (!std::strcmp(value, "cntrl")) choice = cntrl::BootFirmware::cntrl;
        else { board.reply("CNTRL ERROR invalid-default-firmware"); return true; }
        if (const char *error = board.save_boot_firmware(choice)) {
            char reply[64]; std::snprintf(reply, sizeof(reply), "CNTRL ERROR %s", error);
            board.reply(reply);
        } else board.reply("CNTRL OK");
        return true;
    }
#endif
    if (!std::strncmp(line, "CNTRL HISTORY ", 14)) {
        if (deployment.pending() || !deployment.ready() || documents.busy() || documents.dirty()
            || songs.busy() || songs.executing() || songs_transfer.busy() || bundle_transfer.busy()
            || source_transfer.busy() || language_transfer.busy() || application.busy()
            || midi_files.storage_busy() || board.midi_file_assets_busy()
            || pending_restore || application.setups.open() || application.song_ui.open()) {
            board.reply("CNTRL ERROR state-history-busy"); return true;
        }
        return state_history.command(line, board, documents.timestamp(millis()), &pending_restore);
    }
    if (language_transfer.command(line, millis())) return true;
    if (state_transfer.command(line, board)) return true;
    if (global_commands.command(line, deployment.pending())) return true;
    if (!std::strncmp(line, "CNTRL DEPLOY ", 13)) {
        unsigned long root = 0, bundle = 0, library = 0; int end = 0;
        if (!std::strcmp(line, "CNTRL DEPLOY STATUS")) {
            char response[96]; std::snprintf(response, sizeof(response), "CNTRL DEPLOY %lu %u %u",
                (unsigned long)deployment.root(), unsigned(deployment.pending()), unsigned(deployment.ready()));
            board.reply(response); return true;
        }
        if (documents.busy() || documents.dirty() || songs.busy() || songs.executing()
            || songs_transfer.busy() || midi_files.storage_busy()
            || board.midi_file_assets_busy() || application.busy() || application.setups.open()) {
            board.reply("CNTRL ERROR deployment-busy"); return true;
        }
        if (std::sscanf(line, "CNTRL DEPLOY COMMIT %lx %lx%n", &bundle, &library, &end) == 2 && end && !line[end]) {
            // Bundle and global-overlay uploads already prepared the staged
            // runtime. Publishing must not replay song continuations.
            if ((!setup_storage.setups().total_setup_ram() || documents.document().valid())
                && setup_storage.bundle_crc() == uint32_t(bundle) && songs.continuation().crc == uint32_t(library)
                && deployment.commit()) board.reply("CNTRL OK");
            else board.reply("CNTRL ERROR deployment-commit");
            return true;
        }
        end = 0;
        if (!board.configuration_handoff()) {
            board.reply("CNTRL ERROR deployment-busy"); return true;
        }
        if (std::sscanf(line, "CNTRL DEPLOY RECOVER %lx%n", &root, &end) == 1 && end && !line[end]) {
            card.ready = setup_filesystem.available();
            if (card.ready && deployment.recover(uint32_t(root))) {
                if (reload_collection() && deployment.commit()) {
                    board.reply("CNTRL OK"); return true;
                }
                abort_deployment();
            }
            board.reply("CNTRL ERROR deployment-recovery"); return true;
        }
        end = 0;
        if (std::sscanf(line, "CNTRL DEPLOY BEGIN %lx%n", &root, &end) == 1 && end && !line[end]) {
            card.ready = setup_filesystem.available();
            if (card.ready && deployment.begin(uint32_t(root))) {
                if (reload_collection(true)) { board.reply("CNTRL OK"); return true; }
                abort_deployment();
            }
            board.reply("CNTRL ERROR deployment-begin"); return true;
        }
        if (!std::strcmp(line, "CNTRL DEPLOY ABORT")) {
            if (abort_deployment()) board.reply("CNTRL OK");
            else board.reply("CNTRL ERROR deployment-recovery");
            return true;
        }
        board.reply("CNTRL ERROR deployment-command"); return true;
    }
    if (midi_files.storage_busy()) { board.reply("CNTRL ERROR midi-storage-busy"); return true; }
#if CNTRL_DOOM
    if (doom_transfer.command(line, millis())) return true;
#endif
    if (!std::strncmp(line, "CNTRL MIDI_FILE ", 16)
        && board.midi_file_assets_busy()) {
        board.reply("CNTRL ERROR midi-file-active"); return true;
    }
    return asset_commands.command(line, millis());
}
bool asset_data(cntrl::UsbKind kind, const uint8_t *bytes, unsigned length, uint32_t now) {
#if CNTRL_DOOM
    if (kind == cntrl::UsbKind::doom_asset) return doom_transfer.data(bytes, length, now);
#endif
    if (kind == cntrl::UsbKind::language) return language_transfer.data(bytes, length, now);
    return asset_commands.data(kind, bytes, length, now);
}
DMAMEM cntrl::animation::Router serial_router(documents, splash_assets, splash_session, board, storage_info, midi_status, asset_command, midi_reset, asset_data, &board.text_messages());
FLASHMEM bool midi_storage_idle() {
    return !documents.busy() && !bundle_transfer.busy() && !disk_speed_transfer.busy()
        && !songs_transfer.busy() && !font_files.busy() && !midi_asset_transfer.busy() && !source_transfer.busy() && !splash_assets.busy() && !usb_session.active();
}
cntrl::ButtonState buttons[cntrl::target::button_count];
cntrl::AuxiliarySwitches auxiliary;
cntrl::CooperativeRuntime cooperative_runtime(cntrl::target::scan_interval_ms);

} // namespace

bool switch_scan_due() { return cooperative_runtime.scan_due(millis()); }

FLASHMEM void initialize_target() {
#if defined(CNTRL_MEMORY_QUALIFICATION) && CNTRL_MEMORY_QUALIFICATION
    cntrl::device::initialize_qualification();
#endif
    cntrl::memory_budget = unsigned(reinterpret_cast<uintptr_t>(&cntrl_memory_budget));
    cntrl::device::initialize_heap_accounting(cntrl::memory_budget);
    host_keyboard.attachPress(keyboard_press);
    if (!auxiliary.prepare(board)) board.error(cntrl::ui::i18n::text(cntrl::ui::i18n::Message::target_auxiliary_memory));
    board.page_host().looper_files(midi_files,board);
    board.page_host().memon_scores(setup_filesystem);
    board.page_host().arpeggiator(board.arpeggiator());
    // DMAMEM is a NOLOAD section: constant initialization is not copied at boot.
    usb_session.reset();
    usb_session.text_messages(board.text_messages());
    std::memset(render_work, 0, sizeof(render_work));
    initialize_switches();
    initialize_displays(false);
    board.begin();
    card.ready = SD.begin(BUILTIN_SDCARD);
    if (card.ready) {
        if (!SD.sdfs.exists("/cntrl") && !SD.sdfs.mkdir("/cntrl", true)) {
            startup_counter.status = cntrl::StartupCounter::Status::error;
            std::strcpy(startup_counter.error, "mkdir");
        }
        else {
            cntrl::device::SdFile file; file.open(cntrl::StartupCounter::path, cntrl::files::Mode::create);
            startup_counter.start(file);
        }
    }
    if (card.ready) { board.load_expression_calibrations(); midi_files.boot(); }
    capture_disk_space();
    font_files.ready = card.ready;
    splash_card.ready = card.ready;
    splash_assets.boot();
    cntrl::device::initialize_heap_accounting(unsigned(reinterpret_cast<uintptr_t>(&cntrl_memory_budget)));
    randomSeed(Teensy3Clock.get() ^ ARM_DWT_CYCCNT);
    cntrl::device::heap_phase(cntrl::device::HeapPhase::setups);
    if (card.ready && !deployment.boot()) { card.ready = false; board.error(cntrl::ui::i18n::text(cntrl::ui::i18n::Message::target_deployment_recovery)); }
    bool setup_valid = !card.ready || (setup_storage.boot()
        && deployment.stores_complete(setup_storage.bundle_size() != 0, true));
    if (!setup_valid) {
        deployment.prepare_runtime(false); card.ready = false; board.error(cntrl::ui::i18n::text(cntrl::ui::i18n::Message::target_setup_bundle_invalid));
    }
    cntrl::device::heap_phase(cntrl::device::HeapPhase::documents);
    if (card.ready && !global_settings.boot()) { card.ready = false; board.error(cntrl::ui::i18n::text(cntrl::ui::i18n::Message::target_global_recovery)); }
    languages.boot(global_settings.values().language);
    documents.bind_globals(global_settings);
    documents.boot();
    cntrl::device::heap_phase(cntrl::device::HeapPhase::songs);
    bool songs_valid = !card.ready || songs.boot(deployment.root() == 0);
    documents.bind_history(state_history);
    if (card.ready && songs_valid) application.startup();
    if (!songs_valid) board.error(cntrl::ui::i18n::text(cntrl::ui::i18n::Message::target_song_storage_invalid));
    if (card.ready && !deployment.prepare_runtime(setup_valid && songs_valid
            && (!setup_storage.setups().total_setup_ram() || documents.document().valid()))) {
        card.ready = false; board.error(cntrl::ui::i18n::text(cntrl::ui::i18n::Message::target_deployment_recovery));
    }
    cntrl::device::heap_phase(cntrl::device::HeapPhase::runtime);
    cpu_load.start(millis());
}

namespace {
class TargetControls {
public:
    bool switches_open() const {
#if CNTRL_SWITCHES
        return board.switches.open();
#else
        return false;
#endif
    }
    void switch_button(unsigned i, bool pressed, uint32_t now) {
#if CNTRL_SWITCHES
        board.switches.button(i, pressed, now);
#else
        (void)i; (void)pressed; (void)now;
#endif
    }
    bool controls_locked() const { return application.controls_locked; }
    bool songs_open() const { return !application.setups.open() && application.song_ui.open(); }
    bool setup_open() const { return application.setups.open(); }
    void invoke(cntrl::ui::Operation operation) { application.controller().executor().invoke(cntrl::StatePatch{unsigned(operation)}); }
    void browse(bool reverse) { board.browse_page(reverse); }
    bool midi_reserved() const {
        bool reserved = false;
#if CNTRL_CABLE_TEST
        reserved = reserved || board.cable_test.enabled();
#endif
#if CNTRL_PANIC
        reserved = reserved || board.panic_owns_midi;
#endif
        return reserved;
    }
    bool time(unsigned i, uint8_t events, uint32_t now) { return board.time_button(i, events, now); }
    bool monitor(unsigned i, bool pressed) { return board.monitor_button(i, pressed); }
    bool page_button(unsigned i, bool pressed) { return board.page_button(i, pressed); }
    bool has_controller() const { return application.visible(); }
    void controller(unsigned i, bool pressed, uint32_t now) { application.controller().button(i, pressed, now); }
    void tap(uint32_t now) { board.tap_tempo(now); }
    bool leave_switches() {
#if CNTRL_SWITCHES
        return board.leave_switches();
#else
        return false;
#endif
    }
    bool abandoned() const {
#if CNTRL_SWITCHES
        return board.switches.abandoned();
#else
        return false;
#endif
    }
    bool patch_pending() const { return application.patch_pending(); }
    void error(const char *message) { board.error(message); }
};
TargetControls target_controls;
cntrl::ui::InputCoordinator input_coordinator(buttons, cntrl::target::controls, documents.document(), application, board);
class TargetRuntime {
public:
    uint32_t now() const {
        const uint32_t time = millis();
        cpu_load.sample(time);
        return time;
    }
    void complete_display() { CNTRL_RUNTIME_TRACE(display); poll_display_dma(); }
    FLASHMEM void keyboard() {
        if (pending_restore) return;
        CNTRL_RUNTIME_TRACE(keyboard); board.poll_keyboard();
        const bool connected = host_keyboard;
        board.page_host().external_keyboard(connected);
        uint8_t key;
        for (unsigned i = 0; i < cntrl::KeyboardInput::capacity && keyboard_input.read(key); ++i)
            if (connected && deployment.ready() && !deployment.pending()) application.text_key(key, millis());
        if (keyboard_input.take_overflow() && deployment.ready() && !deployment.pending()) {
            if (application.setups.editing_text()) board.error(cntrl::ui::i18n::text(cntrl::ui::i18n::Message::keyboard_input_dropped));
            else application.song_ui.keyboard_overflow();
        }
    }
    bool scan_available() const { return !display_spi_busy(); }
    void scan(uint32_t now, uint32_t gap) {
        const int sample = take_display_switch_sample();
        if (pending_restore || deployment.pending() || !deployment.ready()) return;
        CNTRL_RUNTIME_TRACE(scan);
        const CpuWorkScope work(cpu_load, CpuWork::input);
        cpu_load.scanned(now);
        if (gap) board.scanned(gap);
        const uint8_t raw = sample >= 0 ? uint8_t(sample) : read_buttons();
        uint8_t logical = 0;
        for (unsigned i = 0; i < cntrl::target::button_count; ++i)
            if (!(raw & (1u << button_bits[i]))) logical |= uint8_t(1u << i);
        auxiliary.scan(board, documents.document(), now, [](unsigned port) { return trs_ports.contacts(port); },
            [this](unsigned input) { return debounce(input); });
        input_coordinator.scan(logical, now, *this, auxiliary.held());
#if CNTRL_SWITCHES
        for (unsigned input = cntrl::target::button_count; input < 32; ++input) {
            if (auxiliary.event(input) & cntrl::press_event) board.switches.button(input, true, now);
            if (auxiliary.event(input) & cntrl::release_event) board.switches.button(input, false, now);
        }
#endif
    }
    std::optional<unsigned> debounce(unsigned i) const {
#if CNTRL_SWITCHES
        return board.switches.debounce_ms(i);
#else
        (void)i; return std::nullopt;
#endif
    }
    bool panic_open() const {
#if CNTRL_PANIC
        return board.panic.open();
#else
        return false;
#endif
    }
    void panic_release(uint32_t) {
#if CNTRL_PANIC
        board.panic.button(false);
#endif
    }
    bool animation_controls(uint8_t pressed, uint32_t now, bool replay) { return splash_session.controls(pressed, now, replay); }
    bool diagnostic_controls(const uint8_t *events, uint8_t, uint32_t) {
#ifdef CNTRL_DIAGNOSTICS
        if (scroll_timing.active()) {
            if (cntrl::target::controls.back < cntrl::target::button_count && (events[cntrl::target::controls.back] & cntrl::press_event)) board.timing_mode(false);
            else if (cntrl::target::controls.confirm < cntrl::target::button_count && (events[cntrl::target::controls.confirm] & cntrl::press_event)) scroll_timing.start();
            return true;
        }
#else
        (void)events;
#endif
        return false;
    }
    cntrl::ui::FirmwareVisit *visit() {
#if CNTRL_ORIGINAL_FIRMWARE
        return &firmware_visit;
#else
        return nullptr;
#endif
    }
    TargetControls &actions() { return target_controls; }
    void pages(uint32_t now) { if (pending_restore || deployment.pending() || !deployment.ready()) return; CNTRL_RUNTIME_TRACE(pages); if (application.feature_open(board)) application.controller().cancel_gesture(); application.tick(now); }
    void midi() { CNTRL_RUNTIME_TRACE(midi); board.poll(); }
    auto &session() { return usb_session; }
    auto &commands() { return serial_router; }
    auto &song_transfer() { return songs_transfer; }
    auto &bundle_transfer() { return ::bundle_transfer; }
    auto &disk_transfer() { return disk_speed_transfer; }
    auto &midi_transfer() { return midi_asset_transfer; }
    auto &source_transfer() { return ::source_transfer; }
    auto &fonts() { return font_files; }
    auto &song_sources() { return ::song_sources; }
    auto &songs() { return ::songs; }
    auto &replies() { return board; }
    bool serial_available() const {
        CNTRL_RUNTIME_TRACE(serial);
        usb_session.text_connection(bool(Serial), millis());
        return Serial.available();
    }
    int serial_read() { return Serial.read(); }
    bool reply_ready() const { return board.reply_ready(); }
    void cancel_listing() {
        storage_listing.cancel(); language_transfer.cancel(); global_commands.cancel();
        if (pending_restore) { pending_restore = 0; board.finish_state_restore(); }
#if CNTRL_DOOM
        doom_transfer.cancel();
#endif
    }
    bool commands_allowed() const {
        if (pending_restore || midi_files.storage_busy()) return false;
#if CNTRL_ORIGINAL_FIRMWARE
        return !firmware_visit.busy();
#else
        return true;
#endif
    }
    bool expression_allowed() const { return !deployment.pending() && deployment.ready() && commands_allowed(); }
    void expression(uint32_t now) { CNTRL_RUNTIME_TRACE(expression); board.poll_expression(now); }
    void navigation() {
        if (pending_restore) {
            if (board.reply_ready() && board.configuration_handoff()) {
                bool restored = state_history.restore(pending_restore, documents.timestamp(millis()));
                pending_restore = 0;
                board.finish_state_restore();
                board.reply(restored ? "CNTRL OK" : "CNTRL ERROR state-history");
            }
            return;
        }
        if (usb_session.active()) language_transfer.keepalive(millis());
        if (board.reply_ready()) language_transfer.poll(millis());
#if CNTRL_DOOM
        if (usb_session.active()) doom_transfer.keepalive(millis());
        if (board.reply_ready()) doom_transfer.poll(millis());
#endif
        if (deployment.pending() || !deployment.ready()) { global_commands.poll(application.patch_pending()); return; }
        CNTRL_RUNTIME_TRACE(navigation);
        input_coordinator.finish(target_controls);
        global_commands.poll(application.patch_pending());
    }
    void display(uint32_t now) {
        CNTRL_RUNTIME_TRACE(display);
        const CpuWorkScope work(cpu_load, CpuWork::display);
        board.display(now, documents.busy() || application.feature_open(board) || application.patch_pending());
    }
};
TargetRuntime target_runtime;
} // namespace

void poll_target() {
    CNTRL_RUNTIME_TRACE(loop);
    cooperative_runtime.poll(target_runtime);
#if defined(CNTRL_MEMORY_QUALIFICATION) && CNTRL_MEMORY_QUALIFICATION
    cntrl::device::qualification_poll(usb_session.output_pending());
    cntrl::device::qualification_progress();
#endif
}
