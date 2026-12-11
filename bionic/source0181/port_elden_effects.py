"""Bring the Elden Ring Daedalus fog and temporal-history paths into shared Vulkan."""
from pathlib import Path


def apply(root: Path) -> None:
    renderer = root / "src/video_core/renderer_vulkan"
    (renderer / "elden_effects.h").write_text(EFFECTS)
    header = renderer / "vk_rasterizer.h"
    cpp = renderer / "vk_rasterizer.cpp"
    old = "    bool FilterDraw();"
    text = header.read_text()
    if text.count(old) != 1:
        raise ValueError("Elden graphics effect entry point changed")
    header.write_text(text.replace(old, old + "\n    bool HandleEldenEffects(const GraphicsPipeline* pipeline);"))

    text = cpp.read_text()

    def edit(old: str, new: str, count: int = 1) -> None:
        nonlocal text
        if text.count(old) != count:
            raise ValueError(f"Elden effects anchor changed: {old[:90]!r}")
        text = text.replace(old, new)

    edit('#include "video_core/renderer_vulkan/vk_rasterizer.h"',
         '#include "video_core/renderer_vulkan/elden_effects.h"\n#include "video_core/renderer_vulkan/vk_rasterizer.h"')
    edit("void Rasterizer::Draw(bool is_indexed", HANDLE_EFFECTS + "\n\nvoid Rasterizer::Draw(bool is_indexed")
    edit("""    if (!pipeline) {
        return;
    }

    PrepareRenderState(pipeline);""", """    if (!pipeline || HandleEldenEffects(pipeline)) {
        return;
    }

    PrepareRenderState(pipeline);""", count=2)
    cpp.write_text(text)


EFFECTS = r'''// SPDX-License-Identifier: GPL-2.0-or-later

#pragma once

#include "common/types.h"

namespace Vulkan::EldenEffects {

enum class DrawAction {
    None,
    SkipVolumeComposite,
    SkipNoiseFog,
    ClearFogIntermediate,
    ResolveNoiseFog,
    ResolveTemporal,
};

constexpr DrawAction Action(u64 vertex, u64 pixel) {
    if (vertex == 0x8af5628d && pixel == 0x44d8355d) {
        return DrawAction::SkipVolumeComposite;
    }
    if (vertex == 0x94ccd458 && (pixel == 0x36431c64 || pixel == 0x00b5045b)) {
        return DrawAction::SkipNoiseFog;
    }
    if (vertex == 0xbb6763bc && pixel == 0x44236b15) {
        return DrawAction::ClearFogIntermediate;
    }
    if (vertex == 0xbb6763bc && pixel == 0xc0d21719) {
        return DrawAction::ResolveNoiseFog;
    }
    if (vertex == 0x37e9fb2c && pixel == 0xb86a58ce) {
        return DrawAction::ResolveTemporal;
    }
    return DrawAction::None;
}

// Slots 4 and 5 of b86a58ce are current scene color and previous accumulation, respectively.
constexpr u32 CurrentHdrSlot = 4;
constexpr u32 HistoryHdrSlot = 5;

// G-buffer variants that dominated the 720p capture. The larger CPU-fed bindings
// here can use the constant ring instead of splitting a pass for an arena upload.
constexpr bool IsGbufferDraw(u64 vertex, u64 pixel) {
    return (vertex == 0x3e561c71 && pixel == 0x9c0e8998) ||
           (vertex == 0x607ff1d8 && pixel == 0x7910cdc9) ||
           (vertex == 0xd3286979 && pixel == 0x455f6cb8);
}

// The same PS4 copy program is also dispatched over full-size surfaces.
// Its 1x1 RG32F output is the exposure result copied to the game's readback allocation.
constexpr bool IsExposureReadbackDispatch(u64 shader, u32 x, u32 y, u32 z) {
    return shader == 0x23a45031 && x == 1 && y == 1 && z == 1;
}

} // namespace Vulkan::EldenEffects
'''

