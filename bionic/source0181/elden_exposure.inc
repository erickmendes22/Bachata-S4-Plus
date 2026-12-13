// Elden Ring Android Port, QueueExposureReadback and DownloadExposureSamples.
// Only the classified compute output can reuse an older completed sample.
void TextureCache::QueueEldenExposure(ImageId id) {
    const auto& info = slot_images[id].info;
    if (!info.guest_address || info.pixel_format != vk::Format::eR32G32Sfloat ||
        info.type != AmdGpu::ImageType::Color2D || info.size != Extent3D{1,1,1} ||
        info.resources != SubresourceExtent{} || info.num_samples != 1 ||
        info.guest_size < 2 * sizeof(float) ||
        (info.props.is_tiled && info.array_mode != AmdGpu::ArrayMode::Array1DTiledThin1)) return;
    std::scoped_lock lock{download_images_mutex};
    download_images.erase(id);
    std::erase(elden_exposure_downloads, id);
    elden_exposure_downloads.push_back(id);
}

void TextureCache::DownloadEldenExposure() {
    constexpr u64 stride = 16;
    const u32 frame = DebugState.GetFrameNum();
    if (!exposure_state) exposure_state = std::make_shared<ExposureState>();
    const auto state = exposure_state;
    ExposureSample previous;
    {
        std::scoped_lock guard{state->lock};
        previous = state->completed;
    }
    const bool wait = !previous.sequence || frame - previous.frame > 4 || state->pending.load() >= 8;
    auto* pool = &runtime.GetStagingPool();
    std::vector<VAddr> addresses;
    auto* memory = Core::Memory::Instance();
    const auto generation = memory->MappingGeneration();
    // Mapping mutation in progress. Keep the small transfer for the next fence.
    if (generation & 1) {
        for (auto id : elden_exposure_downloads) download_images.erase(id);
        return;
    }
    auto ids = std::move(elden_exposure_downloads);
    elden_exposure_downloads.clear();
    const auto staging = pool->Request(ids.size() * stride, MemoryType::HostCached, stride, true);
    for (auto id : ids) {
        download_images.erase(id);
        SynchronizeAliasDownload(id);
        auto& image = slot_images[id];
        if (!image.SafeToDownload()) continue;
        const vk::BufferImageCopy region{
            .bufferOffset = staging.offset + addresses.size() * stride,
            .imageSubresource = {vk::ImageAspectFlagBits::eColor, 0, 0, 1},
            .imageExtent = {1,1,1},
        };
        runtime.DownloadImage(&image, staging.buffer, std::span{&region, 1});
        addresses.push_back(image.info.guest_address);
    }
    if (addresses.empty()) {
        pool->FreeDeferred(staging);
        return;
    }
    const auto seq = ++exposure_sequence;
    const auto sample = [frame, seq, staging](size_t i) {
        ExposureSample result{{}, frame, seq};
        std::memcpy(result.value.data(), staging.mapped + i * stride, sizeof(result.value));
        return result;
    };
    const auto complete = [state, sample, last=addresses.size()-1] {
        const auto result = sample(last);
        std::scoped_lock guard{state->lock};
        if (result.sequence > state->completed.sequence) state->completed = result;
    };
    if (wait) {
        scheduler.Finish();
        staging.Invalidate();
        complete();
    } else {
        ++state->pending;
        scheduler.DeferOperation([state, staging, pool, complete] {
            staging.Invalidate();
            complete();
            pool->FreeDeferred(staging);
            --state->pending;
        });
    }
    for (size_t i = 0; i < addresses.size(); ++i) {
        const auto value = wait ? sample(i).value : previous.value;
        memory->TryWriteBackingAtGeneration(addresses[i], value.data(), sizeof(value), generation);
    }
    if (wait) pool->FreeDeferred(staging);
}
