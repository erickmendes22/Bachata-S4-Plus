"""Apply the Daedalus Elden Ring shader interfaces from commit 46e5973."""
from pathlib import Path


def apply(root: Path) -> None:
    src = root / "src"

    def edit(file: str, old: str, new: str) -> None:
        path = src / file
        text = path.read_text()
        if text.count(old) != 1:
            raise ValueError(f"Daedalus shader anchor changed in {file}: {old[:90]!r}")
        path.write_text(text.replace(old, new))

    shader = "shader_recompiler/backend/spirv"
    renderer = "video_core/renderer_vulkan"

    edit("common/bachata_title_ids.h", 'return serial == "CUSA18723" || serial == "CUSA28527" || serial == "CUSA28863";',
         '''return serial == "CUSA18723" || serial == "CUSA28527" || serial == "CUSA28863" ||
           serial == "CUSA18581";''')
    edit("shader_recompiler/profile.h", "    u32 sparse_page_shift{};",
         """    u32 sparse_page_shift{};
    u32 max_clip_distances{8};
    u32 max_cull_distances{8};
    u32 max_combined_clip_cull_distances{8};""")
    edit(f"{renderer}/vk_instance.cpp", "                .shaderClipDistance = features.shaderClipDistance,",
         """                .shaderClipDistance = features.shaderClipDistance,
                .shaderCullDistance = features.shaderCullDistance,""")
    edit(f"{renderer}/vk_instance.h", "    bool IsShaderClipDistanceSupported() const {",
         """    const vk::PhysicalDeviceLimits& GetLimits() const { return properties.limits; }

    bool IsShaderCullDistanceSupported() const { return features.shaderCullDistance; }

    bool IsShaderClipDistanceSupported() const {""")
    edit(f"{renderer}/vk_pipeline_cache.cpp", "        .sparse_page_shift = sparse_page_shift,",
         """        .sparse_page_shift = sparse_page_shift,
        .max_clip_distances = instance.IsShaderClipDistanceSupported()
                                  ? instance.GetLimits().maxClipDistances : 0,
        .max_cull_distances = instance.IsShaderCullDistanceSupported()
                                  ? instance.GetLimits().maxCullDistances : 0,
        .max_combined_clip_cull_distances = instance.GetLimits().maxCombinedClipAndCullDistances,""")
    edit(f"{renderer}/vk_pipeline_serialization.cpp", "ShaderBinaryVersion = 345u",
         "ShaderBinaryVersion = 347u")

    (src / shader / "distance_outputs.h").write_text(DISTANCE_OUTPUTS)
    edit(f"{shader}/spirv_emit_context.h", '#include "shader_recompiler/info.h"',
         '#include "shader_recompiler/backend/spirv/distance_outputs.h"\n#include "shader_recompiler/info.h"')
    edit(f"{shader}/spirv_emit_context.h", "    Id clip_distances{};", """    bool UsesEmulatedClipDistances() const {
        return sw_stage == SwStage::Vertex && hw_stage == HwStage::Vertex &&
               profile.needs_clip_distance_emulation;
    }

    DistanceOutputs native_distances{};
    Id clip_distances{};""")

    context = f"{shader}/spirv_emit_context.cpp"
    edit(context, """        const auto gl_per_vertex =
            Name(TypeStruct(F32[4], F32[1], TypeArray(F32[1], ConstU32(1u))), "gl_PerVertex");
        MemberName(gl_per_vertex, 0, "gl_Position");
        MemberName(gl_per_vertex, 1, "gl_PointSize");
        MemberName(gl_per_vertex, 2, "gl_ClipDistance");
        MemberDecorate(gl_per_vertex, 0, spv::Decoration::BuiltIn,
                       static_cast<u32>(spv::BuiltIn::Position));
        MemberDecorate(gl_per_vertex, 1, spv::Decoration::BuiltIn,
                       static_cast<u32>(spv::BuiltIn::PointSize));
        MemberDecorate(gl_per_vertex, 2, spv::Decoration::BuiltIn,
                       static_cast<u32>(spv::BuiltIn::ClipDistance));""",
         """        const auto gl_per_vertex = Name(TypeStruct(F32[4]), "gl_PerVertex");
        MemberName(gl_per_vertex, 0, "gl_Position");
        MemberDecorate(gl_per_vertex, 0, spv::Decoration::BuiltIn,
                       static_cast<u32>(spv::BuiltIn::Position));""")
    edit(context, """    const std::array<Id, 8> zero{f32_zero_value, f32_zero_value, f32_zero_value, f32_zero_value,
                                 f32_zero_value, f32_zero_value, f32_zero_value, f32_zero_value};
    output_position = DefineVariable(F32[4], spv::BuiltIn::Position, spv::StorageClass::Output);
    const bool needs_clip_distance_emulation = sw_stage == SwStage::Vertex &&
                                               hw_stage == HwStage::Vertex &&
                                               profile.needs_clip_distance_emulation;
    const auto has_clip_distance_outputs = info.stores.GetAny(IR::Attribute::ClipDistance);
    if (has_clip_distance_outputs && !needs_clip_distance_emulation) {
        const Id type{TypeArray(F32[1], ConstU32(8U))};
        const Id initializer{ConstantComposite(type, zero)};
        clip_distances = DefineVariable(type, spv::BuiltIn::ClipDistance, spv::StorageClass::Output,
                                        initializer);
    }
    if (info.stores.GetAny(IR::Attribute::CullDistance)) {
        const Id type{TypeArray(F32[1], ConstU32(8U))};
        const Id initializer{ConstantComposite(type, zero)};
        cull_distances = DefineVariable(type, spv::BuiltIn::CullDistance, spv::StorageClass::Output,
                                        initializer);
    }""",
         """    output_position = DefineVariable(F32[4], spv::BuiltIn::Position, spv::StorageClass::Output);
    // GCN shares eight export channels between clip and cull.
    const auto clip_index = Info::AttributeFlags::Index(IR::Attribute::ClipDistance);
    const auto cull_index = Info::AttributeFlags::Index(IR::Attribute::CullDistance);
    const u32 clip = UsesEmulatedClipDistances() ? 0 : info.stores.flags[clip_index];
    const u32 cull = info.stores.flags[cull_index];
    native_distances = PackDistanceOutputs(clip, cull, profile.max_clip_distances,
                                          profile.max_cull_distances,
                                          profile.max_combined_clip_cull_distances);
    if (native_distances.clip != clip || native_distances.cull != cull) {
        LOG_WARNING(Render_Recompiler,
                    "Shader {:#x} distance exports exceed Vulkan limits: clip {:#x}->{:#x}, "
                    "cull {:#x}->{:#x}", info.pgm_hash, clip, native_distances.clip, cull,
                    native_distances.cull);
    }
    if (native_distances.clip) {
        clip_distances = DefineDistanceOutput(*this, F32[1], U32[1], f32_zero_value,
                                              native_distances.clip, spv::BuiltIn::ClipDistance);
        interfaces.push_back(clip_distances);
    }
    if (native_distances.cull) {
        cull_distances = DefineDistanceOutput(*this, F32[1], U32[1], f32_zero_value,
                                              native_distances.cull, spv::BuiltIn::CullDistance);
        interfaces.push_back(cull_distances);
    }""")
    edit(context, """            const bool needs_clip_distance_emulation =
                hw_stage == HwStage::Vertex && profile.needs_clip_distance_emulation &&
                info.stores.GetAny(IR::Attribute::ClipDistance);""",
         """            const bool needs_clip_distance_emulation =
                UsesEmulatedClipDistances() && info.stores.GetAny(IR::Attribute::ClipDistance);""")
    edit(f"{shader}/emit_spirv_context_get_set.cpp", """    case IR::Attribute::ClipDistance:
        return op_store(
            ctx.OpAccessChain(ctx.output_f32, ctx.clip_distances, ctx.ConstU32(element)));
    case IR::Attribute::CullDistance:
        return op_store(
            ctx.OpAccessChain(ctx.output_f32, ctx.cull_distances, ctx.ConstU32(element)));""",
         """    case IR::Attribute::ClipDistance:
        if (ctx.UsesEmulatedClipDistances()) {
            if (element < MaxEmulatedClipDistances) {
                op_store(
                    ctx.OpAccessChain(ctx.output_f32, ctx.clip_distances, ctx.ConstU32(element)));
            }
        } else if (element < 8 && (ctx.native_distances.clip & (1u << element))) {
            const auto index = PackedDistanceIndex(ctx.native_distances.clip, element);
            op_store(ctx.OpAccessChain(ctx.output_f32, ctx.clip_distances, ctx.ConstU32(index)));
        }
        return;
    case IR::Attribute::CullDistance:
        if (element < 8 && (ctx.native_distances.cull & (1u << element))) {
            const auto index = PackedDistanceIndex(ctx.native_distances.cull, element);
            op_store(ctx.OpAccessChain(ctx.output_f32, ctx.cull_distances, ctx.ConstU32(index)));
        }
        return;""")
    edit(f"{shader}/emit_spirv_quad_rect.cpp",
         """        const Id float_arr{TypeArray(float_id, Constant(uint_id, 1U))};
        gl_per_vertex_type = TypeStruct(vec4_id, float_id, float_arr, float_arr);
        Decorate(gl_per_vertex_type, spv::Decoration::Block);
        MemberDecorate(gl_per_vertex_type, 0U, spv::Decoration::BuiltIn,
                       static_cast<u32>(spv::BuiltIn::Position));
        MemberDecorate(gl_per_vertex_type, 1U, spv::Decoration::BuiltIn,
                       static_cast<u32>(spv::BuiltIn::PointSize));
        MemberDecorate(gl_per_vertex_type, 2U, spv::Decoration::BuiltIn,
                       static_cast<u32>(spv::BuiltIn::ClipDistance));
        MemberDecorate(gl_per_vertex_type, 3U, spv::Decoration::BuiltIn,
                       static_cast<u32>(spv::BuiltIn::CullDistance));""",
         """        gl_per_vertex_type = TypeStruct(vec4_id);
        Decorate(gl_per_vertex_type, spv::Decoration::Block);
        MemberDecorate(gl_per_vertex_type, 0U, spv::Decoration::BuiltIn,
                       static_cast<u32>(spv::BuiltIn::Position));""")


