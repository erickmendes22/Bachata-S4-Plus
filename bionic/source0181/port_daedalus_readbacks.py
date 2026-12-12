"""Adapt the Daedalus linear readback and GPU overlap paths to the shared scheduler."""
from pathlib import Path


def apply(root: Path) -> None:
    src = root / "src"
    renderer = "video_core/renderer_vulkan"

    def edit(file: str, old: str, new: str, count: int = 1) -> None:
        path = src / file
        text = path.read_text()
        if text.count(old) != count:
            raise ValueError(f"Daedalus readback anchor changed in {file}: {old[:90]!r}")
        path.write_text(text.replace(old, new))

    profile = "common/bachata_compat_profile.h"
    edit(profile, "inline bool Driveclub() {", """inline bool EldenRing() {
#ifdef ENABLE_BACHATA_RUNTIME
    return IsEldenRing(Common::ElfInfo::Instance().GameSerial());
#else
    return false;
#endif
}
inline bool SpiderMan() {
#ifdef ENABLE_BACHATA_RUNTIME
    return IsSpiderMan(Common::ElfInfo::Instance().GameSerial());
#else
    return false;
#endif
}
inline bool Driveclub() {""")

    (src / renderer / "vk_readback_overlap.h").write_text(READBACK_OVERLAP)
    scheduler_h = f"{renderer}/vk_scheduler.h"
    scheduler = f"{renderer}/vk_scheduler.cpp"
    edit(scheduler_h, "    void Flush(SubmitInfo& info);",
         """    void Flush(SubmitInfo& info);
    void BeginSpiderReadbackOverlap(bool prefix_enabled);
    void NoteSpiderDraw();
    void NoteSpiderFlip();
    void NoteSpiderSubmit();
    void NoteSpiderReadback(bool scene_image);
    bool CanStageSpiderScene() const;
    [[nodiscard]] bool SpiderOverlapEnabled() const noexcept {
        return spider_prefix_enabled;
    }
    void TryOverlapSpiderReadback(u64 shader, u32 x, u32 y, u32 z, bool pass_boundary);""")
    # Scheduler owns the record-thread state and uses the same timeline for
    # normal and early submits. Presentation has its own scheduler.
    edit(scheduler_h, '#include "video_core/renderer_vulkan/vk_semaphore.h"',
         '#include <memory>\n#include "video_core/renderer_vulkan/vk_semaphore.h"\n'
         '#include "video_core/renderer_vulkan/vk_readback_overlap.h"')
    edit(scheduler_h, "    SubmitFunc on_submit{};",
         """    SubmitFunc on_submit{};
    std::unique_ptr<ReadbackOverlap> spider_readback_overlap;
    bool spider_prefix_enabled{};""")
    edit(scheduler, "void Scheduler::Flush(SubmitInfo& info) {", """void Scheduler::BeginSpiderReadbackOverlap(bool prefix_enabled) {
    spider_readback_overlap = std::make_unique<ReadbackOverlap>();
    spider_prefix_enabled = prefix_enabled;
}

void Scheduler::NoteSpiderDraw() {
    if (spider_readback_overlap) spider_readback_overlap->DrawRecorded();
}

void Scheduler::NoteSpiderFlip() {
    if (spider_readback_overlap) spider_readback_overlap->GuestFlip();
}

void Scheduler::NoteSpiderSubmit() {
    if (spider_prefix_enabled) spider_readback_overlap->Submitted();
}

void Scheduler::NoteSpiderReadback(bool scene_image) {
    if (spider_prefix_enabled) {
        spider_readback_overlap->ReadbackBoundary(spider_readback_overlap->GuestFrame(), scene_image);
    }
}

bool Scheduler::CanStageSpiderScene() const {
    return spider_readback_overlap && spider_readback_overlap->CanStageSceneCopy();
}

void Scheduler::TryOverlapSpiderReadback(u64 shader, u32 x, u32 y, u32 z, bool pass_boundary) {
    auto* overlap = spider_readback_overlap.get();
    if (!overlap || !x || !y || !z) return;
    const bool scene = ReadbackOverlap::IsSceneDispatch(shader, x, y, z);
    const u32 frame = overlap->GuestFrame();
    const bool learned_scene = scene && overlap->CanSubmitScene(frame);
    if (!learned_scene && !(pass_boundary && overlap->CanSubmit(shader, frame))) return;
    const auto tick = CurrentTick();
    if (!ReadbackOverlap::CanQueuePrefix(tick, work_semaphore.KnownGpuTick(), learned_scene)) {
        work_semaphore.Refresh();
        if (!ReadbackOverlap::CanQueuePrefix(tick, work_semaphore.KnownGpuTick(), learned_scene)) return;
    }
    overlap->Split(frame);
    Flush();
    if (scene) overlap->StartSceneTail(frame);
}

void Scheduler::Flush(SubmitInfo& info) {""")
    raster = f"{renderer}/vk_rasterizer.cpp"
    edit(raster, "    scheduler.SetDrawPipeDrain([this]{liverpool->DrainDrawQueue();});",
         """    scheduler.SetDrawPipeDrain([this]{liverpool->DrainDrawQueue();});
    if (BachataCompat::SpiderMan()) {
        const auto* overlap = std::getenv("BB_SPIDERMAN_READBACK_OVERLAP");
        scheduler.BeginSpiderReadbackOverlap(!overlap || overlap[0] != '0');
    }""")
    edit(raster, '    scheduler.SetSubmitCallback([this](Vulkan::SubmitInfo& info) {',
         '    scheduler.SetSubmitCallback([this](Vulkan::SubmitInfo& info) {\n        scheduler.NoteSpiderSubmit();')
    edit(raster, "    DebugState.IncDrawCall();\n\n    ResetBindings(false);",
         "    DebugState.IncDrawCall();\n    scheduler.NoteSpiderDraw();\n\n    ResetBindings(false);")
    edit(raster, "        DebugState.IncDrawCall();",
         "        DebugState.IncDrawCall();\n        scheduler.NoteSpiderDraw();", count=2)
    edit(raster, """    if (ExecuteShaderHLE(cs, liverpool->DrawRegs(), cs_program, *this)) {
        return;
    }

    OrderReadConstRecordScope""", """    if (ExecuteShaderHLE(cs, liverpool->DrawRegs(), cs_program, *this)) {
        return;
    }

    const bool overlap_enabled = scheduler.SpiderOverlapEnabled() && liverpool->OnDrawThread();
    const bool overlap_boundary = overlap_enabled && scheduler.RenderingActive();
    OrderReadConstRecordScope""")
    texture = "video_core/texture_cache/texture_cache.cpp"
    edit(texture, "                             BachataCompat::Driveclub()} {",
         """                             BachataCompat::Driveclub() || BachataCompat::EldenRing() ||
                             BachataCompat::SpiderMan()} {""")
    edit(texture, """    const bool batch=serial=="CUSA00785"||serial=="CUSA08809"||serial=="CUSA08034";""",
         """    const bool spider = BachataCompat::SpiderMan();
    const bool batch = serial == "CUSA00785" || serial == "CUSA08809" || serial == "CUSA08034" ||
                       spider || BachataCompat::EldenRing() || BachataCompat::Driveclub();""")
    edit(texture, "    std::vector<Copy> pending;\n    pending.reserve(download_images.size());",
         """    std::vector<Copy> pending;
    pending.reserve(download_images.size());
    if (spider && !download_images.empty()) {
        const bool scene = std::ranges::any_of(download_images, [&](ImageId id) {
            const auto& image = slot_images[id];
            const auto& info = image.info;
            return image.SafeToDownload() && info.pixel_format == vk::Format::eR16Unorm &&
                   info.size == Extent3D{256, 128, 1} && info.pitch == 256 &&
                   info.resources == SubresourceExtent{} && info.num_samples == 1 &&
                   !info.props.is_tiled;
        });
        scheduler.NoteSpiderReadback(scene);
    }""")


