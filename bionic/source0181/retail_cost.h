// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <atomic>
#include <chrono>
#include "common/bachata_compat_profile.h"
#define BACHATA_RETAIL_COSTS 1

namespace RetailCost {
using Clock = std::chrono::steady_clock;
struct alignas(64) Cost {
    std::atomic<uint64_t> calls{}, ns{};
};
inline Cost cp_idle, queue_full, drain, timeline, download, park;
inline std::atomic<uint64_t> bytes{}, timeline_queries{}, write_faults{};
inline bool Active() {
    return BachataCompat::IsRetailPort(Common::ElfInfo::Instance().GameSerial());
}
struct Sample {
    Cost& counter;
    bool enabled{Active()};
    Clock::time_point start{enabled ? Clock::now() : Clock::time_point{}};
    ~Sample() {
        if (!enabled) return;
        auto dt = std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now()-start);
        counter.ns.fetch_add(dt.count(), std::memory_order_relaxed);
        counter.calls.fetch_add(1, std::memory_order_relaxed);
    }
};
}
