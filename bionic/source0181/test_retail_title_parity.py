"""Exercise the retail VM hint and historical shader contracts from effective source."""
import argparse
from pathlib import Path
import subprocess
import tempfile

from test_pending_poll import function
from test_three_port_regressions import verify


def verify_draws(pipeline):
    batch = function(pipeline, "struct PipelineCache::PreparationBatch {")
    activate = function(pipeline, "void PipelineCache::ActivateRetailDraw(")
    finish = function(pipeline, "void PipelineCache::FinishRetailSubmission(")
    program = r"""
#include <atomic>
#include <cassert>
#include <map>
#include <memory>
#include <mutex>
#include <vector>
using u32 = unsigned;
using u64 = unsigned long long;
struct PipelineCache {
    struct PreparedDraw { size_t offset; u64 checksum; };
    struct PreparationBatch;
    std::shared_ptr<const PreparedDraw> active_retail_draw;
    void ActivateRetailDraw(const std::shared_ptr<PreparationBatch>&,size_t,u64);
    void FinishRetailSubmission(const std::shared_ptr<PreparationBatch>&);
};
@BATCH@;
@ACTIVATE@
@FINISH@
int main() {
    PipelineCache cache;
    auto b=std::make_shared<PipelineCache::PreparationBatch>();
    b->words.resize(1024);
    for(size_t i=0;i<256;++i) {
        const auto offset=((i*71)%256)*4;
        b->ready.emplace(offset,std::make_shared<PipelineCache::PreparedDraw>(offset,offset+1));
    }
    for(size_t i=0;i<800;i+=3) {
        cache.ActivateRetailDraw(b,i,i+1);
        assert(bool(cache.active_retail_draw)==(i%4==0));
        if(cache.active_retail_draw) assert(cache.active_retail_draw->offset==i);
        assert(b->consumed.load()==i+1 && b->ready.size()==255-i/4);
    }
    cache.ActivateRetailDraw(b,800,801+1);
    assert(!cache.active_retail_draw);
    cache.FinishRetailSubmission(b);
    assert(b->ready.empty() && b->consumed.load()==1024);
    cache.ActivateRetailDraw({},0,0);
    assert(!cache.active_retail_draw);
}
"""
    with tempfile.TemporaryDirectory() as tmp:
        binary = Path(tmp) / "draws"
        subprocess.run(["c++", "-std=c++20", "-Wall", "-Wextra", "-Werror", "-x", "c++",
                        "-", "-o", str(binary)], check=True, text=True,
                       input=program.replace("@BATCH@", batch).replace("@ACTIVATE@", activate)
                                    .replace("@FINISH@", finish))
        subprocess.run([str(binary)], check=True)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--source", type=Path, required=True)
    src = (cli.parse_args().source / "src").resolve()
    verify(src)
    from test_shared_port_runtime import check_runtime
    check_runtime(src)
    from test_retail_specific import check_specific
    check_specific(src)
    from test_profile_gaps import check_gaps
    check_gaps(src)
    from test_retail_shadow import check_shadow
    check_shadow(src)
    from test_linked_retail import check_linked
    check_linked(src)
    discovery = (src / "shader_recompiler/ir/passes/resource_discover_pass.cpp").read_text()
    memory = (src / "core/memory.cpp").read_text()
    kernel = (src / "core/libraries/kernel/memory.cpp").read_text()
    hull = (src / "shader_recompiler/ir/passes/hull_shader_transform.cpp").read_text()
    pipeline = (src / "video_core/renderer_vulkan/vk_pipeline_cache.cpp").read_text()
    verify_draws(pipeline)
    from test_retail_pipeline import verify_pipeline
    verify_pipeline(pipeline)
    from test_retail_inputs import verify_inputs
    verify_inputs(src)
    assert "BachataCompat::IsRetailPort(" in function(pipeline, "bool RetailPrepTitle()")
    assert "ordered ? rasterizer->GetPipelineCache().RetailWorkers()" in (src / "video_core/amdgpu/liverpool.cpp").read_text()
    mutex = (src / "core/libraries/kernel/threads/mutex.cpp").read_text()
    assert 'LIB_FUNCTION("tn3VlD0hG60", "libkernel", 1, "libkernel", ORBIS(posix_pthread_mutex_unlock));' in mutex
    liverpool = (src / "video_core/amdgpu/liverpool.cpp").read_text()
    graphics_commands = function(liverpool, "Liverpool::Task Liverpool::ProcessGraphics(")
    assert "const bool port_registers = BachataCompat::IsRetailPort(" in graphics_commands
    assert "if (port_registers && !apply_port_registers(packet))" in graphics_commands
    prepare = graphics_commands.index("PrepareRetailSubmission(dcb,regs)")
    assert graphics_commands.index("OrderGuestRead(VAddr(dcb.data())") < prepare
    assert graphics_commands.index("while (!independent_pm4 && !RetireSpiderFence())") < prepare
    assert prepare < graphics_commands.index("ReadPm4Packet(dcb)")
    assert "first_packet = top_level && port_registers" in graphics_commands
    assert "owned_buffers, has_ce_commands, false);" in graphics_commands
    get_set = (src / "shader_recompiler/backend/spirv/emit_spirv_context_get_set.cpp").read_text()
    assert discovery.count("= UnwrapSharpLaneReads(") == 5
    assert "return memory->NameVirtualRange(std::bit_cast<VAddr>(addr), len, name);" in kernel
    assert "return ORBIS_KERNEL_ERROR_ENOMEM;" in function(memory, "s32 MemoryManager::NameVirtualRange(")
    assert "case IR::Attribute::OffChipLdsBase:" in function(get_set, "Id EmitGetAttributeU32(")
    code = (src / "shader_recompiler/frontend/translate/export.cpp").read_text()
    export = function(code, "void Translator::EmitExport(")
    assert export.index("HwStage::Local && IR::IsPosition(attrib)") < export.index("IR::ExportPosition(")
    code = (src / "shader_recompiler/backend/spirv/spirv_emit_context.cpp").read_text()
    output = function(code, "void EmitContext::DefineOutputs(")
    local = function(output, "if (hw_stage == Shader::HwStage::Local)")
    assert 'Name(output_attr_array, "out_attrs");' in local and 'DefineVertexBlock();' not in local
    code = (src / "video_core/renderer_vulkan/vk_platform.cpp").read_text()
    assert code.index('setenv("MESA_LOG", "file,android", 0)') < code.index('custom_loader = open_custom()')
    preprocess = function(hull, "void TessellationPreprocess(")
    assert "!ambiguous" in preprocess
    assert "!reads_lds && hull_stride != 0" in preprocess
    assert "constants.hs_cp_stride != hull_stride" in preprocess
    assert "hull->ReadTessConstantBuffer(constants);" in pipeline
    assert 'ShaderBinaryVersion = 347u;' in (
        src / "video_core/renderer_vulkan/vk_pipeline_serialization.cpp").read_text()

    start = memory.index("        constexpr VAddr ps4_flexible_base")
    stop = memory.index("        const VAddr requested = virtual_addr;", start)
    program = r'''
#include <array>
#include <cassert>
#include <cstdint>
#include <initializer_list>
#include <optional>
#include <string_view>
#include "common/bachata_title_ids.h"

using VAddr = std::uint64_t;
using u32 = std::uint32_t;
using s32 = std::int32_t;
using std::size_t;
#define ASSERT assert
#define PS4_SYSV_ABI
constexpr int POSIX_EINVAL = 22;
constexpr int POSIX_EPERM = 1;
struct PthreadMutex {
    int calls{};
    int Unlock() { ++calls; return 0; }
};
using PthreadMutexT = PthreadMutex*;
#define THR_MUTEX_DESTROYED reinterpret_cast<PthreadMutex*>(2)
@MUTEX_UNLOCK@
template<class... Args> void Ignore(Args&&...) {}
#define LOG_INFO(category,...) Ignore(__VA_ARGS__)
namespace Common {
struct ElfInfo {
    static ElfInfo& Instance() { static ElfInfo instance; return instance; }
    std::string_view GameSerial() const { return serial; }
    std::string_view serial;
};
}
enum class VMAType {Direct, Flexible};
VAddr MapHint(std::string_view serial, VMAType type, VAddr virtual_addr) {
    Common::ElfInfo::Instance().serial = serial;
    @HINT@
    return virtual_addr;
}
namespace IR {
enum class Opcode { Immediate, ReadFirstLane, UndefU32, ReadConstBuffer, GetUserData, ReadConst };
struct Inst;
struct Value { Inst* instruction{}; Inst* TryInst() const { return instruction; } };
struct BufferInstInfo { struct { unsigned value{}; void Assign(unsigned v) { value = v; } } sharp_source; };
struct Inst {
    Opcode opcode;
    Value input{};
    BufferInstInfo flags{};
    Opcode GetOpcode() const { return opcode; }
    Value Arg(unsigned n) const { assert(n == 0); return input; }
    template<class T> T Flags() const { return flags; }
    void SetFlags(BufferInstInfo value) { flags = value; }
};
enum class Patch : unsigned { TessellationLodInteriorU = 4 };
constexpr Patch PatchFactor(unsigned i) { return static_cast<Patch>(i); }
}
struct SharpReference { unsigned num_dwords; std::array<IR::Value,4> dwords; };
@UNWRAP@
@SOURCE@
@MARK@

namespace AmdGpu {
struct ShaderStageEnable { enum class VgtStages : u32 { Vs = 0, LsHs = 0x45 }; };
enum class TessellationType : u32 {Isoline, Triangle, Quad};
}
u32 NormalizeStages(std::string_view serial, u32 stages) {
    Common::ElfInfo::Instance().serial = serial;
    const struct { struct { AmdGpu::ShaderStageEnable::VgtStages raw; } stage_enable; }
        regs{{static_cast<AmdGpu::ShaderStageEnable::VgtStages>(stages)}};
    @STAGES@
    return static_cast<u32>(guest_stages);
}
std::optional<IR::Patch> Factor(AmdGpu::TessellationType type, u32 index) {
    const struct { struct { struct { AmdGpu::TessellationType tess_type; } tcs; } sw; }
        runtime_info{{{type}}};
    @FACTOR@;
    return get_factor_attr(index);
}
int main() {
    for (auto serial : {"CUSA00003", "CUSA00093", "CUSA02299", "CUSA02999", "CUSA18723", "CUSA28527"}) {
        assert(BachataCompat::IsRetailPort(serial));
    }
    for (auto serial : {"CUSA00552", "CUSA00557", "CUSA00785", "CUSA08809", "CUSA08034", "CUSA00004", ""}) {
        assert(!BachataCompat::IsRetailPort(serial));
    }

    for (auto serial : {"CUSA00003", "CUSA00093"}) {
        assert(MapHint(serial, VMAType::Flexible, 0xf000000000ULL) == 0x3000000000ULL);
        assert(MapHint(serial, VMAType::Flexible, 0xfbffffc000ULL) == 0x3bffffc000ULL);
        assert(MapHint(serial, VMAType::Flexible, 0xfc00000000ULL) == 0xfc00000000ULL);
        assert(MapHint(serial, VMAType::Direct, 0x5000000000ULL) == 0x5000000000ULL);
        assert(MapHint(serial, VMAType::Direct, 0xf000000000ULL) == 0xf000000000ULL);
    }
    assert(MapHint("CUSA00785", VMAType::Flexible, 0xf000000000ULL) == 0xf000000000ULL);

    using enum IR::Opcode;
    IR::Inst undefined{UndefU32}, cb{ReadConstBuffer}, ud{GetUserData};
    IR::Inst a{ReadFirstLane, {&cb}}, b{ReadFirstLane, {&a}}, c{ReadFirstLane, {&undefined}};
    const SharpReference sharp{4, {{{&b}, {&c}, {&ud}, {}}}};
    assert(UnwrapSharpLaneReads({&b}).TryInst() == &cb);
    assert(UnwrapSharpLaneReads({&c}).TryInst() == &undefined);
    MarkReadConstBufferSharpSources(sharp);
    assert(cb.flags.sharp_source.value == 1 && !ud.flags.sharp_source.value);
    assert(!undefined.flags.sharp_source.value && !b.flags.sharp_source.value);
    assert(sharp.dwords[1].TryInst() == &c);

    for (auto serial : {"CUSA02299", "CUSA02999", "CUSA11993", "CUSA18723", "CUSA28527"}) {
        assert(NormalizeStages(serial, 0x145) == 0x45);
        assert(NormalizeStages(serial, 0x45) == 0x45);
        assert(NormalizeStages(serial, 0x1ff) == 0x1ff);
    }
    assert(NormalizeStages("CUSA00785", 0x145) == 0x145);
    assert(NormalizeStages("CUSA00093", 0x145) == 0x145);
    assert(posix_pthread_mutex_unlock(nullptr) == POSIX_EINVAL);
    PthreadMutexT handle{};
    assert(posix_pthread_mutex_unlock(&handle) == POSIX_EPERM);
    handle = THR_MUTEX_DESTROYED;
    assert(posix_pthread_mutex_unlock(&handle) == POSIX_EINVAL);
    PthreadMutex live;
    handle = &live;
    assert(posix_pthread_mutex_unlock(&handle) == 0 && live.calls == 1);
    using T = AmdGpu::TessellationType;
    for (unsigned i = 0; i < 9; ++i) {
        assert(Factor(T::Isoline, i).has_value() == (i < 2));
        assert(Factor(T::Triangle, i).has_value() == (i < 4));
        assert(Factor(T::Quad, i).has_value() == (i < 6));
    }
    assert(Factor(T::Triangle, 3) == IR::Patch::TessellationLodInteriorU);
}
'''
    for name, fragment in {
        "HINT": memory[start:stop],
        "UNWRAP": function(discovery, "static IR::Value UnwrapSharpLaneReads("),
        "SOURCE": function(discovery, "static bool IsSharpSource("),
        "MARK": function(discovery, "void MarkReadConstBufferSharpSources("),
        "MUTEX_UNLOCK": function(mutex, "s32 PS4_SYSV_ABI posix_pthread_mutex_unlock("),
        "STAGES": pipeline[pipeline.index("    auto guest_stages = regs.stage_enable.raw;"):
                           pipeline.index("    switch (guest_stages) {")],
        "FACTOR": function(hull, "auto get_factor_attr ="),
    }.items():
        program = program.replace(f"@{name}@", fragment)
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp) / "retail.cpp"
        executable = Path(tmp) / "retail"
        source.write_text(program)
        subprocess.run(["c++", "-std=c++20", "-Wall", "-Wextra", "-Werror", "-I", str(src),
                        str(source), "-o", str(executable)], check=True)
        subprocess.run([str(executable)], check=True)
    print("BACHATA_RETAIL_PORT_PARITY_PASS: flexible hints, nested lane and Undef descriptors, real hull stage and factor bounds")


if __name__ == "__main__":
    main()
