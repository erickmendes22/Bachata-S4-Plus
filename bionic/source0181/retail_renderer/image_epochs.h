#pragma once
#include <array>
#include <algorithm>
#include <cstdint>
namespace EldenWorkload {
// Each bucket is a conservative epoch for a 1 MiB guest region. Collisions only
// cause cache misses; never let a change to an overlapping image go unnoticed.
struct ImageEpochs {
    static constexpr std::uint64_t Shift=20, Limit=4096;
    std::array<std::uint64_t,Limit> epochs{};
    std::uint64_t wide_epoch=0;
    static constexpr bool Valid(std::uint64_t address,std::uint64_t size) {
        return size && size-1<=UINT64_MAX-address;
    }
    constexpr void Change(std::uint64_t address,std::uint64_t size,std::uint64_t epoch) {
        if (!Valid(address,size)) {wide_epoch=epoch;return;}
        const auto first=address>>Shift, last=(address+size-1)>>Shift;
        if (last-first>=Limit) {wide_epoch=epoch;return;}
        for(auto page=first;page<=last;++page) epochs[page%Limit]=epoch;
    }
    constexpr std::uint64_t Get(std::uint64_t address,std::uint64_t size,std::uint64_t global,
                                std::uint64_t max_regions=8) const {
        if (!Valid(address,size)) return global;
        const auto first=address>>Shift,last=(address+size-1)>>Shift;
        if(last-first>=max_regions) return global;
        auto epoch=wide_epoch;
        for(auto page=first;page<=last;++page) epoch=std::max(epoch,epochs[page%Limit]);
        return epoch;
    }
};
} // namespace EldenWorkload
