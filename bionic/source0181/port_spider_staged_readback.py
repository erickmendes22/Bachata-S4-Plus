"""Stage the Spider-Man scene readback in the same prefix that owns its producing draw."""
from pathlib import Path


def apply(root: Path) -> None:
    src = root / "src/video_core"

    def edit(name: str, old: str, new: str) -> None:
        path = src / name
        text = path.read_text()
        if text.count(old) != 1:
            raise ValueError(f"Spider-Man staged readback anchor changed in {name}: {old[:90]!r}")
        path.write_text(text.replace(old, new))

    cache = "texture_cache/texture_cache.cpp"
    runtime = "renderer_vulkan/vk_runtime.cpp"
    edit("renderer_vulkan/vk_runtime.h", "    void TickFrame();", """    void TickFrame();

    void WatchSpiderReadback(u64 backing_uid) { spider_readback_uid = backing_uid; }
    bool SpiderReadbackUnchanged(u64 backing_uid) const {
        return backing_uid && spider_readback_uid == backing_uid;
    }""")
    edit("renderer_vulkan/vk_runtime.h", "    StagingBufferPool staging_pool;",
         "    StagingBufferPool staging_pool;\n    u64 spider_readback_uid{};")
    edit(runtime, """    const size_t prev_num_barriers = static_cast<size_t>(image_barriers.size());""",
         """    constexpr auto image_writes = vk::AccessFlagBits2::eTransferWrite |
        vk::AccessFlagBits2::eShaderWrite | vk::AccessFlagBits2::eColorAttachmentWrite |
        vk::AccessFlagBits2::eDepthStencilAttachmentWrite | vk::AccessFlagBits2::eMemoryWrite;
    if (spider_readback_uid && image->backing &&
        image->backing->backing_uid == spider_readback_uid && (dst_access & image_writes)) {
        spider_readback_uid = 0;
    }
    const size_t prev_num_barriers = static_cast<size_t>(image_barriers.size());""")
    edit("renderer_vulkan/vk_runtime.h",
         "                       std::span<const vk::BufferImageCopy> download_copies);",
         """                       std::span<const vk::BufferImageCopy> download_copies,
                       bool keep_general_layout = false);""")
    edit(runtime,
         """                            std::span<const vk::BufferImageCopy> download_copies) {
    SetBackingSamples(src, src->info.num_samples);
    scheduler.EndRendering(Vulkan::OrderPassEndReason::ImageDownload);

    bool needs_flush =
        Transit(src, vk::ImageLayout::eTransferSrcOptimal, vk::PipelineStageFlagBits2::eCopy,
                vk::AccessFlagBits2::eTransferRead);""",
         """                            std::span<const vk::BufferImageCopy> download_copies,
                            bool keep_general_layout) {
    SetBackingSamples(src, src->info.num_samples);
    scheduler.EndRendering(Vulkan::OrderPassEndReason::ImageDownload);

    // Linear storage images may be copied in GENERAL while still acquiring transfer reads.
    const bool use_general = keep_general_layout && !src->info.props.is_tiled &&
        src->backing->subresource_states.empty() &&
        src->backing->state.layout == vk::ImageLayout::eGeneral;
    const auto layout = use_general ? vk::ImageLayout::eGeneral : vk::ImageLayout::eTransferSrcOptimal;
    bool needs_flush = Transit(src, layout, vk::PipelineStageFlagBits2::eCopy,
                               vk::AccessFlagBits2::eTransferRead);""")
    edit(runtime,
         """    cmdbuf.copyImageToBuffer(src->GetImage(), vk::ImageLayout::eTransferSrcOptimal, dst->Handle(),
                             download_copies);""",
         """    cmdbuf.copyImageToBuffer(src->GetImage(), layout, dst->Handle(), download_copies);""")
    edit("renderer_vulkan/vk_scheduler.h",
         "    void TryOverlapSpiderReadback(u64 shader, u32 x, u32 y, u32 z, bool pass_boundary);",
         """    void TryOverlapSpiderReadback(u64 shader, u32 x, u32 y, u32 z, bool pass_boundary,
                                  const std::function<void()>& stage_readback);""")
    edit("renderer_vulkan/vk_scheduler.cpp",
         "void Scheduler::TryOverlapSpiderReadback(u64 shader, u32 x, u32 y, u32 z, bool pass_boundary) {",
         """void Scheduler::TryOverlapSpiderReadback(u64 shader, u32 x, u32 y, u32 z, bool pass_boundary,
                                           const std::function<void()>& stage_readback) {""")
    edit("renderer_vulkan/vk_scheduler.cpp", "    overlap->Split(frame);\n    Flush();",
         "    stage_readback();\n    overlap->Split(frame);\n    Flush();")
    edit("renderer_vulkan/vk_rasterizer.cpp",
         """    ResetBindings(true);
    if (BachataCompat::Order1886() && cs.pgm_hash==0x7b1b18c9ULL) buffer_cache.RecordOrderSunCopies();""",
         """    ResetBindings(true);
    if (overlap_enabled) {
        scheduler.TryOverlapSpiderReadback(cs.pgm_hash, cs_program.dim_x, cs_program.dim_y,
                                           cs_program.dim_z, overlap_boundary,
                                           [this] { texture_cache.PrepareSpiderSceneReadback(); });
    }
    if (BachataCompat::Order1886() && cs.pgm_hash==0x7b1b18c9ULL) buffer_cache.RecordOrderSunCopies();""")
    edit("texture_cache/texture_cache.h", "    void ProcessDownloadImages();",
         """    void PrepareSpiderSceneReadback();
    std::optional<u64> StageSpiderFenceReadback();
    void ProcessDownloadImages();""")
    edit("texture_cache/texture_cache.h", "    bool DeferredImageReadbackEnabled() const;",
         """    struct SpiderSceneReadback {
        Vulkan::StagingBufferRef staging{};
        u64 image_uid{}, backing_uid{}, tick{}, mapping_generation{};
    } spider_scene_readback;
    std::optional<u64> StageSpiderSceneCopy(bool early);
    void ReleaseSpiderSceneReadback();
    void ProcessSpiderLinearDownloads();
    bool DeferredImageReadbackEnabled() const;""")
    edit(cache, "TextureCache::~TextureCache() {", "TextureCache::~TextureCache() {\n    ReleaseSpiderSceneReadback();")
    edit(cache, "void TextureCache::ProcessDownloadImages() {",
         STAGING + "\n" + LINEAR_DOWNLOAD + "\nvoid TextureCache::ProcessDownloadImages() {")
    edit(cache, "                       spider || BachataCompat::EldenRing() || BachataCompat::Driveclub();",
         "                       BachataCompat::EldenRing() || BachataCompat::Driveclub();")
    edit(cache, """    std::unique_lock lk{download_images_mutex};
    if(!batch) {""", """    std::unique_lock lk{download_images_mutex};
    if (spider) {
        ProcessSpiderLinearDownloads();
        return;
    }
    if(!batch) {""")
    edit(cache, """    if (spider && !download_images.empty()) {
        const bool scene = std::ranges::any_of(download_images, [&](ImageId id) {
            const auto& image = slot_images[id];
            const auto& info = image.info;
            return image.SafeToDownload() && info.pixel_format == vk::Format::eR16Unorm &&
                   info.size == Extent3D{256, 128, 1} && info.pitch == 256 &&
                   info.resources == SubresourceExtent{} && info.num_samples == 1 &&
                   !info.props.is_tiled;
        });
        scheduler.NoteSpiderReadback(scene);
    }
""", "")


