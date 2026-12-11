"""Daedalus owned PM4 stage preparation, regional sets, stream reuse and cache checkpoints."""
from pathlib import Path

def apply(root):
    src=Path(root)/'src'
    def edit(file,old,new):
        p=src/file
        s=p.read_text()
        assert s.count(old)==1,(file,old[:100],s.count(old))
        p.write_text(s.replace(old,new,1))

    h='shader_recompiler/frontend/fetch_shader.h'
    edit(h,'    u32 size = 0;\n','    u32 size = 0;\n    bool capture_code{};\n    std::vector<u32> captured_code; // transient, not serialized\n')
    p='shader_recompiler/frontend/fetch_shader.cpp'
    edit(p,'    out_fetch_data.one_vgprs.clear();','    out_fetch_data.one_vgprs.clear();\n    out_fetch_data.captured_code.clear();')
    edit(p,'        const u32 word0 = *(ptr++);','        const u32 word0 = *(ptr++);\n        if (out_fetch_data.capture_code) out_fetch_data.captured_code.push_back(word0);')
    edit(p,'            const u32 word1 = *(ptr++);','            const u32 word1 = *(ptr++);\n            if (out_fetch_data.capture_code) out_fetch_data.captured_code.push_back(word1);')
    p='shader_recompiler/specialization.h'
    edit(p,'''                        Backend::Bindings start_)
        : info{&info_}, runtime_info{runtime_info_}, start{start_} {
        if (info_.sw_stage == SwStage::Vertex && Gcn::ParseFetchShader(info_, fetch_shader_data)) {''','''                        Backend::Bindings start_, const Gcn::FetchShaderData* prepared_fetch=nullptr,
                        std::span<const AmdGpu::Buffer> prepared_vertices={}, bool capture_fetch=false)
        : info{&info_}, runtime_info{runtime_info_}, start{start_} {
        fetch_shader_data.capture_code=capture_fetch;
        const bool fetch_valid=info_.sw_stage==SwStage::Vertex && (prepared_fetch ?
            (fetch_shader_data=*prepared_fetch, !prepared_fetch->Empty()) :
            Gcn::ParseFetchShader(info_,fetch_shader_data));
        if (fetch_valid) {''')
    edit(p,'''            ForEachSharp(vs_attribs, fetch_shader_data.attributes,
                         [this](auto& spec, const auto& desc, AmdGpu::Buffer sharp) {''','''            size_t vertex_index=0;
            for (const auto& desc:fetch_shader_data.attributes) {
                auto& spec=vs_attribs.emplace_back();
                const auto sharp=prepared_fetch?prepared_vertices[vertex_index++]:desc.GetSharp(info_);
                if (!sharp) continue;
                {''')
    edit(p,'''                             spec.dst_select = sharp.DstSelect();
                         });
        }
        u32 binding{};''','''                             spec.dst_select = sharp.DstSelect();
                }
            }
        }
        u32 binding{};''')
    p='shader_recompiler/ir/passes/srt.h'
    edit(p,'using SrtWalkerCode = const u32*;', '''inline thread_local bool speculative_srt=false;
inline thread_local bool speculative_srt_failed=false;
class SpeculativeSrtScope {
    bool old=speculative_srt, failed=speculative_srt_failed;
public:
    SpeculativeSrtScope() { speculative_srt=true; speculative_srt_failed=false; }
    ~SpeculativeSrtScope() { speculative_srt=old; speculative_srt_failed=failed; }
    bool Failed() const {return speculative_srt_failed;}
};
using SrtWalkerCode = const u32*;''')
    p='shader_recompiler/ir/passes/flatten_extended_userdata_pass.cpp'
    edit(p,'    if (memory->TryReadBacking(begin,&value,sizeof(T))) return true;','''    if (memory->TryReadBacking(begin,&value,sizeof(T))) return true;
    if (Shader::speculative_srt) { Shader::speculative_srt_failed=true; return false; }''')
    for msg in ('BIONIC_PORTABLE_SRT_BAD_POINTER','BIONIC_PORTABLE_SRT_BAD_READ'):
        edit(p,'                    LOG_WARNING(Render_Recompiler,\n                                "'+msg+': opcode={} address={:#x}",',
             '                    if (Shader::speculative_srt) Shader::speculative_srt_failed=true;\n                    else LOG_WARNING(Render_Recompiler,\n                                "'+msg+': opcode={} address={:#x}",')
    h='video_core/renderer_vulkan/vk_pipeline_cache.h'
    edit(h,'    void WarmUp();','''    struct PreparationBatch;
    std::shared_ptr<PreparationBatch> PrepareRetailSubmission(std::span<const u32>,const AmdGpu::Regs&);
    void ActivateRetailDraw(const std::shared_ptr<PreparationBatch>&,size_t);
    void ClearRetailDraw();
    void FinishRetailSubmission(const std::shared_ptr<PreparationBatch>&);
    void CheckpointDriverCache();
    void WarmUp();''')
    edit(h,'    void SaveDriverCache();','''    void SaveDriverCache();
    std::chrono::steady_clock::time_point driver_checkpoint{};
    u32 driver_checkpoint_pipelines{};
    struct RetailPreparation;
    struct PreparedDraw;
    std::unique_ptr<RetailPreparation> retail_preparation;
    std::shared_ptr<const PreparedDraw> active_retail_draw;
    void RememberRetailStage(const Shader::ShaderParams&,const Shader::Info&,
        const Shader::StageSpecialization&,const Shader::StageSpecialization&,vk::ShaderModule,size_t);
    bool TryRetailStage(const Shader::ShaderParams&,const Shader::Info&,const Shader::RuntimeInfo&,
        const Shader::Backend::Bindings&,const Program::Module&,size_t);''')
    edit(h,'#include <functional>','#include <functional>\n#include <chrono>')
    edit(h,'namespace AmdGpu {\nclass Liverpool;', 'namespace AmdGpu {\nunion Regs;\nclass Liverpool;')
    p='video_core/renderer_vulkan/vk_pipeline_cache.cpp'
    edit(p,'#include "core/debug_state.h"','#include "core/debug_state.h"\n#include "core/memory.h"\n#include "video_core/amdgpu/pm4_registers.h"')
    edit(p,'PipelineCache::PipelineCache(const Instance& instance_,',
         (Path(__file__).parent/'retail_draw_prep.inc').read_text()+'\nPipelineCache::PipelineCache(const Instance& instance_,')
    edit(p,'PipelineCache::~PipelineCache() {','PipelineCache::~PipelineCache() {\n    active_retail_draw.reset();\n    retail_preparation.reset();')
    edit(p,'''        auto candidate_spec=Shader::StageSpecialization(effective,runtime_info,profile,start_binding);
        if (!candidate.spec.Matches(candidate_spec,!BachataCompat::Sotc608())) continue;''','''        if (!TryRetailStage(params,effective,runtime_info,start_binding,candidate,i)) {
            auto candidate_spec=Shader::StageSpecialization(effective,runtime_info,profile,start_binding,
                nullptr,{},retail_preparation!=nullptr);
            if (!candidate.spec.Matches(candidate_spec,!BachataCompat::Sotc608())) continue;
            RememberRetailStage(params,effective,candidate_spec,candidate.spec,candidate.module,i);
        }''')
    edit(p,'void PipelineCache::SaveDriverCache() {','''void PipelineCache::CheckpointDriverCache() {
    if (driver_cache_path.empty() || num_new_pipelines==driver_checkpoint_pipelines) return;
    const auto now=std::chrono::steady_clock::now();
    if (driver_checkpoint==std::chrono::steady_clock::time_point{}) {driver_checkpoint=now;return;}
    if (now-driver_checkpoint<std::chrono::seconds(60)) return;
    driver_checkpoint=now;
    SaveDriverCache();
    driver_checkpoint_pipelines=num_new_pipelines;
}
void PipelineCache::SaveDriverCache() {''')
    p='video_core/texture_cache/texture_cache.cpp'
    edit(p,'''    return configured && Common::ElfInfo::Instance().GameSerial() == "CUSA00785";''','''    const auto serial=Common::ElfInfo::Instance().GameSerial();
    return configured && (serial=="CUSA00785" || BachataCompat::IsEldenRing(serial) ||
                          BachataCompat::IsSpiderMan(serial));''')
    edit(p,'''    if(entries.empty() || generation!=RegistryGeneration()) return false;
    std::scoped_lock lock{mutex};
    if(generation!=RegistryGeneration()) return false;''','''    if(entries.empty()) return false;
    std::scoped_lock lock{mutex};
    const u64 current=RegistryGeneration();
    if(generation!=current && (remember || !elden_registry)) return false;''')
    edit(p,'''        const auto& range=entry.view_info.range;
        if(!range.extent.levels''','''        const u64 epoch=elden_registry?elden_registry->epochs.Get(
            image.info.guest_address,image.info.guest_size,current):current;
        if(remember) entry.regional_epoch=epoch;
        else if(entry.regional_epoch!=epoch) return false;
        const auto& range=entry.view_info.range;
        if(!range.extent.levels''')
    edit('video_core/texture_cache/texture_cache.h','        ViewMemo memo{};\n    };\n    bool CheckOrderSampledSet','        ViewMemo memo{};\n        u64 regional_epoch{};\n    };\n    bool CheckOrderSampledSet')
    p='video_core/renderer_vulkan/vk_rasterizer.cpp'
    edit(p,'void Rasterizer::OnSubmit() {','void Rasterizer::OnSubmit() {\n    pipeline_cache.CheckpointDriverCache();')
    edit(p,'       order_set->generation==texture_cache.RegistryGeneration() &&','       (BachataCompat::EldenRing() || order_set->generation==texture_cache.RegistryGeneration()) &&')
    edit('video_core/renderer_vulkan/vk_rasterizer.h','    // Runtime-only caches:','    struct RetailStreamBinding { VAddr address{}; u64 size{},offset{},tick{},draw{},generation{}; };\n    std::array<RetailStreamBinding,16> retail_stream_bindings{};\n    u64 retail_stream_draw{};\n    // Runtime-only caches:')
    edit(p,'bool Rasterizer::BindResources(const Pipeline* pipeline) {','bool Rasterizer::BindResources(const Pipeline* pipeline) {\n    ++retail_stream_draw;')
    edit(p,'''                    std::tie(buffer,offset)=buffer_cache.ObtainBuffer(
                        vsharp.base_address,size,desc.is_written,desc.is_formatted);''','''                    const VAddr address=vsharp.base_address;
                    const bool reuse=BachataCompat::SpiderMan() && !readconst && !desc.is_written &&
                        !desc.is_formatted && size && size<=VideoCore::BufferCache::ReadConstStreamThreshold();
                    const u64 generation=memory->MappingGeneration();
                    auto& cached=retail_stream_bindings[((address>>4)^(address>>12)^size)&15];
                    if (reuse && !(generation&1) && cached.draw==retail_stream_draw &&
                        cached.address==address && cached.size==size && cached.tick==scheduler.CurrentTick() &&
                        cached.generation==generation && !texture_cache.ResolveImageReadbacks(address,size,true) &&
                        !buffer_cache.IsRegionGpuModified(address,size) && generation==memory->MappingGeneration()) {
                        buffer=&buffer_cache.GetStreamBuffer(); offset=cached.offset;
                    } else {
                        std::tie(buffer,offset)=buffer_cache.ObtainBuffer(address,size,desc.is_written,desc.is_formatted);
                        if(reuse && buffer==&buffer_cache.GetStreamBuffer() && !(generation&1) &&
                            generation==memory->MappingGeneration()) cached={address,size,offset,scheduler.CurrentTick(),retail_stream_draw,generation};
                    }''')
    p='video_core/amdgpu/liverpool.cpp'
    edit(p,'''    // CE state persists across graphics submits; CE has its own FIFO.
    auto base_addr''','''    const auto preparation_base=dcb.data();
    auto preparation=port_registers && rasterizer && DrawPipelineEnabled() ?
        rasterizer->GetPipelineCache().PrepareRetailSubmission(dcb,regs) : nullptr;
    const auto use_prepared=[&](const void* address) {
        if (preparation) rasterizer->GetPipelineCache().ActivateRetailDraw(preparation,
            static_cast<const u32*>(address)-preparation_base);
    };
    const auto clear_prepared=[&] {
        if (preparation) rasterizer->GetPipelineCache().ClearRetailDraw();
    };
    // CE state persists across graphics submits; CE has its own FIFO.
    auto base_addr''')
    for line in ('QueueDirectDraw("gfx:{}:DrawIndex2",cmd_address,true);',
                 'QueueDirectDraw("gfx:{}:DrawIndexOffset2",cmd_address,true,draw_index_off->index_offset);',
                 'QueueDirectDraw("gfx:{}:DrawIndexAuto",cmd_address,false);'):
        edit(p,'                '+line,'                use_prepared(cmd_address);\n                '+line+'\n                clear_prepared();')
    edit(p,'''                if (indirect_buffer->chain) {
                    dcb =''','''                if (indirect_buffer->chain) {
                    if(preparation) rasterizer->GetPipelineCache().FinishRetailSubmission(preparation);
                    preparation.reset();
                    dcb =''')
    # End-of-coroutine cancellation of outstanding speculative work.
    file=src/p
    s=file.read_text()
    start=s.index('Liverpool::Task Liverpool::ProcessGraphics(')
    end=s.index('    FIBER_EXIT;',start)
    s=s[:end]+'''    if(preparation) rasterizer->GetPipelineCache().FinishRetailSubmission(preparation);
'''+s[end:]
    file.write_text(s)
