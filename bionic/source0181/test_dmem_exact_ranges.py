"""Exercise the actual helper copied into generated native source."""
from pathlib import Path
import argparse,subprocess,tempfile
ap=argparse.ArgumentParser()
ap.add_argument("--source",type=Path,required=True)
args=ap.parse_args()
root=args.source/"src"
p=root/"core/memory.cpp"
s=p.read_text()
a=s.index("s32 MemoryManager::Free(")
b=s.index("s32 MemoryManager::PoolCommit(",a)
body=s[a:b]
assert body.count("BachataDmem::Intersect(")==2
assert "phys_handle->second.base < request_end" in body
assert "remaining_size -= size_in_dma" not in body
assert "std::min<u64>(phys_mapping.size - phys_offset, size)" not in body
assert s.count("BachataDmem::EntirelyUnmapped(vma_map,virtual_addr,size)")==2
assert s.count("rasterizer->HasMappedOverlap(virtual_addr,size)")==2
r=(root/"video_core/renderer_vulkan/vk_rasterizer.cpp").read_text()
assert "boost::icl::intersects(mapped_ranges,range)" in r
source=r'''
#include "core/bachata_dmem_ranges.h"
#include <cassert>
#include <map>
#include <vector>
using namespace BachataDmem;
struct Area { U64 base,size; bool mapped; bool IsMapped() const {return mapped;} };
int main(){
    auto r=Intersect(0x10000,0x30000,0x20000,0x30000);
    assert(r.begin==0x20000&&r.end==0x30000);
    assert(Intersect(0,0x10000,0x10000,0x10000).end==0);
    assert(Intersect(0,~U64{0},~U64{0}-3,8).end==0);
    for(U64 a=0;a<32;++a)for(U64 b=a;b<=32;++b)
    for(U64 c=0;c<32;++c)for(U64 n=0;n<=32;++n){
        auto x=Intersect(a,b,c,n);
        for(U64 pos=0;pos<64;++pos)
            assert((x.begin<=pos&&pos<x.end)==(a<=pos&&pos<b&&c<=pos&&pos<c+n));
    }
    std::map<U64,Area> m{{0,{0,16,false}},{16,{16,16,false}},{32,{32,16,true}},{64,{64,16,false}}};
    assert(EntirelyUnmapped(m,0,32));
    assert(EntirelyUnmapped(m,4,28));
    assert(!EntirelyUnmapped(m,4,29));
    assert(!EntirelyUnmapped(m,32,1));
    assert(!EntirelyUnmapped(m,48,16));
    assert(!EntirelyUnmapped(m,64,17));
    assert(!EntirelyUnmapped(m,0,0));
    assert(!EntirelyUnmapped(m,~U64{0}-1,8));
}
'''
with tempfile.TemporaryDirectory() as tmp:
    src=Path(tmp)/"test.cpp";out=Path(tmp)/"test"
    src.write_text(source)
    subprocess.run(["c++","-std=c++20","-O2","-I",str(root),str(src),"-o",str(out)],check=True)
    subprocess.run([str(out)],check=True)
app=(root/"core/libraries/app_content/app_content.cpp").read_text()
if "BACHATA_ISS_APPCONTENT_BOOT" in app:
    assert "*bootParam=OrbisAppContentBootParam{};" in app
    assert "BACHATA_ISS_APPCONTENT_ABSENT returning NOT_FOUND" in app
    assert "BACHATA_MAIN_DMEM_PARITY" in s
    assert "old_direct_size>=donor_dmem" in s and "extra_dmem==0" in s
    engine=(root/"core/fex/fex_guest_engine.cpp").read_text()
    assert 'FEXCore::Config::Set(FEXCore::Config::CONFIG_DYNAMICL1CACHE, "0")' in engine
    assert 'std::getenv("FEX_DYNAMICL1CACHE")==nullptr' in engine
print("BACHATA_DMEM_EXACT_RANGE_PASS")

from test_retail_residency import check as check_retail_residency
check_retail_residency(root)