READBACK_OVERLAP = r'''// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once

#include <array>
#include <chrono>
#include <cstddef>
#include <limits>

#include "common/types.h"

namespace Vulkan {

// Learn which render-to-compute boundaries precede enough CPU work to repay a submit.
// All positions count draws recorded by the graphics scheduler, including indirect draws.
class ReadbackOverlap {
public:
    using Clock = std::chrono::steady_clock;

    // This dispatch precedes the slow linear readback in both light and heavy
    // Spider-Man gameplay. It can follow a compute pass instead of a draw.
    static bool IsSceneDispatch(u64 shader, u32 x, u32 y, u32 z) noexcept {
        return shader == 0x8833b881 && x == 20 && y == 12 && z == 1;
    }

    // One already queued submission can run while stage B finishes a measured long tail.
    static constexpr bool CanQueuePrefix(u64 next_tick, u64 completed_tick,
                                         bool long_tail) noexcept {
        const u64 unconfirmed = next_tick > completed_tick ? next_tick - completed_tick - 1 : 0;
        return unconfirmed <= (long_tail ? 1 : 0);
    }

    void DrawRecorded() noexcept {
        ++draws;
    }

    void GuestFlip() noexcept {
        ++guest_frame;
        if (gameplay_frames < 4) {
            gameplay_frames = guest_frame >= 240 && draws - previous_flip_draws >= 256
                                  ? gameplay_frames + 1 : 0;
        }
        previous_flip_draws = draws;
    }

    [[nodiscard]] u32 GuestFrame() const noexcept { return guest_frame; }
    [[nodiscard]] bool CanStageSceneCopy() const noexcept { return gameplay_frames >= 4; }

    void Submitted() noexcept {
        last_submit = draws;
        if (scene_tail.active && scene_tail.first_submit == Clock::time_point{}) {
            scene_tail.first_submit = Clock::now();
        }
    }

    void ReadbackBoundary(u32 guest_frame, bool scene_image) noexcept {
        if (candidate.draw != 0 && candidate_frame == guest_frame) {
            auto& lesson = history[SlotFor(candidate.shader)];
            lesson = {candidate.shader, draws - candidate.draw};
        }
        candidate = {};
        if (!scene_image) {
            return;
        }
        scene_boundary_draw = draws;
        if (scene_tail.active && guest_frame - scene_tail.frame <= 1) {
            // Ordinary submissions can occur before the linear image's EOP. Keep
            // the lesson, but only count the CPU window before the first submit.
            const auto end = scene_tail.first_submit != Clock::time_point{}
                                 ? scene_tail.first_submit : Clock::now();
            if (end - scene_tail.start >= MinSceneTail) {
                scene_tail_streak = HasRecentSceneTail(guest_frame) ? 2 : 1;
            } else {
                scene_tail_streak = 0;
            }
            scene_tail_frame = guest_frame;
        }
        scene_tail = {};
    }

    bool CanSubmit(u64 compute_shader, u32 guest_frame) noexcept {
        if (candidate_frame != guest_frame) {
            candidate = {};
            candidate_frame = guest_frame;
        }
        if (draws - last_submit < MinPrefixDraws || candidate.draw != 0) {
            return false;
        }
        candidate = {compute_shader, draws};
        const auto& lesson = history[SlotFor(compute_shader)];
        // Leave this frame's split for the measured dispatch when a recent
        // lesson matches the actual fenced image.
        return !(scene_tail_streak >= 2 && guest_frame - scene_tail_frame == 1) &&
               lesson.shader == compute_shader && lesson.draw >= MinTailDraws &&
               guest_frame != last_split_frame;
    }

    void Split(u32 guest_frame) noexcept {
        last_split_frame = guest_frame;
    }

    bool CanSubmitScene(u32 guest_frame) noexcept {
        if (draws - scene_boundary_draw < MinSceneDraws ||
            (scene_tail.active && guest_frame - scene_tail.frame <= 1) ||
            (scene_tail_streak != 0 && scene_tail_frame == guest_frame)) {
            return false;
        }
        StartSceneTail(guest_frame);
        return last_split_frame != guest_frame && draws - last_submit >= MinSceneDraws &&
               scene_tail_streak >= 2 && HasRecentSceneTail(guest_frame);
    }

    void StartSceneTail(u32 guest_frame) noexcept {
        scene_tail = {.start = Clock::now(), .frame = guest_frame, .active = true};
    }

private:
    bool HasRecentSceneTail(u32 guest_frame) const noexcept {
        const u32 age = guest_frame - scene_tail_frame;
        return scene_tail_streak != 0 && age > 0 && age <= 4;
    }

    static constexpr u64 MinPrefixDraws = 576;
    static constexpr u64 MinTailDraws = 384;
    static constexpr u64 MinSceneDraws = 96;
    static constexpr auto MinSceneTail = std::chrono::milliseconds(2);
    static constexpr std::size_t HistorySize = 16;
    static std::size_t SlotFor(u64 hash) noexcept {
        return ((hash ^ (hash >> 32)) * 0x9E3779B97F4A7C15ull) >> 60;
    }

    struct Position {
        u64 shader = 0;
        u64 draw = 0;
    };
    std::array<Position, HistorySize> history{};
    Position candidate{};
    u64 draws = 0;
    u64 previous_flip_draws = 0;
    u32 guest_frame = 0;
    u32 gameplay_frames = 0;
    u64 last_submit = 0;
    u32 candidate_frame = 0;
    u32 last_split_frame = std::numeric_limits<u32>::max();
    struct {
        Clock::time_point start{};
        Clock::time_point first_submit{};
        u32 frame = 0;
        bool active = false;
    } scene_tail;
    u64 scene_boundary_draw = 0;
    u32 scene_tail_frame = 0;
    u32 scene_tail_streak = 0;
};

} // namespace Vulkan
'''