DISTANCE_OUTPUTS = r'''// SPDX-License-Identifier: GPL-2.0-or-later

#pragma once

#include <algorithm>
#include <array>
#include <bit>
#include <span>
#include <sirit/sirit.h>
#include "common/types.h"

namespace Shader::Backend::SPIRV {

struct DistanceOutputs {
    u32 clip{};
    u32 cull{};
};

constexpr u32 LimitDistanceMask(u32 mask, u32 count) {
    while (static_cast<u32>(std::popcount(mask)) > count) {
        mask ^= std::bit_floor(mask);
    }
    return mask;
}

constexpr DistanceOutputs PackDistanceOutputs(u32 clip, u32 cull, u32 max_clip, u32 max_cull,
                                               u32 max_combined) {
    clip = LimitDistanceMask(clip, std::min(max_clip, max_combined));
    cull = LimitDistanceMask(cull, std::min(max_cull, max_combined - std::popcount(clip)));
    return {clip, cull};
}

constexpr u32 PackedDistanceIndex(u32 mask, u32 index) {
    return std::popcount(mask & ((1u << index) - 1));
}

inline Sirit::Id DefineDistanceOutput(Sirit::Module& module, Sirit::Id f32, Sirit::Id u32_type,
                                       Sirit::Id zero, u32 mask, spv::BuiltIn builtin) {
    const u32 count = std::popcount(mask);
    const auto type = module.TypeArray(f32, module.Constant(u32_type, count));
    std::array<Sirit::Id, 8> initial_values;
    initial_values.fill(zero);
    const auto initial = module.ConstantComposite(type, std::span{initial_values}.first(count));
    const auto pointer = module.TypePointer(spv::StorageClass::Output, type);
    const auto id = module.AddGlobalVariable(pointer, spv::StorageClass::Output, initial);
    module.AddCapability(builtin == spv::BuiltIn::ClipDistance ? spv::Capability::ClipDistance
                                                            : spv::Capability::CullDistance);
    module.Decorate(id, spv::Decoration::BuiltIn, builtin);
    return id;
}

} // namespace Shader::Backend::SPIRV
'''
