"""Linux, 4 KiB pages. Supply --source, --port, --log and --draws.
Reuse the Port's mmap, fault handler and workload. Adapt the watcher ABI.
The log provides aggregates, not the ordering or timing of guest accesses.
"""
import argparse
import json
from pathlib import Path
import re
import subprocess
import tempfile


def adapt(source):
    a = source.index('static_assert(std::is_same_v<VideoCore::LockType')
    b = source.index('static_assert(std::atomic',a)
    source = source[:a]+'constexpr const char* TrackerLockName="bachata";\n'+source[b:]
    a = source.index('struct PageManager::Impl')
    b = source.index('        const auto address = base + first * Page;',a)
    source = source[:a]+'''void PageManager::UpdatePageWatchersForRegion(VAddr base,const Bounds& bounds,
        const RegionBits& mask,const RegionBits&,PageOp w,PageOp r){
    if (r!=PageOp::None || !active_worker) _exit(203);
    if (w==PageOp::None) return;
    bool track=w==PageOp::Track;
    const auto begin = reinterpret_cast<VAddr>(active_worker->source);
    u64 end=bounds.end_word*PAGES_PER_WORD+bounds.end_page+1;
    for(u64 i=bounds.start_word*PAGES_PER_WORD+bounds.start_page;i<end;){
        if(!mask.GetPage(i)){++i;continue;}
        auto first=i;
        while(i<end&&mask.GetPage(i))++i;
        auto last=i;
'''+source[b:]
    source = source.replace('TRACKER_BYTES_PER_PAGE','BYTES_PER_PAGE')
    source = source.replace('VideoCore::TRACKER_HIGHER_PAGE_SIZE','(1ULL<<20)')
    source = source.replace('MemoryTracker>(pages)','MemoryTracker>(pages,"CUSA18723")')
    source = source.replace('}, Window);','});')
    return source.replace('worker->tracker->InvalidateRegion(address, 8, [] { _exit(202); }, worker->fault_window);',
        '''if(!worker->tracker->TryGuestWriteWindow(address,8,worker->fault_window)){
        worker->tracker->InvalidateRegion(address,8,[]{_exit(202);});
        worker->tracker->MarkWriteWindow<false>(address&~u64(worker->fault_window-1),worker->fault_window);
    }''')


def compare(args,tmp):
    src = args.port/'tests/test_tracker_contention.cpp'
    (tmp/'core').mkdir()
    (tmp/'video_core').mkdir()
    (tmp/'core/emulator_settings.h').write_text('''#pragma once
enum GpuReadbacksMode : int {Disabled,Relaxed,Precise};
inline struct {unsigned GetReadbacksMode()const{return Relaxed;}} EmulatorSettings;
''')
    (tmp/'video_core/page_manager.h').write_text('''#pragma once
#include <atomic>
#include <memory>
#include <functional>
#include <algorithm>
#include <cassert>
#include <cstring>
#include "video_core/buffer_cache/region_definitions.h"
namespace Vulkan {class Rasterizer;}
namespace BbStats {
inline std::atomic<u64> fault_buffer_lock_calls{},fault_buffer_lock_waits{},t_fault_buffer_lock_wait{};
bool TrackerLockStatsEnabled(){return false;}
bool Enabled(){return false;}
}
namespace VideoCore {
enum class PageOp : s8 {None=0,Track=1,Untrack=-1};
class PageManager {
public:
    PageManager(Vulkan::Rasterizer*){}
    void UpdatePageWatchersForRegion(VAddr,const Bounds&,const RegionBits&,const RegionBits&,PageOp,PageOp);
};
}
''')
    (tmp/'candidate.cpp').write_text(adapt(src.read_text()))
    cc=['c++','-std=c++23','-O2','-pthread'] + ['-I'+str(p) for p in args.include]
    subprocess.run(cc+['-I',str(args.port/'gpu/shim'),'-I',str(args.port/'gpu/shadps4'),
                       str(src),'-o',str(tmp/'port')],check=True)
    subprocess.run(cc+['-DTRACKER_BASELINE_NO_OBSERVER','-I',str(tmp),'-I',str(args.source/'src'),
                       str(tmp/'candidate.cpp'),'-o',str(tmp/'candidate')],check=True)
    rows=args.log.read_text(errors='replace').split('Frame stats: ')[1:]
    row=min((r for r in rows if 'MB uploads' in r and 'Elden costs' in r),
            key=lambda r: abs(float(re.search(r'([\d.]+) draws/frame',r)[1])-args.draws))
    fps=float(re.match(r'([\d.]+) FPS',row)[1])
    faults=float(re.search(r'([\d.]+) write faults/s',row)[1])/fps
    protect=float(re.search(r'protect [\d.]+ \(([\d.]+) calls',row)[1])
    upload=sum(map(float,re.findall(r'([\d.]+) MB uploads',row)))*1e6/fps/1024
    fields=('faults','protect_calls','unprotect_calls','protected_pages','unprotected_pages',
            'uploaded_bytes','checksum')
    for placement in ('shared','spread','paired'):
        for workers in ('1','3','5'):
            options=['--pipeline-benchmark','60',str(faults),str(protect),str(upload),workers,placement,'4']
            a,b=[json.loads(subprocess.check_output([str(tmp/name)]+options,timeout=60).splitlines()[-1])
                 for name in ('port','candidate')]
            for field in fields:
                assert a[field]==b[field],(field,a[field],b[field])
            print(placement,workers,{k:a[k] for k in fields})


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for flag in ('--source','--port','--log'):
        p.add_argument(flag,type=Path,required=True)
    p.add_argument('--draws',type=int,required=True)
    p.add_argument('--include',type=Path,action='append',default=[])
    with tempfile.TemporaryDirectory() as temp:
        compare(p.parse_args(),Path(temp))