HANDLE_EFFECTS = r'''bool Rasterizer::HandleEldenEffects(const GraphicsPipeline* pipeline) {
    if (!BachataCompat::IsEldenRing(Common::ElfInfo::Instance().GameSerial())) {
        return false;
    }
    const auto* ps = pipeline->GetStages()[u32(Shader::SwStage::Fragment)];
    if (!ps) {
        return false;
    }
    const auto* vs_info = pipeline->GetStages()[u32(Shader::SwStage::Vertex)];
    if (!vs_info) return false;
    const u64 vs = vs_info->pgm_hash;
    using enum EldenEffects::DrawAction;
    const auto action = EldenEffects::Action(vs, ps->pgm_hash);
    if (action == None) {
        return false;
    }
    if (action == SkipVolumeComposite || action == SkipNoiseFog) {
        return true;
    }

    const auto& regs = liverpool->DrawRegs();
    if ((pipeline->GetGraphicsKey().mrt_mask & 0xff) != 1 ||
        !regs.color_buffers[0].Address()) {
        return false;
    }
    VideoCore::TextureCache::ImageDesc target{regs.color_buffers[0], liverpool->DrawCbExtent()[0]};
    if (target.info.num_samples != 1 || target.info.resources != VideoCore::SubresourceExtent{} ||
        target.view_info.range != VideoCore::SubresourceRange{}) {
        return false;
    }
    const bool clear_fog = action == ClearFogIntermediate || action == ResolveNoiseFog;
    if (action == ResolveNoiseFog) {
        // The upsample has only two depth inputs and the 320x180 or 640x360 fog texture.
        // The next transparent draw starts from unit transmittance in the half-size target.
        // The full-size draw blended only the already-disabled fog into the lit scene.
        if (ps->images.size() != 3) {
            return false;
        }
        const auto input = ps->images[2].GetSharp(*ps);
        if (!input.Address() || input.GetType() != AmdGpu::ImageType::Color2D ||
            input.GetDataFmt() != AmdGpu::DataFormat::Format16_16_16_16 ||
            input.GetNumberFmt() != AmdGpu::NumberFormat::Float ||
            (u32(input.width) + 1) * 2 != target.info.size.width ||
            (u32(input.height) + 1) * 2 != target.info.size.height) {
            return false;
        }
        if (target.info.pixel_format == vk::Format::eB10G11R11UfloatPack32) {
            return true;
        }
    }
    const auto format = clear_fog ? vk::Format::eR16G16B16A16Sfloat
                                  : vk::Format::eB10G11R11UfloatPack32;
    if (target.info.pixel_format != format) {
        return false;
    }
    const auto is_full_surface = [&](const VideoCore::Image& image) {
        return image.info.pixel_format == format && image.info.size == target.info.size &&
               image.info.num_samples == 1 &&
               image.info.resources == VideoCore::SubresourceExtent{} &&
               image.info.type == AmdGpu::ImageType::Color2D;
    };

    VideoCore::ImageId source_id{};
    if (!clear_fog) {
        if (ps->images.size() <= EldenEffects::CurrentHdrSlot) {
            return false;
        }
        const auto& scene = ps->images[EldenEffects::CurrentHdrSlot];
        const auto sharp = scene.GetSharp(*ps);
        if (scene.is_written || scene.is_depth || scene.array_size || scene.is_array || !sharp.Address() ||
            sharp.Address() == target.info.guest_address ||
            sharp.GetType() != AmdGpu::ImageType::Color2D) {
            return false;
        }
        VideoCore::TextureCache::ImageDesc source{sharp, scene};
        if (source.info.pixel_format != format || source.info.size != target.info.size ||
            source.info.num_samples != 1 ||
            source.info.resources != VideoCore::SubresourceExtent{} ||
            source.view_info.range != VideoCore::SubresourceRange{}) {
            return false;
        }
        // Keep the game's temporal resolve for fine geometry and alpha-tested fabric as soon
        // as its ping-pong history is live. Seed it from current HDR on startup or recreation.
        if (ps->images.size() > EldenEffects::HistoryHdrSlot) {
            const auto& history_resource = ps->images[EldenEffects::HistoryHdrSlot];
            const auto history_sharp = history_resource.GetSharp(*ps);
            if (!history_resource.is_written && !history_resource.is_depth &&
                !history_resource.array_size && !history_resource.is_array && history_sharp.Address() &&
                history_sharp.Address() != sharp.Address() &&
                history_sharp.Address() != target.info.guest_address &&
                history_sharp.GetType() == AmdGpu::ImageType::Color2D) {
                VideoCore::TextureCache::ImageDesc history{history_sharp, history_resource};
                if (history.info.pixel_format == format && history.info.size == target.info.size &&
                    history.view_info.range == VideoCore::SubresourceRange{}) {
                    const auto history_id = texture_cache.FindImage(history, true);
                    const auto& resident = texture_cache.GetImage(history_id);
                    if (resident.info.guest_address == history.info.guest_address &&
                        is_full_surface(resident) && resident.SafeToDownload()) {
                        return false;
                    }
                }
            }
        }
        source_id = texture_cache.FindImage(source, true);
        texture_cache.UpdateImage(source_id);
    }

    const auto target_id = texture_cache.FindImage(target, true);
    if (source_id == target_id) {
        return false;
    }
    auto& dst = texture_cache.GetImage(target_id);
    if (!is_full_surface(dst) || dst.info.guest_address != target.info.guest_address) {
        return false;
    }
    auto* src = source_id ? &texture_cache.GetImage(source_id) : nullptr;
    if (src && (!is_full_surface(*src) || !src->SafeToDownload())) {
        return false;
    }
    texture_cache.UpdateImage(target_id);
    // The original draw is a full-target write. Keep the target and ordering that the next
    // render passes expect. Fog alpha is transmittance (one lets scene color through).
    if (clear_fog) {
        vk::ClearValue neutral{};
        neutral.color = vk::ClearColorValue(std::array{0.f, 0.f, 0.f, 1.f});
        runtime.ClearImage(&dst, target.view_info.range, neutral);
    } else {
        runtime.CopyImage(src, &dst);
    }
    dst.usage.render_target = 1u;
    texture_cache.TouchMeta(regs.color_buffers[0].CmaskAddress(), 0, false);
    texture_cache.PublishAliasWrite(target_id);
    return true;
}'''
