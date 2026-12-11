"""Track exact cubemap prefilter subresources with an immutable constant buffer."""
from pathlib import Path


def apply(root: Path) -> None:
    renderer = root / "src/video_core/renderer_vulkan"

    def edit(file: str, old: str, new: str) -> None:
        path = renderer / file
        text = path.read_text()
        if text.count(old) != 1:
            raise ValueError(f"DRIVECLUB cube prefilter anchor changed in {file}: {old[:90]!r}")
        path.write_text(text.replace(old, new))

    header = "vk_rasterizer.h"
    raster = "vk_rasterizer.cpp"
    edit(header, "    std::unique_ptr<VideoCore::Buffer> driveclub_lighting_htile;",
         """    std::unique_ptr<VideoCore::Buffer> driveclub_lighting_htile;
    struct DriveclubCubeConstants {
        StagingBufferRef staging;
        u32 lod;
    };
    std::optional<DriveclubCubeConstants> driveclub_cube;
    void SnapshotDriveclubCube(const Shader::Info& stage);
    std::optional<VideoCore::SubresourceRange> DriveclubCubeReadRange(
        const Shader::Info& stage, const VideoCore::TextureCache::ImageDesc& sampled) const;""")
    edit(raster, '#include <bit>', '#include <bit>\n#include <cmath>')
    edit(raster, "constexpr u64 DriveclubLightCulling = 0xbfce517c;",
         """constexpr u64 DriveclubCubePrefilter = 0xc56053b9;
constexpr u64 DriveclubLightCulling = 0xbfce517c;""")
    edit(raster, "void Rasterizer::BindBuffers(", """void Rasterizer::SnapshotDriveclubCube(const Shader::Info& stage) {
    if (stage.pgm_hash != DriveclubCubePrefilter || stage.sw_stage != Shader::SwStage::Compute ||
        !BachataCompat::Driveclub() || stage.buffers.empty() || stage.samplers.size() != 1 ||
        stage.images.size() != 2 || stage.samplers[0].is_depth) return;
    const auto& resource = stage.buffers.front();
    if (resource.IsSpecial() || resource.is_written || resource.is_formatted) return;
    const auto buffer = stage.order_sharps.GetBuffer(stage, resource);
    const u64 bytes = buffer.GetSize();
    constexpr u64 lod_offset = 22 * sizeof(u32);
    if (!buffer.base_address || bytes < lod_offset + sizeof(u32) || bytes > 4096 ||
        buffer_cache.IsRegionGpuModified(buffer.base_address, bytes)) return;
    std::array<u8, 4096> snapshot;
    if (!memory->TryReadBacking(buffer.base_address, snapshot.data(), bytes)) return;

    const auto staging = runtime.GetStagingPool().Request(bytes, VideoCore::MemoryType::HostUncached,
                                                          instance.StorageMinAlignment(), true);
    u32 lod{};
    std::memcpy(&lod, snapshot.data() + lod_offset, sizeof(lod));
    std::memcpy(staging.mapped, snapshot.data(), bytes);
    staging.Flush();
    driveclub_cube = DriveclubCubeConstants{staging, lod};
}

std::optional<VideoCore::SubresourceRange> Rasterizer::DriveclubCubeReadRange(
    const Shader::Info& stage, const VideoCore::TextureCache::ImageDesc& sampled) const {
    if (!driveclub_cube || stage.pgm_hash != DriveclubCubePrefilter || stage.samplers.size() != 1 ||
        sampled.view_info.min_lod != 0 || sampled.view_info.range.extent.levels == 0) {
        return std::nullopt;
    }
    const auto sampler = stage.order_sharps.GetSampler(stage, stage.samplers[0]);
    if (!sampler.Valid() || sampler.LodBias() != 0.0f || sampler.MinLod() > sampler.MaxLod() ||
        (instance.IsAnisotropicFilteringSupported() &&
         (AmdGpu::IsAnisoFilter(sampler.xy_mag_filter) ||
          AmdGpu::IsAnisoFilter(sampler.xy_min_filter)))) {
        return std::nullopt;
    }
    auto range = sampled.view_info.range;
    const u32 last = range.extent.levels - 1;
    const float adjusted = std::clamp(static_cast<float>(driveclub_cube->lod),
                                      sampler.MinLod(), sampler.MaxLod());
    const float lod = std::clamp(adjusted, 0.f, static_cast<float>(last));
    u32 lo = 0, hi = 0;
    if (sampler.mip_filter == AmdGpu::MipFilter::Linear) {
        lo = static_cast<u32>(std::floor(lod));
        hi = std::min(lo + 1, last);
    } else if (sampler.mip_filter == AmdGpu::MipFilter::Point) {
        // Either nearest rule is legal at a half-integer LOD.
        lo = static_cast<u32>(std::ceil(lod + 0.5f)) - 1;
        hi = std::min(static_cast<u32>(std::floor(lod + 0.5f)), last);
    } else {
        return std::nullopt;
    }
    range.base.level += lo;
    range.extent.levels = hi - lo + 1;
    return range;
}

void Rasterizer::BindBuffers(""")
    edit(raster, "    const auto list = GetDriveclubLightingList(stage);",
         """    const auto list = GetDriveclubLightingList(stage);
    SnapshotDriveclubCube(stage);""")
    edit(raster, """            if (list.buffer && list.slot == slot && list.address == vsharp.base_address) {""",
         """            if (slot == 0 && driveclub_cube && stage.pgm_hash == DriveclubCubePrefilter) {
                const auto& staging = driveclub_cube->staging;
                push_data.AddOffset(binding.buffer, 0);
                buffer_infos.emplace_back(staging.buffer->Handle(), staging.offset, staging.size);
            } else if (list.buffer && list.slot == slot && list.address == vsharp.base_address) {""")
    edit(raster, """    // Second pass to re-bind images that were updated after binding
    for (u32 binding_index""",
         """    VideoCore::ImageId cube_image{};
    std::optional<VideoCore::SubresourceRange> cube_read;
    if (driveclub_cube && image_bindings.size() == 2 && image_bindings[0].first &&
        image_bindings[0].first == image_bindings[1].first) {
        using Binding = VideoCore::TextureCache::BindingType;
        const auto& first = image_bindings[0].second;
        const auto& second = image_bindings[1].second;
        auto& candidate = texture_cache.GetImage(image_bindings[0].first);
        if (!candidate.info.props.is_depth && !candidate.binding.needs_rebind &&
            !candidate.binding.is_target && first.type != second.type &&
            (first.type == Binding::Storage || second.type == Binding::Storage)) {
            const auto& sampled = first.type == Binding::Storage ? second : first;
            cube_read = DriveclubCubeReadRange(stage, sampled);
            if (cube_read) {
                const auto& stored = (first.type == Binding::Storage ? first : second).view_info.range;
                const auto& read = *cube_read;
                const bool mip_overlap = read.base.level < stored.base.level + stored.extent.levels &&
                    stored.base.level < read.base.level + read.extent.levels;
                const bool layer_overlap = read.base.layer < stored.base.layer + stored.extent.layers &&
                    stored.base.layer < read.base.layer + read.extent.layers;
                const bool valid_view = read.base.level + read.extent.levels <= candidate.info.resources.levels &&
                    read.base.layer + read.extent.layers <= candidate.info.resources.layers;
                const bool general = candidate.backing->state.layout == vk::ImageLayout::eGeneral &&
                    std::ranges::all_of(candidate.backing->subresource_states, [](const auto& state) {
                        return state.layout == vk::ImageLayout::eGeneral;
                    });
                if (general && valid_view && !(mip_overlap && layer_overlap))
                    cube_image = image_bindings.front().first;
            }
        }
    }

    // Second pass to re-bind images that were updated after binding
    for (u32 binding_index""")
    edit(raster, """            if ((binding.force_general || binding.is_target) && !image.info.props.is_depth) {""",
         """            if (cube_image && image_id == cube_image && !binding.needs_rebind) {
                const auto range = is_storage ? image_view.info.range : *cube_read;
                const vk::AccessFlags2 access = is_storage ? vk::AccessFlagBits2::eShaderWrite
                                                           : vk::AccessFlagBits2::eShaderRead;
                needs_barrier |= runtime.Transit(&image, vk::ImageLayout::eGeneral,
                                                  vk::PipelineStageFlagBits2::eComputeShader,
                                                  access, range);
            } else if ((binding.force_general || binding.is_target) && !image.info.props.is_depth) {""")
    edit(raster, """    fixed_function_reads.clear();
    bound_images.clear();""",
         """    fixed_function_reads.clear();
    bound_images.clear();
    if (driveclub_cube) {
        runtime.GetStagingPool().FreeDeferred(driveclub_cube->staging);
        driveclub_cube.reset();
    }""")
