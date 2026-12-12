"""Run the production StoreDriveWords against independent CPU/GPU views."""
from pathlib import Path
import subprocess
import tempfile

from test_pending_poll import function


def check(src: Path):
    cache = (src / "video_core/buffer_cache/buffer_cache.cpp").read_text()
    impl = function(cache, "bool BufferCache::StoreDriveWords(")
    cp = (src / "video_core/amdgpu/liverpool.cpp").read_text()
    for queue in ("ProcessCompute", "ProcessGraphics"):
        code = function(cp, "Liverpool::Task Liverpool::" + queue + "(")
        write = code.split("case PM4ItOpcode::WriteData: {", 1)[1]
        assert write.index("OnFence()") < write.index("StoreDriveWords(") < write.index("std::memcpy(")
    vk = src / "video_core/renderer_vulkan"
    update = function((vk / "vk_runtime.cpp").read_text(), "void Runtime::InlineDriveWords(")
    assert update.index("EndRendering(") < update.index("IsBufferAccessed(") < update.index("FlushBarriers()") < update.index("updateBuffer(") < update.index("AccessBuffer(")
    store = function((vk / "vk_rasterizer.cpp").read_text(), "bool Rasterizer::StoreDriveWords(")
    assert store.index("Driveclub()") < store.index("IsMapped(") < store.index("buffer_cache.StoreDriveWords(")
    with tempfile.TemporaryDirectory() as folder:
        cpp = Path(folder) / "store.cpp"
        cpp.write_text(MOCK.replace("@STORE@", impl))
        subprocess.run(["c++","-std=c++20","-O2","-Wall","-Wextra","-Werror",str(cpp),
                        "-o",str(cpp.with_suffix(""))],check=True)
        subprocess.run([str(cpp.with_suffix(""))],check=True)
    print("BACHATA_DRIVE_WRITE_DATA_PASS")


MOCK = r"""
#include <array>
#include <cassert>
#include <cstdint>
#include <cstring>
using VAddr=std::uint64_t;using u32=std::uint32_t;
struct Backing { VAddr start,end; };
struct Arena {VAddr cpu_addr=4096,size_bytes=4096;};
struct Mock {
    std::array<u32,1024> cpu{},gpu{};
    bool dirty=true,resident=true,deferred=false,remap=false;
    unsigned gen=2,updates=0;
    bool IsRegionGpuModified(VAddr,u32){return dirty;}
    bool Intersects(VAddr a,u32 n){return a<4120 && a+n>4112;}
    unsigned MappingGeneration(){return gen;}
    bool TryWriteBackingAtGeneration(VAddr a,const u32* p,u32 n,unsigned g){
        if(g!=gen)return false;
        std::memcpy(cpu.data()+(a-4096)/4,p,n);
        return true;
    }
    template<class F>void ForEachInRange(VAddr a,VAddr b,F fn){if(resident)fn(Backing{a,b});}
    bool ResolveImageReadbacks(VAddr,u32,bool){return deferred;}
    void NoteMetaShaderWrite(VAddr,u32){}
    void InvalidateMemory(VAddr,u32){if(remap)gen+=2;}
    void InlineDriveWords(const Arena*,VAddr offset,const u32* p,u32 n){
        assert(!std::memcmp(cpu.data()+offset/4,p,n));
        std::memcpy(gpu.data()+offset/4,p,n);++updates;
    }
};
struct BufferCache:Mock {
    Mock *memory=this,*memory_tracker=this;
    Mock &gpu_modified_ranges=*this,&texture_cache=*this,&resident_ranges=*this,&runtime=*this;
    unsigned block_shift=12,blocks_per_arena_page_shift=0;
    Arena arena;
    Arena* address_space[2]={nullptr,&arena};
    bool StoreDriveWords(VAddr,const u32*,u32);
};
@STORE@
int main(){
    BufferCache cache;
    cache.cpu.fill(42);cache.gpu.fill(42);
    cache.gpu[4]=88;cache.gpu[5]=99;
    std::array<u32,1024> words{};
    for(u32 i=0;i<1024;++i)words[i]=1000+i;
    for(u32 start=0;start<1024;++start)for(u32 len:{1u,2u,4u,16u,64u}){
        bool ok=start+len<=1024 && (start+len<=4 || start>=6);
        auto cpu=cache.cpu,gpu=cache.gpu;
        if(ok)for(u32 i=0;i<len;++i)cpu[start+i]=gpu[start+i]=words[i];
        assert(cache.StoreDriveWords(4096+4*start,words.data(),4*len)==ok);
        assert(cpu==cache.cpu && gpu==cache.gpu);
    }
    const auto count=cache.updates;
    auto fail=[&](VAddr a=4096,u32 n=4){
        auto cpu=cache.cpu,gpu=cache.gpu;
        assert(!cache.StoreDriveWords(a,words.data()+1,n));
        assert(cache.updates==count && cpu==cache.cpu && gpu==cache.gpu);
    };
    fail(4097);fail(4096,0);fail(4096,3);fail(UINT64_MAX-3);fail(4096,65540);
    cache.gen=3;fail();cache.gen=4;cache.remap=true;fail();cache.remap=false;
    cache.resident=false;fail();cache.resident=true;cache.deferred=true;fail();cache.deferred=false;
    cache.dirty=false;fail();cache.dirty=true;cache.address_space[1]=nullptr;fail();
}
"""