STAGING = r'''static bool IsSpiderSceneReadbackImage(const Image& image) {
    const auto& info = image.info;
    return image.backing && info.guest_address && image.SafeToDownload() && !info.props.is_tiled &&
           info.pixel_format == vk::Format::eR16Unorm && info.size == Extent3D{256, 128, 1} &&
           info.pitch == 256 && info.resources == SubresourceExtent{} && info.num_samples == 1;
}

static bool SpiderFenceReadbackEnabled() {
    static const bool enabled = [] {
        const auto* fences = std::getenv("BB_SPIDERMAN_LINEAR_FENCE");
        const auto* async_fences = std::getenv("BB_ASYNC_FENCES");
        return (!fences || fences[0] != '0') && (!async_fences || async_fences[0] != '1');
    }();
    return enabled;
}

void TextureCache::PrepareSpiderSceneReadback() {
    static const bool enabled = [] {
        const auto* option = std::getenv("BB_SPIDERMAN_EARLY_LINEAR_COPY");
        return !option || option[0] != '0';
    }();
    if (enabled) StageSpiderSceneCopy(true);
}

std::optional<u64> TextureCache::StageSpiderFenceReadback() {
    return StageSpiderSceneCopy(false);
}

std::optional<u64> TextureCache::StageSpiderSceneCopy(bool early) {
    if (!readback_linear_images || !scheduler.CanStageSpiderScene() ||
        !SpiderFenceReadbackEnabled()) return {};
    std::scoped_lock image_lock{mutex};
    std::scoped_lock downloads{download_images_mutex};
    if (download_images.size() != 1 || (early && spider_scene_readback.staging.buffer)) return {};
    const auto id = *download_images.begin();
    auto& image = slot_images[id];
    if (!IsSpiderSceneReadbackImage(image)) return {};
    constexpr u64 bytes = 256 * 128 * sizeof(u16);
    auto* memory = Core::Memory::Instance();
    const auto generation = memory->MappingGeneration();
    if (image.info.guest_size < bytes ||
        (generation & 1) || memory->ClampGpuRangeSize(image.info.guest_address, bytes) != bytes) return {};
    const auto& staged = spider_scene_readback;
    if (staged.staging.buffer && staged.tick < scheduler.CurrentTick() &&
        staged.mapping_generation == generation && staged.image_uid == image.image_uid &&
        staged.backing_uid == image.backing->backing_uid &&
        runtime.SpiderReadbackUnchanged(staged.backing_uid)) return staged.tick;
    ReleaseSpiderSceneReadback();
    auto staging = runtime.GetStagingPool().Request(bytes, MemoryType::HostCached, 16, true);
    const vk::BufferImageCopy region{
        .bufferOffset = staging.offset,
        .imageSubresource = {vk::ImageAspectFlagBits::eColor, 0, 0, 1},
        .imageExtent = {256, 128, 1},
    };
    runtime.DownloadImage(&image, staging.buffer, std::span{&region, 1}, true);
    const u64 backing_uid = image.backing->backing_uid;
    runtime.WatchSpiderReadback(backing_uid);
    spider_scene_readback = {staging, image.image_uid, backing_uid, scheduler.CurrentTick(), generation};
    return spider_scene_readback.tick;
}

void TextureCache::ReleaseSpiderSceneReadback() {
    if (!spider_scene_readback.staging.buffer) return;
    runtime.WatchSpiderReadback(0);
    runtime.GetStagingPool().FreeDeferred(spider_scene_readback.staging);
    spider_scene_readback = {};
}
'''


