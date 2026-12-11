// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once

#include "video_core/texture_cache/host_compatibility.h"
#include "video_core/texture_cache/image.h"
#include "video_core/texture_cache/image_info.h"
#include "video_core/texture_cache/image_view.h"
#include "video_core/texture_cache/volume_image.h"

namespace VideoCore::ImageLookup {

// The existing FindImage perfect-match predicate. Overlap resolution and image
// creation are deliberately outside this candidate lookup.
inline bool IsPerfectMatch(const ImageInfo& current, const ImageInfo& requested,
                           AmdGpu::ImageType view_type, bool exact_fmt) {
    return current.guest_address == requested.guest_address &&
           current.guest_size == requested.guest_size && current.size == requested.size &&
           current.resources.Contains(requested.resources) &&
           (!requested.props.is_volume || SameVolumeTiling(current, requested)) &&
           IsVulkanFormatCompatible(current.pixel_format, requested.pixel_format) &&
           current.type == requested.type && current.num_samples == requested.num_samples &&
           EldenViewTypeCompatible(view_type, current.type) &&
           (!exact_fmt || requested.pixel_format == current.pixel_format);
}

struct Result {
    ImageId exact{};
    u64 page_entries = 0; // includes repeated IDs in different pages
};

// Collect exactly the same ordered IDs as ForEachImageInRegion. An image is
// registered once in each covered page: a single-page query needs no temporary
// Picked marks. Multi-page queries retain the original Picked deduplication,
// using the output list itself to clear the marks instead of a second vector.
// Existing Picked flags are always honored and remain unchanged.
//
// The output ids must initially be empty. The caller must hold the image
// registry mutex. No callback may mutate the
// registry while this collection runs. The one returned ID list is
// also the input to ResolveOverlap when there is no perfect match.
template <u32 PageBits, bool CountEntries = false, class PageTable, class Images, class ImageIds>
Result Collect(const ImageInfo& requested, AmdGpu::ImageType view_type, bool exact_fmt,
               PageTable& page_table, Images& images, ImageIds& ids) {
    const VAddr address = requested.guest_address;
    const VAddr end = address + requested.guest_size;
    const u64 first_page = address >> PageBits;
    const u64 last_page = (end - 1) >> PageBits;
    const bool multiple_pages = first_page != last_page;
    Result result;
    for (u64 page = first_page; page <= last_page; ++page) {
        const auto* entry = page_table.find(page);
        if (!entry) {
            continue;
        }
        if constexpr (CountEntries) {
            result.page_entries += entry->size();
        }
        for (const ImageId id : *entry) {
            auto& image = images[id];
            if (image.flags & ImageFlagBits::Picked) {
                continue;
            }
            if (!image.Overlaps(address, requested.guest_size)) {
                continue;
            }
            if (multiple_pages) {
                image.flags |= ImageFlagBits::Picked;
            }
            ids.push_back(id);
            if (IsPerfectMatch(image.info, requested, view_type, exact_fmt)) {
                result.exact = id; // preserve the original last-perfect-match choice
            }
        }
    }
    if (multiple_pages) {
        for (const auto id : ids) {
            images[id].flags &= ~ImageFlagBits::Picked;
        }
    }
    return result;
}

} // namespace VideoCore::ImageLookup
