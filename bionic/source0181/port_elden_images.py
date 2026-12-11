"""Keep Daedalus Elden Ring's depth, single-row and volume alias contents."""
from pathlib import Path


def apply(root: Path) -> None:
    src = root / "src/video_core/texture_cache"

    def edit(file: str, old: str, new: str) -> None:
        path = src / file
        text = path.read_text()
        if text.count(old) != 1:
            raise ValueError(f"Elden image anchor changed in {file}: {old[:90]!r}")
        path.write_text(text.replace(old, new))

    edit("types.h", "    auto operator<=>(const SubresourceExtent&) const = default;",
         """    constexpr bool Contains(const SubresourceExtent& other) const {
        return levels >= other.levels && layers >= other.layers;
    }
    auto operator<=>(const SubresourceExtent&) const = default;""")
    edit("image_info.h", "    void UpdateSize();", SINGLE_ROW + "\n    void UpdateSize();")
    (src / "volume_image.h").write_text(VOLUME_IMAGE)
    edit("texture_cache.h", "    void SwapDriveclubDepthForm(ImageId image_id, const ImageInfo& new_info);",
         """    void SwapDriveclubDepthForm(ImageId image_id, const ImageInfo& new_info);
    ImageId ResolveEldenDimensionOverlap(const ImageInfo& requested, ImageId old_id);""")
    edit("texture_cache.cpp", '#include "video_core/texture_cache/texture_cache.h"',
         '#include "video_core/texture_cache/texture_cache.h"\n#include "video_core/texture_cache/volume_image.h"')
    edit("texture_cache.cpp", """    bool recreate = cache_image.info.resources < requested_info.resources;""",
         """    const bool elden = BachataCompat::EldenRing();
    bool recreate = elden ? !cache_image.info.resources.Contains(requested_info.resources)
                          : cache_image.info.resources < requested_info.resources;""")
    edit("texture_cache.cpp", """        new_info.resources = std::max(requested_info.resources, cache_image.info.resources);""",
         """        new_info.resources = elden ? SubresourceExtent{
            std::max(requested_info.resources.levels, cache_image.info.resources.levels),
            std::max(requested_info.resources.layers, cache_image.info.resources.layers)}
            : std::max(requested_info.resources, cache_image.info.resources);""")
    edit("texture_cache.cpp", """        // Inherit image usage
        auto& new_image = slot_images[new_image_id];
        new_image.usage = cache_image.usage;
        new_image.flags &= ~ImageFlagBits::Dirty;""",
         """        auto& old_image = slot_images[cache_image_id];
        auto& new_image = slot_images[new_image_id];
        new_image.usage = old_image.usage;
        if (elden) {
            RefreshImage(old_image);
            if (new_info.num_samples == 1 &&
                !old_image.info.resources.Contains(new_info.resources)) {
                RefreshImage(new_image);
            }
            if (old_image.binding.is_bound || old_image.binding.is_target)
                old_image.binding.needs_rebind = 1u;
        }
        new_image.flags &= ~ImageFlagBits::Dirty;""")
    edit("texture_cache.cpp", """        runtime.CopyColorAndDepth(&cache_image, &new_image);

        // Free the cache image.
        FreeImage(cache_image_id);
        return new_image_id;""", """        runtime.CopyColorAndDepth(&old_image, &new_image);

        FreeImage(cache_image_id);
        if (elden) TrackImage(new_image_id);
        return new_image_id;""")
    edit("texture_cache.cpp", """std::tuple<ImageId, int, int> TextureCache::ResolveOverlap(""",
         """ImageId TextureCache::ResolveEldenDimensionOverlap(const ImageInfo& requested,
                                                        ImageId old_id) {
    using enum AmdGpu::ImageType;
    const auto& cached = slot_images[old_id].info;
    const bool changes_dimension =
        (cached.type == Color1D && requested.type == Color2D) ||
        (cached.type == Color2D && requested.type == Color1D);
    if (!changes_dimension || !requested.IsSingleRowAliasOf(cached)) return {};

    const ImageInfo new_info = requested;
    const u64 bytes = u64(new_info.size.width) * (new_info.num_bits / 8);
    const ImageId id = slot_images.Insert(instance, runtime, slot_image_views, new_info);
    RegisterImage(id);
    auto& src = slot_images[old_id];
    auto& dst = slot_images[id];
    dst.usage = src.usage;
    RefreshImage(src);
    dst.hash = src.hash;
    dst.mip_hashes = src.mip_hashes;
    const auto scratch = runtime.GetStagingPool().Request(bytes, MemoryType::DeviceLocal, 4);
    runtime.CopyImageWithBuffer(&src, &dst, scratch.buffer, scratch.offset);
    if (src.binding.is_bound || src.binding.is_target) src.binding.needs_rebind = 1u;
    FreeImage(old_id);
    TrackImage(id);
    return id;
}

std::tuple<ImageId, int, int> TextureCache::ResolveOverlap(""")
    edit("texture_cache.cpp", """    // Equal address
    if (image_info.guest_address == cache_image.info.guest_address) {
        const u32 lhs_block_size""",
         """    const bool elden = BachataCompat::EldenRing();
    // Equal address
    if (image_info.guest_address == cache_image.info.guest_address) {
        if (elden) {
            if (const auto row = ResolveEldenDimensionOverlap(image_info, cache_image_id)) {
                return {row, -1, -1};
            }
            if (image_info.props.is_volume && cache_image.info.props.is_volume &&
                (image_info.size != cache_image.info.size ||
                 !SameVolumeTiling(cache_image.info, image_info))) {
                if (CanCopyVolumeAlias(cache_image.info, image_info))
                    return {ExpandImage(image_info, cache_image_id), -1, -1};
                if (safe_to_delete && !cache_image.SafeToDownload()) FreeImage(cache_image_id);
                return {merged_image_id, -1, -1};
            }
        }
        const u32 lhs_block_size""")
    edit("texture_cache.cpp", """        if (image_info.pixel_format != cache_image.info.pixel_format ||
            image_info.guest_size <= cache_image.info.guest_size || pow2_padding_only) {""",
         """        const bool contains = !elden || cache_image.info.resources.Contains(image_info.resources);
        if (contains && (image_info.pixel_format != cache_image.info.pixel_format ||
                         image_info.guest_size <= cache_image.info.guest_size || pow2_padding_only)) {""")
    edit("texture_cache.cpp", """    RefreshImage(new_image);
    runtime.CopyImage(&src_image, &new_image);

    if (src_image.binding.is_bound || src_image.binding.is_target) {
        src_image.binding.needs_rebind = 1u;
    }

    FreeImage(image_id);
    TrackImage(new_image_id);""",
         """    const bool elden = BachataCompat::EldenRing();
    const bool volume = elden && src_image.info.size != new_image.info.size &&
                        CanCopyVolumeAlias(src_image.info, new_image.info);
    const bool keep_source = volume &&
        VolumeCopyExtent(src_image.info.size, new_image.info.size, 0) != src_image.info.size;
    if (volume) {
        new_image.usage = src_image.usage;
        if (True(src_image.flags & ImageFlagBits::GpuModified)) RefreshImage(src_image);
    }
    RefreshImage(new_image);
    if (!elden || src_image.SafeToDownload()) runtime.CopyImage(&src_image, &new_image);

    if (!keep_source) {
        if (src_image.binding.is_bound || src_image.binding.is_target)
            src_image.binding.needs_rebind = 1u;
        FreeImage(image_id);
    }
    TrackImage(new_image_id);""")
    edit("texture_cache.cpp", """        if (cache_image.info.size != info.size) {
            continue;
        }
        if (!IsVulkanFormatCompatible""", """        if (cache_image.info.size != info.size) {
            continue;
        }
        if (BachataCompat::EldenRing() && info.props.is_volume &&
            !SameVolumeTiling(cache_image.info, info)) continue;
        if (!IsVulkanFormatCompatible""")


