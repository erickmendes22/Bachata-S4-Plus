"""Apply the DRIVECLUB 4999d26 lighting, VM and depth paths to shared Vulkan."""
from pathlib import Path


def apply(root: Path) -> None:
    src = root / "src"

    def edit(file: str, old: str, new: str) -> None:
        path = src / file
        data = path.read_text()
        if data.count(old) != 1:
            raise ValueError(f"DRIVECLUB rendering anchor changed in {file}: {old[:90]!r}")
        path.write_text(data.replace(old, new))

    profile = "common/bachata_compat_profile.h"
    edit(profile, "inline bool Sotc608() {", """inline bool Driveclub() {
#ifdef ENABLE_BACHATA_RUNTIME
    return IsDriveclub(Common::ElfInfo::Instance().GameSerial());
#else
    return false;
#endif
}
inline bool Sotc608() {""")

    # The normal retail pool in the Port is backed by a sparse fd, separate
    # from 448 MiB of flexible pages. The existing Bionic backing already
    # covers both ranges, including when ExtraDmem is configured.
    edit("core/memory.cpp", "    // Limit direct memory space to match actual limit",
         """    if (BachataCompat::Driveclub()) {
        constexpr u64 port_direct_size = 5056_MB;
        const u64 requested = port_direct_size + std::max<s64>(0, extra_dmem) * 1_MB;
        total_direct_size = std::min(std::max(total_direct_size, requested), old_direct_size);
    }

    // Limit direct memory space to match actual limit""")

    # The Port's linear-image readbacks are needed for CPU-visible GPU outputs.
    # Apply at the texture cache where reads are actually tracked.
    edit("video_core/texture_cache/texture_cache.cpp",
         "readback_linear_images{EmulatorSettings.IsReadbackLinearImagesEnabled()}",
         """readback_linear_images{EmulatorSettings.IsReadbackLinearImagesEnabled() ||
                             BachataCompat::Driveclub()}""")

    # Shared 0.18.1 loads user data out of a per-stage flat buffer. The Port
    # changes the lowest live user-data register of this one compute program.
    # Track that register through the normal shader metadata/cache path.
    info = "shader_recompiler/info.h"
    edit(info, "    u8 mrt_mask{};",
         "    u8 mrt_mask{};\n    u8 driveclub_tile_count_reg{0xff};")
    info_collect = "shader_recompiler/ir/passes/shader_info_collection_pass.cpp"
    edit(info_collect, '#include "core/emulator_settings.h"',
         '#include <algorithm>\n#include "core/emulator_settings.h"')
    edit(info_collect, """    case IR::Opcode::GetUserData:
        AddFlatbuf(info);
        break;""", """    case IR::Opcode::GetUserData:
        AddFlatbuf(info);
        if (info.pgm_hash == 0xbfce517c && info.sw_stage == SwStage::Compute) {
            info.driveclub_tile_count_reg = std::min(
                info.driveclub_tile_count_reg, static_cast<u8>(inst.Arg(0).ScalarReg()));
        }
        break;""")
    serde = "video_core/renderer_vulkan/vk_pipeline_serialization.cpp"
    edit(serde, "ShaderMetaVersion = 222u", "ShaderMetaVersion = 223u")

    raster_h = "video_core/renderer_vulkan/vk_rasterizer.h"
    raster = "video_core/renderer_vulkan/vk_rasterizer.cpp"
    edit(raster_h, "#include <memory>", "#include <memory>\n#include <unordered_map>")
    edit(raster_h, "    void BindTextures(", """    struct DriveclubLightingBinding {
        const VideoCore::Buffer* buffer{};
        u64 size{};
        VAddr address{};
        u32 tiles{};
        u32 slot{};
    };
    DriveclubLightingBinding GetDriveclubLightingList(const Shader::Info& stage);
    const VideoCore::Buffer* GetDriveclubLightingHtile(u64 size);
    void RetireDriveclubLightingList(VAddr address, u64 size);
    struct DriveclubTileList {
        std::unique_ptr<VideoCore::Buffer> buffer;
        u64 guest_span{};
        u32 tiles{};
    };
    std::unordered_map<VAddr, DriveclubTileList> driveclub_lighting_lists;
    std::unique_ptr<VideoCore::Buffer> driveclub_lighting_htile;

    void BindTextures(""")
    edit(raster, "void Rasterizer::BindBuffers(", """namespace {
constexpr u64 DriveclubLightCulling = 0xbfce517c;
constexpr u64 DriveclubLightResolve = 0x2c918c06;
constexpr u32 DriveclubHtileSlot = 1;
constexpr u32 DriveclubListWriteSlot = 5;
constexpr u32 DriveclubListReadSlot = 1;
constexpr u32 DriveclubHtileOpenDepthRange = 0x0003f00f;
}

Rasterizer::DriveclubLightingBinding Rasterizer::GetDriveclubLightingList(const Shader::Info& stage) {
    if (!BachataCompat::Driveclub()) return {};
    const bool writer = stage.pgm_hash == DriveclubLightCulling &&
                        stage.sw_stage == Shader::SwStage::Compute;
    const bool reader = stage.pgm_hash == DriveclubLightResolve &&
                        stage.sw_stage == Shader::SwStage::Fragment;
    if (!writer && !reader) return {};

    const u32 slot = writer ? DriveclubListWriteSlot : DriveclubListReadSlot;
    if (stage.buffers.size() <= slot || stage.buffers[slot].IsSpecial() ||
        stage.buffers[slot].is_written != writer) return {};
    const auto buffer = stage.order_sharps.GetBuffer(stage, stage.buffers[slot]);
    const VAddr address = buffer.base_address;
    if (!address || !buffer.GetSize()) return {};

    auto previous = driveclub_lighting_lists.find(address);
    // The resolve pass uses the same list as its writer. Keep its dimensions
    // with the published allocation instead of reading a second, unrelated CB.
    if (reader) {
        if (previous == driveclub_lighting_lists.end() || !previous->second.tiles) return {};
        const auto& list = previous->second;
        return {list.buffer.get(), u64(list.tiles) * 100, address, 0, slot};
    }
    if (previous != driveclub_lighting_lists.end()) previous->second.tiles = 0;
    if (stage.driveclub_tile_count_reg >= stage.flattened_ud_buf.size() ||
        stage.buffers[0].IsSpecial()) return {};

    const auto constants = stage.order_sharps.GetBuffer(stage, stage.buffers[0]);
    constexpr u64 extent_offset = 22 * sizeof(u32);
    std::array<u32, 2> extent{};
    const VAddr extent_address = constants.base_address + extent_offset;
    if (!constants.base_address || constants.GetSize() < extent_offset + sizeof(extent) ||
        buffer_cache.IsRegionGpuModified(extent_address, sizeof(extent)) ||
        !memory->TryReadBacking(extent_address, extent.data(), sizeof(extent))) return {};

    const auto [width, height] = extent;
    if (width == 0 || height == 0 || width > 8192 || height > 8192) return {};
    const u32 tiles = ((width + 15) / 16) * ((height + 15) / 16);
    const u64 required = u64(tiles) * 100; // Count and up to 24 light/probe indices.
    const u64 guest_span = memory->ClampRangeSize(address, buffer.GetSize());
    if (guest_span == 0 || required <= guest_span || required > instance.StorageMaxRange()) return {};

    auto& list = driveclub_lighting_lists[address];
    if (!list.buffer || list.buffer->SizeBytes() < required) {
        if (list.buffer) scheduler.DeferOperation([old = std::move(list.buffer)] {});
        list.buffer = std::make_unique<VideoCore::Buffer>(
            instance, 0, required, VideoCore::MemoryType::DeviceLocal,
            "DRIVECLUB expanded lighting tile list");
    }
    list.guest_span = guest_span;
    list.tiles = tiles;
    return {list.buffer.get(), required, address, tiles, slot};
}

const VideoCore::Buffer* Rasterizer::GetDriveclubLightingHtile(u64 size) {
    const u64 fill_size = Common::AlignUp(size, u64{4});
    if (!driveclub_lighting_htile || driveclub_lighting_htile->SizeBytes() < fill_size) {
        if (driveclub_lighting_htile) {
            scheduler.DeferOperation([old = std::move(driveclub_lighting_htile)] {});
        }
        driveclub_lighting_htile = std::make_unique<VideoCore::Buffer>(
            instance, 0, fill_size, VideoCore::MemoryType::DeviceLocal,
            "DRIVECLUB lighting HTILE");
        // Depth writes do not update guest HTILE. Cover the full Z span;
        // the resolve shader still tests local volumes at each pixel.
        runtime.FillBuffer(driveclub_lighting_htile.get(), 0, fill_size,
                           DriveclubHtileOpenDepthRange);
    }
    return driveclub_lighting_htile.get();
}

void Rasterizer::RetireDriveclubLightingList(VAddr address, u64 size) {
    for (auto it = driveclub_lighting_lists.begin(); it != driveclub_lighting_lists.end();) {
        if (it->first < address + size && address < it->first + it->second.guest_span) {
            scheduler.DeferOperation([old = std::move(it->second.buffer)] {});
            it = driveclub_lighting_lists.erase(it);
        } else {
            ++it;
        }
    }
}

void Rasterizer::BindBuffers(""")
    edit(raster, """    const u64 alignment = instance.StorageMinAlignment();
    for (const auto& desc : stage.buffers) {
        if (desc.IsSpecial()) {""", """    const u64 alignment = instance.StorageMinAlignment();
    const auto list = GetDriveclubLightingList(stage);
    const bool lighting_htile = stage.pgm_hash == DriveclubLightCulling &&
                                stage.sw_stage == Shader::SwStage::Compute &&
                                BachataCompat::Driveclub();
    for (const auto& desc : stage.buffers) {
        const auto slot = static_cast<u32>(&desc - stage.buffers.data());
        if (desc.IsSpecial()) {""")
    edit(raster, """                const u64 offset =
                    vk_buffer.Copy(stage.flattened_ud_buf.data(), ubo_size, alignment);
                buffer_infos.emplace_back(vk_buffer.Handle(), offset, ubo_size);""",
         """                if (list.tiles != 0) {
                    const auto [data, offset] = vk_buffer.Map(ubo_size, alignment);
                    ASSERT_MSG(data, "Failed to copy {:#x} bytes", ubo_size);
                    std::memcpy(data, stage.flattened_ud_buf.data(), ubo_size);
                    std::memcpy(data + stage.driveclub_tile_count_reg * sizeof(u32),
                                &list.tiles, sizeof(list.tiles));
                    vk_buffer.Commit();
                    buffer_infos.emplace_back(vk_buffer.Handle(), offset, ubo_size);
                } else {
                    const auto offset = vk_buffer.Copy(stage.flattened_ud_buf.data(), ubo_size, alignment);
                    buffer_infos.emplace_back(vk_buffer.Handle(), offset, ubo_size);
                }""")
    edit(raster, """            if (vsharp.base_address == 0 || bounded == 0 ||
                (readconst && ((vsharp.base_address & 3) != 0 || bounded < 4))) {""",
         """            if (list.buffer && list.slot == slot && list.address == vsharp.base_address) {
                push_data.AddOffset(binding.buffer, 0);
                buffer_infos.emplace_back(list.buffer->Handle(), 0, list.size);
                bound_buffers.emplace_back(list.buffer, 0, list.size, desc.is_written);
                needs_barrier |= runtime.IsBufferAccessed(list.buffer, 0, list.size, desc.is_written);
            } else if (lighting_htile && slot == DriveclubHtileSlot && !desc.is_written &&
                       bounded != 0) {
                const auto* htile = GetDriveclubLightingHtile(bounded);
                push_data.AddOffset(binding.buffer, 0);
                buffer_infos.emplace_back(htile->Handle(), 0, bounded);
                bound_buffers.emplace_back(htile, 0, bounded, false);
                needs_barrier |= runtime.IsBufferAccessed(htile, 0, bounded);
            } else if (vsharp.base_address == 0 || bounded == 0 ||
                       (readconst && ((vsharp.base_address & 3) != 0 || bounded < 4))) {""")
    edit(raster, """void Rasterizer::UnmapMemory(VAddr addr, u64 size) {
    texture_cache.NoteMetaShaderWrite(addr, size);""", """void Rasterizer::UnmapMemory(VAddr addr, u64 size) {
    if (BachataCompat::Driveclub()) {
        // Retire on the command recording side after already queued draws.
        // The VMM caller can hold the address-space mutation lock.
        liverpool->SendCommand<false>([this, addr, size] {
            liverpool->DrainDrawQueue();
            RetireDriveclubLightingList(addr, size);
        });
    }
    texture_cache.NoteMetaShaderWrite(addr, size);""")

    port_depth_transfers(src, edit)


