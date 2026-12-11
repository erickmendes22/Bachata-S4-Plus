"""Elden Ring's Android opaque G-buffer fragment rate in the shared Vulkan device."""
from pathlib import Path


def apply(root: Path) -> None:
    src = root / "src"

    def edit(name: str, old: str, new: str, count: int = 1) -> None:
        path = src / name
        source = path.read_text()
        if source.count(old) != count:
            raise ValueError(f"Elden Ring fragment rate anchor changed in {name}: {old[:80]!r}")
        path.write_text(source.replace(old, new))

    vk = "video_core/renderer_vulkan/"
    instance = vk + "vk_instance.cpp"
    edit(instance, '#include "video_core/renderer_vulkan/order_vrs_parity.h"',
         '#include "video_core/renderer_vulkan/order_vrs_parity.h"\n#include "common/bachata_title_ids.h"')
    edit(instance, "    bool order_vrs_supported=false;", "    bool coarse_rate_supported = false;")
    edit(instance, "    if(order_vrs_requested &&", '''    const char* elden_rate = std::getenv("BB_ELDEN_VRS");
    const bool elden_requested = BachataCompat::IsEldenRing(Common::ElfInfo::Instance().GameSerial()) &&
        (!elden_rate || elden_rate[0] != '0');
    if ((order_vrs_requested || elden_requested) &&''')
    edit(instance, "order_vrs_supported=add_extension", "coarse_rate_supported=add_extension")
    edit(instance, '''                 order_vrs_supported,order_vrs_supported?"selective-2x2":"1x1");
#endif''', '''                 coarse_rate_supported,coarse_rate_supported?"selective-2x2":"1x1");
    order_vrs_enabled.store(order_vrs_requested && coarse_rate_supported, std::memory_order_relaxed);
    elden_vrs = elden_requested && coarse_rate_supported && GetLimits().standardSampleLocations;
    if (elden_requested)
        LOG_INFO(Render_Vulkan, "BACHATA_ELDEN_VRS G-buffer 2x2={}", elden_vrs);
#endif''')
    edit(instance, ".pipelineFragmentShadingRate=order_vrs_supported,",
         ".pipelineFragmentShadingRate=coarse_rate_supported,")
    edit(instance, "if(!order_vrs_supported) device_chain.unlink",
         "if(!coarse_rate_supported) device_chain.unlink")
    edit(instance, "    order_vrs_enabled.store(order_vrs_supported,std::memory_order_release);\n", "")
    h = vk + "vk_instance.h"
    edit(h, "    const vk::PhysicalDeviceLimits& GetLimits() const",
         "    bool IsEldenVrsEnabled() const { return elden_vrs; }\n\n    const vk::PhysicalDeviceLimits& GetLimits() const")
    edit(h, "    vk::PhysicalDeviceProperties properties",
         "    bool elden_vrs{};\n    vk::PhysicalDeviceProperties properties")

    edit("shader_recompiler/runtime_info.h", "    bool early_fragment_tests{false};",
         "    bool early_fragment_tests{false};\n    bool allow_coarse_fragment_rate{};")
    edit("shader_recompiler/runtime_info.h", "               early_fragment_tests == other.early_fragment_tests &&",
         "               early_fragment_tests == other.early_fragment_tests &&\n"
         "               allow_coarse_fragment_rate == other.allow_coarse_fragment_rate &&")
    (src / "shader_recompiler/elden_fragment_rate.h").write_text(FRAGMENT_RATE)

    emit = "shader_recompiler/backend/spirv/emit_spirv.cpp"
    edit(emit, '#include "shader_recompiler/backend/spirv/emit_spirv.h"',
         '#include "shader_recompiler/backend/spirv/emit_spirv.h"\n#include "shader_recompiler/elden_fragment_rate.h"')
    edit(emit, """            runtime_info.hw.fs.addr_flags.linear_sample_ena ||
            runtime_info.hw.fs.addr_flags.persp_sample_ena ||""",
         """            (!AllowsEldenCoarseShading(info, runtime_info.hw.fs) &&
             (runtime_info.hw.fs.addr_flags.linear_sample_ena ||
              runtime_info.hw.fs.addr_flags.persp_sample_ena)) ||""")
    context = "shader_recompiler/backend/spirv/spirv_emit_context.cpp"
    edit(context, '#include "shader_recompiler/backend/spirv/spirv_emit_context.h"',
         '#include "shader_recompiler/backend/spirv/spirv_emit_context.h"\n'
         '#include "shader_recompiler/elden_fragment_rate.h"')
    edit(context, "            const auto [primary, auxiliary] = info.fs_interpolation[i];",
         """            const auto [primary, interpolation] = info.fs_interpolation[i];
            const auto auxiliary = coarse && interpolation == Qualifier::Sample
                                       ? Qualifier::None : interpolation;""")
    edit(context, "        for (s32 i = 0; i < num_inputs; i++) {",
         """        const bool coarse = AllowsEldenCoarseShading(info, runtime_info.hw.fs);
        for (s32 i = 0; i < num_inputs; i++) {""")

    pipeline = vk + "vk_pipeline_cache.cpp"
    edit(pipeline, "        info.hw.fs.z_export_format = regs.z_export_format;", '''        using AmdGpu::DataFormat;
        using AmdGpu::NumberFormat;
        const auto& colors = graphics_key.color_buffers;
        info.hw.fs.allow_coarse_fragment_rate = instance.IsEldenVrsEnabled() &&
            !EmulatorSettings.IsPatchShaders() && graphics_key.depth_samples == 1 &&
            !regs.stage_enable.hs_en && !regs.stage_enable.gs_en &&
            graphics_key.logic_op == AmdGpu::ColorControl::LogicOp::Copy &&
            graphics_key.z_format == AmdGpu::DepthBuffer::ZFormat::Z32Float &&
            graphics_key.stencil_format == AmdGpu::DepthBuffer::StencilFormat::Stencil8 &&
            colors[0].data_format == DataFormat::Format2_10_10_10 &&
            colors[0].num_format == NumberFormat::Unorm &&
            colors[1].data_format == DataFormat::Format8_8_8_8 &&
            colors[1].num_format == NumberFormat::Unorm &&
            colors[2].data_format == DataFormat::Format8_8_8_8 &&
            colors[2].num_format == NumberFormat::Srgb;
        for (u32 cb = 0; info.hw.fs.allow_coarse_fragment_rate && cb < colors.size(); ++cb) {
            const auto& buffer = regs.color_buffers[cb];
            if (buffer && regs.color_target_mask.GetMask(cb)) {
                info.hw.fs.allow_coarse_fragment_rate = buffer.NumSamples() == 1 &&
                    (!regs.blend_control[cb].enable || buffer.info.blend_bypass);
            }
        }
        info.hw.fs.z_export_format = regs.z_export_format;''')
    graphics = vk + "vk_graphics_pipeline.cpp"
    edit(graphics, '#include "video_core/renderer_vulkan/order_vrs_parity.h"',
         '#include "video_core/renderer_vulkan/order_vrs_parity.h"\n'
         '#include "shader_recompiler/elden_fragment_rate.h"')
    edit(graphics, """    const vk::GraphicsPipelineCreateInfo pipeline_info = {
        .pNext = &pipeline_rendering_ci,""",
         """    const auto fs = u32(Shader::SwStage::Fragment);
    const bool coarse = instance.IsEldenVrsEnabled() && infos[fs] && key.num_samples == 1 &&
        key.depth_samples == 1 && !color_blending.logicOpEnable &&
        !sdata.multisampling.alphaToCoverageEnable &&
        pipeline_rendering_ci.depthAttachmentFormat == vk::Format::eD32SfloatS8Uint &&
        key.num_color_attachments >= 3 && color_formats[0] == vk::Format::eA2B10G10R10UnormPack32 &&
        color_formats[1] == vk::Format::eR8G8B8A8Unorm && color_formats[2] == vk::Format::eR8G8B8A8Srgb &&
        std::ranges::none_of(std::span{attachments}.first(key.num_color_attachments),
                            &vk::PipelineColorBlendAttachmentState::blendEnable) &&
        Shader::AllowsEldenCoarseShading(*infos[fs], runtime_infos[fs].hw.fs);
    if (coarse) sdata.multisampling.sampleShadingEnable = false;
    const vk::PipelineFragmentShadingRateStateCreateInfoKHR vrs_state{
        .pNext = &pipeline_rendering_ci,
        .fragmentSize = {2, 2},
        .combinerOps = std::array{vk::FragmentShadingRateCombinerOpKHR::eKeep,
                                  vk::FragmentShadingRateCombinerOpKHR::eKeep},
    };
    const vk::GraphicsPipelineCreateInfo pipeline_info = {
        .pNext = coarse ? static_cast<const void*>(&vrs_state) : &pipeline_rendering_ci,""")

    serialization = vk + "vk_pipeline_serialization.cpp"
    edit(serialization, "static constexpr u32 ShaderMetaVersion = 223u;",
         "static constexpr u32 ShaderMetaVersion = 224u;")
    edit(serialization, "            modules[stage] = it->module;",
         "            runtime_infos[stage] = it->spec.runtime_info;\n            modules[stage] = it->module;")
    edit(serialization, "    modules[stage] = module;\n    if (auto& fetch",
         "    runtime_infos[stage] = it_pgm.value()->modules[perm_idx].spec.runtime_info;\n"
         "    modules[stage] = module;\n    if (auto& fetch")
    edit(serialization, "    std::vector<u32> spv{};\n    Storage::DataBase::Instance().Load(Storage::BlobType::ShaderBinary,",
         """    if (effective_info->hw_stage == Shader::HwStage::Fragment &&
        spec.runtime_info.hw.fs.allow_coarse_fragment_rate && !instance.IsEldenVrsEnabled())
        return false;

    std::vector<u32> spv{};
    Storage::DataBase::Instance().Load(Storage::BlobType::ShaderBinary,""")


