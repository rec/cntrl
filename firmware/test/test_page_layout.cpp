#include "page_fixture.h"
#include <cassert>
#include <cstring>
#include <cstdio>
#include <vector>

int main(int argc,char **argv) {
    cntrl::memory_budget = 1024 * 1024;
    if (argc == 2 && !std::strcmp(argv[1],"caps")) {
        for (unsigned type = 0; type <= cntrl::PageLayout::contact; ++type) {
            if (type == 0 || type == 2 || type == 13 || type == 18 || (type >= 5 && type <= 9)) continue; // Unassigned page IDs.
            for (unsigned displays : {1u,3u,5u}) std::printf("%u ",cntrl::PageLayout::maximum_displays(type,displays));
            std::puts("");
        }
        return 0;
    }
    {
        auto bytes = page_fixture(2,{cntrl::PageLayout::contact,1},{{0},{1}});
        cntrl::PageLayout layout{bytes.data()}; cntrl::PageAllocation allocation;
        assert(allocation.prepare(layout)); allocation.finish(true);
        allocation.configure(layout, false);
        assert(allocation.region(0).count == 0 && allocation.region(1).first == 0);
        assert(allocation.update_contact(true));
        assert(allocation.region(0).selected == 0 && allocation.region(1).first == 1);
        assert(allocation.update_contact(false));
        assert(allocation.region(0).count == 0 && allocation.region(1).first == 0);
    }
    for (unsigned displays : {1u,2u,5u,17u,255u}) {
        auto bytes = page_fixture(displays,{11,1},{{0,1}});
        cntrl::PageLayout layout{bytes.data()}; cntrl::PageAllocation allocation;
        assert(allocation.prepare(layout)); allocation.finish(true); allocation.configure(layout);
        assert(layout.displays() == displays && layout.pages() == 2 && layout.length() == bytes.size());
        if (displays == 1) {
            assert(allocation.controller_display(0,0) == -1);
            assert(allocation.controller_display(0,1) == 0);
            assert(allocation.controller_display(0,2) == -1);
        } else {
            for (unsigned logical = 0; logical < displays; ++logical) assert(allocation.controller_display(0,logical) == int(logical));
        }
        allocation.select(1); assert(allocation.region(0).count == 1 && !allocation.controller_visible(0));
    }
    auto shared = page_fixture(3,{1,10,11,1},{{0,1},{2},{3}});
    cntrl::PageLayout shared_layout{shared.data()}; cntrl::PageAllocation shared_allocation;
    assert(shared_allocation.prepare(shared_layout)); shared_allocation.finish(true); shared_allocation.configure(shared_layout);
    assert(shared_allocation.controller_display(0,0) == -1);
    assert(shared_allocation.controller_display(0,1) == 1);
    assert(shared_allocation.controller_display(0,2) == -1);
    for (unsigned tool : {cntrl::PageLayout::time, cntrl::PageLayout::language}) {
        auto bytes = page_fixture(3, {cntrl::PageLayout::patch_chooser, 1, tool}, {{0}, {1, 2}});
        cntrl::PageLayout layout{bytes.data()};
        cntrl::PageAllocation allocation;
        assert(allocation.prepare(layout)); allocation.finish(true); allocation.configure(layout);
        assert(allocation.controller_display(0, 0) == 0 && allocation.controller_display(0, 1) == 1);
        allocation.select(2);
        assert(allocation.region(1).first == 1 && allocation.region(1).count == 2);
        assert(allocation.controller_display(0, 0) == 0);
        assert(allocation.controller_display(0, 1) == -1 && allocation.controller_display(0, 2) == -1);
        // An explicitly prioritized sent pane can still take the surviving display.
        auto *priority = bytes.data() + (layout.page(0) - bytes.data()) + 2;
        std::swap(priority[1], priority[2]);
        assert(allocation.controller_display(0, 0) == -1 && allocation.controller_display(0, 1) == 0);
    }
    shared_allocation.select(1);
    assert(shared_allocation.controller_display(0,0) == 0);
    assert(shared_allocation.controller_display(0,1) == 1);
    assert(shared_allocation.controller_display(0,2) == -1);
    for (bool left : {false,true}) {
        auto bytes = page_fixture(3,{11,12,1,10,11},{{0,2},{1,3,4}},left);
        cntrl::PageLayout layout{bytes.data()}; cntrl::PageAllocation allocation;
        assert(allocation.prepare(layout)); allocation.finish(true); allocation.configure(layout);
        assert(allocation.focus() == 0 && allocation.selected() == 0);
        assert(allocation.region(0).count == 2);
        assert(allocation.region(1).count == 1);
        assert(allocation.controller_display(0,0) == 0);
        assert(allocation.controller_display(0,2) == -1);
        allocation.select(3);
        assert(allocation.selected() == 3 && allocation.region(1).count == 0);
        assert(allocation.region(0).selected == 0 && allocation.region(0).count == 3);
        allocation.select(4); assert(allocation.controller_visible(0) && allocation.controller_visible(1));
        assert(allocation.controller_display(1,left ? 1 : 0) == int(allocation.region(1).first));
        allocation.select(2); assert(allocation.region(0).count == 1 && allocation.region(1).count == 2);
        allocation.select(3); assert(allocation.selected() == 3);
        assert(allocation.region(0).count == 1);
    }
    auto left = page_fixture(3,{11,12},{{0},{1}},true);
    auto right = page_fixture(3,{11,12},{{1},{0}},false);
    cntrl::PageAllocation a,b;
    assert(a.prepare({left.data()}) && b.prepare({right.data()})); a.finish(true); b.finish(true);
    a.configure({left.data()}); b.configure({right.data()});
    assert(a.region(0).count == b.region(1).count && a.region(1).count == b.region(0).count);
    for (unsigned type = 0; type <= cntrl::PageLayout::arpeggiator; ++type)
        assert(cntrl::PageLayout::maximum_displays(type,5) == (type == 10 ? 0u : type == 11 ? 5u : 1u));
    for (unsigned type = 0; type <= cntrl::PageLayout::arpeggiator; ++type) {
        if (type == 10 || type == 11) continue;
        for (unsigned saved : {0u,3u}) {
            auto bytes = page_fixture(5,{11,type},{{0},{1}});
            cntrl::PageLayout layout{bytes.data()};
            bytes[layout.record(1) - bytes.data() + 33] = uint8_t(saved);
            cntrl::PageAllocation allocation;
            assert(allocation.prepare(layout)); allocation.finish(true); allocation.configure(layout);
            assert(allocation.region(1).count == 1 && allocation.region(0).count == 4);
            assert(allocation.controller_display(0,3) == 3);
            assert(allocation.controller_display(0,4) == -1);
        }
    }
}
