#include "midi_endpoints.h"
#include <cntrl/midi_bridge.h>
#include <cassert>
#include <initializer_list>

struct Output : cntrl::midi::Sink {
    bool writable = true;
    unsigned writes = 0;
protected:
    bool write_packet(unsigned, const cntrl::midi::Packet &) override { if (writable) ++writes; return writable; }
};

void allocation_failure_precedes_output_and_releases_need_no_allocation() {
    {
        Output out; cntrl::memory_fail_after = 0;
        assert(!out.submit(0, {9, {0x90, 60, 100}}));
        assert(!out.writes && out.state().outputs.empty());
        cntrl::memory_fail_after = -1;
    }
    Output out;
    assert(out.submit(0, {9, {0x90, 60, 100}}));
    const unsigned allocations = cntrl::memory_allocations;
    cntrl::memory_fail_after = 0;
    assert(out.submit(0, {8, {0x80, 60, 0}}));
    assert(out.submit(0, {11, {0xb0, 123, 0}}));
    assert(out.writes == 3 && cntrl::memory_allocations == allocations);
    cntrl::memory_fail_after = -1;
}

void parameter_admission_reserves_the_whole_message_group() {
    Output out;
    cntrl::midi::Parameter parameter{cntrl::midi::Parameter::nrpn14, 0, 17, 1234};
    cntrl::midi::ParameterTransaction transaction{parameter, 11};
    assert(out.submit_parameter(0, transaction));
    const unsigned allocations = cntrl::memory_allocations;
    cntrl::memory_fail_after = 0;
    while (transaction.position < parameter.messages()) assert(out.submit_parameter(0, transaction));
    assert(out.writes == 6 && cntrl::memory_allocations == allocations);
    assert(out.parameter_value(0, parameter) == 1234);
    cntrl::memory_fail_after = -1;
}

void playback_credits_survive_live_memory_pressure_and_recycle() {
    Output out;
    assert(out.reserve_loop_ownership(4));
    assert(out.reserve_playback_state(4, 1, 1));
    const unsigned budget = cntrl::memory_budget;
    cntrl::memory_budget = cntrl::memory_used;
    for (unsigned key = 70; key < 80 && out.submit(0, {9, {0x90,uint8_t(key),100}}); ++key) {}
    assert(!out.submit(0, {9, {0x90, 100, 100}}));
    const unsigned allocations = cntrl::memory_allocations;
    assert(out.submit_loop(0, {9, {0x90, 60, 100}}));
    assert(out.submit_loop(0, {8, {0x80, 60, 0}}));
    assert(out.submit_loop(0, {9, {0x90, 62, 100}}));
    assert(out.submit_loop(0, {8, {0x80, 62, 0}}));
    assert(cntrl::memory_allocations == allocations);
    cntrl::memory_budget = budget;
}

void arming_does_not_lose_a_preexisting_live_note_owner() {
    Output out;
    assert(out.submit(0, {9, {0x90, 60, 100}, 7}));
    assert(out.reserve_loop_ownership(4));
    assert(out.reserve_playback_state(4, 1, 1));
    const unsigned before = out.writes;
    assert(out.submit_loop(0, {9, {0x90, 60, 100}}));
    assert(out.submit_loop(0, {8, {0x80, 60, 0}}));
    assert(out.writes == before + 2);
    assert(out.submit(0, {8, {0x80, 60, 0}, 7}));
    assert(out.writes == before + 3);
}

void failed_playback_reservation_returns_all_new_memory() {
    bool admitted = false;
    for (int failure = 0; failure < 32 && !admitted; ++failure) {
        Output out; const unsigned before = cntrl::memory_used;
        cntrl::memory_fail_after = failure;
        admitted = out.reserve_playback_state(3, 1, 1);
        if (!admitted) assert(cntrl::memory_used == before);
        cntrl::memory_fail_after = -1;
    }
    assert(admitted);
}

void controller_bits_preserve_unknown_values_and_reuse_channel_storage() {
    Output out;
    assert(out.submit(0,{14,{0xe0,0,64}}));
    const unsigned failures = cntrl::memory_failures;
    cntrl::memory_fail_after = 0;
    assert(out.submit(0,{11,{0xb0,121,0}}));
    assert(out.state().value(0,0,121) == -1 && cntrl::memory_failures == failures);
    cntrl::memory_fail_after = -1;
    const unsigned before = cntrl::memory_used;
    assert(out.state().value(0,0,7) == -1);
    assert(out.submit(0,{11,{0xb0,7,0}}));
    assert(cntrl::memory_used > before && out.state().value(0,0,7) == 0);
    out.writable = false;
    assert(!out.submit(0,{11,{0xb0,8,90}}) && out.state().value(0,0,8) == -1);
    out.writable = true;
    const unsigned allocations = cntrl::memory_allocations;
    cntrl::memory_fail_after = 0;
    const uint8_t controls[] = {0,8,15,16,31,32,33,63,70,95,102,119};
    for (uint8_t control : controls) {
        assert(out.state().value(0,0,control) == -1);
        assert(out.submit(0,{11,{0xb0,control,control}}));
        assert(out.state().value(0,0,control) == control);
    }
    assert(out.state().value(0,0,127) == -1);
    assert(out.submit(0,{12,{0xc0,3,0}}));
    assert(out.state().value(0,0,0) == 0 && out.state().value(0,0,32) == 32);
    assert(out.state().value(0,0,7) == -1 && out.state().value(0,0,119) == -1);
    assert(out.submit(0,{11,{0xb0,119,0}}));
    assert(out.state().value(0,0,119) == 0);
    assert(out.submit(0,{11,{0xb0,121,0}}));
    assert(out.state().value(0,0,0) == -1 && out.state().value(0,0,119) == -1);
    assert(out.submit(0,{11,{0xb0,8,127}}));
    assert(out.state().value(0,0,8) == 127);
    assert(out.submit(0,{11,{0xb0,127,0}}));
    assert(out.state().value(0,0,127) == 0 && cntrl::memory_allocations == allocations);
    cntrl::memory_fail_after = -1;
}

