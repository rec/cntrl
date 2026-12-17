#pragma once
#include "document.h"
#include <climits>

namespace cntrl {
struct LearnedProgram {
    uint16_t instrument;
    uint32_t bank;
    uint8_t program, msb, lsb;
};

// Append a graph node without changing existing node indices. A Browser
// destination also inserts the corresponding entry in its parallel tables.
#ifdef CNTRL_FLASH_ROUTINE
CNTRL_FLASH_ROUTINE(append_learned_program)
#endif
inline bool append_learned_program(MemoryBuffer &output, const Document &doc, LearnedProgram program,
                                   unsigned list = UINT_MAX, const char *list_name = nullptr, const char *label = nullptr) {
    const unsigned nodes = doc.nodes(), lists = doc.patch_lists(), patches = doc.patches();
    const bool browser = list != UINT_MAX, new_list = browser && list == lists;
    if (nodes >= UINT16_MAX || (browser && (list > lists || patches >= UINT16_MAX
        || (new_list && (lists >= max_patch_lists || !list_name || !*list_name)) || !label || !*label))) return false;
    const auto *source = doc.data();
    const unsigned length = doc.length(), core = doc.core_offset(), core_size = doc.core_length();
    const unsigned graph = doc.graph_metadata(), display = doc.display_metadata();
    const unsigned roots = graph + 16 + 4 * nodes;
    const auto *pickup = doc.pickup_record();
    const unsigned pickup_offset = pickup ? unsigned(pickup - source) : 0;
    const unsigned position = !browser || new_list ? patches : u16(doc.patch_list(list) + 64) + u16(doc.patch_list(list) + 66);
    const unsigned names = browser ? doc.patch_names(position) : 0;
    const unsigned bank = browser ? unsigned(doc.bank(position) - source) : 0;
    const unsigned patch = browser ? unsigned(doc.patch(position) - source) : 0;
    const unsigned metadata = doc.metadata();
    const unsigned lists_start = unsigned(doc.patch_list(0) - source);
    const unsigned list_bytes = new_list ? 68 : 0;
    // Two uint16_t cursors per list, in each controller's eight-byte-aligned array.
    const unsigned cursor_bytes = new_list && !(lists % 2) ? 8 * std::max(1u, doc.page_layout().controllers()) : 0;
    if (doc.page_ram2() > UINT32_MAX - cursor_bytes) return false;
    const uint32_t page_ram2 = doc.page_ram2() + cursor_bytes;
    constexpr unsigned browser_bytes = 82 + 4 + 6;
    uint8_t node[15] = {1, 0, 11, 0, 0, 0, program.program, program.msb, program.lsb, 255, 255};
    binary::write16(node + 4, program.instrument);
    put32(node + 11, program.bank);
    const unsigned graph_bytes = 4 + sizeof(node) + (browser ? 2 : 0);
    const unsigned added = graph_bytes + unsigned(bool(pickup)) + list_bytes + (browser ? browser_bytes : 0);
    const bool in_place = source == output.data;
    if (length > binary::maximum_payload - added || !output.resize(length + added)) return false;
    auto *bytes = output.data;
    if (!in_place) std::memcpy(bytes, source, length);
    unsigned end = length;
    auto insert = [&](unsigned offset, unsigned size) {
        std::memmove(bytes + offset + size, bytes + offset, end - offset);
        std::memset(bytes + offset, 0, size);
        end += size;
        return bytes + offset;
    };

    std::memcpy(insert(display, sizeof(node)), node, sizeof(node));
    if (browser) binary::write16(insert(roots + 2 * position, 2), uint16_t(nodes));
    put32(insert(roots, 4), display - graph + 4 + (browser ? 2 : 0));
    for (unsigned i = 0; i < nodes; ++i) {
        auto *offset = bytes + graph + 16 + 4 * i;
        put32(offset, u32(offset) + 4 + (browser ? 2 : 0));
    }
    put32(bytes + graph + 4, display - graph + graph_bytes);
    binary::write16(bytes + graph + 8, uint16_t(nodes + 1));
    if (browser) binary::write16(bytes + graph + 12, uint16_t(patches + 1));
    if (pickup_offset) {
        insert(pickup_offset + 9 + nodes, 1);
        binary::write16(bytes + pickup_offset + 4, uint16_t(nodes + 1));
    }

    if (browser) {
        std::memset(insert(names, 6), 255, 6); // No catalogue names for the learned patch.
        put32(insert(bank, 4), program.bank);
        auto *entry = insert(patch, 82);
        binary::write16(entry, program.instrument);
        binary::write16(entry + 2, uint16_t(list));
        std::memcpy(entry + 4, node + 6, 5);
        std::snprintf(reinterpret_cast<char *>(entry + 12), 64, "%s", label);
        std::memset(entry + 76, 255, 6);
        if (new_list) {
            auto *record = insert(lists_start + 68 * lists, 68);
            std::snprintf(reinterpret_cast<char *>(record), 64, "%s", list_name);
            binary::write16(record + 64, uint16_t(position));
            binary::write16(record + 66, 1);
        } else {
            auto *count = bytes + lists_start + 68 * list + 66;
            binary::write16(count, uint16_t(u16(count) + 1));
            for (unsigned i = list + 1; i < lists; ++i) {
                auto *start = bytes + lists_start + 68 * i + 64;
                binary::write16(start, uint16_t(u16(start) + 1));
            }
        }
        binary::write16(bytes + core + 14, uint16_t(lists + unsigned(new_list)));
        binary::write16(bytes + core + 16, uint16_t(patches + 1));
        put32(bytes + metadata + 82 + list_bytes + scrolling_offset + 8, page_ram2);
    }
    put32(bytes + core + 8, core_size + added);
    if (core) {
        put32(bytes + 12, length + added - binary::header_size);
        put32(bytes + 24, core_size + added);
    }
    return binary::seal_setup(bytes, length + added);
}
} // namespace cntrl
