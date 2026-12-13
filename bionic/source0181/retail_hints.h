// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#ifdef __ANDROID__
#include <algorithm>
#include <array>
#include <atomic>
#include "common/bachata_title_ids.h"
#include <cstdint>
#include <cstdio>
#include <ctime>
#include <dlfcn.h>
#include <mutex>
#include <pthread.h>
#include <string_view>
#include <sys/resource.h>
#include <unistd.h>

// Daedalus frame policy adapted to FEX thread names. The session contains
// emulation and recording workers, never a Vulkan wait or the UI thread.
namespace RetailHints {
// Thread names are assigned before param.sfo is open. Never query ElfInfo
// from the naming hook. Publish only the policy, not a borrowed title ID.
enum class Profile : uint8_t { Off, Spider, Elden };
inline constinit std::atomic<Profile> profile{Profile::Off};
inline void Select(std::string_view serial) {
    profile.store(BachataCompat::IsSpiderMan(serial) ? Profile::Spider :
                  BachataCompat::IsEldenRing(serial) ? Profile::Elden : Profile::Off,
                  std::memory_order_release);
}
inline Profile Current() {
    return profile.load(std::memory_order_acquire);
}
struct Worker {
    int32_t tid{};
    clockid_t clock{};
    int64_t previous{};
};
inline int64_t Now(clockid_t id) {
    timespec ts{};
    return clock_gettime(id,&ts)==0 ? int64_t(ts.tv_sec)*1000000000+ts.tv_nsec : 0;
}
struct Group {
    std::mutex mutex;
    std::array<Worker,7> workers{};
    bool changed{};
    int64_t last{};
    void* session{};
    void* lib=dlopen("libandroid.so",RTLD_NOW|RTLD_LOCAL);
    template<class T> T Load(const char* name) {
        return lib ? reinterpret_cast<T>(dlsym(lib,name)) : nullptr;
    }
    using Manager=void*(*)();
    using Create=void*(*)(void*,const int32_t*,size_t,int64_t);
    using Report=int(*)(void*,int64_t);
    using Close=void(*)(void*);
    Manager manager=Load<Manager>("APerformanceHint_getManager");
    Create create=Load<Create>("APerformanceHint_createSession");
    Report report=Load<Report>("APerformanceHint_reportActualWorkDuration");
    Close close=Load<Close>("APerformanceHint_closeSession");
    void Reset() {
        if(session) close(session);
        session=nullptr;
        changed=true;
        last=0;
    }
    void Frame() {
        std::scoped_lock lock{mutex};
        if(!manager || !create || !report || !close) return;
        if(changed) {
            changed=false;
            int32_t tids[7]{};
            size_t count=0;
            for(auto& w:workers) if(w.tid) tids[count++]=w.tid;
            if(count>=2) {
                if(auto* m=manager()) session=create(m,tids,count,16666667);
                std::fprintf(stderr,"BACHATA_ADPF workers=%zu active=%d\n",count,int(session!=nullptr));
            }
        }
        if(!session) return;
        const auto now=Now(CLOCK_MONOTONIC);
        const auto interval=now-last;
        int64_t work=0;
        for(auto& w:workers) if(w.tid) {
            const auto cpu=Now(w.clock);
            if(cpu && w.previous) work=std::max(work,cpu-w.previous);
            w.previous=cpu;
        }
        if(last && interval>0 && interval<=1000000000 && work>0)
            report(session,std::min(interval,work));
        last=now;
    }
};
inline Group& State() {
    // TLS unregisters even during process shutdown.
    static auto* state=new Group;
    return *state;
}
struct Registration {
    int slot=-1;
    int32_t tid{};
    void Clear() {
        if(slot<0) return;
        auto& g=State();
        std::scoped_lock lock{g.mutex};
        if(g.workers[slot].tid==tid) {
            g.workers[slot]={};
            g.Reset();
        }
        slot=-1;
    }
    ~Registration() { Clear(); }
};
inline void Name(std::string_view name) {
    const auto selected=Current();
    const bool spider=selected==Profile::Spider;
    const bool elden=selected==Profile::Elden;
    static thread_local Registration reg;
    reg.Clear();
    if(!spider && !elden) return;
    const int slot=name=="Game:Main" ? 0 : name=="shadPS4:GpuCommandProcessor" ? 1 :
        name=="shadPS4:GpuDraw" ? 2 : name=="shadPS4:GpuRecorder" ? 3 :
        ((spider && name=="Render Thread") || (elden && name.starts_with("GXRender"))) ? 4 :
        elden && name=="bb:DrawPrep0" ? 5 : elden && name=="bb:DrawPrep1" ? 6 : -1;
    if(slot<0) return;
    clockid_t clock{};
    if(pthread_getcpuclockid(pthread_self(),&clock)!=0) return;
    if(spider && (slot==2 || slot==4) && getpriority(PRIO_PROCESS,0)>-12) {
        const int rc=setpriority(PRIO_PROCESS,0,-12);
        std::fprintf(stderr,"BACHATA_SPIDER_PRIORITY slot=%d rc=%d effective=%d\n",
                     slot,rc,getpriority(PRIO_PROCESS,0));
    }
    auto& g=State();
    std::scoped_lock lock{g.mutex};
    reg.slot=slot;
    reg.tid=gettid();
    g.Reset();
    g.workers[slot]={reg.tid,clock,0};
}
} // namespace RetailHints
#endif
