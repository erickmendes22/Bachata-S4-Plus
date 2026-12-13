"""Compile production stage/lease helpers; exercise publication and live mapping."""
import argparse,subprocess,tempfile
from pathlib import Path
p=argparse.ArgumentParser();p.add_argument('--source',type=Path,required=True);a=p.parse_args()
src=a.source/'src'
# libstdc++ can retain removed shared_ptr::unique() as an extension; Android libc++ cannot.
assert '.unique(' not in (src/'video_core/amdgpu/bachata_draw_snapshot.h').read_text(), 'C++17-removed shared_ptr::unique() in production snapshot'
code=r'''
#include "video_core/amdgpu/bachata_draw_snapshot.h"
#include <chrono>
#include <optional>
#include <cassert>
using U=std::uint32_t;
struct Sharp { std::array<std::uint64_t,4> w{}; static Sharp Null(bool=false){return {};} auto Address()const{return w[0];}};
struct Resource {
    bool is_written{},is_depth{},is_array{};
    unsigned array_size{};
    bool IsSpecial()const{return false;}
    Sharp GetSharp(const auto& i,bool=true)const{Sharp s;s.w[0]=i.flattened_ud_buf[0];return s;}
};
struct Info {
    unsigned sw_stage{};std::optional<int> params;
    std::span<const U> user_data;std::vector<U> flattened_ud_buf,sharp_tables;
    std::vector<std::uint64_t> srt_guest_sources;
    std::uint64_t pgm_base{};
    std::vector<Resource> buffers,images,samplers;
    BachataPreparedSharps::Stage<Sharp,Sharp,Sharp> order_sharps;
};
int main(){
    BachataPreparedSharps::Worker workers{1};
    std::atomic<bool> entered{},release{};
    while(!workers.TrySubmit([&]{entered=true;while(!release)std::this_thread::yield();})) {}
    while(!entered)std::this_thread::yield();
    assert(workers.TrySubmit([]{}));
    assert(!workers.TrySubmit([]{},1));
    Info source;source.flattened_ud_buf={123};source.buffers.resize(1);source.images.resize(1);source.samplers.resize(1);
    BachataDrawPipe::Snapshots<Info,1> packet;
    const Info* p=&source;
    packet.Capture(std::span{&p,1},false,&workers);
    assert(!packet.pointers[0]->order_sharps.ready.load());
    assert(packet.pointers[0]->order_sharps.GetBuffer(*packet.pointers[0],packet.pointers[0]->buffers[0]).Address()==123);
    release=true;
    packet.Capture(std::span{&p,1},true);
    auto lease=packet.storage;
    const auto& old=*lease->pointers[0];
    source.flattened_ud_buf[0]=456;
    packet.Capture(std::span{&p,1},false);
    assert(packet.storage!=lease);
    // Even if the background work is not yet ready, the old snapshot is immutable.
    assert(old.order_sharps.GetBuffer(old,old.buffers[0]).Address()==123);
    assert(packet.pointers[0]->order_sharps.GetBuffer(*packet.pointers[0],packet.pointers[0]->buffers[0]).Address()==456);
    for(int n=0;n<200&&!old.order_sharps.ready.load(std::memory_order_acquire);++n)
        std::this_thread::sleep_for(std::chrono::milliseconds(1));
    if(!old.order_sharps.ready.load(std::memory_order_acquire)) {
        // Nonblocking submission is allowed to decline, so explicitly prepare the independent snapshot.
        auto isolated=old;isolated.order_sharps.Prepare(isolated);
        assert(isolated.order_sharps.GetImage(isolated,isolated.images[0],[](auto){return false;}).Address()==0);
    } else {
        auto s=old.order_sharps.GetImage(old,old.images[0],[](auto){return true;});
        assert(s.Address()==123);
        assert(old.order_sharps.GetImage(old,old.images[0],[](auto){return false;}).Address()==0);
        assert(old.order_sharps.Hash(old,old.images[0],s)==BachataPreparedSharps::ImageHash(s,old.images[0]));
        assert(!old.order_sharps.Hash(old,old.images[0],Sharp{}));
    }
    // Exclusive snapshots can reuse the allocation; leased snapshots must not.
    const auto* reusable=packet.storage.get();
    source.flattened_ud_buf[0]=789;
    packet.Capture(std::span{&p,1},false);
    assert(packet.storage.get()==reusable);
    assert(packet.pointers[0]->flattened_ud_buf[0]==789);
    // A validated PM4 result must outlive the scanner and be cleared on reuse.
    auto prior=std::make_shared<decltype(source.order_sharps)>();
    prior->Prepare(source);
    packet.storage->values[0].order_sharps.Adopt(prior);
    std::weak_ptr<const decltype(source.order_sharps)> weak=prior;
    prior.reset();
    assert(!weak.expired());
    auto& value=packet.storage->values[0];
    value.flattened_ud_buf[0]=900;
    auto& result=value.order_sharps;
    assert(result.GetBuffer(value,value.buffers[0]).Address()==789);
    assert(result.GetSampler(value,value.samplers[0]).Address()==789);
    auto img=result.GetImage(value,value.images[0],[](auto){return true;});
    assert(img.Address()==789 && result.Hash(value,value.images[0],img).has_value());
    assert(!result.GetImage(value,value.images[0],[](auto){return false;}).Address());
    value.images[0].array_size=1;
    assert(result.GetImage(value,value.images[0],[](auto){return true;}).Address()==900);
    value.images[0].array_size=0;
    packet.Capture(std::span{&p,1},false);
    assert(weak.expired());
    auto second_lease=packet.storage;
    packet.Invalidate();
    assert(!packet.storage&&!packet.pointers[0]);
    assert(second_lease->pointers[0]->flattened_ud_buf[0]==789);
    assert(old.flattened_ud_buf[0]==123);
    // All four retail workers must run simultaneously; one serialized worker
    // cannot satisfy this barrier. Jobs still use immutable packet leases.
    {
        std::mutex gate;
        std::condition_variable cv;
        unsigned entered=0;
        bool release=false;
        BachataPreparedSharps::Worker pool(4,[](unsigned i){assert(i<4);});
        const auto deadline=std::chrono::steady_clock::now()+std::chrono::seconds(5);
        for(unsigned i=0;i<4;++i) {
            while(!pool.TrySubmit([&]{
                std::unique_lock lock(gate);
#ifdef __linux__
                assert(sched_getscheduler(0)==SCHED_IDLE || getpriority(PRIO_PROCESS,0)==19);
#endif
                ++entered;cv.notify_all();
                cv.wait(lock,[&]{return release;});
            })) {
                assert(std::chrono::steady_clock::now()<deadline);
                std::this_thread::yield();
            }
        }
        {
            std::unique_lock lock(gate);
            assert(cv.wait_until(lock,deadline,[&]{return entered==4;}));
            release=true;
        }
        cv.notify_all();
    }
    Info copy=source;copy.order_sharps.Prepare(copy);
    Info replacement=copy;assert(!replacement.order_sharps.ready.load());
}
'''
with tempfile.TemporaryDirectory() as d:
    d=Path(d);(d/'test.cpp').write_text(code)
    subprocess.run(['c++','-std=c++23','-pthread','-Wall','-Wextra','-Werror','-I',str(src),str(d/'test.cpp'),'-o',str(d/'test')],check=True)
    subprocess.run([str(d/'test')],check=True)
print('ORDER_PREPARED_SHARPS_CONTRACT_OK')
