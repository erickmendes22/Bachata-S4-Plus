"""Use the emitted GC, pressure trim and real Linux shared backing, without a GPU."""
from pathlib import Path
from test_pending_poll import function
import tempfile,subprocess

def check(src):
    gc=function((src/'video_core/texture_cache/texture_cache.cpp').read_text(),
                'void TextureCache::GarbageCollectImages()')
    trim=function((src/'video_core/renderer_vulkan/vk_staging_buffer_pool.cpp').read_text(),
                  'u64 StagingBufferPool::TrimForTexturePressure(')
    code=r"""
#include <algorithm>
#include <cassert>
#include <cstdio>
#include <cstring>
#include <mutex>
#include <string_view>
#include <vector>
#include <sys/stat.h>
#include "common/lru_cache.h"
#include "common/bachata_title_ids.h"
#include "core/retail_release.h"
#include "video_core/texture_cache/retail_gc.h"
using namespace std::chrono;
namespace Common {struct ElfInfo{
 static ElfInfo& Instance(){static ElfInfo info;return info;}
 std::string_view serial;
 auto GameSerial() const{return serial;}
};}
namespace BachataCompat {bool Sotc608(){return false;}}
namespace AmdGpu {bool BachataOrderNoMsaa(){return false;}}
struct Buffer {
 u64 tick;
 auto LastTick()const{return tick;}
 u64 SizeBytes()const{return 16*RetailGc::MiB;}
};
struct StagingBufferPool {
 struct Block {Buffer* buffer;u64 last_used_frame;};
 struct LargeBuffer {Buffer* buffer;u64 tick,last_used_frame;bool held;};
 struct Ring {std::vector<Block> blocks;size_t current{};};
 Ring rings[3];std::vector<LargeBuffer> large_caches[3];
 u64 frame=800;size_t keep_blocks=4;
 struct {bool IsFree(u64 t){return t<=4;}}scheduler;
 u64 TrimForTexturePressure(u64,u64=120);
};
@TRIM@
using ImageId=unsigned;
struct Image {
 bool gpu{};bool SafeToDownload(){return gpu;}
 struct {bool tiled{};bool IsTiled(){return tiled;}}info;
 size_t lru_id{};
};
struct TextureCache {
 RetailGc::State retail_gc;
 struct {
    u64 used=9000;
    u64 GetDeviceMemoryUsage(){return used;}
    u64 GetDeviceMemoryBudgetNow(){return 10000;}
    bool CanReportMemoryUsage(){return true;}
    struct Telemetry{u64 device_usage;bool measured;u64 live_budget;};
    Telemetry GetGpuMemoryTelemetry(){return {used,true,10000};}
 }instance;
 struct {StagingBufferPool pool;auto& GetStagingPool(){return pool;}}runtime;
 u64 total_used_memory=0, trigger_gc_memory=0,pressure_gc_memory=0,critical_gc_memory=0,gc_tick=1000;
 std::mutex mutex;
 Common::LeastRecentlyUsedCache<ImageId,u64> lru_cache;
 Image slot_images[400]{};
 unsigned freed{},writes{},syncs{};
 void SynchronizeAliasDownload(ImageId){++syncs;}
 void DownloadImageMemory(ImageId id,bool sync){assert(sync);slot_images[id].gpu=false;++writes;}
 void FreeImage(ImageId id){assert(!slot_images[id].gpu);++freed;lru_cache.Free(slot_images[id].lru_id);}
 void Add(unsigned id,u64 tick,bool gpu,bool tiled){
   slot_images[id]={gpu,{tiled},lru_cache.Insert(id,tick)};
 }
 void GarbageCollectImages();
 TextureCache() {
    retail_gc.next_sample=steady_clock::time_point::max();
    retail_gc.current=10000;
    retail_gc.history.fill(890);
    retail_gc.second=duration_cast<seconds>(steady_clock::now().time_since_epoch()).count();
 }
};
@GC@
int main(){
 using RetailGc::MiB;
 const size_t page=sysconf(_SC_PAGESIZE),len=1024*page;
 const int fd=memfd_create("BackingDmem-test",0);assert(fd>=0 && ftruncate(fd,len)==0);
 auto view=[&]{return static_cast<unsigned char*>(mmap(nullptr,len,PROT_READ|PROT_WRITE,MAP_SHARED,fd,0));};
 auto a=view(),b=view();assert(a!=MAP_FAILED && b!=MAP_FAILED);
 std::memset(a,0xab,len);
 struct stat before{},after{};assert(!fstat(fd,&before));
 assert(BachataDmem::ReleaseBytes(a+page,len-page*2));
 assert(!fstat(fd,&after) && after.st_blocks<before.st_blocks);
 for(size_t i=0;i<len;i++) assert(b[i]==((i<page||i>=len-page)?0xab:0));
 assert(!BachataDmem::ReleaseBytes(a+13,55));
 assert(b[12]==0xab && !b[13] && !b[67] && b[68]==0xab);
 munmap(a,len);munmap(b,len);close(fd);
 std::printf("backing blocks %lld -> %lld\n",(long long)before.st_blocks,(long long)after.st_blocks);
 RetailGc::State state;
 state.SampleRam({8192*MiB,0,0,-1,true},0);assert(state.current==4096*MiB);
 state.SampleRam({500*MiB,0,0,-1,true},0);assert(state.current==3584*MiB && state.tight);
 state.SampleRam({3000*MiB,100,45,0,true},0);assert(state.current==3328*MiB);
 state.SampleRam({3000*MiB,0,0,18,true},0);assert(state.current==2816*MiB);
 for(int i=0;i<5;i++)state.SampleRam({3000*MiB,0,0,0,true},0);
 assert(state.current==2944*MiB);
 for(auto title:{"CUSA02299","CUSA18723","CUSA00093"}) {
   Common::ElfInfo::Instance().serial=title;
   TextureCache c;
   for(unsigned i=0;i<48;++i)c.Add(i,10,true,true);
   for(unsigned i=48;i<80;++i)c.Add(i,20,true,false);
   c.GarbageCollectImages();assert(c.freed==20 && c.writes==20);
   TextureCache limit;
   for(unsigned i=0;i<300;++i)limit.Add(i,10,true,true);
   limit.GarbageCollectImages();assert(limit.syncs==256 && !limit.freed);
   TextureCache critical;critical.instance.used=9800;
   critical.Add(1,946,false,false);critical.Add(2,979,false,false);
   critical.GarbageCollectImages();assert(critical.freed==!BachataCompat::IsDriveclub(title));
   TextureCache normal;normal.instance.used=7500;
   normal.Add(1,945,false,false);normal.GarbageCollectImages();
   assert(normal.freed==BachataCompat::IsDriveclub(title));
   TextureCache recent; recent.Add(1,913,false,false);recent.GarbageCollectImages();
   assert(recent.freed==!BachataCompat::IsSpiderMan(title));
 }
 StagingBufferPool p;Buffer busy{5},ready{4};
 auto& ring=p.rings[0];
 for(int i=0;i<7;i++)ring.blocks.push_back({i==5?&busy:&ready,0});
 ring.current=6;
 p.large_caches[0]={{&ready,4,0,true},{&busy,5,0,false},{&ready,4,0,false},{&ready,4,799,false}};
 assert(p.TrimForTexturePressure(31*MiB)==32*MiB && ring.blocks.size()==5 && ring.current==0);
 assert(p.TrimForTexturePressure(UINT64_MAX)==32*MiB && ring.blocks.size()==4 &&
        p.large_caches[0].size()==3 && ring.blocks.back().buffer==&busy);
 puts("RETAIL_RESIDENCY_PASS");
}
"""
    with tempfile.TemporaryDirectory() as d:
        exe=Path(d)/'gc'
        subprocess.run(['c++','-std=c++23','-O1','-Wall','-Wextra','-Werror','-I',str(src),'-x','c++','-','-o',str(exe)],input=code.replace('@GC@',gc).replace('@TRIM@',trim),text=True,check=True)
        subprocess.run([str(exe)],check=True)
