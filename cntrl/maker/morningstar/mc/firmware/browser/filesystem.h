#ifndef CNTRL_DEVICE_FILESYSTEM_H
#define CNTRL_DEVICE_FILESYSTEM_H
#include <SD.h>
#include <cntrl/filesystem.h>
#include <cntrl/memory.h>
#include <cntrl/deployment.h>
#include <cstring>
#include "cpu_load.h"

namespace cntrl::device {
// The storage service runs on the main loop. A writable handle can change
// bytes until close, so its entire lifetime counts as an in-progress write.
inline uint64_t sd_write_generation = 0;
inline unsigned sd_open_writers = 0;
inline bool sd_factory_cleanup = false;

class SdFile : public files::File, public CheckedHeapAllocation {
public:
    ~SdFile() override { close(); }
    bool open(const char *path, files::Mode mode) override {
        close();
        if (sd_factory_cleanup && mode != files::Mode::read) return false;
        char mapped[224]; if (!persistent_path(path, mapped)) return false;
        oflag_t flags = mode == files::Mode::read ? O_RDONLY : O_CREAT | O_RDWR;
        if (mode == files::Mode::exclusive) flags |= O_EXCL;
        if (mode == files::Mode::truncate) flags |= O_TRUNC;
        if (mode != files::Mode::read) ++sd_write_generation;
        const CpuWorkScope work(cpu_load, CpuWork::storage);
        file_ = SD.sdfs.open(mapped, flags);
        writable_ = file_ && mode != files::Mode::read;
        if (writable_) ++sd_open_writers;
        return bool(file_);
    }
    void close() override {
        if (file_) {
            const CpuWorkScope work(cpu_load, CpuWork::storage);
            file_.close();
        }
        if (writable_) { --sd_open_writers; writable_ = false; }
    }
    bool opened() const override { return bool(file_); }
    uint32_t size() const override { return const_cast<FsFile &>(file_).size(); }
    int read_some(uint32_t offset, uint8_t *data, unsigned length) override {
        if (!file_) return -1;
        const CpuWorkScope work(cpu_load, CpuWork::storage);
        if (!file_.seekSet(offset)) return files::position_error;
        return file_.read(data, length);
    }
    bool read(uint32_t offset, uint8_t *data, unsigned length) override {
        return read_some(offset, data, length) == int(length);
    }
    int write_some(uint32_t offset, const uint8_t *data, unsigned length) override {
        if (!file_) return 0;
        const CpuWorkScope work(cpu_load, CpuWork::storage);
        if (!file_.seekSet(offset)) return files::position_error;
        return int(file_.write(data, length));
    }
    bool write(uint32_t offset, const uint8_t *data, unsigned length) override {
        return write_some(offset, data, length) == int(length);
    }
    bool resize(uint32_t length) override {
        if (!file_) return false;
        const CpuWorkScope work(cpu_load, CpuWork::storage);
        return file_.truncate(length);
    }
    bool sync() override {
        if (!file_) return false;
        const CpuWorkScope work(cpu_load, CpuWork::storage);
        return file_.sync();
    }
private:
    FsFile file_;
    bool writable_ = false;
};
class SdDirectory : public files::Directory, public CheckedHeapAllocation {
public:
    // Directory traversal and metadata changes are I/O-bound. Keep their
    // instrumented adapters in flash and leave the hot scan code in ITCM.
    __attribute__((section(".flashmem.cntrl_sd_directory_open"), noinline))
    bool open(const char *path) override {
        char mapped[224]; if (!persistent_path(path, mapped)) return false;
        close(); failed_ = false;
        const CpuWorkScope work(cpu_load, CpuWork::storage);
        directory_ = SD.sdfs.open(mapped, O_RDONLY);
        return directory_ && directory_.isDirectory();
    }
    __attribute__((section(".flashmem.cntrl_sd_directory_next"), noinline))
    bool next(char *name, unsigned capacity, bool &is_directory) override {
        const CpuWorkScope work(cpu_load, CpuWork::storage);
        FsFile entry;
        if (!entry.openNext(&directory_, O_RDONLY)) { failed_ = directory_.getError(); return false; }
        bool named = entry.getName(name, capacity);
        size_ = entry.size(); is_directory = entry.isDirectory(); entry.close();
        if (!named) failed_ = true;
        return named;
    }
    __attribute__((section(".flashmem.cntrl_sd_directory_close"), noinline))
    void close() override {
        if (!directory_) return;
        const CpuWorkScope work(cpu_load, CpuWork::storage);
        directory_.close();
    }
    uint64_t entry_size() const override { return size_; }
    bool failed() const override { return failed_; }
private:
    FsFile directory_;
    uint64_t size_ = 0;
    bool failed_ = false;
};
class SdFileSystem : public files::FileSystem {
public:
    __attribute__((section(".flashmem.cntrl_sd_factory_cleanup"), noinline))
    bool clear_cntrl() {
        const CpuWorkScope work(cpu_load, CpuWork::storage);
        if (!available() || sd_open_writers) return false;
        sd_factory_cleanup = true;
        if (SD.sdfs.exists("/cntrl")) {
            FsFile directory = SD.sdfs.open("/cntrl", O_RDONLY);
            if (!directory || !clear_directory(directory, 0)) return false;
        }
        return available() && !SD.sdfs.exists("/cntrl");
    }

