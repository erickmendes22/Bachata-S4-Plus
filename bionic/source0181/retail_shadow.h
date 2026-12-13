// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once

#include <algorithm>
#include <array>
#include <cstdint>
#include <cstring>
#include <map>
#include <vector>

// Android Ports' ShadowGpuData/ForEachShadowRun, using FEX backing aliases.
// Only the recording owner or a CP command after a FIFO drain touches this map.
namespace BachataCompat {
class RetailShadow {
    using Addr = std::uint64_t;
    using Bytes = std::array<std::uint8_t,4096>;
    struct Range { unsigned begin, end; };
    struct Snapshot {
        Addr physical;
        Bytes before;
        std::vector<Range> ranges;
    };
    std::map<Addr, Snapshot> pages;

    static bool Same(auto& memory, Addr page, const Snapshot& saved) {
        Addr physical;
        return memory.OrderedPhysicalSpan(page,4096,physical) && physical==saved.physical;
    }

    static void Runs(auto& memory, Addr page, const Snapshot& saved, auto&& emit) {
        Bytes current;
        memory.CopySparseMemory(page,current.data(),4096);
        for (auto [begin,end] : saved.ranges) {
            unsigned run=begin;
            bool owned=false;
            for (unsigned i=begin,next; i<end; i=next) {
                next=std::min(end,(i+64u)&~63u);
                const bool changed=std::memcmp(current.data()+i,saved.before.data()+i,next-i)!=0;
                if (i>begin && owned!=changed) {
                    emit(page+run,page+i,owned);
                    run=i;
                }
                owned=changed;
            }
            emit(page+run,page+end,owned);
        }
    }

public:
    bool Empty() const { return pages.empty(); }
    // Never drop old pages to make room. Use the synchronous path at capacity.
    bool Capture(auto& memory, auto& dirty, Addr address, Addr size) {
        const Addr page=address&~Addr{4095};
        if (!size || size>4096-(address-page)) return false;
        if (auto it=pages.find(page); it!=pages.end()) {
            if (Same(memory,page,it->second)) return true;
            pages.erase(it);
        }
        if (pages.size()>=2048) return false;
        const auto generation=memory.MappingGeneration();
        Snapshot saved;
        if ((generation&1) || !memory.OrderedPhysicalSpan(page,4096,saved.physical)) return false;
        dirty.ForEachInRange(page,4096,[&](Addr start,Addr end) {
            saved.ranges.push_back({unsigned(start-page),unsigned(end-page)});
        });
        if (saved.ranges.empty()) return false;
        memory.CopySparseMemory(page,saved.before.data(),4096);
        if (memory.MappingGeneration()!=generation) return false;
        pages.emplace(page,std::move(saved));
        return true;
    }

    void Upload(auto& memory, auto& dirty, Addr start, Addr size, auto&& copy) {
        Addr cursor=start;
        const Addr end=start+size;
        for (auto it=pages.lower_bound(start);it!=pages.end() && it->first<end;) {
            const auto page=it->first;
            if (Same(memory,page,it->second)) {
                Runs(memory,page,it->second,[&](Addr a,Addr b,bool owned) {
                    if (owned) dirty.Subtract(a,b-a);
                    else {
                        if (a>cursor) copy(cursor,a-cursor);
                        cursor=b;
                    }
                });
            } else {
                dirty.Subtract(page,4096);
            }
            it=pages.erase(it);
        }
        if (cursor<end) copy(cursor,end-cursor);
    }

    // Compare *after* GPU completion. Exclude changed guest blocks from the
    // writeback itself instead of overwriting and then restoring guest bytes.
    void Publish(auto& memory, Addr start, const std::uint8_t* src, Addr size) {
        Addr cursor=start;
        const Addr end=start+size;
        auto skip=[&](Addr a,Addr b) {
            if (b<=cursor || a>=end) return;
            if (a>cursor) memory.WriteSparseBacking(cursor,src+(cursor-start),a-cursor);
            cursor=std::min(end,b);
        };
        for (auto it=pages.lower_bound(start&~Addr{4095});it!=pages.end() && it->first<end;++it) {
            if (!Same(memory,it->first,it->second)) skip(it->first,it->first+4096);
            else Runs(memory,it->first,it->second,[&](Addr a,Addr b,bool owned) {
                if (owned) skip(a,b);
            });
        }
        if (cursor<end) memory.WriteSparseBacking(cursor,src+(cursor-start),end-cursor);
    }

    void Release(Addr address, Addr size) {
        pages.erase(pages.lower_bound(address&~Addr{4095}),pages.lower_bound(address+size));
    }
};
}
