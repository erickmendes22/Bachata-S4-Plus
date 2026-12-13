// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <cstdint>
#include <vector>
#include "common/bachata_title_ids.h"

namespace BachataCompat {
struct RetailMemory {
    uint64_t read = 512 * 1024, write = 512 * 1024;
    bool single_refresh = false;

    constexpr explicit RetailMemory(std::string_view serial) : single_refresh(IsRetailPort(serial)) {
        if (IsDriveclub(serial)) read = write = 64 * 1024;
        if (IsEldenRing(serial)) write = 4096;
    }
};

// Mirror of resident_ranges, accessed under the same recording ownership.
// Blocks and ranges always use absolute guest indices and an exclusive upper bound.
class ResidentBlocks {
    std::vector<uint64_t> words;
    static constexpr uint64_t Mask(uint64_t first, uint64_t end) {
        return (~uint64_t{} << (first & 63)) & (~uint64_t{} >> ((-end) & 63));
    }
public:
    void Init(uint64_t count) { words.assign((count + 63) / 64, 0); }
    bool Contains(uint64_t first, uint64_t end) const {
        if (first >= end || end > words.size() * 64) return false;
        const auto lo = first / 64, hi = (end - 1) / 64;
        if (lo == hi) return (~words[lo] & Mask(first, end)) == 0;
        if ((~words[lo] & Mask(first, 0)) || (~words[hi] & Mask(0, end))) return false;
        for (auto i = lo + 1; i < hi; ++i) if (~words[i]) return false;
        return true;
    }
    void Set(uint64_t first, uint64_t end, bool present) {
        if (first >= end || end > words.size() * 64) return;
        const auto lo = first / 64, hi = (end - 1) / 64;
        for (auto i = lo; i <= hi; ++i) {
            const auto mask = Mask(i == lo ? first : 0, i == hi ? end : 0);
            if (present) words[i] |= mask;
            else words[i] &= ~mask;
        }
    }
};
}