SINGLE_ROW = r'''    bool IsSingleRowAliasOf(const ImageInfo& other) const {
        if (guest_address == 0 || guest_address != other.guest_address ||
            guest_size == 0 || guest_size != other.guest_size ||
            size.width == 0 || size != other.size || size.height != 1 || size.depth != 1 ||
            resources != SubresourceExtent{} || other.resources != SubresourceExtent{} ||
            num_samples != 1 || other.num_samples != 1 ||
            props.is_depth || other.props.is_depth || props.has_stencil ||
            other.props.has_stencil || props.is_block || other.props.is_block ||
            props.is_volume || other.props.is_volume ||
            pixel_format == vk::Format::eUndefined || pixel_format != other.pixel_format ||
            num_bits == 0 || num_bits % 8 != 0 || num_bits != other.num_bits ||
            tile_mode != other.tile_mode || array_mode != other.array_mode ||
            bank_swizzle != other.bank_swizzle || alt_tile != other.alt_tile ||
            pitch != other.pitch || props.is_tiled != other.props.is_tiled) {
            return false;
        }
        const auto& first = mips_layout[0];
        const auto& second = other.mips_layout[0];
        return first.offset == 0 && second.offset == 0 && first.size == guest_size &&
               second.size == guest_size && first.pitch == second.pitch &&
               first.height == second.height;
    }'''