LINEAR_DOWNLOAD = r'''// The title's fallback groups share one allocation and one completion wait.
// Both the texture registry and download list are owned by the caller.
void TextureCache::ProcessSpiderLinearDownloads() {
    auto* memory = Core::Memory::Instance();
    const auto& staged = spider_scene_readback;
    if (download_images.size() == 1 && staged.staging.buffer) {
        auto& image = slot_images[*download_images.begin()];
        if (IsSpiderSceneReadbackImage(image) && staged.image_uid == image.image_uid &&
            staged.backing_uid == image.backing->backing_uid &&
            runtime.SpiderReadbackUnchanged(staged.backing_uid)) {
            scheduler.NoteSpiderReadback(true);
            scheduler.Wait(staged.tick);
            staged.staging.Invalidate();
            if (memory->TryWriteBackingAtGeneration(image.info.guest_address,
                    staged.staging.mapped, staged.staging.size, staged.mapping_generation)) {
                download_images.clear();
                ReleaseSpiderSceneReadback();
                return;
            }
        }
    }
    ReleaseSpiderSceneReadback();

    constexpr u64 alignment = 16;
    constexpr u64 max_batch_bytes = 16 * 1024 * 1024;
    struct Copy {
        ImageId id;
        u64 offset;
        u64 size;
    };
    std::array<Copy, 64> pending;
    u32 count = 0;
    u64 batch_bytes = 0;
    const auto flush = [&] {
        if (!count) return;
        const auto copies = std::span(pending).first(count);
        scheduler.NoteSpiderReadback(std::ranges::any_of(copies, [&](const Copy& copy) {
            return IsSpiderSceneReadbackImage(slot_images[copy.id]);
        }));
        auto& pool = runtime.GetStagingPool();
        const auto staging = pool.Request(batch_bytes, MemoryType::HostCached, alignment, true);
        for (const auto& copy : copies) {
            auto& image = slot_images[copy.id];
            const auto& info = image.info;
            const vk::BufferImageCopy region{
                .bufferOffset = staging.offset + copy.offset,
                .bufferRowLength = info.pitch,
                .bufferImageHeight = info.size.height,
                .imageSubresource = {info.props.is_depth ? vk::ImageAspectFlagBits::eDepth
                                                       : vk::ImageAspectFlagBits::eColor,
                                     0, 0, info.resources.layers},
                .imageExtent = {info.size.width, info.size.height, info.size.depth},
            };
            runtime.DownloadImage(&image, staging.buffer, std::span{&region, 1}, true);
        }
        scheduler.Finish();
        staging.Invalidate();
        for (const auto& copy : copies) {
            const auto address = slot_images[copy.id].info.guest_address;
            memory->TryWriteBacking(std::bit_cast<u8*>(address), staging.mapped + copy.offset,
                                    copy.size);
        }
        pool.FreeDeferred(staging);
        count = 0;
        batch_bytes = 0;
    };
    for (const auto id : download_images) {
        auto& image = slot_images[id];
        if (!image.SafeToDownload()) continue;
        const auto& info = image.info;
        const u64 bytes = u64(info.pitch) * info.size.height * info.size.depth *
                          info.resources.layers * (info.num_bits / 8);
        if (!bytes || bytes > info.guest_size) continue;
        if (count == pending.size() ||
            Common::AlignUp(batch_bytes, alignment) + bytes > max_batch_bytes) {
            flush();
        }
        const u64 offset = Common::AlignUp(batch_bytes, alignment);
        pending[count++] = {id, offset, bytes};
        batch_bytes = offset + bytes;
    }
    flush();
    download_images.clear();
}
'''
