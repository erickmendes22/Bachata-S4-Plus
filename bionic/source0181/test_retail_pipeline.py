"""Run the actual prepared PSO lookup with controlled shader, SRT and mapping changes."""
from pathlib import Path
import subprocess
import tempfile
from test_pending_poll import function


def verify_pipeline(source):
    entry = function(source, "const GraphicsPipeline* PipelineCache::GetGraphicsPipeline(")
    assert entry.index("TryRetailPipeline()") < entry.index("RefreshGraphicsKey()")
    for name in ("bool PipelineCache::BuildRetailKey(", "bool PipelineCache::RefreshGraphicsKey("):
        assert "BuildGraphicsKey(" in function(source, name)
    assert "DescribeStage(" in function(source, "bool PipelineCache::BuildRetailKey(")
    assert "DescribeStage(" in function(source, "const Shader::RuntimeInfo& PipelineCache::BuildRuntimeInfo(")
    variants = VARIANTS.replace("@REMEMBER@", function(source, "void PipelineCache::RememberRetailStage("))
    code = TEST.replace("@LOOKUP@", function(source, "const GraphicsPipeline* PipelineCache::TryRetailPipeline("))
    with tempfile.TemporaryDirectory() as tmp:
        exe = Path(tmp) / "prepared"
        subprocess.run(["c++", "-std=c++23", "-Wall", "-Wextra", "-Werror", "-x", "c++",
                        "-", "-o", str(exe)], input=variants, text=True, check=True)
        subprocess.run([str(exe)], check=True)
        subprocess.run(["c++", "-std=c++23", "-Wall", "-Wextra", "-Werror", "-x", "c++",
                        "-", "-o", str(exe)], input=code, text=True, check=True)
        subprocess.run([str(exe)], check=True)


TEST = r"""
#include <array>
#include <cassert>
#include <functional>
#include <map>
#include <memory>
using u32=unsigned;
using VAddr=unsigned long;
enum class SwStage {Fragment,Vertex};
using HwStage=SwStage;
namespace Core::Memory {
struct State { unsigned gen=2; unsigned MappingGeneration(){return gen;} };
State* Instance(){static State s; return &s;}
}
namespace AmdGpu {
struct ShaderStageEnable {
    enum class VgtStages {Vs,Gs} raw=VgtStages::Vs;
    bool enabled=true;
    bool IsStageEnabled(unsigned)const{return enabled;}
};
struct Pgm {
    unsigned hash{},user_data{};
    VAddr base{};
    VAddr Base()const{return base;}
    template<class T>T Address()const{return base;}
};
auto GetParams(Pgm p){return p;}
struct Regs {
    ShaderStageEnable stage_enable;
    Pgm pgm[2]{{0,17,100},{1,19,200}};
    const Pgm* ProgramForStage(unsigned i)const{return pgm+i;}
    const auto& DrawRegs()const{return *this;}
};
}
struct Info {
    unsigned hw_stage{},pgm_hash{};
    VAddr pgm_base{};
    unsigned user_data{},flat{};
    void RefreshFlatBuf(){flat=user_data;}
};
struct Known { Info info; unsigned permutation{},module=1,live_runtime{},live_start{}; };
struct Stage { Known* known{}; unsigned generation=2; };
struct Draw {bool complete=true; unsigned key=3; Stage stages[2];};
struct Module {Info* ptr; unsigned module=1; struct Ref {Info* ptr; Info* get()const{return ptr;}
    explicit operator bool()const{return ptr;} Info& operator*()const{return *ptr;}} effective_info{ptr};};
struct Program {unsigned last_used{};std::array<Module,1> modules;};
struct Cache {
    Program* a[2];
    struct It {Program* ptr; Program* value()const{return ptr;} bool operator==(const It&)const=default;};
    It find(unsigned i){return {i<2?a[i]:nullptr};}
    It end(){return {nullptr};}
};
struct GraphicsPipeline {
    std::array<Info*,2> stages;
    const auto& GetStages()const{return stages;}
};
struct PipelineCache {
    Draw* active_retail_draw;
    AmdGpu::Regs* liverpool;
    Cache program_cache;
    std::map<unsigned,std::unique_ptr<GraphicsPipeline>> graphics_pipelines{};
    std::function<void(Info&)> srt_sync{};
    bool TryRetailStage(AmdGpu::Pgm,Info& info,unsigned,unsigned,const Module&,unsigned) {
        return info.flat==(info.hw_stage?19u:17u);
    }
    const GraphicsPipeline* TryRetailPipeline();
};
@LOOKUP@
int main(){
    AmdGpu::Regs r;
    Known a{{0,0,100}},b{{1,1,200}};
    Draw draw{true,3,{{&a},{&b}}};
    Info fa=a.info,vb=b.info;
    Program fs{0,{Module{&fa}}},vs{0,{Module{&vb}}};
    PipelineCache cache{&draw,&r,{{&fs,&vs}}};
    auto run=[&]{return cache.TryRetailPipeline();};
    assert(!run());
    auto& p=cache.graphics_pipelines[3];
    p=std::make_unique<GraphicsPipeline>();
    p->stages={&fa,&vb};
    assert(run()==p.get());
    auto reject=[&](auto& field,auto value){
        auto old=field;field=value;assert(!run());field=old;assert(run()==p.get());
    };
    draw.stages[0].known=nullptr;
    assert(!run());
    p->stages[0]=nullptr;
    assert(!run());
    r.pgm[0].base=0;
    assert(run()==p.get());
    reject(r.pgm[0].base,100u);
    reject(p->stages[0],&fa);
    reject(draw.stages[1].known,static_cast<Known*>(nullptr));
    r.pgm[0].base=100;
    p->stages[0]=&fa;
    draw.stages[0].known=&a;
    reject(draw.complete,false);
    reject(r.stage_enable.enabled,false);
    reject(r.stage_enable.raw,AmdGpu::ShaderStageEnable::VgtStages::Gs);
    reject(r.pgm[0].base,101u);
    reject(r.pgm[1].hash,0u);
    reject(r.pgm[1].user_data,20u);
    reject(vs.last_used,1u);
    reject(vs.modules[0].module,2u);
    reject(p->stages[0],&vb);
    reject(draw.stages[1].generation,4u);
    reject(Core::Memory::Instance()->gen,3u);
    cache.srt_sync=[](Info& info){info.flat++;};
    assert(!run());
    cache.srt_sync=[](Info& info){if(info.hw_stage)Core::Memory::Instance()->gen+=2;};
    assert(!run());
}
"""