VOLUME_IMAGE = r'''// SPDX-License-Identifier: GPL-2.0-or-later

#pragma once

#include <algorithm>
#include "video_core/texture_cache/image_info.h"

namespace VideoCore {

inline bool SameVolumeTiling(const ImageInfo& current, const ImageInfo& requested) {
    return current.pitch == requested.pitch && current.tile_mode == requested.tile_mode &&
           current.array_mode == requested.array_mode && current.alt_tile == requested.alt_tile &&
           current.bank_swizzle == requested.bank_swizzle &&
           current.props.is_block == requested.props.is_block &&
           current.props.is_pow2 == requested.props.is_pow2 &&
           current.props.is_tiled == requested.props.is_tiled;
}

constexpr Extent3D VolumeCopyExtent(Extent3D source, Extent3D destination, u32 mip) {
    return {
        std::max(std::min(source.width, destination.width) >> mip, 1u),
        std::max(std::min(source.height, destination.height) >> mip, 1u),
        std::max(std::min(source.depth, destination.depth) >> mip, 1u),
    };
}

inline bool CanCopyVolumeAlias(const ImageInfo& current, const ImageInfo& requested) {
    if (!current.props.is_volume || !requested.props.is_volume || current.props.is_depth ||
        requested.props.is_depth || current.guest_address != requested.guest_address ||
        current.pixel_format != requested.pixel_format || current.type != requested.type ||
        current.size.depth == 0 || requested.size.depth == 0 ||
        current.resources != SubresourceExtent{} || requested.resources != SubresourceExtent{} ||
        current.num_samples != 1 || requested.num_samples != 1 ||
        current.num_bits != requested.num_bits || !SameVolumeTiling(current, requested)) {
        return false;
    }

    const auto common = VolumeCopyExtent(current.size, requested.size, 0);
    if (current.props.is_block &&
        ((current.size.width != requested.size.width && common.width % 4 != 0) ||
         (current.size.height != requested.size.height && common.height % 4 != 0))) {
        // A partial BC block must end at the image edge on both sides of the copy.
        return false;
    }

    // A compatible single-mip volume has the same tiled slice stride in guest memory.
    const auto& src = current.mips_layout[0];
    const auto& dst = requested.mips_layout[0];
    return src.offset == 0 && dst.offset == 0 && src.pitch == dst.pitch &&
           src.height == dst.height && src.size != 0 && src.size == current.guest_size &&
           dst.size == requested.guest_size &&
           u64(src.size) * requested.size.depth == u64(dst.size) * current.size.depth;
}

} // namespace VideoCore
'''