    bool exists(const char *path) override {
        char mapped[224]; if (!persistent_path(path, mapped)) return false;
        const CpuWorkScope work(cpu_load, CpuWork::storage);
        return SD.sdfs.exists(mapped);
    }
    __attribute__((section(".flashmem.cntrl_sd_make_directory"), noinline))
    bool make_directory(const char *path) override {
        if (sd_factory_cleanup) return false;
        char mapped[224]; if (!persistent_path(path, mapped)) return false;
        ++sd_write_generation;
        const CpuWorkScope work(cpu_load, CpuWork::storage);
        return SD.sdfs.mkdir(mapped, true);
    }
    __attribute__((section(".flashmem.cntrl_sd_rename"), noinline))
    bool rename(const char *from, const char *to) override {
        if (sd_factory_cleanup) return false;
        char first[224], second[224];
        if (!persistent_path(from, first) || !persistent_path(to, second)) return false;
        ++sd_write_generation;
        const CpuWorkScope work(cpu_load, CpuWork::storage);
        return SD.sdfs.rename(first, second);
    }
    __attribute__((section(".flashmem.cntrl_sd_remove"), noinline))
    bool remove(const char *path) override {
        if (sd_factory_cleanup) return false;
        char mapped[224]; if (!persistent_path(path, mapped)) return false;
        ++sd_write_generation;
        const CpuWorkScope work(cpu_load, CpuWork::storage);
        return SD.sdfs.remove(mapped);
    }
    bool available() const override { return SD.sdfs.card() && !SD.sdfs.card()->errorCode(); }
    std::unique_ptr<files::Directory> directory() override { return std::unique_ptr<files::Directory>(new (std::nothrow) SdDirectory); }
    std::unique_ptr<files::File> file() override { return std::unique_ptr<files::File>(new (std::nothrow) SdFile); }
private:
    __attribute__((section(".flashmem.cntrl_sd_factory_directory"), noinline))
    static bool clear_directory(FsFile &directory, unsigned depth) {
        if (depth == 16 || !directory.isDirectory()) return false;
        FsFile entry;
        while (entry.openNext(&directory, O_RDONLY)) {
            char name[256];
            if (!entry.getName(name, sizeof(name)) || std::strpbrk(name, "/\\:")) return false;
            if (!std::strcmp(name, ".") || !std::strcmp(name, "..")) {
                if (!entry.close()) return false;
                continue;
            }
            if (entry.isDirectory()) {
                if (!clear_directory(entry, depth + 1)) return false;
            } else {
                if (!entry.close() || !directory.remove(name)) return false;
            }
        }
        return !directory.getError() && directory.rmdir();
    }
};
} // namespace cntrl::device
#endif
