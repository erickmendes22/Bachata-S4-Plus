"""Bring the DRIVECLUB VM and R25/R27 shader contracts into source-built 0.18.1."""
from pathlib import Path


def apply(root: Path) -> None:
    src = root / "src"

    def replace(file: str, old: str, new: str, count: int = 1) -> None:
        path = src / file
        content = path.read_text()
        if content.count(old) != count:
            raise ValueError(f"Retail title source anchor changed in {file}: {old[:100]!r}")
        path.write_text(content.replace(old, new))

    titles = "common/bachata_title_ids.h"
    replace(titles, "constexpr bool IsDriveclub", """constexpr bool IsEldenRing(std::string_view serial) {
    return serial == "CUSA18723" || serial == "CUSA28527" || serial == "CUSA28863";
}
constexpr bool IsSpiderMan(std::string_view serial) {
    return serial == "CUSA02299" || serial == "CUSA02999" || serial == "CUSA11993" ||
           serial == "CUSA11994" || serial == "CUSA11995";
}
constexpr bool IsDriveclub""")

    memory = "core/memory.cpp"
    replace(memory, """        virtual_addr = virtual_addr == 0 ? DEFAULT_MAPPING_BASE : virtual_addr;
        virtual_addr = SearchFree(virtual_addr, size, alignment);
        if (virtual_addr == -1) {
            // No suitable memory areas to map to""", """        virtual_addr = virtual_addr == 0 ? DEFAULT_MAPPING_BASE : virtual_addr;
#ifdef ENABLE_BACHATA_RUNTIME
        // The retail game uses a non-fixed hint in the upper PS4 flexible
        // aperture. Keep offsets within that aperture, but place the mapping
        // in Android's usable range and return the real pointer to the guest.
        constexpr VAddr ps4_flexible_base = 0xf000000000ULL;
        constexpr VAddr ps4_flexible_end = 0xfc00000000ULL;
        constexpr VAddr android_flexible_base = 0x3000000000ULL;
        if (type == VMAType::Flexible &&
            virtual_addr >= ps4_flexible_base && virtual_addr < ps4_flexible_end &&
            BachataCompat::IsDriveclub(Common::ElfInfo::Instance().GameSerial())) {
            const auto hint = virtual_addr;
            virtual_addr = android_flexible_base + (hint - ps4_flexible_base);
            LOG_INFO(Kernel_Vmm, "BACHATA_DRIVECLUB_FMEM_HINT {:#x} -> {:#x}", hint, virtual_addr);
        }
        const VAddr requested = virtual_addr;
#endif
        virtual_addr = SearchFree(virtual_addr, size, alignment);
#ifdef ENABLE_BACHATA_RUNTIME
        // Like the Android Port, retry failed non-fixed heap hints above
        // the fixed PRT aliases. Use the VMAs already reserved by this core.
        // Leave 0x4000000000 and 0x5000000000 for the other retail heaps.
        if (virtual_addr == -1 && (type == VMAType::Direct || type == VMAType::Flexible) &&
            BachataCompat::IsDriveclub(Common::ElfInfo::Instance().GameSerial())) {
            virtual_addr = SearchFree(0x5100000000ULL, size, alignment);
            if (virtual_addr == -1) {
                virtual_addr = SearchFree(0x2000000000ULL, size, alignment);
            }
            if (virtual_addr != -1) {
                LOG_INFO(Kernel_Vmm, "BACHATA_DRIVECLUB_HEAP_RELOCATE {:#x} -> {:#x} size={:#x}",
                         requested, virtual_addr, size);
            }
        }
#endif
        if (virtual_addr == -1) {
            // No suitable memory areas to map to""")
    replace("core/libraries/kernel/memory.cpp",
            '    LOG_INFO(Kernel_Vmm, "out_addr = {}", fmt::ptr(*addr));\n    return ret;',
            '    LOG_INFO(Kernel_Vmm, "out_addr = {} ret={:#x}", '
            'fmt::ptr(ret == 0 ? *addr : nullptr), static_cast<u32>(ret));\n    return ret;')
    replace(memory, 'if(serial=="CUSA08809"||serial=="CUSA08034") {\n'
                    '            std::shared_lock read_lock{mutex};',
            'if (BachataCompat::IsSotc(serial) || BachataCompat::IsDriveclub(serial)) {\n'
            '            std::shared_lock read_lock{mutex};', count=2)
    replace(memory, """void MemoryManager::NameVirtualRange(VAddr virtual_addr, u64 size, std::string_view name) {
    std::scoped_lock lk{mutex, unmap_mutex};
    const auto mapping_mutation = mapping_generation.BeginMutation();""", """s32 MemoryManager::NameVirtualRange(VAddr virtual_addr, u64 size, std::string_view name) {
    if (size > std::numeric_limits<u64>::max() - (16_KB - 1)) {
        return ORBIS_KERNEL_ERROR_EINVAL;
    }
    if (size == 0) return ORBIS_OK;
    std::scoped_lock lk{mutex, unmap_mutex};""")
    replace(memory, """    ASSERT_MSG(IsValidMapping(aligned_addr, aligned_size),
               "Attempted to access invalid address {:#x}", aligned_addr);
    auto it = FindVMA(aligned_addr);""", """    if (aligned_size > std::numeric_limits<u64>::max() - aligned_addr ||
        !IsValidMapping(aligned_addr, aligned_size) ||
        !FindVMA(aligned_addr)->second.Contains(aligned_addr, 1)) {
        return ORBIS_KERNEL_ERROR_ENOMEM;
    }
    const auto mapping_mutation = mapping_generation.BeginMutation();
    auto it = FindVMA(aligned_addr);""")
    replace(memory, "\n}\n\ns32 MemoryManager::GetDirectMemoryType", "\n    return ORBIS_OK;\n}\n\ns32 MemoryManager::GetDirectMemoryType")
    replace("core/memory.h", "    void NameVirtualRange(", "    s32 NameVirtualRange(")
    replace("core/libraries/kernel/memory.cpp", """    memory->NameVirtualRange(std::bit_cast<VAddr>(addr), len, name);
    return ORBIS_OK;""", """    return memory->NameVirtualRange(std::bit_cast<VAddr>(addr), len, name);""")
    replace("core/libraries/kernel/memory.cpp", """    memory->NameVirtualRange(std::bit_cast<VAddr>(addr), len, "");
    return ORBIS_OK;""", """    return memory->NameVirtualRange(std::bit_cast<VAddr>(addr), len, "");""")
    replace(memory, """    // Ensure the range to modify is valid
    std::scoped_lock lk{mutex, unmap_mutex};
    const auto mapping_mutation = mapping_generation.BeginMutation();
    ASSERT_MSG(IsValidMapping(addr, size), "Attempted to access invalid address {:#x}", addr);""",
            """    // Ensure the range to modify is valid
    std::scoped_lock lk{mutex, unmap_mutex};
    ASSERT_MSG(IsValidMapping(addr, size), "Attempted to access invalid address {:#x}", addr);
    if (BachataCompat::IsDriveclub(Common::ElfInfo::Instance().GameSerial())) {
        // Preserve GPU write tracking when protection is already identical.
        auto requested = prot;
        if (True(requested & MemoryProt::CpuWrite)) requested |= MemoryProt::CpuRead;
        const auto end = addr + size;
        auto cursor = addr;
        for (auto it = FindVMA(cursor); cursor < end && it != vma_map.end(); ++it) {
            const auto& area = it->second;
            if (!area.IsMapped() || area.base > cursor || area.prot != requested) break;
            cursor = area.base + area.size;
        }
        if (cursor >= end) return ORBIS_OK;
    }
    const auto mapping_mutation = mapping_generation.BeginMutation();""")

    # d887a330 / C37: an undefined descriptor word has no producer to mark.
    # A lane read can wrap a real descriptor source at more than one depth.
    discovery = "shader_recompiler/ir/passes/resource_discover_pass.cpp"
    replace(discovery, "static bool IsSharpSource", """static IR::Value UnwrapSharpLaneReads(IR::Value value) {
    while (auto* inst = value.TryInst()) {
        if (inst->GetOpcode() != IR::Opcode::ReadFirstLane) break;
        value = inst->Arg(0);
    }
    return value;
}

static bool IsSharpSource""")
    replace(discovery, """        if (!source) {
            continue;
        }
        ASSERT(IsSharpSource(source));""", """        if (!source || source->GetOpcode() == IR::Opcode::UndefU32) {
            continue;
        }
        ASSERT(IsSharpSource(source));""")
    replace(discovery, """        vsharp.dwords[i] = handle->Arg(i);
        if (auto* inst = vsharp.dwords[i].TryInst();
            inst && inst->GetOpcode() == IR::Opcode::ReadFirstLane) {
            vsharp.dwords[i] = inst->Arg(0);
        }""", """        vsharp.dwords[i] = UnwrapSharpLaneReads(handle->Arg(i));""")
    for src_var, dest, index in (("tsharp_low", "tsharp", "i"), ("tsharp_high", "tsharp", "i"),
                                 ("sampler", "ssharp", "i")):
        expr = f"{dest}.dwords[{dest}.num_dwords++] = "
        value = f"{src_var}->Arg({index})"
        replace(discovery, expr + value + ";", expr + f"UnwrapSharpLaneReads({value});")
    replace(discovery, "CheckStridePatchPattern(handle->Arg(1))", "CheckStridePatchPattern(vsharp.dwords[1])")
    replace(discovery, "        IR::Inst* source = sharp.dwords[i].TryInst();",
            "        IR::Inst* source = UnwrapSharpLaneReads(sharp.dwords[i]).TryInst();")

    # Both Daedalus ports use the on-chip control-point layout when bit 8
    # enables dynamic hull shaders.
    cache = "video_core/renderer_vulkan/vk_pipeline_cache.cpp"
    replace(cache, '#include "common/elf_info.h"',
            '#include "common/elf_info.h"\n#include "common/bachata_title_ids.h"')
    replace(cache, "    switch (regs.stage_enable.raw) {", """    auto guest_stages = regs.stage_enable.raw;
    if (static_cast<u32>(guest_stages) == 0x145) {
        const auto serial = Common::ElfInfo::Instance().GameSerial();
        if (BachataCompat::IsSpiderMan(serial) || BachataCompat::IsEldenRing(serial)) {
            guest_stages = AmdGpu::ShaderStageEnable::VgtStages::LsHs;
        }
    }
    switch (guest_stages) {""")
    replace(cache, 'LOG_WARNING(Render_Vulkan, "unimplemented shader stage {}", (u32)regs.stage_enable.raw);',
            'LOG_WARNING(Render_Vulkan, "unimplemented shader stage {}", static_cast<u32>(guest_stages));')

    get_set = "shader_recompiler/backend/spirv/emit_spirv_context_get_set.cpp"
    replace(get_set, "    case IR::Attribute::PackedHullInvocationInfo: {", """    case IR::Attribute::OffChipLdsBase:
        // The Vulkan tessellation stages exchange attributes as stage IO.
        return ctx.u32_zero_value;
    case IR::Attribute::PackedHullInvocationInfo: {""")

    exports = "shader_recompiler/frontend/translate/export.cpp"
    replace(exports, """    const IR::Attribute attrib{inst.control.exp.target};
    if (IR::IsMrt(attrib)) {""", """    const IR::Attribute attrib{inst.control.exp.target};
    // GCN's local shader supplies the hull stage via LDS. Its control-point
    // outputs are lowered by RingAccessElimination, not raster exports.
    if (info.hw_stage == HwStage::Local && IR::IsPosition(attrib)) {
        return;
    }
    if (IR::IsMrt(attrib)) {""")
    context = "shader_recompiler/backend/spirv/spirv_emit_context.cpp"
    replace(context, """    case SwStage::Vertex: {
        DefineVertexBlock();
        if (hw_stage == Shader::HwStage::Local) {""", """    case SwStage::Vertex: {
        if (hw_stage == Shader::HwStage::Local) {""")
    replace(context, """                Name(output_attr_array, "out_attrs");
            }
        } else {
            const bool needs_clip_distance_emulation =""", """                Name(output_attr_array, "out_attrs");
            }
        } else {
            DefineVertexBlock();
            const bool needs_clip_distance_emulation =""")

    platform = "video_core/renderer_vulkan/vk_platform.cpp"
    replace(platform, '#include "common/assert.h"',
            '#include "common/assert.h"\n#include "common/bachata_title_ids.h"\n'
            '#include "common/elf_info.h"')
    replace(platform, """        if (custom_requested) {
            if (has_dir && has_name && has_tmp) {""", """        if (custom_requested) {
            if (has_dir && has_name && has_tmp) {
                if (BachataCompat::IsEldenRing(Common::ElfInfo::Instance().GameSerial())) {
                    // Keep the driver's compiler error in the existing stderr
                    // capture as well as Android logcat, before loading Mesa.
                    setenv("MESA_LOG", "file,android", 0);
                }""")

    hull = "shader_recompiler/ir/passes/hull_shader_transform.cpp"
    replace(hull, '#include "common/assert.h"',
            '#include "common/assert.h"\n#include "common/bachata_title_ids.h"\n'
            '#include "common/elf_info.h"\n#include "core/memory.h"')
    replace(hull, """                    switch (runtime_info.sw.tcs.tess_type) {
                    case AmdGpu::TessellationType::Isoline:
                        ASSERT(gcn_factor_idx < 2);
                        return IR::PatchFactor(gcn_factor_idx);
                    case AmdGpu::TessellationType::Triangle:
                        ASSERT(gcn_factor_idx < 4);
                        if (gcn_factor_idx == 3) {
                            return IR::Patch::TessellationLodInteriorU;
                        }
                        return IR::PatchFactor(gcn_factor_idx);
                    case AmdGpu::TessellationType::Quad:
                        ASSERT(gcn_factor_idx < 6);
                        return IR::PatchFactor(gcn_factor_idx);
                    default:
                        UNREACHABLE();
                    }""", """                    switch (runtime_info.sw.tcs.tess_type) {
                    case AmdGpu::TessellationType::Isoline:
                        if (gcn_factor_idx < 2) return IR::PatchFactor(gcn_factor_idx);
                        break;
                    case AmdGpu::TessellationType::Triangle:
                        if (gcn_factor_idx < 3) return IR::PatchFactor(gcn_factor_idx);
                        if (gcn_factor_idx == 3) return IR::Patch::TessellationLodInteriorU;
                        break;
                    case AmdGpu::TessellationType::Quad:
                        if (gcn_factor_idx < 6) return IR::PatchFactor(gcn_factor_idx);
                        break;
                    default:
                        break;
                    }
                    return std::nullopt;""")
    replace(hull, "auto get_factor_attr = [&](u32 gcn_factor_idx) -> IR::Patch {",
            "auto get_factor_attr = [&](u32 gcn_factor_idx) -> std::optional<IR::Patch> {")
    replace(hull, "                    ir.SetPatch(get_factor_attr(gcn_factor_idx), GetValue(data));",
            """                    if (auto factor = get_factor_attr(gcn_factor_idx)) {
                        ir.SetPatch(*factor, GetValue(data));
                    }""")
    replace(hull, "                    ir.SetPatch(get_factor_attr(gcn_factor_idx + i), GetValue(inst->Arg(i)));",
            """                    if (auto factor = get_factor_attr(gcn_factor_idx + i)) {
                        ir.SetPatch(*factor, GetValue(inst->Arg(i)));
                    }""")

    replace(hull, "\n    ASSERT(info.tess_consts_dword_offset >= 0);\n\n    TessConstantUseWalker", """
    if (info.tess_consts_dword_offset < 0 && info.sw_stage == SwStage::TessellationEval &&
        BachataCompat::IsSpiderMan(Common::ElfInfo::Instance().GameSerial())) {
        // Native025 also discovers the real constant-buffer V# in domain
        // shaders that only use constants and never address LDS directly.
        auto* memory = Core::Memory::Instance();
        const u32 hull_stride = runtime_info.sw.tes.hs_output_cp_stride;
        std::optional<TessSharpLocation> candidate;
        bool ambiguous = false;
        bool reads_lds = false;
        for (IR::Block* block : program.blocks) {
            for (IR::Inst& inst : block->Instructions()) {
                switch (inst.GetOpcode()) {
                case IR::Opcode::LoadSharedU32:
                case IR::Opcode::LoadSharedU64:
                case IR::Opcode::WriteSharedU32:
                case IR::Opcode::WriteSharedU64:
                    reads_lds = true;
                    break;
                default:
                    break;
                }
                if (inst.GetOpcode() != IR::Opcode::ReadConstBuffer || !inst.Arg(1).IsImmediate() ||
                    inst.Arg(1).U32() > static_cast<u32>(TessConstantAttribute::FirstEdgeTessFactorIndex)) {
                    continue;
                }
                const auto sharp = FindTessConstantSharp(&inst);
                if (!sharp) continue;
                AmdGpu::Buffer descriptor{};
                const auto user_data = info.user_data;
                const auto offset = std::size_t(sharp->dword_off);
                const auto base = std::size_t(sharp->ptr_base);
                if (sharp->ptr_base == IR::ScalarReg::Max) {
                    if (offset > user_data.size() || user_data.size() - offset < sizeof(descriptor) / 4) {
                        continue;
                    }
                    std::memcpy(&descriptor, user_data.data() + offset, sizeof(descriptor));
                } else {
                    if (base + 1 >= user_data.size()) continue;
                    const VAddr pointer = (VAddr(user_data[base + 1] & 0xffff) << 32) | user_data[base];
                    if (!pointer || !memory->TryReadBacking(pointer + offset * sizeof(u32),
                                                           &descriptor, sizeof(descriptor))) {
                        continue;
                    }
                }
                TessellationDataConstantBuffer constants{};
                if (!descriptor.Valid() || descriptor.GetSize() < sizeof(constants) ||
                    (descriptor.GetSize() != sizeof(constants) && hull_stride == 0) ||
                    !memory->TryReadBacking(descriptor.base_address, &constants, sizeof(constants)) ||
                    (hull_stride && constants.hs_cp_stride != hull_stride) ||
                    constants.hs_cp_stride == 0 || constants.hs_cp_stride % sizeof(u32) != 0 ||
                    constants.hs_cp_stride > 32 * 4 * sizeof(u32)) {
                    continue;
                }
                if (candidate && (candidate->ptr_base != sharp->ptr_base ||
                                  candidate->dword_off != sharp->dword_off)) {
                    ambiguous = true;
                }
                candidate = sharp;
                tess_constants = constants;
            }
        }
        if (candidate && !ambiguous) {
            info.tess_consts_ptr_base = candidate->ptr_base;
            info.tess_consts_dword_offset = static_cast<s32>(candidate->dword_off);
            runtime_info.InitFromTessConstants(tess_constants);
        } else if (!reads_lds && hull_stride != 0) {
            // A domain shader without LDS accesses still declares the same
            // control-point interface as its live hull stage.
            return;
        }
    }
    ASSERT_MSG(info.tess_consts_dword_offset >= 0, "Missing tessellation constants for shader {:#x}",
               info.pgm_hash);

    TessConstantUseWalker""")

    replace(cache, """    case SwStage::TessellationEval: {
        info.sw.tes.tess_type = regs.tess_config.type;""", """    case SwStage::TessellationEval: {
        if (BachataCompat::IsSpiderMan(Common::ElfInfo::Instance().GameSerial())) {
            const auto* hull = infos[u32(SwStage::TessellationControl)];
            if (hull && hull->tess_consts_dword_offset >= 0) {
                Shader::TessellationDataConstantBuffer constants{};
                hull->ReadTessConstantBuffer(constants);
                info.InitFromTessConstants(constants);
            }
        }
        info.sw.tes.tess_type = regs.tess_config.type;""")
    replace("shader_recompiler/specialization.h",
            """        if (info->sw_stage == SwStage::TessellationControl ||
            info->sw_stage == SwStage::TessellationEval) {""",
            """        if (info->sw_stage == SwStage::TessellationControl ||
            (info->sw_stage == SwStage::TessellationEval && info->tess_consts_dword_offset >= 0)) {""")
    recompiler = "shader_recompiler/recompiler.cpp"
    replace(recompiler, """    Shader::Optimization::ReadLaneEliminationPass(program);
    if (info.sw_stage == SwStage::TessellationControl) {""",
            """    const bool defer_lane_elimination =
        (info.sw_stage == SwStage::TessellationControl || info.sw_stage == SwStage::TessellationEval) &&
        BachataCompat::IsSpiderMan(Common::ElfInfo::Instance().GameSerial());
    if (!defer_lane_elimination) Shader::Optimization::ReadLaneEliminationPass(program);
    if (info.sw_stage == SwStage::TessellationControl) {""")
    replace(recompiler, "    Shader::Optimization::RingAccessElimination(program, runtime_info);",
            """    Shader::Optimization::RingAccessElimination(program, runtime_info);
    if (defer_lane_elimination) Shader::Optimization::ReadLaneEliminationPass(program);""")
    replace(recompiler, '#include "common/elf_info.h"',
            '#include "common/bachata_title_ids.h"\n#include "common/elf_info.h"')

    # Stored modules compiled before the descriptor and tessellation changes
    # must be rebuilt once. Native pipeline stable-key format is unchanged.
    replace("video_core/renderer_vulkan/vk_pipeline_serialization.cpp",
            "static constexpr u32 ShaderBinaryVersion = 344u;",
            "static constexpr u32 ShaderBinaryVersion = 345u;")