FRAGMENT_RATE = r'''// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once

#include <algorithm>
#include "shader_recompiler/info.h"
#include "shader_recompiler/runtime_info.h"

namespace Shader {

// From the Elden Ring Android renderer: coarse shading never changes
// fragment discards, sample exports, lane operations or writable resources.
inline bool AllowsEldenCoarseShading(const Info& shader, const HwFragmentRuntimeInfo& runtime) {
    using IR::Attribute;
    return runtime.allow_coarse_fragment_rate && runtime.num_samples == 1 &&
           !shader.has_discard && !shader.uses_dma && !shader.uses_lane_id &&
           !shader.uses_group_shuffle && !shader.uses_group_ballot &&
           !shader.loads.GetAny(Attribute::SampleIndex) &&
           !shader.loads.GetAny(Attribute::SampleMask) &&
           !shader.loads.GetAny(Attribute::BaryCoordSmoothSample) &&
           !shader.loads.GetAny(Attribute::BaryCoordNoPerspSample) &&
           !shader.stores.GetAny(Attribute::Depth) &&
           !shader.stores.GetAny(Attribute::StencilRef) &&
           !shader.stores.GetAny(Attribute::SampleMask) &&
           std::ranges::none_of(shader.buffers, &BufferResource::is_written) &&
           std::ranges::none_of(shader.images, &ImageResource::is_written);
}

} // namespace Shader
'''