void exact_loop_admission_reuses_existing_destination_records() {
    Output out;
    const cntrl::midi::Packet control{11,{0xb0,7,80}};
    assert(out.begin_loop_preparation());
    assert(out.prepare_loop_packet(0,control));
    assert(out.finish_loop_preparation(0));
    assert(out.submit_loop(0,control));
    const unsigned used = cntrl::memory_used;
    assert(out.begin_loop_preparation());
    assert(out.prepare_loop_packet(0,control));
    assert(out.finish_loop_preparation(0));
    assert(cntrl::memory_used == used);
    cntrl::memory_fail_after = 0;
    assert(out.submit_loop(0,control));
    cntrl::memory_fail_after = -1;
    assert(out.begin_loop_preparation());
    cntrl::memory_fail_after = 0;
    assert(!out.prepare_loop_packet(1,control));
    assert(out.submit_loop(0,control));
    cntrl::memory_fail_after = -1;
}

void test_sparse_state_follows_successful_delivery() {
    Output out;
    assert(out.state().outputs.empty());
    out.submit(0, {15, {0xf8, 0, 0}});
    out.submit(1, {4, {0xf0, 1, 2}});
    out.submit(2, {8, {0x80, 60, 0}});
    out.submit(3, {9, {0x90, 60, 0}});
    assert(out.state().outputs.empty());
    out.writable = false;
    assert(!out.submit(5, {11, {0xb3, 7, 90}}));
    assert(out.state().outputs.empty());
    out.writable = true;
    assert(out.submit(5, {11, {0xb3, 7, 90}}));
    assert(out.state().outputs.size() == 1);
    const auto &output = out.state().outputs.front();
    assert(output.output == 5 && output.channels.size() == 1);
    const auto &channel = output.channels.front();
    assert(channel.channel == 3 && channel.key_pressures.empty());
    assert(out.state().value(5,3,7) == 90);
    assert(!channel.program && !channel.pressure && !channel.pitch_bend);
    out.submit(5, {11, {0xb3, 7, 0}});
    assert(out.state().value(5,3,7) == 0);
    out.writable = false;
    assert(!out.submit(5, {11, {0xb3, 7, 100}}));
    assert(out.state().value(5,3,7) == 0);
}

void test_notes_and_pressure_are_sparse() {
    Output out;
    out.submit(0, {9, {0x90, 60, 100}});
    assert(out.notes_active() && out.state().outputs.empty());
    out.submit(0, {10, {0xa0, 60, 20}});
    const auto &channel = out.state().outputs[0].channels[0];
    out.submit(0, {9, {0x90, 60, 90}});
    assert(channel.key_pressures.size() == 1);
    assert(channel.key_pressures[0].pressure == 20);
    unsigned count = 0;
    out.each_note([&](unsigned,unsigned,unsigned,unsigned value,unsigned) { count += value; });
    assert(count == 2);
    out.submit(0, {9, {0x90, 64, 80}});
    assert(channel.key_pressures.size() == 1);
    out.submit(0, {8, {0x80, 60, 64}});
    assert(channel.key_pressures.empty() && out.notes_active());
    out.submit(0, {9, {0x90, 64, 0}});
    assert(channel.key_pressures.empty());
    out.submit(0, {8, {0x80, 60, 0}});
    assert(!out.notes_active());
    out.submit(0, {10, {0xa0, 127, 0}});
    assert(channel.key_pressures.size() == 1);
    assert(channel.key_pressures[0].pressure == 0);
}

void test_outputs_and_channels_keep_independent_values() {
    Output out;
    for (unsigned route : {0u, 8u}) for (unsigned channel : {0u, 15u}) {
        out.submit(route, {12, {uint8_t(0xc0 | channel), uint8_t(route + channel), 0}});
        out.submit(route, {13, {uint8_t(0xd0 | channel), 0, 0}});
        out.submit(route, {14, {uint8_t(0xe0 | channel), 127, 127}});
    }
    assert(out.state().outputs.size() == 2);
    for (const auto &output : out.state().outputs) {
        assert(output.channels.size() == 2);
        for (const auto &channel : output.channels) {
            assert(channel.program == output.output + channel.channel);
            assert(channel.pressure == 0 && channel.pitch_bend == 16383);
            assert(channel.key_pressures.empty() && channel.controllers.empty());
        }
    }
    out.submit(8, {15, {0xff, 0, 0}});
    assert(out.state().outputs.size() == 1 && out.state().outputs[0].output == 0);
}