def port_depth_transfers(src: Path, edit) -> None:
    """Keep force-Z/stencil copies and the multisample-depth color alias."""
    runtime = "video_core/renderer_vulkan/vk_runtime.cpp"
    runtime_h = "video_core/renderer_vulkan/vk_runtime.h"
    raster = "video_core/renderer_vulkan/vk_rasterizer.cpp"
    edit(runtime_h, """    void CopyDepthStencil(VideoCore::Image* src, VideoCore::Image* dst,
                          const VideoCore::SubresourceRange& sub_range);""",
         """    void CopyDepthStencil(VideoCore::Image* src, VideoCore::Image* dst,
                          const VideoCore::SubresourceRange& sub_range,
                          vk::ImageAspectFlags aspects);""")
    edit(runtime, """void Runtime::CopyDepthStencil(VideoCore::Image* src, VideoCore::Image* dst,
                               const VideoCore::SubresourceRange& sub_range) {
    scheduler.EndRendering""", """void Runtime::CopyDepthStencil(VideoCore::Image* src, VideoCore::Image* dst,
                               const VideoCore::SubresourceRange& sub_range,
                               vk::ImageAspectFlags aspects) {
    const auto aspect_mask = src->aspect_mask & dst->aspect_mask & aspects;
    if (!aspect_mask || src == dst || sub_range.extent.layers == 0) return;
    scheduler.EndRendering""")
    edit(runtime, "    const auto aspect_mask = src->aspect_mask & dst->aspect_mask;\n\n", "")
    edit(raster, "    runtime.CopyDepthStencil(&read_image, &write_image, sub_range);",
         """    auto aspects = vk::ImageAspectFlagBits::eDepth | vk::ImageAspectFlagBits::eStencil;
    if (BachataCompat::Driveclub()) {
        aspects = (is_depth ? vk::ImageAspectFlagBits::eDepth : vk::ImageAspectFlags{}) |
                  (is_stencil ? vk::ImageAspectFlagBits::eStencil : vk::ImageAspectFlags{});
    }
    runtime.CopyDepthStencil(&read_image, &write_image, sub_range, aspects);""")

    # The Port renders the inverse of color-to-MS-depth for sampled aliases:
    # each depth sample becomes one channel of the destination color pixel.
    # The shared fullscreen blitter can issue both passes with the same layout.
    shaders = "video_core/host_shaders"
    edit(f"{shaders}/CMakeLists.txt", "add_host_shader(color_to_ms_depth.frag color_to_ms_depth_frag)",
         """add_host_shader(color_to_ms_depth.frag color_to_ms_depth_frag)
add_host_shader(ms_depth_to_color.frag ms_depth_to_color_frag)""")
    (src / shaders / "ms_depth_to_color.frag").write_text("""// SPDX-FileCopyrightText: Copyright 2026 DriveClub Recomp contributors
// SPDX-License-Identifier: GPL-2.0-or-later
#version 450 core
#extension GL_EXT_samplerless_texture_functions : require

layout (binding = 0, set = 0) uniform texture2DMS depth_ms;
layout (location = 0) out vec4 out_color;

void main() {
    const ivec2 coord = ivec2(gl_FragCoord.xy);
    const int samples = textureSamples(depth_ms);
    vec4 color = vec4(0.0);
    for (int i = 0; i < 4; ++i) {
        if (i < samples) color[i] = texelFetch(depth_ms, coord, i).r;
    }
    out_color = color;
}
""")
    blitter = "video_core/texture_cache/blit_helper.cpp"
    blitter_h = "video_core/texture_cache/blit_helper.h"
    edit(blitter_h, """private:
    void CreateShaders();""", """    void CopyDepthAsColor(u32 width, u32 height, vk::Format depth_format,
                          vk::Format color_format, bool multisampled, vk::Image source,
                          vk::Image dest);

private:
    void DrawColorBlit(u32 width, u32 height, u32 num_samples, vk::Format source_format,
                       vk::Format target_format, bool src_msaa, vk::ImageAspectFlagBits src_aspect,
                       vk::Image source, vk::Image dest);
    void CreateShaders();""")
    edit(blitter_h, "        bool src_msaa;", "        bool src_msaa;\n        bool depth_source{};")
    edit(blitter_h, "    vk::ShaderModule src_msaa_copy_frag;",
         "    vk::ShaderModule src_msaa_copy_frag;\n    vk::ShaderModule ms_depth_to_color_frag{};")
    edit(blitter, '#include "video_core/host_shaders/color_to_ms_depth_frag.h"',
         """#include "video_core/host_shaders/color_to_ms_depth_frag.h"
#include "video_core/host_shaders/ms_depth_to_color_frag.h"
         """.rstrip())
    edit(blitter, "    device.destroy(src_msaa_copy_frag);",
         "    device.destroy(src_msaa_copy_frag);\n    device.destroy(ms_depth_to_color_frag);")
    edit(blitter, """                                     vk::Image dest) {
    const vk::ImageViewUsageCreateInfo src_usage_ci{.usage = vk::ImageUsageFlagBits::eSampled};""",
         """                                     vk::Image dest) {
    DrawColorBlit(width, height, num_samples, pixel_format, pixel_format, src_msaa,
                  vk::ImageAspectFlagBits::eColor, source, dest);
}

void BlitHelper::CopyDepthAsColor(u32 width, u32 height, vk::Format depth_format,
                                  vk::Format color_format, bool multisampled, vk::Image source,
                                  vk::Image dest) {
    DrawColorBlit(width, height, 1, depth_format, color_format, multisampled,
                  vk::ImageAspectFlagBits::eDepth, source, dest);
}

void BlitHelper::DrawColorBlit(u32 width, u32 height, u32 num_samples, vk::Format source_format,
                               vk::Format target_format, bool src_msaa,
                               vk::ImageAspectFlagBits src_aspect, vk::Image source,
                               vk::Image dest) {
    const vk::ImageViewUsageCreateInfo src_usage_ci{.usage = vk::ImageUsageFlagBits::eSampled};""")
    edit(blitter, """        .image = source,
        .viewType = vk::ImageViewType::e2D,
        .format = pixel_format,
        .subresourceRange{
            .aspectMask = vk::ImageAspectFlagBits::eColor,""",
         """        .image = source,
        .viewType = vk::ImageViewType::e2D,
        .format = source_format,
        .subresourceRange{
            .aspectMask = src_aspect,""")
    edit(blitter, """        .image = dest,
        .viewType = vk::ImageViewType::e2D,
        .format = pixel_format,""",
         """        .image = dest,
        .viewType = vk::ImageViewType::e2D,
        .format = target_format,""")
    edit(blitter, """    const auto cmdbuf = scheduler.CommandBuffer();
    const vk::DescriptorImageInfo image_info = {
        .sampler = VK_NULL_HANDLE,
        .imageView = src_view,
        .imageLayout = vk::ImageLayout::eShaderReadOnlyOptimal,""",
         """    const auto cmdbuf = scheduler.CommandBuffer();
    const bool depth_source = src_aspect == vk::ImageAspectFlagBits::eDepth;
    const vk::DescriptorImageInfo image_info = {
        .sampler = VK_NULL_HANDLE,
        .imageView = src_view,
        .imageLayout = depth_source ? vk::ImageLayout::eDepthStencilReadOnlyOptimal
                                    : vk::ImageLayout::eShaderReadOnlyOptimal,""")
    edit(blitter, "    const MsPipelineKey key{num_samples, pixel_format, src_msaa};",
         "    const MsPipelineKey key{num_samples, target_format, src_msaa, depth_source};")
    edit(blitter, """    shader_stages[1] = {
        .stage = vk::ShaderStageFlagBits::eFragment,
        .module = key.src_msaa ? src_msaa_copy_frag : src_non_msaa_copy_frag,""",
         """    auto fragment_shader = key.src_msaa ? src_msaa_copy_frag : src_non_msaa_copy_frag;
    if (key.depth_source && key.src_msaa) {
        if (!ms_depth_to_color_frag) {
            ms_depth_to_color_frag = Vulkan::CompileSPV(MS_DEPTH_TO_COLOR_FRAG, instance.GetDevice());
        }
        fragment_shader = ms_depth_to_color_frag;
    }
    shader_stages[1] = {
        .stage = vk::ShaderStageFlagBits::eFragment,
        .module = fragment_shader,""")

    edit(runtime, '#include "video_core/renderer_vulkan/vk_runtime.h"',
         '#include "common/bachata_compat_profile.h"\n#include "video_core/renderer_vulkan/vk_runtime.h"')
    edit(runtime, "void Runtime::CopyColorAndDepth(VideoCore::Image* src, VideoCore::Image* dst) {",
         """void Runtime::CopyColorAndDepth(VideoCore::Image* src, VideoCore::Image* dst) {
    if (BachataCompat::Driveclub() && src->info.props.is_depth && !dst->info.props.is_depth &&
        dst->info.num_samples == 1 && src->info.size == dst->info.size &&
        src->info.resources.layers == 1 && dst->info.resources.layers == 1 &&
        src->info.resources.levels == 1 && dst->info.resources.levels == 1 &&
        src->info.type == dst->info.type && ConvertImageType(src->info.type) == vk::ImageType::e2D &&
        (src->info.num_samples > 1 || dst->info.pixel_format == vk::Format::eR32Sfloat) &&
        (src->usage_flags & vk::ImageUsageFlagBits::eSampled) &&
        (dst->usage_flags & vk::ImageUsageFlagBits::eColorAttachment)) {
        SetBackingSamples(src, src->info.num_samples);
        SetBackingSamples(dst, 1);
        scheduler.EndRendering(Vulkan::OrderPassEndReason::ImageCopy);
        const bool src_transition = Transit(
            src, vk::ImageLayout::eDepthStencilReadOnlyOptimal,
            vk::PipelineStageFlagBits2::eFragmentShader, vk::AccessFlagBits2::eShaderRead);
        const bool dst_transition = Transit(
            dst, vk::ImageLayout::eColorAttachmentOptimal,
            vk::PipelineStageFlagBits2::eColorAttachmentOutput,
            vk::AccessFlagBits2::eColorAttachmentWrite);
        if (src_transition || dst_transition) FlushBarriers();
        blit_helper->CopyDepthAsColor(
            dst->info.size.width, dst->info.size.height, src->backing->image.image_ci.format,
            dst->backing->image.image_ci.format,
            src->backing->image.image_ci.samples != vk::SampleCountFlagBits::e1,
            src->GetImage(), dst->GetImage());
        dst->flags |= (src->flags & VideoCore::ImageFlagBits::GpuModified);
        dst->flags &= ~VideoCore::ImageFlagBits::Dirty;
        return;
    }""")

    # Keep one host image per form for the same mapped guest range. The
    # active slot stays registered and each switch copies the current contents.
    texture_h = "video_core/texture_cache/texture_cache.h"
    texture = "video_core/texture_cache/texture_cache.cpp"
    edit(texture_h, "    void DeleteImage(ImageId image_id);", """    void DeleteImage(ImageId image_id);
    void SwapDriveclubDepthForm(ImageId image_id, const ImageInfo& new_info);
    tsl::robin_map<u32, ImageId> driveclub_depth_twins;""")
    edit(texture, """        new_info.UpdateSize();
        const auto new_image_id = slot_images.Insert(instance, runtime, slot_image_views, new_info);""",
         """        new_info.UpdateSize();
        const auto& previous = cache_image.info;
        // Keep the native transition if callers still hold this image as a
        // binding, or if the guest changed the span covered by page tracking.
        if (BachataCompat::Driveclub() && !cache_image.binding.is_bound &&
            !cache_image.binding.is_target && False(cache_image.flags & ImageFlagBits::Dirty) &&
            previous.props.is_depth != new_info.props.is_depth &&
            previous.guest_address == new_info.guest_address &&
            previous.guest_size == new_info.guest_size &&
            previous.size == new_info.size && previous.resources == new_info.resources &&
            previous.num_samples == 1 && new_info.num_samples == 1) {
            SwapDriveclubDepthForm(cache_image_id, new_info);
            return cache_image_id;
        }
        const auto new_image_id = slot_images.Insert(instance, runtime, slot_image_views, new_info);""")
    edit(texture, """ImageId TextureCache::ResolveDepthOverlap(const ImageInfo& requested_info, BindingType binding,""",
         """void TextureCache::SwapDriveclubDepthForm(ImageId image_id, const ImageInfo& new_info) {
    ImageId twin_id{};
    if (const auto it = driveclub_depth_twins.find(image_id.index);
        it != driveclub_depth_twins.end()) {
        twin_id = it->second;
        const auto& old = slot_images[twin_id].info;
        if (old.pixel_format != new_info.pixel_format || old.type != new_info.type ||
            old.size != new_info.size || old.resources != new_info.resources ||
            old.num_samples != new_info.num_samples || old.num_bits != new_info.num_bits) {
            driveclub_depth_twins.erase(it);
            DeleteImage(twin_id);
            twin_id = {};
        }
    }
    if (!twin_id) twin_id = slot_images.Insert(instance, runtime, slot_image_views, new_info);

    auto& image = slot_images[image_id];
    auto& twin = slot_images[twin_id];
    CancelImageReadbacks(image.info.guest_address, image.info.guest_size);
    {
        std::unique_lock lk{download_images_mutex};
        download_images.erase(image_id);
    }
    const auto& old_meta = image.info.meta_info;
    UnregisterMeta(old_meta.cmask_addr, image.image_uid);
    UnregisterMeta(old_meta.fmask_addr, image.image_uid);
    UnregisterMeta(old_meta.htile_addr, image.image_uid);
    twin.info = new_info;
    twin.info.meta_info.htile_clear_mask = 0;
    runtime.CopyColorAndDepth(&image, &twin);

    std::swap(image.info, twin.info);
    std::swap(image.aspect_mask, twin.aspect_mask);
    std::swap(image.supported_samples, twin.supported_samples);
    std::swap(image.usage_flags, twin.usage_flags);
    std::swap(image.format_features, twin.format_features);
    image.backing_images.swap(twin.backing_images);
    std::swap(image.backing, twin.backing);
    std::swap(image.mip_hashes, twin.mip_hashes);
    std::swap(image.hash, twin.hash);
    std::swap(image.image_uid, twin.image_uid);
    image.binding = {};
    twin.info.meta_info = {};
    image.flags &= ~ImageFlagBits::Dirty;
    driveclub_depth_twins[image_id.index] = twin_id;
    registry_generation.fetch_add(1, std::memory_order_release);
}

ImageId TextureCache::ResolveDepthOverlap(const ImageInfo& requested_info, BindingType binding,""")
    edit(texture, """void TextureCache::DeleteImage(ImageId image_id) {
    Image& image = slot_images[image_id];""",
         """void TextureCache::DeleteImage(ImageId image_id) {
    if (const auto it = driveclub_depth_twins.find(image_id.index);
        it != driveclub_depth_twins.end()) {
        const auto twin_id = it->second;
        driveclub_depth_twins.erase(it);
        DeleteImage(twin_id);
    }
    Image& image = slot_images[image_id];""")
