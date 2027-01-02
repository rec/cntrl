#pragma once
#include "filesystem.h"
#include "hardware.h"
#include <cstdio>
#include <cstring>

namespace cntrl {
// File naming and commit policy for setup bundles and setup selection.
class SetupFiles : public SetupStorage {
public:
    SetupFiles(files::FileSystem &filesystem, files::File &reader, files::File &writer)
        : filesystem_(filesystem), reader_(reader), writer_(writer) {}
    bool ready = false;
    bool available() const override { return ready && filesystem_.available(); }
    void choose(const char *name) override {
        std::snprintf(directory_, sizeof(directory_), name[0] ? "/cntrl/setups/%s" : "/cntrl/selection", name);
    }
    bool next(const char *, char *) override { return false; }
    void catalogue_begin() override {}
    bool catalogue_step(char *name) override { name[0] = 0; return true; }
    unsigned size(unsigned slot) override {
        if (!ready) return 0;
        char path[144]; filename(slot, path);
        unsigned result = reader_.open(path, files::Mode::read) ? reader_.size() : 0;
        reader_.close(); return result;
    }
    bool read(unsigned slot, unsigned offset, uint8_t *data, unsigned length) override {
        if (!ready) return false;
        char path[144]; filename(slot, path);
        bool result = reader_.open(path, files::Mode::read) && reader_.read(offset, data, length);
        reader_.close(); return result;
    }
    bool begin(unsigned slot) override {
        if (!ready || (!filesystem_.exists(directory_) && !filesystem_.make_directory(directory_))) return false;
        char path[144]; filename(slot, path); position_ = 0;
        return writer_.open(path, files::Mode::truncate);
    }
    bool write(const uint8_t *data, unsigned length) override {
        if (!writer_.write(position_, data, length)) return false;
        position_ += length; return true;
    }
    bool finish() override {
        bool synced = writer_.opened() && writer_.sync(); writer_.close(); return synced;
    }
    bool flush() override { return writer_.opened() && writer_.sync(); }
    bool patch(unsigned offset, const uint8_t *data, unsigned length) override {
        return writer_.opened() && writer_.write(offset, data, length);
    }
private:
    files::FileSystem &filesystem_;
    files::File &reader_, &writer_;
    unsigned position_ = 0;
    char directory_[128] = {};
    void filename(unsigned slot, char (&path)[144]) const { std::snprintf(path, sizeof(path), "%s/%u.bin", directory_, slot); }
};
} // namespace cntrl