VARIANTS = r"""
#include <cassert>
#include <memory>
#include <mutex>
#include <unordered_map>
#include <vector>
using VAddr = unsigned long;
enum class SwStage {Vertex,Fragment};
namespace vk {using ShaderModule=unsigned;}
namespace Shader {
struct ShaderParams {VAddr base; unsigned hash; VAddr Base()const{return base;}};
struct Info {
    std::vector<unsigned> sharp_tables,user_data,flattened_ud_buf,srt_guest_sources;
    std::shared_ptr<int> params{};
    struct {unsigned flattened_bufsize_dw{};} srt_info;
    VAddr pgm_base{};
    unsigned hw_stage{},pgm_hash{};
    SwStage sw_stage=SwStage::Vertex;
    bool has_fetch_shader{};
};
struct StageSpecialization {
    unsigned runtime_info{},start{};
    struct {std::vector<unsigned> captured_code;} fetch_shader_data;
};
}
struct RetailPreparation {
    struct Known {
        Shader::Info info;
        unsigned module;
        size_t permutation;
        unsigned live_runtime,live_start;
        std::vector<unsigned> fetch_code;
        Known(const Shader::Info& src,const Shader::StageSpecialization& live,
              const Shader::StageSpecialization&,unsigned handle,size_t perm)
            :module(handle),permutation(perm),live_runtime(live.runtime_info),
             live_start(live.start),fetch_code(live.fetch_shader_data.captured_code) {
            info.pgm_hash=src.pgm_hash;info.hw_stage=src.hw_stage;info.sw_stage=src.sw_stage;
        }
    };
    using Variants=std::vector<std::shared_ptr<const Known>>;
    std::mutex mutex;
    std::unordered_map<VAddr,std::shared_ptr<const Variants>> known;
    size_t variant_count{};
};
struct PipelineCache {
    RetailPreparation* retail_preparation;
    void RememberRetailStage(const Shader::ShaderParams&, const Shader::Info&,
        const Shader::StageSpecialization&,const Shader::StageSpecialization&,unsigned,size_t);
};
@REMEMBER@
int main() {
    RetailPreparation prep;
    PipelineCache cache{&prep};
    Shader::ShaderParams params{10,27};
    Shader::Info info;
    Shader::StageSpecialization live{};
    auto add=[&](unsigned i){
        info.pgm_hash=params.hash;
        cache.RememberRetailStage(params,info,live,live,i+1,i);
    };
    add(0);
    auto snapshot=prep.known.at(10);
    add(1);add(0);
    assert(prep.variant_count==2 && snapshot->size()==1);
    assert(prep.known.at(10)->back()->permutation==0);
    for(unsigned i=2;i<40;i++)add(i);
    assert(prep.variant_count==16 && prep.known.at(10)->front()->permutation==39);
    params.hash++;
    add(0);
    assert(prep.variant_count==1 && snapshot->front()->info.pgm_hash==27);
    for(unsigned i=11;i<4200;++i){params.base=i;add(0);assert(prep.variant_count<=4096);}
    assert(snapshot->front()->module==1 && prep.variant_count==prep.known.size());
}
"""
