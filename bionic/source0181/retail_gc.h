// SPDX-License-Identifier: GPL-2.0-or-later
// Adapted from Daedalus bbport_gc_budget and its Android texture collector.
// Keep state per cache so a new title never inherits another game's pressure.
#pragma once
#include "retail_budget_policy.h"
#include <array>
#include <chrono>
#include <cstdio>
#include <cstdlib>

namespace RetailGc {
using namespace BbGcBudgetPolicy;
using Clock = std::chrono::steady_clock;
struct Sample {
    u64 available{}, total{}, free{};
    double psi{-1};
    bool valid{};
};
inline Sample Read() {
    Sample s;
    if (auto* f=std::fopen("/proc/meminfo","r")) {
        char line[160];
        unsigned mask=0;
        while (std::fgets(line,sizeof(line),f) && mask!=7) {
            unsigned long long kb;
            if (std::sscanf(line,"MemAvailable: %llu kB",&kb)==1) { s.available=kb*1024; mask|=1; }
            else if (std::sscanf(line,"SwapTotal: %llu kB",&kb)==1) { s.total=kb*1024; mask|=2; }
            else if (std::sscanf(line,"SwapFree: %llu kB",&kb)==1) { s.free=kb*1024; mask|=4; }
        }
        std::fclose(f);
        s.valid=mask==7;
    }
    if (auto* f=std::fopen("/proc/pressure/memory","r")) {
        char line[160];
        while (std::fgets(line,sizeof(line),f))
            if (std::sscanf(line,"full avg10=%lf",&s.psi)==1) break;
        std::fclose(f);
    }
    return s;
}
struct State {
    Clock::time_point next_sample{}, next_scan{};
    u64 ceiling{}, current{}, second{};
    int relaxed{};
    bool tight{}, initialized{};
    std::array<u64,64> history{};
    void SampleRam(const Sample& s,u64 used) {
        if (!initialized) {
            const char* env=std::getenv("BB_GC_BUDGET_MB");
            const u64 mb=s.available>>20;
            const u64 automatic=s.valid?std::clamp<u64>(mb>1536?mb-1536:0,1024,4096):4096;
            ceiling=current=(env && *env ? std::strtoull(env,nullptr,10) : automatic)*MiB;
            initialized=true;
            return;
        }
        const char* adapt=std::getenv("BB_GC_ADAPT");
        if (!s.valid || ceiling<=1024*MiB || (adapt && *adapt=='0')) return;
        auto decision=Step(current,ceiling,used,s.available,s.total,s.free,s.psi,relaxed);
        current=decision.bytes;
        tight=decision.short_memory;
    }
    void Record(u64 now,u64 tick) {
        const auto count=std::min<u64>(now-second,history.size());
        for(u64 i=0;i<count;++i) history[(now-i)%history.size()]=tick;
        second=now;
    }
    u64 Cutoff(u64 tick,bool pressure,bool critical,bool aggressive,bool spider,bool drive) const {
        const u64 age=aggressive?(drive?160:40):pressure?80:16;
        auto cutoff=tick-std::min(age,tick);
        if (!drive && (!pressure || (spider && !tight && !critical))) {
            const u64 seconds=pressure?8:(tight?5:20);
            cutoff=std::min(cutoff,history[(second-seconds)%history.size()]);
        }
        return cutoff;
    }
};
}