# Replay CUSA00093 using the generated non-fixed branch and SearchFree.
start=s.index("    } else if (False(flags & MemoryMapFlags::Fixed)) {\n        // Find a free virtual addr to map")
block=s[start+11:s.index("    // Perform early GPU unmap", start)]
search=s[s.index("VAddr MemoryManager::SearchFree("):].split("\n}",1)[0]+"\n}"
header=(root/"core/memory.h").read_text()
contains=header[header.index("    bool Contains(VAddr addr, u64 size) const {"):].split("\n    }",1)[0]+"\n    }"
fixture=r'''
#include "common/bachata_title_ids.h"
#include <map>
#include <cassert>
#include <cstring>
#include <sys/mman.h>
#include <unistd.h>
#define ENABLE_BACHATA_RUNTIME
#define LOG_INFO(...)
#define LOG_ERROR(...)
#define ORBIS_KERNEL_ERROR_ENOMEM (~0ULL)
using u64=unsigned long long; using VAddr=u64; using u32=unsigned;
constexpr u64 operator""_KB(u64 x){return x*1024;}
constexpr VAddr DEFAULT_MAPPING_BASE=0x1000000000;
namespace Common {
u64 AlignUp(u64 a,u64 n){return (a+n-1)/n*n;}
struct ElfInfo {
    static ElfInfo& Instance(){static ElfInfo info; return info;}
    std::string_view serial="CUSA00093";
    auto GameSerial(){return serial;}
};
}
enum class VMAType {Direct, Flexible};
namespace MemoryMapFlags {constexpr unsigned Fixed=16;}
bool False(unsigned v){return !v;}
struct Area {
    VAddr base,size;
    bool free;
    bool IsFree() const{return free;}
    @CONTAINS@
};
struct MemoryManager {
    struct {
        VAddr SystemManagedVirtualBase(){return 0x800000000;}
        VAddr UserVirtualBase(){return DEFAULT_MAPPING_BASE;}
        VAddr UserVirtualSize(){return end-UserVirtualBase();}
        VAddr end=0x5400000000;
    } impl;
    std::map<VAddr,Area> vma_map;
    auto FindVMA(VAddr a){return std::prev(vma_map.upper_bound(a));}
    VAddr SearchFree(VAddr,u64,u32);
    VAddr pick(VAddr virtual_addr,u64 size,u32 alignment=0x200000,
               unsigned flags=0,VMAType type=VMAType::Direct){
        @BLOCK@
        return virtual_addr;
    }
    VAddr heap(VAddr hint,u64 size,VMAType type=VMAType::Direct){
        auto a=pick(hint,size,0x200000,0,type);
        assert(a!=~0ULL && a%0x200000==0);
        auto it=FindVMA(a);
        auto old=it->second;
        assert(old.free && old.Contains(a,size));
        it->second.size=a-old.base;
        vma_map[a]={a,size,false};
        if(a+size<old.base+old.size)
            vma_map[a+size]={a+size,old.base+old.size-a-size,true};
        return a;
    }
};
@SEARCH@
int main(){
    MemoryManager m;
    constexpr u64 low=0x800000000, high=0x5400000000, bad=0xa000000000,
                  len=0xb000000, zero=0x1557c0, phys=0x106e00000;
    m.vma_map[low]={low,high-low,true};
    assert(m.heap(0x5000000000,0xe5a00000)==0x5000000000);
    assert(m.heap(0x2000000000,0x21200000)==0x2000000000);
    assert(m.heap(0xf000000000,0x15200000,VMAType::Flexible)==0x3000000000);
    assert(m.SearchFree(bad,len,0x200000)==~0ULL);
    assert(m.pick(bad,len,0x200000,16)==bad);
    auto& game=Common::ElfInfo::Instance().serial;
    for(auto other:{"CUSA00552","CUSA18723","CUSA02299"}){
        game=other;
        assert(m.pick(bad,len)==~0ULL);
    }
    game="CUSA00093";
    auto a=m.heap(bad,len);
    assert(a==0x5100000000);
    assert(m.heap(0x4000000000,len)==0x4000000000);
    assert(m.heap(0x3000000000,0x31e0000)==0x3015200000);
    assert(m.pick(high-1,len)==a+len);
    assert(m.pick(~0ULL,len)==a+len);
    assert(m.pick(bad,high)==~0ULL);
    assert(m.pick(0x1000000000,0x600000,0x200000,16)==0x1000000000);
    MemoryManager small;
    small.impl.end=0x4000000000;
    small.vma_map[low]={low,small.impl.end-low,true};
    assert(small.pick(bad,len)==0x2000000000);
    small.vma_map[low].free=false;
    assert(small.pick(bad,len)==~0ULL);
    int fd=memfd_create("driveclub",MFD_CLOEXEC);
    assert(fd>=0 && ftruncate(fd,phys+len)==0);
    auto* p=(unsigned char*)mmap((void*)a,len,PROT_READ|PROT_WRITE,
                                 MAP_SHARED|MAP_FIXED_NOREPLACE,fd,phys);
    assert(p==(void*)a);
    auto* alias=(unsigned char*)mmap(nullptr,len,PROT_READ|PROT_WRITE,MAP_SHARED,fd,phys);
    assert(alias!=MAP_FAILED);
    memset(alias,0xaa,zero+1);
    memset(p,0,zero);
    for(u64 i=0;i<zero;i++)assert(alias[i]==0);
    assert(alias[zero]==0xaa);
    p[len-1]=37;
    assert(alias[len-1]==37);
    munmap(p,len);munmap(alias,len);close(fd);
}
'''
with tempfile.TemporaryDirectory() as tmp:
    src=Path(tmp)/"heap.cpp";out=Path(tmp)/"heap"
    src.write_text(fixture.replace("@BLOCK@",block).replace("@SEARCH@",search)
                   .replace("@CONTAINS@",contains))
    subprocess.run(["c++","-std=c++20","-O2","-I",str(root),str(src),"-o",str(out)],check=True)
    subprocess.run([str(out)],check=True)
print("BACHATA_DRIVECLUB_MAGIC_MEMORY_PASS")
