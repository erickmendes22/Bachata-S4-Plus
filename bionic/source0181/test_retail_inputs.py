"""Compile the generated worker and consumer checks against controlled Vulkan and shader types."""
from pathlib import Path
import subprocess
import tempfile
from test_pending_poll import function


def verify_inputs(src):
    vk=src/'video_core/renderer_vulkan'
    header=(vk/'retail_inputs.h').read_text()
    impl=header[header.index('namespace Vulkan {'):]
    rp=(vk/'vk_rasterizer.cpp').read_text()
    pairs=function(rp,'static bool KnownSurfacePair(')
    lookup=function((vk/'liverpool_to_vk.cpp').read_text(),'vk::Format TrySurfaceFormat(')
    assert 'prepared->range_index[host_buffers.size()]' in rp
    cp=(src/'video_core/amdgpu/liverpool.cpp').read_text()
    assert cp.index('op.inputs=ordered') < cp.index('if(op.inputs) Vulkan::RetailInputs::Attach(')
    assert '!op.inputs && ordered ?' in cp
    test=TEST.replace('@IMPL@',impl).replace('@PAIRS@',pairs).replace('@LOOKUP@',lookup)
    with tempfile.TemporaryDirectory() as tmp:
        binary=Path(tmp)/'inputs'
        subprocess.run(['c++','-std=c++23','-Wall','-Wextra','-Werror','-x','c++','-',
                        '-o',str(binary)],input=test,text=True,check=True)
        subprocess.run([str(binary)],check=True)
    print("RETAIL_INPUTS_PASS")


TEST=r"""
#include <algorithm>
#include <array>
#include <cassert>
#include <cstring>
#include <cstdint>
#include <memory>
#include <span>
#include <vector>
using u32=uint32_t;using u64=uint64_t;
namespace vk {
enum class Format{eUndefined,normal};
enum class VertexInputRate{eVertex,eInstance};
struct VertexInputAttributeDescription2EXT {u32 location,binding;Format format;u32 offset;};
struct VertexInputBindingDescription2EXT {u32 binding,stride;VertexInputRate inputRate;u32 divisor;};
}
namespace AmdGpu {
enum class DataFormat:u32 {FormatInvalid,good,bad};
enum class NumberFormat:u32 {Unorm,Bad};
struct Buffer {
    u64 base_address,size;
    DataFormat fmt=DataFormat::good;
    u64 GetSize()const{return size;}
    u32 GetStride()const{return 16;}
    DataFormat GetDataFmt()const{return fmt;}
    NumberFormat GetNumberFmt()const{return NumberFormat::Unorm;}
};
}
namespace magic_enum {bool enum_contains(auto v){return u32(v)<2;}}
namespace Shader {
enum class SwStage{Fragment,Vertex};
struct Info {struct Resources {
    std::shared_ptr<const Resources> owner;
    void Adopt(std::shared_ptr<const Resources> p){owner=p;}
} order_sharps;};
namespace Gcn {
struct VertexAttribute {
    enum InstanceIdType {None,OverStepRate0,OverStepRate1,Plain} rate;
    auto GetStepRate()const{return rate;}
};
struct FetchShaderData {std::vector<VertexAttribute> attributes;};
}
}
namespace Vulkan {
constexpr u32 MaxVertexBufferCount=32;
namespace LiverpoolToVK {
using namespace AmdGpu;
struct Pair {DataFormat data_format;NumberFormat number_format;};
auto SurfaceFormats(){
    return std::array<Pair,3>{{{DataFormat::FormatInvalid,NumberFormat::Unorm},
        {DataFormat::good,NumberFormat::Unorm},{DataFormat::bad,NumberFormat::Unorm}}};
}
std::array<vk::Format,1024> surface_format_table{};
size_t GetSurfaceFormatTableIndex(DataFormat d,NumberFormat n){
    assert(u32(d)<64&&u32(n)<16);return u32(d)*16+u32(n);
}
@LOOKUP@
}
@PAIRS@
}
@IMPL@
int main(){
    using namespace Vulkan;
    using namespace AmdGpu;
    namespace L=LiverpoolToVK;
    L::surface_format_table[16]=vk::Format::normal;
    for(u32 i=0;i<=65;++i)for(u32 j=0;j<=17;++j){
        const auto d=DataFormat(i);const auto n=NumberFormat(j);
        const bool expected=magic_enum::enum_contains(d)&&magic_enum::enum_contains(n)&&
            std::ranges::any_of(L::SurfaceFormats(),[&](auto f){return f.data_format==d&&f.number_format==n;});
        assert(KnownSurfacePair(d,n)==expected);
        assert((L::TrySurfaceFormat(d,n)==vk::Format::normal)==(i==1&&j==0));
    }
    using A=Shader::Gcn::VertexAttribute;
    Shader::Gcn::FetchShaderData f{{{A::OverStepRate0},{A::None},{A::Plain},{A::OverStepRate1},{A::None}}};
    std::vector<Buffer> b{{90,10},{10,25},{0,12},{35,10},{20,8}};
    auto owner=std::make_shared<RetailInputs>();
    auto& p=*owner;
    assert(p.Build(f,b,7,11)&&p.Matches(b,7,11));
    assert(!p.Matches(b,7,10));
    assert(p.bindings[0].divisor==7&&p.bindings[3].divisor==11&&p.bindings[2].divisor==1);
    assert(p.ranges.size()==2&&p.ranges[0].base==10&&p.ranges[0].end==45);
    assert((p.range_index==std::vector<u32>{1,0,UINT32_MAX,0,0}));
    b[1].size++;assert(!p.Matches(b,7,11));
    b[1].fmt=DataFormat::bad;assert(!p.Build(f,b,7,11));
    b[1]={UINT64_MAX-1,3};assert(!p.Build(f,b,7,11));
    b.pop_back();assert(!p.Build(f,b,7,11));
    struct Store{Shader::Info values[2];} storage{};
    struct Snapshot{bool pointers[2];Store* storage;} snap{{true,true},&storage};
    RetailInputs::Attach(owner,snap);
    assert(storage.values[0].order_sharps.owner.get()==&owner->ps);
    assert(storage.values[1].order_sharps.owner.get()==&owner->vs);
}
"""
