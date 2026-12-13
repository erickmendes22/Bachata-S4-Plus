"""Share validated descriptor and vertex plans with the retail recorder."""
from pathlib import Path
from textwrap import indent


def apply(root: Path):
    core=root/'src/video_core'
    vk=core/'renderer_vulkan'

    def edit(path, old, new):
        s=path.read_text()
        if s.count(old)!=1:
            raise ValueError((path,old[:50],s.count(old)))
        path.write_text(s.replace(old,new))

    (vk/'retail_inputs.h').write_bytes((Path(__file__).parent/'retail_renderer/retail_inputs.h').read_bytes())
    decl='vk::Format SurfaceFormat(AmdGpu::DataFormat data_format, AmdGpu::NumberFormat num_format)'
    edit(vk/'liverpool_to_vk.h',decl,decl.replace('SurfaceFormat','TrySurfaceFormat')+';\n'+decl)
    edit(vk/'liverpool_to_vk.cpp',decl,decl.replace('SurfaceFormat','TrySurfaceFormat')+''' {
    if(u32(data_format)>=64 || u32(num_format)>=16) return vk::Format::eUndefined;
    return surface_format_table[GetSurfaceFormatTableIndex(data_format,num_format)];
}

'''+decl)
    cache=vk/'vk_pipeline_cache.h'
    edit(cache,'class PipelineCache {','struct RetailInputs;\nclass PipelineCache {')
    edit(cache,'    struct PreparationBatch;', '''    struct PreparationBatch;
    std::shared_ptr<const RetailInputs> ValidatedInputs(const Pipeline* pipeline,
        std::span<const AmdGpu::Buffer> data,u32 step0,u32 step1) const;''')
    edit(cache,'    struct RetailPreparation;', '''    const GraphicsPipeline* validated_pipeline{};
    struct RetailPreparation;''')
    cpp=cache.with_suffix('.cpp')
    edit(cpp,'    draw_indirect_params = params;', '    validated_pipeline=nullptr;\n    draw_indirect_params = params;')
    edit(cpp,'        if (selected) return selected;', '''        if (selected) {
            validated_pipeline=selected;
            return selected;
        }''')
    header=core/'amdgpu/liverpool.h'
    edit(header,'class Rasterizer;', 'struct RetailInputs;\nclass Rasterizer;')
    edit(header,'        std::vector<AmdGpu::Buffer> vertices;', '''        std::vector<AmdGpu::Buffer> vertices;
        std::shared_ptr<const Vulkan::RetailInputs> inputs;''')
    edit(header,'    std::span<const AmdGpu::Buffer> back_vertices{};', '''    std::span<const AmdGpu::Buffer> back_vertices{};
    const Vulkan::RetailInputs* back_inputs{};''')
    edit(header,'    std::span<const AmdGpu::Buffer> DrawVertexBuffers() const {','''    const Vulkan::RetailInputs* DrawInputs() const {
        return OnDrawThread()?back_inputs:nullptr;
    }
    std::span<const AmdGpu::Buffer> DrawVertexBuffers() const {''')
    cp=header.with_suffix('.cpp')
    rp=vk/'vk_rasterizer.cpp'
    for unit in (cp,cpp,rp):
        anchor='#include "video_core/amdgpu/liverpool.h"'
        edit(unit,anchor,anchor+'\n#include "video_core/renderer_vulkan/retail_inputs.h"')
    edit(cp,'            back_vertices=op.vertices;', '            back_vertices=op.vertices;\n            back_inputs=op.inputs.get();')
    edit(cp,'            back_vertices={};','            back_inputs=nullptr;\n            back_vertices={};')
    edit(cp,'    if(pipeline)op.stages.Capture(pipeline->GetStages(),','''    op.inputs=ordered && pipeline && kind==Kind::Draw
        ? rasterizer->GetPipelineCache().ValidatedInputs(pipeline,
            std::span<const AmdGpu::Buffer>{vertex_sharps.data(),vertex_count},
            regs.vgt_instance_step_rate_0,regs.vgt_instance_step_rate_1) : nullptr;
    if(pipeline)op.stages.Capture(pipeline->GetStages(),''')
    edit(cp,'        ordered ? rasterizer->GetPipelineCache().RetailWorkers() : nullptr);','''        !op.inputs && ordered ? rasterizer->GetPipelineCache().RetailWorkers() : nullptr);
    if(op.inputs) Vulkan::RetailInputs::Attach(op.inputs,op.stages);''')
    edit(rp,'    pipeline->GetVertexInputs(attributes, bindings, divisors, guest_buffers,','''    const auto* prepared=liverpool->DrawInputs();
    if(prepared) {
        guest_buffers.assign(prepared->vertices.begin(),prepared->vertices.end());
    } else pipeline->GetVertexInputs(attributes, bindings, divisors, guest_buffers,''')
    edit(rp,'        cmdbuf.setVertexInputEXT(bindings, attributes);','''        if(prepared) cmdbuf.setVertexInputEXT(prepared->bindings,prepared->attributes);
        else cmdbuf.setVertexInputEXT(bindings, attributes);''')
    edit(rp,'    order_vrs_has_vertices=!bindings.empty() &&','    order_vrs_has_vertices=!guest_buffers.empty() &&')
    edit(rp,'    if (bindings.empty()) {\n        // If there are no bindings','    if (guest_buffers.empty()) {\n        // If there are no bindings')
    text=rp.read_text()
    old=text[text.index('    // Build list of ranges covering the requested buffers'):text.index('    // Map buffers for merged ranges')]
    merged='    VertexInputs<BufferRange> ranges_merged{};\n'
    edit(rp,old,merged+'''    if(prepared) {
        for(const auto& r:prepared->ranges) ranges_merged.emplace_back(r.base,r.end);
    } else {
'''+indent(old.replace(merged,''),'    ')+'    }\n')
    edit(rp,'            const auto host_buffer_info =\n                std::ranges::find_if(ranges_merged,','''            const auto host_buffer_info = prepared ?
                ranges_merged.begin()+prepared->range_index[host_buffers.size()] :
                std::ranges::find_if(ranges_merged,''')
    edit(rp,'void Rasterizer::BindVertexBuffers(','''static bool KnownSurfacePair(AmdGpu::DataFormat data,AmdGpu::NumberFormat num) {
    static const auto pairs=[] {
        std::array<std::array<bool,16>,64> result{};
        for(const auto& f:LiverpoolToVK::SurfaceFormats()) {
            if(u32(f.data_format)<64 && u32(f.number_format)<16 &&
               magic_enum::enum_contains(f.data_format) && magic_enum::enum_contains(f.number_format))
                result[u32(f.data_format)][u32(f.number_format)]=true;
        }
        return result;
    }();
    return u32(data)<64 && u32(num)<16 && pairs[u32(data)][u32(num)];
}

void Rasterizer::BindVertexBuffers(''')
    edit(rp,'''                const bool supported=std::ranges::any_of(LiverpoolToVK::SurfaceFormats(),
                    [=](const auto& fmt){return fmt.data_format==element_dfmt&&fmt.number_format==element_nfmt;});''',
         '                const bool supported=KnownSurfacePair(element_dfmt,element_nfmt);')
    edit(rp,'''                    magic_enum::enum_contains(element_dfmt) &&
                    magic_enum::enum_contains(element_nfmt) &&
''','')
    edit(rp,'''        const bool supported_format = std::ranges::any_of(
            LiverpoolToVK::SurfaceFormats(), [data_fmt, num_fmt](const auto& fmt) {
                return fmt.data_format == data_fmt && fmt.number_format == num_fmt;
            });''','        const bool supported_format = KnownSurfacePair(data_fmt,num_fmt);')
    edit(rp,'            !magic_enum::enum_contains(data_fmt) || !magic_enum::enum_contains(num_fmt) ||\n','')
