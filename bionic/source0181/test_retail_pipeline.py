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
    code = TEST.replace("@LOOKUP@", function(source, "const GraphicsPipeline* PipelineCache::TryRetailPipeline("))
    with tempfile.TemporaryDirectory() as tmp:
        exe = Path(tmp) / "prepared"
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
