namespace {

bool IsDriveTemporalBase(const VideoCore::TextureCache::ImageDesc& desc) {
    return desc.view_info.type == AmdGpu::ImageType::Color2D &&
           desc.view_info.range.base == VideoCore::SubresourceBase{} &&
           desc.view_info.range.extent == VideoCore::SubresourceExtent{};
}

} // namespace

void Rasterizer::BindDriveclubScene(const GraphicsPipeline* pipeline) {
    if (!drive_aa) {
        return;
    }
    const auto color_id = cb_descs[0].first;
    const auto& regs = liverpool->DrawRegs();
    bool display = false;
    vk::Extent2D size{};
    if (color_id) {
        const auto& color = texture_cache.GetImage(color_id);
        display = color.usage.vo_surface ||
                  (presenter && presenter->IsVideoOutSurface(regs.color_buffers[0]));
        size = vk::Extent2D{color.info.size.width, color.info.size.height};
    }
    drive_aa->BeginDraw(display, size);
    if (drive_aa->IsCapturingDepth() && color_id && db_desc.first &&
        std::popcount(pipeline->GetGraphicsKey().mrt_mask & 0x7fu) == 3) {
        drive_aa->SetDepth(db_desc.first, texture_cache.GetImage(db_desc.first));
    }
    drive_geometry_jitter = {};
    if (db_desc.first &&
        (regs.num_indices > 6 || regs.num_instances.NumInstances() > 1)) {
        drive_geometry_jitter = drive_aa->Jitter(
            db_desc.first, texture_cache.GetImage(db_desc.first).image_uid);
    }
}

u32 Rasterizer::DriveclubTemporalOutput(const Shader::Info& stage) {
    if (!drive_aa || !drive_aa->CanReplaceTemporal() ||
        (stage.pgm_hash != 0xfdd72cf1 && stage.pgm_hash != 0x403f86d4)) {
        return 0;
    }
    const u32 output = stage.pgm_hash == 0xfdd72cf1 ? 3 : 4;
    const auto count = image_bindings.size();
    if (count < 6 || count > 8 || stage.images.size() != count ||
        !image_bindings[0].first || !image_bindings[1].first || !image_bindings[2].first ||
        !image_bindings[output].first || !image_bindings.back().first ||
        stage.images[0].is_written || stage.images[1].is_written ||
        stage.images[output].is_array || stage.images[output].is_atomic ||
        stage.images[output].mip_fallback_mode != Shader::MipStorageFallbackMode::None ||
        !stage.images[output].is_written ||
        !IsDriveTemporalBase(image_bindings[0].second) ||
        !IsDriveTemporalBase(image_bindings[1].second) ||
        !IsDriveTemporalBase(image_bindings[output].second)) {
        return 0;
    }
    const auto format = [&](size_t index) {
        return texture_cache.GetImage(image_bindings[index].first).info.pixel_format;
    };
    return format(0) == vk::Format::eB10G11R11UfloatPack32 &&
           format(1) == vk::Format::eR8G8B8A8Unorm &&
           format(2) == vk::Format::eR32Sfloat &&
           format(count - 1) == vk::Format::eR32Sfloat &&
           format(output) == vk::Format::eB10G11R11UfloatPack32 ? output : 0;
}

std::optional<DriveAA::CameraInputs> Rasterizer::CaptureDriveclubCamera(const Shader::Info& cs) {
    if (cs.buffers.size() < 3) {
        return std::nullopt;
    }
    constexpr std::array<u32, 3> minimum{96 * 4, 120 * 4, 32 * 4};
    constexpr u32 object_table_size = 64 * 48 * 4;
    const u64 alignment = instance.StorageMinAlignment();
    std::array<u64, 3> offsets{};
    std::array<u32, 3> sizes{};
    std::array<VAddr, 3> addresses{};
    u64 total_size{};
    for (u32 i = 0; i < addresses.size(); ++i) {
        const auto& buffer = cs.buffers[i];
        if (buffer.IsSpecial() || buffer.is_written) {
            return std::nullopt;
        }
        const auto sharp = buffer.GetSharp(cs);
        sizes[i] = std::min(sharp.GetSize(), i == 2 ? object_table_size : minimum[i]) & ~3u;
        addresses[i] = sharp.base_address;
        if (!addresses[i] || sizes[i] < minimum[i] ||
            buffer_cache.IsRegionGpuModified(addresses[i], sizes[i])) {
            return std::nullopt;
        }
        offsets[i] = Common::AlignUp(total_size, alignment);
        total_size = offsets[i] + sizes[i];
    }

    // Keep camera inputs alive through the display draw, including a command
    // submission between the guest temporal pass and the scene composite.
    auto& pool = runtime.GetStagingPool();
    auto snapshot = std::shared_ptr<StagingBufferRef>(
        new StagingBufferRef(pool.Request(total_size, VideoCore::MemoryType::HostUncached,
                                          alignment, true)),
        [&pool](StagingBufferRef* ref) {
            pool.FreeDeferred(*ref);
            delete ref;
        });
    DriveAA::CameraInputs camera{};
    for (u32 i = 0; i < addresses.size(); ++i) {
        if (!memory->TryReadBacking(addresses[i], snapshot->mapped + offsets[i], sizes[i])) {
            return std::nullopt;
        }
        camera.buffers[i] = vk::DescriptorBufferInfo{
            snapshot->buffer->Handle(), snapshot->offset + offsets[i], sizes[i]};
    }
    float tangent{}, depth_scale{}, depth_bias{};
    std::memcpy(&tangent, snapshot->mapped + offsets[0] + 93 * sizeof(float), sizeof(float));
    std::memcpy(&depth_scale, snapshot->mapped + offsets[1] + 118 * sizeof(float), sizeof(float));
    std::memcpy(&depth_bias, snapshot->mapped + offsets[1] + 119 * sizeof(float), sizeof(float));
    const float near_reciprocal = -(depth_scale + depth_bias);
    if (!std::isfinite(tangent) || tangent == 0.0f || !std::isfinite(near_reciprocal) ||
        near_reciprocal <= 0.0f) {
        return std::nullopt;
    }
    camera.vertical_fov = 2.0f * std::atan(std::abs(tangent));
    camera.near_plane = 1.0f / near_reciprocal;
    if (!std::isfinite(camera.near_plane) || camera.near_plane >= 1.0e6f) {
        return std::nullopt;
    }
    snapshot->Flush();
    camera.constants = std::move(snapshot);
    return camera;
}

bool Rasterizer::RecordDriveclubTemporal(u32 output, const DriveAA::CameraInputs& camera,
                                         bool replace_dispatch) {
    auto& color = texture_cache.GetImage(image_bindings[0].first);
    auto& dst = texture_cache.GetImage(image_bindings[output].first);
    return drive_aa->HandleTemporal(color, image_bindings[1].first, dst, camera, replace_dispatch);
}
