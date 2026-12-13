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
    assert "std::span{&region, 1}, true" in function(textures, "std::optional<u64> TextureCache::StageSpiderSceneCopy(")
    batch = function(textures, "void TextureCache::ProcessSpiderLinearDownloads(")
    assert "std::span{&region, 1}, true" in batch
    assert "ProcessSpiderLinearDownloads();" in function(textures, "void TextureCache::ProcessDownloadImages(")
    assert "QueueOrPublishSpiderFence" in gfx and "while (!RetireSpiderFence())" in gfx
    assert gfx.index("IsCopiedSpiderFenceCommand(dcb, copied)") < gfx.index("ReadPm4Packet(dcb)")
    decode = gfx[gfx.index("const bool owned_pm4"):gfx.index("switch (type)")]
    assert decode.index("if (!owned_pm4)") < decode.index("DrainDrawQueue();") < \
        decode.index("RetireSpiderFence()") < decode.index("ReadPm4Packet(dcb)")
    assert decode.index("OrderGuestRead(") < decode.index("IndependentSpiderCommands(") < decode.index("ReadPm4Packet(dcb)")
    assert "!spider_fence.label.interrupt" in decode
    use = decode[decode.index("if ((owned_pm4 || independent_pm4) && !CanDecodeBeforeSpiderFence"):]
    assert use.index("RetireSpiderFence()") < use.index("if (independent_pm4) continue;")
    assert use.index("DrainDrawQueue();") < use.index("PendingSpiderFenceSatisfies") < \
        use.index("RetireSpiderFence()")
    assert "RetireSpiderFence(true);" in function(liverpool, "void Liverpool::ProcessCommands(")
    assert "while (!RetireSpiderFence())" in function(liverpool, "Liverpool::Task Liverpool::ProcessCompute(")
    eos = gfx.split("case PM4ItOpcode::EventWriteEos: {", 1)[1].split("break;", 1)[0]
    assert "Command::GdsStore" in eos and "}, allow_defer, label);" in eos
    assert "Command::SignalFence" in eos
    assert eos.index("rasterizer->OnFence()") < eos.index("event_eos->SignalFence")
    eop = gfx.split("case PM4ItOpcode::EventWriteEop: {", 1)[1].split("break;", 1)[0]
    assert eop.index("rasterizer->OnFence()") < eop.index("event_eop->SignalFence") < \
        eop.index("InterruptId::GfxEop")
    assert "data_sel == DataSelect::Data32Low" in eop and "data_sel == DataSelect::Data64" in eop
    fence = "\n".join(function(liverpool, name) for name in (
        "void Liverpool::QueueOrPublishSpiderFence(",
        "bool Liverpool::RetireSpiderFence(",
        "bool Liverpool::PendingSpiderFenceSatisfies(",
        "static bool CanDecodeBeforeSpiderFence(",
        "static bool IsCopiedSpiderFenceCommand(",
    ))
    cmds = (src / "video_core/amdgpu/pm4_cmds.h").read_text()
    wait = function(cmds, "struct PM4CmdWaitRegMem")
    predicate = function(wait, "bool TestValue(")
    threads = (src / "common/thread.cpp").read_text()
    affinity = "\n".join(function(threads, name) for name in (
        "bool IsPortRenderThread(", "cpu_set_t DefaultRenderMask(", "cpu_set_t ExplicitRenderMask(",
    ))
    apply = function(threads, "void ApplyDaedalusRenderAffinity(")
    assert "Libraries::Kernel::g_curthread" in apply
    assert "RetailHints::Current() == RetailHints::Profile::Off" in apply
    assert "BachataCompat::" not in threads and "GameSerial()" not in threads
    assert "RetailHints::Name(name);" in threads
    boot = (src/"emulator.cpp").read_text()
    assert (boot.index("RetailHints::Select({});") < boot.index('SetCurrentThreadName("shadPS4:Main")')
            < boot.index("game_info.game_serial = id;") < boot.index("RetailHints::Select(id);"))
    assert "ApplyDaedalusRenderAffinity(name);" in threads

    code = r'''
#include <algorithm>
#include <array>
#include <bit>
#include <cassert>
#include <charconv>
#include <cstdlib>
#include <functional>
#include <optional>
#include <sched.h>
#include <span>
#include <string_view>
#include <vector>
#include "common/types.h"
#include "common/alignment.h"
#include "video_core/renderer_vulkan/vk_readback_overlap.h"
#define ASSERT(condition) assert(condition)
#define UNREACHABLE() std::abort()

@PACKING@

struct Regs { static constexpr u32 ContextRegWordOffset = 0xa000; };
struct Liverpool { @CONTEXT_REGS@; };
constexpr u32 NUM_COLOR_BUFFERS = 8;
@DECODER@
@AFFINITY@

static void TestRenderAffinity() {
    cpu_set_t allowed{};
    for (unsigned int i = 0; i < 8; ++i) CPU_SET(i, &allowed);
    const auto g2 = DefaultRenderMask(allowed, {2000, 2000, 2000, 2600, 2600, 2600, 2600, 2900});
    assert(CPU_COUNT(&g2) == 5 && CPU_ISSET(3, &g2) && CPU_ISSET(7, &g2));
    const auto elite = DefaultRenderMask(allowed, {3500, 3500, 3500, 3500, 3500, 3500, 4400, 4400});
    assert(CPU_COUNT(&elite) == 0);
    const auto threshold = DefaultRenderMask(allowed, {3000, 4000});
    assert(CPU_COUNT(&threshold) == 0);
    const auto unknown = DefaultRenderMask(allowed, {});
    assert(CPU_COUNT(&unknown) == 0);
    CPU_CLR(3, &allowed);
    const auto explicit_mask = ExplicitRenderMask(allowed, "1,3-5,33");
    assert(CPU_COUNT(&explicit_mask) == 3 && CPU_ISSET(1, &explicit_mask) &&
           CPU_ISSET(4, &explicit_mask) && CPU_ISSET(5, &explicit_mask));
    for (const auto invalid : {"-1", "9-3", "10240", "2-3,", "2x"}) {
        const auto empty = ExplicitRenderMask(allowed, invalid);
        assert(CPU_COUNT(&empty) == 0);
    }
    assert(IsPortRenderThread("shadPS4:GpuCommandProcessor"));
    assert(IsPortRenderThread("shadPS4:GpuRecorder"));
    assert(IsPortRenderThread("shadPS4:SwapPresent"));
    assert(!IsPortRenderThread("Game:Main") && !IsPortRenderThread("shadPS4:Uffd"));
}

namespace vk {
enum class ImageAspectFlagBits { eColor, eDepth };
struct BufferImageCopy {
    u64 bufferOffset;
    u32 bufferRowLength, bufferImageHeight;
    struct { ImageAspectFlagBits aspect; u32 mip, first_layer, layers; } imageSubresource;
    struct { u32 width, height, depth; } imageExtent;
};
}
static bool ready;
struct Memory {
    static Memory* Instance() { static Memory instance; return &instance; }
    std::vector<std::pair<u64, u8>> writes;
    bool generation_ok = true;
    bool TryWriteBacking(u8* address, const u8* bytes, u64 size) {
        assert(ready && size && bytes[0] == bytes[size - 1]);
        writes.emplace_back(reinterpret_cast<u64>(address), bytes[0]);
        return true;
    }
    bool TryWriteBackingAtGeneration(u64 address, const u8* bytes, u64 size, u64) {
        return generation_ok && TryWriteBacking(reinterpret_cast<u8*>(address), bytes, size);
    }
};
namespace Core { using Memory = ::Memory; }
enum class MemoryType { HostCached };
struct Buffer { std::vector<u8> contents; };
struct StagingRef {
    Buffer* buffer{};
    u64 offset{}, size{};
    u8* mapped{};
    void Invalidate() const { assert(ready); }
};
struct StagingPool {
    Buffer buffer;
    std::vector<u64> sizes;
    u32 frees{};
    StagingRef Request(u64 bytes, MemoryType, u64 alignment, bool held) {
        assert(alignment == 16 && held && frees == sizes.size());
        ready = false;
        sizes.push_back(bytes);
        buffer.contents.assign(bytes + 32, 0);
        return {&buffer, 32, bytes, buffer.contents.data() + 32};
    }
    void FreeDeferred(StagingRef ref) {
        assert(ref.buffer && ready);
        if (ref.buffer == &buffer) ++frees;
    }
};
using ImageId = u32;
struct Image {
    struct Info {
        u64 guest_address{0x10000};
        struct { u32 width{3}, height{3}, depth{1}; } size;
        struct { u32 layers{1}; } resources;
        struct { bool is_depth{}; } props;
        u32 pitch{3}, num_bits{8};
        u64 guest_size{9};
    } info;
    struct Backing { u64 backing_uid{2}; } storage;
    Backing* backing{&storage};
    u64 image_uid{1};
    bool SafeToDownload() const { return true; }
};
static bool IsSpiderSceneReadbackImage(const Image&) { return true; }
struct Runtime {
    StagingPool pool;
    StagingPool& GetStagingPool() { return pool; }
    bool SpiderReadbackUnchanged(u64 id) const { return id == 2; }
    void DownloadImage(Image* image, Buffer* buffer, std::span<const vk::BufferImageCopy> copies,
                       bool preserve_layout) {
        assert(preserve_layout && copies.size() == 1 && !ready);
        auto offset = copies[0].bufferOffset;
        assert(offset % 16 == 0 && offset + image->info.guest_size <= buffer->contents.size());
        std::fill_n(buffer->contents.begin() + offset, image->info.guest_size,
                    static_cast<u8>(image->info.guest_address));
    }
};
struct TextureCache {
    struct { StagingRef staging; u64 image_uid, backing_uid, tick, mapping_generation; }
        spider_scene_readback{};
    struct Scheduler {
        u32 waited{}, finished{};
        void NoteSpiderReadback(bool scene) { assert(scene); }
        void Wait(u64 tick) { assert(tick == 9); ++waited; ready = true; }
        void Finish() { ++finished; ready = true; }
    } scheduler;
    Runtime runtime;
    std::vector<ImageId> download_images;
    std::array<Image, 65> slot_images;
    void ReleaseSpiderSceneReadback() { spider_scene_readback = {}; }
    void ProcessSpiderLinearDownloads();
};
@READBACK_BATCH@

namespace FenceFixture {
namespace Common { template <class T> using UniqueFunction = std::function<T()>; }
enum class PM4ItOpcode {
    SetConfigReg, SetContextReg, SetShReg, SetUconfigReg, WaitRegMem, DmaData, Nop
};
struct PM4Header { u32 type; struct { PM4ItOpcode opcode; } type3; };
template <class T> struct Field { T value; T Value() const { return value; } };
struct PM4CmdWaitRegMem {
    @WAIT_FUNCTION@;
    enum class MemSpace { Register, Memory };
    Field<MemSpace> mem_space{MemSpace::Memory};
    Field<Function> function{Function::Equal};
    VAddr address{0x4000};
    u32 ref{0x78}, mask{0xff};
    template <class T> T Address() const { return static_cast<T>(address); }
    @WAIT_TEST@
};
struct Rasterizer {
    struct Timeline {
        u64 done{};
        u32 waits{};
        bool IsFree(u64 tick) const { return tick <= done; }
        void Wait(u64 tick) { ++waits; done = tick; }
    } timeline;
    std::optional<u64> copy;
    std::optional<u64> SubmitSpiderFenceReadback() { return copy; }
    Timeline& GetScheduler() { return timeline; }
};
struct Liverpool {
    Rasterizer* rasterizer;
    bool draw_owner = true, cp_progress{};
    struct SpiderFenceLabel { VAddr address{}; u64 value{}; u32 bytes{}; };
    struct { u64 tick{}; SpiderFenceLabel label; Common::UniqueFunction<void> publish; } spider_fence;
    bool OnDrawThread() const { return draw_owner; }
    void QueueOrPublishSpiderFence(Common::UniqueFunction<void>&&, bool, SpiderFenceLabel);
    bool RetireSpiderFence(bool wait = false);
    bool PendingSpiderFenceSatisfies(const PM4CmdWaitRegMem&) const;
};
@FENCE@

static void TestFenceHandoff() {
    Rasterizer rasterizer;
    Liverpool cp{&rasterizer, true, false, {}};
    std::vector<u32> observed;
    rasterizer.copy = 12;
    cp.QueueOrPublishSpiderFence([&] {
        assert(!cp.OnDrawThread() && !cp.spider_fence.tick && rasterizer.timeline.done >= 12);
        observed.push_back(1); // scene bytes
        observed.push_back(2); // guest label
        observed.push_back(3); // guest interrupt
    }, true, {0x4000, 0x12345678, 4});
    assert(observed.empty() && cp.spider_fence.tick == 12 && rasterizer.timeline.waits == 0);
    cp.draw_owner = false;
    PM4CmdWaitRegMem wait;
    assert(cp.PendingSpiderFenceSatisfies(wait));
    wait.ref = 0x79;
    assert(!cp.PendingSpiderFenceSatisfies(wait));
    wait.function.value = PM4CmdWaitRegMem::Function::LessThan;
    assert(cp.PendingSpiderFenceSatisfies(wait));
    wait.ref = 0x78;
    assert(!cp.PendingSpiderFenceSatisfies(wait));
    wait.function.value = PM4CmdWaitRegMem::Function::Equal;
    wait.mem_space.value = PM4CmdWaitRegMem::MemSpace::Register;
    assert(!cp.PendingSpiderFenceSatisfies(wait));
    wait.mem_space.value = PM4CmdWaitRegMem::MemSpace::Memory;
    wait.address = 0x4004;
    assert(!cp.PendingSpiderFenceSatisfies(wait));
    assert(!cp.RetireSpiderFence() && observed.empty());
    rasterizer.timeline.done = 12;
    assert(cp.RetireSpiderFence() && cp.cp_progress);
    wait.address = 0x4000;
    assert(!cp.PendingSpiderFenceSatisfies(wait));
    assert(observed == (std::vector<u32>{1, 2, 3}));
    assert(cp.RetireSpiderFence() && observed.size() == 3);

    cp.draw_owner = true;
    cp.QueueOrPublishSpiderFence([&] { observed.push_back(4); }, false, {});
    assert(observed.back() == 4 && !cp.spider_fence.tick);
    rasterizer.copy = 13;
    cp.QueueOrPublishSpiderFence([&] { observed.push_back(5); }, true,
                                 {0x4000, 0xabcdef7800000014, 8});
    cp.draw_owner = false;
    wait.address = 0x4004;
    assert(cp.PendingSpiderFenceSatisfies(wait) && observed.back() == 4);
    wait.address = 0x4008;
    assert(!cp.PendingSpiderFenceSatisfies(wait));
    assert(cp.RetireSpiderFence(true) && rasterizer.timeline.waits == 1);
    assert(observed.back() == 5);
    cp.draw_owner = true;
    rasterizer.copy = 14;
    cp.QueueOrPublishSpiderFence([&] { observed.push_back(6); }, true, {});
    cp.draw_owner = false;
    wait.address = 0x4000;
    assert(!cp.PendingSpiderFenceSatisfies(wait));
    assert(cp.RetireSpiderFence(true) && observed.back() == 6);
    assert(CanDecodeBeforeSpiderFence({0, {PM4ItOpcode::Nop}}));
    assert(CanDecodeBeforeSpiderFence({3, {PM4ItOpcode::SetShReg}}));
    assert(!CanDecodeBeforeSpiderFence({3, {PM4ItOpcode::WaitRegMem}}));
    assert(!CanDecodeBeforeSpiderFence({3, {PM4ItOpcode::DmaData}}));
    assert(!CanDecodeBeforeSpiderFence({3, {PM4ItOpcode::Nop}}));
    const std::array<u32, 2> owned{1, 2};
    const std::array<u32, 1> borrowed{3};
    assert(IsCopiedSpiderFenceCommand(std::span{owned}.last(1), owned));
    assert(!IsCopiedSpiderFenceCommand(owned, std::span{owned}.first(1)));
    assert(!IsCopiedSpiderFenceCommand(borrowed, owned));
    assert(!IsCopiedSpiderFenceCommand(owned, {}));
}
}

static void TestLinearReadbackBatches() {
    TextureCache cache;
    for (u32 i = 0; i < 65; ++i) {
        cache.download_images.push_back(i);
        cache.slot_images[i].info.guest_address += i;
    }
    cache.ProcessSpiderLinearDownloads();
    auto& pool = cache.runtime.pool;
    auto& writes = Memory::Instance()->writes;
    assert(pool.sizes == (std::vector<u64>{63 * 16 + 9, 9}));
    assert(pool.frees == 2 && cache.scheduler.finished == 2 && writes.size() == 65);
    for (u32 i = 0; i < writes.size(); ++i) assert(writes[i].second == i);
    assert(cache.download_images.empty());

    cache.download_images = {0};
    Buffer earlier{std::vector<u8>(9, 42)};
    cache.spider_scene_readback = {{&earlier, 0, 9, earlier.contents.data()}, 1, 2, 9, 78};
    cache.ProcessSpiderLinearDownloads();
    assert(cache.scheduler.waited == 1 && pool.frees == 2 && writes.back().second == 42);
    assert(cache.download_images.empty() && !cache.spider_scene_readback.staging.buffer);

    cache.download_images = {0};
    Memory::Instance()->generation_ok = false;
    cache.spider_scene_readback = {{&earlier, 0, 9, earlier.contents.data()}, 1, 2, 9, 78};
    cache.ProcessSpiderLinearDownloads();
    assert(cache.scheduler.waited == 2 && pool.frees == 3 && writes.back().second == 0);

    cache.download_images = {0, 1};
    constexpr u64 large = 9 * 1024 * 1024;
    for (auto id : cache.download_images) {
        auto& info = cache.slot_images[id].info;
        info.size = {3072, 3072, 1};
        info.pitch = 3072;
        info.guest_size = large;
    }
    cache.ProcessSpiderLinearDownloads();
    assert(pool.sizes[3] == large && pool.sizes[4] == large && pool.frees == 5);
    assert(writes[writes.size() - 2].second == 0 && writes.back().second == 1);
}

int main() {
    TestRenderAffinity();
    TestLinearReadbackBatches();
    FenceFixture::TestFenceHandoff();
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
            .replace("@READBACK_BATCH@", batch).replace("@FENCE@", fence)
            .replace("@WAIT_FUNCTION@", function(wait, "enum class Function"))
            .replace("@WAIT_TEST@", predicate)
            .replace("@AFFINITY@", affinity)
            .replace("@CONTEXT_REGS@", registers))
    with tempfile.TemporaryDirectory() as tmp:
        binary = Path(tmp) / "daedalus_contracts"
        subprocess.run(["c++", "-std=c++23", "-Wall", "-Wextra", "-Werror", "-I", str(src),
                        "-x", "c++", "-", "-o", str(binary)], input=code, text=True, check=True)
        subprocess.run([str(binary)], check=True)
        # Exercise real worker registration with fake Android session functions.
        hints = r"""#define __ANDROID__
#include "common/retail_hints.h"
#include <cassert>
#include <thread>
#include <atomic>
static int reports, closed;
int main(){
 using namespace RetailHints;
 auto& s=State();
 s.manager=[]()->void*{return &State();};
 s.create=[](void* p,const int32_t* t,size_t n,int64_t target){assert(n==2&&t[0]!=t[1]&&target==16666667);return p;};
 s.close=[](void*){closed++;};
 s.report=[](void*,int64_t ns){assert(ns>0);reports++;return 0;};
 assert(Current()==Profile::Off);
 Name("shadPS4:Main");
 Name("shadPS4:GpuDraw");
 assert(!s.workers[2].tid);
 for(auto id:{"CUSA00093","CUSA00552","", "unknown"}) {
    Select(id); Name("Game:Main");
    assert(Current()==Profile::Off && !s.workers[0].tid);
 }
 Select("CUSA02299"); Name("Game:Main");
 assert(Current()==Profile::Spider && s.workers[0].tid);
 Select({}); Name("shadPS4:Main");
 assert(!s.workers[0].tid);
 Select("CUSA18723");
 assert(Current()==Profile::Elden);
 Name("Game:Main");
 std::atomic<int> stage{};
 std::thread t([&]{Name("GXRenderThread");stage=1;while(stage==1)std::this_thread::yield();});
 while(!stage)std::this_thread::yield();
 s.Frame(); assert(!reports);
 for(int i=0;i<100 && !reports;++i) s.Frame();
 assert(reports==1);
 stage=2;t.join();assert(closed==1&&!s.session);
 s.Frame();assert(!s.session);
}
"""
        subprocess.run(["c++", "-std=c++23", "-Wall", "-Wextra", "-Werror", "-I", str(src),
                        "-x", "c++", "-", "-o", str(binary), "-pthread", "-ldl"],
                       input=hints, text=True, check=True)
        subprocess.run([str(binary)], check=True, timeout=15)
    print("BACHATA_DAEDALUS_DISTANCE_PM4_READBACK_PASS")


if __name__ == "__main__":
    main()
