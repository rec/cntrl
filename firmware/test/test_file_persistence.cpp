#include <cntrl/midi_files.h>
#include <cntrl/expression_pedals.h>
#include "filesystem.h"
#include <cassert>
#include <cstring>

void test_recording_selection(TestFileSystem &filesystem) {
    TestFile source(filesystem), index(filesystem), recording(filesystem);
    TestDirectory directory(filesystem);
    cntrl::midi::MidiFiles files(filesystem, source, index, recording, directory, 1, "/music", "/music/index");
    assert(!files.record({}, 255, false, 0));
    assert(files.record({}, 255, true, 0));
    assert(!files.play(0, {})); // An unfinished recording cannot be selected.
    files.receive(0, uint8_t(0x90), 0); files.receive(0, uint8_t(60), 0); files.receive(0, uint8_t(100), 0);
    files.receive(7, uint8_t(0x90), 0); // Unknown inputs do not index parser memory.
    assert(files.record({}, 255, true, 100));
    assert(filesystem.exists("/music/255-1.mid"));
    assert(files.play(0, {}));
    files.player.cancel();
    assert(files.record({}, 255, true, 200));
    assert(files.record({}, 255, true, 300));
    assert(filesystem.exists("/music/255-2.mid"));
    files.boot();
    assert(files.play(0, {}));
    files.player.cancel();
    TestFile newest(filesystem); assert(newest.open("/music/255-2.mid", cntrl::files::Mode::read));
    assert(source.size() == newest.size());
}
void test_calibration_survives_reload(TestFileSystem &filesystem) {
    assert(filesystem.make_directory("/cntrl"));
    {
        std::ofstream file(filesystem.path(cntrl::CalibrationFile::path));
        file << "settle_ms = 80\n[configurable-1]\nname = \"Boss EV-30, left\"\n"
            "[configurable-2]\nname = 'Right pedal'\n"
            "[configurable-3]\nheel = 900\ntoe = 100\n";
    }
    cntrl::ExpressionPedals pedals(3, filesystem, 1, 1);
    assert(pedals.load_calibrations() && pedals.settle_ms() == 80);
    pedals.configure(nullptr);
    assert(pedals.calibrate());
    int raw[] = {2000, 800};
    unsigned now = 0;
    const auto hold = [&](unsigned duration) {
        const unsigned end = now + duration;
        while (now < end) {
            pedals.poll(++now, [](unsigned jack) { return jack < 2; }, [&](unsigned jack, unsigned) { return raw[jack]; },
                [](const char *) { return true; }, [](unsigned, const char *, const uint8_t *) { return true; });
        }
    };
    hold(42);
    raw[0] = 600;
    hold(42);
    raw[1] = 3000; // Movement on the second jack during the first capture is ignored.
    for (int position : {1500, 2400, 3250, 3780}) {
        raw[0] = position;
        hold(42);
    }
    assert(!pedals.captured());
    hold(81);
    assert(pedals.capture(0).ready() && !pedals.capture(1).ready());
    raw[1] = 700;
    hold(102);
    assert(pedals.capture(1).ready() && pedals.calibrate());
    std::ifstream file(filesystem.path(cntrl::CalibrationFile::path));
    std::string text((std::istreambuf_iterator<char>(file)), {});
    assert(text.find("bits = 12\ncalibration_time = 0.080\n") == 0);
    assert(text.find("name = \"Boss EV-30, left\"\nheel = 600\ntoe = 3780") != text.npos);
    cntrl::ExpressionPedals recovered(3, filesystem, 1, 1);
    assert(recovered.load_calibrations() && recovered.settle_ms() == 80);
    assert(!std::strcmp(recovered.name(0), "Boss EV-30, left"));
    assert(recovered.calibration(0).heel == 600 && recovered.calibration(0).toe == 3780);
    assert(recovered.calibration(1).heel == 3000 && recovered.calibration(1).toe == 700);
    assert(recovered.calibration(2).heel == cntrl::ExpressionCalibration::from_10_bit(900));
    assert(recovered.calibration(2).toe == cntrl::ExpressionCalibration::from_10_bit(100));
}
void test_calibration_time_seconds(TestFileSystem &filesystem) {
    cntrl::ExpressionPedals pedals(1, filesystem, 1, 1);
    const auto load = [&](const char *text) {
        std::ofstream file(filesystem.path(cntrl::CalibrationFile::path));
        file << text;
        file.close();
        return pedals.load_calibrations();
    };
    assert(load("calibration_time = 1\n") && pedals.settle_ms() == 1000);
    assert(load("calibration_time = 1.2 # seconds\n") && pedals.settle_ms() == 1200);
    assert(load("calibration_time = 0.001\n") && pedals.settle_ms() == 1);
    assert(load("calibration_time = 60.000\n") && pedals.settle_ms() == 60000);
    assert(!load("calibration_time = 0\n"));
    assert(!load("calibration_time = 60.001\n"));
    assert(!load("calibration_time = 0.0001\n"));
    assert(!load("settle_ms = 80\ncalibration_time = 1\n"));
}
void test_legacy_calibration_carries_forward(TestFileSystem &filesystem) {
    TestFileSystem legacy(filesystem.path("/legacy"));
    assert(legacy.make_directory("/cntrl"));
    uint8_t record[12]{};
    cntrl::put32(record, 1);
    cntrl::put32(record + 4, 921 | (103u << 16));
    cntrl::put32(record + 8, cntrl::checksum(record, 8));
    TestFile file(legacy);
    assert(file.open("/cntrl/expression-2.cal", cntrl::files::Mode::truncate));
    assert(file.write(0, record, sizeof(record)));
    file.close();

    cntrl::ExpressionPedals pedals(2, legacy, 1, 1);
    assert(pedals.load_calibrations() && pedals.settle_ms() == 1000);
    assert(pedals.calibration(1).heel == cntrl::ExpressionCalibration::from_10_bit(921));
    assert(pedals.calibration(1).toe == cntrl::ExpressionCalibration::from_10_bit(103));
}
int main(int argc, char **argv) {
    cntrl::memory_budget = 524288;
    assert(argc == 2);
    TestFileSystem filesystem(argv[1]);
    test_recording_selection(filesystem);
    test_calibration_survives_reload(filesystem);
    test_calibration_time_seconds(filesystem);
    test_legacy_calibration_carries_forward(filesystem);
}
