#!/usr/bin/env python3
"""Compile the effective MemoryTracker/RegionManager against a watcher-only mock.
Tests protection order, page boundary behavior, concurrent dirty word publication.
Does not claim Android/FEX runtime equivalence.
"""
import argparse, pathlib, subprocess, tempfile
p=argparse.ArgumentParser()
p.add_argument("--source",required=True)
args=p.parse_args()
src=(pathlib.Path(args.source)/"src").resolve()
with tempfile.TemporaryDirectory() as d:
    tmp=pathlib.Path(d)
    def write(path,content):
        target=tmp/path
        target.parent.mkdir(parents=True,exist_ok=True)
        target.write_text(content)
    write("core/emulator_settings.h",r'''
#pragma once
enum GpuReadbacksMode : int {Disabled, Relaxed, Precise};
inline struct { unsigned mode=Precise; unsigned GetReadbacksMode() const {return mode;} } EmulatorSettings;
''')
    write("video_core/page_manager.h",r'''
#pragma once
#include <cassert>
#include <map>
#include <mutex>
#include "common/types.h"
#include "video_core/buffer_cache/region_definitions.h"
namespace VideoCore {
enum class PageOp : s8 {None=0,Track=1,Untrack=-1};
class PageManager {
public:
    unsigned updates{};
    std::pair<int,int> At(VAddr a) {
        std::lock_guard l{mutex};
        return counts[a/4096];
    }
    void UpdatePageWatchersForRegion(VAddr base,const Bounds& bounds,
        const RegionBits& writes,const RegionBits& reads,PageOp w,PageOp r) {
        std::lock_guard l{mutex};
        ++updates;
        for(u64 i=bounds.start_word*PAGES_PER_WORD+bounds.start_page;
            i<=bounds.end_word*PAGES_PER_WORD+bounds.end_page;++i) {
            auto& n=counts[base/4096+i];
            if(w!=PageOp::None&&writes.GetPage(i)) n.first+=int(w);
            if(r!=PageOp::None&&reads.GetPage(i)) n.second+=int(r);
            assert(n.first>=0&&n.first<=1&&n.second>=0&&n.second<=1);
        }
    }
private:
    std::mutex mutex;
    std::map<u64,std::pair<int,int>> counts;
};
}
''')
    write("test.cpp",r'''
#include <algorithm>
#include <array>
#include <atomic>
#include <bit>
#include <cassert>
#include <functional>
#include <iostream>
#include <memory>
#include <thread>
#include <type_traits>
#include <utility>
#include "video_core/buffer_cache/memory_tracker.h"
using namespace VideoCore;
#include "video_core/buffer_cache/retail_shadow.h"
struct FakeMemory {
    std::array<u8,4096> bytes{};
    u64 generation=2;
    u64 MappingGeneration(){return generation;}
    bool OrderedPhysicalSpan(u64,u64,std::uint64_t& p){p=0;return true;}
    void CopySparseMemory(u64 a,u8* dst,u64 n){assert(a==4096&&n==4096);memcpy(dst,bytes.data(),n);}
};
struct Owner {
    template<bool wait>void SendCommand(auto fn){static_assert(wait);fn();}
};
struct BufferCache {
    bool merge_guest_faults;
    MemoryTracker* memory_tracker;
    FakeMemory* memory;
    Owner* liverpool;
    BachataCompat::RetailShadow retail_shadow;
    struct {
        void ForEachInRange(u64 a,u64 n,auto f){f(a,a+n);}
        void Subtract(u64 a,u64 n){assert(a==4096&&n==64);}
    } gpu_modified_ranges;
    int syncs{};
    void InvalidateMemory(VAddr,u64,bool);
    void GuestStore(VAddr,u64);
    void ReadMemory(VAddr a,u64 n,bool write,bool) {
        assert(write);
        ++syncs;
        memory_tracker->UnmarkRegionAsGpuModified(a,n,true);
    }
};
@OWNER@
void CompareFaults(bool merge) {
    EmulatorSettings.mode=merge?Relaxed:Precise;
    PageManager pm;
    auto tracker=std::make_unique<MemoryTracker>(pm);
    FakeMemory memory;
    Owner owner;
    BufferCache cache{merge,tracker.get(),&memory,&owner};
    for(unsigned i=0;i<480;++i) {
        tracker->ForEachUploadRange(4096,4096,true,[](auto,auto){},[]{});
        cache.GuestStore(4099,1);
        assert((pm.At(4096)==std::pair{0,0}));
        memory.bytes[3]^=1;
        unsigned bytes=0;
        tracker->ForEachUploadRange(4096,4096,false,[](auto,auto){},[&] {
            assert((pm.At(4096)==std::pair{1,0}));
            cache.retail_shadow.Upload(memory,cache.gpu_modified_ranges,4096,4096,
                [&](auto a,auto n){assert(a==4096);bytes+=n;});
        });
        assert(bytes==(merge?64:4096));
    }
    assert(cache.syncs==(merge?0:480));
    memory.generation=3;
    tracker->ForEachUploadRange(4096,4096,true,[](auto,auto){},[]{});
    cache.GuestStore(4099,1);
    assert(cache.syncs==(merge?1:481));
}
int main() {
    for(std::string_view serial:{"CUSA18723","CUSA02299","CUSA00093","CUSA00552","OTHER"}) {
        PageManager pm;
        auto tracker=std::make_unique<MemoryTracker>(pm,serial);
        const bool retail=BachataCompat::IsRetailPort(serial);
        constexpr u64 window=256*1024;
        const u64 region=serial=="CUSA18723"?1_MB:retail?4_MB:16_MB;
        assert(tracker->IsRegionCpuModified(region-4096,8192)==retail);
        int slices=0;
        tracker->ForEachUploadRange(region-4096,8192,true,[&](auto,u64 bytes){
            assert(bytes==4096); ++slices;
        },[]{});
        assert(slices==2);
        assert(!tracker->TryGuestWriteWindow(region+4096,4,window));
        assert(tracker->IsRegionGpuModified(region,4096));
        assert(!tracker->TryGuestWriteWindow(window-1,4,window));
        constexpr u64 base=(1ULL<<40)-window;
        assert(tracker->IsRegionCpuModified(base,window)==retail);
        for(int i=0;i<128;++i) {
            tracker->ForEachUploadRange(base,window,false,[](auto,auto){},[]{});
            const unsigned before=pm.updates;
            assert(tracker->TryGuestWriteWindow(base+(i%64)*4096,8,window));
            assert(pm.updates==before+1);
            for(unsigned j=0;j<64;++j)
                assert((pm.At(base+j*4096)==std::pair{0,0}));
        }
    }
    CompareFaults(false);
    CompareFaults(true);
    for (auto mode : {Precise, Relaxed}) {
        EmulatorSettings.mode=mode;
        PageManager pages;
        auto tracker=std::make_unique<MemoryTracker>(pages);
        unsigned flushes=0;
        for (int frame=0;frame<120;++frame) {
            for(int i=0;i<4;++i) {
                const VAddr addr=HIGHER_PAGE_SIZE+65536*i;
                constexpr u64 length=65168;
                u64 uploaded=0;
                tracker->ForEachUploadRange(addr,length,true,
                    [&](VAddr,u64 n){uploaded+=n;},[]{});
                assert(uploaded==65536);
                for (int j=0;j<16;++j)
                    assert((pages.At(addr+4096*j)==std::pair{1,int(mode==Precise)}));
                assert(tracker->IsRegionGpuModified(addr,length));
                tracker->InvalidateRegion(addr+length-4,4,[&]{++flushes;});
                tracker->UnmarkRegionAsGpuModified(addr,length,true);
                assert(!tracker->IsRegionGpuModified(addr,length));
                assert(tracker->IsRegionCpuModified(addr,length));
            }
        }
        assert(flushes==480);
    }
    EmulatorSettings.mode=Precise;
    PageManager pm;
    auto t=std::make_unique<MemoryTracker>(pm);
    constexpr VAddr a=HIGHER_PAGE_SIZE-4096;
    constexpr VAddr b=a+4096;
    constexpr u64 n=8192;
    auto check=[&](int write,int read) {
        assert((pm.At(a)==std::pair{write,read}));
        assert((pm.At(b)==std::pair{write,read}));
    };
    u64 bytes=0;
    int uploads=0;
    auto gather=[&](VAddr addr,u64 size) {
        assert(addr>=a&&addr+size<=a+n);
        bytes+=size;
    };
    t->ForEachUploadRange(a,n,true,gather,[&]{
        assert(bytes==n);
        check(1,0);
        assert(!t->IsRegionGpuModified(a,n));
        ++uploads;
    });
    check(1,1);
    assert(t->IsRegionGpuModified(a,n)&&!t->IsRegionCpuModified(a,n));
    bytes=0;
    t->ForEachUploadRange(a,n,false,gather,[&] {
        assert(bytes==0);check(1,1);++uploads;
    });
    t->UnmarkRegionAsGpuModified(a,n,false);
    check(1,0);
    t->MarkRegionAsCpuModified(a,n);
    check(0,0);
    t->ForEachUploadRange(a,n,false,gather,[&]{
        assert(bytes==n);check(1,0);++uploads;
    });
    check(1,0);
    assert(!t->IsRegionGpuModified(a,n));
    assert(uploads==3);
    bool invalid_called=false;
    auto invalid=[&]{invalid_called=true;};
    t->ForEachUploadRange(a,0,true,gather,invalid);
    t->ForEachUploadRange((1ULL<<40)-4096,8192,true,gather,invalid);
    assert(!invalid_called);
    assert(!t->IsRegionCpuModified(1ULL<<40,4096));
    std::atomic<bool> stop{false};
    std::thread reader([&]{
        while(!stop.load(std::memory_order_acquire))
            (void)t->IsRegionCpuModified(a,n);
    });
    for(int i=0;i<4096;++i){
        t->MarkRegionAsCpuModified(a,n);
        bytes=0;
        t->ForEachUploadRange(a,n,false,gather,[&]{
            assert(bytes==n);
            check(1,0);
        });
    }
    stop.store(true,std::memory_order_release);
    reader.join();

    // Exact mapped-window policy: GPU-owned and dirty pages never get
    // reclassified; a guest write can unprotect clean neighbours only.
    constexpr VAddr window=3*HIGHER_PAGE_SIZE;
    auto count=[](VAddr,u64){};
    t->ForEachUploadRange(window,4*4096,false,count,[]{});
    t->ForEachUploadRange(window+4096,4096,true,count,[]{});
    t->MarkWriteWindow<false>(window,4*4096);
    assert(t->IsRegionCpuModified(window,4096));
    assert(t->IsRegionGpuModified(window+4096,4096));
    assert(!t->IsRegionCpuModified(window+4096,4096));
    assert(t->IsRegionCpuModified(window+8192,4096));
    t->ForEachUploadRange(window,4096,false,count,[]{});
    t->ForEachUploadRange(window+8192,2*4096,false,count,[]{});
    t->MarkWriteWindow<true>(window,4*4096);
    assert(t->IsRegionCpuModified(window,4096));
    assert(!t->IsRegionCpuModified(window+8192,4096));
    std::cout<<"BACHATA_DONOR_GUEST_WRITE_WINDOW_PASS\n";
    std::cout<<"BACHATA_EFFECTIVE_DONOR_UPLOAD_TRANSACTION_PASS cross_region=2 cycles=4096\n";
}
''')
    owner=(src/"video_core/buffer_cache/buffer_cache.cpp").read_text()
    methods=owner[owner.index("void BufferCache::GuestStore("):owner.index("void BufferCache::ReadMemory(")]
    test=tmp/"test.cpp"
    test.write_text(test.read_text().replace("@OWNER@",methods))
    binary=tmp/"test"
    subprocess.run(["c++","-std=c++23","-O2","-pthread","-I",str(tmp),"-I",str(src),str(tmp/"test.cpp"),"-o",str(binary)],check=True)
    subprocess.run([str(binary)],check=True)
