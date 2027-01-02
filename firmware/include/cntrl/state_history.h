#pragma once
#include "checked_list.h"
#include "deployment.h"
#include "global_settings.h"
#include "setup_names.h"
#include "usb_frame.h"
#include <charconv>
#include <cstdio>

namespace cntrl {
inline void revision_text(uint64_t number, char *text) {
    *std::to_chars(text, text + 20, number).ptr = 0;
}
struct Revision {
    uint64_t number = 0;
    uint32_t modified = 0, length = 0;
    char label[64] = {};
};
struct StateComparison {
    bool setups = false, selection = false, songs = false, preferences = false, languages = false;
};

// A CST2 record is a snapshot of the mutable journal slots, independent of
// the active deployment root. Content-addressed assets and recordings stay
// shared. The file is never published until its contents have been read back.
class StateHistory {
public:
    using Reload = bool (*)(void *);
    StateHistory(files::FileSystem &filesystem, Deployment &deployment, void *context, Reload reload)
        : fs_(filesystem), deployment_(deployment), context_(context), reload_(reload) {}

#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(state_history_save)
#endif
    bool save(const char *label, uint32_t modified) {
        // A staged upload does not represent the live State.
        if (deployment_.pending()) return true;
        if (!deployment_.ready() || !fs_.available() || (label[0] && !setup_name(label))) return false;
        uint64_t last;
        if (!scan(UINT64_MAX, last, true) || last >= UINT64_MAX - 1) return false;
        if (!fs_.exists(directory) && !fs_.make_directory(directory)) return false;
        char path[64]; filename(last + 1, path);
        if (fs_.exists(path)) return false;
        constexpr const char *temporary = "/cntrl/states/.saving";
        if (!capture(temporary, last + 1, modified, label) || !fs_.rename(temporary, path)) {
            fs_.remove(temporary);
            return false;
        }
        saved_ = last + 1;
        return true;
    }

    bool next(uint64_t before, Revision &out) {
        out = Revision();
        uint64_t number;
        if (!scan(before, number, false)) return false;
        if (!number) return true;
        char path[64]; filename(number, path);
        auto file = fs_.file();
        return file && file->open(path, files::Mode::read) && header(*file, number, out);
    }

#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(state_history_restore)
#endif
    bool restore(uint64_t number, uint32_t modified = 0) {
        if (!number || deployment_.pending() || !deployment_.ready() || !reload_) return false;
        char path[64]; filename(number, path);
        auto file = fs_.file();
        Entries entries;
        if (!file || !file->open(path, files::Mode::read) || !inspect(*file, number, entries)) return false;
        if (!save("Before restore", modified)) return false;
        uint32_t root = deployment_.root();
        do {
            if (++root == 0) return false;
            std::snprintf(path, sizeof(path), "/cntrl/generations/%08lx", (unsigned long)root);
        } while (fs_.exists(path));
        if (!deployment_.begin(root)) return false;
        if (extract(*file, entries) && reload_(context_) && deployment_.commit()) return true;
        deployment_.abort();
        deployment_.prepare_runtime(reload_(context_));
        return false;
    }

#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(state_history_compare)
#endif
    bool compare(uint64_t number, StateComparison &out) {
        out = StateComparison();
        char path[64]; filename(number, path);
        auto file = fs_.file();
        Entries saved, live;
        if (!file || !file->open(path, files::Mode::read) || !inspect(*file, number, saved)
            || !collect(live)) return false;
        for (auto &entry : saved) {
            auto current = std::find_if(live.begin(), live.end(), [&](const Entry &e) {
                return !std::strcmp(e.path, entry.path);
            });
            if (current == live.end()) { changed(entry.path, out); continue; }
            auto source = fs_.file();
            if (!source || !source->open(current->path, files::Mode::read)) return false;
            if (current->size != entry.size) changed(entry.path, out);
            else {
                uint8_t a[256], b[256];
                for (uint32_t i = 0; i < entry.size;) {
                    unsigned n = std::min<uint32_t>(256u, entry.size - i);
                    if (!file->read(entry.offset + i, a, n) || !source->read(i, b, n)) return false;
                    if (std::memcmp(a, b, n)) { changed(entry.path, out); break; }
                    i += n;
                }
            }
            live.erase(current);
        }
        for (auto &entry : live) changed(entry.path, out);
        return true;
    }

