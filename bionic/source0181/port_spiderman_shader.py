"""Port Daedalus Spider-Man's verified BC6 encoder specialization."""
from pathlib import Path


def apply(root: Path) -> None:
    src = root / "src"

    def edit(file: str, old: str, new: str) -> None:
        path = src / file
        text = path.read_text()
        if text.count(old) != 1:
            raise ValueError(f"Spider-Man BC6 anchor changed in {file}: {old[:90]!r}")
        path.write_text(text.replace(old, new))

    (src / "shader_recompiler/spider_man_bc6.h").write_text(BC6_HEADER)
    cache = "video_core/renderer_vulkan/vk_pipeline_cache.cpp"
    edit(cache, '#include <ranges>',
         '#include <cstdlib>\n#include <ranges>\n#include <xxhash.h>')
    edit(cache, '#include "shader_recompiler/runtime_info.h"',
         '#include "shader_recompiler/runtime_info.h"\n#include "shader_recompiler/spider_man_bc6.h"')
    edit(cache, "constexpr static auto SpirvVersion1_6 = 0x00010600U;",
         "constexpr static auto SpirvVersion1_6 = 0x00010600U;\n\n" + BC6_TRANSFORM)
    edit(cache, "    const auto cs_params = AmdGpu::GetParams(cs_pgm);",
         """    auto cs_params = AmdGpu::GetParams(cs_pgm);
    if (cs_params.hash == Shader::SpiderManBc6Hash && !EmulatorSettings.IsPatchShaders() &&
        BachataCompat::IsSpiderMan(Common::ElfInfo::Instance().GameSerial())) {
        static const bool enabled = [] {
            const auto* value = std::getenv("BB_SPIDERMAN_BC6_ADAPTIVE");
            return !value || value[0] != '0';
        }();
        if (enabled && IsSpiderManBc6Encoder(cs_params.code)) {
            cs_params.hash = Shader::SpiderManBc6AdaptiveHash;
        }
    }""")
    edit(cache, '    DumpShader(code, info.pgm_hash, info.hw_stage, perm_idx, "bin");\n\n    // Capture guest-facing inputs',
         '''    std::vector<u32> tuned_code;
    if (info.pgm_hash == Shader::SpiderManBc6AdaptiveHash && IsSpiderManBc6Encoder(code)) {
        tuned_code = TuneSpiderManBc6(code);
    }
    const auto translated_code = tuned_code.empty() ? code : std::span<const u32>{tuned_code};
    DumpShader(translated_code, info.pgm_hash, info.hw_stage, perm_idx, "bin");

    // Capture guest-facing inputs''')
    edit(cache, "return Shader::TranslateProgram(code, pools, info, runtime_info, profile, [&] {",
         "return Shader::TranslateProgram(translated_code, pools, info, runtime_info, profile, [&] {")

    alu = "shader_recompiler/frontend/translate/vector_alu.cpp"
    edit(alu, '#include "shader_recompiler/profile.h"',
         '#include "shader_recompiler/profile.h"\n#include "shader_recompiler/spider_man_bc6.h"')
    edit(alu, """    IR::U32 src_val = ir.GetVectorReg<IR::U32>(IR::VectorReg::V0);
    for (u32 i = src_vgprno; i < runtime_info.props.num_allocated_vgprs; i++) {""",
         """    IR::U32 src_val = ir.GetVectorReg<IR::U32>(IR::VectorReg::V0);
    u32 end = runtime_info.props.num_allocated_vgprs;
    u32 stride = 1;
    if (info.pgm_hash == SpiderManBc6AdaptiveHash) {
        // Sixteen texels, interleaved RGB at v0-v2 and indices at v48.
        if (src_vgprno < 3) {
            end = std::min(end, src_vgprno + 46);
            stride = 3;
        } else if (src_vgprno == 48) {
            end = std::min(end, src_vgprno + 16);
        }
    }
    for (u32 i = src_vgprno; i < end; i += stride) {""")


BC6_HEADER = r'''// SPDX-License-Identifier: GPL-2.0-or-later

#pragma once

#include "common/types.h"

namespace Shader {

constexpr u64 SpiderManBc6Hash = 0x871a'c0b7;
// Use a distinct cache key when specializing relative VGPR reads.
constexpr u64 SpiderManBc6AdaptiveHash = 0xbc68'0c2e'871a'c0b7;

} // namespace Shader
'''

BC6_TRANSFORM = r'''namespace {
constexpr size_t SpiderManBc6LoopTail = 0x3334 / sizeof(u32);

bool IsSpiderManBc6Encoder(std::span<const u32> code) {
    // The fix relocates two relative branches in this particular program.
    return code.size_bytes() == 0x3370 &&
           XXH3_64bits(code.data(), code.size_bytes()) == 0xad575aef532dfa0b;
}

std::vector<u32> TuneSpiderManBc6(std::span<const u32> code) {
    ASSERT(IsSpiderManBc6Encoder(code));
    // A wave can leave at partitions 8, 12 or 24 when all its active lanes
    // meet the same squared log error threshold. Keep the best encoded block.
    constexpr std::array<u32, 18> tail = {
        0x7e600281, // v_mov_b32 v48, 1 (the original valid-output flag)
        0xbf068822, // s_cmp_eq_u32 s34, 8
        0xbf840003, // s_cbranch_scc0 to the next checkpoint
        0x7c02e6ff, // v_cmp_lt_f32 vcc, 0.01, v115 (best candidate error)
        0x3c23d70a, // 0.01f
        0xbf86000c, // s_cbranch_vccz out of the loop
        0xbf068c22, // s_cmp_eq_u32 s34, 12
        0xbf840003,
        0x7c02e6ff,
        0x3c23d70a,
        0xbf860007,
        0xbf069822, // s_cmp_eq_u32 s34, 24
        0xbf840003,
        0x7c02e6ff,
        0x3c23d70a,
        0xbf860002,
        0xbf0aa022, // s_cmp_lt_u32 s34, 32
        0xbf85fa11, // s_cbranch_scc1 back to the loop, moved forward 15 dwords
    };
    std::vector<u32> tuned;
    tuned.reserve(code.size() + tail.size() - 3);
    tuned.insert(tuned.end(), code.begin(), code.begin() + SpiderManBc6LoopTail);
    tuned[0x64 / sizeof(u32)] = 0xbf880cc5; // initial execz skips the longer loop tail
    tuned.insert(tuned.end(), tail.begin(), tail.end());
    tuned.insert(tuned.end(), code.begin() + SpiderManBc6LoopTail + 3, code.end());
    return tuned;
}
} // namespace'''
