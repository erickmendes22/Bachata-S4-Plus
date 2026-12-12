// SPDX-License-Identifier: GPL-2.0-or-later
// Elden Ring Android image selection, from its current TextureCache::FindImage.
ImageId TextureCache::FindEldenImageLocked(ImageDesc& desc, bool exact_fmt) {
    const auto& info = desc.info;
    desc.view_info.type = EldenViewType(desc.view_info.type);
    const auto view_type = desc.view_info.type;
    auto& registry = *elden_registry;
    auto& cached = registry.entries[ImageIdentity::Hash(desc, exact_fmt) % registry.entries.size()];
    const auto epoch = [&](const ImageInfo& info) {
        return registry.epochs.Get(info.guest_address, info.guest_size, RegistryGeneration());
    };
    if (ImageIdentity::KeyMatches(cached, desc, exact_fmt) &&
        ImageIdentity::CanReuseExact(cached, desc, slot_images, epoch(info))) {
        auto& image = slot_images[cached.image_id];
        image.tick_accessed_last = scheduler.CurrentTick();
        TouchImage(image);
        return cached.image_id;
    }

    ImageIds images;
    const auto matches = ImageLookup::Collect<Traits::PAGE_BITS>(
        info, view_type, exact_fmt, page_table, slot_images, images);
    const auto registered = [&](ImageId candidate) {
        return candidate && slot_images.IsAllocated(candidate) &&
            True(slot_images[candidate].flags & ImageFlagBits::Registered);
    };
    auto id = registered(matches.exact) ? matches.exact : ImageId{};
    int mip = -1;
    int layer = -1;
    if (!id) {
        for (const auto candidate : images) {
            // DeleteImage retires slots after GPU completion, but they stop
            // being registry candidates as soon as UnregisterImage runs.
            if (!registered(candidate)) continue;
            if (id && !registered(id)) { id = {}; mip = layer = -1; }
            const auto& merged = id ? slot_images[id].info : info;
            const auto [resolved, view_mip, view_layer] =
                ResolveOverlap(merged, desc.type, candidate, id);
            if (!registered(resolved)) continue;
            if (resolved != id || view_mip >= 0) {
                mip = view_mip;
                layer = view_layer;
            }
            id = resolved;
        }
    }

    if (id && !registered(id)) { id = {}; mip = layer = -1; }
    if (id) {
        const auto& resolved = slot_images[id].info;
        if (!EldenViewTypeCompatible(view_type, resolved.type) ||
            (exact_fmt && info.pixel_format != resolved.pixel_format)) {
            id = {};
        } else if (!resolved.resources.Contains(info.resources)) {
            FreeImage(id);
            id = {};
        }
    }
    const bool exact = id && id == matches.exact;
    if (!id) {
        id = slot_images.Insert(instance, runtime, slot_image_views, info);
        RegisterImage(id);
        mip = layer = -1;
    }
    auto& image = slot_images[id];
    image.tick_accessed_last = scheduler.CurrentTick();
    TouchImage(image);
    if (mip > 0) desc.view_info.range.base.level = mip;
    if (layer > 0) desc.view_info.range.base.layer = layer;
    cached = ImageIdentity::Remember(desc, exact_fmt, id, epoch(info), mip, layer, exact);
    return id;
}
