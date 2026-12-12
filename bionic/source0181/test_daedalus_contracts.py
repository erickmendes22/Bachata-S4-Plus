"""Exercise Daedalus distance packing, PM4 decoding and readback decisions."""
import argparse
from pathlib import Path
import subprocess
import tempfile

from test_pending_poll import function


def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--source", type=Path, required=True)
    src = (cli.parse_args().source / "src").resolve()
    shader = (src / "shader_recompiler/backend/spirv/distance_outputs.h").read_text()
    packing = shader[shader.index("struct DistanceOutputs"):shader.index("inline Sirit::Id")]
    pm4 = (src / "video_core/amdgpu/pm4_stream.h").read_text()
    decoder = pm4[pm4.index("constexpr u32 Pm4PacketDwords"):pm4.index("} // namespace AmdGpu")]
    header = (src / "video_core/amdgpu/liverpool.h").read_text()
    registers = function(header, "enum ContextRegs : u32")
    liverpool = (src / "video_core/amdgpu/liverpool.cpp").read_text()
    gfx = function(liverpool, "Liverpool::Task Liverpool::ProcessGraphics(")
    assert "ClearType0ExtentHints<ContextRegs>(first, end" in gfx
    assert "owned_buffers, has_ce_commands" in gfx
    assert "const auto packet = ReadPm4Packet(dcb)" in gfx
    assert "if (count <= 1)" in gfx
    vk = src / "video_core/renderer_vulkan"
    rasterizer = (vk / "vk_rasterizer.cpp").read_text()
    dispatch = function(rasterizer, "void Rasterizer::DispatchDirect(")
    assert dispatch.index("SpiderOverlapEnabled() && liverpool->OnDrawThread()") < \
        dispatch.index("scheduler.RenderingActive()") < dispatch.index("BindResources(pipeline)")
    assert dispatch.index("cmdbuf.dispatch(") < dispatch.rindex("ResetBindings(true);")
    assert dispatch.rindex("ResetBindings(true);") < dispatch.index("TryOverlapSpiderReadback(")
    assert dispatch.index("if (overlap_enabled)", dispatch.rindex("ResetBindings(true);")) < \
        dispatch.index("TryOverlapSpiderReadback(")
    download = function((vk / "vk_runtime.cpp").read_text(), "void Runtime::DownloadImage(")
    assert "keep_general_layout && !src->info.props.is_tiled" in download
    assert "src->backing->subresource_states.empty()" in download
    assert "src->backing->state.layout == vk::ImageLayout::eGeneral" in download
    assert download.index("Transit(src, layout") < download.index("FlushBarriers()") < \
        download.index("copyImageToBuffer(src->GetImage(), layout")
    textures = (src / "video_core/texture_cache/texture_cache.cpp").read_text()
    assert "std::span{&region, 1}, true" in function(textures, "void TextureCache::PrepareSpiderSceneReadback(")
    assert "std::span{&region, 1}, spider" in function(textures, "void TextureCache::ProcessDownloadImages(")

    code = r'''
#include <algorithm>
#include <array>
#include <bit>
#include <cassert>
#include <span>
#include "common/types.h"
#include "video_core/renderer_vulkan/vk_readback_overlap.h"

@PACKING@

struct Regs { static constexpr u32 ContextRegWordOffset = 0xa000; };
struct Liverpool { @CONTEXT_REGS@; };
constexpr u32 NUM_COLOR_BUFFERS = 8;
@DECODER@

int main() {
    for (u32 c = 0; c < 256; ++c) {
        for (u32 u = 0; u < 256; ++u) {
            const auto packed = PackDistanceOutputs(c, u, 5, 4, 7);
            assert((packed.clip & ~c) == 0 && (packed.cull & ~u) == 0);
            assert(std::popcount(packed.clip) <= 5 && std::popcount(packed.cull) <= 4);
            assert(std::popcount(packed.clip) + std::popcount(packed.cull) <= 7);
        }
    }
    constexpr auto mixed = PackDistanceOutputs(0x91, 0x6e, 8, 8, 8);
    static_assert(PackedDistanceIndex(mixed.clip, 7) == 2);
    static_assert(PackedDistanceIndex(mixed.cull, 6) == 4);
    static_assert(PackDistanceOutputs(0x84, 0x22, 8, 0, 8).cull == 0);

    constexpr std::array<u32, 7> commands{
        0x0001a010, 0x1234, 0x5678, 0x80000000,
        0xc0001000, 0x4321, 0xffff1000,
    };
    const auto words = std::span<const u32>{commands};
    auto packet = ReadPm4Packet(words);
    assert(Pm4Type0Base(packet[0]) == 0xa010 && packet.size() == 3);
    assert(ReadPm4Packet(words.subspan(3)).size() == 1);
    assert(ReadPm4Packet(words.subspan(4)).size() == 2);
    assert(ReadPm4Packet(words.last(1)).size() == 1);
    assert(ReadPm4Packet(words.first(2)).empty());
    constexpr std::array<u32, 1> invalid_packet{0x40000000};
    assert(ReadPm4Packet(invalid_packet).empty());
    struct Hint { u32 raw = 1; };
    std::array<Hint, 8> colors;
    Hint depth;
    ClearType0ExtentHints<Liverpool::ContextRegs>(0xa00f, 0xa011, colors, depth);
    assert(depth.raw == 0 && colors[0].raw == 1);
    const u32 cmask1 = Liverpool::CbColor0Cmask + Liverpool::CbColor1Base - Liverpool::CbColor0Base;
    ClearType0ExtentHints<Liverpool::ContextRegs>(cmask1, cmask1 + 1, colors, depth);
    assert(colors[1].raw == 0 && colors[2].raw == 1);

    using Vulkan::ReadbackOverlap;
    assert(ReadbackOverlap::IsSceneDispatch(0x8833b881, 20, 12, 1));
    assert(!ReadbackOverlap::IsSceneDispatch(0x8833b881, 20, 11, 1));
    assert(!ReadbackOverlap::CanQueuePrefix(10, 8, false));
    assert(ReadbackOverlap::CanQueuePrefix(10, 8, true));
    ReadbackOverlap overlap;
    constexpr u64 shader = 0x8833b881;
    const auto draw = [&](u32 count) { for (u32 i = 0; i < count; ++i) overlap.DrawRecorded(); };
    draw(576);
    assert(!overlap.CanSubmit(shader, 1));
    draw(384);
    overlap.ReadbackBoundary(1, true);
    overlap.Submitted();
    draw(576);
    assert(overlap.CanSubmit(shader, 2));
    overlap.Split(2);
    assert(!overlap.CanSubmit(shader, 2));

    ReadbackOverlap warmup;
    const auto flip = [&](u32 count) {
        for (u32 i = 0; i < count; ++i) warmup.DrawRecorded();
        warmup.GuestFlip();
    };
    for (u32 i = 0; i < 239; ++i) flip(256);
    assert(warmup.GuestFrame() == 239 && !warmup.CanStageSceneCopy());
    flip(256);
    flip(256);
    flip(255);
    for (u32 i = 0; i < 3; ++i) flip(256);
    assert(!warmup.CanStageSceneCopy());
    flip(256);
    assert(warmup.CanStageSceneCopy());
    flip(0);
    assert(warmup.CanStageSceneCopy());
}
'''
    code = (code.replace("@PACKING@", packing).replace("@DECODER@", decoder)
            .replace("@CONTEXT_REGS@", registers))
    with tempfile.TemporaryDirectory() as tmp:
        binary = Path(tmp) / "daedalus_contracts"
        subprocess.run(["c++", "-std=c++23", "-Wall", "-Wextra", "-Werror", "-I", str(src),
                        "-x", "c++", "-", "-o", str(binary)], input=code, text=True, check=True)
        subprocess.run([str(binary)], check=True)
    print("BACHATA_DAEDALUS_DISTANCE_PM4_READBACK_PASS")


if __name__ == "__main__":
    main()