void test_channel_modes_clear_affected_state() {
    Output out;
    out.submit(0, {12, {0xc0, 12, 0}});
    out.submit(0, {11, {0xb0, 7, 90}});
    out.submit(0, {13, {0xd0, 40, 0}});
    out.submit(0, {14, {0xe0, 1, 2}});
    out.submit(0, {9, {0x90, 60, 100}});
    out.submit(0, {10, {0xa0, 60, 20}});
    out.submit(0, {11, {0xb0, 121, 0}});
    const auto &channel = out.state().outputs[0].channels[0];
    assert(channel.program == 12 && !channel.pressure && !channel.pitch_bend);
    assert(out.state().value(0,0,7) == -1 && out.state().value(0,0,121) == 0);
    assert(channel.key_pressures.size() == 1 && !channel.key_pressures[0].pressure);
    assert(out.notes_active());
    for (uint8_t mode : std::initializer_list<uint8_t>{120, 123, 124, 125, 126, 127}) {
        out.submit(0, {9, {0x90, 60, 100}});
        out.submit(0, {11, {0xb0, mode, 0}});
        assert(channel.key_pressures.empty());
        assert(!out.notes_active());
    }
}

void test_bridge_clients_get_tracking_without_recording_state() {
    cntrl::midi::Bridge bridge{test_midi_outputs};
    Output out;
    bridge.configure(true); bridge.connected(true, 0);
    uint8_t patch[] = {0xb0, 7, 90, 0xc0, 12};
    assert(bridge.pedal(0, patch, sizeof(patch)));
    out.writable = false; bridge.service(out, 0);
    assert(out.state().outputs.empty());
    out.writable = true;
    for (unsigned i = 0; i < 2; ++i) bridge.service(out, 0);
    assert(out.state().outputs.size() == 1);
    const auto &channel = out.state().outputs[0].channels[0];
    assert(out.state().value(0,0,7) == -1 && channel.program == 12);
    bridge.forward_packet(0, {9, {0x90, 60, 100}}, 0); bridge.service(out, 0);
    assert(out.notes_active() && channel.key_pressures.empty());
}

void configured_terminal_streams_keep_their_admitted_memory() {
    Output out;
    int identity = 0;
    uint8_t on[] = {0xb0, 0, 1, 0xc0, 12};
    uint8_t off[] = {0xb1, 7, 0, 0xc1, 13};
    assert(out.retain_owner_state(&identity, 17));
    assert(out.reserve_owner_stream(&identity, 17, 0, on, sizeof(on)));
    assert(out.reserve_owner_stream(&identity, 17, 8, off, sizeof(off)));
    assert(out.prepare_owner_cycle(&identity));
    out.activate_owner_state(&identity, 17);
    cntrl::memory_fail_after = 0;
    assert(out.prepare_stream(17, 0, on, sizeof(on)));
    assert(out.submit_owned(17, 0, {11, {0xb0, 0, 1}}));
    assert(out.submit_owned(17, 0, {12, {0xc0, 12, 0}}));
    out.finish_stream(17);
    assert(out.prepare_stream(17, 8, off, sizeof(off)));
    assert(out.submit_owned(17, 8, {11, {0xb1, 7, 0}}));
    assert(out.submit_owned(17, 8, {12, {0xc1, 13, 0}}));
    out.finish_stream(17);
    cntrl::memory_fail_after = -1;
    assert(out.state().outputs.size() == 2);
    out.release_owner_state(&identity);
}

void nested_loans_return_to_original_owner() {
    cntrl::CheckedList<unsigned> donor;
    assert(donor.reserve(2));
    {
        cntrl::CheckedList<unsigned> middle, last;
        assert(middle.take_reserved(donor, 2));
        assert(last.take_reserved(middle, 1));
        assert(last.append(1));
        cntrl::memory_fail_after = 0;
        assert(!last.reserve(3));
        cntrl::memory_fail_after = -1;
        assert(donor.loans() == 2);
    }
    assert(!donor.loans() && donor.capacity() == 2);
}

int main() {
    cntrl::memory_budget = 524288;
    nested_loans_return_to_original_owner();
    exact_loop_admission_reuses_existing_destination_records();
    configured_terminal_streams_keep_their_admitted_memory();
    allocation_failure_precedes_output_and_releases_need_no_allocation();
    parameter_admission_reserves_the_whole_message_group();
    playback_credits_survive_live_memory_pressure_and_recycle();
    arming_does_not_lose_a_preexisting_live_note_owner();
    failed_playback_reservation_returns_all_new_memory();
    controller_bits_preserve_unknown_values_and_reuse_channel_storage();
    test_sparse_state_follows_successful_delivery();
    test_notes_and_pressure_are_sparse();
    test_outputs_and_channels_keep_independent_values();
    test_channel_modes_clear_affected_state();
    test_bridge_clients_get_tracking_without_recording_state();
}