    bool erase(uint64_t number) {
        if (deployment_.pending() || !fs_.available()) return false;
        if (number) return remove(number);
        for (;;) {
            uint64_t last;
            if (!scan(UINT64_MAX, last, false)) return false;
            if (!last) return true;
            if (!remove(last)) return false;
        }
    }

    template<class Replies>
    bool command(const char *line, Replies &replies, uint32_t now = 0, uint64_t *pending_restore = nullptr) {
        if (std::strncmp(line, "CNTRL HISTORY ", 14)) return false;
        const char *p = line + 14;
        bool success = false;
        if (!deployment_.pending() && !std::strncmp(p, "SAVE ", 5)) {
            p += 5;
            uint32_t modified;
            const char *end = p + std::strlen(p);
            auto parsed = std::from_chars(p, end, modified);
            char label[64] = {};
            if (parsed.ec == std::errc{} && parsed.ptr < end && *parsed.ptr == ' '
                && (!std::strcmp(parsed.ptr + 1, "-") || unhex_name(parsed.ptr + 1, label))
                && save(label, modified)) {
                char response[40] = "CNTRL SAVED ";
                revision_text(saved_, response + 12);
                replies.reply(response); return true;
            }
        } else if (!std::strncmp(p, "RESTORE ", 8) || !std::strncmp(p, "DELETE ", 7)) {
            const bool restoring = p[0] == 'R';
            p += restoring ? 8 : 7;
            const char *end = p + std::strlen(p);
            uint64_t number;
            auto parsed = std::from_chars(p, end, number);
            if (parsed.ec == std::errc{} && parsed.ptr == end && number != UINT64_MAX) {
                if (restoring && number && pending_restore) {
                    *pending_restore = number;
                    return true;
                }
                success = restoring ? restore(number, now) : erase(number);
            }
        }
        replies.reply(success ? "CNTRL OK" : "CNTRL ERROR state-history");
        return true;
    }

private:
    static constexpr const char *directory = "/cntrl/states";
    struct Entry { char path[64] = {}; uint32_t size = 0, offset = 0; };
    using Entries = CheckedList<Entry>;
    files::FileSystem &fs_;
    Deployment &deployment_;
    void *context_;
    Reload reload_;
    uint64_t saved_ = 0;
    static constexpr const char *slots[] = {
        "/cntrl/setups/bundle/0.bin", "/cntrl/setups/bundle/1.bin",
        "/cntrl/selection/0.bin", "/cntrl/selection/1.bin",
        "/cntrl/songs/0.bin", "/cntrl/songs/1.bin", "/cntrl/songs/2.bin",
        "/cntrl/global/0.bin", "/cntrl/global/1.bin",
        "/cntrl/global/startup-rename-0.bin", "/cntrl/global/startup-rename-1.bin"
    };
    static void changed(const char *path, StateComparison &out) {
        if (!std::strncmp(path, "/cntrl/setups/", 14)) out.setups = true;
        else if (!std::strncmp(path, "/cntrl/selection/", 17)) out.selection = true;
        else if (!std::strncmp(path, "/cntrl/songs/", 13)) out.songs = true;
        else if (!std::strncmp(path, "/cntrl/global/", 14)) out.preferences = true;
        else out.languages = true;
    }
    static void filename(uint64_t number, char (&path)[64]) {
        std::snprintf(path, sizeof(path), "%s/%08lx%08lx.rev", directory,
            (unsigned long)(number >> 32), (unsigned long)(number & 0xffffffff));
    }
    bool remove(uint64_t number) {
        char path[64]; filename(number, path);
        if (!fs_.exists(path)) return false;
        // Never allow an old revision number to identify a different State.
        char marker[64]; std::strcpy(marker, path);
        std::strcpy(marker + std::strlen(marker) - 3, "used");
        auto file = fs_.file();
        if (!file || !file->open(marker, files::Mode::create) || !file->sync()) return false;
        file->close();
        return fs_.remove(path);
    }
    bool scan(uint64_t before, uint64_t &last, bool reservations) {
        last = 0;
        if (!fs_.available()) return false;
        if (!fs_.exists(directory)) return true;
        auto dir = fs_.directory();
        if (!dir || !dir->open(directory)) return false;
        char name[96]; bool folder;
        while (dir->next(name, sizeof(name), folder)) {
            if (folder || std::strlen(name) < 20 || (std::strcmp(name + 16, ".rev")
                && (!reservations || std::strcmp(name + 16, ".used")))) continue;
            uint64_t n;
            auto parsed = std::from_chars(name, name + 16, n, 16);
            if (parsed.ec == std::errc{} && parsed.ptr == name + 16 && n < before && n > last) last = n;
        }
        return !dir->failed();
    }
    static bool language(const char *name) {
        size_t length = std::strlen(name);
        if (length < 6 || length > 19 || std::strcmp(name + length - 4, ".bin")) return false;
        char tag[16] = {};
        std::memcpy(tag, name, length - 4);
        return GlobalSettings::language_valid(tag);
    }
    static bool allowed(const char *path) {
        for (auto slot : slots) if (!std::strcmp(path, slot)) return true;
        return !std::strncmp(path, "/cntrl/languages/", 17) && language(path + 17);
    }
    bool add(Entries &entries, const char *path) {
        auto file = fs_.file();
        if (!file || !file->open(path, files::Mode::read)) return false;
        Entry entry;
        std::strcpy(entry.path, path);
        entry.size = file->size();
        return entries.append(entry) != nullptr;
    }
    bool collect(Entries &entries) {
        for (auto path : slots) if (fs_.exists(path) && !add(entries, path)) return false;
        if (!fs_.exists("/cntrl/languages")) return true;
        auto dir = fs_.directory();
        if (!dir || !dir->open("/cntrl/languages")) return false;
        char name[96]; bool folder;
        while (dir->next(name, sizeof(name), folder)) {
            if (folder || !language(name)) continue;
            char path[64]; std::snprintf(path, sizeof(path), "/cntrl/languages/%.19s", name);
            if (!add(entries, path)) return false;
        }
        return !dir->failed();
    }
    static void update(uint32_t &crc, const uint8_t *bytes, unsigned length) {
        for (unsigned i = 0; i < length; ++i) crc = (crc >> 8) ^ usb_crc_table[(crc ^ bytes[i]) & 255];
    }
    static bool transfer(files::File &source, uint32_t from, uint32_t length, uint32_t &crc,
                         files::File *destination = nullptr, uint32_t to = 0) {
        uint8_t bytes[512];
        for (uint32_t i = 0; i < length;) {
            unsigned n = std::min<uint32_t>(512u, length - i);
            if (!source.read(from + i, bytes, n)
                || (destination && !destination->write(to + i, bytes, n))) return false;
            update(crc, bytes, n);
            i += n;
        }
        return true;
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(state_history_capture)
#endif
    bool capture(const char *path, uint64_t number, uint32_t modified, const char *label) {
        auto file = fs_.file();
        Entries entries;
        if (!file || !collect(entries) || !file->open(path, files::Mode::truncate)) return false;
        uint64_t length = 0;
        for (auto &entry : entries) length += 68ull + entry.size;
        if (length > UINT32_MAX - 92) return false;
        uint8_t head[84] = {'C','S','T','2'};
        binary::write32(head + 4, uint32_t(number));
        binary::write32(head + 8, uint32_t(number >> 32));
        binary::write32(head + 12, modified);
        binary::write32(head + 16, uint32_t(length));
        std::memcpy(head + 20, label, std::strlen(label));
        uint32_t crc = UINT32_MAX;
        update(crc, head, sizeof(head));
        if (!file->write(0, head, sizeof(head))) return false;
        uint32_t offset = sizeof(head);
        for (auto &entry : entries) {
            uint8_t record[68];
            std::memcpy(record, entry.path, 64);
            binary::write32(record + 64, entry.size);
            if (!file->write(offset, record, sizeof(record))) return false;
            update(crc, record, sizeof(record));
            offset += sizeof(record);
            auto source = fs_.file();
            if (!source || !source->open(entry.path, files::Mode::read) || source->size() != entry.size
                || !transfer(*source, 0, entry.size, crc, file.get(), offset)) return false;
            offset += entry.size;
        }
        uint8_t trailer[8] = {0,0,0,0,'D','O','N','E'};
        binary::write32(trailer, ~crc);
        if (!file->write(offset, trailer, sizeof(trailer)) || !file->sync()) return false;
        file->close();
        Entries verified;
        return file->open(path, files::Mode::read) && inspect(*file, number, verified);
    }
    static bool header(files::File &file, uint64_t number, Revision &out) {
        uint8_t head[84];
        if (file.size() < 92 || !file.read(0, head, sizeof(head))
            || std::memcmp(head, "CST2", 4) || head[83]
            || binary::read32(head + 4) != uint32_t(number)
            || binary::read32(head + 8) != uint32_t(number >> 32)
            || binary::read32(head + 16) != file.size() - 92) return false;
        out.number = number;
        out.modified = binary::read32(head + 12);
        out.length = binary::read32(head + 16);
        std::memcpy(out.label, head + 20, 64);
        return !out.label[0] || setup_name(out.label);
    }
#ifdef CNTRL_FLASH_ROUTINE
    CNTRL_FLASH_ROUTINE(state_history_inspect)
#endif
    static bool inspect(files::File &file, uint64_t number, Entries &entries) {
        Revision info;
        if (!header(file, number, info)) return false;
        uint32_t end = file.size() - 8, crc = UINT32_MAX;
        uint8_t trailer[8];
        if (!file.read(end, trailer, 8) || std::memcmp(trailer + 4, "DONE", 4)
            || !transfer(file, 0, end, crc) || ~crc != binary::read32(trailer)) return false;
        bool songs = false;
        for (uint32_t i = 84; i < end;) {
            uint8_t record[68];
            if (end - i < sizeof(record) || !file.read(i, record, sizeof(record)) || record[63]) return false;
            Entry entry;
            std::memcpy(entry.path, record, 64);
            entry.offset = i + sizeof(record);
            entry.size = binary::read32(record + 64);
            if (entry.size > end - entry.offset || !allowed(entry.path)) return false;
            for (auto &prior : entries) if (!name_compare(prior.path, entry.path)) return false;
            if (!entries.append(entry)) return false;
            if (!std::strncmp(entry.path, "/cntrl/songs/", 13)) songs = true;
            i = entry.offset + entry.size;
        }
        return songs;
    }
    bool extract(files::File &file, const Entries &entries) {
        if (!fs_.make_directory("/cntrl/setups/bundle") || !fs_.make_directory("/cntrl/languages")) return false;
        for (auto &entry : entries) {
            auto out = fs_.file();
            uint32_t crc = UINT32_MAX, verify = UINT32_MAX;
            if (!out || !out->open(entry.path, files::Mode::exclusive)
                || !transfer(file, entry.offset, entry.size, crc, out.get()) || !out->sync()) return false;
            out->close();
            if (!out->open(entry.path, files::Mode::read) || out->size() != entry.size
                || !transfer(*out, 0, entry.size, verify) || crc != verify) return false;
        }
        return true;
    }
};
} // namespace cntrl
